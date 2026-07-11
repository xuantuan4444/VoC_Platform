from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.common import load_demo_feedbacks, parse_timestamp
from agents.sentiment import analyze_sentiments
from agents.topic_intent import analyze_topics


def _as_datetime(value: str | datetime | None) -> datetime | None:
    if isinstance(value, datetime):
        return value
    return parse_timestamp(value)


def analyze_trends(
    aggregated: dict[str, Any],
    window_days: int = 3,
    analysis_as_of: str | datetime | None = None,
) -> list[dict[str, Any]]:
    """Compare every brand/topic against the same global time watermark."""
    annotated = aggregated.get("annotated_feedbacks", [])
    dated_items = []
    for item in annotated:
        timestamp = parse_timestamp(item.get("timestamp"))
        if timestamp is not None:
            dated_items.append((item, timestamp))
    if not dated_items:
        return []

    as_of = _as_datetime(analysis_as_of) or max(timestamp for _, timestamp in dated_items)
    current_start = as_of - timedelta(days=window_days)
    previous_start = current_start - timedelta(days=window_days)

    buckets: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {
            "current": 0,
            "previous": 0,
            "current_ids": [],
            "previous_ids": [],
            "current_negative": 0,
            "current_sources": set(),
        }
    )
    all_keys: set[tuple[str, str]] = set()
    for item, timestamp in dated_items:
        brand = item.get("brand", "Guardian")
        topics = item.get("topics", [])
        for topic in topics:
            key = (brand, topic)
            all_keys.add(key)
            if current_start < timestamp <= as_of:
                buckets[key]["current"] += 1
                buckets[key]["current_ids"].append(item.get("feedback_id"))
                buckets[key]["current_sources"].add(item.get("source", "unknown"))
                if item.get("sentiment") == "negative":
                    buckets[key]["current_negative"] += 1
            elif previous_start < timestamp <= current_start:
                buckets[key]["previous"] += 1
                buckets[key]["previous_ids"].append(item.get("feedback_id"))

    trends: list[dict[str, Any]] = []
    for brand, topic in all_keys:
        values = buckets[(brand, topic)]
        current = int(values["current"])
        previous = int(values["previous"])
        if current == 0 and previous == 0:
            continue
        if previous == 0:
            change_pct = 999.0 if current > 0 else 0.0
        else:
            change_pct = round(((current - previous) / previous) * 100, 1)
        if change_pct >= 50 and current >= 3:
            direction = "rising"
        elif change_pct <= -50:
            direction = "falling"
        else:
            direction = "stable"
        negative_count = int(values["current_negative"])
        trends.append(
            {
                "brand": brand,
                "topic": topic,
                "current_count": current,
                "previous_count": previous,
                "change_pct": change_pct,
                "trend": direction,
                "current_negative_count": negative_count,
                "current_negative_pct": round(negative_count / current * 100, 1) if current else 0.0,
                "source_coverage": len(values["current_sources"]),
                "sources": sorted(values["current_sources"]),
                "evidence_ids": values["current_ids"][:20],
                "window_days": window_days,
                "window_start": current_start.isoformat(),
                "window_end": as_of.isoformat(),
                "comparison_window_start": previous_start.isoformat(),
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
