from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from simulation.config import SourceConfig, get_source, load_sources
from simulation.http import request_json
from simulation.storage import LandingStore, PlatformStore, SimulationStateStore, utc_now


WEB_DIR = Path(__file__).resolve().parent / "web"
app = FastAPI(title="VoC Ingestion Simulation Monitor", version="1.0.0")
state_store = SimulationStateStore()
landing_store = LandingStore()
PROCESS_NOW_LOCK = threading.Lock()
PROCESS_NOW_JOB: dict[str, Any] = {"status": "idle"}
PROCESS_NOW_STALE_SECONDS = 600


def _is_process_now_stale(job: dict[str, Any]) -> bool:
    if job.get("status") != "running":
        return False
    started_at = job.get("started_at")
    if not started_at:
        return True
    try:
        started = datetime.fromisoformat(str(started_at).replace("Z", "+00:00"))
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - started.astimezone(timezone.utc)).total_seconds() > PROCESS_NOW_STALE_SECONDS
    except Exception:
        return True


def _voc_db_path() -> Path:
    """Return the VoC DB used by PipelineBridge watermarks."""
    env_path = os.getenv("VOC_DB_PATH")
    if env_path:
        return Path(env_path).resolve()
    return Path(__file__).resolve().parents[2] / "data" / "voc_demo.db"


class ControlRequest(BaseModel):
    source: str = "all"
    action: str
    value: float | int | None = None


class ProcessIntervalRequest(BaseModel):
    interval_seconds: float = Field(ge=1, le=3600)


def _server_health(config: SourceConfig) -> dict[str, Any]:
    try:
        payload = request_json(f"{config.base_url}/health", timeout=0.5)
        return {"online": True, "health": payload}
    except Exception as exc:  # noqa: BLE001
        return {"online": False, "error": str(exc)}


def _watermarks_by_source() -> dict[str, dict[str, Any]]:
    """Read latest landing watermark per source from voc_demo.db.

    Missing DB/table is treated as no watermark yet, which means all landing
    rows are still unprocessed by the downstream VoC pipeline.
    """
    path = _voc_db_path()
    if not path.exists():
        return {}
    try:
        conn = sqlite3.connect(str(path), timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                """
                SELECT source,last_landing_id,total_processed,last_processed_at
                FROM ingestion_watermarks
                """
            ).fetchall()
            return {str(row["source"]): dict(row) for row in rows}
        finally:
            conn.close()
    except sqlite3.Error:
        return {}


def _unprocessed_landing_count(source: str, last_landing_id: int) -> int:
    try:
        conn = sqlite3.connect(str(landing_store.path), timeout=5)
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM raw_events WHERE source = ? AND id > ?",
                (source, last_landing_id),
            ).fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()
    except sqlite3.Error:
        return 0


def _seconds_until_next_poll(last_poll_at: str | None, interval_seconds: float) -> float:
    if not last_poll_at:
        return 0.0
    try:
        value = last_poll_at.replace("Z", "+00:00")
        last_dt = datetime.fromisoformat(value)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        remaining = interval_seconds - (datetime.now(timezone.utc) - last_dt.astimezone(timezone.utc)).total_seconds()
        return max(0.0, remaining)
    except Exception:
        return 0.0



def _crawler_pause_path() -> Path:
    path = Path(__file__).resolve().parents[2] / "data" / "simulation" / "crawler_pause.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _set_crawler_paused(paused: bool, reason: str) -> None:
    payload = {"paused": bool(paused), "reason": reason, "updated_at": utc_now()}
    _crawler_pause_path().write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _process_control_path() -> Path:
    path = Path(__file__).resolve().parents[2] / "data" / "simulation" / "process_control.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _read_process_control() -> dict[str, Any]:
    path = _process_control_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _process_progress_path() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "simulation" / "process_progress.json"


