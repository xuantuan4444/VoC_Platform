from __future__ import annotations

import argparse
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from simulation.config import SourceConfig, load_sources, simulation_data_dir
from simulation.http import request_json
from simulation.storage import LandingStore, SimulationStateStore, utc_now


def _crawler_pause_path() -> Path:
    return simulation_data_dir() / "crawler_pause.json"


def crawler_paused_by_processor() -> bool:
    path = _crawler_pause_path()
    if not path.exists():
        return False
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not payload.get("paused"):
            return False
        updated_at = payload.get("updated_at")
        if updated_at:
            updated = datetime.fromisoformat(str(updated_at).replace("Z", "+00:00"))
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
            if (datetime.now(timezone.utc) - updated).total_seconds() > 600:
                return False
        return True
    except Exception:
        return False


class BatchBridgeTrigger:
    """Debounced bridge adapter used by crawler workers.

    SourceCrawler expects a bridge object with process_source(source). Instead
    of running LangGraph per source, this adapter schedules one cross-source
    PipelineBridge.process_all_sources() call shortly after crawler insertions.
    Multiple source polls within the debounce window collapse into one run.
    """

    def __init__(self, state: SimulationStateStore, debounce_seconds: float = 2.0) -> None:
        from simulation.bridge import PipelineBridge

        self.bridge = PipelineBridge()
        self.state = state
        self.debounce_seconds = debounce_seconds
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._running = False
        self._pending_sources: set[str] = set()

    def process_source(self, source: str) -> dict[str, Any]:
        with self._lock:
            self._pending_sources.add(source)
            if self._timer is None and not self._running:
                self._timer = threading.Timer(self.debounce_seconds, self._run_batch)
                self._timer.daemon = True
                self._timer.start()
        return {
            "source": source,
            "status": "scheduled_batch",
            "processed": 0,
            "batch_mode": True,
            "debounce_seconds": self.debounce_seconds,
        }

    def _run_batch(self) -> None:
        with self._lock:
            self._timer = None
            if self._running:
                return
            self._running = True
            sources = sorted(self._pending_sources)
            self._pending_sources.clear()
        try:
            result = self.bridge.process_all_sources()
            try:
                self.state.log(
                    "system",
                    "bridge",
                    "batch_bridge_completed",
                    f"Batch bridge completed: {result.get('total_processed', 0)} processed",
                    details={"triggered_by_sources": sources, **result},
                )
            except Exception:
                pass
            print(json.dumps({"component": "batch_bridge", "triggered_by_sources": sources, **result}, ensure_ascii=False), flush=True)
        except Exception as exc:  # noqa: BLE001
            try:
                self.state.log(
                    "system",
                    "bridge",
                    "batch_bridge_error",
                    f"Batch bridge failed: {exc}",
                    level="error",
                )
            except Exception:
                pass
            print(json.dumps({"component": "batch_bridge", "status": "error", "error": str(exc)[:500]}, ensure_ascii=False), flush=True)
        finally:
            with self._lock:
                self._running = False
                if self._pending_sources and self._timer is None:
                    self._timer = threading.Timer(self.debounce_seconds, self._run_batch)
                    self._timer.daemon = True
                    self._timer.start()


