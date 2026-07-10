from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.common import load_demo_feedbacks
from agents.sentiment import analyze_sentiments
from agents.topic_intent import analyze_topics
from agents.trend import analyze_trends


BRANDS = ["Guardian", "Hasaki", "Watsons"]
SENTIMENT_SCORE = {"positive": 4.5, "neutral": 3.2, "negative": 1.8}


def _item_score(item: dict[str, Any]) -> float:
    try:
        rating = float(item.get("rating"))
        if 1 <= rating <= 5:
            return rating
    except (TypeError, ValueError):
        pass
    return SENTIMENT_SCORE.get(item.get("sentiment"), 3.0)


def _negative_topic_counts(items: list[dict[str, Any]]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for item in items:
        if item.get("sentiment") != "negative":
            continue
        for topic in item.get("topics", []):
            counts[topic] += 1
    return counts


def _topic_advantages(guardian_items: list[dict[str, Any]], competitor_items: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    guardian_negative = _negative_topic_counts(guardian_items)
    competitor_negative = _negative_topic_counts(competitor_items)
    weaker = [
        topic
        for topic, count in guardian_negative.most_common()
        if count > competitor_negative.get(topic, 0)
    ][:3]
    stronger = [
        topic
        for topic, count in competitor_negative.most_common()
        if count > guardian_negative.get(topic, 0)
    ][:3]
    return weaker, stronger


def analyze_benchmarks(aggregated: dict[str, Any], trends: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    annotated = aggregated.get("annotated_feedbacks", [])
    by_category_brand: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in annotated:
        brand = item.get("brand", "Guardian")
        if brand not in BRANDS:
            continue
        category = item.get("product_category", "unknown")
        by_category_brand[(category, brand)].append(item)

    categories = sorted({category for category, _ in by_category_brand.keys()})
    results: list[dict[str, Any]] = []

    trend_lookup: dict[tuple[str, str], dict[str, Any]] = {}
    for trend in trends or []:
        trend_lookup[(trend.get("brand"), trend.get("topic"))] = trend

    for category in categories:
        scores: dict[str, float | None] = {}
        counts: dict[str, int] = {}
        evidence_ids: list[str] = []
        for brand in BRANDS:
            items = by_category_brand.get((category, brand), [])
            counts[brand.lower()] = len(items)
            scores[brand.lower()] = round(mean(_item_score(item) for item in items), 2) if items else None
            evidence_ids.extend(str(item.get("feedback_id")) for item in items[:3])

        guardian_items = by_category_brand.get((category, "Guardian"), [])
        competitor_items = by_category_brand.get((category, "Hasaki"), []) + by_category_brand.get((category, "Watsons"), [])
        weaker, stronger = _topic_advantages(guardian_items, competitor_items)

        guardian_rising_topics = [
            topic
            for (brand, topic), trend in trend_lookup.items()
            if brand == "Guardian" and trend.get("trend") == "rising"
        ]
        weaker = list(dict.fromkeys(weaker + guardian_rising_topics[:2]))[:4]

        results.append(
            {
                "category": category,
                "guardian_score": scores["guardian"],
                "hasaki_score": scores["hasaki"],
                "watsons_score": scores["watsons"],
                "sample_size": counts,
                "guardian_weaker_at": weaker,
                "guardian_stronger_at": stronger,
                "evidence_ids": evidence_ids[:12],
            }
        )

    results.sort(key=lambda item: (item["guardian_score"] is None, item["category"]))
    return results


if __name__ == "__main__":
    feedbacks = load_demo_feedbacks()
    sentiments = analyze_sentiments(feedbacks)
    topics = analyze_topics(feedbacks, sentiments)
    aggregated = aggregate_feedback(feedbacks, sentiments, topics)
    trends = analyze_trends(aggregated)
    print(json.dumps(analyze_benchmarks(aggregated, trends), ensure_ascii=False, indent=2))
