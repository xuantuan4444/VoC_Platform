from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import DeepSeekClient, feedback_text, load_demo_feedbacks, load_taxonomy

# ---------------------------------------------------------------------------
# Emotion taxonomy (8 classes)
# ---------------------------------------------------------------------------
EMOTION_TAXONOMY = [
    "satisfied",
    "delighted",
    "neutral",
    "confused",
    "disappointed",
    "frustrated",
    "angry",
    "anxious",
]

NEGATIVE_EMOTIONS = {"confused", "disappointed", "frustrated", "angry", "anxious"}
POSITIVE_EMOTIONS = {"satisfied", "delighted"}

# ---------------------------------------------------------------------------
# Aspect-scoped keyword dictionaries
# ---------------------------------------------------------------------------
ASPECT_POSITIVE: dict[str, list[str]] = {
    "chất lượng sản phẩm": [
        "tốt", "hiệu quả", "dùng ok", "xài tốt", "mịn", "dịu", "hết mụn",
        "sáng da", "mềm", "mượt", "chắc", "khỏe", "đẹp", "cải thiện",
        "thấy rõ", "dùng thích", "rất ok", "bất ngờ",
    ],
    "giao hàng": [
        "nhanh", "đúng hẹn", "giao sớm", "ship nhanh", "nhận được rồi",
        "đóng gói kỹ", "giao hàng tốt", "nhận hàng nhanh",
    ],
    "thái độ nhân viên": [
        "nhiệt tình", "dễ thương", "tư vấn tốt", "chu đáo", "thân thiện",
        "lịch sự", "vui vẻ", "tận tình", "chuyên nghiệp",
    ],
    "website/app": [
        "mượt", "nhanh", "dễ dùng", "tiện", "load nhanh", "ok",
    ],
    "giá cả": [
        "rẻ", "hợp lý", "phải chăng", "tốt", "tiết kiệm", "ưu đãi",
    ],
    "chương trình khuyến mãi": [
        "hấp dẫn", "tốt", "giá tốt", "xịn",
    ],
    "đóng gói": [
        "kỹ", "chắc chắn", "cẩn thận", "đẹp", "an toàn",
    ],
    "quy trình đổi trả": [
        "nhanh", "dễ", "đơn giản", "thoải mái", "hỗ trợ tốt",
    ],
}

ASPECT_NEGATIVE: dict[str, list[str]] = {
    "chất lượng sản phẩm": [
        "kích ứng", "nổi mụn", "đỏ", "ngứa", "hết hạn", "hsd còn",
        "gần hết", "mùi lạ", "loãng", "không hiệu quả", "dở",
        "không thấy khác", "hư", "hỏng", "vỡ", "chảy", "rò rỉ",
    ],
    "giao hàng": [
        "trễ", "chậm", "lâu", "đợi", "chưa nhận", "chưa thấy",
        "tuần trước", "mấy ngày", "giao thiếu", "giao sai", "thất lạc",
    ],
    "thái độ nhân viên": [
        "cộc", "khó chịu", "thái độ", "không nhiệt tình", "cáu",
        "vô trách nhiệm", "bơ", "lơ", "không hỗ trợ",
    ],
    "website/app": [
        "lag", "lỗi", "chậm", "treo", "không vào được", "báo lỗi",
        "đơ", "thanh toán lỗi", "tải lại", "sập",
    ],
    "giá cả": [
        "đắt", "chênh", "mắc", "cao", "không hợp lý",
    ],
    "chương trình khuyến mãi": [
        "lừa", "ảo", "không đúng", "hết", "điều kiện", "phí",
    ],
    "đóng gói": [
        "móp", "bể", "rách", "ẩm", "không kỹ", "sơ sài", "lỏng lẻo",
    ],
    "quy trình đổi trả": [
        "không cho đổi", "phiền", "rườm rà", "lâu", "không hỗ trợ",
        "từ chối", "không hoàn tiền",
    ],
}

# ---------------------------------------------------------------------------
# Urgency signals
# ---------------------------------------------------------------------------
URGENCY_SIGNALS: dict[str, list[str]] = {
    "đe dọa rời bỏ": [
        "bỏ", "không mua nữa", "sang", "chuyển qua", "từ bỏ",
        "mất khách", "qua bên", "lần cuối",
    ],
    "so sánh đối thủ": [
        "hasaki", "watsons", "bên kia", "đối thủ", "so với", "hơn hẳn",
        "bên đó",
    ],
    "đòi hoàn tiền gấp": [
        "hoàn tiền ngay", "trả lại tiền", "đòi", "phải trả",
        "không nhận hàng",
    ],
    "kêu gọi tẩy chay": [
        "tẩy chay", "nói xấu", "đăng lên", "cảnh báo mọi người",
    ],
    "đe dọa pháp lý": [
        "kiện", "thưa", "pháp luật", "báo công an", "khiếu nại lên",
    ],
    "eskalation": [
        "gặp quản lý", "gặp sếp", "cấp trên", "tổng đài", "trụ sở",
    ],
}

