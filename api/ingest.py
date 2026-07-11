from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, HTTPException, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from agents.common import load_demo_feedbacks
from graph.insight_graph import graph, run_insight_pipeline, run_pipeline_with_graph


app = FastAPI(title="VoC Intelligence Platform API")
LATEST_RESULT: dict[str, Any] | None = None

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
    return "<h1>VoC Platform API</h1><p>Dashboard not found. API available at /api/ingest</p>"


def _extract_feedbacks(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("feedbacks"), list):
        return payload["feedbacks"]
    if isinstance(payload, dict) and payload.get("feedback_id"):
        return [payload]
    raise HTTPException(status_code=400, detail="Body must be a feedback item, a list, or {'feedbacks': [...]}.")


@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "execution_engine": "langgraph" if graph is not None else "sequential_fallback",
    }


@app.post("/api/ingest")
def ingest(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    global LATEST_RESULT
    feedbacks = _extract_feedbacks(payload)
    state = run_pipeline_with_graph(feedbacks=feedbacks)
    LATEST_RESULT = state.get("synthesis", {})
    return {
        "processed": len(state.get("feedbacks", [])),
        "errors": state.get("errors", []),
        "result": LATEST_RESULT,
        "timings": state.get("timings", {}),
    }


@app.post("/api/demo/run")
def run_demo(limit: int | None = None) -> dict[str, Any]:
    global LATEST_RESULT
    state = run_pipeline_with_graph(limit=limit)
    LATEST_RESULT = state.get("synthesis", {})
    return {
        "processed": len(state.get("feedbacks", [])),
        "errors": state.get("errors", []),
        "result": LATEST_RESULT,
        "timings": state.get("timings", {}),
    }


@app.get("/api/dashboard")
def dashboard() -> dict[str, Any]:
    global LATEST_RESULT
    if LATEST_RESULT is None:
        state = run_pipeline_with_graph()
        LATEST_RESULT = state.get("synthesis", {})
    return LATEST_RESULT


@app.get("/api/feedbacks")
def feedbacks(limit: int = 50) -> dict[str, Any]:
    items = load_demo_feedbacks(limit=limit)
    return {"count": len(items), "items": items}
