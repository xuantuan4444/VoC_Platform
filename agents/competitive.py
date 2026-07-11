"""Competitive Intelligence Agent — LLM-powered qualitative benchmarking.

Layers on top of the statistical benchmark agent (agents/benchmark.py) to
produce business-language insights, strategic recommendations, and
executive-ready competitive narratives.

Responsibility:
  - Qualitative per-category comparison (LLM)
  - Strategic recommendations with evidence
  - Market positioning narrative
  - Share of voice + trend direction synthesis
  - Competitor threat detection

Not responsible for:
  - Raw statistical computation (benchmark.py handles Welch's t-test, Cohen's d)
  - Sentiment/topic classification (done upstream)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import DeepSeekClient


COMPETITIVE_LLM_SYSTEM_PROMPT = """\
Bạn là Competitive Intelligence Analyst cho Guardian (chuỗi bán lẻ dược mỹ phẩm).
Nhiệm vụ: Phân tích so sánh Guardian với đối thủ Hasaki và Watsons.

QUY TẮC QUAN TRỌNG:
1. Phân tích dựa TRÊN DỮ LIỆU — không suy đoán không có evidence.
2. Mỗi insight PHẢI kèm evidence cụ thể (trích dẫn số liệu từ input).
3. Không để Guardian toàn thắng hoặc toàn thua — phải khách quan.
4. So sánh TREND DIRECTION, không chỉ snapshot: "Hasaki đang cải thiện còn Guardian đi ngang"
   có giá trị hơn "Guardian 3.2 vs Hasaki 3.8".
5. Output bằng tiếng Việt, ngôn ngữ business, tránh thuật ngữ kỹ thuật.

Trả JSON với các key:
- category_insights: [{category, guardian_position, competitor_comparison, key_strength,
   key_weakness, evidence_summary}]
- strategic_recommendations: [{action, rationale, expected_impact, urgency}]
- executive_narrative: "Đoạn 3-4 câu tổng quan vị thế cạnh tranh"
- threats: [{threat, competitor, severity, evidence}]
"""


def _build_llm_input(benchmarks: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a compact summary of benchmark data for the LLM prompt."""
    summary = []
    for bench in benchmarks[:8]:  # Limit to top 8 categories
        sig = bench.get("significance", {})
        drill = bench.get("topic_drilldown", [])[:6]
        trend = bench.get("trend_comparison", {})
        share = bench.get("share_of_voice", {})

        summary.append({
            "category": bench.get("category"),
            "scores": bench.get("scores", {}),
            "sample_sizes": bench.get("sample_size", {}),
            "significant_differences": [
                {
                    "comparison": k,
                    "p_value": v.get("p_value"),
                    "effect_size": v.get("effect_size_cohens_d"),
                    "interpretation": v.get("interpretation"),
                }
                for k, v in sig.items()
                if v.get("is_significant")
            ],
            "top_issue_gaps": [
                {
                    "topic": d.get("topic"),
                    "guardian_neg_pct": d.get("guardian_negative_pct"),
                    "competitor_neg_pct": d.get("competitor_negative_pct"),
                    "gap": d.get("gap"),
                    "guardian_trend": d.get("guardian_trend"),
                }
                for d in drill
                if abs(d.get("gap", 0)) > 5
            ][:5],
            "trend_directions": {
                k: v.get("direction") for k, v in trend.items()
            },
            "share_of_voice": share,
            "guardian_weaker_at": bench.get("guardian_weaker_at", []),
            "guardian_stronger_at": bench.get("guardian_stronger_at", []),
        })

    return {"categories": summary, "brands_compared": ["Guardian", "Hasaki", "Watsons"]}


def analyze_competitive_intelligence(
    benchmarks: list[dict[str, Any]],
    use_llm: bool = True,
) -> dict[str, Any]:
    """Generate qualitative competitive intelligence from statistical benchmarks.

    Parameters
    ----------
    benchmarks : list[dict]
        Output from benchmark.analyze_benchmarks()
    use_llm : bool
        Enable LLM-powered qualitative analysis.

    Returns
    -------
    dict with:
        category_insights, strategic_recommendations, executive_narrative, threats
    """
    if not benchmarks:
        return _empty_result()

    client = DeepSeekClient(model="deepseek-v4-flash")

    if use_llm:
        llm_input = _build_llm_input(benchmarks)
        llm_result = client.complete_json(
            COMPETITIVE_LLM_SYSTEM_PROMPT,
            json.dumps(llm_input, ensure_ascii=False),
            timeout_sec=45,
        )
        if llm_result:
            return {
                "category_insights": llm_result.get("category_insights", []),
                "strategic_recommendations": llm_result.get("strategic_recommendations", []),
                "executive_narrative": str(llm_result.get("executive_narrative", "")),
                "threats": llm_result.get("threats", []),
                "source": "llm",
            }

    # Fallback: heuristic competitive summary
    return _heuristic_competitive_summary(benchmarks)


