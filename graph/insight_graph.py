"""LangGraph Orchestrator — Enterprise-Grade DAG for VoC Intelligence Pipeline.

Full DAG topology (fan-out where independent, sequential where dependent):

                          ┌─────────────────┐
                          │    INPUT STATE   │
                          │ (raw feedbacks)  │
                          └────────┬────────┘
                                   │
                                   ▼
                          ┌─────────────────┐
                          │ Data Quality    │  ← PREPROCESSING (new)
                          │ (dedup, spam,   │
                          │  PII, normalize)│
                          └────────┬────────┘
                                   │
                    ┌──────────────┼──────────────┐
                    ▼              ▼              ▼
            ┌───────────┐  ┌─────────────┐  ┌─────────────┐
            │ Sentiment  │  │ Topic/Intent│  │ Embedding   │
            │ (aspect-   │  │ (multi-label│  │ (semantic   │
            │  based)    │  │  + emerging)│  │  index)     │
            └─────┬─────┘  └──────┬──────┘  └──────┬──────┘
                    │              │                 │
                    └──────────────┼─────────────────┘
                                   ▼
                          ┌─────────────────┐
                          │  Aggregation +  │
                          │  Enrichment     │
                          └────────┬────────┘
                                   │
                    ┌──────────────┼──────────────────┐
                    ▼              ▼                  ▼
          ┌─────────────┐  ┌─────────────┐  ┌─────────────────┐
          │ Trend       │  │ Root Cause  │  │ Benchmark       │
          │ Detection   │  │ Analysis    │  │ Comparison      │
          └──────┬──────┘  └──────┬──────┘  └────────┬────────┘
                    │              │                  │
                    └──────────────┼──────────────────┘
                                   ▼
                          ┌─────────────────┐
                          │ Alerting Engine │  ← NEW (multi-rule)
                          └────────┬────────┘
                                   │
                                   ▼
                          ┌─────────────────┐
                          │ Synthesis       │
                          │ (exec summary,  │
                          │  role views,    │
                          │  dashboard data)│
                          └─────────────────┘
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, TypedDict

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.alerting import run_alert_pipeline
from agents.benchmark import analyze_benchmarks
from agents.common import load_demo_feedbacks, normalize_feedback
from agents.competitive import analyze_competitive_intelligence
from agents.conversation import analyze_conversations, conversation_summary
from agents.data_quality import process_feedbacks
from agents.embedding import SemanticIndex, embeddings_available
from agents.multimodal import analyze_images, image_analysis_summary
from agents.response_suggester import batch_suggest_responses
from agents.root_cause import analyze_root_causes
from agents.sentiment import analyze_sentiments
from agents.synthesis import synthesize_insights
from agents.topic_intent import analyze_topics
from agents.trend import analyze_trends


# ---------------------------------------------------------------------------
# State definition
# ---------------------------------------------------------------------------

class InsightState(TypedDict, total=False):
    """Full state that flows through the DAG.

    All fields are optional — nodes only update their output keys.
    """
    # Input
    feedbacks: list[dict[str, Any]]

    # Data Quality (new)
    clean_feedbacks: list[dict[str, Any]]
    quality_report: dict[str, Any]

    # Parallel fan-out
    sentiment_results: list[dict[str, Any]]
    topic_results: list[dict[str, Any]]
    conversation_results: list[dict[str, Any]]
    conversation_summary: dict[str, Any]
    multimodal_results: list[dict[str, Any]]
    multimodal_summary: dict[str, Any]
    embedding_index: Any
    embedding_summary: dict[str, Any]
    cross_source_groups: list[dict[str, Any]]

    # Aggregation
    aggregated: dict[str, Any]

    # Parallel fan-out after aggregation
    trends: list[dict[str, Any]]
    root_causes: list[dict[str, Any]]
    benchmark: list[dict[str, Any]]

    # Alerting
    alerting_results: dict[str, Any]

    # Competitive Intelligence (LLM layer)
    competitive_intel: dict[str, Any]

    # Response Suggestions
    response_suggestions: list[dict[str, Any]]

    # Synthesis
    synthesis: dict[str, Any]

    # Metadata
    errors: list[dict[str, Any]]
    timings: dict[str, float]
    pipeline_version: str


PIPELINE_VERSION = "2.0.0"


# ---------------------------------------------------------------------------
# Helper: error annotation
# ---------------------------------------------------------------------------

def _append_error(state: InsightState, node: str, exc: Exception) -> dict[str, Any]:
    """Record an error without crashing the pipeline."""
    errors = list(state.get("errors", []))
    errors.append({
        "node": node,
        "error": str(exc),
        "type": type(exc).__name__,
        "timestamp": time.time(),
    })
    return {"errors": errors}


def _time_node(state: InsightState, node: str, fn):
    """Execute fn and record timing with per-node key to support parallel execution."""
    t0 = time.perf_counter()
    try:
        result = fn()
        elapsed = time.perf_counter() - t0
        result[f"timing_{node}"] = elapsed
        return result
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        err = _append_error(state, node, exc)
        err[f"timing_{node}"] = elapsed
        return err


# ---------------------------------------------------------------------------
# Graph nodes
# ---------------------------------------------------------------------------

def data_quality_node(state: InsightState) -> InsightState:
    """Preprocessing: dedup, spam filter, PII redaction, normalization.

    Runs before analysis to ensure clean input.
    """
    def run():
        raw = state.get("feedbacks", [])
        if not raw:
            return {"clean_feedbacks": [], "quality_report": {}}

        clean_list, report = process_feedbacks(raw)
        return {
            "clean_feedbacks": clean_list,
            "quality_report": report,
        }
    return _time_node(state, "data_quality", run)


def sentiment_node(state: InsightState) -> InsightState:
    """Aspect-based sentiment analysis."""
    def run():
        feedbacks = state.get("clean_feedbacks") or state.get("feedbacks", [])
        return {"sentiment_results": analyze_sentiments(feedbacks)}
    return _time_node(state, "sentiment", run)


def topic_node(state: InsightState) -> InsightState:
    """Multi-label topic/intent classification + emerging topic detection."""
    def run():
        feedbacks = state.get("clean_feedbacks") or state.get("feedbacks", [])
        return {"topic_results": analyze_topics(feedbacks)}
    return _time_node(state, "topic_intent", run)


def conversation_node(state: InsightState) -> InsightState:
    """Multi-turn conversation analysis for CS interactions."""
    def run():
        feedbacks = state.get("clean_feedbacks") or state.get("feedbacks", [])
        analyses = analyze_conversations(feedbacks)
        return {
            "conversation_results": analyses,
            "conversation_summary": conversation_summary(analyses),
        }
    return _time_node(state, "conversation", run)


def multimodal_node(state: InsightState) -> InsightState:
    """Image analysis for feedbacks with attached images."""
    def run():
        feedbacks = state.get("clean_feedbacks") or state.get("feedbacks", [])
        analyses = analyze_images(feedbacks)
        return {
            "multimodal_results": analyses,
            "multimodal_summary": image_analysis_summary(analyses),
        }
    return _time_node(state, "multimodal", run)


def embedding_node(state: InsightState) -> InsightState:
    """Semantic indexing: build search index, do topic discovery, cross-source entity resolution."""
    def run():
        feedbacks = state.get("clean_feedbacks") or state.get("feedbacks", [])
        if not feedbacks:
            return {"embedding_summary": {"indexed": 0, "available": False}}

        # Build semantic index
        index = SemanticIndex()
        index.index_feedbacks(feedbacks)

        # Cross-source entity resolution
        from agents.embedding import resolve_cross_source_entities
        cross_source_groups = resolve_cross_source_entities(feedbacks)

        # Summary for dashboard
        summary = {
            "indexed": index.size,
            "dimension": index.dimension,
            "model_available": embeddings_available(),
            "method": "sentence-transformers" if embeddings_available() else "tfidf-fallback",
            "cross_source_groups_found": len(cross_source_groups),
        }

        # Topic discovery (clustering)
        sample_size = min(200, len(feedbacks))
        sample = feedbacks[:sample_size] if len(feedbacks) > sample_size else feedbacks
        from agents.embedding import discover_topics
        discovered = discover_topics(sample, min_cluster_size=3)
        summary["clusters_found"] = discovered.get("n_clusters", 0)
        summary["clustering_method"] = discovered.get("method", "none")

        return {
            "embedding_index": index,
            "embedding_summary": summary,
            "cross_source_groups": cross_source_groups,
        }
    return _time_node(state, "embedding", run)


def aggregation_node(state: InsightState) -> InsightState:
    """Aggregate + enrich: cross-reference sentiment × topic per feedback."""
    def run():
        feedbacks = state.get("clean_feedbacks") or state.get("feedbacks", [])
        return {
            "aggregated": aggregate_feedback(
                feedbacks,
                state.get("sentiment_results", []),
                state.get("topic_results", []),
            )
        }
    return _time_node(state, "aggregation", run)


def trend_node(state: InsightState) -> InsightState:
    """Statistical trend detection: Z-score, IQR, seasonality, forecast."""
    def run():
        return {"trends": analyze_trends(state.get("aggregated", {}))}
    return _time_node(state, "trend", run)


def root_cause_node(state: InsightState) -> InsightState:
    """Root cause analysis: causal chain, temporal correlation, resolution recommendations."""
    def run():
        return {
            "root_causes": analyze_root_causes(
                state.get("aggregated", {}),
                state.get("trends", []),
                cross_source_groups=state.get("cross_source_groups"),
            )
        }
    return _time_node(state, "root_cause", run)


def benchmark_node(state: InsightState) -> InsightState:
    """Statistical benchmark: Welch's t-test, Cohen's d, topic drilldown."""
    def run():
        return {
            "benchmark": analyze_benchmarks(
                state.get("aggregated", {}),
                state.get("trends", []),
            )
        }
    return _time_node(state, "benchmark", run)


def alerting_node(state: InsightState) -> InsightState:
    """Multi-rule alert engine: detect, dedup, prioritize, route."""
    def run():
        aggregated = state.get("aggregated", {})
        known_topics: set[str] = set()
        # Collect known topics from aggregated topic summary
        for cat_info in aggregated.get("summary", {}).get("by_category", []):
            known_topics.add(cat_info.get("category", ""))

        result = run_alert_pipeline(
            trend_results=state.get("trends", []),
            benchmark_results=state.get("benchmark", []),
            topic_results=state.get("topic_results", []),
            aggregated=aggregated,
            known_topics=known_topics,
        )
        return {"alerting_results": result}
    return _time_node(state, "alerting", run)


def competitive_intel_node(state: InsightState) -> InsightState:
    """LLM-powered qualitative competitive intelligence layer."""
    def run():
        return {
            "competitive_intel": analyze_competitive_intelligence(
                state.get("benchmark", []),
            )
        }
    return _time_node(state, "competitive_intel", run)


def response_suggester_node(state: InsightState) -> InsightState:
    """Generate CS response templates for prioritized queue items."""
    def run():
        aggregated = state.get("aggregated", {})
        annotated = aggregated.get("annotated_feedbacks", [])
        suggestions = batch_suggest_responses(annotated, max_items=10)
        return {"response_suggestions": suggestions}
    return _time_node(state, "response_suggester", run)


def synthesis_node(state: InsightState) -> InsightState:
    """Synthesis: executive summary, role-filtered views, dashboard data."""
    def run():
        return {
            "synthesis": synthesize_insights(
                aggregated=state.get("aggregated", {}),
                trends=state.get("trends", []),
                root_causes=state.get("root_causes", []),
                benchmarks=state.get("benchmark", []),
                alerting_results=state.get("alerting_results"),
                embedding_results=state.get("embedding_summary", {}),
                competitive_intel=state.get("competitive_intel"),
                conversation_results=state.get("conversation_summary"),
                multimodal_results=state.get("multimodal_summary"),
                response_suggestions=state.get("response_suggestions"),
            )
        }
    return _time_node(state, "synthesis", run)


# ---------------------------------------------------------------------------
# Graph builder — Full DAG with fan-out topology
# ---------------------------------------------------------------------------

def _normalize_input_feedbacks(feedbacks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize raw input to unified schema (for old pipeline compat)."""
    normalized = []
    for item in feedbacks:
        if "brand" in item and "text" in item:
            normalized.append(item)
        else:
            normalized.append(normalize_feedback(item, item.get("data_origin", "ingested")))
    return normalized