class SourceCrawler:
    def __init__(
        self,
        config: SourceConfig,
        landing: LandingStore | None = None,
        state: SimulationStateStore | None = None,
        bridge: Any = None,
    ) -> None:
        self.config = config
        self.landing = landing or LandingStore()
        self.state = state or SimulationStateStore()
        self.bridge = bridge

    def _fetch_page(self, cursor: int) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                return request_json(
                    f"{self.config.base_url}/api/v1/events",
                    query={"after_cursor": cursor, "limit": self.config.crawler_page_size},
                    timeout=8,
                )
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < 2:
                    time.sleep(0.2 * (2 ** attempt))
        raise RuntimeError(f"Polling failed after 3 attempts: {last_error}") from last_error

    def poll_once(self) -> dict[str, Any]:
        source = self.config.name
        if crawler_paused_by_processor():
            return {"source": source, "status": "paused_by_processor", "received": 0, "inserted": 0, "duplicates": 0}
        checkpoint = self.landing.checkpoint(source)
        cursor_before = int(checkpoint["cursor"])
        cursor = cursor_before
        total_received = 0
        total_inserted = 0
        total_duplicates = 0
        started_at = utc_now()
        try:
            # Fetch every page currently available on the platform. The demo
            # remains low-volume after reset because producers emit gradually;
            # crawler should drain the current platform backlog at each poll.
            while True:
                response = self._fetch_page(cursor)
                if response.get("source") != source:
                    raise RuntimeError(f"Source mismatch: expected {source}, received {response.get('source')}")
                items = list(response.get("items") or [])
                next_cursor = int(response.get("next_cursor", cursor))
                if next_cursor < cursor:
                    raise RuntimeError(f"Cursor moved backwards from {cursor} to {next_cursor}")
                saved = self.landing.save_page(source, items, next_cursor)
                total_received += len(items)
                total_inserted += saved["inserted"]
                total_duplicates += saved["duplicates"]
                cursor = next_cursor
                if not response.get("has_more"):
                    break
            self.landing.record_poll_run(
                source, started_at, cursor_before, cursor, total_received, total_inserted, "success"
            )
            if total_received:
                self.state.log(
                    source, "crawler", "crawler_collect",
                    f"Collected {total_inserted} new event(s); cursor {cursor_before} → {cursor}",
                    details={"received": total_received, "inserted": total_inserted, "duplicates": total_duplicates, "cursor": cursor},
                )
            result = {
                "source": source, "status": "success", "cursor_before": cursor_before, "cursor_after": cursor,
                "received": total_received, "inserted": total_inserted, "duplicates": total_duplicates,
            }
            # ── Bridge: auto-analyze new events ───────────────────────────
            if self.bridge is not None and total_inserted > 0:
                try:
                    bridge_result = self.bridge.process_source(source)
                    result["bridge"] = bridge_result
                    self.state.log(
                        source, "bridge", "bridge_triggered",
                        f"Pipeline completed: {bridge_result.get('status')} "
                        f"({bridge_result.get('processed', 0)} processed)",
                        details=bridge_result,
                    )
                except Exception as exc:  # noqa: BLE001 - bridge failure must not kill crawler
                    result["bridge"] = {"status": "error", "error": str(exc)[:500]}
                    self.state.log(
                        source, "bridge", "bridge_error",
                        f"Pipeline failed: {exc}", level="error",
                    )
            return result
        except Exception as exc:  # noqa: BLE001 - one failed source must not stop the crawler
            message = str(exc)
            self.landing.record_failure(source, message)
            self.landing.record_poll_run(source, started_at, cursor_before, cursor, total_received, total_inserted, "failed", message)
            self.state.log(source, "crawler", "crawler_error", message, level="error")
            return {"source": source, "status": "failed", "cursor_before": cursor_before, "cursor_after": cursor, "error": message}

    def run_forever(self, stop_event: threading.Event) -> None:
        if os.getenv("SIMULATION_CRAWLER_INITIAL_DELAY", "").lower() in {"1", "true", "yes"}:
            control = self.state.get_control(self.config.name)
            interval = float(control.get("crawler_poll_seconds") or self.config.crawler_poll_seconds)
            stop_event.wait(max(0.0, interval))
        while not stop_event.is_set():
            result = self.poll_once()
            print(json.dumps(result, ensure_ascii=False), flush=True)
            started_wait = time.monotonic()
            while not stop_event.is_set():
                control = self.state.get_control(self.config.name)
                interval = float(control.get("crawler_poll_seconds") or self.config.crawler_poll_seconds)
                if time.monotonic() - started_wait >= interval:
                    break
                stop_event.wait(min(0.5, interval))


def run_all(once: bool = False) -> list[dict[str, Any]]:
    landing = LandingStore()
    state = SimulationStateStore()

    # ── Optional bridge: auto-analyze new events when enabled ─────────
    bridge = None
    if os.getenv("VOC_BRIDGE_ENABLED", "").lower() in ("1", "true", "yes", "batch"):
        debounce = float(os.getenv("VOC_BRIDGE_DEBOUNCE_SECONDS", "2"))
        bridge = BatchBridgeTrigger(state=state, debounce_seconds=debounce)
        state.log("system", "crawler", "bridge_enabled", "Batch PipelineBridge enabled for auto-analysis")

    workers = [SourceCrawler(config, landing=landing, state=state, bridge=bridge) for config in load_sources()]
    if once:
        results: list[dict[str, Any]] = []
        threads = []
        lock = threading.Lock()

        def execute(worker: SourceCrawler) -> None:
            result = worker.poll_once()
            with lock:
                results.append(result)

        for worker in workers:
            thread = threading.Thread(target=execute, args=(worker,), daemon=False)
            thread.start()
            threads.append(thread)
        for thread in threads:
            thread.join()
        return sorted(results, key=lambda item: item["source"])

    stop_event = threading.Event()
    threads = [threading.Thread(target=worker.run_forever, args=(stop_event,), daemon=True, name=f"crawler-{worker.config.name}") for worker in workers]
    for thread in threads:
        thread.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop_event.set()
        for thread in threads:
            thread.join(timeout=3)
    return []


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Poll all six simulated platform APIs incrementally.")
    parser.add_argument("--once", action="store_true", help="Poll every source once and exit.")
    args = parser.parse_args()
    output = run_all(once=args.once)
    if args.once:
        print(json.dumps(output, ensure_ascii=False, indent=2))
