from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.common import DATA_DIR, DeepSeekClient, load_demo_feedbacks, load_json, parse_timestamp
from agents.sentiment import analyze_sentiments
from agents.topic_intent import analyze_topics
from agents.trend import analyze_trends

# ---------------------------------------------------------------------------
# Known operational events (shared with trend.py, centralized here in production)
# ---------------------------------------------------------------------------

# Known operational events — loaded from shared data file
def _load_known_events() -> list[dict[str, Any]]:
    raw_events = load_json(DATA_DIR / "operational_events.json", [])
    for evt in raw_events:
        try:
            evt["date"] = date.fromisoformat(evt["date"])
        except (ValueError, KeyError):
            evt["date"] = date.today()
    return raw_events


_KNOWN_EVENTS: list[dict[str, Any]] = _load_known_events()

# Historical precedent cases for pattern matching
_HISTORICAL_CASES: dict[str, dict[str, Any]] = {
    "giao hàng trễ": {
        "case": "Tháng 3/2026: đổi đối tác Express → SPX gây spike giao hàng trễ tương tự",
        "recovery_time": "Hồi phục sau 7 ngày khi tăng capacity sorting",
        "actions_taken": "Tăng ca sorting cuối tuần, kích hoạt backup fulfillment, gửi voucher xin lỗi",
    },
    "website/app lỗi": {
        "case": "Tháng 5/2026: bug crash app sau release v3.0, spike khiếu nại trong 3 ngày",
        "recovery_time": "Hotfix trong 24h, hồi phục hoàn toàn sau 3 ngày",
        "actions_taken": "Rollback version, hotfix crash, thông báo người dùng cập nhật",
    },
}


def _feedback_by_id(annotated: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(item.get("feedback_id")): item for item in annotated}


def _confidence_score(
    evidence_count: int,
    z_score: float,
    followup_count: int,
    source_count: int,
    temporal_score: float,
) -> str:
    """Multi-factor confidence scoring."""
    score = 0
    if evidence_count >= 15:
        score += 3
    elif evidence_count >= 8:
        score += 2
    elif evidence_count >= 3:
        score += 1

    if abs(z_score) > 6:
        score += 3
    elif abs(z_score) > 4:
        score += 2
    elif abs(z_score) > 3:
        score += 1

    if followup_count > 5:
        score += 2
    elif followup_count > 0:
        score += 1

    if source_count >= 3:
        score += 2
    elif source_count >= 2:
        score += 1

    if temporal_score > 0.8:
        score += 2
    elif temporal_score > 0.5:
        score += 1

    if score >= 9:
        return "high"
    if score >= 5:
        return "medium"
    return "low"


def _temporal_correlation(
    topic: str, items: list[dict[str, Any]], spike_date: date
) -> list[dict[str, Any]]:
    """Compute temporal correlation between operational events and topic spike."""
    correlations = []
    for event in _KNOWN_EVENTS:
        if topic not in event.get("affected_topics", []):
            continue
        event_date = event["date"]
        lag_hours = (spike_date - event_date).days * 24
        if lag_hours < 0 or lag_hours > 14 * 24:
            continue

        # Count items mentioning event-related terms in the spike window
        event_terms = event.get("description", "").lower().split()
        mention_count = 0
        for item in items:
            text = (item.get("text", "") or "").lower()
            if any(term in text for term in event_terms if len(term) > 3):
                mention_count += 1

        correlation_score = 0.0
        if lag_hours <= 48:
            correlation_score = 0.90  # Within 2 days
        elif lag_hours <= 96:
            correlation_score = 0.70  # Within 4 days
        elif lag_hours <= 168:
            correlation_score = 0.50  # Within 7 days
        else:
            correlation_score = 0.30

        # Boost if items mention event terms
        if mention_count >= 3:
            correlation_score = min(1.0, correlation_score + 0.15)

        correlations.append({
            "event": event["event"],
            "event_date": event["date"].isoformat(),
            "lag_hours": lag_hours,
            "correlation_score": round(correlation_score, 2),
            "mention_count": mention_count,
        })

    return sorted(correlations, key=lambda c: c["correlation_score"], reverse=True)


