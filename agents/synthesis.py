from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.alerting import run_alert_pipeline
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
    """Generate alerts from trend results using statistical significance criteria.

    Uses z_score > 3 (statistical significance) and current_count >= 3
    instead of the old hard-coded change_pct > 200 threshold.
    """
    alerts = []
    for trend in trends:
        if trend.get("brand") != "Guardian":
            continue
        # Use statistical significance: z_score > 3 and current_count >= 3
        z_score = abs(trend.get("z_score", 0))
        current_count = trend.get("current_count", 0)
        is_significant = trend.get("is_significant", z_score > 3 and current_count >= 3)

        if not is_significant and z_score <= 3:
            continue

        # Determine direction
        z_val = trend.get("z_score", 0)
        change_pct = trend.get("change_pct", 0)
        if z_val > 0:
            direction_text = "tăng"
        elif z_val < 0:
            direction_text = "giảm"
        else:
            direction_text = "thay đổi"

        alerts.append(
            {
                "severity": (
                    "critical" if z_score > 6 and current_count >= 10
                    else "high" if z_score > 4 or current_count >= 10
                    else "medium"
                ),
                "topic": trend.get("topic"),
                "message": (
                    f"{trend.get('topic')} {direction_text} {abs(change_pct)}% "
                    f"so với baseline (Z={trend.get('z_score')}, "
                    f"{trend.get('current_count')} phản ánh hiện tại)."
                ),
                "z_score": trend.get("z_score"),
                "change_pct": change_pct,
                "is_significant": is_significant,
                "trend": trend.get("trend"),
                "evidence_ids": trend.get("evidence_ids", []),
                "related_events": trend.get("related_events", []),
                "forecast_7d": trend.get("forecast_7d"),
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
    alerting_results: dict[str, Any] | None = None,
    embedding_results: dict[str, Any] | None = None,
    competitive_intel: dict[str, Any] | None = None,
    conversation_results: dict[str, Any] | None = None,
    multimodal_results: dict[str, Any] | None = None,
    response_suggestions: list[dict[str, Any]] | None = None,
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

    # Extract alerts by route from alert engine
    all_alerts = alerting_results.get("alerts", []) if alerting_results else []
    cs_alerts = [a for a in all_alerts if a.get("route") == "customer_service"]
    ops_alerts = [a for a in all_alerts if a.get("route") == "operations"]

    # Extract significance summaries from benchmark
    significance_summary = []
    for bench in benchmarks:
        sig = bench.get("significance", {})
        for comp_key, comp_data in sig.items():
            if comp_data.get("is_significant"):
                significance_summary.append({
                    "category": bench.get("category"),
                    "comparison": comp_key,
                    "p_value": comp_data.get("p_value"),
                    "effect_size_cohens_d": comp_data.get("effect_size_cohens_d"),
                    "interpretation": comp_data.get("interpretation"),
                })

    return {
        "customer_service": {
            "action_queue": aggregated.get("action_queue", [])[:20],
            "root_causes": root_causes,
            "active_alerts": cs_alerts[:10],
            "alert_summary": alerting_results.get("summary", {}) if alerting_results else {},
            "conversation_metrics": {
                "total": conversation_results.get("total_conversations", 0),
                "resolution_rate": conversation_results.get("resolution_rate", 0),
                "escalation_rate": conversation_results.get("escalation_rate", 0),
                "avg_agent_score": conversation_results.get("avg_agent_score", 0),
            } if conversation_results else None,
            "response_templates": response_suggestions[:5] if response_suggestions else [],
        },
        "commercial": {
            "benchmark": benchmarks,
            "sentiment_by_category": aggregated.get("summary", {}).get("by_category", []),
            "significance_summary": significance_summary,
        },
        "marketing": {
            "trends": guardian_trends,
            "topic_summary": aggregated.get("summary", {}).get("by_topic", []),
            "emerging_topics": [
                t for t in aggregated.get("annotated_feedbacks", [])
                if t.get("is_emerging_topic")
            ][:10],
        },
        "ecommerce": {
            "issues": ecommerce_issues,
            "source_breakdown": aggregated.get("summary", {}).get("by_source", []),
            "ops_alerts": ops_alerts[:10],
            "product_quality": {
                "total_images": multimodal_results.get("total_images", 0),
                "defect_rate": multimodal_results.get("defect_rate", 0),
                "expiry_concern_rate": multimodal_results.get("expiry_concern_rate", 0),
                "damaged_package_rate": multimodal_results.get("damaged_package_rate", 0),
            } if multimodal_results else None,
        },
        "leadership": {
            "executive_summary": executive_summary,
            "kpis": kpis,
            "alerts_critical": [a for a in all_alerts if a.get("severity") == "critical"][:5],
            "competitive_narrative": competitive_intel.get("executive_narrative") if competitive_intel else None,
            "strategic_recommendations": competitive_intel.get("strategic_recommendations") if competitive_intel else [],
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

    # Build trend text using Z-score instead of change_pct
    if top_trend:
        z_score = top_trend.get("z_score", 0)
        trend_label = top_trend.get("trend", "stable")
        if trend_label in ("spike", "seasonal_spike"):
            trend_text = (
                f"Vấn đề nổi bật nhất là {top_trend['topic']} với Z-score={z_score:.1f} "
                f"(spike {top_trend.get('current_count', 0)} phản ánh trong cửa sổ gần nhất)"
            )
        elif trend_label == "rising":
            trend_text = (
                f"{top_trend['topic']} đang có xu hướng tăng (Z={z_score:.1f}, "
                f"{top_trend.get('current_count', 0)} phản ánh)"
            )
        else:
            trend_text = (
                f"Vấn đề nổi bật nhất là {top_trend['topic']} "
                f"(Z-score={z_score:.1f}, {top_trend.get('current_count', 0)} phản ánh)"
            )
    else:
        trend_text = "Chưa có spike rõ ràng trong cửa sổ gần nhất"

    # Build benchmark text using the new enriched format
    if weakest:
        category = weakest.get("category", "unknown")
        significance = weakest.get("significance", {})
        vs_hasaki = significance.get("guardian_vs_hasaki", {})
        if vs_hasaki.get("is_significant"):
            benchmark_text = (
                f"Ở nhóm {category}, Guardian thấp hơn Hasaki có ý nghĩa thống kê "
                f"(p={vs_hasaki.get('p_value', '-')})"
            )
        else:
            benchmark_text = (
                f"Ở nhóm {category}, Guardian đang xếp sau Hasaki "
                f"(chênh lệch {vs_hasaki.get('mean_diff', '-')} điểm, "
                f"chưa có ý nghĩa thống kê)"
            )
    else:
        benchmark_text = "Benchmark cho thấy Guardian có vị thế cạnh tranh tương đối ổn định"

    # Build action text from new root_cause structure
    if root_causes:
        rc = root_causes[0]
        # New format: root_causes list with 'hypothesis' key
        causes = rc.get("root_causes", [])
        if causes:
            action_text = causes[0].get("hypothesis", "Nên tiếp tục theo dõi các topic có tỷ lệ tiêu cực cao.")
            # If there are recommended actions from the resolution
            resolution = rc.get("resolution", {})
            recommended = resolution.get("recommended_actions", [])
            if recommended:
                action_text = recommended[0].get("action", action_text)
        else:
            action_text = "Nên tiếp tục theo dõi các topic có tỷ lệ tiêu cực cao."
    else:
        action_text = "Nên tiếp tục theo dõi các topic có tỷ lệ tiêu cực cao."

    return f"{trend_text}. {benchmark_text}. Khuyến nghị ưu tiên: {action_text}"


def synthesize_insights(
    aggregated: dict[str, Any],
    trends: list[dict[str, Any]],
    root_causes: list[dict[str, Any]],
    benchmarks: list[dict[str, Any]],
    alerting_results: dict[str, Any] | None = None,
    embedding_results: dict[str, Any] | None = None,
    competitive_intel: dict[str, Any] | None = None,
    conversation_results: dict[str, Any] | None = None,
    multimodal_results: dict[str, Any] | None = None,
    response_suggestions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Synthesize all agent outputs into a unified dashboard-ready view.

    Parameters
    ----------
    aggregated : dict
        Output from aggregation.aggregate_feedback()
    trends : list[dict]
        Output from trend.analyze_trends()
    root_causes : list[dict]
        Output from root_cause.analyze_root_causes()
    benchmarks : list[dict]
        Output from benchmark.analyze_benchmarks()
    alerting_results : dict, optional
        Output from alerting.run_alert_pipeline() — replaces inline _alerts()
    embedding_results : dict, optional
        Output from SemanticIndex (search capabilities summary)
    """
    guardian = _guardian_items(aggregated)
    sentiment_breakdown = sentiment_counts(guardian)
    total = len(guardian)
    negative_pct = round((sentiment_breakdown["negative"] / total) * 100, 1) if total else 0.0

    # Use alerting engine results if available, otherwise fallback to inline _alerts()
    if alerting_results is not None:
        alerts = alerting_results.get("alerts", [])
        alert_summary = alerting_results.get("summary", {})
        open_alerts = alert_summary.get("total", len(alerts))
    else:
        alerts = _alerts(trends)
        alert_summary = {}
        open_alerts = len(alerts)

    kpis = {
        "total_feedback": total,
        "negative_pct": negative_pct,
        "top_issue": _top_topic(guardian),
        "open_alerts": open_alerts,
    }
    executive_summary = _executive_summary(kpis, trends, root_causes, benchmarks)
    dashboard_data = {
        "kpis": kpis,
        "alerts": alerts,
        "alert_summary": alert_summary,
        "sentiment_summary": sentiment_breakdown,
        "topic_summary": aggregated.get("summary", {}).get("by_topic", []),
        "trend_analysis": trends,
        "root_causes": root_causes,
        "benchmark": benchmarks,
        "role_views": _role_views(aggregated, trends, benchmarks, root_causes, executive_summary, kpis, alerting_results, embedding_results, competitive_intel, conversation_results, multimodal_results),
    }

    if embedding_results is not None:
        dashboard_data["semantic_search"] = embedding_results

    if competitive_intel is not None:
        dashboard_data["competitive_intelligence"] = competitive_intel

    if conversation_results is not None:
        dashboard_data["conversation_analytics"] = conversation_results

    if multimodal_results is not None:
        dashboard_data["multimodal_analysis"] = multimodal_results

    if response_suggestions is not None:
        dashboard_data["response_suggestions"] = response_suggestions

    return {"dashboard_data": dashboard_data, "executive_summary": executive_summary}


if __name__ == "__main__":
    feedbacks = load_demo_feedbacks()
    sentiments = analyze_sentiments(feedbacks)
    topics = analyze_topics(feedbacks, sentiments)
    aggregated = aggregate_feedback(feedbacks, sentiments, topics)
    trends = analyze_trends(aggregated)
    root_causes = analyze_root_causes(aggregated, trends)
    benchmarks = analyze_benchmarks(aggregated, trends)

    # Run alerting engine
    alerting_results = run_alert_pipeline(
        trend_results=trends,
        benchmark_results=benchmarks,
        topic_results=topics,
        aggregated=aggregated,
    )

    print(json.dumps(
        synthesize_insights(
            aggregated, trends, root_causes, benchmarks,
            alerting_results=alerting_results,
        ),
        ensure_ascii=False, indent=2,
    )[:4000])