def _heuristic_competitive_summary(benchmarks: list[dict[str, Any]]) -> dict[str, Any]:
    """Generate competitive intelligence heuristically when LLM unavailable."""
    category_insights = []
    all_weaker = []
    all_stronger = []

    for bench in benchmarks:
        category = bench.get("category", "unknown")
        scores = bench.get("scores", {})
        g_score = scores.get("guardian", {}).get("mean")
        h_score = scores.get("hasaki", {}).get("mean")
        w_score = scores.get("watsons", {}).get("mean")
        weaker = bench.get("guardian_weaker_at", [])
        stronger = bench.get("guardian_stronger_at", [])
        trend = bench.get("trend_comparison", {})
        g_trend = trend.get("guardian", {}).get("direction", "stable")

        all_weaker.extend(weaker)
        all_stronger.extend(stronger)

        # Determine position
        competitor_scores = [s for s in [h_score, w_score] if s is not None]
        if g_score is None:
            position = "Không đủ dữ liệu"
        elif not competitor_scores:
            position = "Chưa có dữ liệu đối thủ"
        elif g_score >= max(competitor_scores):
            position = "Dẫn đầu"
        elif g_score <= min(competitor_scores):
            position = "Cần cải thiện"
        else:
            position = "Ở giữa"

        category_insights.append({
            "category": category,
            "guardian_position": position,
            "competitor_comparison": (
                f"Guardian {g_score} điểm"
                + (f", Hasaki {h_score}" if h_score else "")
                + (f", Watsons {w_score}" if w_score else "")
                + (f", xu hướng {g_trend}" if g_trend != "stable" else "")
            ),
            "key_strength": stronger[0] if stronger else "Chưa xác định",
            "key_weakness": weaker[0] if weaker else "Chưa xác định",
            "evidence_summary": "",
        })

    # Recommendations
    recommendations = []
    if all_weaker:
        top_weakness = max(set(all_weaker), key=all_weaker.count)
        recommendations.append({
            "action": f"Cải thiện {top_weakness} — điểm yếu xuất hiện ở nhiều danh mục",
            "rationale": f"{top_weakness} là vấn đề phổ biến nhất khi so với đối thủ",
            "expected_impact": "Cao — ảnh hưởng đa danh mục",
            "urgency": "high",
        })

    # Threats
    threats = []
    for bench in benchmarks:
        sig = bench.get("significance", {})
        for comp_key, comp_data in sig.items():
            if comp_data.get("is_significant") and comp_data.get("mean_diff", 0) < 0:
                threats.append({
                    "threat": f"Guardian thấp hơn có ý nghĩa thống kê ở {bench.get('category')}",
                    "competitor": comp_key.replace("guardian_vs_", ""),
                    "severity": "high" if abs(comp_data.get("mean_diff", 0)) > 0.5 else "medium",
                    "evidence": comp_data.get("interpretation", ""),
                })

    # Executive narrative
    total_cats = len(benchmarks)
    leading = sum(1 for c in category_insights if c["guardian_position"] == "Dẫn đầu")
    trailing = sum(1 for c in category_insights if c["guardian_position"] == "Cần cải thiện")
    narrative = (
        f"Guardian dẫn đầu ở {leading}/{total_cats} danh mục, "
        f"cần cải thiện ở {trailing}/{total_cats} danh mục. "
        + (f"Điểm yếu chính: {', '.join(all_weaker[:3])}. " if all_weaker else "")
        + (f"Điểm mạnh: {', '.join(all_stronger[:3])}." if all_stronger else "")
    )

    return {
        "category_insights": category_insights,
        "strategic_recommendations": recommendations,
        "executive_narrative": narrative,
        "threats": threats,
        "source": "heuristic",
    }


def _empty_result() -> dict[str, Any]:
    return {
        "category_insights": [],
        "strategic_recommendations": [],
        "executive_narrative": "Chưa có dữ liệu benchmark.",
        "threats": [],
        "source": "empty",
    }


# ---------------------------------------------------------------------------
# CLI demo
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from agents.aggregation import aggregate_feedback
    from agents.benchmark import analyze_benchmarks
    from agents.common import configure_stdout_utf8, load_demo_feedbacks
    from agents.sentiment import analyze_sentiments
    from agents.topic_intent import analyze_topics
    from agents.trend import analyze_trends

    configure_stdout_utf8()
    feedbacks = load_demo_feedbacks()
    sentiments = analyze_sentiments(feedbacks)
    topics = analyze_topics(feedbacks, sentiments)
    aggregated = aggregate_feedback(feedbacks, sentiments, topics)
    trends = analyze_trends(aggregated)
    benchmarks = analyze_benchmarks(aggregated, trends)

    ci = analyze_competitive_intelligence(benchmarks)
    print(json.dumps(ci, ensure_ascii=False, indent=2)[:3000])