# ---------------------------------------------------------------------------
# Sarcasm patterns
# ---------------------------------------------------------------------------
SARCASM_PATTERNS = [
    r"đỉnh thật.*(lỗi|lag|trễ|chậm|tệ)",
    r"tuyệt.*(lỗi|trễ|chậm|hết hạn)",
    r"10đ.*(ức chế|lỗi|trễ|chậm)",
    r"(hay|tốt) thật.*nhưng.*(lỗi|trễ|tệ|chậm)",
    r"siêu.*nhanh.*mới.*tuần",
]

# ---------------------------------------------------------------------------
# Emotion detection keywords
# ---------------------------------------------------------------------------
EMOTION_KEYWORDS: dict[str, list[str]] = {
    "delighted": [
        "tuyệt vời", "xuất sắc", "quá tốt", "rất thích", "đỉnh",
        "hoàn hảo", "yêu", "siêu", "tuyệt", "xuất sắc",
    ],
    "satisfied": [
        "tốt", "ok", "ổn", "được", "hài lòng", "tạm được", "khá",
        "dùng được", "chấp nhận được",
    ],
    "neutral": [],
    "confused": [
        "không hiểu", "lạ", "khó hiểu", "sao lại", "tại sao",
        "không rõ", "nhầm", "lộn",
    ],
    "disappointed": [
        "thất vọng", "không như mong đợi", "tưởng tốt", "buồn",
        "chán", "tiếc", "không đáng", "phí tiền",
    ],
    "frustrated": [
        "ức chế", "bực", "khó chịu", "cay", "mệt", "phiền",
        "làm phiền", "phiền phức", "lại nữa", "hoài",
    ],
    "angry": [
        "tệ", "dở", "tệ hại", "kinh khủng", "không thể chấp nhận",
        "quá đáng", "vô lý", "tức", "điên", "cực kỳ tệ",
    ],
    "anxious": [
        "lo", "sợ", "lo lắng", "không biết", "hồi hộp",
        "có sao không", "an toàn không",
    ],
}

# ---------------------------------------------------------------------------
# Intensity modifiers
# ---------------------------------------------------------------------------
INTENSITY_AMPLIFIERS = [
    "rất", "cực", "quá", "lắm", "vô cùng", "siêu", "cực kỳ",
    "khủng khiếp", "kinh khủng", "không thể", "hoàn toàn",
]
INTENSITY_DIMINISHERS = [
    "hơi", "tạm", "cũng", "khá", "bình thường", "tương đối",
]


