from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.common import load_demo_feedbacks, parse_timestamp
from agents.sentiment import analyze_sentiments
from agents.topic_intent import analyze_topics


def analyze_trends(aggregated: dict[str, Any], window_days: int = 3) -> list[dict[str, Any]]:
    annotated = aggregated.get("annotated_feedbacks", [])
    dated_items = [
        (item, parse_timestamp(item.get("timestamp")))
        for item in annotated
        if parse_timestamp(item.get("timestamp")) is not None
    ]
    if not dated_items:
        return []

    key_max_date: dict[tuple[str, str], Any] = {}
    for item, ts in dated_items:
        if ts is None:
            continue
        day = ts.date()
        brand = item.get("brand", "Guardian")
        for topic in item.get("topics", []):
            key = (brand, topic)
            if key not in key_max_date or day > key_max_date[key]:
                key_max_date[key] = day

    buckets: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {"current": 0, "previous": 0, "current_ids": [], "previous_ids": []}
    )

    for item, ts in dated_items:
        if ts is None:
            continue
        day = ts.date()
        brand = item.get("brand", "Guardian")
        for topic in item.get("topics", []):
            key = (brand, topic)
            max_date = key_max_date.get(key)
            if max_date is None:
                continue
            current_start = max_date - timedelta(days=window_days - 1)
            previous_start = current_start - timedelta(days=window_days)
            if current_start <= day <= max_date:
                buckets[key]["current"] += 1
                buckets[key]["current_ids"].append(item.get("feedback_id"))
            elif previous_start <= day < current_start:
                buckets[key]["previous"] += 1
                buckets[key]["previous_ids"].append(item.get("feedback_id"))

    trends = []
    for (brand, topic), values in buckets.items():
        current = int(values["current"])
        previous = int(values["previous"])
        if current == 0 and previous == 0:
            continue
        if previous == 0:
            change_pct = 999 if current > 0 else 0
        else:
            change_pct = round(((current - previous) / previous) * 100, 1)
        if change_pct >= 50 and current >= 3:
            trend = "rising"
        elif change_pct <= -50:
            trend = "falling"
        else:
            trend = "stable"
        trends.append(
            {
                "brand": brand,
                "topic": topic,
                "current_count": current,
                "previous_count": previous,
                "change_pct": change_pct,
                "trend": trend,
                "evidence_ids": values["current_ids"][:20],
                "window_days": window_days,
            }
        )

    trends.sort(key=lambda item: (item["brand"] != "Guardian", -item["change_pct"], -item["current_count"]))
    return trends


if __name__ == "__main__":
    feedbacks = load_demo_feedbacks()
    sentiments = analyze_sentiments(feedbacks)
    topics = analyze_topics(feedbacks, sentiments)
    aggregated = aggregate_feedback(feedbacks, sentiments, topics)
    print(json.dumps(analyze_trends(aggregated)[:10], ensure_ascii=False, indent=2))
