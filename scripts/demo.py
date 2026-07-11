"""Demo Runner — Hackathon presentation script for VoC Platform.

Runs the full pipeline with a curated dataset and outputs a
presentation-ready summary showing every agent's contribution.

Usage:
    python scripts/demo.py              # Full demo with all data
    python scripts/demo.py --quick      # Quick 30-item demo
    python scripts/demo.py --scenario spike  # Spike scenario only
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import configure_stdout_utf8
from graph.insight_graph import PIPELINE_VERSION, run_insight_pipeline


SEPARATOR = "─" * 72


def print_header(title: str) -> None:
    print(f"\n{SEPARATOR}")
    print(f"  {title}")
    print(SEPARATOR)


def print_kpi(label: str, value: Any) -> None:
    print(f"  {label}: {value}")


def print_alert(alert: dict[str, Any], indent: str = "  ") -> None:
    sev = alert.get("severity", "?").upper()
    topic = alert.get("topic", "?")
    route = alert.get("route", "?")
    msg = alert.get("message", "")[:120]
    print(f"{indent}[{sev}] {topic} → {route}")
    print(f"{indent}      {msg}")


def run_demo(limit: int | None = None, quick: bool = False) -> None:
    configure_stdout_utf8()

    print_header(f"VoC Intelligence Platform v{PIPELINE_VERSION} — Demo Runner")
    print(f"  Pipeline: 16 nodes, 3 latency tiers")
    print(f"  Agents: Sentiment (aspect-based) + Topic/Intent + Conversation + Multimodal")
    print(f"           + Embedding + Aggregation + Trend (Z-score) + Root Cause")
    print(f"           + Benchmark (Welch's t-test) + Alert Engine (6 rules)")
    print(f"           + Competitive Intelligence + Response Suggester")

    # 1. Run pipeline
    print_header("1. Running Insight Pipeline")
    t0 = time.time()
    state = run_insight_pipeline(limit=limit if not quick else 30)
    elapsed = time.time() - t0
    print(f"  Completed in {elapsed:.1f}s")
    print(f"  Errors: {len(state.get('errors', []))}")
    feedback_count = len(state.get("feedbacks", []))
    print(f"  Feedbacks processed: {feedback_count}")

    # Show per-agent errors/timings for debugging
    errors = state.get("errors", [])
    if errors:
        print(f"\n  ⚠ Agent errors:")
        for e in errors:
            node = e.get("node", "?")
            msg = str(e.get("error", ""))[:200]
            print(f"    [{node}] {msg}")
    timings = state.get("timings", {})
    if timings:
        print(f"\n  ⏱ Per-agent timings:")
        for k, v in sorted(timings.items()):
            print(f"    {k}: {v:.1f}s")

    # 2. Data Quality
    quality = state.get("quality_report", {})
    if quality:
        print_header("2. Data Quality Gate")
        print_kpi("Input", quality.get("input_count", 0))
        print_kpi("Clean output", quality.get("output_count", 0))
        print_kpi("Duplicates removed", quality.get("duplicates_removed", 0))
        print_kpi("Spam flagged", quality.get("spam_flagged", 0))
        print_kpi("PII redactions", quality.get("pii_hits", 0))
        print_kpi("Latency", f"{quality.get('pipeline_latency_ms', 0):.1f}ms")

    # 3. KPIs
    syn = state.get("synthesis", {})
    dd = syn.get("dashboard_data", {})
    kpis = dd.get("kpis", {})
    exec_summary = syn.get("executive_summary", "")

    print_header("3. Key Metrics")
    print_kpi("Total feedback", kpis.get("total_feedback"))
    print_kpi("Negative sentiment", f"{kpis.get('negative_pct')}%")
    print_kpi("Top issue", kpis.get("top_issue"))
    print_kpi("Open alerts", kpis.get("open_alerts"))

    # 4. Alerts
    alert_results = state.get("alerting_results", {})
    alerts = alert_results.get("alerts", [])
    alert_summary = alert_results.get("summary", {})

    print_header("4. Alert Engine")
    print_kpi("Total alerts detected", alert_summary.get("total", len(alerts)))
    print(f"  By severity: {alert_summary.get('by_severity', {})}")
    print(f"  By route: {alert_summary.get('by_route', {})}")
    print(f"  By rule: {alert_summary.get('by_rule', {})}")
    if alerts:
        print(f"\n  Top alerts:")
        for a in alerts[:5]:
            print_alert(a)

    # 5. Competitive Intelligence
    comp = dd.get("competitive_intelligence", {})
    if comp:
        print_header("5. Competitive Intelligence")
        print(f"  Source: {comp.get('source', 'unknown')}")
        narrative = comp.get("executive_narrative", "")
        if narrative:
            print(f"  Narrative: {narrative[:300]}")
        print(f"  Category insights: {len(comp.get('category_insights', []))}")
        threats = comp.get("threats", [])
        if threats:
            print(f"  Threats detected: {len(threats)}")
            for t in threats[:3]:
                print(f"    - {t.get('threat', '')} [{t.get('severity')}]")

    # 6. Conversation Analytics
    conv = dd.get("conversation_analytics", {})
    if conv and conv.get("total_conversations", 0) > 0:
        print_header("6. Conversation Analytics")
        print_kpi("Conversations analyzed", conv.get("total_conversations"))
        print_kpi("Resolution rate", f"{conv.get('resolution_rate')}%")
        print_kpi("Escalation rate", f"{conv.get('escalation_rate')}%")
        print_kpi("Avg agent score", f"{conv.get('avg_agent_score')}/10")
        traj = conv.get("trajectory_distribution", {})
        if traj:
            print(f"  Emotion trajectories: {traj}")

    # 7. Multimodal Analysis
    multi = dd.get("multimodal_analysis", {})
    if multi and multi.get("total_images", 0) > 0:
        print_header("7. Multimodal Analysis")
        print_kpi("Images analyzed", multi.get("total_images"))
        print_kpi("Defect rate", f"{multi.get('defect_rate')}%")
        print_kpi("Expiry concerns", f"{multi.get('expiry_concern_rate')}%")
        print_kpi("Damaged packages", f"{multi.get('damaged_package_rate')}%")

    # 8. Trend Analysis
    trends = state.get("trends", [])
    if trends:
        print_header("8. Trend Detection (Statistical)")
        significant = [t for t in trends if t.get("is_significant")]
        print(f"  Significant trends: {len(significant)}/{len(trends)}")
        for t in significant[:5]:
            z = t.get("z_score", 0)
            trend_label = t.get("trend", "?")
            topic = t.get("topic", "?")
            fc = t.get("forecast_7d", {})
            print(f"  [{trend_label.upper()}] {topic} | Z={z:.1f} | count={t.get('current_count')} | forecast={fc.get('mid','?')}")

    # 9. Root Cause
    rc_list = state.get("root_causes", [])
    if rc_list:
        print_header("9. Root Cause Investigation")
        for rc in rc_list[:3]:
            topic = rc.get("topic", "?")
            causes = rc.get("root_causes", [{}])
            hyp = causes[0].get("hypothesis", "?")
            conf = causes[0].get("confidence", "low")
            impact = rc.get("impact_estimation", {})
            print(f"  [{conf.upper()}] {topic}")
            print(f"      {hyp[:200]}")
            print(f"      Affected: ~{impact.get('affected_customers_estimate', '?')} customers")
            res = rc.get("resolution", {})
            actions = res.get("recommended_actions", [])
            if actions:
                print(f"      Action: {actions[0].get('action', '')}")

    # 10. Response Suggestions
    resp = dd.get("response_suggestions", [])
    if resp:
        print_header("10. CS Response Templates")
        for r in resp[:3]:
            print(f"  [{r.get('feedback_id')}] {r.get('source', 'template')}")
            print(f"      {r.get('suggested_reply', '')[:150]}...")
            steps = len(r.get("resolution_steps", []))
            print(f"      Resolution steps: {steps}")

    # 11. Role Views summary
    rv = dd.get("role_views", {})
    print_header("11. Role-Based Views")
    for role in ["customer_service", "commercial", "marketing", "ecommerce", "leadership"]:
        view = rv.get(role, {})
        key_count = len(view)
        print(f"  {role}: {key_count} data sections")

    # 12. Executive Summary
    print_header("12. Executive Summary")
    if exec_summary:
        print(f"  {exec_summary}")
    else:
        print("  (Use VOC_USE_LLM=true for LLM-generated summary)")

    print_header("Demo Complete")
    print(f"  Pipeline: {len(state.get('errors', []))} errors")
    print(f"  Run: python scripts/demo.py --quick  (for fast test)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="VoC Platform Demo Runner")
    parser.add_argument("--limit", type=int, default=None, help="Max feedbacks")
    parser.add_argument("--quick", action="store_true", help="Quick demo (30 items)")
    args = parser.parse_args()
    run_demo(limit=args.limit, quick=args.quick)
