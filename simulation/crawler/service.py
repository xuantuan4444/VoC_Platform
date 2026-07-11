from __future__ import annotations

import argparse
import json
import threading
import time
from typing import Any

from simulation.config import SourceConfig, load_sources
from simulation.http import request_json
from simulation.storage import LandingStore, SimulationStateStore, utc_now


class SourceCrawler:
    def __init__(
        self,
        config: SourceConfig,
        landing: LandingStore | None = None,
        state: SimulationStateStore | None = None,
    ) -> None:
        self.config = config
        self.landing = landing or LandingStore()
        self.state = state or SimulationStateStore()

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
        checkpoint = self.landing.checkpoint(source)
        cursor_before = int(checkpoint["cursor"])
        cursor = cursor_before
        total_received = 0
        total_inserted = 0
        total_duplicates = 0
        started_at = utc_now()
        try:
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
            return {
                "source": source, "status": "success", "cursor_before": cursor_before, "cursor_after": cursor,
                "received": total_received, "inserted": total_inserted, "duplicates": total_duplicates,
            }
        except Exception as exc:  # noqa: BLE001 - one failed source must not stop the crawler
            message = str(exc)
            self.landing.record_failure(source, message)
            self.landing.record_poll_run(source, started_at, cursor_before, cursor, total_received, total_inserted, "failed", message)
            self.state.log(source, "crawler", "crawler_error", message, level="error")
            return {"source": source, "status": "failed", "cursor_before": cursor_before, "cursor_after": cursor, "error": message}

    def run_forever(self, stop_event: threading.Event) -> None:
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
    workers = [SourceCrawler(config, landing=landing, state=state) for config in load_sources()]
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