def build_graph() -> Any:
    """Build the full DAG LangGraph.

    Topology:
        START
          │
          ▼
        data_quality (preprocessing)
          │
          ├──────┬──────┐
          ▼      ▼      ▼
        sent  topic  embed     ← parallel fan-out
          │      │      │
          └──────┼──────┘
                 ▼
            aggregation
                 │
          ┌──────┼──────┐
          ▼      ▼      ▼
        trend  root   benchmark   ← parallel fan-out
          │      │      │
          └──────┼──────┘
                 ▼
             alerting
                 │
                 ▼
             synthesis
                 │
                 ▼
                END
    """
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError:
        return None

    workflow = StateGraph(InsightState)

    # Register all nodes
    workflow.add_node("data_quality", data_quality_node)
    workflow.add_node("sentiment", sentiment_node)
    workflow.add_node("topic_intent", topic_node)
    workflow.add_node("conversation", conversation_node)
    workflow.add_node("multimodal", multimodal_node)
    workflow.add_node("embedding", embedding_node)
    workflow.add_node("aggregation", aggregation_node)
    workflow.add_node("trend", trend_node)
    workflow.add_node("root_cause", root_cause_node)
    workflow.add_node("benchmark", benchmark_node)
    workflow.add_node("alerting", alerting_node)
    workflow.add_node("competitive_intel", competitive_intel_node)
    workflow.add_node("response_suggester", response_suggester_node)
    workflow.add_node("synthesis", synthesis_node)

    # --- Edges ---

    # START → data_quality (preprocessing first)
    workflow.add_edge(START, "data_quality")

    # data_quality → fan-out to sentiment, topic_intent, embedding (parallel)
    workflow.add_edge("data_quality", "sentiment")
    workflow.add_edge("data_quality", "topic_intent")
    workflow.add_edge("data_quality", "conversation")
    workflow.add_edge("data_quality", "multimodal")
    workflow.add_edge("data_quality", "embedding")

    # Fan-in: sentiment + topic_intent + embedding → aggregation
    # (embedding is optional — aggregation only needs sentiment + topic)
    workflow.add_edge(["sentiment", "topic_intent"], "aggregation")

    # aggregation → fan-out to trend
    workflow.add_edge("aggregation", "trend")
    # trend feeds into root_cause and benchmark
    workflow.add_edge("trend", "root_cause")
    workflow.add_edge("trend", "benchmark")

    # Fan-in: root_cause + benchmark → alerting
    workflow.add_edge(["root_cause", "benchmark"], "alerting")

    # alerting → [competitive_intel + response_suggester] → synthesis → END
    workflow.add_edge("alerting", "competitive_intel")
    workflow.add_edge("alerting", "response_suggester")
    workflow.add_edge(["competitive_intel", "response_suggester"], "synthesis")
    workflow.add_edge("synthesis", END)

    return workflow.compile()


