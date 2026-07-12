"""Data models for the VoC Platform database layer.

Lightweight dataclasses — no ORM dependency.
Every model has to_dict() → SQLite row and from_dict() ← SQLite row.
JSON fields are stored as TEXT; serialization is the repository's job.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


# ---------------------------------------------------------------------------
# Layer 1: Data Ingestion
# ---------------------------------------------------------------------------

@dataclass
class FeedbackSource:
    """Registry entry for a feedback channel."""
    source_name: str
    display_name: str
    channel_type: str = "review"
    is_active: bool = True
    config: dict[str, Any] | None = None
    id: int | None = None
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_name": self.source_name,
            "display_name": self.display_name,
            "channel_type": self.channel_type,
            "is_active": 1 if self.is_active else 0,
            "config": json.dumps(self.config, ensure_ascii=False) if self.config else None,
            "created_at": self.created_at or datetime.now().isoformat(),
            "updated_at": self.updated_at or datetime.now().isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> FeedbackSource:
        config = d.get("config")
        return cls(
            id=d.get("id"),
            source_name=d["source_name"],
            display_name=d["display_name"],
            channel_type=d.get("channel_type", "review"),
            is_active=bool(d.get("is_active", 1)),
            config=json.loads(config) if config and isinstance(config, str) else config,
            created_at=d.get("created_at", ""),
            updated_at=d.get("updated_at", ""),
        )


@dataclass
class Feedback:
    """Normalized feedback item (matches normalize_to_schema() output)."""
    feedback_id: str
    source: str
    raw_text: str
    timestamp: str
    brand: str = "Guardian"
    channel_type: str = "review"
    product_category: str = "unknown"
    product_name: str | None = None
    campaign: str | None = None
    rating: float | None = None
    is_spike_event: bool = False
    data_origin: str = "unknown"
    is_escalated: bool = False
    is_followup_of: str | None = None
    csat_score: float | None = None
    handling_time_minutes: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    pipeline_run_id: int | None = None
    id: int | None = None
    ingested_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "feedback_id": self.feedback_id,
            "source": self.source,
            "channel_type": self.channel_type,
            "brand": self.brand,
            "product_category": self.product_category,
            "product_name": self.product_name,
            "campaign": self.campaign,
            "raw_text": self.raw_text,
            "rating": self.rating,
            "timestamp": self.timestamp,
            "is_spike_event": 1 if self.is_spike_event else 0,
            "data_origin": self.data_origin,
            "is_escalated": 1 if self.is_escalated else 0,
            "is_followup_of": self.is_followup_of,
            "csat_score": self.csat_score,
            "handling_time_minutes": self.handling_time_minutes,
            "metadata": json.dumps(self.metadata, ensure_ascii=False),
            "pipeline_run_id": self.pipeline_run_id,
            "ingested_at": self.ingested_at or datetime.now().isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Feedback:
        meta = d.get("metadata", "{}")
        return cls(
            id=d.get("id"),
            feedback_id=d["feedback_id"],
            source=d["source"],
            raw_text=d.get("raw_text", ""),
            timestamp=d.get("timestamp", ""),
            brand=d.get("brand", "Guardian"),
            channel_type=d.get("channel_type", "review"),
            product_category=d.get("product_category", "unknown"),
            product_name=d.get("product_name"),
            campaign=d.get("campaign"),
            rating=d.get("rating"),
            is_spike_event=bool(d.get("is_spike_event", 0)),
            data_origin=d.get("data_origin", "unknown"),
            is_escalated=bool(d.get("is_escalated", 0)),
            is_followup_of=d.get("is_followup_of"),
            csat_score=d.get("csat_score"),
            handling_time_minutes=d.get("handling_time_minutes"),
            metadata=json.loads(meta) if isinstance(meta, str) else (meta or {}),
            pipeline_run_id=d.get("pipeline_run_id"),
            ingested_at=d.get("ingested_at", ""),
        )


# ---------------------------------------------------------------------------
# Layer 2: Pipeline Orchestration
# ---------------------------------------------------------------------------

@dataclass
class PipelineRun:
    """One pipeline execution."""
    run_id: str
    status: str = "queued"
    pipeline_version: str = "2.0.0"
    total_feedbacks: int = 0
    clean_feedbacks: int = 0
    error_count: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] | None = None
    started_at: str = ""
    finished_at: str = ""
    id: int | None = None
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "pipeline_version": self.pipeline_version,
            "total_feedbacks": self.total_feedbacks,
            "clean_feedbacks": self.clean_feedbacks,
            "error_count": self.error_count,
            "errors": json.dumps(self.errors, ensure_ascii=False),
            "summary": json.dumps(self.summary, ensure_ascii=False) if self.summary else None,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "created_at": self.created_at or datetime.now().isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> PipelineRun:
        errs = d.get("errors", "[]")
        summary = d.get("summary")
        return cls(
            id=d.get("id"),
            run_id=d["run_id"],
            status=d.get("status", "queued"),
            pipeline_version=d.get("pipeline_version", "2.0.0"),
            total_feedbacks=int(d.get("total_feedbacks", 0)),
            clean_feedbacks=int(d.get("clean_feedbacks", 0)),
            error_count=int(d.get("error_count", 0)),
            errors=json.loads(errs) if isinstance(errs, str) else (errs or []),
            summary=json.loads(summary) if isinstance(summary, str) else summary,
            started_at=d.get("started_at", ""),
            finished_at=d.get("finished_at", ""),
            created_at=d.get("created_at", ""),
        )


@dataclass
class PipelineStage:
    """Individual stage timing/status within a pipeline run."""
    pipeline_run_id: int
    stage_name: str
    status: str = "pending"
    agent_name: str | None = None
    duration_ms: float | None = None
    items_processed: int = 0
    error_message: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    started_at: str = ""
    finished_at: str = ""
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "pipeline_run_id": self.pipeline_run_id,
            "stage_name": self.stage_name,
            "agent_name": self.agent_name,
            "status": self.status,
            "duration_ms": self.duration_ms,
            "items_processed": self.items_processed,
            "error_message": self.error_message,
            "metadata": json.dumps(self.metadata, ensure_ascii=False),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> PipelineStage:
        meta = d.get("metadata", "{}")
        return cls(
            id=d.get("id"),
            pipeline_run_id=d["pipeline_run_id"],
            stage_name=d["stage_name"],
            status=d.get("status", "pending"),
            agent_name=d.get("agent_name"),
            duration_ms=d.get("duration_ms"),
            items_processed=int(d.get("items_processed", 0)),
            error_message=d.get("error_message"),
            metadata=json.loads(meta) if isinstance(meta, str) else (meta or {}),
            started_at=d.get("started_at", ""),
            finished_at=d.get("finished_at", ""),
        )


# ---------------------------------------------------------------------------
# Layer 3: Agent Results
# ---------------------------------------------------------------------------

@dataclass
class SentimentResult:
    """Per-feedback sentiment classification."""
    feedback_id: str
    pipeline_run_id: int
    overall_sentiment: str = "neutral"
    overall_confidence: float = 0.0
    aspects: list[dict[str, Any]] = field(default_factory=list)
    emotion: str | None = None
    urgency: dict[str, Any] = field(default_factory=dict)
    competitor_mention: dict[str, Any] | None = None
    sentiment_shift: dict[str, Any] | None = None
    method: str = "llm"
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "feedback_id": self.feedback_id,
            "pipeline_run_id": self.pipeline_run_id,
            "overall_sentiment": self.overall_sentiment,
            "overall_confidence": self.overall_confidence,
            "aspects": json.dumps(self.aspects, ensure_ascii=False),
            "emotion": self.emotion,
            "urgency": json.dumps(self.urgency, ensure_ascii=False),
            "competitor_mention": json.dumps(self.competitor_mention, ensure_ascii=False) if self.competitor_mention else None,
            "sentiment_shift": json.dumps(self.sentiment_shift, ensure_ascii=False) if self.sentiment_shift else None,
            "method": self.method,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SentimentResult:
        aspects = d.get("aspects", "[]")
        urgency = d.get("urgency", "{}")
        comp = d.get("competitor_mention")
        shift = d.get("sentiment_shift")
        return cls(
            id=d.get("id"),
            feedback_id=d["feedback_id"],
            pipeline_run_id=d["pipeline_run_id"],
            overall_sentiment=d.get("overall_sentiment", "neutral"),
            overall_confidence=float(d.get("overall_confidence", 0.0)),
            aspects=json.loads(aspects) if isinstance(aspects, str) else (aspects or []),
            emotion=d.get("emotion"),
            urgency=json.loads(urgency) if isinstance(urgency, str) else (urgency or {}),
            competitor_mention=json.loads(comp) if isinstance(comp, str) else comp,
            sentiment_shift=json.loads(shift) if isinstance(shift, str) else shift,
            method=d.get("method", "llm"),
        )


@dataclass
class TopicResult:
    """Per-feedback topic/intent classification."""
    feedback_id: str
    pipeline_run_id: int
    primary_topic: str = ""
    topics: list[dict[str, Any]] = field(default_factory=list)
    intent: str | None = None
    confidence: float = 0.0
    method: str = "llm"
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "feedback_id": self.feedback_id,
            "pipeline_run_id": self.pipeline_run_id,
            "primary_topic": self.primary_topic,
            "topics": json.dumps(self.topics, ensure_ascii=False),
            "intent": self.intent,
            "confidence": self.confidence,
            "method": self.method,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TopicResult:
        topics = d.get("topics", "[]")
        return cls(
            id=d.get("id"),
            feedback_id=d["feedback_id"],
            pipeline_run_id=d["pipeline_run_id"],
            primary_topic=d.get("primary_topic", ""),
            topics=json.loads(topics) if isinstance(topics, str) else (topics or []),
            intent=d.get("intent"),
            confidence=float(d.get("confidence", 0.0)),
            method=d.get("method", "llm"),
        )


@dataclass
class EmbeddingVector:
    """Per-feedback vector embedding (MiniLM-L12-v2, 384-dim)."""
    feedback_id: str
    pipeline_run_id: int
    vector: list[float] = field(default_factory=list)
    dimension: int = 384
    model_name: str = "paraphrase-multilingual-MiniLM-L12-v2"
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "feedback_id": self.feedback_id,
            "pipeline_run_id": self.pipeline_run_id,
            "vector": json.dumps(self.vector),
            "dimension": self.dimension,
            "model_name": self.model_name,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> EmbeddingVector:
        vec = d.get("vector", "[]")
        return cls(
            id=d.get("id"),
            feedback_id=d["feedback_id"],
            pipeline_run_id=d["pipeline_run_id"],
            vector=json.loads(vec) if isinstance(vec, str) else (vec or []),
            dimension=int(d.get("dimension", 384)),
            model_name=d.get("model_name", "paraphrase-multilingual-MiniLM-L12-v2"),
        )


@dataclass
class TrendResult:
    """Trend analysis result (z_score-based)."""
    topic: str
    pipeline_run_id: int
    period: str = "30d"
    z_score: float | None = None
    direction: str | None = None
    magnitude: float = 0.0
    is_emerging: bool = False
    details: dict[str, Any] = field(default_factory=dict)
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "pipeline_run_id": self.pipeline_run_id,
            "period": self.period,
            "z_score": self.z_score,
            "direction": self.direction,
            "magnitude": self.magnitude,
            "is_emerging": 1 if self.is_emerging else 0,
            "details": json.dumps(self.details, ensure_ascii=False),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TrendResult:
        details = d.get("details", "{}")
        return cls(
            id=d.get("id"),
            topic=d["topic"],
            pipeline_run_id=d["pipeline_run_id"],
            period=d.get("period", "30d"),
            z_score=d.get("z_score"),
            direction=d.get("direction"),
            magnitude=float(d.get("magnitude", 0.0)),
            is_emerging=bool(d.get("is_emerging", 0)),
            details=json.loads(details) if isinstance(details, str) else (details or {}),
        )


@dataclass
class RootCauseResult:
    """Root cause analysis with LLM reasoning preserved."""
    topic: str
    pipeline_run_id: int
    hypothesis: str = ""
    confidence: str = "medium"
    evidence: dict[str, Any] = field(default_factory=dict)
    causal_chain: list[dict[str, Any]] = field(default_factory=list)
    resolution: dict[str, Any] = field(default_factory=dict)
    impact_estimation: dict[str, Any] = field(default_factory=dict)
    source_distribution: dict[str, int] = field(default_factory=dict)
    category_distribution: dict[str, int] = field(default_factory=dict)
    confidence_reasoning: str = ""
    suggested_investigation: str = ""
    llm_model: str = ""
    supporting_evidence_ids: list[str] = field(default_factory=list)
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "pipeline_run_id": self.pipeline_run_id,
            "hypothesis": self.hypothesis,
            "confidence": self.confidence,
            "evidence": json.dumps(self.evidence, ensure_ascii=False),
            "causal_chain": json.dumps(self.causal_chain, ensure_ascii=False),
            "resolution": json.dumps(self.resolution, ensure_ascii=False),
            "impact_estimation": json.dumps(self.impact_estimation, ensure_ascii=False),
            "source_distribution": json.dumps(self.source_distribution, ensure_ascii=False),
            "category_distribution": json.dumps(self.category_distribution, ensure_ascii=False),
            "confidence_reasoning": self.confidence_reasoning,
            "suggested_investigation": self.suggested_investigation,
            "llm_model": self.llm_model,
            "supporting_evidence_ids": json.dumps(self.supporting_evidence_ids, ensure_ascii=False),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> RootCauseResult:
        def _json_load(val: Any, default: Any) -> Any:
            return json.loads(val) if isinstance(val, str) else (val or default)

        return cls(
            id=d.get("id"),
            topic=d["topic"],
            pipeline_run_id=d["pipeline_run_id"],
            hypothesis=d.get("hypothesis", ""),
            confidence=d.get("confidence", "medium"),
            evidence=_json_load(d.get("evidence"), {}),
            causal_chain=_json_load(d.get("causal_chain"), []),
            resolution=_json_load(d.get("resolution"), {}),
            impact_estimation=_json_load(d.get("impact_estimation"), {}),
            source_distribution=_json_load(d.get("source_distribution"), {}),
            category_distribution=_json_load(d.get("category_distribution"), {}),
            confidence_reasoning=d.get("confidence_reasoning", ""),
            suggested_investigation=d.get("suggested_investigation", ""),
            llm_model=d.get("llm_model", ""),
            supporting_evidence_ids=_json_load(d.get("supporting_evidence_ids"), []),
        )


@dataclass
class BenchmarkResult:
    """Competitive benchmarking metric."""
    category: str
    pipeline_run_id: int
    guardian_score: float | None = None
    competitor_scores: dict[str, float] = field(default_factory=dict)
    significance: dict[str, Any] | None = None
    period: str = "30d"
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "pipeline_run_id": self.pipeline_run_id,
            "guardian_score": self.guardian_score,
            "competitor_scores": json.dumps(self.competitor_scores, ensure_ascii=False),
            "significance": json.dumps(self.significance, ensure_ascii=False) if self.significance else None,
            "period": self.period,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> BenchmarkResult:
        scores = d.get("competitor_scores", "{}")
        sig = d.get("significance")
        return cls(
            id=d.get("id"),
            category=d["category"],
            pipeline_run_id=d["pipeline_run_id"],
            guardian_score=d.get("guardian_score"),
            competitor_scores=json.loads(scores) if isinstance(scores, str) else (scores or {}),
            significance=json.loads(sig) if isinstance(sig, str) else sig,
            period=d.get("period", "30d"),
        )


@dataclass
class AggregationResult:
    """Cross-source aggregation output."""
    pipeline_run_id: int
    summary: dict[str, Any] = field(default_factory=dict)
    by_topic: list[dict[str, Any]] = field(default_factory=list)
    by_source: list[dict[str, Any]] = field(default_factory=list)
    by_channel: list[dict[str, Any]] = field(default_factory=list)
    cross_source: dict[str, Any] | None = None
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "pipeline_run_id": self.pipeline_run_id,
            "summary": json.dumps(self.summary, ensure_ascii=False),
            "by_topic": json.dumps(self.by_topic, ensure_ascii=False),
            "by_source": json.dumps(self.by_source, ensure_ascii=False),
            "by_channel": json.dumps(self.by_channel, ensure_ascii=False),
            "cross_source": json.dumps(self.cross_source, ensure_ascii=False) if self.cross_source else None,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> AggregationResult:
        def _jl(val: Any, default: Any) -> Any:
            return json.loads(val) if isinstance(val, str) else (val or default)

        return cls(
            id=d.get("id"),
            pipeline_run_id=d["pipeline_run_id"],
            summary=_jl(d.get("summary"), {}),
            by_topic=_jl(d.get("by_topic"), []),
            by_source=_jl(d.get("by_source"), []),
            by_channel=_jl(d.get("by_channel"), []),
            cross_source=_jl(d.get("cross_source"), None),
        )


# ---------------------------------------------------------------------------
# Layer 4: Synthesis & Dashboard
# ---------------------------------------------------------------------------

@dataclass
class SynthesisResult:
    """Unified dashboard-ready view."""
    pipeline_run_id: int
    dashboard_data: dict[str, Any] = field(default_factory=dict)
    executive_summary: str = ""
    kpis: dict[str, Any] = field(default_factory=dict)
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "pipeline_run_id": self.pipeline_run_id,
            "dashboard_data": json.dumps(self.dashboard_data, ensure_ascii=False),
            "executive_summary": self.executive_summary,
            "kpis": json.dumps(self.kpis, ensure_ascii=False),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SynthesisResult:
        dd = d.get("dashboard_data", "{}")
        kpis = d.get("kpis", "{}")
        return cls(
            id=d.get("id"),
            pipeline_run_id=d["pipeline_run_id"],
            dashboard_data=json.loads(dd) if isinstance(dd, str) else (dd or {}),
            executive_summary=d.get("executive_summary", ""),
            kpis=json.loads(kpis) if isinstance(kpis, str) else (kpis or {}),
        )


@dataclass
class ExecutiveSummary:
    """Historical executive brief."""
    pipeline_run_id: int
    summary_text: str = ""
    period_start: str = ""
    period_end: str = ""
    key_findings: list[str] = field(default_factory=list)
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "pipeline_run_id": self.pipeline_run_id,
            "summary_text": self.summary_text,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "key_findings": json.dumps(self.key_findings, ensure_ascii=False),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ExecutiveSummary:
        kf = d.get("key_findings", "[]")
        return cls(
            id=d.get("id"),
            pipeline_run_id=d["pipeline_run_id"],
            summary_text=d.get("summary_text", ""),
            period_start=d.get("period_start", ""),
            period_end=d.get("period_end", ""),
            key_findings=json.loads(kf) if isinstance(kf, str) else (kf or []),
        )


@dataclass
class RoleView:
    """Department-specific action view."""
    role_name: str
    pipeline_run_id: int
    view_data: dict[str, Any] = field(default_factory=dict)
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "role_name": self.role_name,
            "pipeline_run_id": self.pipeline_run_id,
            "view_data": json.dumps(self.view_data, ensure_ascii=False),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> RoleView:
        vd = d.get("view_data", "{}")
        return cls(
            id=d.get("id"),
            role_name=d["role_name"],
            pipeline_run_id=d["pipeline_run_id"],
            view_data=json.loads(vd) if isinstance(vd, str) else (vd or {}),
        )


# ---------------------------------------------------------------------------
# Layer 4.5: Agent Performance (from pipeline_stages timing)
# ---------------------------------------------------------------------------

@dataclass
class AgentPerformance:
    """Per-agent timing & quality metrics (mirrors agent_performance table)."""
    pipeline_run_id: int
    agent_name: str
    stage_name: str
    duration_ms: float = 0.0
    items_processed: int = 0
    error_count: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "pipeline_run_id": self.pipeline_run_id,
            "agent_name": self.agent_name,
            "stage_name": self.stage_name,
            "duration_ms": self.duration_ms,
            "items_processed": self.items_processed,
            "error_count": self.error_count,
            "metadata": json.dumps(self.metadata, ensure_ascii=False),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> AgentPerformance:
        md = d.get("metadata", "{}")
        return cls(
            id=d.get("id"),
            pipeline_run_id=d["pipeline_run_id"],
            agent_name=d["agent_name"],
            stage_name=d["stage_name"],
            duration_ms=d.get("duration_ms", 0.0),
            items_processed=d.get("items_processed", 0),
            error_count=d.get("error_count", 0),
            metadata=json.loads(md) if isinstance(md, str) else (md or {}),
        )


# ---------------------------------------------------------------------------
# Layer 5: Alerts & Notifications
# ---------------------------------------------------------------------------

@dataclass
class Alert:
    """Alert state machine entity."""
    alert_id: str
    alert_type: str
    title: str
    description: str
    pipeline_run_id: int
    severity: str = "medium"
    status: str = "active"
    source_data: dict[str, Any] = field(default_factory=dict)
    acknowledged_by: str | None = None
    acknowledged_at: str = ""
    resolved_by: str | None = None
    resolved_at: str = ""
    resolution_note: str = ""
    is_false_positive: bool = False
    id: int | None = None
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "alert_id": self.alert_id,
            "alert_type": self.alert_type,
            "title": self.title,
            "description": self.description,
            "pipeline_run_id": self.pipeline_run_id,
            "severity": self.severity,
            "status": self.status,
            "source_data": json.dumps(self.source_data, ensure_ascii=False),
            "acknowledged_by": self.acknowledged_by,
            "acknowledged_at": self.acknowledged_at,
            "resolved_by": self.resolved_by,
            "resolved_at": self.resolved_at,
            "resolution_note": self.resolution_note,
            "is_false_positive": 1 if self.is_false_positive else 0,
            "created_at": self.created_at or datetime.now().isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Alert:
        sd = d.get("source_data", "{}")
        return cls(
            id=d.get("id"),
            alert_id=d["alert_id"],
            alert_type=d["alert_type"],
            title=d["title"],
            description=d["description"],
            pipeline_run_id=d["pipeline_run_id"],
            severity=d.get("severity", "medium"),
            status=d.get("status", "active"),
            source_data=json.loads(sd) if isinstance(sd, str) else (sd or {}),
            acknowledged_by=d.get("acknowledged_by"),
            acknowledged_at=d.get("acknowledged_at", ""),
            resolved_by=d.get("resolved_by"),
            resolved_at=d.get("resolved_at", ""),
            resolution_note=d.get("resolution_note", ""),
            is_false_positive=bool(d.get("is_false_positive", 0)),
            created_at=d.get("created_at", ""),
        )


# ---------------------------------------------------------------------------
# Layer 6: Governance & History
# ---------------------------------------------------------------------------

@dataclass
class HumanLabel:
    """Human review/override label."""
    feedback_id: str
    label_type: str
    label_value: str
    labeled_by: str = "unknown"
    notes: str = ""
    id: int | None = None
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "feedback_id": self.feedback_id,
            "label_type": self.label_type,
            "label_value": self.label_value,
            "labeled_by": self.labeled_by,
            "notes": self.notes,
            "created_at": self.created_at or datetime.now().isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> HumanLabel:
        return cls(
            id=d.get("id"),
            feedback_id=d["feedback_id"],
            label_type=d["label_type"],
            label_value=d["label_value"],
            labeled_by=d.get("labeled_by", "unknown"),
            notes=d.get("notes", ""),
            created_at=d.get("created_at", ""),
        )


@dataclass
class DataQualityReport:
    """Data Quality Pipeline 6-stage report."""
    pipeline_run_id: int
    input_count: int = 0
    output_count: int = 0
    duplicates_removed: int = 0
    near_duplicates_removed: int = 0
    spam_flagged: int = 0
    spam_removed: int = 0
    pii_hits: int = 0
    teencode_replacements: int = 0
    normalization_errors: int = 0
    pipeline_latency_ms: float = 0.0
    dedup_rate_pct: float = 0.0
    spam_rate_pct: float = 0.0
    stage_details: dict[str, Any] = field(default_factory=dict)
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "pipeline_run_id": self.pipeline_run_id,
            "input_count": self.input_count,
            "output_count": self.output_count,
            "duplicates_removed": self.duplicates_removed,
            "near_duplicates_removed": self.near_duplicates_removed,
            "spam_flagged": self.spam_flagged,
            "spam_removed": self.spam_removed,
            "pii_hits": self.pii_hits,
            "teencode_replacements": self.teencode_replacements,
            "normalization_errors": self.normalization_errors,
            "pipeline_latency_ms": self.pipeline_latency_ms,
            "dedup_rate_pct": self.dedup_rate_pct,
            "spam_rate_pct": self.spam_rate_pct,
            "stage_details": json.dumps(self.stage_details, ensure_ascii=False),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DataQualityReport:
        sd = d.get("stage_details", "{}")
        return cls(
            id=d.get("id"),
            pipeline_run_id=d["pipeline_run_id"],
            input_count=int(d.get("input_count", 0)),
            output_count=int(d.get("output_count", 0)),
            duplicates_removed=int(d.get("duplicates_removed", 0)),
            near_duplicates_removed=int(d.get("near_duplicates_removed", 0)),
            spam_flagged=int(d.get("spam_flagged", 0)),
            spam_removed=int(d.get("spam_removed", 0)),
            pii_hits=int(d.get("pii_hits", 0)),
            teencode_replacements=int(d.get("teencode_replacements", 0)),
            normalization_errors=int(d.get("normalization_errors", 0)),
            pipeline_latency_ms=float(d.get("pipeline_latency_ms", 0.0)),
            dedup_rate_pct=float(d.get("dedup_rate_pct", 0.0)),
            spam_rate_pct=float(d.get("spam_rate_pct", 0.0)),
            stage_details=json.loads(sd) if isinstance(sd, str) else (sd or {}),
        )


@dataclass
class CompetitiveIntel:
    """Competitive intelligence output."""
    pipeline_run_id: int
    category_insights: list[dict[str, Any]] = field(default_factory=list)
    strategic_recommendations: list[dict[str, Any]] = field(default_factory=list)
    executive_narrative: str = ""
    threats: list[dict[str, Any]] = field(default_factory=list)
    source: str = "heuristic"
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "pipeline_run_id": self.pipeline_run_id,
            "category_insights": json.dumps(self.category_insights, ensure_ascii=False),
            "strategic_recommendations": json.dumps(self.strategic_recommendations, ensure_ascii=False),
            "executive_narrative": self.executive_narrative,
            "threats": json.dumps(self.threats, ensure_ascii=False),
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CompetitiveIntel:
        def _jl(val: Any, default: Any) -> Any:
            return json.loads(val) if isinstance(val, str) else (val or default)

        return cls(
            id=d.get("id"),
            pipeline_run_id=d["pipeline_run_id"],
            category_insights=_jl(d.get("category_insights"), []),
            strategic_recommendations=_jl(d.get("strategic_recommendations"), []),
            executive_narrative=d.get("executive_narrative", ""),
            threats=_jl(d.get("threats"), []),
            source=d.get("source", "heuristic"),
        )


@dataclass
class ResponseSuggestion:
    """Auto-generated response template."""
    pipeline_run_id: int
    topic: str = ""
    template_text: str = ""
    suggested_actions: list[dict[str, Any]] = field(default_factory=list)
    confidence: float = 0.0
    target_role: str = "customer_service"
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "pipeline_run_id": self.pipeline_run_id,
            "topic": self.topic,
            "template_text": self.template_text,
            "suggested_actions": json.dumps(self.suggested_actions, ensure_ascii=False),
            "confidence": self.confidence,
            "target_role": self.target_role,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ResponseSuggestion:
        sa = d.get("suggested_actions", "[]")
        return cls(
            id=d.get("id"),
            pipeline_run_id=d["pipeline_run_id"],
            topic=d.get("topic", ""),
            template_text=d.get("template_text", ""),
            suggested_actions=json.loads(sa) if isinstance(sa, str) else (sa or []),
            confidence=float(d.get("confidence", 0.0)),
            target_role=d.get("target_role", "customer_service"),
        )


@dataclass
class ReasoningTrace:
    """LLM reasoning preserved for audit and dashboard."""
    root_cause_id: int
    confidence_reasoning: str = ""
    suggested_investigation: str = ""
    llm_model: str = ""
    raw_llm_response: str = ""
    id: int | None = None
    generated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "root_cause_id": self.root_cause_id,
            "confidence_reasoning": self.confidence_reasoning,
            "suggested_investigation": self.suggested_investigation,
            "llm_model": self.llm_model,
            "raw_llm_response": self.raw_llm_response,
            "generated_at": self.generated_at or datetime.now().isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ReasoningTrace:
        return cls(
            id=d.get("id"),
            root_cause_id=d["root_cause_id"],
            confidence_reasoning=d.get("confidence_reasoning", ""),
            suggested_investigation=d.get("suggested_investigation", ""),
            llm_model=d.get("llm_model", ""),
            raw_llm_response=d.get("raw_llm_response", ""),
            generated_at=d.get("generated_at", ""),
        )


@dataclass
class IngestionWatermark:
    """Track simulation landing.db → VoC pipeline ingestion per source."""
    source: str
    last_landing_id: int = 0
    last_processed_at: str = ""
    total_processed: int = 0
    last_pipeline_run_id: str | None = None
    id: int | None = None
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "last_landing_id": self.last_landing_id,
            "last_processed_at": self.last_processed_at or datetime.now().isoformat(),
            "total_processed": self.total_processed,
            "last_pipeline_run_id": self.last_pipeline_run_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at or datetime.now().isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> IngestionWatermark:
        return cls(
            id=d.get("id"),
            source=d["source"],
            last_landing_id=int(d.get("last_landing_id", 0)),
            last_processed_at=d.get("last_processed_at", ""),
            total_processed=int(d.get("total_processed", 0)),
            last_pipeline_run_id=d.get("last_pipeline_run_id"),
            created_at=d.get("created_at", ""),
            updated_at=d.get("updated_at", ""),
        )
