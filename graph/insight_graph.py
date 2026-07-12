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
import os
import sys
import time
from datetime import datetime, timezone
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

# Database persistence (optional — backward compatible)
try:
    from store.db import DatabaseManager, generate_run_id, generate_alert_id
    from store.models import (
        AgentPerformance,
        AggregationResult,
        Alert,
        BenchmarkResult,
        CompetitiveIntel,
        DataQualityReport,
        EmbeddingVector,
        ExecutiveSummary,
        Feedback,
        PipelineRun,
        PipelineStage,
        ReasoningTrace,
        ResponseSuggestion,
        RoleView,
        RootCauseResult,
        SentimentResult,
        SynthesisResult,
        TopicResult,
        TrendResult,
    )
    DB_AVAILABLE = True
except ImportError:
    DB_AVAILABLE = False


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
    progress_started_at: str
    progress_node_order: list[str]
    progress_completed_nodes: int


PIPELINE_VERSION = "2.0.0"
PIPELINE_NODE_ORDER = [
    "data_quality",
    "sentiment",
    "topic_intent",
    "conversation",
    "multimodal",
    "embedding",
    "aggregation",
    "trend",
    "root_cause",
    "benchmark",
    "alerting",
    "competitive_intel",
    "response_suggester",
    "synthesis",
]


# ---------------------------------------------------------------------------
# Helper: debug + error annotation
# ---------------------------------------------------------------------------

def _debug_enabled() -> bool:
    return os.getenv("VOC_DEBUG", "").lower() in {"1", "true", "yes", "on"}


def _debug_log(message: str) -> None:
    if _debug_enabled():
        print(f"[DEBUG {time.strftime('%H:%M:%S')}] {message}", file=sys.stderr, flush=True)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _process_progress_path() -> Path:
    env_path = os.getenv("VOC_PROCESS_PROGRESS_PATH")
    if env_path:
        return Path(env_path).resolve()
    return Path(__file__).resolve().parents[1] / "data" / "simulation" / "process_progress.json"


def _write_process_progress(
    state: InsightState | dict[str, Any],
    status: str,
    node: str | None = None,
    phase: str | None = None,
    error: str | None = None,
) -> None:
    """Best-effort node-level progress for the simulation monitor."""
    try:
        order = list(state.get("progress_node_order") or PIPELINE_NODE_ORDER)
        feedback_count = len(state.get("clean_feedbacks") or state.get("feedbacks") or [])
        started_at = state.get("progress_started_at") or _utc_iso()
        node_index = 0
        if node and node in order:
            node_index = order.index(node) + 1
        total_nodes = len(order)
        completed_nodes = int(state.get("progress_completed_nodes") or 0)
        if phase == "node_completed" and node_index:
            completed_nodes = max(completed_nodes, node_index)
            state["progress_completed_nodes"] = completed_nodes
        elif status == "completed":
            completed_nodes = total_nodes
        progress_percent = round((completed_nodes / total_nodes) * 100, 1) if total_nodes else 0.0
        payload = {
            "status": status,
            "node": node,
            "phase": phase,
            "node_index": node_index,
            "completed_nodes": completed_nodes,
            "total_nodes": total_nodes,
            "progress_percent": progress_percent,
            "feedback_count": feedback_count,
            "started_at": started_at,
            "updated_at": _utc_iso(),
            "node_order": order,
        }
        if error:
            payload["error"] = error[:500]
        path = _process_progress_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass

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
    item_count = len(state.get("clean_feedbacks") or state.get("feedbacks") or [])
    _write_process_progress(state, "running", node=node, phase="node_started")
    _debug_log(f"START node={node} items={item_count}")
    try:
        result = fn()
        elapsed = time.perf_counter() - t0
        result[f"timing_{node}"] = elapsed
        _write_process_progress(state, "running", node=node, phase="node_completed")
        _debug_log(f"END   node={node} elapsed={elapsed:.3f}s keys={list(result.keys())}")
        return result
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        _debug_log(f"ERROR node={node} elapsed={elapsed:.3f}s type={type(exc).__name__} error={exc}")
        _write_process_progress(state, "running", node=node, phase="node_failed", error=str(exc))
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

    # Fan-in: sentiment + topic_intent → aggregation
    # (conversation, multimodal, embedding run independently in background)
    workflow.add_edge(["sentiment", "topic_intent"], "aggregation")

    # Terminal nodes → END (they produce side effects, not pipeline input)
    workflow.add_edge("conversation", END)
    workflow.add_edge("multimodal", END)
    workflow.add_edge("embedding", END)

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

