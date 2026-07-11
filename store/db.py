from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator


ROOT_DIR = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.getenv("VOC_DB_PATH", str(ROOT_DIR / "data" / "voc.db")))
SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _connect(db_path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init_db(db_path: Path = DB_PATH) -> None:
    """Create/migrate the demo event store without deleting legacy snapshots."""
    with _connect(db_path) as conn:
        existing = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='analysis_runs'"
        ).fetchone()
        if existing:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(analysis_runs)").fetchall()}
            if "run_id" not in columns:
                legacy_name = "legacy_insight_runs"
                suffix = 1
                while conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (legacy_name,)
                ).fetchone():
                    suffix += 1
                    legacy_name = f"legacy_insight_runs_{suffix}"
                conn.execute(f'ALTER TABLE analysis_runs RENAME TO "{legacy_name}"')
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


def feedback_content_hash(feedback: dict[str, Any]) -> str:
    """Stable natural-key hash used when a connector has no feedback id."""
    identity = {
        "source": feedback.get("source"),
        "timestamp": feedback.get("timestamp"),
        "raw_text": feedback.get("raw_text") or feedback.get("text") or feedback.get("transcript"),
        "rating": feedback.get("rating"),
    }
    encoded = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def ensure_feedback_id(feedback: dict[str, Any]) -> dict[str, Any]:
    item = dict(feedback)
    parsed_timestamp = datetime.fromisoformat(str(item["timestamp"]).replace("Z", "+00:00"))
    if parsed_timestamp.tzinfo is None:
        raise ValueError("Feedback timestamp must include timezone.")
    item["timestamp"] = parsed_timestamp.astimezone(timezone.utc).isoformat()
    content_hash = feedback_content_hash(item)
    if not item.get("feedback_id"):
        item["feedback_id"] = f"ing_{content_hash[:16]}"
    item["content_hash"] = content_hash
    return item