def build_graph_simple() -> Any:
    """Build a simplified sequential graph (for when LangGraph fan-in isn't needed)."""
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError:
        return None

    workflow = StateGraph(InsightState)

    workflow.add_node("data_quality", data_quality_node)
    workflow.add_node("sentiment", sentiment_node)
    workflow.add_node("topic_intent", topic_node)
    workflow.add_node("aggregation", aggregation_node)
    workflow.add_node("trend", trend_node)
    workflow.add_node("root_cause", root_cause_node)
    workflow.add_node("benchmark", benchmark_node)
    workflow.add_node("alerting", alerting_node)
    workflow.add_node("competitive_intel", competitive_intel_node)
    workflow.add_node("response_suggester", response_suggester_node)
    workflow.add_node("synthesis", synthesis_node)

    workflow.add_edge(START, "data_quality")
    workflow.add_edge("data_quality", "sentiment")
    workflow.add_edge("data_quality", "topic_intent")
    workflow.add_edge(["sentiment", "topic_intent"], "aggregation")
    workflow.add_edge("aggregation", "trend")
    workflow.add_edge("trend", "root_cause")
    workflow.add_edge("trend", "benchmark")
    workflow.add_edge(["root_cause", "benchmark"], "alerting")
    workflow.add_edge("alerting", "synthesis")
    workflow.add_edge("synthesis", END)

    return workflow.compile()


