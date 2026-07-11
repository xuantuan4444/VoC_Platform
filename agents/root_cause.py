from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.common import DeepSeekClient, load_demo_feedbacks
from agents.sentiment import analyze_sentiments
from agents.topic_intent import analyze_topics
from agents.trend import analyze_trends


def _feedback_by_id(annotated: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(item.get("feedback_id")): item for item in annotated}


def _confidence(evidence_count: int, change_pct: float, followup_count: int) -> str:
    if evidence_count >= 15 and change_pct > 200:
        return "high"
    if evidence_count >= 8 and (change_pct > 100 or followup_count > 0):
        return "medium"
    return "low"


def _heuristic_hypothesis(topic: str, items: list[dict[str, Any]], source_counts: Counter[str]) -> str:
    text = " ".join(item.get("text", "").lower() for item in items)
    top_sources = ", ".join(source for source, _ in source_counts.most_common(3))

    if topic == "giao hàng trễ":
        if "đổi đối tác" in text or "đối tác vận chuyển" in text:
            return (
                "Khả năng cao spike đến từ việc thay đổi hoặc quá tải đối tác vận chuyển, "
                f"vì phản ánh tăng đồng thời ở {top_sources} và nhiều khách nhắc giao chậm/chưa nhận hàng."
            )
        return (
            "Khả năng cao vấn đề nằm ở fulfillment hoặc phối hợp vận chuyển, "
            f"vì phản ánh giao hàng xuất hiện cùng lúc trên {top_sources} trong cửa sổ gần nhất."
        )
    if topic == "website/app lỗi":
        return "Vấn đề có khả năng đến từ lỗi ổn định app/website ở bước tải trang hoặc thanh toán."
    if topic == "sản phẩm lỗi/hết hạn":
        return "Vấn đề có khả năng đến từ kiểm soát tồn kho, hạn dùng hoặc bảo quản trước khi giao."
    if topic == "đóng gói":
        return "Vấn đề có khả năng đến từ quy trình đóng gói và bảo vệ hàng trong vận chuyển."
    if topic == "thái độ nhân viên":
        return "Vấn đề có khả năng nằm ở chất lượng tư vấn và quy trình xử lý tình huống tại điểm chạm CSKH/cửa hàng."
    if topic == "quy trình đổi trả":
        return "Vấn đề có khả năng nằm ở chính sách đổi trả chưa rõ hoặc trải nghiệm xử lý sau bán còn chậm."
    return "Có tín hiệu bất thường ở nhóm phản ánh này; cần kiểm tra thêm theo nguồn phát sinh và nhóm sản phẩm liên quan."


def analyze_root_causes(
    aggregated: dict[str, Any],
    trends: list[dict[str, Any]],
    alerts: list[dict[str, Any]] | None = None,
    use_llm: bool = True,
) -> list[dict[str, Any]]:
    annotated = aggregated.get("annotated_feedbacks", [])
    indexed = _feedback_by_id(annotated)
    client = DeepSeekClient(model="deepseek-v4-pro")

    alert_topics = {item.get("topic") for item in alerts or [] if item.get("brand") == "Guardian"}
    candidates = [
        trend for trend in trends
        if trend.get("brand") == "Guardian" and trend.get("topic") in alert_topics
    ]

    results: list[dict[str, Any]] = []
    for trend in candidates:
        evidence_ids = [str(value) for value in trend.get("evidence_ids", [])]
        items = [indexed[item_id] for item_id in evidence_ids if item_id in indexed]
        if not items:
            continue
        topic = str(trend.get("topic"))
        source_counts = Counter(item.get("source", "unknown") for item in items)
        category_counts = Counter(item.get("product_category", "unknown") for item in items)
        followup_count = sum(1 for item in items if item.get("is_followup_of"))
        sample_quotes = [item.get("text", "") for item in items[:5]]

        hypothesis = None
        analysis_method = "heuristic_fallback"
        if use_llm:
            llm_result = client.complete_json(
                "Bạn là Root Cause Agent. Trả JSON hợp lệ, ngắn gọn, có hypothesis.",
                json.dumps(
                    {
                        "topic": topic,
                        "trend": trend,
                        "source_counts": dict(source_counts),
                        "category_counts": dict(category_counts),
                        "followup_count": followup_count,
                        "sample_quotes": sample_quotes,
                    },
                    ensure_ascii=False,
                ),
            )
            if llm_result:
                hypothesis = llm_result.get("root_cause_hypothesis") or llm_result.get("hypothesis")
                if hypothesis:
                    analysis_method = "llm"

        if not hypothesis:
            hypothesis = _heuristic_hypothesis(topic, items, source_counts)

        results.append(
            {
                "topic": topic,
                "root_cause_hypothesis": hypothesis,
                "supporting_evidence_ids": evidence_ids[:12],
                "confidence": _confidence(len(items), float(trend.get("change_pct", 0)), followup_count),
                "source_distribution": dict(source_counts.most_common()),
                "category_distribution": dict(category_counts.most_common()),
                "followup_count": followup_count,
                "analysis_method": analysis_method,
                "model": client.model if analysis_method == "llm" else None,
                "limitations": (
                    "Đây là giả thuyết dựa trên tương quan trong feedback; cần đối chiếu dữ liệu vận hành "
                    "và xác nhận với đội phụ trách trước khi kết luận quan hệ nhân quả."
                ),
            }
        )

    return results


if __name__ == "__main__":
    feedbacks = load_demo_feedbacks()
    sentiments = analyze_sentiments(feedbacks)
    topics = analyze_topics(feedbacks, sentiments)
    aggregated = aggregate_feedback(feedbacks, sentiments, topics)
    trends = analyze_trends(aggregated)
    print(json.dumps(analyze_root_causes(aggregated, trends)[:5], ensure_ascii=False, indent=2))