def _persist_pipeline_state(state: InsightState, db: Any) -> str:
    """Persist all pipeline state into the database in one transaction.

    Writes to all P0+P1 tables: pipeline_runs, pipeline_stages, feedbacks,
    sentiment_results, topic_results, embedding_vectors, trend_results,
    root_cause_results, reasoning_traces, benchmark_results, aggregation_results,
    synthesis_results, role_views, alerts, data_quality_reports, competitive_intel,
    response_suggestions.

    Parameters
    ----------
    state : InsightState
        Final pipeline state after all nodes have executed.
    db : DatabaseManager
        The database manager instance.

    Returns
    -------
    str
        The run_id of the persisted pipeline run.
    """
    if not DB_AVAILABLE:
        return ""

    run_id = generate_run_id()

    with db.connect() as conn:
        # --- Pipeline run record ---
        total_fb = len(state.get("feedbacks", []))
        clean_fb = len(state.get("clean_feedbacks", []))
        error_count = len(state.get("errors", []))
        pipeline_run = PipelineRun(
            run_id=run_id,
            status="completed",
            pipeline_version=state.get("pipeline_version", PIPELINE_VERSION),
            total_feedbacks=total_fb,
            clean_feedbacks=clean_fb,
            error_count=error_count,
            errors=json.dumps(state.get("errors", []), ensure_ascii=False),
            summary=json.dumps({"nodes_executed": len(state.get("timings", {}))}, ensure_ascii=False),
            started_at=None,  # would need to capture from pipeline start
            finished_at=None,
        )
        pipeline_run_id = db.pipeline.create(conn, pipeline_run)

        # --- Pipeline stages ---
        timings = state.get("timings", {})
        errors_by_stage: dict[str, int] = {}
        for err in state.get("errors", []):
            node = err.get("node", err.get("stage", "unknown"))
            errors_by_stage[node] = errors_by_stage.get(node, 0) + 1

        stage_models: list[PipelineStage] = []
        agent_perf_models: list[AgentPerformance] = []
        # Reverse-map timing keys: the state uses "timing_<node>" keys
        # We store them as stage_name with timing
        for timing_key, elapsed_sec in timings.items():
            stage_name = timing_key.replace("timing_", "")
            stage_models.append(PipelineStage(
                pipeline_run_id=pipeline_run_id,
                stage_name=stage_name,
                agent_name=stage_name,
                status="completed",
                duration_ms=elapsed_sec * 1000,
                items_processed=clean_fb if stage_name == "data_quality" else clean_fb,
                error_message=None,
                metadata="{}",
                started_at=None,
                finished_at=None,
            ))
            # Also create AgentPerformance record
            agent_perf_models.append(AgentPerformance(
                pipeline_run_id=pipeline_run_id,
                agent_name=stage_name,
                stage_name=stage_name,
                duration_ms=elapsed_sec * 1000,
                items_processed=clean_fb,
                error_count=errors_by_stage.get(stage_name, 0),
                metadata={"pipeline_version": state.get("pipeline_version", PIPELINE_VERSION)},
            ))
        if stage_models:
            db.pipeline.add_stages_batch(conn, stage_models)
        if agent_perf_models:
            db.agent_performance.insert_batch(conn, agent_perf_models)

        # --- Feedbacks ---
        all_feedbacks = state.get("feedbacks", [])
        clean_feedbacks = state.get("clean_feedbacks", [])
        clean_ids = set()
        fb_models: list[Feedback] = []
        for fb in all_feedbacks:
            is_clean = fb in clean_feedbacks
            if is_clean:
                clean_ids.add(fb.get("feedback_id", ""))
            fb_models.append(Feedback(
                feedback_id=fb.get("feedback_id", ""),
                source=fb.get("source", "unknown"),
                channel_type=fb.get("channel_type", "review"),
                brand=fb.get("brand", "Guardian"),
                product_category=fb.get("product_category", "unknown"),
                product_name=fb.get("product_name"),
                campaign=fb.get("campaign"),
                raw_text=fb.get("raw_text", fb.get("text", "")),
                rating=fb.get("rating"),
                timestamp=fb.get("timestamp", ""),
                is_spike_event=fb.get("is_spike_event", 0),
                data_origin=fb.get("data_origin", "unknown"),
                is_escalated=fb.get("is_escalated", 0),
                is_followup_of=fb.get("is_followup_of", ""),
                csat_score=fb.get("csat_score"),
                handling_time_minutes=fb.get("handling_time_minutes"),
                metadata=fb.get("metadata", {}),
                pipeline_run_id=pipeline_run_id,
            ))
        if fb_models:
            db.feedbacks.insert_batch(conn, fb_models)

        # --- Sentiment results ---
        sentiment_models: list[SentimentResult] = []
        for sr in state.get("sentiment_results", []):
            sentiment_models.append(SentimentResult(
                feedback_id=sr.get("feedback_id", ""),
                overall_sentiment=sr.get("overall_sentiment", "neutral"),
                overall_confidence=float(sr.get("overall_confidence", 0.0)),
                aspects=json.dumps(sr.get("aspects", []), ensure_ascii=False),
                emotion=sr.get("emotion"),
                urgency=json.dumps(sr.get("urgency", {}), ensure_ascii=False),
                competitor_mention=json.dumps(sr.get("competitor_mention"), ensure_ascii=False) if sr.get("competitor_mention") else None,
                sentiment_shift=json.dumps(sr.get("sentiment_shift"), ensure_ascii=False) if sr.get("sentiment_shift") else None,
                method=sr.get("method", "llm"),
                pipeline_run_id=pipeline_run_id,
            ))
        if sentiment_models:
            db.sentiment.insert_batch(conn, sentiment_models)

        # --- Topic results ---
        topic_models: list[TopicResult] = []
        for tr in state.get("topic_results", []):
            topic_models.append(TopicResult(
                feedback_id=tr.get("feedback_id", ""),
                primary_topic=tr.get("primary_topic", "unknown"),
                topics=json.dumps(tr.get("topics", []), ensure_ascii=False),
                intent=json.dumps(tr.get("intent"), ensure_ascii=False) if tr.get("intent") else None,
                confidence=float(tr.get("confidence", 0.0)),
                method=tr.get("method", "llm"),
                pipeline_run_id=pipeline_run_id,
            ))
        if topic_models:
            db.topics.insert_batch(conn, topic_models)

        # --- Embedding vectors (from SemanticIndex) ---
        embedding_index = state.get("embedding_index")
        if embedding_index is not None and hasattr(embedding_index, "vectors"):
            emb_models: list[EmbeddingVector] = []
            vectors = getattr(embedding_index, "vectors", None)
            indexed_feedbacks = list(getattr(embedding_index, "feedbacks", []) or [])

            if vectors is not None and indexed_feedbacks:
                # SemanticIndex stores vectors as a matrix aligned by row with
                # embedding_index.feedbacks. Older persistence code expected a
                # dict, which fails for numpy.ndarray.
                row_count = min(len(indexed_feedbacks), len(vectors))
                for idx in range(row_count):
                    feedback = indexed_feedbacks[idx]
                    vector = vectors[idx]
                    feedback_id = feedback.get("feedback_id") or feedback.get("id") or idx
                    vector_list = vector.tolist() if hasattr(vector, "tolist") else list(vector)
                    emb_models.append(EmbeddingVector(
                        feedback_id=str(feedback_id),
                        vector=vector_list,
                        dimension=len(vector_list),
                        model_name=getattr(embedding_index, "model_name", "paraphrase-multilingual-MiniLM-L12-v2"),
                        pipeline_run_id=pipeline_run_id,
                    ))
            if emb_models:
                db.embeddings.insert_batch(conn, emb_models)

        # --- Trend results ---
        trend_models: list[TrendResult] = []
        for t in state.get("trends", []):
            trend_models.append(TrendResult(
                topic=t.get("topic", ""),
                period=t.get("period", "30d"),
                z_score=t.get("z_score"),
                direction=t.get("direction"),
                magnitude=float(t.get("magnitude", 0.0)),
                is_emerging=1 if t.get("is_emerging") else 0,
                details=json.dumps(t.get("details", {}), ensure_ascii=False),
                pipeline_run_id=pipeline_run_id,
            ))
        if trend_models:
            db.trends.insert_batch(conn, trend_models)

        # --- Root cause results + reasoning traces ---
        root_cause_models: list[RootCauseResult] = []
        reasoning_models: list[ReasoningTrace] = []
        for rc in state.get("root_causes", []):
            # Hypothesis is at rc["root_causes"][0]["hypothesis"] (nested)
            # Backward-compat flat key: rc["root_cause_hypothesis"]
            nested_rc = (rc.get("root_causes") or [{}])[0]
            root_cause_models.append(RootCauseResult(
                topic=rc.get("topic", ""),
                hypothesis=rc.get("root_cause_hypothesis") or nested_rc.get("hypothesis", ""),
                confidence=rc.get("confidence", "medium"),
                evidence=json.dumps(nested_rc.get("evidence", {}), ensure_ascii=False),
                causal_chain=json.dumps(rc.get("causal_chain"), ensure_ascii=False) if rc.get("causal_chain") else None,
                resolution=json.dumps(rc.get("resolution"), ensure_ascii=False) if rc.get("resolution") else None,
                impact_estimation=json.dumps(rc.get("impact_estimation"), ensure_ascii=False) if rc.get("impact_estimation") else None,
                source_distribution=json.dumps(rc.get("source_distribution"), ensure_ascii=False) if rc.get("source_distribution") else None,
                category_distribution=json.dumps(rc.get("category_distribution"), ensure_ascii=False) if rc.get("category_distribution") else None,
                confidence_reasoning=rc.get("confidence_reasoning"),
                suggested_investigation=rc.get("suggested_investigation"),
                llm_model=rc.get("llm_model"),
                supporting_evidence_ids=json.dumps(rc.get("supporting_evidence_ids", []), ensure_ascii=False),
                pipeline_run_id=pipeline_run_id,
            ))
        if root_cause_models:
            rc_ids = db.root_causes.insert_batch(conn, root_cause_models)
            # Persist reasoning traces (one per root cause result)
            for rc_model, rc_id in zip(root_cause_models, rc_ids):
                if rc_model.confidence_reasoning or rc_model.suggested_investigation:
                    reasoning_models.append(ReasoningTrace(
                        root_cause_id=rc_id,
                        confidence_reasoning=rc_model.confidence_reasoning or "",
                        suggested_investigation=rc_model.suggested_investigation or "",
                        llm_model=rc_model.llm_model or "",
                        raw_llm_response="",
                    ))
            if reasoning_models:
                for rt in reasoning_models:
                    db.reasoning.insert(conn, rt)

        # --- Benchmark results ---
        benchmark_models: list[BenchmarkResult] = []
        for b in state.get("benchmark", []):
            benchmark_models.append(BenchmarkResult(
                category=b.get("category", ""),
                guardian_score=b.get("guardian_score"),
                competitor_scores=json.dumps(b.get("competitor_scores", {}), ensure_ascii=False),
                significance=json.dumps(b.get("significance"), ensure_ascii=False) if b.get("significance") else None,
                period=b.get("period", "30d"),
                pipeline_run_id=pipeline_run_id,
            ))
        if benchmark_models:
            db.benchmarks.insert_batch(conn, benchmark_models)

        # --- Aggregation results ---
        aggregated = state.get("aggregated", {})
        if aggregated:
            agg_model = AggregationResult(
                summary=json.dumps(aggregated.get("summary", {}), ensure_ascii=False),
                by_topic=json.dumps(aggregated.get("by_topic", []), ensure_ascii=False),
                by_source=json.dumps(aggregated.get("by_source", []), ensure_ascii=False),
                by_channel=json.dumps(aggregated.get("by_channel", []), ensure_ascii=False),
                cross_source=json.dumps(aggregated.get("cross_source"), ensure_ascii=False) if aggregated.get("cross_source") else None,
                pipeline_run_id=pipeline_run_id,
            )
            db.aggregation.save(conn, agg_model)

        # --- Synthesis results ---
        synthesis = state.get("synthesis", {})
        if synthesis:
            db.synthesis.save(conn, SynthesisResult(
                dashboard_data=synthesis.get("dashboard_data", {}),
                executive_summary=synthesis.get("executive_summary"),
                kpis=synthesis.get("kpis", {}),
                pipeline_run_id=pipeline_run_id,
            ))

            # Role views
            role_views = synthesis.get("role_views", [])
            if role_views:
                rv_models = []
                for rv in role_views:
                    rv_models.append(RoleView(
                        role_name=rv.get("role_name", ""),
                        view_data=rv.get("view_data", {}),
                        pipeline_run_id=pipeline_run_id,
                    ))
                db.synthesis.save_role_views(conn, rv_models)

            # Executive summary (historical)
            if synthesis.get("executive_summary"):
                db.synthesis.save_executive_summary(conn, ExecutiveSummary(
                    summary_text=synthesis["executive_summary"],
                    period_start=synthesis.get("period_start"),
                    period_end=synthesis.get("period_end"),
                    key_findings=json.dumps(synthesis.get("key_findings", []), ensure_ascii=False),
                    pipeline_run_id=pipeline_run_id,
                ))

        # --- Alerts ---
        alerting_results = state.get("alerting_results", {})
        if alerting_results:
            alert_list = alerting_results.get("alerts", alerting_results.get("triggered_alerts", []))
            alert_models: list[Alert] = []
            for al in alert_list:
                alert_models.append(Alert(
                    alert_id=al.get("alert_id", generate_alert_id()),
                    alert_type=al.get("alert_type", al.get("type", "unknown")),
                    severity=al.get("severity", "medium"),
                    title=al.get("title", ""),
                    description=al.get("description", ""),
                    status=al.get("status", "active"),
                    source_data=json.dumps(al, ensure_ascii=False),
                    acknowledged_by=None,
                    acknowledged_at=None,
                    resolved_by=None,
                    resolved_at=None,
                    resolution_note=None,
                    is_false_positive=0,
                    pipeline_run_id=pipeline_run_id,
                ))
                # Link feedbacks to alerts
                linked_ids = al.get("linked_feedback_ids", al.get("feedback_ids", []))
                if isinstance(linked_ids, list):
                    for fid in linked_ids[:50]:  # cap at 50 per alert
                        db.alerts.link_feedback(conn, alert_models[-1].alert_id, str(fid))
            if alert_models:
                db.alerts.create_batch(conn, alert_models)

        # --- Data quality report ---
        quality_report = state.get("quality_report", {})
        if quality_report:
            dq = DataQualityReport(
                pipeline_run_id=pipeline_run_id,
                input_count=quality_report.get("input_count", 0),
                output_count=quality_report.get("output_count", 0),
                duplicates_removed=quality_report.get("duplicates_removed", 0),
                near_duplicates_removed=quality_report.get("near_duplicates_removed", 0),
                spam_flagged=quality_report.get("spam_flagged", 0),
                spam_removed=quality_report.get("spam_removed", 0),
                pii_hits=quality_report.get("pii_hits", 0),
                teencode_replacements=quality_report.get("teencode_replacements", 0),
                normalization_errors=quality_report.get("normalization_errors", 0),
                pipeline_latency_ms=quality_report.get("pipeline_latency_ms", 0.0),
                dedup_rate_pct=quality_report.get("dedup_rate_pct", 0.0),
                spam_rate_pct=quality_report.get("spam_rate_pct", 0.0),
                stage_details=json.dumps(quality_report.get("stage_details", {}), ensure_ascii=False),
            )
            db.data_quality.save(conn, dq)

        # --- Competitive intelligence ---
        comp_intel = state.get("competitive_intel", {})
        if comp_intel:
            db.competitive.save(conn, CompetitiveIntel(
                pipeline_run_id=pipeline_run_id,
                category_insights=json.dumps(comp_intel.get("category_insights", []), ensure_ascii=False),
                strategic_recommendations=json.dumps(comp_intel.get("strategic_recommendations", []), ensure_ascii=False),
                executive_narrative=comp_intel.get("executive_narrative"),
                threats=json.dumps(comp_intel.get("threats", []), ensure_ascii=False),
                source=comp_intel.get("source", "heuristic"),
            ))

        # --- Response suggestions ---
        response_suggs = state.get("response_suggestions", [])
        if response_suggs:
            rs_models = []
            for rs in response_suggs:
                rs_models.append(ResponseSuggestion(
                    pipeline_run_id=pipeline_run_id,
                    topic=rs.get("topic", ""),
                    template_text=rs.get("template_text", ""),
                    suggested_actions=json.dumps(rs.get("suggested_actions", []), ensure_ascii=False),
                    confidence=float(rs.get("confidence", 0.0)),
                    target_role=rs.get("target_role", "customer_service"),
                ))
            db.responses.insert_batch(conn, rs_models)

    return run_id


