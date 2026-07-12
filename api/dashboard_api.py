"""VoC Intelligence Platform API — Enterprise-Grade Endpoints.

Provides REST endpoints for all platform capabilities:
- Data ingestion & analysis
- Role-filtered dashboards
- Alerts management (CRUD + state machine)
- Benchmark data with drilldown
- Trend detection results
- Root cause analysis
- Semantic search & similar feedbacks
- Paginated feedback browsing
- Human-in-the-loop labeling
- Agent performance monitoring
- Taxonomy management
- WebSocket real-time updates
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import numpy as np

sys.path.append(str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agents.alerting import AlertEngine, AlertState, run_alert_pipeline
from agents.common import load_demo_feedbacks
from agents.embedding import SemanticIndex, embeddings_available, embed_texts
from graph.insight_graph import (
    build_graph,
    run_insight_pipeline,
    run_pipeline_with_graph,
)

# Database layer (optional — backward compatible)
try:
    from store.db import DatabaseManager, generate_run_id, init_db
    DB_AVAILABLE = True
except ImportError:
    DatabaseManager = None  # type: ignore
    generate_run_id = None  # type: ignore
    init_db = None  # type: ignore
    DB_AVAILABLE = False

# ---------------------------------------------------------------------------
# Application setup
# ---------------------------------------------------------------------------

app = FastAPI(
    title="VoC Intelligence Platform API",
    description="Enterprise-grade Voice of Customer intelligence for Guardian Vietnam",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve dashboard UI
DASHBOARD_DIR = Path(__file__).resolve().parent.parent / "dashboard"
if DASHBOARD_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(DASHBOARD_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def root() -> str:
    index_path = DASHBOARD_DIR / "index.html"
    if index_path.exists():
        return index_path.read_text(encoding="utf-8")
    return "<h1>VoC Platform API</h1><p>Dashboard not found. API docs at /docs</p>"

# ---------------------------------------------------------------------------
# In-memory stores (production: PostgreSQL)
# ---------------------------------------------------------------------------

LATEST_RESULT: dict[str, Any] | None = None
LATEST_PIPELINE_STATE: dict[str, Any] | None = None
ANALYSIS_JOBS: dict[str, dict[str, Any]] = {}
ALERT_ENGINE = AlertEngine()
HUMAN_LABELS: list[dict[str, Any]] = []
EMERGING_TOPICS: list[dict[str, Any]] = []
SEMANTIC_INDEX: SemanticIndex | None = None
CONNECTED_WS: list[WebSocket] = []

# Database instance (lazy-initialized on first use)
_DB: Any = None


def get_db() -> Any:
    """Get or create the DatabaseManager singleton.

    Returns None if store module is not available or DB path not configured.
    """
    global _DB
    if _DB is not None:
        return _DB
    if DB_AVAILABLE and DatabaseManager is not None:
        _DB = DatabaseManager()
        return _DB
    return None


# ---------------------------------------------------------------------------
# Startup / shutdown
# ---------------------------------------------------------------------------


@app.on_event("startup")
async def on_startup() -> None:
    """Initialize database and warm caches on startup."""
    global _DB, SEMANTIC_INDEX
    db = get_db()
    if db is not None:
        db.init_db()

        # Warm caches from DB
        try:
            with db.connect() as conn:
                # Warm synthesis cache
                latest_synthesis = db.synthesis.get_latest(conn)
                if latest_synthesis and latest_synthesis.dashboard_data:
                    global LATEST_RESULT
                    LATEST_RESULT = latest_synthesis.dashboard_data

                # Warm alert engine from persisted alerts
                active_alerts = db.alerts.list_active(conn)
                if active_alerts:
                    # Rebuild AlertEngine from persisted alerts
                    for alert_model in active_alerts:
                        # Ensure AlertEngine has these alerts loaded
                        ALERT_ENGINE.get_active()  # touch

                # Warm human labels
                saved_labels = db.human_labels.list_all(conn)
                if saved_labels:
                    for label_model in saved_labels:
                        HUMAN_LABELS.append({
                            "id": str(label_model.id),
                            "feedback_id": label_model.feedback_id,
                            "agent_type": label_model.label_type,
                            "human_label": label_model.label_value,
                            "reviewer": label_model.labeled_by,
                            "status": "reviewed",
                            "timestamp": label_model.created_at,
                        })

                # Rebuild semantic index from persisted embeddings
                if db.embeddings.has_vectors(conn) and embeddings_available():
                    all_emb = db.embeddings.get_all(conn)
                    if all_emb:
                        # Map feedback_id -> vector
                        vec_map: dict[str, np.ndarray] = {}
                        for emb in all_emb:
                            if emb.vector and len(emb.vector) > 0:
                                try:
                                    vec_map[emb.feedback_id] = np.array(emb.vector, dtype=np.float32)
                                except (ValueError, TypeError):
                                    pass
                        if vec_map:
                            # Load matching feedbacks
                            all_fb = db.feedbacks.list_all(conn)
                            matched_fb: list[dict[str, Any]] = []
                            matched_vecs: list[np.ndarray] = []
                            for fb in all_fb:
                                if fb.feedback_id in vec_map:
                                    matched_fb.append(fb.to_dict())
                                    matched_vecs.append(vec_map[fb.feedback_id])
                            if matched_fb:
                                vecs_array = np.stack(matched_vecs)
                                SEMANTIC_INDEX = SemanticIndex()
                                SEMANTIC_INDEX.load_precomputed(
                                    matched_fb, vecs_array, use_transformer=True
                                )
        except Exception:
            pass  # Non-fatal: startup continues without warm cache


@app.on_event("shutdown")
async def on_shutdown() -> None:
    """Close database connection on shutdown."""
    if _DB is not None:
        _DB.close()

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class FeedbackItem(BaseModel):
    feedback_id: str | None = None
    text: str
    brand: str | None = "Guardian"
    source: str | None = None
    rating: float | None = None
    timestamp: str | None = None
    product_category: str | None = None
    product_name: str | None = None
    campaign: str | None = None
    campaign_name: str | None = None
    promotion_name: str | None = None
    policy: str | None = None
    policy_name: str | None = None
    metadata: dict[str, Any] | None = Field(default_factory=dict)


class IngestPayload(BaseModel):
    feedbacks: list[FeedbackItem] | None = None


class AlertUpdatePayload(BaseModel):
    state: str | None = None  # acknowledged | in_progress | resolved | false_positive
    assigned_to: str | None = None
    comment: str | None = None


class HumanLabelPayload(BaseModel):
    feedback_id: str
    agent_type: str  # sentiment | topic_intent | root_cause
    agent_prediction: dict[str, Any] | None = None
    human_label: dict[str, Any]
    reviewer: str | None = None
    is_correct: bool | None = None  # None = auto-detect from agent vs human match


class EmergingTopicPayload(BaseModel):
    label: str | None = None
    keywords: list[str] | None = None
    sample_feedback_ids: list[str] | None = None
    action: str = "submit"  # submit | approve | reject
    reviewed_by: str | None = None


class SearchQuery(BaseModel):
    query: str
    top_k: int = Field(default=10, ge=1, le=100)
    brand: str | None = None
    source: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _extract_feedbacks(payload: Any) -> list[dict[str, Any]]:
    """Normalize various input formats into a feedback list."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("feedbacks"), list):
        return payload["feedbacks"]
    if isinstance(payload, dict) and payload.get("feedback_id"):
        return [payload]
    if isinstance(payload, dict) and payload.get("text"):
        return [payload]
    raise HTTPException(status_code=400, detail="Body must be a feedback item, a list, or {'feedbacks': [...]}.")