def upsert_feedbacks(feedbacks: Iterable[dict[str, Any]], db_path: Path = DB_PATH) -> dict[str, Any]:
    """Insert unique normalized feedback events without overwriting historical evidence."""
    init_db(db_path)
    inserted_ids: list[str] = []
    duplicate_ids: list[str] = []
    with _connect(db_path) as conn:
        for feedback in feedbacks:
            item = ensure_feedback_id(feedback)
            feedback_id = str(item["feedback_id"])
            try:
                conn.execute(
                    """
                    INSERT INTO feedback_events(
                        feedback_id, source, brand, event_timestamp, data_origin, content_hash, payload
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        feedback_id,
                        item["source"],
                        item.get("brand", "Guardian"),
                        item["timestamp"],
                        item.get("data_origin", "ingested"),
                        item["content_hash"],
                        json.dumps(item, ensure_ascii=False, default=str),
                    ),
                )
                inserted_ids.append(feedback_id)
            except sqlite3.IntegrityError:
                duplicate_ids.append(feedback_id)
    return {"inserted": len(inserted_ids), "duplicates": len(duplicate_ids), "inserted_ids": inserted_ids, "duplicate_ids": duplicate_ids}


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def load_feedback_window(
    lookback_days: int = 45,
    analysis_as_of: str | None = None,
    db_path: Path = DB_PATH,
) -> tuple[list[dict[str, Any]], str | None, str | None]:
    """Return one global analysis window, ordered by event time."""
    init_db(db_path)
    with _connect(db_path) as conn:
        if analysis_as_of is None:
            row = conn.execute("SELECT MAX(event_timestamp) AS value FROM feedback_events").fetchone()
            analysis_as_of = row["value"] if row and row["value"] else None
        if analysis_as_of is None:
            return [], None, None
        as_of = _parse_timestamp(analysis_as_of)
        window_start = (as_of - timedelta(days=lookback_days)).isoformat()
        rows = conn.execute(
            """
            SELECT payload FROM feedback_events
            WHERE event_timestamp >= ? AND event_timestamp <= ?
            ORDER BY event_timestamp ASC, feedback_id ASC
            """,
            (window_start, analysis_as_of),
        ).fetchall()
    return [json.loads(row["payload"]) for row in rows], analysis_as_of, window_start


def save_analysis_run(
    dashboard_payload: dict[str, Any],
    executive_summary: str,
    analysis_as_of: str,
    window_start: str,
    feedback_count: int,
    execution_engine: str,
    node_errors: list[dict[str, str]] | None = None,
    run_id: str | None = None,
    db_path: Path = DB_PATH,
) -> str:
    init_db(db_path)
    run_id = run_id or f"run_{uuid.uuid4().hex[:12]}"
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO analysis_runs(
                run_id, analysis_as_of, window_start, feedback_count, execution_engine,
                node_errors, dashboard_payload, executive_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                analysis_as_of,
                window_start,
                feedback_count,
                execution_engine,
                json.dumps(node_errors or [], ensure_ascii=False),
                json.dumps(dashboard_payload, ensure_ascii=False),
                executive_summary,
            ),
        )
    return run_id


def sync_alerts(
    alerts: list[dict[str, Any]],
    run_id: str,
    analysis_as_of: str,
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    """Upsert active alerts and resolve ones absent in two consecutive analysis runs."""
    init_db(db_path)
    active_fingerprints = {str(alert["fingerprint"]) for alert in alerts}
    with _connect(db_path) as conn:
        for alert in alerts:
            fingerprint = str(alert["fingerprint"])
            existing = conn.execute("SELECT first_seen_at FROM alerts WHERE fingerprint = ?", (fingerprint,)).fetchone()
            first_seen_at = existing["first_seen_at"] if existing else analysis_as_of
            conn.execute(
                """
                INSERT INTO alerts(
                    fingerprint, brand, topic, severity, status, first_seen_at, last_seen_at,
                    inactive_runs, evidence_ids, details, last_run_id
                ) VALUES (?, ?, ?, ?, 'open', ?, ?, 0, ?, ?, ?)
                ON CONFLICT(fingerprint) DO UPDATE SET
                    severity=excluded.severity,
                    status=CASE WHEN alerts.status='acknowledged' THEN 'acknowledged' ELSE 'open' END,
                    last_seen_at=excluded.last_seen_at,
                    inactive_runs=0, evidence_ids=excluded.evidence_ids, details=excluded.details,
                    last_run_id=excluded.last_run_id
                """,
                (
                    fingerprint,
                    alert["brand"],
                    alert["topic"],
                    alert["severity"],
                    first_seen_at,
                    analysis_as_of,
                    json.dumps(alert.get("evidence_ids", []), ensure_ascii=False),
                    json.dumps(alert, ensure_ascii=False),
                    run_id,
                ),
            )

        placeholders = ",".join("?" for _ in active_fingerprints) or "''"
        params: list[Any] = list(active_fingerprints)
        rows = conn.execute(
            f"SELECT fingerprint, inactive_runs, status FROM alerts WHERE status IN ('open', 'acknowledged') AND fingerprint NOT IN ({placeholders})",
            params,
        ).fetchall()
        for row in rows:
            inactive_runs = int(row["inactive_runs"]) + 1
            status = "resolved" if inactive_runs >= 2 else row["status"]
            conn.execute(
                "UPDATE alerts SET inactive_runs = ?, status = ?, last_run_id = ? WHERE fingerprint = ?",
                (inactive_runs, status, run_id, row["fingerprint"]),
            )
    return [item for item in list_alerts(db_path=db_path) if item["status"] in {"open", "acknowledged"}]


def list_alerts(status: str | None = None, db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    init_db(db_path)
    query = "SELECT * FROM alerts"
    params: tuple[Any, ...] = ()
    if status:
        query += " WHERE status = ?"
        params = (status,)
    query += " ORDER BY CASE severity WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, last_seen_at DESC"
    with _connect(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["evidence_ids"] = json.loads(item.pop("evidence_ids"))
        item["details"] = json.loads(item.pop("details"))
        result.append(item)
    return result


def set_alert_status(fingerprint: str, status: str, db_path: Path = DB_PATH) -> bool:
    if status not in {"open", "acknowledged", "resolved"}:
        raise ValueError("Alert status must be open, acknowledged, or resolved.")
    init_db(db_path)
    with _connect(db_path) as conn:
        cursor = conn.execute("UPDATE alerts SET status = ? WHERE fingerprint = ?", (status, fingerprint))
        return cursor.rowcount > 0


def latest_analysis_run(db_path: Path = DB_PATH) -> dict[str, Any] | None:
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM analysis_runs ORDER BY analysis_as_of DESC, created_at DESC LIMIT 1"
        ).fetchone()
    if not row:
        return None
    result = dict(row)
    result["dashboard_payload"] = json.loads(result["dashboard_payload"])
    result["node_errors"] = json.loads(result["node_errors"])
    return result


# Compatibility names retained for any existing caller.
def save_insight_run(payload: dict[str, Any], db_path: Path = DB_PATH) -> int:
    analysis_as_of = payload.get("analysis_as_of") or _utc_now()
    run_id = save_analysis_run(payload, "", analysis_as_of, analysis_as_of, 0, "compatibility", db_path=db_path)
    return int(hash(run_id) & 0x7FFFFFFF)


def latest_insight_run(db_path: Path = DB_PATH) -> dict[str, Any] | None:
    run = latest_analysis_run(db_path)
    return run["dashboard_payload"] if run else None
