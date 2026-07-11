"""Multi-Rule Alerting Engine.

Enterprise-grade alert detection, deduplication, prioritization, and routing.

Alert Rules:
  1. Statistical Spike:  z-score > 3, current_count >= 3
  2. Threshold Breach:   negative_pct > 60%, sample >= 20
  3. New Topic Emergence: unseen topic, count >= 3
  4. Escalation Pattern:  followup rate > 20%
  5. Competitor Gap:      widening gap > 0.5 per week
  6. Urgency Cluster:     multiple urgency signals on same topic

Alert State Machine:
  CREATED → DEDUPED → ACTIVE → ACKNOWLEDGED → IN_PROGRESS → RESOLVED
                   ↘                                      ↗
                    → SUPPRESSED (silence window)       → FALSE_POSITIVE
"""

from __future__ import annotations

import json
import sys
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import feedback_text


# ---------------------------------------------------------------------------
# Alert State Machine
# ---------------------------------------------------------------------------

class AlertState(str, Enum):
    CREATED = "created"
    DEDUPED = "deduped"
    ACTIVE = "active"
    ACKNOWLEDGED = "acknowledged"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    SUPPRESSED = "suppressed"
    FALSE_POSITIVE = "false_positive"


class AlertSeverity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class AlertRule(str, Enum):
    STATISTICAL_SPIKE = "statistical_spike"
    THRESHOLD_BREACH = "threshold_breach"
    NEW_TOPIC_EMERGENCE = "new_topic_emergence"
    ESCALATION_PATTERN = "escalation_pattern"
    COMPETITOR_GAP = "competitor_gap_widening"
    URGENCY_CLUSTER = "urgency_cluster"


# Valid state transitions
_STATE_TRANSITIONS: dict[AlertState, list[AlertState]] = {
    AlertState.CREATED: [AlertState.DEDUPED],
    AlertState.DEDUPED: [AlertState.ACTIVE, AlertState.SUPPRESSED],
    AlertState.ACTIVE: [AlertState.ACKNOWLEDGED],
    AlertState.ACKNOWLEDGED: [AlertState.IN_PROGRESS, AlertState.RESOLVED, AlertState.FALSE_POSITIVE],
    AlertState.IN_PROGRESS: [AlertState.RESOLVED, AlertState.FALSE_POSITIVE],
    AlertState.RESOLVED: [],
    AlertState.SUPPRESSED: [AlertState.ACTIVE],  # Re-activate after silence window
    AlertState.FALSE_POSITIVE: [],
}

# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

class AlertRoute(str, Enum):
    CS = "customer_service"       # urgent, operational — needs immediate action
    MARKETING = "marketing"       # trend, brand perception
    MANAGEMENT = "management"     # high impact, strategic
    OPS = "operations"            # logistics, fulfillment


def _route_alert(topic: str, severity: AlertSeverity, rule: AlertRule) -> AlertRoute:
    """Route alert to appropriate team based on topic + severity + rule."""
    # Customer service topics → CS
    cs_topics = {
        "thái độ nhân viên", "quy trình đổi trả", "tư vấn", "xử lý khiếu nại",
        "chăm sóc khách hàng", "thời gian phản hồi", "nhân viên",
    }
    # Operations topics → OPS
    ops_topics = {
        "giao hàng trễ", "đóng gói", "vận chuyển", "hàng lỗi", "hết hàng",
        "tồn kho", "logistics",
    }
    # Marketing topics
    marketing_topics = {
        "chương trình khuyến mãi", "giá cả", "tích điểm", "thành viên", "voucher",
    }

    if topic in cs_topics:
        return AlertRoute.CS
    if topic in ops_topics:
        return AlertRoute.OPS
    if topic in marketing_topics:
        return AlertRoute.MARKETING

    # By severity
    if severity in (AlertSeverity.CRITICAL, AlertSeverity.HIGH):
        return AlertRoute.MANAGEMENT
    if rule == AlertRule.COMPETITOR_GAP:
        return AlertRoute.MARKETING

    return AlertRoute.CS


