from __future__ import annotations

from typing import Any


DEFAULT_ALERT_POLICY = {
    "minimum_current_count": 10,
    "minimum_previous_count": 3,
    "minimum_negative_pct": 60.0,
    "minimum_source_coverage": 2,
    "minimum_new_issue_count": 15,
    "high_current_count": 20,
    "high_source_coverage": 4,
    "change_pct": 200.0,
}


def evaluate_alerts(trends: list[dict[str, Any]], policy: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Deterministically turn calibrated Guardian trends into deduplicable alert candidates."""
    rules = {**DEFAULT_ALERT_POLICY, **(policy or {})}
    alerts: list[dict[str, Any]] = []
    for trend in trends:
        if trend.get("brand") != "Guardian":
            continue
        current = int(trend.get("current_count", 0))
        previous = int(trend.get("previous_count", 0))
        change_pct = float(trend.get("change_pct", 0))
        negative_pct = float(trend.get("current_negative_pct", 0))
        coverage = int(trend.get("source_coverage", 0))
        established_issue = previous >= int(rules["minimum_previous_count"])
        new_issue = previous == 0 and current >= int(rules["minimum_new_issue_count"])
        is_candidate = (
            current >= int(rules["minimum_current_count"])
            and (established_issue or new_issue)
            and change_pct > float(rules["change_pct"])
            and negative_pct >= float(rules["minimum_negative_pct"])
            and coverage >= int(rules["minimum_source_coverage"])
        )
        if not is_candidate:
            continue
        severity = (
            "high"
            if current >= int(rules["high_current_count"]) and coverage >= int(rules["high_source_coverage"])
            else "medium"
        )
        topic = str(trend["topic"])
        alerts.append(
            {
                "fingerprint": f"guardian:{topic}",
                "brand": "Guardian",
                "topic": topic,
                "severity": severity,
                "message": (
                    f"{topic} tăng {change_pct:.1f}% so với cửa sổ trước "
                    f"({current} phản ánh, {coverage} nguồn, {negative_pct:.1f}% tiêu cực)."
                ),
                "evidence_ids": list(trend.get("evidence_ids", []))[:20],
                "current_count": current,
                "previous_count": previous,
                "change_pct": change_pct,
                "current_negative_pct": negative_pct,
                "source_coverage": coverage,
                "window_start": trend.get("window_start"),
                "window_end": trend.get("window_end"),
            }
        )
    return sorted(alerts, key=lambda item: (item["severity"] != "high", -item["current_count"]))
