from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from agents.common import load_demo_feedbacks
from api.service import ingest_and_analyze
from store.db import (
    init_db, latest_analysis_run, list_alerts, load_feedback_window,
    save_analysis_run, set_alert_status, sync_alerts, upsert_feedbacks,
)


class PersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "voc-test.db"

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_upsert_is_idempotent(self) -> None:
        item = load_demo_feedbacks(limit=1)[0]
        first = upsert_feedbacks([item], db_path=self.db_path)
        replay = upsert_feedbacks([item], db_path=self.db_path)
        window, _, _ = load_feedback_window(db_path=self.db_path)
        self.assertEqual(first["inserted"], 1)
        self.assertEqual(replay["duplicates"], 1)
        self.assertEqual(len(window), 1)

    def test_cumulative_snapshot_and_calibrated_alert(self) -> None:
        items = load_demo_feedbacks()
        first = ingest_and_analyze(items[:100], db_path=self.db_path)
        second = ingest_and_analyze(items[100:], db_path=self.db_path)
        replay = ingest_and_analyze(items[:100], db_path=self.db_path)
        latest = latest_analysis_run(db_path=self.db_path)
        alerts = list_alerts(status="open", db_path=self.db_path)
        self.assertEqual(first["cumulative_feedback_count"], 100)
        self.assertEqual(second["cumulative_feedback_count"], len(items))
        self.assertEqual(replay["inserted"], 0)
        self.assertEqual(replay["duplicates"], 100)
        self.assertEqual(latest["feedback_count"], len(items))
        self.assertEqual([item["topic"] for item in alerts], ["giao hàng trễ"])
        root_causes = latest["dashboard_payload"]["dashboard_data"]["root_causes"]
        self.assertEqual([item["topic"] for item in root_causes], ["giao hàng trễ"])

    def test_alert_acknowledgement_and_resolution_lifecycle(self) -> None:
        alert = {
            "fingerprint": "guardian:giao hàng trễ", "brand": "Guardian", "topic": "giao hàng trễ",
            "severity": "high", "evidence_ids": ["one"], "message": "spike",
        }
        for index in range(3):
            run_id = f"run_lifecycle_{index}"
            save_analysis_run({}, "", f"2026-07-0{index + 7}T00:00:00+07:00", "2026-05-01T00:00:00+07:00", 1, "test", run_id=run_id, db_path=self.db_path)
            if index == 0:
                sync_alerts([alert], run_id, "2026-07-07T00:00:00+07:00", db_path=self.db_path)
                self.assertTrue(set_alert_status(alert["fingerprint"], "acknowledged", db_path=self.db_path))
                sync_alerts([alert], run_id, "2026-07-07T00:00:00+07:00", db_path=self.db_path)
                self.assertEqual(list_alerts(db_path=self.db_path)[0]["status"], "acknowledged")
            else:
                sync_alerts([], run_id, f"2026-07-0{index + 7}T00:00:00+07:00", db_path=self.db_path)
        self.assertEqual(list_alerts(db_path=self.db_path)[0]["status"], "resolved")

    def test_migrates_legacy_insight_runs_table(self) -> None:
        import sqlite3
        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute("CREATE TABLE analysis_runs (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
                conn.execute("INSERT INTO analysis_runs(payload) VALUES ('{}')")
        init_db(self.db_path)
        with closing(sqlite3.connect(self.db_path)) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(analysis_runs)")}
            legacy_count = conn.execute("SELECT COUNT(*) FROM legacy_insight_runs").fetchone()[0]
        self.assertIn("run_id", columns)
        self.assertEqual(legacy_count, 1)


if __name__ == "__main__":
    unittest.main()
