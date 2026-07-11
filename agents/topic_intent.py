from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import DeepSeekClient, feedback_text, load_demo_feedbacks, load_taxonomy

# ---------------------------------------------------------------------------
# Topic keyword dictionaries with stronger signals
# ---------------------------------------------------------------------------
TOPIC_KEYWORDS: dict[str, list[str]] = {
    "giao hàng trễ": [
        "trễ", "chậm", "chưa nhận", "chưa thấy", "đợi", "lâu",
        "đổi đối tác", "giao chậm", "quá hạn giao", "bao giờ nhận",
        "tuần trước", "3 ngày", "5 ngày", "mấy ngày rồi",
    ],
    "sản phẩm lỗi/hết hạn": [
        "hết hạn", "hsd", "lỗi", "hỏng", "vỡ", "rò", "gần hết",
        "mùi lạ", "hư", "không dùng được", "biến chất", "chảy nước",
        "mốc", "date", "expired",
    ],
    "thái độ nhân viên": [
        "nhân viên", "thái độ", "tư vấn", "khó chịu", "không nhiệt tình",
        "cọc", "cộc cằn", "vô trách nhiệm", "bơ", "không hỗ trợ",
        "shipper thái độ", "cskh kém",
    ],
    "giá cả": [
        "giá", "đắt", "rẻ", "chênh", "phí", "tiền", "mắc",
        "tăng giá", "giá cao", "không hợp lý", "chặt chém",
    ],
    "đóng gói": [
        "đóng gói", "gói hàng", "móp", "bọc", "thùng", "seal",
        "rách", "bể", "vỡ khi giao", "ẩm", "không kỹ",
    ],
    "chương trình khuyến mãi": [
        "khuyến mãi", "sale", "mua 1", "voucher", "giảm giá", "tặng",
        "ưu đãi", "km", "flash sale", "quà tặng", "tích điểm",
    ],
    "chất lượng sản phẩm": [
        "chất lượng", "dùng", "kích ứng", "dịu", "hiệu quả", "da", "tóc",
        "mịn", "mềm", "sáng", "cải thiện", "không hiệu quả", "vô dụng",
    ],
    "quy trình đổi trả": [
        "đổi trả", "hoàn tiền", "đổi size", "trả hàng", "bảo hành",
        "không cho đổi", "từ chối đổi", "refund", "đổi hàng",
    ],
    "website/app lỗi": [
        "app", "web", "website", "load", "lag", "thanh toán", "báo lỗi",
        "đơ", "treo", "sập", "không vào được", "lỗi tải",
    ],
}

# Delivery-context terms (only flag "giao hàng trễ" if these are present too)
DELIVERY_CONTEXT = ["giao", "ship", "vận chuyển", "đơn hàng", "order", "nhận hàng"]

# Intent keyword patterns
INTENT_PATTERNS: dict[str, list[str]] = {
    "so sánh đối thủ": [
        "hasaki", "watsons", "đối thủ", "so với", "bên kia", "bên đó",
        "hơn hẳn", "không bằng",
    ],
    "yêu cầu đổi trả": [
        "đổi", "trả", "hoàn tiền", "bảo hành", "trả lại", "đổi lại",
        "không nhận", "gửi lại",
    ],
    "hỏi đáp": [
        "cho hỏi", "xin hỏi", "có ai", "làm sao", "thế nào",
        "ở đâu", "khi nào", "bao lâu",
    ],
    "khen ngợi": [
        "tuyệt vời", "xuất sắc", "cảm ơn", "rất tốt", "quá tốt",
        "hoàn hảo", "đỉnh", "thần thánh",
    ],
    "khiếu nại": [
        "không được", "tệ", "kém", "không hài lòng", "phàn nàn",
        "bực", "ức chế", "sai", "không đúng",
    ],
    "góp ý": [
        "nên", "cần cải thiện", "đề nghị", "mong", "hy vọng",
        "góp ý", "đề xuất",
    ],
}

# Emerging topic signals — phrases suggesting a genuinely new topic
EMERGING_SIGNALS = [
    "chưa từng thấy", "lần đầu", "mới có", "gần đây mới",
    "trước giờ không bị", "chưa bao giờ",
]