def _detect_aspects(text: str) -> list[dict[str, Any]]:
    """Detect aspects mentioned in text and classify sentiment per aspect heuristically."""
    lower = text.lower()
    aspects: list[dict[str, Any]] = []

    aspect_triggers: dict[str, list[str]] = {
        "giao hàng": [
            "giao", "ship", "vận chuyển", "nhận hàng", "đơn hàng",
            "order", "shipper", "đối tác vận chuyển",
        ],
        "chất lượng sản phẩm": [
            "chất lượng", "dùng", "sản phẩm", "hàng", "sp", "mùi",
            "kết cấu", "hiệu quả", "da", "tóc",
        ],
        "thái độ nhân viên": [
            "nhân viên", "nv", "tư vấn", "thái độ", "shipper",
            "chăm sóc khách hàng", "cskh", "bán hàng",
        ],
        "website/app": [
            "app", "web", "website", "load", "thanh toán online",
            "ứng dụng", "đặt hàng online",
        ],
        "giá cả": [
            "giá", "đắt", "rẻ", "tiền", "phí", "chi phí", "giá cả",
        ],
        "đóng gói": [
            "đóng gói", "gói hàng", "móp", "bọc", "thùng", "hộp",
            "seal", "niêm phong",
        ],
        "chương trình khuyến mãi": [
            "khuyến mãi", "sale", "voucher", "giảm giá", "tặng",
            "mua 1", "ưu đãi", "flash sale",
        ],
        "quy trình đổi trả": [
            "đổi trả", "hoàn tiền", "trả hàng", "đổi", "bảo hành",
            "refund", "return",
        ],
    }

    for aspect_name, triggers in aspect_triggers.items():
        if not any(trigger in lower for trigger in triggers):
            continue

        pos_hits = sum(
            1 for kw in ASPECT_POSITIVE.get(aspect_name, []) if kw in lower
        )
        neg_hits = sum(
            1 for kw in ASPECT_NEGATIVE.get(aspect_name, []) if kw in lower
        )

        if pos_hits > neg_hits:
            sentiment = "positive"
            score = pos_hits
        elif neg_hits > pos_hits:
            sentiment = "negative"
            score = -neg_hits
        else:
            sentiment = "neutral"
            score = 0

        evidence = _extract_evidence(lower, triggers)
        emotion, _emotion_conf = _detect_emotion(lower, sentiment)
        intensity = _estimate_intensity(lower, sentiment)

        aspects.append(
            {
                "aspect": aspect_name,
                "sentiment": sentiment,
                "emotion": emotion,
                "intensity": intensity,
                "confidence": round(min(0.95, 0.60 + abs(score) * 0.08), 2),
                "evidence": evidence,
            }
        )

    # If no aspects detected, create a general one
    if not aspects:
        pos_total = sum(
            1 for kws in ASPECT_POSITIVE.values() for kw in kws if kw in lower
        )
        neg_total = sum(
            1 for kws in ASPECT_NEGATIVE.values() for kw in kws if kw in lower
        )
        sentiment = (
            "positive" if pos_total > neg_total
            else "negative" if neg_total > pos_total
            else "neutral"
        )
        emotion, _ = _detect_emotion(lower, sentiment)
        aspects.append(
            {
                "aspect": "trải nghiệm chung",
                "sentiment": sentiment,
                "emotion": emotion,
                "intensity": _estimate_intensity(lower, sentiment),
                "confidence": 0.55,
                "evidence": text[:200] if len(text) > 200 else text,
            }
        )

    return aspects


def _extract_evidence(text: str, triggers: list[str]) -> str:
    """Extract the sentence that best demonstrates the aspect."""
    sentences = re.split(r"[.!?;]\s*", text)
    for sentence in sentences:
        if any(trigger in sentence.lower() for trigger in triggers):
            return sentence.strip()[:200]
    return text[:200]


def _detect_emotion(text: str, sentiment: str) -> tuple[str, float]:
    """Detect emotion from text heuristically."""
    lower = text.lower()

    if any(re.search(pattern, lower) for pattern in SARCASM_PATTERNS):
        return "frustrated", 0.78

    best_emotion = "neutral"
    best_score = 0

    for emotion, keywords in EMOTION_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in lower)
        if hits > best_score:
            best_score = hits
            best_emotion = emotion

    # Ensure emotion matches sentiment polarity
    if sentiment == "positive" and best_emotion in NEGATIVE_EMOTIONS:
        best_emotion = "satisfied"
        best_score = max(best_score, 1)
    elif sentiment == "negative" and best_emotion in POSITIVE_EMOTIONS:
        best_emotion = "disappointed"
        best_score = max(best_score, 1)
    elif sentiment == "neutral" and best_score == 0:
        best_emotion = "neutral"

    confidence = min(0.92, 0.50 + best_score * 0.12)
    return best_emotion, round(confidence, 2)


def _estimate_intensity(text: str, sentiment: str) -> int:
    """Estimate intensity on 1-5 scale."""
    lower = text.lower()
    base = 3

    amp_count = sum(1 for amp in INTENSITY_AMPLIFIERS if amp in lower)
    dim_count = sum(1 for dim in INTENSITY_DIMINISHERS if dim in lower)

    excl_count = text.count("!")
    caps_ratio = sum(1 for c in text if c.isupper()) / max(len(text), 1)
    if excl_count > 2 or caps_ratio > 0.3:
        base += 1

    base += amp_count - dim_count
    return max(1, min(5, base))


def _detect_urgency(text: str, aspects: list[dict[str, Any]]) -> dict[str, Any]:
    """Detect urgency signals in feedback."""
    lower = text.lower()
    reasons: list[str] = []
    total_signals = 0

    for reason, signals in URGENCY_SIGNALS.items():
        hits = sum(1 for signal in signals if signal in lower)
        if hits > 0:
            reasons.append(reason)
            total_signals += hits

    high_intensity_aspects = [a for a in aspects if a.get("intensity", 0) >= 4]
    total_signals += len(high_intensity_aspects)

    is_urgent = total_signals >= 1
    urgency_score = min(0.95, total_signals * 0.25)

    return {
        "is_urgent": is_urgent,
        "urgency_score": round(urgency_score, 2),
        "reasons": reasons[:5],
    }