# ---------------------------------------------------------------------------
# Alert data class
# ---------------------------------------------------------------------------

class Alert:
    """An alert record with full lifecycle tracking."""

    def __init__(
        self,
        topic: str,
        brand: str,
        severity: AlertSeverity,
        rule_triggered: AlertRule,
        score: float = 0.0,
        evidence_ids: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.alert_id = f"ALT-{uuid.uuid4().hex[:8].upper()}"
        self.topic = topic
        self.brand = brand or "Guardian"
        self.severity = severity
        self.rule_triggered = rule_triggered
        self.score = score
        self.state = AlertState.CREATED
        self.evidence_ids = evidence_ids or []
        self.metadata = metadata or {}
        self.route = _route_alert(topic, severity, rule_triggered)
        self.assigned_to: str | None = None
        self.created_at = datetime.utcnow().isoformat()
        self.acknowledged_at: str | None = None
        self.resolved_at: str | None = None
        self.state_history: list[dict[str, Any]] = [
            {"state": AlertState.CREATED.value, "timestamp": self.created_at}
        ]

    def transition_to(self, new_state: AlertState, actor: str | None = None) -> bool:
        """Attempt a state transition. Returns True if valid."""
        if new_state not in _STATE_TRANSITIONS.get(self.state, []):
            return False
        self.state = new_state
        entry = {
            "state": new_state.value,
            "timestamp": datetime.utcnow().isoformat(),
        }
        if actor:
            entry["actor"] = actor
        self.state_history.append(entry)

        if new_state == AlertState.ACKNOWLEDGED:
            self.acknowledged_at = entry["timestamp"]
        elif new_state == AlertState.RESOLVED:
            self.resolved_at = entry["timestamp"]

        return True

    def acknowledge(self, actor: str = "system") -> bool:
        return self.transition_to(AlertState.ACKNOWLEDGED, actor)

    def resolve(self, as_false_positive: bool = False, actor: str = "system") -> bool:
        if as_false_positive:
            return self.transition_to(AlertState.FALSE_POSITIVE, actor)
        return self.transition_to(AlertState.RESOLVED, actor)

    def suppress(self, silence_until: str | None = None) -> bool:
        if silence_until:
            self.metadata["silence_until"] = silence_until
        return self.transition_to(AlertState.SUPPRESSED)

    def to_dict(self) -> dict[str, Any]:
        return {
            "alert_id": self.alert_id,
            "topic": self.topic,
            "brand": self.brand,
            "severity": self.severity.value,
            "rule_triggered": self.rule_triggered.value,
            "score": self.score,
            "state": self.state.value,
            "route": self.route.value,
            "assigned_to": self.assigned_to,
            "message": self._build_message(),
            "evidence_ids": self.evidence_ids,
            "metadata": self.metadata,
            "created_at": self.created_at,
            "acknowledged_at": self.acknowledged_at,
            "resolved_at": self.resolved_at,
            "state_history": self.state_history,
        }

    def _build_message(self) -> str:
        """Build human-readable alert message."""
        rule_labels = {
            AlertRule.STATISTICAL_SPIKE: "Spike thống kê",
            AlertRule.THRESHOLD_BREACH: "Vượt ngưỡng",
            AlertRule.NEW_TOPIC_EMERGENCE: "Chủ đề mới nổi",
            AlertRule.ESCALATION_PATTERN: "Leo thang",
            AlertRule.COMPETITOR_GAP: "Khoảng cách đối thủ",
            AlertRule.URGENCY_CLUSTER: "Cụm khẩn cấp",
        }
        rule_label = rule_labels.get(self.rule_triggered, self.rule_triggered.value)
        severity_label = self.severity.value.upper()
        count = self.metadata.get("current_count") or self.metadata.get("frequency") or len(self.evidence_ids)
        return (
            f"[{severity_label}] {self.topic} — {rule_label}"
            + (f" ({count} phản ánh)" if count else "")
            + f" → route: {self.route.value}"
        )


# ---------------------------------------------------------------------------
# Detection Rules
# ---------------------------------------------------------------------------

class AlertDetector:
    """Multi-rule alert detector that processes trend & benchmark results."""

    def __init__(
        self,
        spike_z_threshold: float = 3.0,
        spike_min_count: int = 3,
        threshold_neg_pct: float = 60.0,
        threshold_min_sample: int = 20,
        escalation_rate: float = 0.20,
        gap_widening_rate: float = 0.5,
        urgency_min_signals: int = 3,
    ) -> None:
        self.spike_z_threshold = spike_z_threshold
        self.spike_min_count = spike_min_count
        self.threshold_neg_pct = threshold_neg_pct
        self.threshold_min_sample = threshold_min_sample
        self.escalation_rate = escalation_rate
        self.gap_widening_rate = gap_widening_rate
        self.urgency_min_signals = urgency_min_signals

    # -- Rule 1: Statistical Spike ------------------------------------------

    def detect_statistical_spikes(
        self, trend_results: list[dict[str, Any]]
    ) -> list[Alert]:
        """Detect significant statistical spikes from trend analysis results."""
        alerts = []
        for trend in trend_results:
            z_score = trend.get("z_score", 0)
            current_count = trend.get("current_count", 0)
            is_significant = trend.get("is_significant", False)
            change_pct = trend.get("change_pct", 0)

            if not is_significant:
                continue
            if abs(z_score) < self.spike_z_threshold:
                continue
            if current_count < self.spike_min_count:
                continue

            if z_score > 0:
                severity = AlertSeverity.CRITICAL if z_score > 6 else AlertSeverity.HIGH
            else:
                severity = AlertSeverity.LOW  # falling = good news

            alerts.append(Alert(
                topic=trend.get("topic", "unknown"),
                brand=trend.get("brand", "Guardian"),
                severity=severity,
                rule_triggered=AlertRule.STATISTICAL_SPIKE,
                score=abs(z_score),
                evidence_ids=trend.get("evidence_ids", []),
                metadata={
                    "z_score": z_score,
                    "change_pct": change_pct,
                    "current_count": current_count,
                    "baseline_mean": trend.get("baseline_mean", 0),
                    "trend": trend.get("trend"),
                    "forecast_7d": trend.get("forecast_7d"),
                    "related_events": trend.get("related_events"),
                },
            ))
        return alerts

    # -- Rule 2: Threshold Breach ------------------------------------------

    def detect_threshold_breaches(
        self,
        benchmark_results: list[dict[str, Any]] | None = None,
        trend_results: list[dict[str, Any]] | None = None,
    ) -> list[Alert]:
        """Detect when negative sentiment percentage exceeds threshold."""
        alerts = []

        # From benchmark topic drilldown
        if benchmark_results:
            for bench in benchmark_results:
                for drill in bench.get("topic_drilldown", []):
                    guardian_neg = drill.get("guardian_negative_pct", 0)
                    guardian_sample = drill.get("guardian_sample", 0)
                    if (
                        guardian_neg >= self.threshold_neg_pct
                        and guardian_sample >= self.threshold_min_sample
                    ):
                        severity = (
                            AlertSeverity.CRITICAL if guardian_neg >= 80
                            else AlertSeverity.HIGH if guardian_neg >= 70
                            else AlertSeverity.MEDIUM
                        )
                        alerts.append(Alert(
                            topic=drill.get("topic", "unknown"),
                            brand="Guardian",
                            severity=severity,
                            rule_triggered=AlertRule.THRESHOLD_BREACH,
                            score=guardian_neg,
                            evidence_ids=bench.get("evidence_ids", []),
                            metadata={
                                "negative_pct": guardian_neg,
                                "sample_size": guardian_sample,
                                "competitor_negative_pct": drill.get("competitor_negative_pct"),
                                "gap": drill.get("gap"),
                                "trend": drill.get("guardian_trend"),
                            },
                        ))

        # From trend results (topic-level with statistical significance)
        if trend_results:
            for trend in trend_results:
                z_score = abs(trend.get("z_score", 0))
                current_count = trend.get("current_count", 0)
                is_significant = trend.get("is_significant", z_score > 3 and current_count >= 3)
                if is_significant and current_count >= 5:
                    alerts.append(Alert(
                        topic=trend.get("topic", "unknown"),
                        brand=trend.get("brand", "Guardian"),
                        severity=AlertSeverity.HIGH,
                        rule_triggered=AlertRule.THRESHOLD_BREACH,
                        score=current_count,
                        evidence_ids=trend.get("evidence_ids", []),
                        metadata={
                            "z_score": trend.get("z_score", 0),
                            "current_count": current_count,
                        },
                    ))

        return alerts

    # -- Rule 3: New Topic Emergence ---------------------------------------

    def detect_new_topics(
        self, topic_results: list[dict[str, Any]],
        known_topic_names: set[str] | None = None,
    ) -> list[Alert]:
        """Detect emerging topics not yet in the known taxonomy."""
        known = known_topic_names or set()
        alerts = []

        # Group emerging topics by frequency
        emerging: dict[str, list[str]] = defaultdict(list)
        for item in topic_results:
            if item.get("is_emerging_topic"):
                label = item.get("emerging_topic_label", "unknown_new_topic")
                fid = item.get("feedback_id", "")
                emerging[label].append(fid)

        for label, evidence_ids in emerging.items():
            if label in known:
                continue
            if len(evidence_ids) < 3:
                continue
            keywords = []
            if topic_results and label in emerging:
                for item in topic_results:
                    if item.get("emerging_topic_label") == label:
                        keywords.extend(item.get("emerging_topic_keywords", []))
                        break

            alerts.append(Alert(
                topic=label,
                brand="Guardian",
                severity=AlertSeverity.MEDIUM,
                rule_triggered=AlertRule.NEW_TOPIC_EMERGENCE,
                score=len(evidence_ids),
                evidence_ids=evidence_ids,
                metadata={
                    "frequency": len(evidence_ids),
                    "keywords": keywords[:20],
                    "requires_taxonomy_update": True,
                },
            ))

        return alerts

    # -- Rule 4: Escalation Pattern ----------------------------------------

    def detect_escalation_patterns(
        self, aggregated: dict[str, Any] | None = None,
    ) -> list[Alert]:
        """Detect unresolved/escalating issues via followup rate."""
        if aggregated is None:
            return []
        alerts = []
        annotated = aggregated.get("annotated_feedbacks", [])

        # Group by topic, check for repeated negative feedback from same "users"
        topic_items: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in annotated:
            for topic in item.get("topics", []):
                topic_items[topic].append(item)

        for topic, items in topic_items.items():
            if len(items) < 5:
                continue

            # Check for followup signals: urgency flags, repeated mentions
            urgency_signals = sum(
                1 for item in items
                if item.get("urgency", {}).get("is_urgent")
                or item.get("urgency_score", 0) > 0.5
            )
            followup_rate = urgency_signals / len(items) if items else 0

            if followup_rate >= self.escalation_rate:
                severity = (
                    AlertSeverity.HIGH if followup_rate >= 0.4
                    else AlertSeverity.MEDIUM
                )
                evidence_ids = [
                    item.get("feedback_id") for item in items
                    if item.get("urgency", {}).get("is_urgent")
                ][:10]

                alerts.append(Alert(
                    topic=topic,
                    brand="Guardian",
                    severity=severity,
                    rule_triggered=AlertRule.ESCALATION_PATTERN,
                    score=round(followup_rate * 100, 1),
                    evidence_ids=evidence_ids,
                    metadata={
                        "followup_rate": round(followup_rate, 3),
                        "total_items": len(items),
                        "urgency_signals": urgency_signals,
                        "indicates_unresolved": followup_rate >= 0.25,
                    },
                ))

        return alerts

    # -- Rule 5: Competitor Gap Widening -----------------------------------

    def detect_competitor_gaps(
        self, benchmark_results: list[dict[str, Any]],
        previous_benchmark: list[dict[str, Any]] | None = None,
    ) -> list[Alert]:
        """Detect widening gaps vs competitors (Guardian falling behind faster).

        Only produces alerts when previous_benchmark is provided for comparison.
        Without historical data, gap magnitude alone isn't actionable as "widening".
        """
        alerts = []

        # Require historical comparison for "widening" detection
        if previous_benchmark is None:
            return alerts

        # Build previous drilldown lookup
        prev_drilldown: dict[str, dict[str, float]] = {}
        for bench in previous_benchmark:
            for drill in bench.get("topic_drilldown", []):
                prev_drilldown[drill.get("topic", "")] = {
                    "gap": drill.get("gap", 0),
                    "guardian_neg_pct": drill.get("guardian_negative_pct", 0),
                }

        for bench in benchmark_results:
            for drill in bench.get("topic_drilldown", []):
                topic = drill.get("topic", "")
                current_gap = drill.get("gap", 0)

                # Positive gap = Guardian worse (more negative %)
                if current_gap <= 0:
                    continue  # Guardian is better or equal

                prev = prev_drilldown.get(topic, {})
                prev_gap = prev.get("gap", 0)
                gap_change = current_gap - prev_gap

                if gap_change >= self.gap_widening_rate:
                    severity = AlertSeverity.HIGH if gap_change >= 2 else AlertSeverity.MEDIUM
                    alerts.append(Alert(
                        topic=topic,
                        brand="Guardian",
                        severity=severity,
                        rule_triggered=AlertRule.COMPETITOR_GAP,
                        score=round(gap_change, 2),
                        evidence_ids=bench.get("evidence_ids", []),
                        metadata={
                            "current_gap": current_gap,
                            "previous_gap": prev_gap,
                            "gap_change": round(gap_change, 2),
                            "guardian_negative_pct": drill.get("guardian_negative_pct"),
                            "competitor_negative_pct": drill.get("competitor_negative_pct"),
                            "category": bench.get("category"),
                        },
                    ))

        return alerts

    # -- Rule 6: Urgency Cluster -------------------------------------------

    def detect_urgency_clusters(
        self, aggregated: dict[str, Any] | None = None,
    ) -> list[Alert]:
        """Detect clusters of urgency signals on the same topic."""
        if aggregated is None:
            return []
        alerts = []
        annotated = aggregated.get("annotated_feedbacks", [])

        # Group urgent items by topic
        topic_urgent: dict[str, list[str]] = defaultdict(list)
        for item in annotated:
            if not item.get("urgency", {}).get("is_urgent"):
                continue
            for topic in item.get("topics", []):
                topic_urgent[topic].append(item.get("feedback_id", ""))

        for topic, evidence_ids in topic_urgent.items():
            if len(evidence_ids) >= self.urgency_min_signals:
                severity = (
                    AlertSeverity.CRITICAL if len(evidence_ids) >= 10
                    else AlertSeverity.HIGH
                )
                alerts.append(Alert(
                    topic=topic,
                    brand="Guardian",
                    severity=severity,
                    rule_triggered=AlertRule.URGENCY_CLUSTER,
                    score=len(evidence_ids),
                    evidence_ids=evidence_ids[:20],
                    metadata={
                        "urgent_count": len(evidence_ids),
                        "urgency_reasons": list({
                            r
                            for item in annotated
                            for r in item.get("urgency", {}).get("reasons", [])
                        })[:10],
                    },
                ))

        return alerts


# ---------------------------------------------------------------------------
# Deduplication (same root cause)
# ---------------------------------------------------------------------------

def deduplicate_alerts(alerts: list[Alert]) -> list[Alert]:
    """Deduplicate alerts triggered by the same root cause.

    Strategy: group alerts on same (topic, brand) and keep the highest-severity
    instance, merging evidence from suppressed duplicates.
    """
    grouped: dict[tuple[str, str], list[Alert]] = defaultdict(list)
    for alert in alerts:
        key = (alert.topic, alert.brand)
        grouped[key].append(alert)

    deduped = []
    for (topic, brand), group in grouped.items():
        # Keep the highest severity (CRITICAL > HIGH > MEDIUM > LOW)
        severity_order = {
            AlertSeverity.CRITICAL: 0, AlertSeverity.HIGH: 1,
            AlertSeverity.MEDIUM: 2, AlertSeverity.LOW: 3,
        }
        group.sort(key=lambda a: severity_order.get(a.severity, 99))

        primary = group[0]
        # Merge evidence + metadata from duplicates
        merged_evidence = list(dict.fromkeys(
            primary.evidence_ids + [
                eid for dup in group[1:] for eid in dup.evidence_ids
            ]
        ))
        primary.evidence_ids = merged_evidence[:30]
        primary.metadata["deduped_from"] = len(group)
        primary.metadata["merged_rule_ids"] = list(dict.fromkeys(
            [primary.rule_triggered.value] +
            [dup.rule_triggered.value for dup in group[1:]]
        ))
        primary.transition_to(AlertState.DEDUPED)
        deduped.append(primary)

    return deduped


# ---------------------------------------------------------------------------
# Prioritization
# ---------------------------------------------------------------------------

def prioritize_alerts(alerts: list[Alert]) -> list[Alert]:
    """Score and rank alerts by priority.

    Priority = Impact × Urgency

    Impact factors:
      - volume: how many customers affected (evidence count)
      - severity: self.severity
      - route importance: MANAGEMENT > OPS > CS > MARKETING

    Urgency factors:
      - rule type: STATISTICAL_SPIKE/URGENCY_CLUSTER > ESCALATION > other
      - age: how long since created
      - trend acceleration: z_score magnitude
    """
    # Impact weights
    severity_weight = {
        AlertSeverity.CRITICAL: 100,
        AlertSeverity.HIGH: 70,
        AlertSeverity.MEDIUM: 40,
        AlertSeverity.LOW: 10,
    }
    route_weight = {
        AlertRoute.MANAGEMENT: 30,
        AlertRoute.OPS: 20,
        AlertRoute.CS: 15,
        AlertRoute.MARKETING: 10,
    }

    # Urgency weights
    rule_urgency = {
        AlertRule.STATISTICAL_SPIKE: 50,
        AlertRule.URGENCY_CLUSTER: 50,
        AlertRule.ESCALATION_PATTERN: 35,
        AlertRule.COMPETITOR_GAP: 25,
        AlertRule.THRESHOLD_BREACH: 20,
        AlertRule.NEW_TOPIC_EMERGENCE: 15,
    }

    for alert in alerts:
        # Impact
        volume_score = min(50, len(alert.evidence_ids) * 2)
        sev_score = severity_weight.get(alert.severity, 20)
        route_score = route_weight.get(alert.route, 10)
        impact = volume_score + sev_score + route_score

        # Urgency
        rule_score = rule_urgency.get(alert.rule_triggered, 10)
        z_magnitude = min(40, abs(alert.metadata.get("z_score", 0)) * 4)
        urgency = rule_score + z_magnitude

        # Combined priority score (0-1000 scale, normalized)
        alert.metadata["priority_score"] = round(impact * urgency / 100, 1)
        alert.metadata["impact_score"] = impact
        alert.metadata["urgency_score_computed"] = urgency

    alerts.sort(key=lambda a: -a.metadata.get("priority_score", 0))
    return alerts


# ---------------------------------------------------------------------------
# Escalation policy
# ---------------------------------------------------------------------------

def check_escalation_policy(
    alerts: list[Alert],
    no_ack_timeout_hours: float = 4.0,
    no_resolve_timeout_hours: float = 24.0,
) -> list[dict[str, Any]]:
    """Apply escalation policy: auto-escalate if not acknowledged within timeout.

    Returns list of escalated actions.
    """
    now = datetime.utcnow()
    escalations = []

    for alert in alerts:
        if alert.state not in (
            AlertState.ACTIVE, AlertState.ACKNOWLEDGED, AlertState.IN_PROGRESS
        ):
            continue

        created = datetime.fromisoformat(alert.created_at)
        age_hours = (now - created).total_seconds() / 3600

        if alert.state == AlertState.ACTIVE and age_hours > no_ack_timeout_hours:
            escalations.append({
                "alert_id": alert.alert_id,
                "action": "notify_manager",
                "reason": f"Không được acknowledge trong {no_ack_timeout_hours}h",
                "age_hours": round(age_hours, 1),
            })

        if (
            alert.state in (AlertState.ACTIVE, AlertState.ACKNOWLEDGED, AlertState.IN_PROGRESS)
            and age_hours > no_resolve_timeout_hours
        ):
            escalations.append({
                "alert_id": alert.alert_id,
                "action": "notify_director",
                "reason": f"Không được giải quyết trong {no_resolve_timeout_hours}h",
                "age_hours": round(age_hours, 1),
            })

    return escalations


# ---------------------------------------------------------------------------
# Main alert engine
# ---------------------------------------------------------------------------

class AlertEngine:
    """Orchestrates the full alert pipeline: detect → dedup → prioritize → route."""

    def __init__(self, detector: AlertDetector | None = None) -> None:
        self.detector = detector or AlertDetector()
        self.active_alerts: dict[str, Alert] = {}
        self.alert_history: list[dict[str, Any]] = []

    def run(
        self,
        trend_results: list[dict[str, Any]],
        benchmark_results: list[dict[str, Any]] | None = None,
        topic_results: list[dict[str, Any]] | None = None,
        aggregated: dict[str, Any] | None = None,
        previous_benchmark: list[dict[str, Any]] | None = None,
        known_topics: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Execute the full alert pipeline.

        Returns list of alert dicts, sorted by priority.
        """
        all_alerts: list[Alert] = []

        # Rule 1: Statistical spikes
        all_alerts.extend(self.detector.detect_statistical_spikes(trend_results))

        # Rule 2: Threshold breaches
        all_alerts.extend(self.detector.detect_threshold_breaches(
            benchmark_results, trend_results
        ))

        # Rule 3: New topic emergence
        if topic_results:
            all_alerts.extend(self.detector.detect_new_topics(topic_results, known_topics))

        # Rule 4: Escalation patterns
        all_alerts.extend(self.detector.detect_escalation_patterns(aggregated))

        # Rule 5: Competitor gap widening
        if benchmark_results:
            all_alerts.extend(self.detector.detect_competitor_gaps(
                benchmark_results, previous_benchmark
            ))

        # Rule 6: Urgency clusters
        all_alerts.extend(self.detector.detect_urgency_clusters(aggregated))

        # Pipeline: Dedup → Prioritize
        deduped = deduplicate_alerts(all_alerts)
        prioritized = prioritize_alerts(deduped)

        # Store active alerts
        for alert in prioritized:
            if alert.state not in (AlertState.SUPPRESSED,):
                alert.transition_to(AlertState.ACTIVE)
            self.active_alerts[alert.alert_id] = alert

        # Build output
        output = [alert.to_dict() for alert in prioritized]

        # Save to history
        self.alert_history.extend(output)

        return output

    def get_active(self, severity: str | None = None) -> list[dict[str, Any]]:
        """Get currently active alerts, optionally filtered by severity."""
        active = [
            a.to_dict() for a in self.active_alerts.values()
            if a.state not in (
                AlertState.RESOLVED, AlertState.FALSE_POSITIVE, AlertState.SUPPRESSED
            )
        ]
        if severity:
            active = [a for a in active if a["severity"] == severity]
        return active

    def acknowledge(self, alert_id: str, actor: str = "system") -> bool:
        alert = self.active_alerts.get(alert_id)
        if not alert:
            return False
        return alert.acknowledge(actor)

    def resolve(self, alert_id: str, as_false_positive: bool = False, actor: str = "system") -> bool:
        alert = self.active_alerts.get(alert_id)
        if not alert:
            return False
        return alert.resolve(as_false_positive, actor)

    def suppress(self, alert_id: str, duration_hours: int = 24) -> bool:
        alert = self.active_alerts.get(alert_id)
        if not alert:
            return False
        silence_until = (datetime.utcnow() + timedelta(hours=duration_hours)).isoformat()
        return alert.suppress(silence_until)


# ---------------------------------------------------------------------------
# Convenience
# ---------------------------------------------------------------------------

def run_alert_pipeline(
    trend_results: list[dict[str, Any]],
    benchmark_results: list[dict[str, Any]] | None = None,
    topic_results: list[dict[str, Any]] | None = None,
    aggregated: dict[str, Any] | None = None,
    previous_benchmark: list[dict[str, Any]] | None = None,
    known_topics: set[str] | None = None,
) -> dict[str, Any]:
    """Run the alert pipeline and return a structured report.

    Returns:
        {
            "alerts": [...],          # Active alerts sorted by priority
            "summary": {
                "total": int,
                "by_severity": {severity: count},
                "by_rule": {rule: count},
                "by_route": {route: count},
            },
            "escalations": [...],     # Auto-escalation actions
            "timestamp": str,
        }
    """
    engine = AlertEngine()
    alerts = engine.run(
        trend_results=trend_results,
        benchmark_results=benchmark_results,
        topic_results=topic_results,
        aggregated=aggregated,
        previous_benchmark=previous_benchmark,
        known_topics=known_topics,
    )

    # Summary
    by_severity: dict[str, int] = defaultdict(int)
    by_rule: dict[str, int] = defaultdict(int)
    by_route: dict[str, int] = defaultdict(int)
    for a in alerts:
        by_severity[a["severity"]] += 1
        by_rule[a["rule_triggered"]] += 1
        by_route[a["route"]] += 1

    # Escalation checks
    escalations = check_escalation_policy(list(engine.active_alerts.values()))

    return {
        "alerts": alerts,
        "summary": {
            "total": len(alerts),
            "by_severity": dict(by_severity),
            "by_rule": dict(by_rule),
            "by_route": dict(by_route),
        },
        "escalations": escalations,
        "timestamp": datetime.utcnow().isoformat(),
    }


# ---------------------------------------------------------------------------
# CLI demo
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from agents.common import configure_stdout_utf8
    from agents.benchmark import analyze_benchmarks
    from agents.trend import analyze_trends
    from agents.aggregation import aggregate_feedback
    from agents.sentiment import analyze_sentiments
    from agents.topic_intent import analyze_topics
    from agents.common import load_demo_feedbacks

    configure_stdout_utf8()
    feedbacks = load_demo_feedbacks(limit=50)
    sentiments = analyze_sentiments(feedbacks)
    topics = analyze_topics(feedbacks, sentiments)
    aggregated = aggregate_feedback(feedbacks, sentiments, topics)
    trends = analyze_trends(aggregated)
    benchmarks = analyze_benchmarks(aggregated, trends)

    result = run_alert_pipeline(
        trend_results=trends,
        benchmark_results=benchmarks,
        topic_results=topics,
        aggregated=aggregated,
    )

    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    print(f"\nTop alerts:")
    for a in result["alerts"][:5]:
        print(f"  [{a['severity'].upper()}] {a['topic']} — {a['rule_triggered']} → {a['route']}")
