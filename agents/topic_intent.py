from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import DeepSeekClient, feedback_text, load_demo_feedbacks, load_taxonomy


TOPIC_KEYWORDS = {
    "giao hàng trễ": ["trễ", "chậm", "chưa nhận", "chưa thấy", "đợi", "lâu", "đổi đối tác"],
    "sản phẩm lỗi/hết hạn": ["hết hạn", "hsd", "lỗi", "hỏng", "vỡ", "rò", "gần hết", "mùi lạ"],
    "thái độ nhân viên": ["nhân viên", "thái độ", "tư vấn", "khó chịu", "không nhiệt tình", "cọc"],
    "giá cả": ["giá", "đắt", "rẻ", "chênh", "phí", "tiền"],
    "đóng gói": ["đóng gói", "gói hàng", "móp", "bọc", "thùng", "seal"],
    "chương trình khuyến mãi": ["khuyến mãi", "sale", "mua 1", "voucher", "giảm giá", "tặng"],
    "chất lượng sản phẩm": ["chất lượng", "dùng", "kích ứng", "dịu", "hiệu quả", "da", "tóc"],
    "quy trình đổi trả": ["đổi trả", "hoàn tiền", "đổi size", "trả hàng", "bảo hành"],
    "website/app lỗi": ["app", "web", "website", "load", "lag", "thanh toán", "báo lỗi"],
}

DELIVERY_TERMS = ["giao", "ship", "vận chuyển", "đơn hàng", "order"]
DELAY_TERMS = ["trễ", "chậm", "chưa nhận", "chưa thấy", "đợi", "lâu", "tuần trước", "3 ngày", "5 ngày", "đổi đối tác"]


def _validate_topics(topics: list[str], taxonomy: dict[str, list[str]]) -> list[str]:
    allowed = set(taxonomy.get("issue_topics") or TOPIC_KEYWORDS.keys())
    valid = [topic for topic in topics if topic in allowed]
    if valid:
        return valid
    return ["khác"] if "khác" in allowed else ["chất lượng sản phẩm"]


def _heuristic_topics(text: str, taxonomy: dict[str, list[str]]) -> list[str]:
    lower = text.lower()
    topics = []
    for topic, keywords in TOPIC_KEYWORDS.items():
        if topic == "giao hàng trễ":
            has_delivery_context = any(term in lower for term in DELIVERY_TERMS)
            has_delay_signal = any(term in lower for term in DELAY_TERMS)
            if has_delivery_context and has_delay_signal:
                topics.append(topic)
            continue
        if any(keyword in lower for keyword in keywords):
            topics.append(topic)
    return _validate_topics(topics, taxonomy)


def _heuristic_intent(text: str, topics: list[str], sentiment: str | None, taxonomy: dict[str, list[str]]) -> str:
    lower = text.lower()
    allowed = set(taxonomy.get("intents") or [])
    if any(term in lower for term in ["hasaki", "watsons", "đối thủ", "so với"]):
        intent = "so sánh đối thủ"
    elif any(term in lower for term in ["đổi", "trả", "hoàn tiền", "bảo hành"]):
        intent = "yêu cầu đổi trả"
    elif "?" in text or any(term in lower for term in ["hỏi", "xin hỏi", "cho hỏi", "không ạ", "k ạ"]):
        intent = "hỏi đáp"
    elif sentiment == "positive" and not any(topic in topics for topic in ["giao hàng trễ", "sản phẩm lỗi/hết hạn", "website/app lỗi"]):
        intent = "khen ngợi"
    else:
        intent = "khiếu nại"
    return intent if intent in allowed else "khiếu nại"


def classify_topic_intent(
    feedback: dict[str, Any],
    sentiment_result: dict[str, Any] | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    taxonomy = load_taxonomy()
    text = feedback_text(feedback)
    client = DeepSeekClient(model="deepseek-v4-flash")

    if use_llm:
        llm_result = client.complete_json(
            "Bạn là Topic/Intent Agent cho VoC tiếng Việt. Chỉ trả JSON hợp lệ.",
            (
                "Gán topic và intent theo taxonomy, không tạo nhãn mới. "
                "JSON gồm topics dạng list và intent dạng string.\n\n"
                f"Taxonomy topics: {taxonomy.get('issue_topics', [])}\n"
                f"Taxonomy intents: {taxonomy.get('intents', [])}\n"
                f"Feedback: {text}"
            ),
        )
        if llm_result:
            topics = _validate_topics(list(llm_result.get("topics") or []), taxonomy)
            intent = llm_result.get("intent")
            if intent not in set(taxonomy.get("intents") or []):
                intent = _heuristic_intent(text, topics, sentiment_result.get("sentiment") if sentiment_result else None, taxonomy)
            return {
                "feedback_id": feedback.get("feedback_id"), "topics": topics, "intent": intent,
                "classification_method": "llm", "model": client.model,
            }

    topics = _heuristic_topics(text, taxonomy)
    sentiment = sentiment_result.get("sentiment") if sentiment_result else None
    intent = _heuristic_intent(text, topics, sentiment, taxonomy)
    return {
        "feedback_id": feedback.get("feedback_id"), "topics": topics, "intent": intent,
        "classification_method": "heuristic_fallback", "model": None,
    }


def analyze_topics(
    feedbacks: list[dict[str, Any]],
    sentiment_results: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    sentiment_by_id = {item.get("feedback_id"): item for item in sentiment_results or []}
    return [
        classify_topic_intent(item, sentiment_by_id.get(item.get("feedback_id")))
        for item in feedbacks
    ]


if __name__ == "__main__":
    sample = load_demo_feedbacks(limit=5)
    print(json.dumps(analyze_topics(sample), ensure_ascii=False, indent=2))
