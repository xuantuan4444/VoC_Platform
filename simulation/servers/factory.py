from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from simulation.config import SourceConfig, get_source
from simulation.storage import PlatformStore, SimulationStateStore


class PlatformEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    external_id: str = Field(min_length=1, max_length=300)
    source_created_at: str | None = None
    raw_payload: dict[str, Any]


class EventEnvelope(BaseModel):
    items: list[PlatformEvent] = Field(min_length=1, max_length=1000)


def create_platform_app(source_name: str, db_path: Path | None = None, state_path: Path | None = None) -> FastAPI:
    config: SourceConfig = get_source(source_name)
    store = PlatformStore(source_name, path=db_path)
    state = SimulationStateStore(path=state_path)
    app = FastAPI(
        title=f"{config.display_name} Simulation API",
        version="1.0.0",
        description="Independent external-platform simulator. Internal POST is used only by the demo producer.",
    )
    app.state.platform_store = store
    app.state.source_config = config

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "healthy", **store.metadata()}

    @app.get("/api/v1/metadata")
    def metadata() -> dict[str, Any]:
        return {**store.metadata(), "display_name": config.display_name, "port": config.port}

    @app.get("/api/v1/events")
    def list_events(
        after_cursor: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> dict[str, Any]:
        return store.page(after_cursor, limit)

    @app.get("/api/v1/events/{external_id}")
    def get_event(external_id: str) -> dict[str, Any]:
        item = store.get(external_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Event not found")
        return {"source": source_name, "item": item}

    @app.post("/internal/simulator/events", status_code=201)
    def receive_simulated_events(payload: EventEnvelope) -> dict[str, Any]:
        result = store.ingest([item.model_dump(mode="json") for item in payload.items])
        if result["inserted"]:
            state.log(
                source_name, "platform", "platform_ingest",
                f"{config.display_name} accepted {result['inserted']} new event(s)",
                details={"inserted": result["inserted"], "duplicates": result["duplicates"]},
            )
        return {"source": source_name, **result, "metadata": store.metadata()}

    return app
