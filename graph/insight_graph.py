from __future__ import annotations

import argparse
import json
import operator
import sys
from pathlib import Path
from typing import Annotated, Any, TypedDict

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.alert_policy import evaluate_alerts
from agents.benchmark import analyze_benchmarks
from agents.common import load_demo_feedbacks, normalize_feedback
from agents.root_cause import analyze_root_causes
from agents.sentiment import analyze_sentiments
from agents.synthesis import synthesize_insights
from agents.topic_intent import analyze_topics
from agents.trend import analyze_trends


class InsightState(TypedDict, total=False):
    feedbacks: list[dict[str, Any]]
    analysis_as_of: str
    sentiment_results: list[dict[str, Any]]
    topic_results: list[dict[str, Any]]
    aggregated: dict[str, Any]
    trends: list[dict[str, Any]]
    alerts: list[dict[str, Any]]
    root_causes: list[dict[str, Any]]
    benchmark: list[dict[str, Any]]
    synthesis: dict[str, Any]
    errors: Annotated[list[dict[str, str]], operator.add]


def _error(node: str, exc: Exception) -> InsightState:
    return {"errors": [{"node": node, "error": str(exc)}]}


def sentiment_node(state: InsightState) -> InsightState:
    try:
        return {"sentiment_results": analyze_sentiments(state.get("feedbacks", []))}
    except Exception as exc:  # noqa: BLE001
        return _error("sentiment", exc)


def topic_node(state: InsightState) -> InsightState:
    try:
        return {"topic_results": analyze_topics(state.get("feedbacks", []))}
    except Exception as exc:  # noqa: BLE001
        return _error("topic_intent", exc)


def aggregation_node(state: InsightState) -> InsightState:
    try:
        return {"aggregated": aggregate_feedback(
            state.get("feedbacks", []), state.get("sentiment_results", []), state.get("topic_results", [])
        )}
    except Exception as exc:  # noqa: BLE001
        return _error("aggregation", exc)


def trend_node(state: InsightState) -> InsightState:
    try:
        return {"trends": analyze_trends(state.get("aggregated", {}), analysis_as_of=state.get("analysis_as_of"))}
    except Exception as exc:  # noqa: BLE001
        return _error("trend", exc)


def alert_node(state: InsightState) -> InsightState:
    try:
        return {"alerts": evaluate_alerts(state.get("trends", []))}
    except Exception as exc:  # noqa: BLE001
        return _error("alert_policy", exc)


def root_cause_node(state: InsightState) -> InsightState:
    try:
        return {"root_causes": analyze_root_causes(
            state.get("aggregated", {}), state.get("trends", []), state.get("alerts", [])
        )}
    except Exception as exc:  # noqa: BLE001
        return _error("root_cause", exc)


def benchmark_node(state: InsightState) -> InsightState:
    try:
        return {"benchmark": analyze_benchmarks(state.get("aggregated", {}), state.get("trends", []))}
    except Exception as exc:  # noqa: BLE001
        return _error("benchmark", exc)


def synthesis_node(state: InsightState) -> InsightState:
    try:
        return {"synthesis": synthesize_insights(
            state.get("aggregated", {}), state.get("trends", []), state.get("root_causes", []),
            state.get("benchmark", []), state.get("alerts", [])
        )}
    except Exception as exc:  # noqa: BLE001
        return _error("synthesis", exc)


def _normalize_input_feedbacks(feedbacks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        item if "brand" in item and "text" in item else normalize_feedback(item, item.get("data_origin", "ingested"))
        for item in feedbacks
    ]


def _default_as_of(feedbacks: list[dict[str, Any]]) -> str | None:
    timestamps = [str(item.get("timestamp")) for item in feedbacks if item.get("timestamp")]
    return max(timestamps) if timestamps else None


def run_insight_pipeline(
    feedbacks: list[dict[str, Any]] | None = None,
    limit: int | None = None,
    analysis_as_of: str | None = None,
    use_graph: bool = True,
) -> InsightState:
    input_feedbacks = _normalize_input_feedbacks(feedbacks) if feedbacks is not None else load_demo_feedbacks(limit=limit)
    initial: InsightState = {
        "feedbacks": input_feedbacks,
        "analysis_as_of": analysis_as_of or _default_as_of(input_feedbacks) or "",
        "errors": [],
    }
    if use_graph and graph is not None:
        return graph.invoke(initial)
    state = initial
    # Sequential fallback mirrors the DAG while keeping local execution available without LangGraph.
    state.update(sentiment_node(state))
    state.update(topic_node(state))
    for node in [aggregation_node, trend_node, alert_node, root_cause_node, benchmark_node, synthesis_node]:
        state.update(node(state))
    return state


def build_graph() -> Any:
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError:
        return None
    workflow = StateGraph(InsightState)
    for name, node in [
        ("sentiment", sentiment_node), ("topic_intent", topic_node), ("aggregation", aggregation_node),
        ("trend", trend_node), ("alert_policy", alert_node), ("root_cause", root_cause_node),
        ("benchmark", benchmark_node), ("synthesis", synthesis_node),
    ]:
        workflow.add_node(name, node)
    workflow.add_edge(START, "sentiment")
    workflow.add_edge(START, "topic_intent")
    workflow.add_edge(["sentiment", "topic_intent"], "aggregation")
    workflow.add_edge("aggregation", "trend")
    workflow.add_edge("trend", "alert_policy")
    workflow.add_edge("alert_policy", "root_cause")
    workflow.add_edge("alert_policy", "benchmark")
    workflow.add_edge(["root_cause", "benchmark"], "synthesis")
    workflow.add_edge("synthesis", END)
    return workflow.compile()


graph = build_graph()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the VoC insight graph on local demo data.")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--summary-only", action="store_true")
    args = parser.parse_args()
    result = run_insight_pipeline(limit=args.limit)
    payload = result.get("synthesis", result) if args.summary_only else result
    print(json.dumps(payload, ensure_ascii=False, indent=2)[:12000])