def _read_process_progress() -> dict[str, Any]:
    path = _process_progress_path()
    if not path.exists():
        return {"status": "idle", "progress_percent": 0.0}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"status": "unknown", "error": str(exc)[:200], "progress_percent": 0.0}
def _process_scheduler_status() -> dict[str, Any]:
    path = Path(__file__).resolve().parents[2] / "data" / "simulation" / "process_scheduler.json"
    control = _read_process_control()
    configured_interval = control.get("interval_seconds")
    data: dict[str, Any]
    if not path.exists():
        data = {"status": "not_running", "interval_seconds": configured_interval, "next_run_in_seconds": None}
    else:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            next_run_at = data.get("next_run_at")
            if next_run_at:
                next_dt = datetime.fromisoformat(str(next_run_at).replace("Z", "+00:00"))
                if next_dt.tzinfo is None:
                    next_dt = next_dt.replace(tzinfo=timezone.utc)
                data["next_run_in_seconds"] = max(0.0, (next_dt.astimezone(timezone.utc) - datetime.now(timezone.utc)).total_seconds())
            else:
                data["next_run_in_seconds"] = None
        except Exception as exc:
            data = {"status": "unknown", "error": str(exc)[:200], "next_run_in_seconds": None}
    if configured_interval is not None:
        data["configured_interval_seconds"] = configured_interval
    manual_job = dict(PROCESS_NOW_JOB)
    if manual_job.get("status") in {"queued", "running"}:
        data["automatic_status"] = data.get("status")
        data["automatic_next_run_at"] = data.get("next_run_at")
        data["automatic_next_run_in_seconds"] = data.get("next_run_in_seconds")
        data["status"] = "running" if manual_job.get("status") == "running" else "queued_manual"
        data["mode"] = "manual"
        data["next_run_at"] = None
        data["next_run_in_seconds"] = None
        data["manual_job"] = manual_job
    return data
def _source_status(config: SourceConfig, health: dict[str, Any]) -> dict[str, Any]:
    platform = PlatformStore(config.name).metadata()
    producer = state_store.producer_status(config.name)
    crawler = landing_store.source_status(config.name)
    stored = int(platform["stored_records"])
    collected = int(crawler["landing_records"])
    # Current backlog means records that are already available on the mock
    # platform API but have not been pulled by the crawler yet. The crawler
    # uses cursor checkpoints, so the monitor must use the same cursor-based
    # logic instead of subtracting landing row counts. Landing can contain
    # seeded rows, duplicates, or rows from previous checkpoints, which makes
    # stored - landing_records an unreliable backlog signal.
    latest_cursor = int(platform.get("latest_cursor") or stored)
    crawler_cursor = int(crawler.get("cursor") or 0)
    backlog = max(0, latest_cursor - crawler_cursor)
    control = producer.get("control", {})
    effective_producer_interval = float(control.get("producer_interval_seconds") or config.producer_interval_seconds)
    effective_crawler_interval = float(control.get("crawler_poll_seconds") or config.crawler_poll_seconds)
    if not health["online"]:
        overall = "offline"
    elif crawler.get("last_error"):
        overall = "degraded"
    elif producer.get("status") in {"waiting_for_file", "paused", "not_started"}:
        overall = producer.get("status")
    else:
        overall = "healthy"
    return {
        "name": config.name,
        "display_name": config.display_name,
        "port": config.port,
        "overall_status": overall,
        "producer": producer,
        "platform": {**platform, **health},
        "crawler": {**crawler, "poll_interval_seconds": effective_crawler_interval, "next_poll_in_seconds": _seconds_until_next_poll(crawler.get("last_poll_at"), effective_crawler_interval)},
        "landing": {"stored_records": collected, "latest_collected_at": crawler.get("latest_collected_at")},
        "backlog": backlog,
        "config": {
            "csv_file": config.csv_path.name,
            "producer_interval_seconds": effective_producer_interval,
            "crawler_poll_seconds": effective_crawler_interval,
            "default_producer_interval_seconds": config.producer_interval_seconds,
            "default_crawler_poll_seconds": config.crawler_poll_seconds,
        },
    }


