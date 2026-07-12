"""Database connection management for VoC Platform.

SQLite backend (demo/MVP) with PostgreSQL-ready patterns.
Month 3: swap to psycopg2 with same interface.

Usage:
    from store.db import DatabaseManager

    db = DatabaseManager("data/voc_demo.db")
    db.init_db()

    with db.connect() as conn:
        db.feedbacks.insert_batch(conn, feedback_models)
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "voc_demo.db"


def _resolve_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve database path from env var or default."""
    if db_path:
        return Path(db_path)
    env_path = os.getenv("VOC_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


# ---------------------------------------------------------------------------
# Connection management
# ---------------------------------------------------------------------------

def get_connection(db_path: str | Path) -> sqlite3.Connection:
    """Get a SQLite connection with production-safe defaults.

    - WAL mode for concurrent reads
    - Foreign keys enforced
    - Row factory for dict-like access
    - 30-second busy timeout
    """
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_db(db_path: str | Path | None = None) -> Path:
    """Initialize the database: create tables from schema.sql.

    Idempotent — safe to call on every startup.
    Returns the resolved db_path.
    """
    resolved = _resolve_db_path(db_path)
    resolved.parent.mkdir(parents=True, exist_ok=True)

    schema_path = Path(__file__).resolve().parent / "schema.sql"
    if not schema_path.exists():
        raise FileNotFoundError(f"Schema not found: {schema_path}")

    schema_sql = schema_path.read_text(encoding="utf-8")

    with sqlite3.connect(str(resolved)) as conn:
        conn.executescript(schema_sql)
        _ensure_feedback_source_columns(conn)

    _ensure_sources(resolved)
    return resolved


def _ensure_feedback_source_columns(conn: sqlite3.Connection) -> None:
    """Backfill canonical source-field columns for existing SQLite DBs."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(feedbacks)").fetchall()}
    if "product_name" not in columns:
        conn.execute("ALTER TABLE feedbacks ADD COLUMN product_name TEXT")
    if "campaign" not in columns:
        conn.execute("ALTER TABLE feedbacks ADD COLUMN campaign TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_feedbacks_product_name ON feedbacks(product_name, timestamp)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_feedbacks_campaign ON feedbacks(campaign, timestamp)")


def _ensure_sources(db_path: Path) -> None:
    """Seed default feedback sources if none exist."""
    default_sources = [
        ("shopee", "Shopee", "review"),
        ("lazada", "Lazada", "review"),
        ("hasaki", "Hasaki", "review"),
        ("watsons", "Watsons", "review"),
        ("facebook", "Facebook", "social"),
        ("tiktok", "TikTok", "social"),
        ("instagram", "Instagram", "social"),
        ("chat", "Live Chat", "chat"),
        ("survey", "Khảo sát CSAT", "survey"),
        ("call_center", "Tổng đài", "call"),
        ("tiktokshop", "TikTok Shop", "review"),
        ("guardian_ecom", "Guardian E-commerce", "review"),
        ("competitor", "Competitor Reviews", "review"),
        ("threads", "Community Threads", "social"),
    ]
    with sqlite3.connect(str(db_path)) as conn:
        existing = {r[0] for r in conn.execute("SELECT source_name FROM feedback_sources").fetchall()}
        for source_name, display_name, channel_type in default_sources:
            if source_name not in existing:
                conn.execute(
                    "INSERT INTO feedback_sources (source_name, display_name, channel_type) VALUES (?, ?, ?)",
                    (source_name, display_name, channel_type),
                )


def generate_run_id() -> str:
    """Generate a unique pipeline run ID."""
    return str(uuid.uuid4())


def generate_alert_id() -> str:
    """Generate a unique alert ID."""
    return f"alt-{uuid.uuid4().hex[:12]}"


# ---------------------------------------------------------------------------
# DatabaseManager — unified access point
# ---------------------------------------------------------------------------

class DatabaseManager:
    """Manages DB connection lifecycle and provides access to all repositories.

    Usage:
        db = DatabaseManager("data/voc_demo.db")
        db.init_db()
        # ... use repositories ...
        db.close()
    """

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = _resolve_db_path(db_path)
        self._conn: sqlite3.Connection | None = None

        # Repositories are lazy-loaded
        self._feedbacks = None
        self._pipeline = None
        self._sentiment = None
        self._topics = None
        self._embeddings = None
        self._trends = None
        self._root_causes = None
        self._benchmarks = None
        self._aggregation = None
        self._synthesis = None
        self._alerts = None
        self._human_labels = None
        self._data_quality = None
        self._competitive = None
        self._responses = None
        self._reasoning = None
        self._agent_performance = None
        self._watermarks = None

    @property
    def feedbacks(self):
        if self._feedbacks is None:
            from store.repository import FeedbackRepository
            self._feedbacks = FeedbackRepository()
        return self._feedbacks

    @property
    def pipeline(self):
        if self._pipeline is None:
            from store.repository import PipelineRunRepository
            self._pipeline = PipelineRunRepository()
        return self._pipeline

    @property
    def sentiment(self):
        if self._sentiment is None:
            from store.repository import SentimentRepository
            self._sentiment = SentimentRepository()
        return self._sentiment

    @property
    def topics(self):
        if self._topics is None:
            from store.repository import TopicRepository
            self._topics = TopicRepository()
        return self._topics

    @property
    def embeddings(self):
        if self._embeddings is None:
            from store.repository import EmbeddingRepository
            self._embeddings = EmbeddingRepository()
        return self._embeddings

    @property
    def trends(self):
        if self._trends is None:
            from store.repository import TrendRepository
            self._trends = TrendRepository()
        return self._trends

    @property
    def root_causes(self):
        if self._root_causes is None:
            from store.repository import RootCauseRepository
            self._root_causes = RootCauseRepository()
        return self._root_causes

    @property
    def benchmarks(self):
        if self._benchmarks is None:
            from store.repository import BenchmarkRepository
            self._benchmarks = BenchmarkRepository()
        return self._benchmarks

    @property
    def aggregation(self):
        if self._aggregation is None:
            from store.repository import AggregationRepository
            self._aggregation = AggregationRepository()
        return self._aggregation

    @property
    def synthesis(self):
        if self._synthesis is None:
            from store.repository import SynthesisRepository
            self._synthesis = SynthesisRepository()
        return self._synthesis

    @property
    def alerts(self):
        if self._alerts is None:
            from store.repository import AlertRepository
            self._alerts = AlertRepository()
        return self._alerts

    @property
    def human_labels(self):
        if self._human_labels is None:
            from store.repository import HumanLabelRepository
            self._human_labels = HumanLabelRepository()
        return self._human_labels

    @property
    def data_quality(self):
        if self._data_quality is None:
            from store.repository import DataQualityRepository
            self._data_quality = DataQualityRepository()
        return self._data_quality

    @property
    def competitive(self):
        if self._competitive is None:
            from store.repository import CompetitiveIntelRepository
            self._competitive = CompetitiveIntelRepository()
        return self._competitive

    @property
    def responses(self):
        if self._responses is None:
            from store.repository import ResponseSuggestionRepository
            self._responses = ResponseSuggestionRepository()
        return self._responses

    @property
    def reasoning(self):
        if self._reasoning is None:
            from store.repository import ReasoningTraceRepository
            self._reasoning = ReasoningTraceRepository()
        return self._reasoning

    @property
    def agent_performance(self):
        if self._agent_performance is None:
            from store.repository import AgentPerformanceRepository
            self._agent_performance = AgentPerformanceRepository()
        return self._agent_performance

    @property
    def watermarks(self):
        if self._watermarks is None:
            from store.repository import WatermarkRepository
            self._watermarks = WatermarkRepository()
        return self._watermarks

    def init_db(self) -> None:
        """Create/sync schema."""
        init_db(self.db_path)

    @contextmanager
    def connect(self):
        """Get a database connection context manager.

        Usage:
            with db.connect() as conn:
                db.feedbacks.insert_batch(conn, models)
        """
        conn = get_connection(self.db_path)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def connect_raw(self) -> sqlite3.Connection:
        """Get a raw connection (caller must close)."""
        if self._conn is None:
            self._conn = get_connection(self.db_path)
        return self._conn

    def close(self) -> None:
        """Close the persistent connection if open."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        """Run a read-only query and return list of dicts."""
        conn = self.connect_raw()
        try:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]
        finally:
            pass  # keep persistent conn open