# Product category keywords
CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "chăm sóc da": [
        "da", "mặt", "kem", "sữa rửa mặt", "serum", "dưỡng", "mụn",
        "chống nắng", "tẩy trang", "toner", "lotion",
    ],
    "chăm sóc tóc": [
        "tóc", "dầu gội", "dầu xả", "ủ tóc", "nhuộm", "gội",
        "xịt tóc", "hair", "rụng tóc",
    ],
    "mẹ và bé": [
        "bầu", "em bé", "con", "sữa bột", "tã", "bỉm", "mẹ",
        "trẻ em", "sơ sinh", "cho con",
    ],
    "thực phẩm chức năng": [
        "uống", "vitamin", "thực phẩm chức năng", "bổ sung", "viên",
        "collagen", "tpcn", "thuốc bổ",
    ],
    "chăm sóc cá nhân": [
        "răng", "miệng", "vệ sinh", "khử mùi", "băng vệ sinh",
        "dao cạo", "sữa tắm", "dầu gội", "nước hoa",
    ],
    "dược phẩm không kê đơn": [
        "thuốc", "dược", "bác sĩ", "toa", "đơn thuốc", "otc",
        "giảm đau", "cảm", "ho",
    ],
}


def _detect_product_category(text: str, taxonomy: dict[str, Any]) -> dict[str, Any]:
    """Classify which product category this feedback belongs to."""
    lower = text.lower()
    categories = taxonomy.get("product_categories") or list(CATEGORY_KEYWORDS.keys())
    scores: dict[str, int] = {}

    for category in categories:
        keywords = CATEGORY_KEYWORDS.get(category, [])
        score = sum(1 for kw in keywords if kw in lower)
        if score > 0:
            scores[category] = score

    if not scores:
        return {"category": categories[0] if categories else "chăm sóc da", "confidence": 0.40}

    best = max(scores, key=lambda k: scores[k])
    best_score = scores[best]
    total = sum(scores.values())
    confidence = round(min(0.92, 0.50 + (best_score / max(total, 1)) * 0.40), 2)

    return {"category": best, "confidence": confidence}


def _extract_evidence(text: str, topic: str | None) -> str:
    """Extract the sentence most relevant to a topic."""
    if not topic:
        return text[:200]
    keywords = TOPIC_KEYWORDS.get(topic, [])
    sentences = text.replace("!", ".").replace(";", ".").split(".")
    for sentence in sentences:
        lower = sentence.lower()
        if any(kw in lower for kw in keywords):
            return sentence.strip()[:200]
    return text[:200]


def _heuristic_topics(
    text: str, taxonomy: dict[str, Any]
) -> list[dict[str, Any]]:
    """Detect topics with per-topic confidence and evidence."""
    lower = text.lower()
    allowed_topics = taxonomy.get("issue_topics") or list(TOPIC_KEYWORDS.keys())
    results: list[dict[str, Any]] = []

    for topic in allowed_topics:
        keywords = TOPIC_KEYWORDS.get(topic, [])
        if not keywords:
            continue

        if topic == "giao hàng trễ":
            has_delivery = any(term in lower for term in DELIVERY_CONTEXT)
            has_delay = any(term in lower for term in keywords)
            if not (has_delivery and has_delay):
                continue

        hit_count = sum(1 for kw in keywords if kw in lower)
        if hit_count == 0:
            continue

        confidence = min(0.92, 0.55 + hit_count * 0.12)
        results.append(
            {
                "topic": topic,
                "confidence": round(confidence, 2),
                "is_primary": False,
                "evidence_span": _extract_evidence(text, topic),
            }
        )

    if results:
        # Sort by confidence, top one is primary
        results.sort(key=lambda t: t["confidence"], reverse=True)
        results[0]["is_primary"] = True
        return results

    # No topics matched — flag as emerging or "khác"
    if "khác" in allowed_topics:
        return [{
            "topic": "khác",
            "confidence": 0.45,
            "is_primary": True,
            "evidence_span": text[:200],
        }]
    return [{
        "topic": allowed_topics[0] if allowed_topics else "chất lượng sản phẩm",
        "confidence": 0.35,
        "is_primary": True,
        "evidence_span": text[:200],
    }]