def build_status() -> dict[str, Any]:
    sources = load_sources()
    watermarks = _watermarks_by_source()
    with ThreadPoolExecutor(max_workers=6) as executor:
        health_results = list(executor.map(_server_health, sources))
    rows = [_source_status(config, health) for config, health in zip(sources, health_results)]
    for row in rows:
        watermark = watermarks.get(row["name"], {})
        last_landing_id = int(watermark.get("last_landing_id") or 0)
        row["processing"] = {
            "last_landing_id": last_landing_id,
            "total_processed": int(watermark.get("total_processed") or 0),
            "last_processed_at": watermark.get("last_processed_at"),
            "unprocessed_records": _unprocessed_landing_count(row["name"], last_landing_id),
        }
    platform_records = sum(int(row["platform"]["stored_records"]) for row in rows)
    # For the demo UI, "Emitted" means records that successfully reached the
    # mock platform APIs. This keeps it aligned with "On platforms" and avoids
    # counting duplicate producer attempts after partial resets.
    emitted = platform_records
    collected = sum(int(row["landing"]["stored_records"]) for row in rows)
    unprocessed = sum(int(row["processing"]["unprocessed_records"]) for row in rows)
    backlog = sum(int(row.get("backlog") or 0) for row in rows)
    totals = landing_store.totals()
    return {
        "generated_at": utc_now(),
        "summary": {
            "emitted": emitted,
            "platform_records": platform_records,
            "collected": collected,
            "unprocessed": unprocessed,
            "backlog": backlog,
            "online_sources": sum(1 for row in rows if row["platform"]["online"]),
            "total_sources": len(rows),
            "duplicates_prevented": totals["duplicates"],
            "failed_polls": totals["failed_polls"],
            "process_now_job": dict(PROCESS_NOW_JOB),
            "process_scheduler": _process_scheduler_status(),
            "process_progress": _read_process_progress(),
        },
        "sources": rows,
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "server_time": utc_now()}


@app.get("/api/v1/simulation/status")
def simulation_status() -> dict[str, Any]:
    return build_status()


@app.get("/api/v1/simulation/events")
def simulation_events(after_id: int = Query(default=0, ge=0), limit: int = Query(default=200, ge=1, le=1000)) -> dict[str, Any]:
    items = state_store.events(after_id=after_id, limit=limit)
    return {"items": items, "next_id": items[-1]["id"] if items else after_id}


async def _event_stream(after_id: int) -> AsyncIterator[str]:
    cursor = after_id
    while True:
        items = state_store.events(after_id=cursor, limit=200)
        for item in items:
            cursor = item["id"]
            yield f"event: activity\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
        if not items:
            yield f"event: heartbeat\ndata: {json.dumps({'time': utc_now()})}\n\n"
        await asyncio.sleep(1)