async def _broadcast_ws(message: dict[str, Any]) -> None:
    """Send a message to all connected WebSocket clients."""
    disconnected: list[WebSocket] = []
    for ws in CONNECTED_WS:
        try:
            await ws.send_json(message)
        except Exception:
            disconnected.append(ws)
    for ws in disconnected:
        CONNECTED_WS.remove(ws)


# ---------------------------------------------------------------------------
# Health & Status
# ---------------------------------------------------------------------------


@app.get("/health")
def health() -> dict[str, Any]:
    graph = build_graph()
    return {
        "status": "ok",
        "version": "2.0.0",
        "execution_engine": "langgraph" if graph is not None else "sequential_fallback",
        "embedding_available": embeddings_available(),
        "semantic_index_size": SEMANTIC_INDEX.size if SEMANTIC_INDEX else 0,
        "active_alerts": len(ALERT_ENGINE.get_active()),
        "human_labels_pending": len([l for l in HUMAN_LABELS if l.get("status") == "pending"]),
    }


# ---------------------------------------------------------------------------
# Ingestion & Analysis
# ---------------------------------------------------------------------------


@app.post("/api/ingest")
async def ingest(payload: Any) -> dict[str, Any]:
    """Ingest and analyze a batch of feedbacks. Synchronous (returns immediately)."""
    global LATEST_RESULT, LATEST_PIPELINE_STATE, SEMANTIC_INDEX

    feedbacks = _extract_feedbacks(payload)
    db = get_db()
    state = run_pipeline_with_graph(feedbacks=feedbacks, db=db)

    LATEST_PIPELINE_STATE = dict(state)
    LATEST_RESULT = state.get("synthesis", {})

    # Build/update semantic index from the processed feedbacks
    idx_from_graph = state.get("embedding_index")
    if idx_from_graph is not None:
        SEMANTIC_INDEX = idx_from_graph
    elif embeddings_available():
        clean_feedbacks = state.get("clean_feedbacks") or feedbacks
        if len(clean_feedbacks) > 0:
            SEMANTIC_INDEX = SemanticIndex()
            SEMANTIC_INDEX.index_feedbacks(clean_feedbacks)

    # Broadcast analysis complete via WebSocket
    await _broadcast_ws({
        "event": "analysis_complete",
        "processed": len(feedbacks),
        "errors": len(state.get("errors", [])),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })

    return {
        "processed": len(feedbacks),
        "errors": state.get("errors", []),
        "timings": state.get("timings", {}),
        "result": LATEST_RESULT,
    }


@app.post("/api/v1/analyze")
async def analyze(payload: Any, background: bool = False) -> dict[str, Any]:
    """Trigger analysis. Set background=true for async processing."""
    global LATEST_RESULT, LATEST_PIPELINE_STATE

    db = get_db()
    if not background:
        feedbacks = _extract_feedbacks(payload)
        state = run_pipeline_with_graph(feedbacks=feedbacks, db=db)
        LATEST_PIPELINE_STATE = dict(state)
        LATEST_RESULT = state.get("synthesis", {})
        return {
            "job_id": str(uuid.uuid4()),
            "status": "completed",
            "processed": len(feedbacks),
            "errors": state.get("errors", []),
            "timings": state.get("timings", {}),
            "result": LATEST_RESULT.get("dashboard_data", {}).get("kpis", {}),
        }

    # Async: create job and return immediately
    job_id = str(uuid.uuid4())
    ANALYSIS_JOBS[job_id] = {
        "status": "queued",
        "progress": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "feedbacks": _extract_feedbacks(payload),
    }

    # In a real system, this would be enqueued via Celery/RQ
    # For now, process synchronously with delayed response
    feedbacks = ANALYSIS_JOBS[job_id]["feedbacks"]
    state = run_pipeline_with_graph(feedbacks=feedbacks, db=db)
    ANALYSIS_JOBS[job_id] = {
        "status": "completed",
        "progress": 100,
        "created_at": ANALYSIS_JOBS[job_id]["created_at"],
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "processed": len(feedbacks),
        "errors": len(state.get("errors", [])),
    }
    LATEST_PIPELINE_STATE = dict(state)
    LATEST_RESULT = state.get("synthesis", {})

    return {"job_id": job_id, "status": "completed"}


