from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.aggregation import aggregate_feedback
from agents.common import load_demo_feedbacks, load_json, parse_timestamp
from agents.sentiment import analyze_sentiments
from agents.topic_intent import analyze_topics

# ---------------------------------------------------------------------------
# Statistical helpers
# ---------------------------------------------------------------------------


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _stdev(values: list[float]) -> float:
    if len(values) < 2:
        return 1.0
    m = _mean(values)
    variance = sum((v - m) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(variance) if variance > 0 else 1.0


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    n = len(sorted_vals)
    mid = n // 2
    if n % 2 == 0:
        return (sorted_vals[mid - 1] + sorted_vals[mid]) / 2
    return sorted_vals[mid]


def _iqr(values: list[float]) -> tuple[float, float, float]:
    """Return Q1, Q3, IQR for outlier detection."""
    sorted_vals = sorted(values)
    n = len(sorted_vals)
    if n < 4:
        return sorted_vals[0] if n > 0 else 0, sorted_vals[-1] if n > 0 else 0, 0
    q1_idx = n // 4
    q3_idx = (3 * n) // 4
    q1 = sorted_vals[q1_idx] if q1_idx < n else sorted_vals[-1]
    q3 = sorted_vals[q3_idx] if q3_idx < n else sorted_vals[-1]
    return q1, q3, q3 - q1


def _is_weekend(d: date) -> bool:
    return d.weekday() >= 5  # Saturday=5, Sunday=6


# ---------------------------------------------------------------------------
# Exponential smoothing forecast (Holt-Winters simplified)
# ---------------------------------------------------------------------------


def _exponential_smooth(values: list[float], alpha: float = 0.3) -> list[float]:
    """Simple exponential smoothing. Returns smoothed series + 7-day forecast."""
    if not values:
        return []
    smoothed = [values[0]]
    for v in values[1:]:
        smoothed.append(alpha * v + (1 - alpha) * smoothed[-1])
    # Forecast next 7 days
    forecast = [smoothed[-1]] * 7
    return smoothed + forecast


def _forecast_7d(values: list[float]) -> dict[str, float]:
    """7-day forecast using exponential smoothing with trend."""
    n = len(values)
    if n < 3:
        return {"low": values[-1] if values else 0, "mid": values[-1] if values else 0, "high": values[-1] if values else 0}

    # Trend-adjusted forecast
    recent = values[-7:] if n >= 7 else values
    slope = (recent[-1] - recent[0]) / max(len(recent) - 1, 1)
    mid = recent[-1] + slope * 3.5  # midpoint of 7-day forecast

    # Estimate error from residual std
    smoothed = _exponential_smooth(values)[:n]
    residuals = [abs(values[i] - smoothed[i]) for i in range(min(n, len(smoothed)))]
    residual_std = _stdev(residuals) if residuals else max(1.0, mid * 0.2)

    return {
        "low": round(max(0, mid - 1.28 * residual_std), 1),
        "mid": round(max(0, mid), 1),
        "high": round(max(0, mid + 1.28 * residual_std), 1),
    }


# ---------------------------------------------------------------------------
# Operational events lookup
# ---------------------------------------------------------------------------

# Known operational events that may correlate with topic spikes
# In production this would query the operational_events table
_KNOWN_OPERATIONAL_EVENTS: list[dict[str, Any]] = []
_events_loaded = False


def _load_events() -> list[dict[str, Any]]:
    global _KNOWN_OPERATIONAL_EVENTS, _events_loaded
    if _events_loaded:
        return _KNOWN_OPERATIONAL_EVENTS
    from datetime import date as dt_date
    from agents.common import DATA_DIR
    raw_events = load_json(DATA_DIR / "operational_events.json", [])
    for evt in raw_events:
        try:
            evt["date"] = dt_date.fromisoformat(evt["date"])
        except (ValueError, KeyError):
            continue
    _KNOWN_OPERATIONAL_EVENTS = raw_events
    _events_loaded = True
    return raw_events


def _find_related_events(
    topic: str, max_date: date, window_days: int = 14
) -> list[dict[str, Any]]:
    """Find operational events that correlate with a topic spike."""
    events = _load_events()
    related = []
    for event in events:
        if topic not in event.get("affected_topics", []):
            continue
        event_date = event.get("date")
        if not isinstance(event_date, date):
            continue
        days_since_event = (max_date - event_date).days
        if 0 <= days_since_event <= window_days:
            related.append({
                "event": event["event"],
                "date": event_date.isoformat(),
                "days_before_spike": days_since_event,
                "relevance": event["relevance"],
            })
    return sorted(related, key=lambda e: e["days_before_spike"])


# ---------------------------------------------------------------------------
# Main trend detection
# ---------------------------------------------------------------------------


def analyze_trends(
    aggregated: dict[str, Any],
    window_days: int = 3,
    baseline_days: int = 14,
) -> list[dict[str, Any]]:
    """Statistical trend detection with Z-score, IQR, seasonality, and forecast.

    Parameters
    ----------
    aggregated : dict
        Output from aggregation.aggregate_feedback()
    window_days : int
        Size of current window for spike detection (default 3).
    baseline_days : int
        Size of historical baseline window (default 14).

    Returns
    -------
    list[dict]
        Trend results per (brand, topic) with:
        - z_score, is_significant
        - trend: spike | rising | falling | stable | seasonal
        - forecast_7d
        - related_events
    """
    annotated = aggregated.get("annotated_feedbacks", [])
    dated_items = [
        (item, parse_timestamp(item.get("timestamp")))
        for item in annotated
        if parse_timestamp(item.get("timestamp")) is not None
    ]
    if not dated_items:
        return []

    # Find max date per (brand, topic)
    key_max_date: dict[tuple[str, str], date] = {}
    for item, ts in dated_items:
        if ts is None:
            continue
        day = ts.date()
        brand = item.get("brand", "Guardian")
        for topic in item.get("topics", []):
            key = (brand, topic)
            if key not in key_max_date or day > key_max_date[key]:
                key_max_date[key] = day

    # Build daily time series per (brand, topic)
    daily_buckets: dict[tuple[str, str], dict[date, int]] = defaultdict(lambda: defaultdict(int))
    day_id_map: dict[tuple[str, str, date], list[str]] = defaultdict(list)

    for item, ts in dated_items:
        if ts is None:
            continue
        day = ts.date()
        brand = item.get("brand", "Guardian")
        for topic in item.get("topics", []):
            key = (brand, topic)
            daily_buckets[key][day] += 1
            day_id_map[(brand, topic, day)].append(item.get("feedback_id"))

    trends: list[dict[str, Any]] = []
    for (brand, topic), day_counts in daily_buckets.items():
        max_date = key_max_date.get((brand, topic))
        if max_date is None:
            continue

        # Build full time series for baseline
        all_dates = sorted(day_counts.keys())
        if not all_dates:
            continue

        baseline_start = max_date - timedelta(days=baseline_days)
        current_start = max_date - timedelta(days=window_days - 1)

        # Current window count
        current_count = 0
        current_ids: list[str] = []
        for d in all_dates:
            if current_start <= d <= max_date:
                current_count += day_counts[d]
                current_ids.extend(day_id_map.get((brand, topic, d), []))

        # Baseline counts (exclude current window)
        baseline_values: list[float] = []
        for d in all_dates:
            if baseline_start <= d < current_start:
                baseline_values.append(float(day_counts[d]))
        # Also compute weekday/weekend baseline for seasonal adjustment
        weekday_baseline: list[float] = []
        weekend_baseline: list[float] = []
        for d in all_dates:
            if baseline_start <= d < current_start:
                if _is_weekend(d):
                    weekend_baseline.append(float(day_counts[d]))
                else:
                    weekday_baseline.append(float(day_counts[d]))

        # If baseline is too sparse, expand backward
        if len(baseline_values) < 3:
            earlier_start = max_date - timedelta(days=baseline_days * 2)
            baseline_values = []
            for d in all_dates:
                if earlier_start <= d < current_start:
                    baseline_values.append(float(day_counts[d]))

        if not baseline_values and current_count == 0:
            continue

        # --- Statistical calculations ---
        baseline_mean = _mean(baseline_values) if baseline_values else 1.0
        baseline_std = _stdev(baseline_values) if len(baseline_values) >= 2 else max(1.0, baseline_mean * 0.5)

        # Z-score
        z_score = round((current_count - baseline_mean) / baseline_std, 2) if baseline_std > 0 else 0.0

        # IQR outlier check
        q1, q3, iqr = _iqr(baseline_values) if len(baseline_values) >= 4 else (0, 0, 0)
        is_iqr_outlier = iqr > 0 and current_count > q3 + 1.5 * iqr

        # Change percentage
        if baseline_mean == 0:
            change_pct = 999.0 if current_count > 0 else 0.0
        else:
            change_pct = round(((current_count - baseline_mean) / baseline_mean) * 100, 1)

        # --- Seasonality check ---
        # Compare with same-weekday pattern from previous weeks
        same_weekday_counts: list[float] = []
        for week_offset in range(1, 5):  # Look back 4 weeks
            ref_date = max_date - timedelta(weeks=week_offset)
            count = day_counts.get(ref_date, 0)
            if count > 0:
                same_weekday_counts.append(float(count))
        is_seasonal = False
        if same_weekday_counts and len(same_weekday_counts) >= 2:
            sw_mean = _mean(same_weekday_counts)
            # If current is within 1 std of same-weekday average, likely seasonal
            if sw_mean > 0 and abs(current_count - sw_mean) <= max(sw_mean * 0.5, 2):
                is_seasonal = True

        # --- Trend classification ---
        is_significant = abs(z_score) > 3 and current_count >= 3

        if is_seasonal and is_significant:
            trend = "seasonal_spike"
        elif is_significant or is_iqr_outlier:
            if z_score > 0:
                trend = "spike"
            else:
                trend = "falling"
        elif z_score > 2 and current_count >= 3:
            trend = "rising"
        elif z_score < -2:
            trend = "falling"
        else:
            trend = "stable"

        # --- 7-day forecast (from daily series) ---
        daily_series = [float(day_counts.get(d, 0)) for d in sorted(all_dates)]
        forecast_7d = _forecast_7d(daily_series[-baseline_days:] if len(daily_series) > baseline_days else daily_series)

        # --- Operational event correlation ---
        related_events = _find_related_events(topic, max_date)

        # --- Compute previous count for backward compatibility ---
        previous_ids: list[str] = []
        for d in all_dates:
            if baseline_start <= d < current_start:
                previous_ids.extend(day_id_map.get((brand, topic, d), []))

        trends.append({
            "brand": brand,
            "topic": topic,
            "current_count": current_count,
            "baseline_mean": round(baseline_mean, 1),
            "baseline_std": round(baseline_std, 2),
            "change_pct": change_pct,
            "z_score": z_score,
            "is_significant": is_significant,
            "is_iqr_outlier": is_iqr_outlier,
            "is_seasonal": is_seasonal,
            "trend": trend,
            "forecast_7d": forecast_7d,
            "related_events": related_events,
            "evidence_ids": current_ids[:20],
            "window_days": window_days,
            "baseline_days": baseline_days,
            # Backward-compat fields
            "previous_count": int(sum(baseline_values)),
        })

    # Sort: Guardian first, then by significance, then by Z-score magnitude
    trends.sort(key=lambda item: (
        item["brand"] != "Guardian",
        not item["is_significant"],
        -abs(item["z_score"]),
        -item["current_count"],
    ))
    return trends


if __name__ == "__main__":
    feedbacks = load_demo_feedbacks()
    sentiments = analyze_sentiments(feedbacks)
    topics = analyze_topics(feedbacks, sentiments)
    aggregated = aggregate_feedback(feedbacks, sentiments, topics)
    print(json.dumps(analyze_trends(aggregated)[:10], ensure_ascii=False, indent=2))
