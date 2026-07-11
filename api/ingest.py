from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from agents.common import load_demo_feedbacks
from api.schemas import AlertStatusUpdate, IngestEnvelope, IngestResponse
from api.service import ingest_and_analyze
from graph.insight_graph import graph
from store.db import latest_analysis_run, list_alerts, load_feedback_window, set_alert_status


app = FastAPI(
    title="Guardian VoC Intelligence Platform API",
    version="1.0.0",
    description="Persistent, cumulative Voice of Customer analysis API for the hackathon demo.",
)

allowed_origins = os.getenv("VOC_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[value.strip() for value in allowed_origins if value.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "execution_engine": "langgraph" if graph is not None else "sequential_fallback"}


@app.post("/api/v1/feedbacks", response_model=IngestResponse)
def ingest_v1(payload: IngestEnvelope, lookback_days: int = Query(default=45, ge=6, le=365)) -> dict[str, Any]:
    items = [item.model_dump(mode="json") for item in payload.feedbacks]
    return ingest_and_analyze(items, lookback_days=lookback_days)


@app.post("/api/ingest", response_model=IngestResponse, deprecated=True)
def ingest_compat(payload: IngestEnvelope) -> dict[str, Any]:
    """Compatibility route for the existing simulator."""
    items = [item.model_dump(mode="json") for item in payload.feedbacks]
    return ingest_and_analyze(items)


@app.post("/api/v1/demo/load", response_model=IngestResponse)
def load_demo(limit: int | None = Query(default=None, ge=1, le=1000)) -> dict[str, Any]:
    return ingest_and_analyze(load_demo_feedbacks(limit=limit))


@app.get("/api/v1/dashboard/latest")
def dashboard_latest() -> dict[str, Any]:
    run = latest_analysis_run()
    if run is None:
        raise HTTPException(status_code=404, detail="No analysis snapshot yet. Ingest feedback or call /api/v1/demo/load.")
    snapshot = run["dashboard_payload"]
    active = [item for item in list_alerts() if item["status"] in {"open", "acknowledged"}]
    snapshot["dashboard_data"]["alerts"] = [item["details"] | {"status": item["status"]} for item in active]
    snapshot["dashboard_data"].setdefault("kpis", {})["open_alerts"] = len(active)
    return snapshot


@app.get("/api/dashboard", deprecated=True)
def dashboard_compat() -> dict[str, Any]:
    return dashboard_latest()


@app.get("/api/v1/alerts")
def alerts(status: str | None = Query(default=None, pattern="^(open|acknowledged|resolved)$")) -> dict[str, Any]:
    items = list_alerts(status=status)
    return {"count": len(items), "items": items}


@app.patch("/api/v1/alerts/{fingerprint:path}")
def update_alert(fingerprint: str, payload: AlertStatusUpdate) -> dict[str, str]:
    if not set_alert_status(fingerprint, payload.status):
        raise HTTPException(status_code=404, detail="Alert not found")
    return {"fingerprint": fingerprint, "status": payload.status}


@app.get("/api/v1/feedbacks")
def feedbacks(limit: int = Query(default=50, ge=1, le=500)) -> dict[str, Any]:
    items, analysis_as_of, window_start = load_feedback_window()
    sliced = items[-limit:]
    return {"count": len(sliced), "total": len(items), "analysis_as_of": analysis_as_of, "window_start": window_start, "items": sliced}