_VIETNAMESE_STOPWORDS: set[str] = {
    "bị", "được", "cho", "nhưng", "không", "có", "và", "của", "là",
    "tôi", "mình", "rất", "quá", "một", "này", "đó", "thì", "đã",
    "sẽ", "đang", "nên", "chỉ", "còn", "vì", "tại", "vào", "ra",
    "lên", "đi", "về", "ở", "với", "từ", "đến",
}


def _extract_top_keywords(text: str, n: int = 5) -> list[str]:
    """Extract top-N keywords from text after filtering stopwords and short tokens."""
    from collections import Counter

    tokens = [w.strip().lower() for w in text.split() if len(w.strip()) >= 3]
    tokens = [t for t in tokens if t not in _VIETNAMESE_STOPWORDS]
    return [word for word, _ in Counter(tokens).most_common(n)]


def _keyword_convergence(items: list[dict[str, Any]], topic: str) -> list[str]:
    """Find converging keywords across items that suggest root cause."""
    all_text = " ".join(item.get("text", "").lower() for item in items)
    convergence_signals = {
        "giao hàng trễ": ["đối tác mới", "ghn", "chậm hơn trước", "thay đổi đơn vị", "không như xưa"],
        "website/app lỗi": ["crash", "không vào được", "đơ", "thanh toán lỗi", "sập", "update"],
        "sản phẩm lỗi/hết hạn": ["hết hạn", "date", "mốc", "hỏng", "lô", "đợt"],
        "đóng gói": ["rách", "móp", "bể", "không kỹ", "hộp"],
        "thái độ nhân viên": ["cọc", "khó chịu", "không hỗ trợ", "bơ"],
        "quy trình đổi trả": ["không cho đổi", "từ chối", "chậm", "phức tạp"],
        "chương trình khuyến mãi": ["sale", "giảm giá", "mã giảm", "không áp dụng", "điều kiện"],
        "giá cả": ["đắt", "mắc", "tăng giá", "chênh lệch", "so với"],
        "chất lượng sản phẩm": ["kém", "dở", "hư", "không như quảng cáo", "fake"],
        "dịch vụ khách hàng": ["không trả lời", "chậm", "tổng đài", "email"],
        "đa dạng sản phẩm": ["không có", "hết hàng", "thiếu", "ít lựa chọn"],
    }
    if topic in convergence_signals:
        return [kw for kw in convergence_signals[topic] if kw in all_text]
    # Dynamic fallback: extract top keywords for unknown topics
    return _extract_top_keywords(all_text, n=5)


