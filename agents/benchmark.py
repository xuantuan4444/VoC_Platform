from __future__ import annotations

import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.common import load_demo_feedbacks
from agents.sentiment import analyze_sentiments
from agents.topic_intent import analyze_topics
from agents.trend import analyze_trends


BRANDS = ["Guardian", "Hasaki", "Watsons"]
SENTIMENT_SCORE = {"positive": 4.5, "neutral": 3.2, "negative": 1.8}


# ---------------------------------------------------------------------------
# Statistical helpers
# ---------------------------------------------------------------------------

def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _variance(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    m = _mean(values)
    return sum((v - m) ** 2 for v in values) / (len(values) - 1)


def _stdev(values: list[float]) -> float:
    return math.sqrt(_variance(values)) if _variance(values) > 0 else 1.0


def _welch_t_test(
    values_a: list[float], values_b: list[float]
) -> dict[str, Any]:
    """Welch's t-test (does not assume equal variance). Returns t_statistic and p_value."""
    n_a, n_b = len(values_a), len(values_b)
    if n_a < 2 or n_b < 2:
        return {"mean_diff": round(_mean(values_a) - _mean(values_b), 2), "t_statistic": None, "p_value": None, "is_significant": False, "interpretation": "Không đủ dữ liệu để kiểm định (cần ít nhất 2 mẫu mỗi nhóm)"}

    mean_a, mean_b = _mean(values_a), _mean(values_b)
    var_a, var_b = _variance(values_a), _variance(values_b)

    # Welch's t-test
    se = math.sqrt(var_a / n_a + var_b / n_b)
    if se == 0:
        return {"mean_diff": round(mean_a - mean_b, 2), "t_statistic": 0.0, "p_value": 1.0, "is_significant": False, "interpretation": "Không có sự khác biệt giữa hai nhóm"}

    t_stat = (mean_a - mean_b) / se

    # Welch-Satterthwaite degrees of freedom
    df_num = (var_a / n_a + var_b / n_b) ** 2
    df_den = (var_a / n_a) ** 2 / (n_a - 1) + (var_b / n_b) ** 2 / (n_b - 1)
    df = df_num / df_den if df_den > 0 else 1.0

    # Approximate p-value from t-distribution (two-tailed)
    # Using Abramowitz & Stegun approximation
    x = df / (t_stat ** 2 + df)
    p_value = _betai(df / 2, 0.5, x) if df > 0 else 1.0

    is_sig = p_value < 0.05

    # Interpretation
    if not is_sig:
        interpretation = f"Khác biệt không có ý nghĩa thống kê (p={p_value:.3f})"
    elif mean_a > mean_b:
        interpretation = f"Guardian cao hơn có ý nghĩa thống kê (p={p_value:.3f})"
    else:
        interpretation = f"Guardian thấp hơn có ý nghĩa thống kê (p={p_value:.3f})"

    return {
        "mean_diff": round(mean_a - mean_b, 2),
        "t_statistic": round(t_stat, 2),
        "p_value": round(p_value, 4),
        "is_significant": is_sig,
        "interpretation": interpretation,
    }


def _betai(a: float, b: float, x: float) -> float:
    """Incomplete beta function using continued fraction representation (simplified)."""
    # This is a simplified p-value estimator — in production use scipy.stats
    if x < 0.0 or x > 1.0:
        return 1.0
    if x == 0.0 or x == 1.0:
        return x

    # Use regularized incomplete beta via continued fraction
    # For the t-distribution p-value approximation
    bt = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log(1 - x)
    )

    if x < (a + 1) / (a + b + 2):
        return bt * _betacf(a, b, x) / a

    return 1 - bt * _betacf(b, a, 1 - x) / b


def _betacf(a: float, b: float, x: float, max_iter: int = 100) -> float:
    """Continued fraction for incomplete beta."""
    qab = a + b
    qap = a + 1
    qam = a - 1
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < 1e-30:
        d = 1e-30
    d = 1.0 / d
    h = d

    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-30:
            d = 1e-30
        c = 1.0 + aa / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        h *= d * c

        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-30:
            d = 1e-30
        c = 1.0 + aa / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        del_ = d * c
        h *= del_

        if abs(del_ - 1.0) < 3e-7:
            break

    return h


def _cohens_d(values_a: list[float], values_b: list[float]) -> float:
    """Cohen's d effect size."""
    n_a, n_b = len(values_a), len(values_b)
    if n_a < 2 or n_b < 2:
        return 0.0
    pooled_var = ((n_a - 1) * _variance(values_a) + (n_b - 1) * _variance(values_b)) / (n_a + n_b - 2)
    pooled_std = math.sqrt(pooled_var) if pooled_var > 0 else 1.0
    return round((_mean(values_a) - _mean(values_b)) / pooled_std, 2)


