from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.benchmark import analyze_benchmarks
from agents.common import DeepSeekClient, load_demo_feedbacks, sentiment_counts
from agents.root_cause import analyze_root_causes
from agents.sentiment import analyze_sentiments
from agents.topic_intent import analyze_topics
from agents.trend import analyze_trends


def _guardian_items(aggregated: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item
        for item in aggregated.get("annotated_feedbacks", [])
        if item.get("brand") == "Guardian"
    ]


def _top_topic(items: list[dict[str, Any]]) -> str | None:
    counter: Counter[str] = Counter()
    for item in items:
        for topic in item.get("topics", []):
            counter[topic] += 1
    return counter.most_common(1)[0][0] if counter else None


def _alerts(trends: list[dict[str, Any]]) -> list[dict[str, Any]]:
    alerts = []
    for trend in trends:
        if trend.get("brand") != "Guardian":
            continue
        if float(trend.get("change_pct", 0)) <= 200:
            continue
        alerts.append(
            {
                "severity": "high" if trend.get("current_count", 0) >= 10 else "medium",
                "topic": trend.get("topic"),
                "message": (
                    f"{trend.get('topic')} tăng {trend.get('change_pct')}% "
                    f"so với cửa sổ trước ({trend.get('current_count')} phản ánh hiện tại)."
                ),
                "evidence_ids": trend.get("evidence_ids", []),
            }
        )
    return alerts


def _role_views(
    aggregated: dict[str, Any],
    trends: list[dict[str, Any]],
    benchmarks: list[dict[str, Any]],
    root_causes: list[dict[str, Any]],
    executive_summary: str,
    kpis: dict[str, Any],
) -> dict[str, Any]:
    guardian_trends = [item for item in trends if item.get("brand") == "Guardian"]
    ecommerce_topics = {
        "giao hàng trễ",
        "website/app lỗi",
        "đóng gói",
        "quy trình đổi trả",
    }
    ecommerce_issues = [
        trend
        for trend in guardian_trends
        if trend.get("topic") in ecommerce_topics
    ]
    return {
        "customer_service": {
            "action_queue": aggregated.get("action_queue", [])[:20],
            "root_causes": root_causes,
        },
        "commercial": {
            "benchmark": benchmarks,
            "sentiment_by_category": aggregated.get("summary", {}).get("by_category", []),
        },
        "marketing": {
            "trends": guardian_trends,
            "topic_summary": aggregated.get("summary", {}).get("by_topic", []),
        },
        "ecommerce": {
            "issues": ecommerce_issues,
            "source_breakdown": aggregated.get("summary", {}).get("by_source", []),
        },
        "leadership": {
            "executive_summary": executive_summary,
            "kpis": kpis,
        },
    }


def _executive_summary(
    kpis: dict[str, Any],
    trends: list[dict[str, Any]],
    root_causes: list[dict[str, Any]],
    benchmarks: list[dict[str, Any]],
    use_llm: bool = True,
) -> str:
    top_trend = next((trend for trend in trends if trend.get("brand") == "Guardian"), None)
    weakest = next(
        (
            row
            for row in benchmarks
            if row.get("guardian_score") is not None
            and row.get("hasaki_score") is not None
            and row["guardian_score"] < row["hasaki_score"]
        ),
        None,
    )
    client = DeepSeekClient(model="deepseek-v4-flash")
    if use_llm:
        llm_result = client.complete_json(
            "Viết executive summary tiếng Việt cho lãnh đạo bán lẻ. Trả JSON với key summary.",
            json.dumps(
                {
                    "kpis": kpis,
                    "top_trend": top_trend,
                    "root_causes": root_causes[:3],
                    "benchmark": benchmarks[:3],
                },
                ensure_ascii=False,
            ),
        )
        if llm_result and llm_result.get("summary"):
            return str(llm_result["summary"])

    trend_text = (
        f"Vấn đề nổi bật nhất là {top_trend['topic']} với mức tăng {top_trend['change_pct']}% trong cửa sổ gần nhất"
        if top_trend
        else "Chưa có spike rõ ràng trong cửa sổ gần nhất"
    )
    benchmark_text = (
        f"Ở nhóm {weakest['category']}, Guardian đang yếu hơn Hasaki theo điểm trải nghiệm tổng hợp"
        if weakest
        else "Benchmark cho thấy Guardian có cả điểm mạnh và điểm yếu tùy nhóm sản phẩm"
    )
    action_text = root_causes[0]["root_cause_hypothesis"] if root_causes else "Nên tiếp tục theo dõi các topic có tỷ lệ tiêu cực cao."
    return f"{trend_text}. {benchmark_text}. Khuyến nghị ưu tiên: {action_text}"


def synthesize_insights(
    aggregated: dict[str, Any],
    trends: list[dict[str, Any]],
    root_causes: list[dict[str, Any]],
    benchmarks: list[dict[str, Any]],
) -> dict[str, Any]:
    guardian = _guardian_items(aggregated)
    sentiment_breakdown = sentiment_counts(guardian)
    total = len(guardian)
    negative_pct = round((sentiment_breakdown["negative"] / total) * 100, 1) if total else 0.0
    kpis = {
        "total_feedback": total,
        "negative_pct": negative_pct,
        "top_issue": _top_topic(guardian),
        "open_alerts": len(_alerts(trends)),
    }
    executive_summary = _executive_summary(kpis, trends, root_causes, benchmarks)
    alerts = _alerts(trends)
    dashboard_data = {
        "kpis": kpis,
        "alerts": alerts,
        "sentiment_summary": sentiment_breakdown,
        "topic_summary": aggregated.get("summary", {}).get("by_topic", []),
        "trend_analysis": trends,
        "root_causes": root_causes,
        "benchmark": benchmarks,
        "role_views": _role_views(aggregated, trends, benchmarks, root_causes, executive_summary, kpis),
    }
    return {"dashboard_data": dashboard_data, "executive_summary": executive_summary}


if __name__ == "__main__":
    feedbacks = load_demo_feedbacks()
    sentiments = analyze_sentiments(feedbacks)
    topics = analyze_topics(feedbacks, sentiments)
    aggregated = aggregate_feedback(feedbacks, sentiments, topics)
    trends = analyze_trends(aggregated)
    root_causes = analyze_root_causes(aggregated, trends)
    benchmarks = analyze_benchmarks(aggregated, trends)
    print(json.dumps(synthesize_insights(aggregated, trends, root_causes, benchmarks), ensure_ascii=False, indent=2)[:4000])
