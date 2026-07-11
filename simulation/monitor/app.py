from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from simulation.config import SourceConfig, get_source, load_sources
from simulation.http import request_json
from simulation.storage import LandingStore, PlatformStore, SimulationStateStore, utc_now


WEB_DIR = Path(__file__).resolve().parent / "web"
app = FastAPI(title="VoC Ingestion Simulation Monitor", version="1.0.0")
state_store = SimulationStateStore()
landing_store = LandingStore()


class ControlRequest(BaseModel):
    source: str = "all"
    action: str
    value: float | int | None = None


def _server_health(config: SourceConfig) -> dict[str, Any]:
    try:
        payload = request_json(f"{config.base_url}/health", timeout=0.5)
        return {"online": True, "health": payload}
    except Exception as exc:  # noqa: BLE001
        return {"online": False, "error": str(exc)}


def _source_status(config: SourceConfig, health: dict[str, Any]) -> dict[str, Any]:
    platform = PlatformStore(config.name).metadata()
    producer = state_store.producer_status(config.name)
    crawler = landing_store.source_status(config.name)
    stored = int(platform["stored_records"])
    collected = int(crawler["landing_records"])
    backlog = max(0, stored - collected)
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
        "crawler": crawler,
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
    with ThreadPoolExecutor(max_workers=6) as executor:
        health_results = list(executor.map(_server_health, sources))
    rows = [_source_status(config, health) for config, health in zip(sources, health_results)]
    emitted = sum(int(row["producer"].get("emitted_count", 0)) for row in rows)
    platform_records = sum(int(row["platform"]["stored_records"]) for row in rows)
    collected = sum(int(row["landing"]["stored_records"]) for row in rows)
    totals = landing_store.totals()
    return {
        "generated_at": utc_now(),
        "summary": {
            "emitted": emitted,
            "platform_records": platform_records,
            "collected": collected,
            "backlog": max(0, platform_records - collected),
            "online_sources": sum(1 for row in rows if row["platform"]["online"]),
            "total_sources": len(rows),
            "duplicates_prevented": totals["duplicates"],
            "failed_polls": totals["failed_polls"],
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