def run_insight_pipeline(
    feedbacks: list[dict[str, Any]] | None = None,
    limit: int | None = None,
    skip_quality: bool = False,
    skip_embedding: bool = False,
    skip_alerting: bool = False,
    db: Any = None,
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
    pipeline_t0 = time.perf_counter()
    if feedbacks is not None:
        input_feedbacks = _normalize_input_feedbacks(feedbacks)
    else:
        input_feedbacks = load_demo_feedbacks(limit=limit)
    _debug_log(f"Loaded feedbacks={len(input_feedbacks)} limit={limit}")

    state: InsightState = {
        "feedbacks": input_feedbacks,
        "errors": [],
        "timings": {},
        "pipeline_version": PIPELINE_VERSION,
        "progress_started_at": _utc_iso(),
        "progress_node_order": PIPELINE_NODE_ORDER,
        "progress_completed_nodes": 0,
    }

    _write_process_progress(state, "running", phase="pipeline_started")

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

    _debug_log("Node sequence=" + ",".join(n.__name__.replace("_node", "") for n in node_sequence))

    # Execute sequentially
    for node in node_sequence:
        result = node(state)
        timings = dict(state.get("timings", {}))
        for key, value in result.items():
            if key.startswith("timing_"):
                timings[key.replace("timing_", "")] = float(value)
        state.update(result)
        state["timings"] = timings

    state["total_elapsed"] = time.perf_counter() - pipeline_t0
    _write_process_progress(state, "completed", phase="pipeline_completed")
    _debug_log(f"Pipeline completed total_elapsed={state['total_elapsed']:.3f}s errors={len(state.get('errors', []))}")

    # Persist to database (if available)
    if db is not None:
        try:
            state["pipeline_run_id"] = _persist_pipeline_state(state, db)
        except Exception as exc:
            import traceback as _tb
            _tb.print_exc(file=sys.stderr)
            state.setdefault("errors", []).append({
                "node": "persistence",
                "error": str(exc),
                "type": type(exc).__name__,
            })

    return state


def run_pipeline_with_graph(
    feedbacks: list[dict[str, Any]] | None = None,
    limit: int | None = None,
    db: Any = None,
) -> InsightState:
    """Run via LangGraph compiled DAG. Falls back to sequential if LangGraph unavailable."""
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
            "progress_started_at": _utc_iso(),
            "progress_node_order": PIPELINE_NODE_ORDER,
            "progress_completed_nodes": 0,
        }
        _write_process_progress(initial_state, "running", phase="pipeline_started")
        try:
            state: InsightState = graph.invoke(initial_state)
            _write_process_progress(state, "completed", phase="pipeline_completed")
        except Exception as exc:
            _write_process_progress(initial_state, "failed", phase="pipeline_failed", error=str(exc))
            raise

        if db is not None:
            try:
                state["pipeline_run_id"] = _persist_pipeline_state(state, db)
            except Exception as exc:
                import traceback as _tb
                _tb.print_exc(file=sys.stderr)
                state.setdefault("errors", []).append({
                    "node": "persistence",
                    "error": str(exc),
                    "type": type(exc).__name__,
                })

        return state

    return run_insight_pipeline(feedbacks, limit, db=db)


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
    parser.add_argument("--debug", action="store_true", help="Print live debug progress to stderr.")
    args = parser.parse_args()

    if args.debug:
        os.environ["VOC_DEBUG"] = "true"

    total_t0 = time.perf_counter()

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

    if args.timings or args.debug:
        timings = result.get("timings", {})
        print("\n--- Node Timings ---", file=sys.stderr, flush=True)
        for node, elapsed in timings.items():
            print(f"  {node}: {elapsed:.4f}s", file=sys.stderr, flush=True)
        total = sum(timings.values())
        wall = time.perf_counter() - total_t0
        print(f"  TOTAL_NODE: {total:.4f}s", file=sys.stderr, flush=True)
        print(f"  TOTAL_WALL: {wall:.4f}s", file=sys.stderr, flush=True)
