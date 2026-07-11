from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from simulation.config import simulation_data_dir


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connection(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        with conn:
            yield conn
    finally:
        conn.close()


class SimulationStateStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or simulation_data_dir() / "simulation_state.db"
        self.init()

    def init(self) -> None:
        with connection(self.path) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS producer_state (
                    source TEXT PRIMARY KEY,
                    row_index INTEGER NOT NULL DEFAULT 0,
                    total_rows INTEGER NOT NULL DEFAULT 0,
                    emitted_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'idle',
                    interval_seconds REAL NOT NULL DEFAULT 5,
                    last_emit_at TEXT,
                    last_error TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS controls (
                    source TEXT PRIMARY KEY,
                    paused INTEGER NOT NULL DEFAULT 0,
                    speed_multiplier REAL NOT NULL DEFAULT 1,
                    burst_remaining INTEGER NOT NULL DEFAULT 0,
                    producer_interval_seconds REAL,
                    crawler_poll_seconds REAL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS event_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    source TEXT NOT NULL,
                    component TEXT NOT NULL,
                    level TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    message TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_event_log_created ON event_log(id DESC);
            """)
            control_columns = {row["name"] for row in conn.execute("PRAGMA table_info(controls)").fetchall()}
            if "producer_interval_seconds" not in control_columns:
                conn.execute("ALTER TABLE controls ADD COLUMN producer_interval_seconds REAL")
            if "crawler_poll_seconds" not in control_columns:
                conn.execute("ALTER TABLE controls ADD COLUMN crawler_poll_seconds REAL")

    def log(self, source: str, component: str, event_type: str, message: str, level: str = "info", details: dict[str, Any] | None = None) -> int:
        with connection(self.path) as conn:
            cursor = conn.execute(
                "INSERT INTO event_log(created_at,source,component,level,event_type,message,details) VALUES(?,?,?,?,?,?,?)",
                (utc_now(), source, component, level, event_type, message, json.dumps(details or {}, ensure_ascii=False)),
            )
            return int(cursor.lastrowid)

    def update_producer(self, source: str, **fields: Any) -> None:
        now = utc_now()
        with connection(self.path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO producer_state(source,updated_at) VALUES(?,?)", (source, now)
            )
            allowed = {"row_index", "total_rows", "emitted_count", "status", "interval_seconds", "last_emit_at", "last_error"}
            updates = {key: value for key, value in fields.items() if key in allowed}
            updates["updated_at"] = now
            clause = ", ".join(f"{key}=?" for key in updates)
            conn.execute(f"UPDATE producer_state SET {clause} WHERE source=?", (*updates.values(), source))

    def producer_status(self, source: str) -> dict[str, Any]:
        with connection(self.path) as conn:
            row = conn.execute("SELECT * FROM producer_state WHERE source=?", (source,)).fetchone()
            control = conn.execute("SELECT * FROM controls WHERE source=?", (source,)).fetchone()
        result = dict(row) if row else {"source": source, "row_index": 0, "total_rows": 0, "emitted_count": 0, "status": "not_started"}
        result["control"] = dict(control) if control else {
            "source": source, "paused": 0, "speed_multiplier": 1.0, "burst_remaining": 0,
            "producer_interval_seconds": None, "crawler_poll_seconds": None,
        }
        return result

    def get_control(self, source: str) -> dict[str, Any]:
        with connection(self.path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO controls(source,updated_at) VALUES(?,?)", (source, utc_now())
            )
            row = conn.execute("SELECT * FROM controls WHERE source=?", (source,)).fetchone()
        return dict(row)

    def set_control(
        self,
        source: str,
        *,
        paused: bool | None = None,
        speed_multiplier: float | None = None,
        burst_remaining: int | None = None,
        producer_interval_seconds: float | None = None,
        crawler_poll_seconds: float | None = None,
    ) -> dict[str, Any]:
        current = self.get_control(source)
        values = {
            "paused": int(paused) if paused is not None else current["paused"],
            "speed_multiplier": max(0.1, min(100.0, float(speed_multiplier))) if speed_multiplier is not None else current["speed_multiplier"],
            "burst_remaining": max(0, int(burst_remaining)) if burst_remaining is not None else current["burst_remaining"],
            "producer_interval_seconds": (
                max(0.1, min(3600.0, float(producer_interval_seconds)))
                if producer_interval_seconds is not None else current.get("producer_interval_seconds")
            ),
            "crawler_poll_seconds": (
                max(0.5, min(3600.0, float(crawler_poll_seconds)))
                if crawler_poll_seconds is not None else current.get("crawler_poll_seconds")
            ),
        }
        with connection(self.path) as conn:
            conn.execute(
                "UPDATE controls SET paused=?,speed_multiplier=?,burst_remaining=?,producer_interval_seconds=?,crawler_poll_seconds=?,updated_at=? WHERE source=?",
                (
                    values["paused"], values["speed_multiplier"], values["burst_remaining"],
                    values["producer_interval_seconds"], values["crawler_poll_seconds"], utc_now(), source,
                ),
            )
        return self.get_control(source)

    def consume_burst(self, source: str, amount: int) -> None:
        with connection(self.path) as conn:
            conn.execute(
                "UPDATE controls SET burst_remaining=MAX(0,burst_remaining-?),updated_at=? WHERE source=?",
                (amount, utc_now(), source),
            )

    def events(self, after_id: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        with connection(self.path) as conn:
            rows = conn.execute(
                "SELECT * FROM event_log WHERE id>? ORDER BY id ASC LIMIT ?", (after_id, limit)
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["details"] = json.loads(item["details"])
            result.append(item)
        return result


class PlatformStore:
    def __init__(self, source: str, path: Path | None = None) -> None:
        self.source = source
        self.path = path or simulation_data_dir() / "platforms" / f"{source}.db"
        self.init()

    def init(self) -> None:
        with connection(self.path) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS events (
                    cursor INTEGER PRIMARY KEY AUTOINCREMENT,
                    external_id TEXT NOT NULL UNIQUE,
                    source_created_at TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_platform_cursor ON events(cursor);
            """)

    def ingest(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        inserted = 0
        duplicates = 0
        assignments = []
        with connection(self.path) as conn:
            for item in items:
                try:
                    cursor = conn.execute(
                        "INSERT INTO events(external_id,source_created_at,received_at,payload) VALUES(?,?,?,?)",
                        (
                            str(item["external_id"]), str(item.get("source_created_at") or utc_now()), utc_now(),
                            json.dumps(item.get("raw_payload", {}), ensure_ascii=False, default=str),
                        ),
                    ).lastrowid
                    inserted += 1
                except sqlite3.IntegrityError:
                    row = conn.execute("SELECT cursor FROM events WHERE external_id=?", (str(item["external_id"]),)).fetchone()
                    cursor = row["cursor"]
                    duplicates += 1
                assignments.append({"external_id": str(item["external_id"]), "cursor": int(cursor)})
        return {"inserted": inserted, "duplicates": duplicates, "assignments": assignments}

    def page(self, after_cursor: int, limit: int) -> dict[str, Any]:
        with connection(self.path) as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE cursor>? ORDER BY cursor ASC LIMIT ?", (after_cursor, limit + 1)
            ).fetchall()
            count = conn.execute("SELECT COUNT(*) AS value FROM events").fetchone()["value"]
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = []
        for row in rows:
            items.append({
                "cursor": row["cursor"], "external_id": row["external_id"],
                "source_created_at": row["source_created_at"], "platform_received_at": row["received_at"],
                "raw_payload": json.loads(row["payload"]),
            })
        return {
            "source": self.source, "items": items,
            "next_cursor": items[-1]["cursor"] if items else after_cursor,
            "has_more": has_more, "platform_record_count": int(count), "server_time": utc_now(),
        }

    def get(self, external_id: str) -> dict[str, Any] | None:
        with connection(self.path) as conn:
            row = conn.execute("SELECT * FROM events WHERE external_id=?", (external_id,)).fetchone()
        if not row:
            return None
        return {"cursor": row["cursor"], "external_id": row["external_id"], "source_created_at": row["source_created_at"], "platform_received_at": row["received_at"], "raw_payload": json.loads(row["payload"])}

    def metadata(self) -> dict[str, Any]:
        with connection(self.path) as conn:
            row = conn.execute("SELECT COUNT(*) AS count,COALESCE(MAX(cursor),0) AS latest_cursor FROM events").fetchone()
        return {"source": self.source, "stored_records": int(row["count"]), "latest_cursor": int(row["latest_cursor"]), "server_time": utc_now()}


class LandingStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or simulation_data_dir() / "landing.db"
        self.init()

    def init(self) -> None:
        with connection(self.path) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS raw_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    source_cursor INTEGER NOT NULL,
                    source_created_at TEXT,
                    collected_at TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    UNIQUE(source,external_id)
                );
                CREATE INDEX IF NOT EXISTS idx_raw_source_cursor ON raw_events(source,source_cursor);
                CREATE TABLE IF NOT EXISTS crawler_checkpoints (
                    source TEXT PRIMARY KEY,
                    cursor INTEGER NOT NULL DEFAULT 0,
                    last_poll_at TEXT,
                    last_success_at TEXT,
                    last_batch_size INTEGER NOT NULL DEFAULT 0,
                    total_collected INTEGER NOT NULL DEFAULT 0,
                    duplicate_count INTEGER NOT NULL DEFAULT 0,
                    failed_polls INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT
                );
                CREATE TABLE IF NOT EXISTS polling_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    completed_at TEXT,
                    cursor_before INTEGER NOT NULL,
                    cursor_after INTEGER,
                    received INTEGER NOT NULL DEFAULT 0,
                    inserted INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    error TEXT
                );
            """)

    def checkpoint(self, source: str) -> dict[str, Any]:
        with connection(self.path) as conn:
            conn.execute("INSERT OR IGNORE INTO crawler_checkpoints(source) VALUES(?)", (source,))
            row = conn.execute("SELECT * FROM crawler_checkpoints WHERE source=?", (source,)).fetchone()
        return dict(row)

    def save_page(self, source: str, items: list[dict[str, Any]], next_cursor: int) -> dict[str, int]:
        inserted = 0
        duplicates = 0
        with connection(self.path) as conn:
            conn.execute("INSERT OR IGNORE INTO crawler_checkpoints(source) VALUES(?)", (source,))
            for item in items:
                payload = json.dumps(item.get("raw_payload", {}), ensure_ascii=False, sort_keys=True, default=str)
                digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO raw_events(source,external_id,source_cursor,source_created_at,collected_at,payload,payload_hash) VALUES(?,?,?,?,?,?,?)",
                    (source, item["external_id"], item["cursor"], item.get("source_created_at"), utc_now(), payload, digest),
                )
                if cursor.rowcount:
                    inserted += 1
                else:
                    duplicates += 1
            conn.execute(
                "UPDATE crawler_checkpoints SET cursor=?,last_poll_at=?,last_success_at=?,last_batch_size=?,total_collected=total_collected+?,duplicate_count=duplicate_count+?,last_error=NULL WHERE source=?",
                (next_cursor, utc_now(), utc_now(), len(items), inserted, duplicates, source),
            )
        return {"inserted": inserted, "duplicates": duplicates}

    def record_failure(self, source: str, error: str) -> None:
        with connection(self.path) as conn:
            conn.execute("INSERT OR IGNORE INTO crawler_checkpoints(source) VALUES(?)", (source,))
            conn.execute(
                "UPDATE crawler_checkpoints SET last_poll_at=?,failed_polls=failed_polls+1,last_error=? WHERE source=?",
                (utc_now(), error[:500], source),
            )

    def record_poll_run(
        self,
        source: str,
        started_at: str,
        cursor_before: int,
        cursor_after: int,
        received: int,
        inserted: int,
        status: str,
        error: str | None = None,
    ) -> None:
        with connection(self.path) as conn:
            conn.execute(
                "INSERT INTO polling_runs(source,started_at,completed_at,cursor_before,cursor_after,received,inserted,status,error) VALUES(?,?,?,?,?,?,?,?,?)",
                (source, started_at, utc_now(), cursor_before, cursor_after, received, inserted, status, error),
            )

    def source_status(self, source: str) -> dict[str, Any]:
        checkpoint = self.checkpoint(source)
        with connection(self.path) as conn:
            row = conn.execute("SELECT COUNT(*) AS count,MAX(collected_at) AS latest FROM raw_events WHERE source=?", (source,)).fetchone()
        checkpoint["landing_records"] = int(row["count"])
        checkpoint["latest_collected_at"] = row["latest"]
        return checkpoint

    def totals(self) -> dict[str, int]:
        with connection(self.path) as conn:
            row = conn.execute("SELECT COUNT(*) AS records,COUNT(DISTINCT source) AS sources FROM raw_events").fetchone()
            checkpoint = conn.execute("SELECT COALESCE(SUM(duplicate_count),0) AS duplicates,COALESCE(SUM(failed_polls),0) AS failed FROM crawler_checkpoints").fetchone()
        return {"records": int(row["records"]), "sources": int(row["sources"]), "duplicates": int(checkpoint["duplicates"]), "failed_polls": int(checkpoint["failed"])}

    def recent(self, source: str, limit: int = 20) -> list[dict[str, Any]]:
        with connection(self.path) as conn:
            rows = conn.execute(
                "SELECT source,external_id,source_cursor,source_created_at,collected_at,payload FROM raw_events WHERE source=? ORDER BY id DESC LIMIT ?",
                (source, limit),
            ).fetchall()
        return [{**dict(row), "payload": json.loads(row["payload"])} for row in rows]