# ---------------------------------------------------------------------------
# Pipeline runners
# ---------------------------------------------------------------------------

def run_insight_pipeline(
    feedbacks: list[dict[str, Any]] | None = None,
    limit: int | None = None,
    skip_quality: bool = False,
    skip_embedding: bool = False,
    skip_alerting: bool = False,
) -> InsightState:
    """Run the full insight pipeline sequentially (no LangGraph dependency).

    Parameters
    ----------
    feedbacks : list[dict], optional
        Raw feedback items. If None, loads demo data.
    limit : int, optional
        Limit demo data loading.
    skip_quality : bool
        Skip the data quality preprocessing node.
    skip_embedding : bool
        Skip the embedding/semantic index node.
    skip_alerting : bool
        Skip the alerting engine node.
    """
    # Input
    if feedbacks is not None:
        input_feedbacks = _normalize_input_feedbacks(feedbacks)
    else:
        input_feedbacks = load_demo_feedbacks(limit=limit)

    state: InsightState = {
        "feedbacks": input_feedbacks,
        "errors": [],
        "timings": {},
        "pipeline_version": PIPELINE_VERSION,
    }

    node_sequence = []

    # Data Quality (preprocessing)
    if not skip_quality:
        node_sequence.append(data_quality_node)

    # Parallel fan-out: sentiment + topic_intent + conversation + multimodal + embedding
    node_sequence.append(sentiment_node)
    node_sequence.append(topic_node)
    node_sequence.append(conversation_node)
    node_sequence.append(multimodal_node)
    if not skip_embedding:
        node_sequence.append(embedding_node)

    # Aggregation
    node_sequence.append(aggregation_node)

    # Trend (feeds into root_cause + benchmark)
    node_sequence.append(trend_node)

    # Parallel fan-out: root_cause + benchmark
    node_sequence.append(root_cause_node)
    node_sequence.append(benchmark_node)

    # Alerting
    if not skip_alerting:
        node_sequence.append(alerting_node)

    # Competitive Intelligence (LLM qualitative layer)
    node_sequence.append(competitive_intel_node)

    # Response Suggester (CS reply templates)
    node_sequence.append(response_suggester_node)

    # Synthesis
    node_sequence.append(synthesis_node)

    # Execute sequentially
    for node in node_sequence:
        result = node(state)
        state.update(result)

    return state


