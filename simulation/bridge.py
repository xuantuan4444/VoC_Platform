"""PipelineBridge — connect simulation landing.db to VoC insight pipeline.

Reads unprocessed events from landing.db, normalizes via platform-specific
normalizers, feeds to the VoC LangGraph pipeline, and tracks progress via
ingestion_watermarks in voc.db.

Usage:
    # Standalone
    bridge = PipelineBridge()
    result = bridge.process_all_sources()
    print(result)

    # Per-source (typically called from crawler after poll_once)
    bridge = PipelineBridge()
    result = bridge.process_source("shopee")
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from simulation.config import simulation_data_dir
from simulation.normalizer import normalize as normalize_event
from simulation.storage import LandingStore


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_landing_db_path() -> Path:
    """Return the landing.db path used by the simulation crawler."""
    return simulation_data_dir() / "landing.db"


class PipelineBridge:
    """Bridge between simulation landing.db and VoC analysis pipeline.

    Reads unprocessed events per source using a watermark cursor, normalizes
    them, runs the full insight pipeline, and updates the watermark so the
    same event is never processed twice.
    """

    def __init__(
        self,
        landing_db_path: Path | None = None,
        voc_db: Any = None,
    ) -> None:
        """
        Parameters
        ----------
        landing_db_path : Path, optional
            Path to landing.db. Defaults to simulation data dir.
        voc_db : DatabaseManager, optional
            VoC database manager. Lazily imported if None (uses default path).
        """
        self.landing_path = landing_db_path or _get_landing_db_path()
        self._voc_db = voc_db
        self._state_store = None

    # ── lazy imports to avoid circular deps ──────────────────────────────

    @property
    def voc_db(self):
        """Lazy-load the VoC DatabaseManager."""
        if self._voc_db is None:
            from store.db import DatabaseManager
            self._voc_db = DatabaseManager()
            self._voc_db.init_db()
        return self._voc_db

    @property
    def state_store(self):
        """Lazy-load the simulation state store for event logging."""
        if self._state_store is None:
            from simulation.storage import SimulationStateStore
            self._state_store = SimulationStateStore()
        return self._state_store

    # ── landing.db queries ───────────────────────────────────────────────

    def _landing_connection(self) -> sqlite3.Connection:
        """Open a read-only connection to landing.db."""
        conn = sqlite3.connect(str(self.landing_path), timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def get_unprocessed_events(self, source: str) -> list[dict[str, Any]]:
        """Return raw_events from landing.db that haven't been processed yet.

        Uses the watermark in voc.db.ingestion_watermarks to determine the
        starting point.
        """
        watermark = self._read_watermark(source)
        last_id = watermark.get("last_landing_id", 0)

        conn = self._landing_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM raw_events WHERE source = ? AND id > ? ORDER BY id ASC",
                (source, last_id),
            ).fetchall()
            events = []
            for row in rows:
                item = dict(row)
                # payload is stored as JSON string; parse it
                raw_payload = item.get("payload", "{}")
                if isinstance(raw_payload, str):
                    try:
                        raw_payload = json.loads(raw_payload)
                    except (json.JSONDecodeError, TypeError):
                        raw_payload = {}
                item["raw_payload"] = raw_payload
                events.append(item)
            return events
        finally:
            conn.close()

    def _read_watermark(self, source: str) -> dict[str, Any]:
        """Read watermark from voc.db for a source."""
        try:
            with self.voc_db.connect() as conn:
                wm = self.voc_db.watermarks.get(conn, source)
            if wm is not None:
                return wm.to_dict()
        except Exception:
            pass
        return {"source": source, "last_landing_id": 0, "total_processed": 0}

    def _write_watermark(
        self,
        source: str,
        last_landing_id: int,
        total_processed_delta: int,
        pipeline_run_id: str | None = None,
    ) -> None:
        """Update (or create) the watermark for a source."""
        from store.models import IngestionWatermark

        now = _utc_now()
        try:
            with self.voc_db.connect() as conn:
                existing = self.voc_db.watermarks.get(conn, source)
                if existing is not None:
                    existing.last_landing_id = last_landing_id
                    existing.total_processed += total_processed_delta
                    existing.last_processed_at = now
                    existing.updated_at = now
                    if pipeline_run_id:
                        existing.last_pipeline_run_id = pipeline_run_id
                    self.voc_db.watermarks.upsert(conn, existing)
                else:
                    wm = IngestionWatermark(
                        source=source,
                        last_landing_id=last_landing_id,
                        last_processed_at=now,
                        total_processed=total_processed_delta,
                        last_pipeline_run_id=pipeline_run_id,
                        created_at=now,
                        updated_at=now,
                    )
                    self.voc_db.watermarks.upsert(conn, wm)
        except Exception as exc:
            # Log but don't crash — watermark update failure shouldn't
            # kill the crawler cycle
            try:
                self.state_store.log(
                    source, "bridge", "watermark_error",
                    f"Failed to update watermark: {exc}", level="error",
                )
            except Exception:
                pass

    # ── processing ───────────────────────────────────────────────────────

    def process_source(self, source: str) -> dict[str, Any]:
        """Process all unprocessed events from a single simulation source.

        1. Read watermark → determine last processed landing_id
        2. Fetch all raw_events with id > watermark
        3. Normalize via platform normalizer
        4. Run VoC insight pipeline
        5. Update watermark

        Returns a dict with processing stats.
        """
        watermark = self._read_watermark(source)
        last_id = watermark.get("last_landing_id", 0)

        # Fetch unprocessed events
        events = self.get_unprocessed_events(source)

        if not events:
            return {
                "source": source,
                "status": "no_new_events",
                "processed": 0,
                "last_landing_id": last_id,
            }

        # Normalize
        normalized: list[dict[str, Any]] = []
        max_landing_id = last_id
        for event in events:
            try:
                raw = event.get("raw_payload", {})
                if not isinstance(raw, dict):
                    raw = {}
                fb = normalize_event(source, raw)
                # Attach landing metadata for traceability
                fb.setdefault("metadata", {})
                fb["metadata"]["_landing_id"] = int(event.get("id", 0))
                fb["metadata"]["_landing_external_id"] = str(event.get("external_id", ""))
                fb["metadata"]["_landing_source_cursor"] = int(event.get("source_cursor", 0))
                normalized.append(fb)
                max_landing_id = max(max_landing_id, int(event.get("id", 0)))
            except Exception as exc:
                try:
                    self.state_store.log(
                        source, "bridge", "normalize_error",
                        f"Failed to normalize event {event.get('id')}: {exc}",
                        level="warning",
                    )
                except Exception:
                    pass

        if not normalized:
            return {
                "source": source,
                "status": "normalization_failed",
                "processed": 0,
                "last_landing_id": last_id,
            }

        # Run VoC pipeline
        pipeline_run_id: str | None = None
        try:
            from graph.insight_graph import run_pipeline_with_graph

            state = run_pipeline_with_graph(
                feedbacks=normalized,
                db=self.voc_db,
            )
            # Extract run_id from pipeline state
            pipeline_run_id = state.get("pipeline_run_id") if isinstance(state, dict) else None
            if pipeline_run_id is None and isinstance(state, dict):
                # Try to get from pipeline_runs table via the last inserted run
                pass

            # Count errors from pipeline. If persistence or any node failed,
            # do not advance the watermark; otherwise those landing events are
            # considered processed even though they were not safely persisted.
            error_count = 0
            errors = []
            if isinstance(state, dict):
                errors = state.get("errors", []) or []
                error_count = len(errors) if isinstance(errors, list) else 0

            if error_count:
                try:
                    self.state_store.log(
                        source, "bridge", "pipeline_error",
                        f"Pipeline completed with {error_count} error(s); watermark not advanced",
                        level="error",
                        details={"errors": errors[:5] if isinstance(errors, list) else errors},
                    )
                except Exception:
                    pass
                return {
                    "source": source,
                    "status": "pipeline_failed",
                    "processed": 0,
                    "attempted": len(normalized),
                    "last_landing_id": last_id,
                    "errors": errors[:5] if isinstance(errors, list) else errors,
                }

            status = "completed"
        except Exception as exc:
            try:
                self.state_store.log(
                    source, "bridge", "pipeline_error",
                    f"Pipeline failed for {len(normalized)} events: {exc}",
                    level="error",
                )
            except Exception:
                pass
            return {
                "source": source,
                "status": "pipeline_failed",
                "processed": 0,
                "attempted": len(normalized),
                "last_landing_id": last_id,  # watermark NOT advanced on failure
                "error": str(exc)[:500],
            }

        # Update watermark ONLY on success
        self._write_watermark(
            source=source,
            last_landing_id=max_landing_id,
            total_processed_delta=len(normalized),
            pipeline_run_id=pipeline_run_id,
        )

        # Log success
        try:
            self.state_store.log(
                source, "bridge", "bridge_processed",
                f"Processed {len(normalized)} event(s); "
                f"watermark {last_id} → {max_landing_id}",
                details={
                    "processed": len(normalized),
                    "watermark_before": last_id,
                    "watermark_after": max_landing_id,
                    "pipeline_run_id": pipeline_run_id,
                },
            )
        except Exception:
            pass

        return {
            "source": source,
            "status": status,
            "processed": len(normalized),
            "last_landing_id": max_landing_id,
            "pipeline_run_id": pipeline_run_id,
        }

    def process_all_sources(self) -> dict[str, Any]:
        """Process unprocessed events from all 6 simulation sources in one run.

        The bridge still reads watermarks per source, but it normalizes every
        unprocessed landing event into one unified feedback list and calls the
        VoC insight pipeline once. This keeps dashboard synthesis aligned with
        the full cross-source batch instead of the last source processed.
        """
        sources = ["shopee", "tiktokshop", "guardian_ecom", "chat", "competitor", "threads"]
        results: dict[str, dict[str, Any]] = {}
        per_source: dict[str, dict[str, Any]] = {}
        normalized: list[dict[str, Any]] = []
        normalize_errors: list[dict[str, Any]] = []

        # 1) Read and normalize all sources into one canonical feedback list.
        for source in sources:
            watermark = self._read_watermark(source)
            last_id = int(watermark.get("last_landing_id", 0) or 0)
            events = self.get_unprocessed_events(source)

            per_source[source] = {
                "last_id": last_id,
                "max_landing_id": last_id,
                "processed": 0,
                "attempted": len(events),
            }

            if not events:
                results[source] = {
                    "source": source,
                    "status": "no_new_events",
                    "processed": 0,
                    "last_landing_id": last_id,
                    "pipeline_run_id": None,
                }
                continue

            for event in events:
                try:
                    raw = event.get("raw_payload", {})
                    if not isinstance(raw, dict):
                        raw = {}
                    fb = normalize_event(source, raw)
                    fb.setdefault("metadata", {})
                    fb["metadata"]["_landing_id"] = int(event.get("id", 0))
                    fb["metadata"]["_landing_external_id"] = str(event.get("external_id", ""))
                    fb["metadata"]["_landing_source_cursor"] = int(event.get("source_cursor", 0))
                    normalized.append(fb)

                    landing_id = int(event.get("id", 0))
                    per_source[source]["max_landing_id"] = max(
                        int(per_source[source]["max_landing_id"]), landing_id
                    )
                    per_source[source]["processed"] = int(per_source[source]["processed"]) + 1
                except Exception as exc:
                    error = {
                        "source": source,
                        "landing_id": event.get("id"),
                        "error": str(exc)[:500],
                    }
                    normalize_errors.append(error)
                    try:
                        self.state_store.log(
                            source,
                            "bridge",
                            "normalize_error",
                            f"Failed to normalize event {event.get('id')}: {exc}",
                            level="warning",
                        )
                    except Exception:
                        pass

            if int(per_source[source]["processed"]):
                results[source] = {
                    "source": source,
                    "status": "prepared",
                    "processed": 0,
                    "attempted": int(per_source[source]["attempted"]),
                    "last_landing_id": last_id,
                    "pipeline_run_id": None,
                }
            else:
                results[source] = {
                    "source": source,
                    "status": "normalization_failed",
                    "processed": 0,
                    "attempted": int(per_source[source]["attempted"]),
                    "last_landing_id": last_id,
                    "pipeline_run_id": None,
                }

        if not normalized:
            return {
                "results": results,
                "total_processed": 0,
                "total_failed": sum(1 for r in results.values() if r["status"] == "normalization_failed"),
                "pipeline_run_id": None,
                "batch_mode": True,
                "server_time": _utc_now(),
            }

        # If normalization produced any errors, do not run a partial batch. This
        # prevents advancing source watermarks past malformed landing events.
        if normalize_errors:
            for source, info in per_source.items():
                if int(info.get("attempted", 0)):
                    results[source] = {
                        "source": source,
                        "status": "normalization_failed",
                        "processed": 0,
                        "attempted": int(info.get("attempted", 0)),
                        "last_landing_id": int(info.get("last_id", 0)),
                        "pipeline_run_id": None,
                    }
            return {
                "results": results,
                "total_processed": 0,
                "total_failed": sum(1 for r in results.values() if r["status"] == "normalization_failed"),
                "pipeline_run_id": None,
                "batch_mode": True,
                "errors": normalize_errors[:10],
                "server_time": _utc_now(),
            }

        # 2) Run the full VoC graph once for the cross-source batch.
        pipeline_run_id: str | None = None
        try:
            from graph.insight_graph import run_pipeline_with_graph

            state = run_pipeline_with_graph(
                feedbacks=normalized,
                db=self.voc_db,
            )
            pipeline_run_id = state.get("pipeline_run_id") if isinstance(state, dict) else None

            errors = []
            if isinstance(state, dict):
                errors = state.get("errors", []) or []
            error_count = len(errors) if isinstance(errors, list) else 0

            if error_count:
                for source, info in per_source.items():
                    if int(info.get("processed", 0)):
                        results[source] = {
                            "source": source,
                            "status": "pipeline_failed",
                            "processed": 0,
                            "attempted": int(info.get("processed", 0)),
                            "last_landing_id": int(info.get("last_id", 0)),
                            "pipeline_run_id": pipeline_run_id,
                            "errors": errors[:5] if isinstance(errors, list) else errors,
                        }
                        try:
                            self.state_store.log(
                                source,
                                "bridge",
                                "pipeline_error",
                                f"Batch pipeline completed with {error_count} error(s); watermark not advanced",
                                level="error",
                                details={"errors": errors[:5] if isinstance(errors, list) else errors},
                            )
                        except Exception:
                            pass
                return {
                    "results": results,
                    "total_processed": 0,
                    "total_failed": sum(1 for r in results.values() if r["status"] == "pipeline_failed"),
                    "pipeline_run_id": pipeline_run_id,
                    "batch_mode": True,
                    "errors": errors[:10] if isinstance(errors, list) else errors,
                    "server_time": _utc_now(),
                }
        except Exception as exc:
            for source, info in per_source.items():
                if int(info.get("processed", 0)):
                    results[source] = {
                        "source": source,
                        "status": "pipeline_failed",
                        "processed": 0,
                        "attempted": int(info.get("processed", 0)),
                        "last_landing_id": int(info.get("last_id", 0)),
                        "pipeline_run_id": None,
                        "error": str(exc)[:500],
                    }
                    try:
                        self.state_store.log(
                            source,
                            "bridge",
                            "pipeline_error",
                            f"Batch pipeline failed for {len(normalized)} event(s): {exc}",
                            level="error",
                        )
                    except Exception:
                        pass
            return {
                "results": results,
                "total_processed": 0,
                "total_failed": sum(1 for r in results.values() if r["status"] == "pipeline_failed"),
                "pipeline_run_id": None,
                "batch_mode": True,
                "error": str(exc)[:500],
                "server_time": _utc_now(),
            }

        # 3) Only after the single graph run succeeds, advance each source watermark.
        total_processed = 0
        for source, info in per_source.items():
            processed = int(info.get("processed", 0))
            if not processed:
                continue
            max_landing_id = int(info.get("max_landing_id", info.get("last_id", 0)))
            self._write_watermark(
                source=source,
                last_landing_id=max_landing_id,
                total_processed_delta=processed,
                pipeline_run_id=pipeline_run_id,
            )
            total_processed += processed
            results[source] = {
                "source": source,
                "status": "completed",
                "processed": processed,
                "last_landing_id": max_landing_id,
                "pipeline_run_id": pipeline_run_id,
            }
            try:
                self.state_store.log(
                    source,
                    "bridge",
                    "bridge_processed",
                    f"Batch processed {processed} event(s); "
                    f"watermark {info.get('last_id', 0)} ? {max_landing_id}",
                    details={
                        "processed": processed,
                        "watermark_before": int(info.get("last_id", 0)),
                        "watermark_after": max_landing_id,
                        "pipeline_run_id": pipeline_run_id,
                        "batch_mode": True,
                    },
                )
            except Exception:
                pass

        return {
            "results": results,
            "total_processed": total_processed,
            "total_failed": 0,
            "pipeline_run_id": pipeline_run_id,
            "batch_mode": True,
            "server_time": _utc_now(),
        }