def _detect_emerging_topic(text: str, topics: list[dict[str, Any]], taxonomy: dict[str, Any]) -> dict[str, Any] | None:
    """Detect if the feedback discusses a genuinely new/unknown topic."""
    # If all topics have low confidence and there are signals of novelty
    all_low_conf = all(t.get("confidence", 0) < 0.50 for t in topics)
    lower = text.lower()
    emerging_signal_count = sum(1 for sig in EMERGING_SIGNALS if sig in lower)

    # Check if terms seem like a coherent topic but aren't in taxonomy
    if all_low_conf or (emerging_signal_count > 0 and all(t.get("confidence", 0) < 0.6 for t in topics)):
        # Extract potential keywords for the new topic
        words = lower.split()
        unknown_terms = [
            w for w in words
            if len(w) > 3
            and not any(w in kw for kws in TOPIC_KEYWORDS.values() for kw in kws)
        ]
        sample_keywords = unknown_terms[:8] if len(unknown_terms) >= 3 else []

        return {
            "is_emerging_topic": True,
            "emerging_topic_label": None,
            "emerging_topic_keywords": sample_keywords,
            "suggested_label": None,
            "reason": (
                "Low taxonomy match confidence + novelty signals"
                if emerging_signal_count > 0
                else "No taxonomy topics above threshold"
            ),
        }
    return None


def _heuristic_intent(
    text: str, topics: list[dict[str, Any]], sentiment: str | None, taxonomy: dict[str, Any]
) -> dict[str, Any]:
    """Detect intent with confidence."""
    lower = text.lower()
    allowed_intents = taxonomy.get("intents") or list(INTENT_PATTERNS.keys())

    best_intent = "khiếu nại"
    best_score = 0

    for intent, keywords in INTENT_PATTERNS.items():
        if intent not in set(allowed_intents):
            continue
        score = sum(1 for kw in keywords if kw in lower)
        if score > best_score:
            best_score = score
            best_intent = intent

    # Fallback logic based on sentiment + topics
    if best_score == 0:
        topic_names = [t["topic"] for t in topics]
        if sentiment == "positive" and not any(
            t in topic_names
            for t in ["giao hàng trễ", "sản phẩm lỗi/hết hạn", "website/app lỗi"]
        ):
            best_intent = "khen ngợi" if "khen ngợi" in allowed_intents else "khiếu nại"
        elif "?" in text or any(q in lower for q in ["hỏi", "xin hỏi", "cho hỏi"]):
            best_intent = "hỏi đáp" if "hỏi đáp" in allowed_intents else "khiếu nại"
        else:
            best_intent = "khiếu nại"

    confidence = min(0.92, 0.55 + best_score * 0.15) if best_score > 0 else 0.50

    return {
        "primary": best_intent,
        "secondary": [],
        "confidence": round(confidence, 2),
    }


# ---------------------------------------------------------------------------
# LLM-based classification
# ---------------------------------------------------------------------------
TOPIC_LLM_SYSTEM_PROMPT = """\
Bạn là Topic/Intent Agent cho nền tảng VoC tiếng Việt.
Nhiệm vụ: Gán topics, intent, và product_category cho feedback.

QUY TẮC:
1. Gán TẤT CẢ topics phù hợp (multi-label), mỗi topic có confidence và evidence_span.
2. Đánh dấu topic chính (is_primary: true) - topic quan trọng nhất trong feedback.
3. Nếu feedback không khớp taxonomy hiện tại → phát hiện emerging topic (is_emerging_topic: true,
   emerging_topic_keywords, suggested_label).
4. Intent gồm: primary, secondary[] (nếu có), confidence.
5. Phân loại product_category dựa trên nội dung.
6. Xử lý teencode, viết tắt, mixed-code Vi-En.
7. Output JSON theo schema, không comment ngoài JSON."""