def run_pipeline_with_graph(feedbacks: list[dict[str, Any]] | None = None, limit: int | None = None) -> InsightState:
    """Run via LangGraph compiled DAG (if available). Falls back to sequential."""
    graph = build_graph()
    if graph is not None:
        if feedbacks is not None:
            input_feedbacks = _normalize_input_feedbacks(feedbacks)
        else:
            input_feedbacks = load_demo_feedbacks(limit=limit)

        initial_state: InsightState = {
            "feedbacks": input_feedbacks,
            "errors": [],
            "timings": {},
            "pipeline_version": PIPELINE_VERSION,
        }
        return graph.invoke(initial_state)

    return run_insight_pipeline(feedbacks, limit)


# ---------------------------------------------------------------------------
# Module-level graph (for API)
# ---------------------------------------------------------------------------

graph = build_graph()
graph_simple = build_graph_simple()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the VoC insight graph on demo data.")
    parser.add_argument("--limit", type=int, default=None, help="Limit feedback count for quick tests.")
    parser.add_argument("--summary-only", action="store_true", help="Print only final synthesis.")
    parser.add_argument("--use-graph", action="store_true", help="Use LangGraph DAG (if available).")
    parser.add_argument("--skip-quality", action="store_true", help="Skip data quality preprocessing.")
    parser.add_argument("--skip-embedding", action="store_true", help="Skip embedding/semantic index.")
    parser.add_argument("--skip-alerting", action="store_true", help="Skip alerting engine.")
    parser.add_argument("--timings", action="store_true", help="Print per-node timing report.")
    args = parser.parse_args()

    if args.use_graph:
        result = run_pipeline_with_graph(limit=args.limit)
    else:
        result = run_insight_pipeline(
            limit=args.limit,
            skip_quality=args.skip_quality,
            skip_embedding=args.skip_embedding,
            skip_alerting=args.skip_alerting,
        )

    payload = result.get("synthesis", result) if args.summary_only else result

    # Serialize — skip non-serializable embedding_index
    serializable = {}
    for k, v in payload.items():
        if k == "embedding_index" and hasattr(v, "feedbacks"):
            serializable[k] = f"<SemanticIndex: {v.size} vectors, dim={v.dimension}>"
        elif k == "embedding_index":
            continue
        else:
            serializable[k] = v

    print(json.dumps(serializable, ensure_ascii=False, indent=2)[:16000])

    if args.timings:
        print("\n--- Node Timings ---", file=sys.stderr)
        for node, elapsed in serializable.get("timings", {}).items():
            print(f"  {node}: {elapsed:.4f}s", file=sys.stderr)
        total = sum(serializable.get("timings", {}).values())
        print(f"  TOTAL: {total:.4f}s", file=sys.stderr)
