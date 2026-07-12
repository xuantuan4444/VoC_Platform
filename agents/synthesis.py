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



def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _owner_for_route(route: str | None) -> str:
    return {
        "customer_service": "CS Lead",
        "operations": "E-commerce Ops",
        "marketing": "Marketing Lead",
        "management": "Business Leadership",
    }.get(route or "", "VoC Owner")


def _sla_for_severity(severity: str | None) -> str:
    return {
        "critical": "4h",
        "high": "24h",
        "medium": "72h",
        "low": "7d",
    }.get(severity or "", "72h")


def _priority_label(priority: int | float | None, urgent: bool = False) -> str:
    if urgent or (priority or 0) >= 5:
        return "Critical"
    if (priority or 0) >= 3:
        return "High"
    if (priority or 0) >= 2:
        return "Medium"
    return "Low"


def _evidence_catalog(annotated: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def first_value(mapping: dict[str, Any], keys: tuple[str, ...]) -> Any:
        for key in keys:
            value = mapping.get(key)
            if value not in (None, "", "N/A", "NA", "None", "null"):
                return value
        return None

    records: list[dict[str, Any]] = []
    for item in annotated:
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        product_name = first_value(metadata, ("product_name", "product", "item_name")) or first_value(
            item, ("product_name", "product", "item_name", "sku_name", "product_title")
        )
        campaign = first_value(
            metadata,
            ("campaign", "campaign_name", "promotion_name", "policy", "policy_name", "campaign_or_policy_mentioned"),
        ) or first_value(
            item,
            ("campaign", "campaign_name", "promotion_name", "policy", "policy_name", "campaign_or_policy_mentioned"),
        )
        records.append({
            "feedback_id": item.get("feedback_id"),
            "source": item.get("source"),
            "brand": item.get("brand", "Guardian"),
            "product_category": item.get("product_category"),
            "product_name": product_name,
            "campaign": campaign,
            "sentiment": item.get("sentiment"),
            "topics": _as_list(item.get("topics")),
            "primary_topic": item.get("primary_topic"),
            "intent": item.get("intent"),
            "text": item.get("text"),
            "timestamp": item.get("timestamp"),
            "rating": item.get("rating"),
            "metadata": metadata,
            "urgency": item.get("urgency", {}).get("is_urgent", False) if isinstance(item.get("urgency"), dict) else False,
        })
    return records


def _filter_options(evidence: list[dict[str, Any]], alerts: list[dict[str, Any]]) -> dict[str, list[str]]:
    def uniq(values: list[Any]) -> list[str]:
        return sorted({str(v) for v in values if v not in (None, "")})
    topics: list[Any] = []
    for item in evidence:
        topics.extend(item.get("topics") or [])
    return {
        "source": uniq([r.get("source") for r in evidence]),
        "brand": uniq([r.get("brand") for r in evidence]),
        "category": uniq([r.get("product_category") for r in evidence]),
        "sentiment": uniq([r.get("sentiment") for r in evidence]),
        "topic": uniq(topics + [a.get("topic") for a in alerts]),
        "severity": uniq([a.get("severity") for a in alerts]),
    }


def _sample_feedback(ids: list[Any], evidence_by_id: dict[str, dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    samples = []
    for fid in ids:
        row = evidence_by_id.get(str(fid))
        if row:
            samples.append(row)
        if len(samples) >= limit:
            break
    return samples


def _enrich_alerts(alerts: list[dict[str, Any]], evidence_by_id: dict[str, dict[str, Any]], root_causes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched = []
    rc_by_topic = {str(rc.get("topic", "")).lower(): rc for rc in root_causes if rc.get("topic")}
    for i, alert in enumerate(alerts):
        item = dict(alert)
        item.setdefault("alert_id", f"alert_{i+1:03d}")
        item.setdefault("topic_label_vi", item.get("topic"))
        ids = [str(x) for x in _as_list(item.get("evidence_ids"))]
        samples = _sample_feedback(ids, evidence_by_id, limit=5)
        source_distribution = Counter(sample.get("source") for sample in samples if sample.get("source"))
        item["evidence_count"] = len(ids)
        item["sample_feedback"] = samples
        item["source_distribution"] = dict(source_distribution)
        item["owner"] = item.get("owner") or item.get("assigned_to") or _owner_for_route(item.get("route"))
        item["sla"] = item.get("sla") or _sla_for_severity(item.get("severity"))
        item["action"] = item.get("action") or f"Review evidence and resolve {item.get('topic')} with owner {item['owner']}"
        rc = rc_by_topic.get(str(item.get("topic", "")).lower())
        item["likely_root_cause"] = item.get("likely_root_cause") or (rc.get("summary") if rc else None) or (rc.get("hypothesis") if rc else None)
        enriched.append(item)
    return enriched


def _topic_counts(records: list[dict[str, Any]], sentiment: str | None = None) -> Counter[str]:
    counter: Counter[str] = Counter()
    for row in records:
        if sentiment and row.get("sentiment") != sentiment:
            continue
        for topic in row.get("topics") or []:
            counter[str(topic)] += 1
    return counter


def _decision_support(
    aggregated: dict[str, Any],
    alerts: list[dict[str, Any]],
    trends: list[dict[str, Any]],
    benchmarks: list[dict[str, Any]],
    root_causes: list[dict[str, Any]],
    executive_summary: str,
    kpis: dict[str, Any],
    competitive_intel: dict[str, Any] | None,
    response_suggestions: list[dict[str, Any]] | None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    annotated = _as_list(aggregated.get("annotated_feedbacks"))
    evidence = _evidence_catalog(annotated)
    evidence_by_id = {str(row.get("feedback_id")): row for row in evidence if row.get("feedback_id") is not None}
    enriched_alerts = _enrich_alerts(alerts, evidence_by_id, root_causes)
    guardian_records = [r for r in evidence if r.get("brand") == "Guardian"]
    negative_records = [r for r in guardian_records if r.get("sentiment") == "negative"]
    negative_topics = _topic_counts(guardian_records, sentiment="negative")
    all_topics = _topic_counts(guardian_records)
    critical_alerts = [a for a in enriched_alerts if a.get("severity") == "critical"]
    top_alert_topic = enriched_alerts[0].get("topic") if enriched_alerts else kpis.get("top_issue")

    competitor_risk = None
    benchmark_rows = []
    for b in benchmarks:
        sample_size = b.get("sample_size", {}) if isinstance(b.get("sample_size"), dict) else {}
        row = {
            "category": b.get("category"),
            "guardian_score": b.get("guardian_score"),
            "hasaki_score": b.get("hasaki_score"),
            "watsons_score": b.get("watsons_score"),
            "guardian_weakness": b.get("guardian_weaker_at", []),
            "sample_size": sample_size,
            "evidence_ids": b.get("evidence_ids", []),
        }
        benchmark_rows.append(row)
        gaps = []
        if b.get("guardian_score") is not None and b.get("hasaki_score") is not None:
            gaps.append(("Hasaki", round(float(b["hasaki_score"]) - float(b["guardian_score"]), 2)))
        if b.get("guardian_score") is not None and b.get("watsons_score") is not None:
            gaps.append(("Watsons", round(float(b["watsons_score"]) - float(b["guardian_score"]), 2)))
        positive_gaps = [(brand, gap) for brand, gap in gaps if gap > 0]
        if positive_gaps:
            brand, gap = max(positive_gaps, key=lambda x: x[1])
            candidate = {"category": b.get("category"), "competitor": brand, "gap": gap}
            if competitor_risk is None or candidate["gap"] > competitor_risk["gap"]:
                competitor_risk = candidate

    response_by_id = {str(r.get("feedback_id")): r for r in (response_suggestions or []) if r.get("feedback_id") is not None}
    priority_queue = []
    for q in _as_list(aggregated.get("action_queue")):
        fid = str(q.get("feedback_id"))
        evidence_row = evidence_by_id.get(fid, {})
        response = response_by_id.get(fid, {})
        topic = q.get("topic") or evidence_row.get("primary_topic")
        urgent = bool(q.get("urgency"))
        priority_queue.append({
            "feedback_id": q.get("feedback_id"),
            "priority_label": _priority_label(q.get("priority"), urgent=urgent),
            "topic": topic,
            "topic_label_vi": topic,
            "source": q.get("source") or evidence_row.get("source"),
            "text": q.get("text") or evidence_row.get("text"),
            "sla": "4h" if urgent else "24h" if q.get("priority", 0) >= 3 else "72h",
            "owner": _owner_for_route("customer_service"),
            "urgency": urgent,
            "suggested_reply": response.get("suggested_reply"),
            "action": response.get("escalation_guidance") or "Review customer issue and respond using approved CS macro",
        })

    complaint_breakdown = [
        {"topic": topic, "topic_label_vi": topic, "count": count}
        for topic, count in negative_topics.most_common(8)
    ]
    escalation_routes = [
        {"topic": row["topic"], "topic_label_vi": row["topic_label_vi"], "owner": _owner_for_route("customer_service"), "sla": "24h"}
        for row in complaint_breakdown[:6]
    ]

    def product_sample(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "feedback_id": row.get("feedback_id"),
            "source": row.get("source"),
            "timestamp": row.get("timestamp"),
            "sentiment": row.get("sentiment"),
            "product_name": row.get("product_name"),
            "product_category": row.get("product_category"),
            "campaign": row.get("campaign"),
            "topics": _as_list(row.get("topics")),
            "primary_topic": row.get("primary_topic"),
            "text": row.get("text"),
        }

    product_groups: dict[tuple[str, str | None], list[dict[str, Any]]] = {}
    for row in negative_records:
        product = row.get("product_name")
        if not product:
            continue
        category = row.get("product_category")
        product_groups.setdefault((str(product), str(category) if category else None), []).append(row)
    product_risks = []
    for (product, category), rows in sorted(product_groups.items(), key=lambda x: len(x[1]), reverse=True)[:10]:
        top_issue = _topic_counts(rows, sentiment="negative").most_common(1)
        issue = top_issue[0][0] if top_issue else None
        product_risks.append({
            "product": product,
            "category": category,
            "issue": issue,
            "topic_label_vi": issue,
            "negative_count": len(rows),
            "suggested_action": f"Investigate {issue} for {product}" if issue else f"Investigate negative feedback for {product}",
            "owner": "Commercial Owner",
            "sla": "72h",
            "evidence_ids": [str(r.get("feedback_id")) for r in rows if r.get("feedback_id") is not None],
            "sample_feedback": [product_sample(r) for r in rows[:5]],
        })

    source_groups: dict[str, list[dict[str, Any]]] = {}
    for row in guardian_records:
        source_groups.setdefault(str(row.get("source") or "unknown"), []).append(row)
    channel_comparison = []
    for source, rows in source_groups.items():
        neg = [r for r in rows if r.get("sentiment") == "negative"]
        top_issue = _topic_counts(rows, sentiment="negative").most_common(1)
        channel_comparison.append({
            "channel": source,
            "feedback_count": len(rows),
            "negative_pct": round(len(neg) / len(rows) * 100, 1) if rows else 0.0,
            "top_issue": top_issue[0][0] if top_issue else None,
        })

    social_sources = {"threads", "tiktokshop", "tiktok", "facebook", "instagram"}
    social_feed = [
        {**row, "suggested_action": f"Clarify message around {row.get('primary_topic')}"}
        for row in guardian_records
        if str(row.get("source") or "").lower() in social_sources
    ][:30]
    campaign_sentiment = []
    campaign_groups: dict[str, list[dict[str, Any]]] = {}
    for row in guardian_records:
        campaign = row.get("campaign")
        if campaign:
            campaign_groups.setdefault(str(campaign), []).append(row)
    for campaign, rows in sorted(campaign_groups.items(), key=lambda x: len(x[1]), reverse=True):
        counts = sentiment_counts(rows)
        top_complaint = _topic_counts(rows, sentiment="negative").most_common(1)
        campaign_sentiment.append({
            "campaign": campaign,
            "positive": counts.get("positive", 0),
            "neutral": counts.get("neutral", 0),
            "negative": counts.get("negative", 0),
            "total": len(rows),
            "main_complaint": top_complaint[0][0] if top_complaint else None,
        })

    missing_source_fields = []
    if not campaign_sentiment:
        missing_source_fields.append("campaign/policy field is absent in current evidence rows; marketing.campaign_sentiment is intentionally empty.")
    if not any(row.get("product_name") for row in evidence):
        missing_source_fields.append("product_name is absent for current evidence rows; commercial.product_risks is intentionally empty instead of grouping by category.")

    competitor_risks = []
    if competitor_risk:
        competitor_risks.append(competitor_risk)

    decision_support = {
        "filter_options": _filter_options(evidence, enriched_alerts),
        "evidence_catalog": evidence,
        "leadership": {
            "business_kpis": {
                "critical_issues": len(critical_alerts),
                "emerging_spike": top_alert_topic,
                "competitor_risk": competitor_risk,
            },
            "structured_summary": {
                "top_issue": kpis.get("top_issue"),
                "business_impact": executive_summary,
                "likely_root_cause": root_causes[0].get("summary") if root_causes else None,
                "recommended_action": (root_causes[0].get("resolution", {}).get("recommended_actions", [{}])[0].get("action") if root_causes and isinstance(root_causes[0].get("resolution"), dict) and root_causes[0].get("resolution", {}).get("recommended_actions") else None),
            },
            "decision_panel": enriched_alerts,
        },
        "customer_service": {
            "priority_queue": priority_queue,
            "complaint_breakdown": complaint_breakdown,
            "escalation_routes": escalation_routes,
        },
        "commercial": {
            "category_benchmark": benchmark_rows,
            "product_risks": product_risks,
            "competitor_opportunity": {
                "narrative": (competitive_intel or {}).get("executive_narrative"),
                "risks": competitor_risks,
                "recommendations": (competitive_intel or {}).get("strategic_recommendations", []),
            },
        },
        "marketing": {
            "campaign_sentiment": campaign_sentiment,
            "social_listening_feed": social_feed,
            "message_recommendations": [
                {"problem": topic, "action": f"Clarify communication and FAQ for {topic}"}
                for topic, _ in negative_topics.most_common(5)
            ],
        },
        "ecommerce": {
            "channel_comparison": channel_comparison,
            "funnel_issues": [
                {"step": "Discovery", "issue_count": 0, "main_issue": None},
                {"step": "Product detail", "issue_count": len([r for r in negative_records if r.get("primary_topic") in {"sản phẩm lỗi/hết hạn", "chất lượng sản phẩm"}]), "main_issue": "Product information / quality"},
                {"step": "Checkout", "issue_count": len([r for r in negative_records if r.get("primary_topic") in {"website/app lỗi", "thanh toán"}]), "main_issue": "App or payment friction"},
                {"step": "Delivery", "issue_count": len([r for r in negative_records if r.get("primary_topic") in {"giao hàng trễ", "đóng gói"}]), "main_issue": "Fulfillment"},
                {"step": "Post-purchase", "issue_count": len([r for r in negative_records if r.get("primary_topic") in {"quy trình đổi trả", "xử lý khiếu nại"}]), "main_issue": "Returns / complaint handling"},
            ],
            "marketplace_operations": [
                {"issue": topic, "channel": source, "count": count, "recommended_action": f"Resolve {topic} on {source}"}
                for (source, topic), count in sorted(
                    Counter((r.get("source"), r.get("primary_topic")) for r in negative_records).items(),
                    key=lambda x: x[1],
                    reverse=True,
                )[:10]
            ],
        },
    }
    schema_report = {
        "missing_source_fields": missing_source_fields,
        "generated_from": ["aggregated.annotated_feedbacks", "alerting_results.alerts", "benchmarks", "root_causes", "competitive_intel", "response_suggestions"],
    }
    return decision_support, schema_report, enriched_alerts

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
    decision_support, schema_report, enriched_alerts = _decision_support(
        aggregated=aggregated,
        alerts=alerts,
        trends=trends,
        benchmarks=benchmarks,
        root_causes=root_causes,
        executive_summary=executive_summary,
        kpis=kpis,
        competitive_intel=competitive_intel,
        response_suggestions=response_suggestions,
    )
    dashboard_data = {
        "kpis": {**kpis, "open_alerts": len(enriched_alerts)},
        "alerts": enriched_alerts,
        "alert_summary": alert_summary,
        "sentiment_summary": sentiment_breakdown,
        "topic_summary": aggregated.get("summary", {}).get("by_topic", []),
        "trend_analysis": trends,
        "root_causes": root_causes,
        "benchmark": benchmarks,
        "role_views": _role_views(aggregated, trends, benchmarks, root_causes, executive_summary, kpis, alerting_results, embedding_results, competitive_intel, conversation_results, multimodal_results),
        "decision_support": decision_support,
        "schema_report": schema_report,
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
