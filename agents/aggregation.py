from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import bounded_sample, feedback_text, load_demo_feedbacks, sentiment_counts
from agents.sentiment import analyze_sentiments
from agents.topic_intent import analyze_topics


def _empty_breakdown() -> dict[str, int]:
    return {"positive": 0, "neutral": 0, "negative": 0}


def _annotate_feedbacks(
    feedbacks: list[dict[str, Any]],
    sentiment_results: list[dict[str, Any]],
    topic_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    sentiment_by_id = {item.get("feedback_id"): item for item in sentiment_results}
    topic_by_id = {item.get("feedback_id"): item for item in topic_results}
    annotated: list[dict[str, Any]] = []
    for feedback in feedbacks:
        feedback_id = feedback.get("feedback_id")
        sentiment = sentiment_by_id.get(feedback_id, {})
        topic = topic_by_id.get(feedback_id, {})
        row = dict(feedback)
        row["sentiment"] = sentiment.get("sentiment", "neutral")
        row["sentiment_confidence"] = sentiment.get("confidence")
        row["sentiment_shift"] = sentiment.get("sentiment_shift")
        row["sentiment_method"] = sentiment.get("classification_method", "unknown")
        row["sentiment_model"] = sentiment.get("model")
        row["topics"] = topic.get("topics") or ["chất lượng sản phẩm"]
        row["intent"] = topic.get("intent", "khiếu nại")
        row["topic_method"] = topic.get("classification_method", "unknown")
        row["topic_model"] = topic.get("model")
        row["text"] = feedback_text(feedback)
        annotated.append(row)
    return annotated


def _make_group(key: tuple[str, ...], items: list[dict[str, Any]], key_names: list[str]) -> dict[str, Any]:
    group = dict(zip(key_names, key))
    topic_counter: Counter[str] = Counter()
    intent_counter: Counter[str] = Counter()
    source_counter: Counter[str] = Counter()
    category_counter: Counter[str] = Counter()

    for item in items:
        for topic in item.get("topics", []):
            topic_counter[topic] += 1
        intent_counter[item.get("intent", "khiếu nại")] += 1
        source_counter[item.get("source", "unknown")] += 1
        category_counter[item.get("product_category", "unknown")] += 1

    group.update(
        {
            "count": len(items),
            "sentiment_breakdown": sentiment_counts(items),
            "top_topics": dict(topic_counter.most_common(8)),
            "intents": dict(intent_counter.most_common(5)),
            "sources": dict(source_counter.most_common(8)),
            "categories": dict(category_counter.most_common(8)),
            "representative_feedback_ids": bounded_sample([item.get("feedback_id") for item in items], 10),
            "sample_quotes": bounded_sample([item.get("text", "") for item in items if item.get("text")], 3),
        }
    )
    return group


def aggregate_feedback(
    feedbacks: list[dict[str, Any]],
    sentiment_results: list[dict[str, Any]],
    topic_results: list[dict[str, Any]],
) -> dict[str, Any]:
    annotated = _annotate_feedbacks(feedbacks, sentiment_results, topic_results)

    by_brand: dict[tuple[str], list[dict[str, Any]]] = defaultdict(list)
    by_source: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    by_category: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    by_topic: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    by_intent: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)

    for item in annotated:
        brand = item.get("brand", "Guardian")
        source = item.get("source", "unknown")
        category = item.get("product_category", "unknown")
        intent = item.get("intent", "khiếu nại")
        by_brand[(brand,)].append(item)
        by_source[(brand, source)].append(item)
        by_category[(brand, category)].append(item)
        by_intent[(brand, intent)].append(item)
        for topic in item.get("topics", []):
            by_topic[(brand, topic)].append(item)

    action_queue = [
        {
            "feedback_id": item.get("feedback_id"),
            "source": item.get("source"),
            "topic": (item.get("topics") or [""])[0],
            "sentiment": item.get("sentiment"),
            "escalated": bool(item.get("escalated")),
            "resolved": item.get("resolved"),
            "priority": 3 if item.get("escalated") else 2 if item.get("sentiment") == "negative" else 1,
            "text": item.get("text", "")[:240],
        }
        for item in annotated
        if item.get("brand") == "Guardian"
        and (item.get("sentiment") == "negative" or item.get("resolved") is False or item.get("escalated"))
    ]
    action_queue.sort(key=lambda item: item["priority"], reverse=True)

    return {
        "annotated_feedbacks": annotated,
        "summary": {
            "by_brand": [_make_group(key, items, ["brand"]) for key, items in by_brand.items()],
            "by_source": [_make_group(key, items, ["brand", "source"]) for key, items in by_source.items()],
            "by_category": [_make_group(key, items, ["brand", "product_category"]) for key, items in by_category.items()],
            "by_topic": [_make_group(key, items, ["brand", "topic"]) for key, items in by_topic.items()],
            "by_intent": [_make_group(key, items, ["brand", "intent"]) for key, items in by_intent.items()],
        },
        "action_queue": action_queue[:50],
    }


if __name__ == "__main__":
    feedbacks = load_demo_feedbacks(limit=40)
    sentiments = analyze_sentiments(feedbacks)
    topics = analyze_topics(feedbacks, sentiments)
    print(json.dumps(aggregate_feedback(feedbacks, sentiments, topics)["summary"]["by_topic"][:5], ensure_ascii=False, indent=2))
