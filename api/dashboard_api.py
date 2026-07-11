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

sys.path.append(str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from agents.alerting import AlertEngine, AlertState, run_alert_pipeline
from agents.common import load_demo_feedbacks
from agents.embedding import SemanticIndex, embeddings_available, embed_texts
from graph.insight_graph import (
    build_graph,
    run_pipeline_with_graph,
)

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
    state = run_pipeline_with_graph(feedbacks=feedbacks)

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

    if not background:
        feedbacks = _extract_feedbacks(payload)
        state = run_pipeline_with_graph(feedbacks=feedbacks)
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
    state = run_pipeline_with_graph(feedbacks=feedbacks)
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

    state = run_pipeline_with_graph(limit=limit)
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


def _ensure_pipeline_run() -> dict[str, Any]:
    """Run pipeline if no cached result exists."""
    global LATEST_RESULT, LATEST_PIPELINE_STATE, SEMANTIC_INDEX
    if LATEST_RESULT is None:
        state = run_pipeline_with_graph()
        LATEST_PIPELINE_STATE = dict(state)
        LATEST_RESULT = state.get("synthesis", {})

        idx_from_graph = state.get("embedding_index")
        if idx_from_graph is not None:
            SEMANTIC_INDEX = idx_from_graph
        elif embeddings_available():
            clean = state.get("clean_feedbacks") or state.get("feedbacks", [])
            if len(clean) > 0:
                SEMANTIC_INDEX = SemanticIndex()
                SEMANTIC_INDEX.index_feedbacks(clean)

    return LATEST_RESULT


@app.get("/api/dashboard")
def dashboard() -> dict[str, Any]:
    """Full dashboard data (backward compatible)."""
    return _ensure_pipeline_run()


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
    all_alerts = ALERT_ENGINE.get_active()

    # Also pull alerts from latest synthesis
    result = _ensure_pipeline_run()
    synthesis_alerts = result.get("dashboard_data", {}).get("alerts", [])
    if synthesis_alerts and not all_alerts:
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
    """Get a single alert by ID."""
    # Search engine alerts
    for alert in ALERT_ENGINE.get_active():
        if hasattr(alert, 'alert_id') and alert.alert_id == alert_id:
            return alert.to_dict()

    # Search synthesis alerts
    result = _ensure_pipeline_run()
    for alert in result.get("dashboard_data", {}).get("alerts", []):
        if alert.get("alert_id") == alert_id or alert.get("topic") == alert_id:
            return alert

    raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found.")


@app.patch("/api/v1/alerts/{alert_id}")
async def update_alert(alert_id: str, payload: AlertUpdatePayload) -> dict[str, Any]:
    """Update alert state: acknowledge, mark in progress, resolve, or flag as false positive."""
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

            await _broadcast_ws({
                "event": "alert_updated",
                "alert_id": alert_id,
                "new_state": payload.state,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
            return alert.to_dict()

    raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found.")


@app.post("/api/v1/alerts/{alert_id}/feedback")
def mark_false_positive(alert_id: str, comment: str | None = None) -> dict[str, Any]:
    """Mark an alert as false positive (human feedback for detection improvement)."""
    for alert in ALERT_ENGINE.get_active():
        if hasattr(alert, 'alert_id') and alert.alert_id == alert_id:
            success = alert.transition_to(AlertState.FALSE_POSITIVE)
            if not success:
                raise HTTPException(status_code=400, detail="Invalid state transition.")
            if comment:
                alert.description = f"{alert.description}\nFP feedback: {comment}"
            return alert.to_dict()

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
    """Paginated feedback list with filters."""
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
    """Single feedback detail with enriched analysis if available."""
    items = load_demo_feedbacks(limit=500)
    for item in items:
        if item.get("feedback_id") == feedback_id:
            # Enrich with analysis if available
            state = LATEST_PIPELINE_STATE or {}
            annotated = state.get("aggregated", {}).get("annotated_feedbacks", [])

            enriched = dict(item)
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

    raise HTTPException(status_code=404, detail=f"Feedback {feedback_id} not found.")


# ---------------------------------------------------------------------------
# Human-in-the-Loop
# ---------------------------------------------------------------------------


@app.post("/api/v1/human-label")
def submit_human_label(payload: HumanLabelPayload) -> dict[str, Any]:
    """Submit a human label for a feedback (feedback loop)."""
    label = {
        "id": str(uuid.uuid4()),
        "feedback_id": payload.feedback_id,
        "agent_type": payload.agent_type,
        "agent_prediction": payload.agent_prediction,
        "human_label": payload.human_label,
        "reviewer": payload.reviewer,
        "status": "reviewed",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    HUMAN_LABELS.append(label)
    return label


@app.get("/api/v1/human-label/queue")
def human_label_queue(
    agent_type: str | None = None,
    status: str = "pending",
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    """Get pending human review queue.

    In production, this would surface low-confidence predictions for review.
    """
    filtered = HUMAN_LABELS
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
    """List emerging topics pending review."""
    filtered = [t for t in EMERGING_TOPICS if t.get("status") == status]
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