# ---------------------------------------------------------------------------
# Core helpers
# ---------------------------------------------------------------------------


def _item_score(item: dict[str, Any]) -> float:
    try:
        rating = float(item.get("rating"))
        if 1 <= rating <= 5:
            return rating
    except (TypeError, ValueError):
        pass
    # Use annotated sentiment (already mapped from overall_sentiment by aggregation)
    return SENTIMENT_SCORE.get(item.get("sentiment"), 3.0)


def _item_sentiment_label(item: dict[str, Any]) -> str:
    """Get sentiment label from annotated item, with schema compatibility."""
    return str(item.get("sentiment") or item.get("overall_sentiment", "neutral"))


def _is_negative(item: dict[str, Any]) -> bool:
    return _item_sentiment_label(item) == "negative"


def _negative_topic_counts(items: list[dict[str, Any]]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for item in items:
        if not _is_negative(item):
            continue
        for topic in item.get("topics", []):
            counts[topic] += 1
    return counts


def _topic_advantages(
    guardian_items: list[dict[str, Any]],
    competitor_items: list[dict[str, Any]],
) -> tuple[list[str], list[str]]:
    guardian_negative = _negative_topic_counts(guardian_items)
    competitor_negative = _negative_topic_counts(competitor_items)

    weaker = [
        topic
        for topic, count in guardian_negative.most_common()
        if count > competitor_negative.get(topic, 0)
    ][:3]
    stronger = [
        topic
        for topic, count in competitor_negative.most_common()
        if count > guardian_negative.get(topic, 0)
    ][:3]
    return weaker, stronger


def _topic_drilldown(
    guardian_items: list[dict[str, Any]],
    competitor_items: list[dict[str, Any]],
    trends: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Per-topic comparison with metric gaps and trend direction."""
    all_topics = set()
    guardian_topic_items: dict[str, list[dict[str, Any]]] = defaultdict(list)
    competitor_topic_items: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for item in guardian_items:
        for topic in item.get("topics", []):
            all_topics.add(topic)
            guardian_topic_items[topic].append(item)

    for item in competitor_items:
        for topic in item.get("topics", []):
            all_topics.add(topic)
            competitor_topic_items[topic].append(item)

    # Trend lookup
    trend_map: dict[str, dict[str, Any]] = {}
    for t in trends:
        if t.get("brand") == "Guardian":
            trend_map[t.get("topic", "")] = t

    drilldown = []
    for topic in sorted(all_topics):
        g_items = guardian_topic_items.get(topic, [])
        c_items = competitor_topic_items.get(topic, [])

        g_total = len(g_items)
        c_total = len(c_items)

        g_neg_pct = round(
            (sum(1 for i in g_items if _is_negative(i)) / g_total) * 100, 1
        ) if g_total else 0.0
        c_neg_pct = round(
            (sum(1 for i in c_items if _is_negative(i)) / c_total) * 100, 1
        ) if c_total else 0.0

        gap = round(g_neg_pct - c_neg_pct, 1)

        trend_info = trend_map.get(topic, {})
        guardian_trend = trend_info.get("trend", "stable")

        drilldown.append({
            "topic": topic,
            "guardian_negative_pct": g_neg_pct,
            "competitor_negative_pct": c_neg_pct,
            "guardian_sample": g_total,
            "competitor_sample": c_total,
            "gap": gap,  # positive = Guardian worse
            "guardian_trend": guardian_trend,
        })

    drilldown.sort(key=lambda d: -abs(d["gap"]))
    return drilldown


def _trend_comparison(
    guardian_items: list[dict[str, Any]],
    competitor_items: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Compare trend directions between Guardian and competitors."""
    def _trend_direction(items: list[dict[str, Any]]) -> dict[str, Any]:
        if not items:
            return {"direction": "stable", "rate": 0, "unit": "score/month"}
        # Compute average sentiment score
        scores = [_item_score(item) for item in items]
        if len(scores) < 2:
            return {"direction": "stable", "rate": 0, "unit": "score/month", "mean_score": round(_mean(scores), 2)}
        # Simple linear trend: second half vs first half
        mid = len(scores) // 2
        first_half = _mean(scores[:mid])
        second_half = _mean(scores[mid:])
        diff = second_half - first_half
        if diff > 0.1:
            direction = "improving"
        elif diff < -0.1:
            direction = "declining"
        else:
            direction = "stable"
        return {
            "direction": direction,
            "rate": round(diff, 2),
            "unit": "score/month",
            "mean_score": round(_mean(scores), 2),
        }

    return {
        "guardian": _trend_direction(guardian_items),
        "hasaki": _trend_direction([i for i in competitor_items if i.get("brand") == "Hasaki"]),
        "watsons": _trend_direction([i for i in competitor_items if i.get("brand") == "Watsons"]),
    }


def analyze_benchmarks(
    aggregated: dict[str, Any],
    trends: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Statistical benchmark analysis with topic drilldown and trend comparison.

    Parameters
    ----------
    aggregated : dict
        Output from aggregation.aggregate_feedback()
    trends : list[dict] | None
        Output from trend.analyze_trends()

    Returns
    -------
    list[dict]
        Benchmark results per product category with:
        - scores: per-brand mean sentiment scores with std and n
        - significance: Welch's t-test pairwise comparison
        - topic_drilldown: per-topic negative % gap
        - trend_comparison: per-brand trend direction
        - share_of_voice: review counts per brand
    """
    annotated = aggregated.get("annotated_feedbacks", [])
    by_category_brand: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in annotated:
        brand = item.get("brand", "Guardian")
        if brand not in BRANDS:
            continue
        category = item.get("product_category", "unknown")
        by_category_brand[(category, brand)].append(item)

    categories = sorted({category for category, _ in by_category_brand.keys()})
    trends = trends or []
    results: list[dict[str, Any]] = []

    trend_lookup: dict[tuple[str, str], dict[str, Any]] = {}
    for trend in trends:
        trend_lookup[(trend.get("brand"), trend.get("topic"))] = trend

    for category in categories:
        # Collect scores per brand
        brand_scores: dict[str, list[float]] = {}
        brand_data: dict[str, dict[str, Any]] = {}
        for brand in BRANDS:
            items = by_category_brand.get((category, brand), [])
            scores_list = [_item_score(item) for item in items]
            brand_scores[brand] = scores_list
            brand_data[brand.lower()] = {
                "mean": round(_mean(scores_list), 2) if scores_list else None,
                "std": round(_stdev(scores_list), 2) if len(scores_list) >= 2 else None,
                "n": len(items),
            }

        # Pairwise significance tests (Guardian vs each competitor)
        significance: dict[str, Any] = {}
        for comp in ["Hasaki", "Watsons"]:
            key = f"guardian_vs_{comp.lower()}"
            sig = _welch_t_test(brand_scores.get("Guardian", []), brand_scores.get(comp, []))
            sig["effect_size_cohens_d"] = _cohens_d(
                brand_scores.get("Guardian", []), brand_scores.get(comp, [])
            )
            significance[key] = sig

        # Topic drilldown
        guardian_items = by_category_brand.get((category, "Guardian"), [])
        competitor_items = []
        for brand in ["Hasaki", "Watsons"]:
            competitor_items.extend(by_category_brand.get((category, brand), []))

        drilldown = _topic_drilldown(guardian_items, competitor_items, trends)
        weaker, stronger = _topic_advantages(guardian_items, competitor_items)

        # Merge trend info
        guardian_rising = [
            topic
            for (brand, topic), trend in trend_lookup.items()
            if brand == "Guardian" and trend.get("trend") in ("rising", "spike")
        ]
        weaker = list(dict.fromkeys(weaker + guardian_rising[:2]))[:4]

        # Trend comparison
        trend_comp = _trend_comparison(guardian_items, competitor_items)

        # Share of voice
        share_of_voice: dict[str, int] = {}
        for brand in BRANDS:
            share_of_voice[brand.lower()] = len(by_category_brand.get((category, brand), []))

        # Evidence IDs
        evidence_ids: list[str] = []
        for brand in ["Guardian", "Hasaki", "Watsons"]:
            items = by_category_brand.get((category, brand), [])
            evidence_ids.extend(str(item.get("feedback_id")) for item in items[:4])

        results.append({
            "category": category,
            "scores": brand_data,
            "significance": significance,
            "topic_drilldown": drilldown,
            "guardian_weaker_at": weaker,
            "guardian_stronger_at": stronger,
            "share_of_voice": share_of_voice,
            "trend_comparison": trend_comp,
            "sample_size": {b: brand_data[b]["n"] for b in brand_data},
            "evidence_ids": evidence_ids[:12],
            # Backward-compat flat keys
            "guardian_score": brand_data["guardian"]["mean"],
            "hasaki_score": brand_data["hasaki"]["mean"],
            "watsons_score": brand_data["watsons"]["mean"],
        })

    results.sort(key=lambda item: (item["guardian_score"] is None, item["category"]))
    return results


if __name__ == "__main__":
    feedbacks = load_demo_feedbacks()
    sentiments = analyze_sentiments(feedbacks)
    topics = analyze_topics(feedbacks, sentiments)
    aggregated = aggregate_feedback(feedbacks, sentiments, topics)
    trends = analyze_trends(aggregated)
    print(json.dumps(analyze_benchmarks(aggregated, trends), ensure_ascii=False, indent=2))
