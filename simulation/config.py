from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = Path(__file__).with_name("sources.json")


@dataclass(frozen=True)
class SourceConfig:
    name: str
    display_name: str
    port: int
    csv_path: Path
    id_column: str
    timestamp_column: str
    producer_interval_seconds: float
    producer_batch_size: int
    crawler_poll_seconds: float
    crawler_page_size: int

    @property
    def base_url(self) -> str:
        host = os.getenv("SIMULATION_SOURCE_HOST", "127.0.0.1")
        return f"http://{host}:{self.port}"


def simulation_data_dir() -> Path:
    return Path(os.getenv("SIMULATION_DATA_DIR", str(ROOT_DIR / "data" / "simulation"))).resolve()


def load_sources(config_path: Path | None = None) -> list[SourceConfig]:
    path = config_path or Path(os.getenv("SIMULATION_CONFIG", str(DEFAULT_CONFIG_PATH)))
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    sources: list[SourceConfig] = []
    seen_names: set[str] = set()
    seen_ports: set[int] = set()
    for raw in payload.get("sources", []):
        name = str(raw["name"])
        port = int(raw["port"])
        if name in seen_names or port in seen_ports:
            raise ValueError(f"Duplicate simulation source name or port: {name}:{port}")
        seen_names.add(name)
        seen_ports.add(port)
        csv_path = Path(raw["csv_path"])
        if not csv_path.is_absolute():
            csv_path = ROOT_DIR / csv_path
        sources.append(SourceConfig(
            name=name,
            display_name=str(raw.get("display_name", name)),
            port=port,
            csv_path=csv_path,
            id_column=str(raw.get("id_column", "")),
            timestamp_column=str(raw.get("timestamp_column", "")),
            producer_interval_seconds=max(0.05, float(raw.get("producer_interval_seconds", 5))),
            producer_batch_size=max(1, int(raw.get("producer_batch_size", 1))),
            crawler_poll_seconds=max(0.25, float(raw.get("crawler_poll_seconds", 10))),
            crawler_page_size=max(1, min(1000, int(raw.get("crawler_page_size", 100)))),
        ))
    if len(sources) != 6:
        raise ValueError(f"Exactly 6 sources are required; found {len(sources)}")
    return sources


def get_source(name: str) -> SourceConfig:
    for source in load_sources():
        if source.name == name:
            return source
    raise KeyError(f"Unknown simulation source: {name}")
