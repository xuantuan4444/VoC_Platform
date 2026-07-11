from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from simulation.config import SourceConfig, load_sources
from simulation.crawler.service import SourceCrawler
from simulation.producers.engine import external_id, read_csv_rows
from simulation.servers.factory import create_platform_app
from simulation.storage import LandingStore, PlatformStore, SimulationStateStore


class SimulationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_exactly_six_independent_source_configs(self) -> None:
        sources = load_sources()
        self.assertEqual(len(sources), 6)
        self.assertEqual(len({item.port for item in sources}), 6)
        self.assertEqual(len({item.name for item in sources}), 6)
        self.assertEqual(
            {item.name for item in sources},
            {"shopee", "tiktokshop", "guardian_ecom", "chat", "competitor", "threads"},
        )

    def test_three_current_csv_files_match_configured_id_and_timestamp(self) -> None:
        sources = {item.name: item for item in load_sources()}
        for name in ["shopee", "tiktokshop", "guardian_ecom"]:
            config = sources[name]
            rows = read_csv_rows(config.csv_path)
            self.assertTrue(rows, f"{config.csv_path.name} should contain data")
            self.assertIn(config.id_column, rows[0])
            self.assertIn(config.timestamp_column, rows[0])

    def test_platform_cursor_pagination_and_deduplication(self) -> None:
        app = create_platform_app(
            "shopee",
            db_path=self.root / "shopee.db",
            state_path=self.root / "state.db",
        )
        client = TestClient(app)
        payload = {"items": [
            {"external_id": "one", "source_created_at": "2026-07-11T10:00:00+07:00", "raw_payload": {"review": "A"}},
            {"external_id": "two", "source_created_at": "2026-07-11T10:01:00+07:00", "raw_payload": {"review": "B"}},
        ]}
        first = client.post("/internal/simulator/events", json=payload)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.json()["inserted"], 2)
        replay = client.post("/internal/simulator/events", json=payload).json()
        self.assertEqual(replay["duplicates"], 2)
        page_one = client.get("/api/v1/events", params={"after_cursor": 0, "limit": 1}).json()
        self.assertTrue(page_one["has_more"])
        self.assertEqual(page_one["next_cursor"], 1)
        page_two = client.get("/api/v1/events", params={"after_cursor": 1, "limit": 10}).json()
        self.assertEqual([item["external_id"] for item in page_two["items"]], ["two"])

    def test_csv_reader_preserves_raw_columns_and_id_is_stable(self) -> None:
        csv_path = self.root / "source.csv"
        with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["review_id", "review", "rating"])
            writer.writeheader()
            writer.writerow({"review_id": "r1", "review": "Good", "rating": "5"})
        rows = read_csv_rows(csv_path)
        config = SourceConfig("test", "Test", 9999, csv_path, "review_id", "", 1, 1, 1, 10)
        self.assertEqual(rows[0]["rating"], "5")
        self.assertEqual(external_id(config, rows[0], 0), "r1")
        no_id = SourceConfig("test", "Test", 9999, csv_path, "", "", 1, 1, 1, 10)
        self.assertEqual(external_id(no_id, rows[0], 0), external_id(no_id, rows[0], 0))

    def test_crawler_resumes_from_checkpoint_without_duplicates(self) -> None:
        config = SourceConfig("shopee", "Shopee", 8101, self.root / "x.csv", "", "", 1, 1, 1, 2)
        platform = PlatformStore("shopee", self.root / "platform.db")
        platform.ingest([
            {"external_id": "one", "source_created_at": "2026-07-11T00:00:00Z", "raw_payload": {"x": 1}},
            {"external_id": "two", "source_created_at": "2026-07-11T00:01:00Z", "raw_payload": {"x": 2}},
            {"external_id": "three", "source_created_at": "2026-07-11T00:02:00Z", "raw_payload": {"x": 3}},
        ])
        landing = LandingStore(self.root / "landing.db")
        state = SimulationStateStore(self.root / "state.db")
        crawler = SourceCrawler(config, landing, state)

        def fake_request(url: str, **kwargs):
            query = kwargs["query"]
            return platform.page(int(query["after_cursor"]), int(query["limit"]))

        with patch("simulation.crawler.service.request_json", side_effect=fake_request):
            first = crawler.poll_once()
            second = crawler.poll_once()
        self.assertEqual(first["inserted"], 3)
        self.assertEqual(first["cursor_after"], 3)
        self.assertEqual(second["inserted"], 0)
        self.assertEqual(landing.source_status("shopee")["landing_records"], 3)

    def test_failed_poll_does_not_advance_cursor(self) -> None:
        config = SourceConfig("shopee", "Shopee", 8101, self.root / "x.csv", "", "", 1, 1, 1, 10)
        landing = LandingStore(self.root / "landing.db")
        crawler = SourceCrawler(config, landing, SimulationStateStore(self.root / "state.db"))
        with patch("simulation.crawler.service.request_json", side_effect=RuntimeError("offline")):
            result = crawler.poll_once()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(landing.checkpoint("shopee")["cursor"], 0)

    def test_transient_poll_error_is_retried(self) -> None:
        config = SourceConfig("shopee", "Shopee", 8101, self.root / "x.csv", "", "", 1, 1, 1, 10)
        landing = LandingStore(self.root / "landing.db")
        crawler = SourceCrawler(config, landing, SimulationStateStore(self.root / "state.db"))
        response = {
            "source": "shopee", "items": [{"cursor": 1, "external_id": "recovered", "raw_payload": {"ok": True}}],
            "next_cursor": 1, "has_more": False,
        }
        with patch("simulation.crawler.service.request_json", side_effect=[RuntimeError("temporary"), response]) as mocked:
            result = crawler.poll_once()
        self.assertEqual(mocked.call_count, 2)
        self.assertEqual(result["inserted"], 1)
        self.assertEqual(result["cursor_after"], 1)

    def test_runtime_cadence_controls_are_persisted(self) -> None:
        state = SimulationStateStore(self.root / "state.db")
        changed = state.set_control(
            "shopee", producer_interval_seconds=7.5, crawler_poll_seconds=42
        )
        self.assertEqual(changed["producer_interval_seconds"], 7.5)
        self.assertEqual(changed["crawler_poll_seconds"], 42.0)
        reloaded = state.get_control("shopee")
        self.assertEqual(reloaded["producer_interval_seconds"], 7.5)
        self.assertEqual(reloaded["crawler_poll_seconds"], 42.0)


if __name__ == "__main__":
    unittest.main()