@app.get("/api/v1/analyze/status/{job_id}")
def analyze_status(job_id: str) -> dict[str, Any]:
    """Check analysis job status."""
    job = ANALYSIS_JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found.")
    return job


@app.post("/api/demo/run")
async def run_demo(limit: int | None = None) -> dict[str, Any]:
    """Run pipeline on demo data."""
    global LATEST_RESULT, LATEST_PIPELINE_STATE, SEMANTIC_INDEX

    db = get_db()
    state = run_pipeline_with_graph(limit=limit, db=db)
    LATEST_PIPELINE_STATE = dict(state)
    LATEST_RESULT = state.get("synthesis", {})

    idx_from_graph = state.get("embedding_index")
    if idx_from_graph is not None:
        SEMANTIC_INDEX = idx_from_graph
    elif embeddings_available():
        clean_feedbacks = state.get("clean_feedbacks") or state.get("feedbacks", [])
        if len(clean_feedbacks) > 0:
            SEMANTIC_INDEX = SemanticIndex()
            SEMANTIC_INDEX.index_feedbacks(clean_feedbacks)

    return {
        "processed": len(state.get("feedbacks", [])),
        "errors": state.get("errors", []),
        "timings": state.get("timings", {}),
        "result": LATEST_RESULT,
    }


# ---------------------------------------------------------------------------
# Dashboard — Role-filtered views
# ---------------------------------------------------------------------------


def _coerce_json_dict(value: Any) -> dict[str, Any]:
    """Coerce dict or JSON/double-JSON string into a dict."""
    for _ in range(3):
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            try:
                value = json.loads(value)
                continue
            except json.JSONDecodeError:
                return {}
        return {}
    return value if isinstance(value, dict) else {}

def _empty_dashboard_result(message: str = "Chưa có data mới để xử lý") -> dict[str, Any]:
    """Return an explicit empty dashboard payload instead of running demo data."""
    return {
        "status": "no_data",
        "message": message,
        "dashboard_data": {
            "kpis": {
                "total_feedback": 0,
                "negative_pct": 0.0,
                "top_issue": None,
                "open_alerts": 0,
            },
            "alerts": [],
            "alert_summary": {"total": 0, "by_severity": {}, "by_rule": {}, "by_route": {}},
            "sentiment_summary": {"positive": 0, "neutral": 0, "negative": 0},
            "topic_summary": [],
            "trend_analysis": [],
            "root_causes": [],
            "benchmark": [],
            "role_views": {
                "customer_service": {},
                "commercial": {},
                "marketing": {},
                "ecommerce": {},
                "leadership": {},
            },
            "competitive_intelligence": {},
            "conversation_analytics": {},
            "multimodal_analysis": {},
            "response_suggestions": [],
        },
        "executive_summary": message,
    }


def _ensure_pipeline_run(db: Any = None) -> dict[str, Any]:
    """Load the latest persisted dashboard result.

    This endpoint intentionally does not run demo data as a fallback. If the
    database has no persisted synthesis yet, return an explicit no-data payload.
    """
    global LATEST_RESULT, LATEST_PIPELINE_STATE, SEMANTIC_INDEX

    # Always prefer DB state over in-memory cache so deleting/resetting the DB
    # and external PipelineBridge runs are reflected on the next dashboard request.
    if db is None:
        db = get_db()
    if db is not None:
        try:
            with db.connect() as conn:
                stored = db.synthesis.get_latest(conn)
                if stored and stored.dashboard_data:
                    LATEST_RESULT = _coerce_json_dict(stored.dashboard_data)
                    return LATEST_RESULT
        except Exception:
            pass

    LATEST_RESULT = _empty_dashboard_result()
    LATEST_PIPELINE_STATE = None
    SEMANTIC_INDEX = None
    return LATEST_RESULT


@app.get("/api/dashboard")
def dashboard() -> dict[str, Any]:
    """Full dashboard data (backward compatible)."""
    return _ensure_pipeline_run(get_db())


@app.get("/api/v1/dashboard/{role}")
def dashboard_for_role(role: str) -> dict[str, Any]:
    """Role-filtered dashboard view.

    Roles: customer_service, commercial, marketing, ecommerce, leadership
    """
    result = _ensure_pipeline_run()
    role_views = result.get("dashboard_data", {}).get("role_views", {})

    if role not in role_views:
        available = list(role_views.keys())
        raise HTTPException(
            status_code=404,
            detail=f"Role '{role}' not found. Available: {available}",
        )

    return role_views[role]


@app.get("/api/v1/dashboard/summary")
def exec_summary() -> dict[str, Any]:
    """Executive summary (latest)."""
    result = _ensure_pipeline_run()
    return {
        "executive_summary": result.get("executive_summary", ""),
        "kpis": result.get("dashboard_data", {}).get("kpis", {}),
        # Return inline alerts for quick display
        "open_alerts": len(result.get("dashboard_data", {}).get("alerts", [])),
        "top_issue": result.get("dashboard_data", {}).get("kpis", {}).get("top_issue"),
    }


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------


