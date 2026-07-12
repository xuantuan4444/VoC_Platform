from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import random
import time
from pathlib import Path
from typing import Any

from simulation.config import SourceConfig, get_source
from simulation.http import request_json
from simulation.storage import SimulationStateStore, utc_now


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    sample = path.read_text(encoding="utf-8-sig", errors="replace")[:8192]
    if not sample.strip():
        return []
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [
            {str(key).strip(): (value if value is not None else "") for key, value in row.items() if key is not None}
            for row in csv.DictReader(handle, dialect=dialect)
        ]


def external_id(config: SourceConfig, row: dict[str, Any], row_index: int) -> str:
    if config.id_column and row.get(config.id_column):
        return str(row[config.id_column])
    stable = json.dumps({"source": config.name, "row_index": row_index, "row": row}, ensure_ascii=False, sort_keys=True)
    return f"{config.name}_{hashlib.sha256(stable.encode('utf-8')).hexdigest()[:18]}"


class CsvProducer:
    def __init__(self, source: str, state_store: SimulationStateStore | None = None) -> None:
        self.config = get_source(source)
        self.state = state_store or SimulationStateStore()
        self.state.update_producer(source, status="starting", interval_seconds=self.config.producer_interval_seconds)

    def emit_once(self) -> dict[str, Any]:
        config = self.config
        rows = read_csv_rows(config.csv_path)
        status = self.state.producer_status(config.name)
        row_index = int(status.get("row_index", 0))
        self.state.update_producer(config.name, total_rows=len(rows), interval_seconds=config.producer_interval_seconds)
        if not config.csv_path.exists():
            message = f"Waiting for CSV: {config.csv_path.name}"
            self.state.update_producer(config.name, status="waiting_for_file", last_error=message)
            return {"status": "waiting_for_file", "emitted": 0, "message": message}
        if not rows or row_index >= len(rows):
            self.state.update_producer(config.name, status="completed", last_error=None)
            return {"status": "completed", "emitted": 0, "remaining": 0}
        control = self.state.get_control(config.name)
        if control["paused"]:
            self.state.update_producer(config.name, status="paused", last_error=None)
            return {"status": "paused", "emitted": 0}

        burst = int(control["burst_remaining"])
        batch_size = config.producer_batch_size + min(9, burst)
        selected = rows[row_index : row_index + batch_size]
        events = []
        for offset, row in enumerate(selected):
            index = row_index + offset
            events.append({
                "external_id": external_id(config, row, index),
                "source_created_at": row.get(config.timestamp_column) if config.timestamp_column else utc_now(),
                "raw_payload": row,
            })
        try:
            response = request_json(
                f"{config.base_url}/internal/simulator/events",
                method="POST",
                payload={"items": events},
                timeout=8,
            )
        except Exception as exc:  # noqa: BLE001 - producer must keep retrying
            message = str(exc)
            self.state.update_producer(config.name, status="platform_unavailable", last_error=message)
            self.state.log(config.name, "producer", "producer_error", message, level="error")
            return {"status": "error", "emitted": 0, "error": message}

        new_index = row_index + len(events)
        inserted = int(response.get("inserted", 0) or 0)
        emitted_count = int(status.get("emitted_count", 0) or 0) + inserted
        self.state.update_producer(
            config.name,
            row_index=new_index,
            emitted_count=emitted_count,
            total_rows=len(rows),
            status="running" if new_index < len(rows) else "completed",
            last_emit_at=utc_now(),
            last_error=None,
        )
        if burst:
            self.state.consume_burst(config.name, len(events))
        self.state.log(
            config.name, "producer", "producer_emit",
            f"Emitted {len(events)} row(s) from {config.csv_path.name}",
            details={"row_from": row_index, "row_to": new_index - 1, "platform_inserted": response.get("inserted", 0)},
        )
        return {"status": "emitted", "emitted": len(events), "row_index": new_index, "total_rows": len(rows)}

    def run(self, once: bool = False) -> None:
        if not once and os.getenv("SIMULATION_PRODUCER_INITIAL_DELAY", "").lower() in {"1", "true", "yes"}:
            control = self.state.get_control(self.config.name)
            speed = max(0.1, float(control["speed_multiplier"]))
            configured_interval = control.get("producer_interval_seconds") or self.config.producer_interval_seconds
            time.sleep(max(0.05, float(configured_interval) / speed))
        while True:
            result = self.emit_once()
            print(json.dumps({"source": self.config.name, **result}, ensure_ascii=False), flush=True)
            if once:
                return
            control = self.state.get_control(self.config.name)
            speed = max(0.1, float(control["speed_multiplier"]))
            configured_interval = control.get("producer_interval_seconds") or self.config.producer_interval_seconds
            interval = float(configured_interval) / speed
            if int(control["burst_remaining"]) > 0:
                interval = min(interval, 0.15)
            elif result["status"] in {"waiting_for_file", "completed", "error", "paused"}:
                interval = min(max(interval, 1.0), 5.0)
            time.sleep(max(0.05, interval * random.uniform(0.8, 1.2)))


def run_source(source: str) -> None:
    parser = argparse.ArgumentParser(description=f"CSV event producer for {source}")
    parser.add_argument("--once", action="store_true", help="Attempt one emission cycle and exit.")
    args = parser.parse_args()
    CsvProducer(source).run(once=args.once)
