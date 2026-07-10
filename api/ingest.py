from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from agents.common import load_demo_feedbacks
from graph.insight_graph import graph, run_insight_pipeline


app = FastAPI(title="VoC Intelligence Platform API")
LATEST_RESULT: dict[str, Any] | None = None

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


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
def ingest(payload: Any) -> dict[str, Any]:
    global LATEST_RESULT
    feedbacks = _extract_feedbacks(payload)
    result = run_insight_pipeline(feedbacks=feedbacks)
    LATEST_RESULT = result.get("synthesis", {})
    return {
        "processed": len(feedbacks),
        "errors": result.get("errors", []),
        "result": LATEST_RESULT,
    }


@app.post("/api/demo/run")
def run_demo(limit: int | None = None) -> dict[str, Any]:
    global LATEST_RESULT
    result = run_insight_pipeline(limit=limit)
    LATEST_RESULT = result.get("synthesis", {})
    return {
        "processed": len(result.get("feedbacks", [])),
        "errors": result.get("errors", []),
        "result": LATEST_RESULT,
    }


@app.get("/api/dashboard")
def dashboard() -> dict[str, Any]:
    global LATEST_RESULT
    if LATEST_RESULT is None:
        result = run_insight_pipeline()
        LATEST_RESULT = result.get("synthesis", {})
    return LATEST_RESULT


@app.get("/api/feedbacks")
def feedbacks(limit: int = 50) -> dict[str, Any]:
    items = load_demo_feedbacks(limit=limit)
    return {"count": len(items), "items": items}
