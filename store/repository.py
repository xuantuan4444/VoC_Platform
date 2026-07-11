"""Repository classes for VoC Platform database.

Each repository wraps a single domain table.
All write methods accept a `conn` parameter for transaction support (DI pattern).

Usage:
    repo = FeedbackRepository()
    with db.connect() as conn:
        repo.insert_batch(conn, feedback_models)
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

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
    FeedbackSource,
    HumanLabel,
    IngestionWatermark,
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


# =============================================================================
# Layer 1: Data Ingestion
# =============================================================================

class FeedbackRepository:
    """CRUD for feedbacks table."""

    def insert_one(self, conn: sqlite3.Connection, fb: Feedback) -> int:
        d = fb.to_dict()
        d.pop("id", None)
        cols = ", ".join(d.keys())
        placeholders = ", ".join("?" for _ in d)
        cur = conn.execute(
            f"INSERT OR REPLACE INTO feedbacks ({cols}) VALUES ({placeholders})",
            tuple(d.values()),
        )
        return int(cur.lastrowid)

    def insert_batch(self, conn: sqlite3.Connection, fbs: list[Feedback]) -> int:
        if not fbs:
            return 0
        d0 = fbs[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        rows = []
        for fb in fbs:
            d = fb.to_dict()
            d.pop("id", None)
            rows.append(tuple(d.values()))
        conn.executemany(
            f"INSERT OR REPLACE INTO feedbacks ({cols}) VALUES ({placeholders})",
            rows,
        )
        return len(rows)

    def get_by_id(self, conn: sqlite3.Connection, feedback_id: str) -> Feedback | None:
        row = conn.execute(
            "SELECT * FROM feedbacks WHERE feedback_id = ?", (feedback_id,)
        ).fetchone()
        return Feedback.from_dict(dict(row)) if row else None

    def list_all(self, conn: sqlite3.Connection, limit: int = 10000) -> list[Feedback]:
        """List all feedbacks (for index rebuild, etc.)."""
        rows = conn.execute(
            "SELECT * FROM feedbacks ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
        return [Feedback.from_dict(dict(r)) for r in rows]

    def list_by_source(
        self, conn: sqlite3.Connection, source: str, limit: int = 100, offset: int = 0
    ) -> list[Feedback]:
        rows = conn.execute(
            "SELECT * FROM feedbacks WHERE source = ? ORDER BY timestamp DESC LIMIT ? OFFSET ?",
            (source, limit, offset),
        ).fetchall()
        return [Feedback.from_dict(dict(r)) for r in rows]

    def list_by_pipeline_run(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> list[Feedback]:
        rows = conn.execute(
            "SELECT * FROM feedbacks WHERE pipeline_run_id = ?", (pipeline_run_id,)
        ).fetchall()
        return [Feedback.from_dict(dict(r)) for r in rows]

    def search_by_text(
        self, conn: sqlite3.Connection, query: str, limit: int = 50
    ) -> list[Feedback]:
        rows = conn.execute(
            "SELECT * FROM feedbacks WHERE raw_text LIKE ? ORDER BY timestamp DESC LIMIT ?",
            (f"%{query}%", limit),
        ).fetchall()
        return [Feedback.from_dict(dict(r)) for r in rows]

    def count(self, conn: sqlite3.Connection) -> int:
        return int(conn.execute("SELECT COUNT(*) FROM feedbacks").fetchone()[0])


# =============================================================================
# Layer 2: Pipeline Orchestration
# =============================================================================

class PipelineRunRepository:
    """CRUD for pipeline_runs table."""

    def create(self, conn: sqlite3.Connection, run: PipelineRun) -> int:
        d = run.to_dict()
        d.pop("id", None)
        cols = ", ".join(d.keys())
        placeholders = ", ".join("?" for _ in d)
        cur = conn.execute(
            f"INSERT INTO pipeline_runs ({cols}) VALUES ({placeholders})",
            tuple(d.values()),
        )
        return int(cur.lastrowid)

    def update_status(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        status: str,
        finished_at: str | None = None,
        error_count: int | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        sets = ["status = ?"]
        params: list[Any] = [status]
        if finished_at:
            sets.append("finished_at = ?")
            params.append(finished_at)
        if error_count is not None:
            sets.append("error_count = ?")
            params.append(error_count)
        if errors is not None:
            sets.append("errors = ?")
            params.append(json.dumps(errors, ensure_ascii=False))
        params.append(run_id)
        conn.execute(
            f"UPDATE pipeline_runs SET {', '.join(sets)} WHERE run_id = ?",
            tuple(params),
        )

    def add_stage(self, conn: sqlite3.Connection, stage: PipelineStage) -> int:
        d = stage.to_dict()
        d.pop("id", None)
        cols = ", ".join(d.keys())
        placeholders = ", ".join("?" for _ in d)
        cur = conn.execute(
            f"INSERT INTO pipeline_stages ({cols}) VALUES ({placeholders})",
            tuple(d.values()),
        )
        return int(cur.lastrowid)

    def add_stages_batch(
        self, conn: sqlite3.Connection, stages: list[PipelineStage]
    ) -> int:
        if not stages:
            return 0
        d0 = stages[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        rows = [
            tuple(s.to_dict().values()) for s in stages
        ]
        # Rebuild since to_dict values order must match columns
        rows = []
        for s in stages:
            d = s.to_dict()
            d.pop("id", None)
            rows.append(tuple(d[k] for k in d0.keys()))
        conn.executemany(
            f"INSERT INTO pipeline_stages ({cols}) VALUES ({placeholders})",
            rows,
        )
        return len(rows)

    def get_latest(self, conn: sqlite3.Connection) -> PipelineRun | None:
        row = conn.execute(
            "SELECT * FROM pipeline_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return PipelineRun.from_dict(dict(row)) if row else None

    def get_by_run_id(self, conn: sqlite3.Connection, run_id: str) -> PipelineRun | None:
        row = conn.execute(
            "SELECT * FROM pipeline_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        return PipelineRun.from_dict(dict(row)) if row else None

    def get_running(self, conn: sqlite3.Connection) -> list[PipelineRun]:
        rows = conn.execute(
            "SELECT * FROM pipeline_runs WHERE status IN ('queued', 'running') ORDER BY created_at DESC"
        ).fetchall()
        return [PipelineRun.from_dict(dict(r)) for r in rows]

    def list_recent(self, conn: sqlite3.Connection, limit: int = 20) -> list[PipelineRun]:
        rows = conn.execute(
            "SELECT * FROM pipeline_runs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [PipelineRun.from_dict(dict(r)) for r in rows]

    def get_stages(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> list[PipelineStage]:
        rows = conn.execute(
            "SELECT * FROM pipeline_stages WHERE pipeline_run_id = ? ORDER BY id",
            (pipeline_run_id,),
        ).fetchall()
        return [PipelineStage.from_dict(dict(r)) for r in rows]


# =============================================================================
# Layer 3: Agent Results
# =============================================================================

class SentimentRepository:
    """CRUD for sentiment_results table."""

    def insert_batch(
        self, conn: sqlite3.Connection, results: list[SentimentResult]
    ) -> int:
        if not results:
            return 0
        d0 = results[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        rows = []
        for r in results:
            d = r.to_dict()
            d.pop("id", None)
            rows.append(tuple(d.values()))
        conn.executemany(
            f"INSERT INTO sentiment_results ({cols}) VALUES ({placeholders})",
            rows,
        )
        return len(rows)

    def get_by_feedback(
        self, conn: sqlite3.Connection, feedback_id: str
    ) -> SentimentResult | None:
        row = conn.execute(
            "SELECT * FROM sentiment_results WHERE feedback_id = ? ORDER BY id DESC LIMIT 1",
            (feedback_id,),
        ).fetchone()
        return SentimentResult.from_dict(dict(row)) if row else None

    def get_distribution(
        self, conn: sqlite3.Connection, pipeline_run_id: int | None = None
    ) -> dict[str, int]:
        if pipeline_run_id:
            rows = conn.execute(
                "SELECT overall_sentiment, COUNT(*) as cnt FROM sentiment_results WHERE pipeline_run_id = ? GROUP BY overall_sentiment",
                (pipeline_run_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT overall_sentiment, COUNT(*) as cnt FROM sentiment_results GROUP BY overall_sentiment"
            ).fetchall()
        return {r["overall_sentiment"]: r["cnt"] for r in rows}

    def list_by_pipeline_run(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> list[SentimentResult]:
        rows = conn.execute(
            "SELECT * FROM sentiment_results WHERE pipeline_run_id = ?",
            (pipeline_run_id,),
        ).fetchall()
        return [SentimentResult.from_dict(dict(r)) for r in rows]


class TopicRepository:
    """CRUD for topic_results table."""

    def insert_batch(self, conn: sqlite3.Connection, results: list[TopicResult]) -> int:
        if not results:
            return 0
        d0 = results[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        rows = []
        for r in results:
            d = r.to_dict()
            d.pop("id", None)
            rows.append(tuple(d.values()))
        conn.executemany(
            f"INSERT INTO topic_results ({cols}) VALUES ({placeholders})",
            rows,
        )
        return len(rows)

    def get_by_feedback(
        self, conn: sqlite3.Connection, feedback_id: str
    ) -> TopicResult | None:
        row = conn.execute(
            "SELECT * FROM topic_results WHERE feedback_id = ? ORDER BY id DESC LIMIT 1",
            (feedback_id,),
        ).fetchone()
        return TopicResult.from_dict(dict(row)) if row else None

    def get_emerging(
        self, conn: sqlite3.Connection, pipeline_run_id: int | None = None
    ) -> list[TopicResult]:
        # Emerging topics are surfaced via trend_results.is_emerging — here we return all
        if pipeline_run_id:
            rows = conn.execute(
                "SELECT * FROM topic_results WHERE pipeline_run_id = ?",
                (pipeline_run_id,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM topic_results").fetchall()
        return [TopicResult.from_dict(dict(r)) for r in rows]


class EmbeddingRepository:
    """CRUD for embedding_vectors table.

    In SQLite, vectors are stored as JSON float arrays.
    Cosine search is brute-force (O(N)). For production (PostgreSQL/pgvector),
    replace with <=> operator.
    """

    def insert_batch(
        self, conn: sqlite3.Connection, vectors: list[EmbeddingVector]
    ) -> int:
        if not vectors:
            return 0
        d0 = vectors[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        rows = []
        for v in vectors:
            d = v.to_dict()
            d.pop("id", None)
            rows.append(tuple(d.values()))
        conn.executemany(
            f"INSERT INTO embedding_vectors ({cols}) VALUES ({placeholders})",
            rows,
        )
        return len(rows)

    def get_by_feedback(
        self, conn: sqlite3.Connection, feedback_id: str
    ) -> EmbeddingVector | None:
        row = conn.execute(
            "SELECT * FROM embedding_vectors WHERE feedback_id = ?",
            (feedback_id,),
        ).fetchone()
        return EmbeddingVector.from_dict(dict(row)) if row else None

    def get_all(
        self, conn: sqlite3.Connection, pipeline_run_id: int | None = None
    ) -> list[EmbeddingVector]:
        if pipeline_run_id:
            rows = conn.execute(
                "SELECT * FROM embedding_vectors WHERE pipeline_run_id = ?",
                (pipeline_run_id,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM embedding_vectors").fetchall()
        return [EmbeddingVector.from_dict(dict(r)) for r in rows]

    def has_vectors(self, conn: sqlite3.Connection) -> bool:
        return bool(conn.execute("SELECT 1 FROM embedding_vectors LIMIT 1").fetchone())

    def search_similar(
        self,
        conn: sqlite3.Connection,
        query_vector: list[float],
        top_k: int = 10,
    ) -> list[tuple[str, float]]:
        """Brute-force cosine similarity search (SQLite).

        Returns [(feedback_id, score), ...] sorted by descending similarity.
        Month 3 (PostgreSQL): replace with `ORDER BY vector <=> %s::vector`.
        """
        all_vectors = self.get_all(conn)
        if not all_vectors:
            return []

        scores: list[tuple[str, float]] = []
        for ev in all_vectors:
            score = _cosine_similarity(query_vector, ev.vector)
            scores.append((ev.feedback_id, score))

        scores.sort(key=lambda x: x[1], reverse=True)
        return scores[:top_k]


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two vectors."""
    if len(a) != len(b) or len(a) == 0:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(y * y for y in b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class TrendRepository:
    """CRUD for trend_results table."""

    def insert_batch(self, conn: sqlite3.Connection, trends: list[TrendResult]) -> int:
        if not trends:
            return 0
        d0 = trends[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        rows = []
        for t in trends:
            d = t.to_dict()
            d.pop("id", None)
            rows.append(tuple(d.values()))
        conn.executemany(
            f"INSERT INTO trend_results ({cols}) VALUES ({placeholders})",
            rows,
        )
        return len(rows)

    def get_emerging(self, conn: sqlite3.Connection) -> list[TrendResult]:
        rows = conn.execute(
            "SELECT * FROM trend_results WHERE is_emerging = 1 ORDER BY z_score DESC"
        ).fetchall()
        return [TrendResult.from_dict(dict(r)) for r in rows]

    def list_by_pipeline_run(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> list[TrendResult]:
        rows = conn.execute(
            "SELECT * FROM trend_results WHERE pipeline_run_id = ?",
            (pipeline_run_id,),
        ).fetchall()
        return [TrendResult.from_dict(dict(r)) for r in rows]


class RootCauseRepository:
    """CRUD for root_cause_results table."""

    def insert_batch(
        self, conn: sqlite3.Connection, results: list[RootCauseResult]
    ) -> list[int]:
        if not results:
            return []
        ids = []
        d0 = results[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        for r in results:
            d = r.to_dict()
            d.pop("id", None)
            cur = conn.execute(
                f"INSERT INTO root_cause_results ({cols}) VALUES ({placeholders})",
                tuple(d.values()),
            )
            ids.append(int(cur.lastrowid))
        return ids

    def get_by_id(
        self, conn: sqlite3.Connection, rc_id: int
    ) -> RootCauseResult | None:
        row = conn.execute(
            "SELECT * FROM root_cause_results WHERE id = ?", (rc_id,)
        ).fetchone()
        return RootCauseResult.from_dict(dict(row)) if row else None

    def list_by_pipeline_run(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> list[RootCauseResult]:
        rows = conn.execute(
            "SELECT * FROM root_cause_results WHERE pipeline_run_id = ?",
            (pipeline_run_id,),
        ).fetchall()
        return [RootCauseResult.from_dict(dict(r)) for r in rows]


class BenchmarkRepository:
    """CRUD for benchmark_results table."""

    def insert_batch(
        self, conn: sqlite3.Connection, benchmarks: list[BenchmarkResult]
    ) -> int:
        if not benchmarks:
            return 0
        d0 = benchmarks[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        rows = []
        for b in benchmarks:
            d = b.to_dict()
            d.pop("id", None)
            rows.append(tuple(d.values()))
        conn.executemany(
            f"INSERT INTO benchmark_results ({cols}) VALUES ({placeholders})",
            rows,
        )
        return len(rows)

    def list_by_pipeline_run(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> list[BenchmarkResult]:
        rows = conn.execute(
            "SELECT * FROM benchmark_results WHERE pipeline_run_id = ?",
            (pipeline_run_id,),
        ).fetchall()
        return [BenchmarkResult.from_dict(dict(r)) for r in rows]


class AggregationRepository:
    """CRUD for aggregation_results table."""

    def save(self, conn: sqlite3.Connection, result: AggregationResult) -> int:
        d = result.to_dict()
        d.pop("id", None)
        cols = ", ".join(d.keys())
        placeholders = ", ".join("?" for _ in d)
        cur = conn.execute(
            f"INSERT OR REPLACE INTO aggregation_results ({cols}) VALUES ({placeholders})",
            tuple(d.values()),
        )
        return int(cur.lastrowid)

    def get_by_pipeline_run(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> AggregationResult | None:
        row = conn.execute(
            "SELECT * FROM aggregation_results WHERE pipeline_run_id = ?",
            (pipeline_run_id,),
        ).fetchone()
        return AggregationResult.from_dict(dict(row)) if row else None


# =============================================================================
# Layer 4: Synthesis & Dashboard
# =============================================================================

class SynthesisRepository:
    """CRUD for synthesis_results table."""

    def save(self, conn: sqlite3.Connection, result: SynthesisResult) -> int:
        d = result.to_dict()
        d.pop("id", None)
        cols = ", ".join(d.keys())
        placeholders = ", ".join("?" for _ in d)
        cur = conn.execute(
            f"INSERT OR REPLACE INTO synthesis_results ({cols}) VALUES ({placeholders})",
            tuple(d.values()),
        )
        return int(cur.lastrowid)

    def get_latest(self, conn: sqlite3.Connection) -> SynthesisResult | None:
        row = conn.execute(
            "SELECT * FROM synthesis_results ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return SynthesisResult.from_dict(dict(row)) if row else None

    def list_recent(
        self, conn: sqlite3.Connection, limit: int = 10
    ) -> list[SynthesisResult]:
        rows = conn.execute(
            "SELECT * FROM synthesis_results ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [SynthesisResult.from_dict(dict(r)) for r in rows]

    def save_role_views(
        self, conn: sqlite3.Connection, role_views: list[RoleView]
    ) -> int:
        if not role_views:
            return 0
        d0 = role_views[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        rows = []
        for rv in role_views:
            d = rv.to_dict()
            d.pop("id", None)
            rows.append(tuple(d.values()))
        conn.executemany(
            f"INSERT INTO role_views ({cols}) VALUES ({placeholders})",
            rows,
        )
        return len(rows)

    def get_role_views(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> list[RoleView]:
        rows = conn.execute(
            "SELECT * FROM role_views WHERE pipeline_run_id = ?",
            (pipeline_run_id,),
        ).fetchall()
        return [RoleView.from_dict(dict(r)) for r in rows]

    def save_executive_summary(
        self, conn: sqlite3.Connection, summary: ExecutiveSummary
    ) -> int:
        d = summary.to_dict()
        d.pop("id", None)
        cols = ", ".join(d.keys())
        placeholders = ", ".join("?" for _ in d)
        cur = conn.execute(
            f"INSERT INTO executive_summaries ({cols}) VALUES ({placeholders})",
            tuple(d.values()),
        )
        return int(cur.lastrowid)


# =============================================================================
# Layer 5: Alerts & Notifications
# =============================================================================

class AlertRepository:
    """CRUD for alerts table — replaces the in-memory AlertEngine state machine."""

    def create(self, conn: sqlite3.Connection, alert: Alert) -> int:
        d = alert.to_dict()
        d.pop("id", None)
        cols = ", ".join(d.keys())
        placeholders = ", ".join("?" for _ in d)
        cur = conn.execute(
            f"INSERT INTO alerts ({cols}) VALUES ({placeholders})",
            tuple(d.values()),
        )
        return int(cur.lastrowid)

    def create_batch(self, conn: sqlite3.Connection, alerts: list[Alert]) -> int:
        if not alerts:
            return 0
        d0 = alerts[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        rows = []
        for a in alerts:
            d = a.to_dict()
            d.pop("id", None)
            rows.append(tuple(d.values()))
        conn.executemany(
            f"INSERT INTO alerts ({cols}) VALUES ({placeholders})",
            rows,
        )
        return len(rows)

    def update_state(
        self,
        conn: sqlite3.Connection,
        alert_id: str,
        status: str,
        resolved_by: str | None = None,
        resolved_at: str | None = None,
        resolution_note: str | None = None,
    ) -> None:
        sets = ["status = ?"]
        params: list[Any] = [status]
        if resolved_by:
            sets.append("resolved_by = ?")
            params.append(resolved_by)
        if resolved_at:
            sets.append("resolved_at = ?")
            params.append(resolved_at)
        if resolution_note:
            sets.append("resolution_note = ?")
            params.append(resolution_note)
        params.append(alert_id)
        conn.execute(
            f"UPDATE alerts SET {', '.join(sets)} WHERE alert_id = ?",
            tuple(params),
        )

    def acknowledge(
        self, conn: sqlite3.Connection, alert_id: str, acknowledged_by: str
    ) -> None:
        conn.execute(
            "UPDATE alerts SET status = 'acknowledged', acknowledged_by = ?, acknowledged_at = datetime('now') WHERE alert_id = ?",
            (acknowledged_by, alert_id),
        )

    def mark_false_positive(self, conn: sqlite3.Connection, alert_id: str) -> None:
        conn.execute(
            "UPDATE alerts SET status = 'false_positive', is_false_positive = 1, resolved_at = datetime('now') WHERE alert_id = ?",
            (alert_id,),
        )

    def get_by_id(self, conn: sqlite3.Connection, alert_id: str) -> Alert | None:
        row = conn.execute(
            "SELECT * FROM alerts WHERE alert_id = ?", (alert_id,)
        ).fetchone()
        return Alert.from_dict(dict(row)) if row else None

    def list_active(
        self, conn: sqlite3.Connection, severity: str | None = None
    ) -> list[Alert]:
        if severity:
            rows = conn.execute(
                "SELECT * FROM alerts WHERE status IN ('active', 'acknowledged', 'in_progress') AND severity = ? ORDER BY created_at DESC",
                (severity,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM alerts WHERE status IN ('active', 'acknowledged', 'in_progress') ORDER BY created_at DESC"
            ).fetchall()
        return [Alert.from_dict(dict(r)) for r in rows]

    def list_by_status(
        self, conn: sqlite3.Connection, status: str, limit: int = 50
    ) -> list[Alert]:
        rows = conn.execute(
            "SELECT * FROM alerts WHERE status = ? ORDER BY created_at DESC LIMIT ?",
            (status, limit),
        ).fetchall()
        return [Alert.from_dict(dict(r)) for r in rows]

    def list_by_pipeline_run(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> list[Alert]:
        rows = conn.execute(
            "SELECT * FROM alerts WHERE pipeline_run_id = ?",
            (pipeline_run_id,),
        ).fetchall()
        return [Alert.from_dict(dict(r)) for r in rows]

    def link_feedback(
        self, conn: sqlite3.Connection, alert_id: str, feedback_id: str, relevance: float = 1.0
    ) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO alert_feedback (alert_id, feedback_id, relevance) VALUES (?, ?, ?)",
            (alert_id, feedback_id, relevance),
        )

    def get_linked_feedback(
        self, conn: sqlite3.Connection, alert_id: str
    ) -> list[str]:
        rows = conn.execute(
            "SELECT feedback_id FROM alert_feedback WHERE alert_id = ? ORDER BY relevance DESC",
            (alert_id,),
        ).fetchall()
        return [r["feedback_id"] for r in rows]


# =============================================================================
# Layer 6: Governance & History
# =============================================================================

class HumanLabelRepository:
    """CRUD for human_labels table."""

    def insert(self, conn: sqlite3.Connection, label: HumanLabel) -> int:
        d = label.to_dict()
        d.pop("id", None)
        cols = ", ".join(d.keys())
        placeholders = ", ".join("?" for _ in d)
        cur = conn.execute(
            f"INSERT INTO human_labels ({cols}) VALUES ({placeholders})",
            tuple(d.values()),
        )
        return int(cur.lastrowid)

    def list_all(self, conn: sqlite3.Connection) -> list[HumanLabel]:
        rows = conn.execute(
            "SELECT * FROM human_labels ORDER BY created_at DESC"
        ).fetchall()
        return [HumanLabel.from_dict(dict(r)) for r in rows]

    def list_by_feedback(
        self, conn: sqlite3.Connection, feedback_id: str
    ) -> list[HumanLabel]:
        rows = conn.execute(
            "SELECT * FROM human_labels WHERE feedback_id = ? ORDER BY created_at DESC",
            (feedback_id,),
        ).fetchall()
        return [HumanLabel.from_dict(dict(r)) for r in rows]

    def list_by_type(
        self, conn: sqlite3.Connection, label_type: str
    ) -> list[HumanLabel]:
        rows = conn.execute(
            "SELECT * FROM human_labels WHERE label_type = ? ORDER BY created_at DESC",
            (label_type,),
        ).fetchall()
        return [HumanLabel.from_dict(dict(r)) for r in rows]


class DataQualityRepository:
    """CRUD for data_quality_reports table."""

    def save(self, conn: sqlite3.Connection, report: DataQualityReport) -> int:
        d = report.to_dict()
        d.pop("id", None)
        cols = ", ".join(d.keys())
        placeholders = ", ".join("?" for _ in d)
        cur = conn.execute(
            f"INSERT OR REPLACE INTO data_quality_reports ({cols}) VALUES ({placeholders})",
            tuple(d.values()),
        )
        return int(cur.lastrowid)

    def get_by_pipeline_run(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> DataQualityReport | None:
        row = conn.execute(
            "SELECT * FROM data_quality_reports WHERE pipeline_run_id = ?",
            (pipeline_run_id,),
        ).fetchone()
        return DataQualityReport.from_dict(dict(row)) if row else None

    def list_recent(
        self, conn: sqlite3.Connection, limit: int = 10
    ) -> list[DataQualityReport]:
        rows = conn.execute(
            "SELECT * FROM data_quality_reports ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [DataQualityReport.from_dict(dict(r)) for r in rows]


class CompetitiveIntelRepository:
    """CRUD for competitive_intel table."""

    def save(self, conn: sqlite3.Connection, intel: CompetitiveIntel) -> int:
        d = intel.to_dict()
        d.pop("id", None)
        cols = ", ".join(d.keys())
        placeholders = ", ".join("?" for _ in d)
        cur = conn.execute(
            f"INSERT OR REPLACE INTO competitive_intel ({cols}) VALUES ({placeholders})",
            tuple(d.values()),
        )
        return int(cur.lastrowid)

    def get_by_pipeline_run(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> CompetitiveIntel | None:
        row = conn.execute(
            "SELECT * FROM competitive_intel WHERE pipeline_run_id = ?",
            (pipeline_run_id,),
        ).fetchone()
        return CompetitiveIntel.from_dict(dict(row)) if row else None


class ResponseSuggestionRepository:
    """CRUD for response_suggestions table."""

    def insert_batch(
        self, conn: sqlite3.Connection, suggestions: list[ResponseSuggestion]
    ) -> int:
        if not suggestions:
            return 0
        d0 = suggestions[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        rows = []
        for s in suggestions:
            d = s.to_dict()
            d.pop("id", None)
            rows.append(tuple(d.values()))
        conn.executemany(
            f"INSERT INTO response_suggestions ({cols}) VALUES ({placeholders})",
            rows,
        )
        return len(rows)

    def list_by_pipeline_run(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> list[ResponseSuggestion]:
        rows = conn.execute(
            "SELECT * FROM response_suggestions WHERE pipeline_run_id = ?",
            (pipeline_run_id,),
        ).fetchall()
        return [ResponseSuggestion.from_dict(dict(r)) for r in rows]

    def list_by_topic(
        self, conn: sqlite3.Connection, topic: str
    ) -> list[ResponseSuggestion]:
        rows = conn.execute(
            "SELECT * FROM response_suggestions WHERE topic = ? ORDER BY id DESC",
            (topic,),
        ).fetchall()
        return [ResponseSuggestion.from_dict(dict(r)) for r in rows]


class AgentPerformanceRepository:
    """CRUD for agent_performance table — per-agent timing & quality metrics."""

    def insert_batch(
        self, conn: sqlite3.Connection, records: list[AgentPerformance]
    ) -> int:
        if not records:
            return 0
        d0 = records[0].to_dict()
        d0.pop("id", None)
        cols = ", ".join(d0.keys())
        placeholders = ", ".join("?" for _ in d0)
        rows = []
        for r in records:
            d = r.to_dict()
            d.pop("id", None)
            rows.append(tuple(d.values()))
        conn.executemany(
            f"INSERT INTO agent_performance ({cols}) VALUES ({placeholders})",
            rows,
        )
        return len(rows)

    def list_by_pipeline_run(
        self, conn: sqlite3.Connection, pipeline_run_id: int
    ) -> list[AgentPerformance]:
        rows = conn.execute(
            "SELECT * FROM agent_performance WHERE pipeline_run_id = ? ORDER BY id",
            (pipeline_run_id,),
        ).fetchall()
        return [AgentPerformance.from_dict(dict(r)) for r in rows]

    def list_recent(
        self, conn: sqlite3.Connection, limit: int = 20
    ) -> list[AgentPerformance]:
        rows = conn.execute(
            "SELECT * FROM agent_performance ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [AgentPerformance.from_dict(dict(r)) for r in rows]

    def get_stats(
        self, conn: sqlite3.Connection
    ) -> list[dict[str, Any]]:
        """Aggregate stats per agent across all runs."""
        rows = conn.execute(
            """SELECT agent_name,
                      COUNT(*) AS runs,
                      AVG(duration_ms) AS avg_duration_ms,
                      SUM(items_processed) AS total_processed,
                      SUM(error_count) AS total_errors,
                      MAX(duration_ms) AS max_duration_ms
               FROM agent_performance
               GROUP BY agent_name
               ORDER BY agent_name"""
        ).fetchall()
        return [dict(r) for r in rows]


class WatermarkRepository:
    """CRUD for ingestion_watermarks table — tracks simulation → VoC bridge progress."""

    def get(self, conn: sqlite3.Connection, source: str) -> IngestionWatermark | None:
        row = conn.execute(
            "SELECT * FROM ingestion_watermarks WHERE source = ?", (source,)
        ).fetchone()
        return IngestionWatermark.from_dict(dict(row)) if row else None

    def upsert(
        self,
        conn: sqlite3.Connection,
        watermark: IngestionWatermark,
    ) -> IngestionWatermark:
        """Insert or update watermark for a source. Returns the saved watermark."""
        d = watermark.to_dict()
        d.pop("id", None)
        now = datetime.now().isoformat()
        d.setdefault("last_processed_at", now)
        d.setdefault("updated_at", now)
        existing = conn.execute(
            "SELECT id FROM ingestion_watermarks WHERE source = ?", (watermark.source,)
        ).fetchone()
        if existing:
            cols = ", ".join(f"{k} = ?" for k in d)
            conn.execute(
                f"UPDATE ingestion_watermarks SET {cols} WHERE source = ?",
                (*d.values(), watermark.source),
            )
        else:
            d.setdefault("created_at", now)
            cols = ", ".join(d.keys())
            placeholders = ", ".join("?" for _ in d)
            conn.execute(
                f"INSERT INTO ingestion_watermarks ({cols}) VALUES ({placeholders})",
                tuple(d.values()),
            )
        row = conn.execute(
            "SELECT * FROM ingestion_watermarks WHERE source = ?", (watermark.source,)
        ).fetchone()
        return IngestionWatermark.from_dict(dict(row))

    def list_all(self, conn: sqlite3.Connection) -> list[IngestionWatermark]:
        rows = conn.execute(
            "SELECT * FROM ingestion_watermarks ORDER BY source"
        ).fetchall()
        return [IngestionWatermark.from_dict(dict(r)) for r in rows]


class ReasoningTraceRepository:
    """CRUD for reasoning_traces table."""

    def insert(self, conn: sqlite3.Connection, trace: ReasoningTrace) -> int:
        d = trace.to_dict()
        d.pop("id", None)
        cols = ", ".join(d.keys())
        placeholders = ", ".join("?" for _ in d)
        cur = conn.execute(
            f"INSERT INTO reasoning_traces ({cols}) VALUES ({placeholders})",
            tuple(d.values()),
        )
        return int(cur.lastrowid)

    def get_by_root_cause(
        self, conn: sqlite3.Connection, root_cause_id: int
    ) -> ReasoningTrace | None:
        row = conn.execute(
            "SELECT * FROM reasoning_traces WHERE root_cause_id = ?",
            (root_cause_id,),
        ).fetchone()
        return ReasoningTrace.from_dict(dict(row)) if row else None

    def list_all(self, conn: sqlite3.Connection) -> list[ReasoningTrace]:
        rows = conn.execute(
            "SELECT * FROM reasoning_traces ORDER BY id DESC"
        ).fetchall()
        return [ReasoningTrace.from_dict(dict(r)) for r in rows]