def _sentiment_shift(feedback: dict[str, Any]) -> dict[str, Any] | None:
    """Analyze sentiment trajectory across conversational turns."""
    transcript = feedback.get("transcript") or []
    if len(transcript) < 2:
        return None

    turn_sentiments: list[dict[str, Any]] = []
    for idx, turn in enumerate(transcript):
        role = str(turn.get("role", "")).lower()
        if role != "customer":
            continue
        turn_text = str(turn.get("text", ""))
        turn_aspects = _detect_aspects(turn_text)
        neg_count = sum(1 for a in turn_aspects if a["sentiment"] == "negative")
        pos_count = sum(1 for a in turn_aspects if a["sentiment"] == "positive")
        if neg_count > pos_count:
            sentiment = "negative"
        elif pos_count > neg_count:
            sentiment = "positive"
        else:
            sentiment = "neutral"

        turn_sentiments.append(
            {
                "turn": idx + 1,
                "sentiment": sentiment,
                "intensity": max((a.get("intensity", 2) for a in turn_aspects), default=2),
            }
        )

    if len(turn_sentiments) < 2:
        return None

    rank = {"negative": 0, "neutral": 1, "positive": 2}
    first = rank.get(turn_sentiments[0]["sentiment"], 1)
    last = rank.get(turn_sentiments[-1]["sentiment"], 1)

    changes = sum(
        1 for i in range(1, len(turn_sentiments))
        if turn_sentiments[i]["sentiment"] != turn_sentiments[i - 1]["sentiment"]
    )
    if changes >= len(turn_sentiments) / 2:
        trajectory = "volatile"
    elif last > first:
        trajectory = "improved"
    elif last < first:
        trajectory = "worsened"
    else:
        trajectory = "stable"

    return {
        "trajectory": trajectory,
        "turn_sentiments": turn_sentiments,
    }


def _aggregate_aspects(aspects: list[dict[str, Any]]) -> tuple[str, str, float]:
    """Derive overall sentiment and dominant emotion from per-aspect results."""
    if not aspects:
        return "neutral", "neutral", 0.55

    neg_count = sum(1 for a in aspects if a["sentiment"] == "negative")
    pos_count = sum(1 for a in aspects if a["sentiment"] == "positive")

    if neg_count > pos_count:
        overall = "negative"
    elif pos_count > neg_count:
        overall = "positive"
    else:
        overall = "neutral"

    negative_aspects = [a for a in aspects if a["sentiment"] == "negative"]
    target = negative_aspects if negative_aspects else aspects
    dominant = max(target, key=lambda a: a.get("intensity", 0))
    dominant_emotion = dominant.get("emotion", "neutral")

    confidences = [a.get("confidence", 0.5) for a in aspects]
    overall_conf = round(sum(confidences) / len(confidences), 2)

    return overall, dominant_emotion, overall_conf


def _rating_to_aspect(rating: Any) -> list[dict[str, Any]]:
    """Convert a numeric rating to a pseudo-aspect for enrichment."""
    try:
        value = float(rating)
    except (TypeError, ValueError):
        return []
    if value >= 4:
        return [{
            "aspect": "đánh giá sao",
            "sentiment": "positive",
            "emotion": "satisfied",
            "intensity": min(5, int(value)),
            "confidence": 0.70,
            "evidence": f"Rating {value}/5",
        }]
    if value <= 2:
        return [{
            "aspect": "đánh giá sao",
            "sentiment": "negative",
            "emotion": "disappointed",
            "intensity": max(1, 6 - int(value)),
            "confidence": 0.70,
            "evidence": f"Rating {value}/5",
        }]
    return []


# ---------------------------------------------------------------------------
# LLM-based classification
# ---------------------------------------------------------------------------
ASPECT_LLM_SYSTEM_PROMPT = """\
Bạn là Aspect-Based Sentiment Agent cho nền tảng VoC tiếng Việt.
Nhiệm vụ: Phân tích feedback theo từng aspect riêng biệt.

QUY TẮC:
1. Phát hiện TẤT CẢ các aspect được đề cập trong feedback (có thể 1 hoặc nhiều).
2. Mỗi aspect phải có: aspect (tên), sentiment (positive/neutral/negative),
   emotion, intensity (1-5), confidence (0-1), evidence (trích nguyên văn).
3. Emotion taxonomy: satisfied, delighted, neutral, confused, disappointed,
   frustrated, angry, anxious.
4. Xử lý: mỉa mai (đảo ngược sentiment), teencode, viết tắt, mixed-code Vi-En.
5. Phát hiện urgency signals và đưa vào urgency.is_urgent, urgency.urgency_score (0-1),
   urgency.reasons.
6. Output JSON theo schema cố định, không thêm comment hay text ngoài JSON.
7. Phát hiện so sánh đối thủ: nếu KH so sánh với Hasaki, Watsons, hoặc đối thủ khác,
   đưa vào trường competitor_mention: {competitor_name, aspect, direction (tốt hơn/tệ hơn/bằng)}."""


