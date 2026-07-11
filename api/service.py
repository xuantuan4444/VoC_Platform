from __future__ import annotations

import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from agents.common import normalize_feedback
from graph.insight_graph import graph, run_insight_pipeline
from store.db import (
    DB_PATH,
    load_feedback_window,
    save_analysis_run,
    sync_alerts,
    upsert_feedbacks,
)


def ingest_and_analyze(
    feedbacks: list[dict[str, Any]],
    lookback_days: int = 45,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    normalized = [normalize_feedback(item, item.get("data_origin", "ingested")) for item in feedbacks]
    ingest_stats = upsert_feedbacks(normalized, db_path=db_path)
    window, analysis_as_of, window_start = load_feedback_window(lookback_days=lookback_days, db_path=db_path)
    if not analysis_as_of or not window_start:
        raise ValueError("No valid feedback was available for analysis.")

    result = run_insight_pipeline(window, analysis_as_of=analysis_as_of, use_graph=True)
    synthesis = result.get("synthesis", {})
    dashboard_data = synthesis.get("dashboard_data", {})
    executive_summary = str(synthesis.get("executive_summary", ""))
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    execution_engine = "langgraph" if graph is not None else "sequential_fallback"
    origin_breakdown = dict(Counter(item.get("data_origin", "unknown") for item in window))
    snapshot = {
        "schema_version": "1.0",
        "run_id": run_id,
        "analysis_as_of": analysis_as_of,
        "window_start": window_start,
        "feedback_count": len(window),
        "data_origin_breakdown": origin_breakdown,
        "execution_engine": execution_engine,
        "node_errors": result.get("errors", []),
        "dashboard_data": dashboard_data,
        "executive_summary": executive_summary,
    }
    save_analysis_run(
        dashboard_payload=snapshot,
        executive_summary=executive_summary,
        analysis_as_of=analysis_as_of,
        window_start=window_start,
        feedback_count=len(window),
        execution_engine=execution_engine,
        node_errors=result.get("errors", []),
        run_id=run_id,
        db_path=db_path,
    )
    open_alerts = sync_alerts(result.get("alerts", []), run_id, analysis_as_of, db_path=db_path)
    snapshot["dashboard_data"]["alerts"] = [item["details"] | {"status": item["status"]} for item in open_alerts]
    snapshot["dashboard_data"].setdefault("kpis", {})["open_alerts"] = len(open_alerts)
    return {
        "run_id": run_id,
        "received": len(feedbacks),
        "inserted": ingest_stats["inserted"],
        "duplicates": ingest_stats["duplicates"],
        "cumulative_feedback_count": len(window),
        "analysis_as_of": analysis_as_of,
        "window_start": window_start,
        "execution_engine": execution_engine,
        "errors": result.get("errors", []),
        "result": snapshot,
    }