def classify_topic_intent(
    feedback: dict[str, Any],
    sentiment_result: dict[str, Any] | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    taxonomy = load_taxonomy()
    text = feedback_text(feedback)
    feedback_id = feedback.get("feedback_id")

    # Derive simple sentiment for fallback logic
    sentiment = None
    if sentiment_result:
        sentiment = sentiment_result.get("overall_sentiment") or sentiment_result.get("sentiment")

    # --- LLM path ---
    if use_llm:
        client = DeepSeekClient(model="deepseek-v4-flash")
        llm_result = client.complete_json(
            TOPIC_LLM_SYSTEM_PROMPT,
            (
                "Phân tích topics, intent, và product_category cho feedback. Trả JSON:\n"
                "  topics: [{topic, confidence, is_primary, evidence_span}]\n"
                "  intent: {primary, secondary[], confidence}\n"
                "  product_category: {category, confidence}\n"
                "  is_emerging_topic: bool\n"
                "  emerging_topic_label: string|null\n"
                "  emerging_topic_keywords: string[]\n\n"
                f"Taxonomy topics: {taxonomy.get('issue_topics', [])}\n"
                f"Taxonomy intents: {taxonomy.get('intents', [])}\n"
                f"Product categories: {taxonomy.get('product_categories', [])}\n"
                f"Feedback: {text}"
            ),
        )
        if llm_result:
            topics_raw = llm_result.get("topics") or []
            allowed_topics = set(taxonomy.get("issue_topics") or [])
            topics = [
                {
                    "topic": t.get("topic", "khác"),
                    "confidence": round(float(t.get("confidence", 0.70)), 2),
                    "is_primary": bool(t.get("is_primary", False)),
                    "evidence_span": str(t.get("evidence_span", text[:200])),
                }
                for t in topics_raw
                if t.get("topic")
            ]
            # Validate at least one topic
            if not topics:
                topics = [{"topic": "khác" if "khác" in allowed_topics else (list(allowed_topics)[0] if allowed_topics else "chất lượng sản phẩm"), "confidence": 0.40, "is_primary": True, "evidence_span": text[:200]}]

            # Ensure exactly one primary
            if not any(t["is_primary"] for t in topics):
                topics[0]["is_primary"] = True

            intent_raw = llm_result.get("intent") or {}
            allowed_intents = set(taxonomy.get("intents") or [])
            primary_intent = intent_raw.get("primary", "khiếu nại")
            if primary_intent not in allowed_intents:
                primary_intent = "khiếu nại" if "khiếu nại" in allowed_intents else list(allowed_intents)[0]

            cat_raw = llm_result.get("product_category") or {}
            product_category = cat_raw.get("category", "chăm sóc da")
            cat_confidence = round(float(cat_raw.get("confidence", 0.50)), 2)

            is_emerging = bool(llm_result.get("is_emerging_topic", False))

            return {
                "feedback_id": feedback_id,
                "primary_topic": next((t["topic"] for t in topics if t["is_primary"]), topics[0]["topic"]),
                "topics": topics,
                "intent": {
                    "primary": primary_intent,
                    "secondary": list(intent_raw.get("secondary", [])),
                    "confidence": round(float(intent_raw.get("confidence", 0.65)), 2),
                },
                "is_emerging_topic": is_emerging,
                "emerging_topic_label": llm_result.get("emerging_topic_label"),
                "emerging_topic_keywords": list(llm_result.get("emerging_topic_keywords", [])),
                "product_category": product_category,
                "category_confidence": cat_confidence,
            }

    # --- Heuristic path ---
    topics = _heuristic_topics(text, taxonomy)
    intent = _heuristic_intent(text, topics, sentiment, taxonomy)
    cat = _detect_product_category(text, taxonomy)
    emerging = _detect_emerging_topic(text, topics, taxonomy)

    result: dict[str, Any] = {
        "feedback_id": feedback_id,
        "primary_topic": topics[0]["topic"] if topics else "chất lượng sản phẩm",
        "topics": topics,
        "intent": intent,
        "product_category": cat["category"],
        "category_confidence": cat["confidence"],
    }

    if emerging:
        result["is_emerging_topic"] = True
        result["emerging_topic_label"] = None
        result["emerging_topic_keywords"] = emerging.get("emerging_topic_keywords", [])
    else:
        result["is_emerging_topic"] = False
        result["emerging_topic_label"] = None
        result["emerging_topic_keywords"] = []

    return result


def analyze_topics(
    feedbacks: list[dict[str, Any]],
    sentiment_results: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    sentiment_by_id = {item.get("feedback_id"): item for item in sentiment_results or []}
    return [
        classify_topic_intent(item, sentiment_by_id.get(item.get("feedback_id")))
        for item in feedbacks
    ]


# ---------------------------------------------------------------------------
# Backward-compatible helpers
# ---------------------------------------------------------------------------
def topic_list(result: dict[str, Any]) -> list[str]:
    """Extract flat topic list for backward compatibility."""
    return [t["topic"] for t in result.get("topics", [])]


def primary_topic(result: dict[str, Any]) -> str:
    return result.get("primary_topic", "chất lượng sản phẩm")


if __name__ == "__main__":
    sample = load_demo_feedbacks(limit=5)
    results = analyze_topics(sample)
    print(json.dumps(results, ensure_ascii=False, indent=2))
