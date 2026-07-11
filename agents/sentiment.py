from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import DeepSeekClient, feedback_text, load_demo_feedbacks


POSITIVE_TERMS = {
    "ổn",
    "ok",
    "tốt",
    "thích",
    "ưng",
    "nhanh",
    "kỹ",
    "chắc chắn",
    "dễ chịu",
    "cảm ơn",
    "tuyệt",
    "đỉnh",
    "hài lòng",
    "tiết kiệm",
    "khuyến mãi",
    "nhiệt tình",
}

NEGATIVE_TERMS = {
    "trễ",
    "chậm",
    "lỗi",
    "lag",
    "hỏng",
    "móp",
    "vỡ",
    "kích ứng",
    "đỏ",
    "hết hạn",
    "hsd còn",
    "gần hết",
    "khó chịu",
    "ức chế",
    "cay",
    "tệ",
    "không hài lòng",
    "ko hài lòng",
    "không được",
    "ko được",
    "không thấy",
    "không nhận",
    "chưa nhận",
    "thái độ",
    "hoàn tiền",
    "đổi trả",
    "báo lỗi",
}

SARCASM_PATTERNS = [
    r"đỉnh thật.*(lỗi|lag|trễ|chậm|tệ)",
    r"tuyệt.*(lỗi|trễ|chậm|hết hạn)",
    r"10đ.*(ức chế|lỗi|trễ|chậm)",
]


def _score_text(text: str) -> int:
    lower = text.lower()
    score = 0
    for term in POSITIVE_TERMS:
        if term in lower:
            score += 1
    for term in NEGATIVE_TERMS:
        if term in lower:
            score -= 1
    if any(re.search(pattern, lower) for pattern in SARCASM_PATTERNS):
        score -= 3
    return score


def _rating_score(rating: Any) -> int:
    try:
        value = float(rating)
    except (TypeError, ValueError):
        return 0
    if value >= 4:
        return 2
    if value <= 2:
        return -2
    return 0


def _label_from_score(score: int) -> tuple[str, float]:
    if score >= 2:
        return "positive", min(0.95, 0.62 + score * 0.07)
    if score <= -2:
        return "negative", min(0.95, 0.62 + abs(score) * 0.07)
    return "neutral", 0.58


def _customer_turn_sentiments(feedback: dict[str, Any]) -> list[str]:
    sentiments: list[str] = []
    for turn in feedback.get("transcript") or []:
        if str(turn.get("role", "")).lower() != "customer":
            continue
        score = _score_text(str(turn.get("text", "")))
        sentiments.append(_label_from_score(score)[0])
    return sentiments


def _sentiment_shift(feedback: dict[str, Any]) -> str | None:
    sentiments = _customer_turn_sentiments(feedback)
    if len(sentiments) < 2:
        return None
    rank = {"negative": 0, "neutral": 1, "positive": 2}
    first = rank.get(sentiments[0], 1)
    last = rank.get(sentiments[-1], 1)
    if last > first:
        return "improved"
    if last < first:
        return "worsened"
    return "stable"


def classify_sentiment(feedback: dict[str, Any], use_llm: bool = True) -> dict[str, Any]:
    text = feedback_text(feedback)
    client = DeepSeekClient(model="deepseek-v4-flash")

    if use_llm:
        llm_result = client.complete_json(
            "Bạn là Sentiment Agent cho VoC tiếng Việt. Chỉ trả JSON hợp lệ.",
            (
                "Phân loại sentiment của feedback sau thành positive, neutral hoặc negative. "
                "Xử lý mỉa mai, teencode, viết tắt. JSON gồm sentiment, confidence.\n\n"
                f"Feedback: {text}"
            ),
        )
        if llm_result and llm_result.get("sentiment") in {"positive", "neutral", "negative"}:
            return {
                "feedback_id": feedback.get("feedback_id"),
                "sentiment": llm_result["sentiment"],
                "confidence": float(llm_result.get("confidence", 0.75)),
                "sentiment_shift": _sentiment_shift(feedback),
                "classification_method": "llm",
                "model": client.model,
            }

    score = _score_text(text) + _rating_score(feedback.get("rating"))
    sentiment, confidence = _label_from_score(score)
    return {
        "feedback_id": feedback.get("feedback_id"),
        "sentiment": sentiment,
        "confidence": round(confidence, 2),
        "sentiment_shift": _sentiment_shift(feedback),
        "classification_method": "heuristic_fallback",
        "model": None,
    }


def analyze_sentiments(feedbacks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [classify_sentiment(item) for item in feedbacks]


if __name__ == "__main__":
    sample = load_demo_feedbacks(limit=5)
    print(json.dumps(analyze_sentiments(sample), ensure_ascii=False, indent=2))