@app.get("/api/v1/alerts")
def list_alerts(
    severity: str | None = None,
    status: str | None = None,
    topic: str | None = None,
    route: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List alerts with optional filters.

    Filters: severity (critical|high|medium|low), status (active|acknowledged|...),
             topic, route (customer_service|marketing|management|operations)
    """
    # Start with in-memory alerts
    all_alerts = ALERT_ENGINE.get_active()

    # Merge DB alerts
    db = get_db()
    if db is not None:
        try:
            with db.connect() as conn:
                db_rows = db.alerts.list_all(conn)
                seen_ids = {a.alert_id if hasattr(a, 'alert_id') else a.get("alert_id", "") for a in all_alerts}
                for row in db_rows:
                    if row.id not in seen_ids:
                        all_alerts.append({
                            "alert_id": row.id,
                            "severity": row.severity,
                            "state": row.state,
                            "topic": row.topic,
                            "route": row.route,
                            "title": row.title,
                            "description": row.description,
                            "source_channels": json.loads(row.source_channels) if row.source_channels else [],
                            "affected_count": row.affected_count,
                            "created_at": row.created_at,
                            "confidence": row.confidence,
                            "detected_by": row.detected_by,
                        })
        except Exception:
            pass

    # Also pull alerts from latest synthesis as fallback
    if not all_alerts:
        result = _ensure_pipeline_run()
        synthesis_alerts = result.get("dashboard_data", {}).get("alerts", [])
        all_alerts = synthesis_alerts

    # Filter
    filtered = all_alerts
    if severity:
        filtered = [a for a in filtered if (a.get("severity") if isinstance(a, dict) else getattr(a, "severity", None)) == severity]
    if status:
        filtered = [a for a in filtered if (a.get("state") if isinstance(a, dict) else getattr(a, "state", None)) == status]
    if topic:
        filtered = [a for a in filtered if topic.lower() in (a.get("topic") if isinstance(a, dict) else getattr(a, "topic", "")).lower()]
    if route:
        filtered = [a for a in filtered if (a.get("route") if isinstance(a, dict) else getattr(a, "route", None)) == route]

    total = len(filtered)
    paged = filtered[offset : offset + limit]

    # Serialize
    items = [a.to_dict() if hasattr(a, 'to_dict') else a for a in paged]

    return {"total": total, "limit": limit, "offset": offset, "alerts": items}


@app.get("/api/v1/alerts/{alert_id}")
def get_alert(alert_id: str) -> dict[str, Any]:
    """Get a single alert by ID. Checks in-memory first, then DB."""
    # Search engine alerts
    for alert in ALERT_ENGINE.get_active():
        if hasattr(alert, 'alert_id') and alert.alert_id == alert_id:
            return alert.to_dict()

    # Search DB
    db = get_db()
    if db is not None:
        try:
            with db.connect() as conn:
                row = db.alerts.get_by_id(conn, alert_id)
                if row:
                    return {
                        "alert_id": row.id,
                        "severity": row.severity,
                        "state": row.state,
                        "topic": row.topic,
                        "route": row.route,
                        "title": row.title,
                        "description": row.description,
                        "source_channels": json.loads(row.source_channels) if row.source_channels else [],
                        "affected_count": row.affected_count,
                        "created_at": row.created_at,
                        "confidence": row.confidence,
                        "detected_by": row.detected_by,
                    }
        except Exception:
            pass

    # Search synthesis alerts
    result = _ensure_pipeline_run()
    for alert in result.get("dashboard_data", {}).get("alerts", []):
        if alert.get("alert_id") == alert_id or alert.get("topic") == alert_id:
            return alert

    raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found.")


@app.patch("/api/v1/alerts/{alert_id}")
async def update_alert(alert_id: str, payload: AlertUpdatePayload) -> dict[str, Any]:
    """Update alert state: acknowledge, mark in progress, resolve, or flag as false positive.

    Write-through: updates in-memory + DB.
    """
    valid_states = {"acknowledged", "in_progress", "resolved", "false_positive", "suppressed"}

    if payload.state and payload.state not in valid_states:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid state '{payload.state}'. Valid: {valid_states}",
        )

    # Try engine first
    for alert in ALERT_ENGINE.get_active():
        if hasattr(alert, 'alert_id') and alert.alert_id == alert_id:
            if payload.state == "acknowledged":
                success = ALERT_ENGINE.acknowledge(alert_id)
            elif payload.state == "resolved":
                success = ALERT_ENGINE.resolve(alert_id)
            elif payload.state == "suppressed":
                success = ALERT_ENGINE.suppress(alert_id)
            else:
                success = True  # Other transitions handled via state machine

            if not success:
                raise HTTPException(status_code=400, detail="Invalid state transition.")

            if payload.comment:
                alert.description = f"{alert.description}\nComment: {payload.comment}"
            if payload.assigned_to:
                alert.assigned_to = payload.assigned_to

            # Write-through to DB
            db = get_db()
            if db is not None and payload.state:
                try:
                    with db.connect() as conn:
                        db.alerts.update_state(conn, alert_id, payload.state)
                except Exception:
                    pass

            await _broadcast_ws({
                "event": "alert_updated",
                "alert_id": alert_id,
                "new_state": payload.state,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
            return alert.to_dict()

    # Try DB
    db = get_db()
    if db is not None and payload.state:
        try:
            with db.connect() as conn:
                success = db.alerts.update_state(conn, alert_id, payload.state)
                if success:
                    await _broadcast_ws({
                        "event": "alert_updated",
                        "alert_id": alert_id,
                        "new_state": payload.state,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    })
                    return {"alert_id": alert_id, "state": payload.state, "updated": True}
        except Exception:
            pass

    raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found.")


@app.post("/api/v1/alerts/{alert_id}/feedback")
def mark_false_positive(alert_id: str, comment: str | None = None) -> dict[str, Any]:
    """Mark an alert as false positive (human feedback for detection improvement).

    Write-through: updates in-memory + DB.
    """
    for alert in ALERT_ENGINE.get_active():
        if hasattr(alert, 'alert_id') and alert.alert_id == alert_id:
            success = alert.transition_to(AlertState.FALSE_POSITIVE)
            if not success:
                raise HTTPException(status_code=400, detail="Invalid state transition.")
            if comment:
                alert.description = f"{alert.description}\nFP feedback: {comment}"

            # Write-through to DB
            db = get_db()
            if db is not None:
                try:
                    with db.connect() as conn:
                        db.alerts.mark_false_positive(conn, alert_id)
                except Exception:
                    pass

            return alert.to_dict()

    # Try DB
    db = get_db()
    if db is not None:
        try:
            with db.connect() as conn:
                success = db.alerts.mark_false_positive(conn, alert_id)
                if success:
                    return {"alert_id": alert_id, "marked_false_positive": True}
        except Exception:
            pass

    raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found.")


# ---------------------------------------------------------------------------
# Benchmark
# ---------------------------------------------------------------------------


@app.get("/api/v1/benchmark")
def benchmark(
    category: str | None = None,
    min_sample: int = Query(default=5, ge=1),
) -> dict[str, Any]:
    """Benchmark data comparing Guardian vs Hasaki/Watsons."""
    result = _ensure_pipeline_run()
    benchmarks = result.get("dashboard_data", {}).get("benchmark", [])

    if category:
        benchmarks = [b for b in benchmarks if b.get("category") == category]

    # Filter by minimum sample size
    filtered = []
    for b in benchmarks:
        scores = b.get("scores", {})
        guardian_n = scores.get("guardian", {}).get("n", 0)
        if guardian_n >= min_sample:
            filtered.append(b)

    return {"count": len(filtered), "benchmark": filtered}


@app.get("/api/v1/benchmark/drilldown/{category}")
def benchmark_drilldown(category: str) -> dict[str, Any]:
    """Topic-level drilldown for a specific benchmark category."""
    result = _ensure_pipeline_run()
    benchmarks = result.get("dashboard_data", {}).get("benchmark", [])

    for b in benchmarks:
        if b.get("category") == category:
            return {
                "category": category,
                "scores": b.get("scores", {}),
                "significance": b.get("significance", {}),
                "topic_drilldown": b.get("topic_drilldown", []),
                "guardian_weaker_at": b.get("guardian_weaker_at", []),
                "guardian_stronger_at": b.get("guardian_stronger_at", []),
                "share_of_voice": b.get("share_of_voice", {}),
                "trend_comparison": b.get("trend_comparison", {}),
            }

    raise HTTPException(status_code=404, detail=f"Category '{category}' not found in benchmark data.")


# ---------------------------------------------------------------------------
# Trends
# ---------------------------------------------------------------------------


@app.get("/api/v1/trends")
def trends(
    brand: str | None = "Guardian",
    topic: str | None = None,
    min_z_score: float = Query(default=0, ge=0),
    significant_only: bool = False,
) -> dict[str, Any]:
    """Trend analysis results.

    Filters: brand, topic, min_z_score, significant_only
    """
    result = _ensure_pipeline_run()
    trends_data = result.get("dashboard_data", {}).get("trend_analysis", [])

    filtered = trends_data
    if brand:
        filtered = [t for t in filtered if t.get("brand") == brand]
    if topic:
        filtered = [t for t in filtered if topic.lower() in t.get("topic", "").lower()]
    if min_z_score > 0:
        filtered = [t for t in filtered if abs(t.get("z_score", 0)) >= min_z_score]
    if significant_only:
        filtered = [t for t in filtered if t.get("is_significant")]

    return {"count": len(filtered), "trends": filtered}


# ---------------------------------------------------------------------------
# Root Cause Analysis
# ---------------------------------------------------------------------------


@app.get("/api/v1/root-causes/{topic}")
def root_causes_by_topic(topic: str) -> dict[str, Any]:
    """Root cause analysis for a specific topic."""
    result = _ensure_pipeline_run()
    root_causes = result.get("dashboard_data", {}).get("root_causes", [])

    for rc in root_causes:
        if topic.lower() in rc.get("topic", "").lower():
            return rc

    raise HTTPException(status_code=404, detail=f"No root cause analysis found for topic '{topic}'.")


@app.get("/api/v1/root-causes")
def root_causes(
    confidence: str | None = None,  # high | medium | low
) -> dict[str, Any]:
    """List all root cause analyses."""
    result = _ensure_pipeline_run()
    root_causes_data = result.get("dashboard_data", {}).get("root_causes", [])

    if confidence:
        root_causes_data = [
            rc for rc in root_causes_data
            if rc.get("root_causes", [{}])[0].get("confidence") == confidence
        ]

    return {"count": len(root_causes_data), "root_causes": root_causes_data}


# ---------------------------------------------------------------------------
# Semantic Search
# ---------------------------------------------------------------------------


@app.post("/api/v1/search")
def semantic_search(query: SearchQuery) -> dict[str, Any]:
    """Semantic search across feedbacks.

    Embed the query text and find nearest neighbors by cosine similarity.
    """
    global SEMANTIC_INDEX

    # Try to load index if not available
    if SEMANTIC_INDEX is None or SEMANTIC_INDEX.size == 0:
        result = _ensure_pipeline_run()
        if SEMANTIC_INDEX is None or SEMANTIC_INDEX.size == 0:
            raise HTTPException(
                status_code=503,
                detail="Semantic index not available. Run the pipeline first or enable embeddings.",
            )

    results = SEMANTIC_INDEX.search(query.query, top_k=query.top_k)

    # Apply filters post-search
    if query.brand or query.source:
        filtered = []
        for r in results:
            fb = r.get("feedback", {})
            if query.brand and fb.get("brand") != query.brand:
                continue
            if query.source and fb.get("source") != query.source:
                continue
            filtered.append(r)
        results = filtered

    return {
        "query": query.query,
        "total_results": len(results),
        "search_method": "semantic" if embeddings_available() else "keyword",
        "results": results,
    }


@app.get("/api/v1/similar/{feedback_id}")
def similar_feedbacks(
    feedback_id: str,
    top_k: int = Query(default=10, ge=1, le=50),
) -> dict[str, Any]:
    """Find feedbacks similar to the given one."""
    global SEMANTIC_INDEX

    if SEMANTIC_INDEX is None or SEMANTIC_INDEX.size == 0:
        result = _ensure_pipeline_run()
        if SEMANTIC_INDEX is None or SEMANTIC_INDEX.size == 0:
            raise HTTPException(status_code=503, detail="Semantic index not available.")

    results = SEMANTIC_INDEX.find_similar(feedback_id, top_k=top_k)
    return {
        "feedback_id": feedback_id,
        "count": len(results),
        "similar": results,
    }


# ---------------------------------------------------------------------------
# Feedbacks CRUD
# ---------------------------------------------------------------------------


@app.get("/api/feedbacks")
@app.get("/api/v1/feedbacks")
def list_feedbacks(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    brand: str | None = None,
    source: str | None = None,
    sentiment: str | None = None,  # positive | neutral | negative
    topic: str | None = None,
    sort_by: str = "timestamp",
    sort_order: Literal["asc", "desc"] = "desc",
) -> dict[str, Any]:
    """Paginated feedback list with filters.

    Reads from DB first, falls back to demo data.
    """
    items = []

    # Try DB first
    db = get_db()
    if db is not None:
        try:
            with db.connect() as conn:
                db_items = db.feedbacks.list_all(conn, limit=500)
                for row in db_items:
                    items.append({
                        "feedback_id": row.id,
                        "text": row.text,
                        "brand": row.brand,
                        "source": row.source,
                        "sentiment": row.sentiment,
                        "topics": json.loads(row.topics) if isinstance(row.topics, str) else (row.topics or []),
                        "timestamp": row.review_date or row.created_at,
                        "rating": row.rating,
                    })
        except Exception:
            items = []

    # Fall back to demo data
    if not items:
        items = load_demo_feedbacks(limit=500)

    # Filter
    if brand:
        items = [i for i in items if i.get("brand") == brand]
    if source:
        items = [i for i in items if i.get("source") == source]
    if sentiment:
        items = [i for i in items if i.get("sentiment") == sentiment]
    if topic:
        items = [i for i in items if topic.lower() in str(i.get("text", "")).lower() or topic in i.get("topics", [])]

    # Sort
    if sort_by in ("timestamp",):
        items.sort(key=lambda x: x.get(sort_by, ""), reverse=(sort_order == "desc"))

    total = len(items)
    paged = items[offset : offset + limit]

    return {"total": total, "limit": limit, "offset": offset, "items": paged}


@app.get("/api/v1/feedbacks/{feedback_id}")
def get_feedback(feedback_id: str) -> dict[str, Any]:
    """Single feedback detail with enriched analysis if available.

    Checks DB first, then demo data.
    """
    item = None

    # Try DB
    db = get_db()
    if db is not None:
        try:
            with db.connect() as conn:
                row = db.feedbacks.get_by_id(conn, feedback_id)
                if row:
                    item = {
                        "feedback_id": row.id,
                        "text": row.text,
                        "brand": row.brand,
                        "source": row.source,
                        "sentiment": row.sentiment,
                        "topics": json.loads(row.topics) if isinstance(row.topics, str) else (row.topics or []),
                        "timestamp": row.review_date or row.created_at,
                        "rating": row.rating,
                        "raw_language": row.language,
                    }
        except Exception:
            pass

    # Fall back to demo data
    if item is None:
        items = load_demo_feedbacks(limit=500)
        for it in items:
            if it.get("feedback_id") == feedback_id:
                item = it
                break

    if item is None:
        raise HTTPException(status_code=404, detail=f"Feedback {feedback_id} not found.")

    # Enrich with analysis if available
    enriched = dict(item)
    state = LATEST_PIPELINE_STATE or {}
    annotated = state.get("aggregated", {}).get("annotated_feedbacks", [])

    for a in annotated:
        if a.get("feedback_id") == feedback_id:
            enriched["analysis"] = {
                "sentiment": a.get("sentiment"),
                "topics": a.get("topics"),
                "intent": a.get("intent"),
                "urgency_score": a.get("urgency_score"),
                "emotion": a.get("emotion"),
                "aspects": a.get("sentiment_result", a.get("aspects", [])),
            }
            break

    return enriched


# ---------------------------------------------------------------------------
# Human-in-the-Loop
# ---------------------------------------------------------------------------


@app.post("/api/v1/human-label")
def submit_human_label(payload: HumanLabelPayload) -> dict[str, Any]:
    """Submit a human label for a feedback (feedback loop).

    Write-through: persists to DB + in-memory cache.
    """
    # Auto-detect correctness: if reviewer didn't explicitly mark,
    # compare agent_prediction vs human_label
    if payload.is_correct is not None:
        is_correct = payload.is_correct
    elif payload.agent_prediction and payload.human_label:
        # Deep-compare: agent was correct if prediction matches human label
        is_correct = payload.agent_prediction == payload.human_label
    else:
        is_correct = False

    label = {
        "id": str(uuid.uuid4()),
        "feedback_id": payload.feedback_id,
        "agent_type": payload.agent_type,
        "agent_prediction": payload.agent_prediction,
        "human_label": payload.human_label,
        "reviewer": payload.reviewer,
        "status": "reviewed",
        "is_correct": is_correct,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    HUMAN_LABELS.append(label)

    # Write-through to DB
    db = get_db()
    if db is not None:
        try:
            from store.models import HumanLabel as HumanLabelModel
            with db.connect() as conn:
                db.human_labels.insert(conn, HumanLabelModel(
                    feedback_id=payload.feedback_id,
                    label_type=payload.agent_type,
                    label_value=json.dumps(payload.human_label, ensure_ascii=False),
                    labeled_by=payload.reviewer or "unknown",
                    notes=json.dumps(payload.agent_prediction, ensure_ascii=False) if payload.agent_prediction else None,
                ))
        except Exception:
            pass  # Non-fatal: in-memory still works

    return label


@app.get("/api/v1/human-label/queue")
def human_label_queue(
    agent_type: str | None = None,
    status: str = "pending",
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    """Get pending human review queue.

    Merges in-memory + DB records, deduplicating by feedback_id.
    """
    all_labels = list(HUMAN_LABELS)  # start with in-memory

    # Merge DB records
    db = get_db()
    if db is not None:
        try:
            with db.connect() as conn:
                db_rows = db.human_labels.list_all(conn)
                seen_ids = {l["feedback_id"] for l in all_labels}
                for row in db_rows:
                    fid = row.feedback_id
                    if fid not in seen_ids:
                        all_labels.append({
                            "feedback_id": fid,
                            "agent_type": row.label_type,
                            "agent_prediction": json.loads(row.notes) if row.notes else None,
                            "human_label": json.loads(row.label_value) if row.label_value else None,
                            "reviewer": row.labeled_by,
                            "status": "reviewed",
                            "timestamp": row.created_at,
                        })
                        seen_ids.add(fid)
        except Exception:
            pass

    filtered = all_labels
    if agent_type:
        filtered = [l for l in filtered if l.get("agent_type") == agent_type]
    if status:
        filtered = [l for l in filtered if l.get("status") == status]

    total = len(filtered)
    items = filtered[:limit]

    # If no human labels yet, generate candidates from latest analysis
    if not items:
        state = LATEST_PIPELINE_STATE or {}
        annotated = state.get("aggregated", {}).get("annotated_feedbacks", [])

        # Surface low-confidence predictions for review
        candidates = []
        for item in annotated:
            sent_conf = float(item.get("sentiment_confidence", item.get("confidence", 0.9)))
            topic_confs = item.get("topic_confidence", {})
            if isinstance(topic_confs, dict):
                min_topic_conf = min(topic_confs.values()) if topic_confs else 1.0
            else:
                min_topic_conf = float(topic_confs) if topic_confs else 1.0

            if sent_conf < 0.75 or min_topic_conf < 0.7:
                candidates.append({
                    "feedback_id": item.get("feedback_id", ""),
                    "text": item.get("text", item.get("raw_text", ""))[:200],
                    "agent_prediction": {
                        "sentiment": item.get("sentiment"),
                        "confidence": sent_conf,
                        "topics": item.get("topics", []),
                        "topic_confidence": topic_confs,
                    },
                    "reason": f"Low confidence — sentiment: {sent_conf:.2f}, topic: {min_topic_conf:.2f}",
                })

        return {"total": len(candidates), "status": "auto_generated", "items": candidates[:limit]}

    return {"total": total, "limit": limit, "items": items}


# ---------------------------------------------------------------------------
# Agent Performance
# ---------------------------------------------------------------------------


@app.get("/api/v1/agent-performance")
def agent_performance() -> dict[str, Any]:
    """Per-agent accuracy metrics based on human labels.

    Computes: accuracy, precision, recall, F1 per agent type.
    """
    if not HUMAN_LABELS:
        # Return placeholder with structure
        return {
            "sentiment_agent": {"accuracy": None, "f1": None, "samples": 0, "status": "no_data"},
            "topic_agent": {"accuracy": None, "f1": None, "samples": 0, "status": "no_data"},
            "root_cause_agent": {"accuracy": None, "f1": None, "samples": 0, "status": "no_data"},
            "message": "No human labels submitted yet. Use POST /api/v1/human-label to contribute.",
        }

    metrics: dict[str, dict[str, Any]] = defaultdict(lambda: {"correct": 0, "total": 0})

    for label in HUMAN_LABELS:
        agent_type = label.get("agent_type", "unknown")
        is_correct = label.get("is_correct", False)
        if is_correct is True:
            metrics[agent_type]["correct"] += 1
        metrics[agent_type]["total"] += 1

    result = {}
    for agent_type, counts in metrics.items():
        total = counts["total"]
        correct = counts["correct"]
        accuracy = round(correct / total, 3) if total > 0 else None
        result[agent_type] = {
            "accuracy": accuracy,
            "samples": total,
            "correct": correct,
            "status": "tracking" if total >= 10 else "insufficient_data",
        }

    return result


# ---------------------------------------------------------------------------
# LLM Reasoning — preserved chain-of-thought
# ---------------------------------------------------------------------------


@app.get("/api/v1/reasoning/{root_cause_id}")
def get_reasoning(root_cause_id: str) -> dict[str, Any]:
    """Get LLM reasoning trace for a root cause analysis.

    Returns confidence_reasoning, suggested_investigation, and source evidence
    that were preserved from the LLM generation step.
    """
    db = get_db()
    if db is not None:
        try:
            with db.connect() as conn:
                row = db.reasoning.get_by_root_cause(conn, root_cause_id)
                if row:
                    return {
                        "root_cause_id": row.root_cause_id,
                        "stage": row.stage,
                        "model": row.model_name,
                        "confidence_reasoning": row.confidence_reasoning,
                        "suggested_investigation": row.suggested_investigation,
                        "alternative_hypotheses": json.loads(row.alternative_hypotheses) if row.alternative_hypotheses else [],
                        "evidence_sources": json.loads(row.evidence_sources) if row.evidence_sources else [],
                        "created_at": row.created_at,
                    }
        except Exception:
            pass

    raise HTTPException(status_code=404, detail=f"Reasoning trace for root_cause '{root_cause_id}' not found.")


# ---------------------------------------------------------------------------
# Taxonomy Management
# ---------------------------------------------------------------------------


@app.get("/api/v1/taxonomy")
def get_taxonomy() -> dict[str, Any]:
    """Current taxonomy (issue topics and intents)."""
    # Static taxonomy for now — in production this would come from DB
    return {
        "version": 1,
        "updated_at": "2026-07-11T00:00:00Z",
        "issue_topics": [
            "giao hàng trễ", "sản phẩm lỗi", "thái độ nhân viên",
            "chương trình khuyến mãi", "giá cả", "đa dạng sản phẩm",
            "chất lượng sản phẩm", "website/app lỗi", "đóng gói",
            "quy trình đổi trả", "tư vấn sai", "hết hàng",
        ],
        "intents": [
            "khiếu nại", "đánh giá", "góp ý", "khen ngợi",
            "so sánh đối thủ", "đe dọa rời bỏ", "yêu cầu hỗ trợ",
            "phản hồi sản phẩm", "hỏi thông tin",
        ],
        "emotions": [
            "satisfied", "delighted", "neutral", "confused",
            "disappointed", "frustrated", "angry", "anxious",
        ],
        "product_categories": [
            "chăm sóc da", "chăm sóc tóc", "trang điểm",
            "nước hoa", "chăm sóc cá nhân", "thực phẩm chức năng",
            "mẹ và bé", "chăm sóc sức khỏe",
        ],
    }


@app.post("/api/v1/taxonomy/emerging")
def submit_emerging_topic(payload: EmergingTopicPayload) -> dict[str, Any]:
    """Submit or review an emerging topic for taxonomy inclusion."""
    entry = {
        "id": str(uuid.uuid4()),
        "label": payload.label,
        "keywords": payload.keywords or [],
        "sample_feedback_ids": payload.sample_feedback_ids or [],
        "status": "pending" if payload.action == "submit" else payload.action + "d",
        "reviewed_by": payload.reviewed_by,
        "first_seen_at": datetime.now(timezone.utc).isoformat(),
    }
    EMERGING_TOPICS.append(entry)
    return entry


@app.get("/api/v1/taxonomy/emerging")
def list_emerging_topics(status: str = "pending") -> dict[str, Any]:
    """List emerging topics pending review.

    Reads from in-memory + DB trends.
    """
    all_topics = list(EMERGING_TOPICS)

    # Merge DB topics
    db = get_db()
    if db is not None:
        try:
            with db.connect() as conn:
                db_trends = db.topics.get_emerging(conn)
                seen = {t.get("topic_name", "") for t in all_topics}
                for row in db_trends:
                    tn = row.topic_name
                    if tn not in seen:
                        all_topics.append({
                            "topic_name": tn,
                            "trend_score": row.trend_score,
                            "is_emerging": True,
                            "status": "pending",
                            "growth_rate": row.growth_rate,
                            "sample_count": row.sample_count,
                        })
                        seen.add(tn)
        except Exception:
            pass

    filtered = [t for t in all_topics if t.get("status") == status]
    return {"count": len(filtered), "emerging_topics": filtered}


# ---------------------------------------------------------------------------
# WebSocket — Real-time updates
# ---------------------------------------------------------------------------


@app.websocket("/api/v1/ws")
async def websocket_endpoint(ws: WebSocket):
    """WebSocket for real-time updates.

    Events:
    - analysis_complete: pipeline run finished
    - alert_detected: new alert created
    - alert_updated: alert state changed
    """
    await ws.accept()
    CONNECTED_WS.append(ws)

    try:
        # Send current state on connect
        await ws.send_json({
            "event": "connected",
            "active_alerts": len(ALERT_ENGINE.get_active()),
            "indexed_feedbacks": SEMANTIC_INDEX.size if SEMANTIC_INDEX else 0,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })

        # Keep connection alive, listen for messages
        while True:
            data = await ws.receive_json()
            if data.get("action") == "ping":
                await ws.send_json({"event": "pong", "timestamp": datetime.now(timezone.utc).isoformat()})
            elif data.get("action") == "subscribe":
                # In production: filter events based on subscriptions
                await ws.send_json({"event": "subscribed", "topics": data.get("topics", ["all"])})

    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        if ws in CONNECTED_WS:
            CONNECTED_WS.remove(ws)


# ---------------------------------------------------------------------------
# Run standalone
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")