def _build_causal_chain(
    topic: str, correlations: list[dict[str, Any]], items: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Build causal chain linking trigger events to observed effects."""
    chain: list[dict[str, Any]] = []
    step = 1

    # Step 1: Trigger event
    if correlations:
        top_corr = correlations[0]
        chain.append({
            "step": step,
            "type": "trigger",
            "event": top_corr["event"],
            "description": f"Sự kiện xảy ra {top_corr['lag_hours']} giờ trước spike",
        })
        step += 1

    # Step 2: Intermediate effect (system/process impact)
    intermediate_effects = {
        "giao hàng trễ": "Tồn đọng đơn hàng tại kho sorting, SLA giao hàng giảm",
        "website/app lỗi": "Tỷ lệ lỗi tăng, gián đoạn trải nghiệm người dùng",
        "sản phẩm lỗi/hết hạn": "Lô hàng kém chất lượng đến tay khách hàng",
        "đóng gói": "Quy trình đóng gói không đảm bảo, hàng hư hỏng trong vận chuyển",
        "thái độ nhân viên": "Chất lượng dịch vụ giảm tại điểm tiếp xúc khách hàng",
        "quy trình đổi trả": "Chính sách mới gây khó khăn cho khách hàng",
    }
    chain.append({
        "step": step,
        "type": "intermediate",
        "event": intermediate_effects.get(topic, "Ảnh hưởng đến trải nghiệm khách hàng"),
        "description": "Tác động trung gian từ sự kiện khởi phát",
    })
    step += 1

    # Step 3: Customer-facing effect
    chain.append({
        "step": step,
        "type": "customer_effect",
        "event": f"Khách hàng phàn nàn về {topic} trên đa kênh",
        "description": f"{len(items)} phản ánh ghi nhận trong cửa sổ hiện tại",
    })

    return chain


def _recommend_actions(
    topic: str, correlations: list[dict[str, Any]], items: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Generate recommended actions with estimated impact."""
    recommendations: list[dict[str, Any]] = []

    action_map: dict[str, list[dict[str, Any]]] = {
        "giao hàng trễ": [
            {"action": "Liên hệ GHN tăng capacity sorting cuối tuần", "estimated_impact": "high", "timeline": "24-48h"},
            {"action": "Gửi thông báo chủ động đến KH bị ảnh hưởng kèm voucher xin lỗi", "estimated_impact": "medium", "timeline": "Ngay lập tức"},
            {"action": "Kích hoạt backup fulfillment cho đơn hàng ưu tiên", "estimated_impact": "high", "timeline": "Ngay lập tức"},
        ],
        "website/app lỗi": [
            {"action": "Rollback hoặc hotfix phiên bản gây lỗi", "estimated_impact": "high", "timeline": "4-8h"},
            {"action": "Gửi push notification thông báo người dùng cập nhật bản vá", "estimated_impact": "medium", "timeline": "Sau khi có hotfix"},
        ],
        "sản phẩm lỗi/hết hạn": [
            {"action": "Kiểm tra và thu hồi lô hàng nghi ngờ", "estimated_impact": "high", "timeline": "Ngay lập tức"},
            {"action": "Tăng cường kiểm tra hạn dùng tại kho trước khi xuất", "estimated_impact": "medium", "timeline": "1-2 ngày"},
        ],
        "đóng gói": [
            {"action": "Rà soát quy trình đóng gói, bổ sung lớp bảo vệ", "estimated_impact": "high", "timeline": "1-2 ngày"},
        ],
        "thái độ nhân viên": [
            {"action": "Tổ chức training khẩn về kỹ năng xử lý tình huống", "estimated_impact": "medium", "timeline": "1 tuần"},
            {"action": "Review và điều chỉnh KPI dịch vụ khách hàng", "estimated_impact": "medium", "timeline": "2 tuần"},
        ],
        "quy trình đổi trả": [
            {"action": "Xem xét điều chỉnh thời gian đổi trả hoặc bổ sung hướng dẫn rõ ràng", "estimated_impact": "high", "timeline": "Ngay lập tức"},
        ],
    }

    recommendations = action_map.get(topic, [
        {"action": "Điều tra thêm nguyên nhân và đề xuất hành động cụ thể", "estimated_impact": "medium", "timeline": "1-2 ngày"},
    ])

    return recommendations


def _estimate_impact(
    items: list[dict[str, Any]], trend: dict[str, Any]
) -> dict[str, Any]:
    """Estimate business impact of the issue."""
    n = len(items)
    # Count urgency signals
    urgency_count = sum(
        1 for item in items
        if item.get("urgency") and item["urgency"].get("is_urgent")
    )
    # Count competitor mentions
    competitor_count = sum(
        1 for item in items
        if "hasaki" in (item.get("text", "") or "").lower()
        or "watsons" in (item.get("text", "") or "").lower()
    )
    # Estimate affected customers (assume each item = 1 customer unless dedup)
    affected_estimate = n
    # Simple churn risk: urgent + competitor mentions → higher risk
    churn_estimate = max(1, int(urgency_count * 0.4 + competitor_count * 0.6))

    return {
        "affected_customers_estimate": affected_estimate,
        "potential_churn_estimate": churn_estimate,
        "urgency_signal_count": urgency_count,
        "competitor_mention_count": competitor_count,
        "escalation_risk": "high" if churn_estimate > 5 else "medium" if churn_estimate > 2 else "low",
    }


def _heuristic_hypothesis(
    topic: str, items: list[dict[str, Any]], source_counts: Counter[str],
    correlations: list[dict[str, Any]],
) -> str:
    """Generate heuristic root cause hypothesis enriched with correlation data."""
    text = " ".join(item.get("text", "").lower() for item in items)
    top_sources = ", ".join(source for source, _ in source_counts.most_common(3))

    # If we have strong temporal correlation, use it
    if correlations and correlations[0]["correlation_score"] > 0.7:
        top_event = correlations[0]
        return (
            f"Khả năng cao spike liên quan đến sự kiện '{top_event['event']}' "
            f"(độ trễ {top_event['lag_hours']}h, correlation {top_event['correlation_score']}). "
            f"Phản ánh tăng đồng thời trên {top_sources}."
        )

    # Topic-specific heuristics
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
    use_llm: bool = True,
    cross_source_groups: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Analyze root causes with causal chains, temporal correlation, and resolution.

    Parameters
    ----------
    aggregated : dict
        Output from aggregation.aggregate_feedback()
    trends : list[dict]
        Output from trend.analyze_trends()
    use_llm : bool
        Enable LLM-based hypothesis generation.

    Returns
    -------
    list[dict]
        Root cause analysis per candidate topic with:
        - root_causes: [{hypothesis, confidence, evidence}]
        - causal_chain: [{step, type, event, description}]
        - resolution: {actions, expected_recovery, historical_precedent}
        - impact_estimation: {affected_customers, churn_risk}
    """
    annotated = aggregated.get("annotated_feedbacks", [])
    indexed = _feedback_by_id(annotated)
    client = DeepSeekClient(model="deepseek-v4-pro")

    # Select candidates: Guardian topics with significant or rising trends
    candidates = [
        trend
        for trend in trends
        if trend.get("brand") == "Guardian"
        and (
            trend.get("is_significant")
            or trend.get("trend") in ("spike", "rising", "seasonal_spike")
            or abs(float(trend.get("z_score", 0))) > 3
        )
        and trend.get("current_count", 0) > 0
    ]

    results: list[dict[str, Any]] = []
    for trend in candidates:
        evidence_ids = [str(v) for v in trend.get("evidence_ids", [])]
        items = [indexed[eid] for eid in evidence_ids if eid in indexed]
        if not items:
            continue

        topic = str(trend.get("topic"))
        source_counts = Counter(item.get("source", "unknown") for item in items)
        category_counts = Counter(item.get("product_category", "unknown") for item in items)

        # Count followups (tickets that are follow-ups to previous issues)
        followup_count = sum(1 for item in items if item.get("is_followup_of"))
        sample_quotes = [item.get("text", "")[:300] for item in items[:8] if item.get("text")]

        # Estimate spike date from evidence
        spike_date = date.today()
        for item in items:
            ts = parse_timestamp(item.get("timestamp"))
            if ts:
                spike_date = ts.date()
                break

        # --- Temporal correlation ---
        correlations = _temporal_correlation(topic, items, spike_date)

        # --- Keyword convergence ---
        convergence_keywords = _keyword_convergence(items, topic)

        # --- Multi-source confirmation ---
        sources_affected = list(source_counts.keys())

        # --- Cross-source entity resolution integration ---
        cross_source_evidence: list[dict[str, Any]] = []
        cross_source_feedback_ids: set[str] = set()
        if cross_source_groups:
            for group in cross_source_groups:
                linked_ids = set(group.get("linked_feedback_ids", []))
                # Check if any items from this trend appear in cross-source groups
                overlap = linked_ids & set(evidence_ids)
                if overlap and len(group.get("sources_linked", [])) >= 2:
                    cross_source_evidence.append({
                        "linked_ids": list(overlap)[:5],
                        "sources": group.get("sources_linked", []),
                        "confidence": group.get("confidence", 0.5),
                    })
                    cross_source_feedback_ids.update(overlap)

        cross_source_count = len(cross_source_evidence)
        multisource_consistency = min(1.0, (len(sources_affected) + cross_source_count * 0.5) / 4)

        # --- LLM hypothesis ---
        hypothesis = None
        confidence_reasoning = None
        suggested_investigation = None
        if use_llm:
            llm_result = client.complete_json(
                "Bạn là Root Cause Agent cho nền tảng VoC. Phân tích nguyên nhân gốc bằng tiếng Việt. "
                "Trả JSON với keys: hypothesis, confidence_reasoning, suggested_investigation.",
                json.dumps(
                    {
                        "topic": topic,
                        "trend": {k: v for k, v in trend.items() if k != "evidence_ids"},
                        "source_counts": dict(source_counts),
                        "category_counts": dict(category_counts),
                        "followup_count": followup_count,
                        "correlations": correlations,
                        "convergence_keywords": convergence_keywords,
                        "sample_quotes": sample_quotes,
                    },
                    ensure_ascii=False,
                ),
            )
            if llm_result:
                hypothesis = llm_result.get("hypothesis") or llm_result.get("root_cause_hypothesis")
                confidence_reasoning = llm_result.get("confidence_reasoning")
                suggested_investigation = llm_result.get("suggested_investigation")

        if not hypothesis:
            hypothesis = _heuristic_hypothesis(topic, items, source_counts, correlations)
            confidence_reasoning = (
                f"Hypothesis generated heuristically (LLM unavailable or returned empty). "
                f"Based on {len(items)} evidence items across {len(source_counts)} sources."
            )

        # --- Causal chain ---
        causal_chain = _build_causal_chain(topic, correlations, items)

        # --- Resolution recommendations ---
        actions = _recommend_actions(topic, correlations, items)

        # --- Historical precedent ---
        historical = _HISTORICAL_CASES.get(topic)
        expected_recovery = historical["recovery_time"] if historical else "Cần theo dõi thêm"

        # --- Impact estimation ---
        impact = _estimate_impact(items, trend)

        # --- Confidence ---
        confidence = _confidence_score(
            evidence_count=len(items) + cross_source_count * 2,
            z_score=float(trend.get("z_score", 0)),
            followup_count=followup_count,
            source_count=len(sources_affected) + cross_source_count,
            temporal_score=correlations[0]["correlation_score"] if correlations else 0.0,
        )

        result = {
            "topic": topic,
            "root_causes": [
                {
                    "hypothesis": hypothesis,
                    "confidence": confidence,
                    "evidence": {
                        "temporal_correlation": correlations[:3],
                        "multisource_confirmation": {
                            "sources_affected": sources_affected,
                            "consistency_score": round(multisource_consistency, 2),
                        },
                        "cross_source_entity_links": cross_source_evidence[:5],
                        "followup_pattern": {
                            "followup_count": followup_count,
                            "indicates_unresolved": followup_count > 2,
                        },
                        "keyword_convergence": convergence_keywords,
                        "sample_quotes": sample_quotes[:5],
                    },
                }
            ],
            "causal_chain": causal_chain,
            "resolution": {
                "recommended_actions": actions,
                "expected_recovery_time": expected_recovery,
                "similar_historical_case": historical["case"] if historical else None,
            },
            "impact_estimation": impact,
            "supporting_evidence_ids": evidence_ids[:12],
            "source_distribution": dict(source_counts.most_common()),
            "category_distribution": dict(category_counts.most_common()),
            # Backward-compat keys
            "root_cause_hypothesis": hypothesis,
            "confidence": confidence,
            "followup_count": followup_count,
            # LLM reasoning — preserved for dashboard / audit trail
            "confidence_reasoning": confidence_reasoning,
            "suggested_investigation": suggested_investigation,
        }

        results.append(result)

    # Sort: higher affected customers first, then by confidence
    results.sort(
        key=lambda r: (
            -r["impact_estimation"]["affected_customers_estimate"],
            r["root_causes"][0]["confidence"] != "high",
        )
    )
    return results


if __name__ == "__main__":
    feedbacks = load_demo_feedbacks()
    sentiments = analyze_sentiments(feedbacks)
    topics = analyze_topics(feedbacks, sentiments)
    aggregated = aggregate_feedback(feedbacks, sentiments, topics)
    trends = analyze_trends(aggregated)
    print(json.dumps(analyze_root_causes(aggregated, trends)[:5], ensure_ascii=False, indent=2))