def classify_sentiment(feedback: dict[str, Any], use_llm: bool = True) -> dict[str, Any]:
    """Classify sentiment with aspect-level granularity.

    Returns a rich output with aspects, emotions, intensity, urgency, and evidence spans.
    """
    text = feedback_text(feedback)
    feedback_id = feedback.get("feedback_id")

    # --- LLM path ---
    if use_llm:
        client = DeepSeekClient(model="deepseek-v4-flash")
        taxonomy = load_taxonomy()
        llm_result = client.complete_json(
            ASPECT_LLM_SYSTEM_PROMPT,
            (
                "Phân tích feedback theo từng aspect. Trả JSON với các key:\n"
                "  aspects: [{aspect, sentiment, emotion, intensity (1-5), confidence, evidence}]\n"
                "  urgency: {is_urgent, urgency_score (0-1), reasons[]}\n"
                "  emotion (dominant emotion string)\n"
                "  competitor_mention: {competitor_name, aspect, direction} (nếu có so sánh đối thủ)\n\n"
                f"Đối thủ cần chú ý: Hasaki, Watsons\n"
                f"Taxonomy aspect gợi ý: {taxonomy.get('issue_topics', [])}\n"
                f"Feedback: {text}"
            ),
        )
        if llm_result:
            aspects_raw = llm_result.get("aspects") or []
            urgency_raw = llm_result.get("urgency") or {}
            aspects = [
                {
                    "aspect": a.get("aspect", "khác"),
                    "sentiment": a.get("sentiment", "neutral"),
                    "emotion": a.get("emotion", "neutral"),
                    "intensity": max(1, min(5, int(a.get("intensity", 3)))),
                    "confidence": round(float(a.get("confidence", 0.75)), 2),
                    "evidence": str(a.get("evidence", text[:200])),
                }
                for a in aspects_raw
                if a.get("aspect") and a.get("sentiment") in {"positive", "neutral", "negative"}
            ]
            if aspects:
                overall, dominant_emotion, overall_conf = _aggregate_aspects(aspects)
                urgency = {
                    "is_urgent": bool(urgency_raw.get("is_urgent", False)),
                    "urgency_score": round(float(urgency_raw.get("urgency_score", 0.0)), 2),
                    "reasons": list(urgency_raw.get("reasons", [])),
                }
                return {
                    "feedback_id": feedback_id,
                    "overall_sentiment": overall,
                    "overall_confidence": overall_conf,
                    "aspects": aspects,
                    "emotion": llm_result.get("emotion") or dominant_emotion,
                    "urgency": urgency,
                    "competitor_mention": llm_result.get("competitor_mention"),
                    "sentiment_shift": _sentiment_shift(feedback),
                }

    # --- Heuristic path (fallback or when LLM disabled) ---
    aspects = _detect_aspects(text)
    rating_aspects = _rating_to_aspect(feedback.get("rating"))
    aspects.extend(rating_aspects)

    overall, dominant_emotion, overall_conf = _aggregate_aspects(aspects)
    urgency = _detect_urgency(text, aspects)

    return {
        "feedback_id": feedback_id,
        "overall_sentiment": overall,
        "overall_confidence": overall_conf,
        "aspects": aspects,
        "emotion": dominant_emotion,
        "urgency": urgency,
        "sentiment_shift": _sentiment_shift(feedback),
    }


def analyze_sentiments(feedbacks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [classify_sentiment(item) for item in feedbacks]


# ---------------------------------------------------------------------------
# Backward-compatible accessor helpers
# ---------------------------------------------------------------------------
def sentiment_label(result: dict[str, Any]) -> str:
    """Extract simple sentiment label for downstream compatibility."""
    return result.get("overall_sentiment", "neutral")


def sentiment_confidence(result: dict[str, Any]) -> float:
    return float(result.get("overall_confidence", 0.5))


def aspect_sentiments(result: dict[str, Any]) -> list[dict[str, Any]]:
    return list(result.get("aspects", []))


if __name__ == "__main__":
    sample = load_demo_feedbacks(limit=5)
    results = analyze_sentiments(sample)
    print(json.dumps(results, ensure_ascii=False, indent=2))