@app.get("/api/v1/simulation/stream")
def simulation_stream(after_id: int = Query(default=0, ge=0)) -> StreamingResponse:
    return StreamingResponse(_event_stream(after_id), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/api/v1/simulation/landing/{source}")
def landing_events(source: str, limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
    try:
        get_source(source)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"source": source, "items": landing_store.recent(source, limit)}


def _process_now_job() -> None:
    """Run the same processing step as the process scheduler, immediately.

    This intentionally does not invoke crawler polling. It only processes
    records already present in landing.db and advances watermarks on success.
    """
    global PROCESS_NOW_JOB
    with PROCESS_NOW_LOCK:
        PROCESS_NOW_JOB = {"status": "running", "started_at": utc_now()}
    try:
        from simulation.bridge import PipelineBridge

        _set_crawler_paused(True, "manual_process_now")
        bridge_result = PipelineBridge().process_all_sources()
        result = {
            "status": "completed",
            "started_at": PROCESS_NOW_JOB.get("started_at"),
            "finished_at": utc_now(),
            "bridge_result": bridge_result,
        }
        state_store.log(
            "system",
            "monitor",
            "process_now_completed",
            f"Manual process-now completed: {bridge_result.get('total_processed', 0)} processed",
            details=result,
        )
        with PROCESS_NOW_LOCK:
            PROCESS_NOW_JOB = result
    except Exception as exc:  # noqa: BLE001
        result = {
            "status": "failed",
            "started_at": PROCESS_NOW_JOB.get("started_at"),
            "finished_at": utc_now(),
            "error": str(exc)[:500],
        }
        state_store.log("system", "monitor", "process_now_failed", f"Manual process-now failed: {exc}", level="error")
        with PROCESS_NOW_LOCK:
            PROCESS_NOW_JOB = result
    finally:
        _set_crawler_paused(False, "manual_process_now_finished")


@app.post("/api/v1/simulation/process-interval")
def set_process_interval(payload: ProcessIntervalRequest) -> dict[str, Any]:
    path = _process_control_path()
    data = {"interval_seconds": float(payload.interval_seconds), "updated_at": utc_now()}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    state_store.log(
        "system",
        "monitor",
        "process_interval_updated",
        f"Process interval set to {payload.interval_seconds:g}s",
        details=data,
    )
    return {"status": "ok", **data}


@app.post("/api/v1/simulation/process-now")
def process_now(background_tasks: BackgroundTasks) -> dict[str, Any]:
    with PROCESS_NOW_LOCK:
        if PROCESS_NOW_JOB.get("status") == "running" and not _is_process_now_stale(PROCESS_NOW_JOB):
            return {"status": "running", "job": dict(PROCESS_NOW_JOB)}
        if _is_process_now_stale(PROCESS_NOW_JOB):
            state_store.log(
                "system",
                "monitor",
                "process_now_stale_reset",
                "Reset stale manual process-now job before queueing a new one",
                level="warning",
                details=dict(PROCESS_NOW_JOB),
            )
        PROCESS_NOW_JOB.clear()
        PROCESS_NOW_JOB.update({"status": "queued", "queued_at": utc_now()})
    background_tasks.add_task(_process_now_job)
    return {"status": "queued", "job": dict(PROCESS_NOW_JOB)}


@app.post("/api/v1/simulation/control")
def simulation_control(payload: ControlRequest) -> dict[str, Any]:
    try:
        targets = load_sources() if payload.source == "all" else [get_source(payload.source)]
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    output = []
    for config in targets:
        if payload.action == "pause":
            control = state_store.set_control(config.name, paused=True)
        elif payload.action == "resume":
            control = state_store.set_control(config.name, paused=False)
        elif payload.action == "speed":
            if payload.value is None:
                raise HTTPException(status_code=422, detail="speed action requires value")
            control = state_store.set_control(config.name, speed_multiplier=float(payload.value))
        elif payload.action == "burst":
            control = state_store.set_control(config.name, burst_remaining=int(payload.value or 25))
        elif payload.action == "producer_interval":
            if payload.value is None:
                raise HTTPException(status_code=422, detail="producer_interval action requires value")
            control = state_store.set_control(config.name, producer_interval_seconds=float(payload.value))
        elif payload.action == "crawler_interval":
            if payload.value is None:
                raise HTTPException(status_code=422, detail="crawler_interval action requires value")
            control = state_store.set_control(config.name, crawler_poll_seconds=float(payload.value))
        else:
            raise HTTPException(
                status_code=422,
                detail="action must be pause, resume, speed, burst, producer_interval, or crawler_interval",
            )
        state_store.log(config.name, "monitor", "control_change", f"Control action: {payload.action}", details={"value": payload.value})
        output.append({"source": config.name, "control": control})
    return {"updated": len(output), "items": output}
