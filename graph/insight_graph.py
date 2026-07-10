from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, TypedDict

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.benchmark import analyze_benchmarks
from agents.common import load_demo_feedbacks, normalize_feedback
from agents.root_cause import analyze_root_causes
from agents.sentiment import analyze_sentiments
from agents.synthesis import synthesize_insights
from agents.topic_intent import analyze_topics
from agents.trend import analyze_trends


class InsightState(TypedDict, total=False):
    feedbacks: list[dict[str, Any]]
    sentiment_results: list[dict[str, Any]]
    topic_results: list[dict[str, Any]]
    aggregated: dict[str, Any]
    trends: list[dict[str, Any]]
    root_causes: list[dict[str, Any]]
    benchmark: list[dict[str, Any]]
    synthesis: dict[str, Any]
    errors: list[dict[str, str]]


def _append_error(state: InsightState, node: str, exc: Exception) -> InsightState:
    errors = list(state.get("errors", []))
    errors.append({"node": node, "error": str(exc)})
    return {"errors": errors}


def sentiment_node(state: InsightState) -> InsightState:
    try:
        return {"sentiment_results": analyze_sentiments(state.get("feedbacks", []))}
    except Exception as exc:  # noqa: BLE001 - graph must degrade per node
        return _append_error(state, "sentiment", exc)


def topic_node(state: InsightState) -> InsightState:
    try:
        # Topic/Intent is deliberately independent from Sentiment so both can fan out from input.
        return {"topic_results": analyze_topics(state.get("feedbacks", []))}
    except Exception as exc:  # noqa: BLE001
        return _append_error(state, "topic_intent", exc)


def aggregation_node(state: InsightState) -> InsightState:
    try:
        return {
            "aggregated": aggregate_feedback(
                state.get("feedbacks", []),
                state.get("sentiment_results", []),
                state.get("topic_results", []),
            )
        }
    except Exception as exc:  # noqa: BLE001
        return _append_error(state, "aggregation", exc)


def trend_node(state: InsightState) -> InsightState:
    try:
        return {"trends": analyze_trends(state.get("aggregated", {}))}
    except Exception as exc:  # noqa: BLE001
        return _append_error(state, "trend", exc)


def root_cause_node(state: InsightState) -> InsightState:
    try:
        return {
            "root_causes": analyze_root_causes(
                state.get("aggregated", {}),
                state.get("trends", []),
            )
        }
    except Exception as exc:  # noqa: BLE001
        return _append_error(state, "root_cause", exc)


def benchmark_node(state: InsightState) -> InsightState:
    try:
        return {
            "benchmark": analyze_benchmarks(
                state.get("aggregated", {}),
                state.get("trends", []),
            )
        }
    except Exception as exc:  # noqa: BLE001
        return _append_error(state, "benchmark", exc)


def synthesis_node(state: InsightState) -> InsightState:
    try:
        return {
            "synthesis": synthesize_insights(
                state.get("aggregated", {}),
                state.get("trends", []),
                state.get("root_causes", []),
                state.get("benchmark", []),
            )
        }
    except Exception as exc:  # noqa: BLE001
        return _append_error(state, "synthesis", exc)


def _normalize_input_feedbacks(feedbacks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = []
    for item in feedbacks:
        if "brand" in item and "text" in item:
            normalized.append(item)
        else:
            normalized.append(normalize_feedback(item, item.get("data_origin", "ingested")))
    return normalized


def run_insight_pipeline(feedbacks: list[dict[str, Any]] | None = None, limit: int | None = None) -> InsightState:
    input_feedbacks = _normalize_input_feedbacks(feedbacks) if feedbacks is not None else load_demo_feedbacks(limit=limit)
    state: InsightState = {"feedbacks": input_feedbacks, "errors": []}
    for node in [
        sentiment_node,
        topic_node,
        aggregation_node,
        trend_node,
        root_cause_node,
        benchmark_node,
        synthesis_node,
    ]:
        state.update(node(state))
    return state


def build_graph() -> Any:
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError:
        return None

    workflow = StateGraph(InsightState)
    workflow.add_node("sentiment", sentiment_node)
    workflow.add_node("topic_intent", topic_node)
    workflow.add_node("aggregation", aggregation_node)
    workflow.add_node("trend", trend_node)
    workflow.add_node("root_cause", root_cause_node)
    workflow.add_node("benchmark", benchmark_node)
    workflow.add_node("synthesis", synthesis_node)

    workflow.add_edge(START, "sentiment")
    workflow.add_edge(START, "topic_intent")
    workflow.add_edge(["sentiment", "topic_intent"], "aggregation")
    workflow.add_edge("aggregation", "trend")
    workflow.add_edge("trend", "root_cause")
    workflow.add_edge("trend", "benchmark")
    workflow.add_edge(["root_cause", "benchmark"], "synthesis")
    workflow.add_edge("synthesis", END)
    return workflow.compile()


graph = build_graph()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the VoC insight graph on local demo data.")
    parser.add_argument("--limit", type=int, default=None, help="Limit local feedback count for quick tests.")
    parser.add_argument("--summary-only", action="store_true", help="Print only final synthesis.")
    args = parser.parse_args()

    result = run_insight_pipeline(limit=args.limit)
    payload = result.get("synthesis", result) if args.summary_only else result
    print(json.dumps(payload, ensure_ascii=False, indent=2)[:12000])
