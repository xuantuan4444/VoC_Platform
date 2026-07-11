from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from agents.aggregation import aggregate_feedback
from agents.alert_policy import evaluate_alerts
from agents.trend import analyze_trends


def annotated_item(index: int, timestamp: datetime, topic: str, source: str, sentiment: str = "negative") -> dict:
    return {
        "feedback_id": f"fixture_{index}", "timestamp": timestamp.isoformat(), "brand": "Guardian",
        "source": source, "topics": [topic], "sentiment": sentiment,
    }


class AlertPolicyTests(unittest.TestCase):
    def test_cross_source_spike_creates_one_high_alert(self) -> None:
        as_of = datetime(2026, 7, 9, 12, tzinfo=timezone(timedelta(hours=7)))
        items = []
        for i in range(4):
            items.append(annotated_item(i, as_of - timedelta(days=4, hours=i), "giao hàng trễ", "shopee"))
        sources = ["shopee", "lazada", "social_facebook", "call_center"]
        for i in range(24):
            items.append(annotated_item(i + 10, as_of - timedelta(hours=i), "giao hàng trễ", sources[i % 4]))
        # Recurring issue is visible as a trend but must not become an alert.
        for i in range(3):
            items.append(annotated_item(i + 100, as_of - timedelta(days=4, hours=i), "đóng gói", "shopee"))
            items.append(annotated_item(i + 110, as_of - timedelta(hours=i), "đóng gói", "shopee"))
        aggregated = {"annotated_feedbacks": items}
        trends = analyze_trends(aggregated, analysis_as_of=as_of)
        alerts = evaluate_alerts(trends)
        self.assertEqual([(item["topic"], item["severity"]) for item in alerts], [("giao hàng trễ", "high")])

    def test_small_baseline_percentage_does_not_alert(self) -> None:
        alerts = evaluate_alerts([{
            "brand": "Guardian", "topic": "khuyến mãi", "current_count": 4,
            "previous_count": 1, "change_pct": 300, "current_negative_pct": 100,
            "source_coverage": 2, "evidence_ids": [],
        }])
        self.assertEqual(alerts, [])


if __name__ == "__main__":
    unittest.main()
