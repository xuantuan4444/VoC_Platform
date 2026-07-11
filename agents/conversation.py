"""Conversation Analyzer — Multi-turn CS interaction analysis.

Analyzes transcribed customer service interactions (live chat, call center)
to extract:
  - Emotion trajectory per turn (with intensity)
  - Agent performance scoring
  - Resolution quality assessment
  - Escalation point detection
  - Sentiment shift visualization data

Works on both structured transcript dicts and flat text (for fallback).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import DeepSeekClient, load_demo_feedbacks


# ---------------------------------------------------------------------------
# Emotion + turn analysis keywords
# ---------------------------------------------------------------------------

TURN_EMOTION_KEYWORDS: dict[str, list[str]] = {
    "angry": [
        "tức", "bực", "điên", "không thể chấp nhận", "tệ quá", "quá đáng",
        "vô lý", "không chấp nhận", "kinh khủng",
    ],
    "frustrated": [
        "ức chế", "chán", "thất vọng", "mệt mỏi", "lần thứ", "mãi không",
        "sao mãi", "lại nữa", "phiền", "làm phiền",
    ],
    "confused": [
        "không hiểu", "là sao", "tại sao", "sao lại", "không rõ",
        "nhầm", "lộn", "?", "??",
    ],
    "neutral": [
        "ok", "ừ", "vâng", "dạ", "được", "biết rồi",
    ],
    "satisfied": [
        "cảm ơn", "được ạ", "ok rồi", "hiểu rồi", "tốt ạ",
        "cảm ơn nhiều", "rất tốt",
    ],
    "grateful": [
        "rất hài lòng", "tuyệt vời", "cảm ơn rất nhiều", "5 sao",
        "sẽ giới thiệu", "sẽ quay lại",
    ],
}

INTENSITY_MODIFIERS: dict[str, float] = {
    "rất": 0.3, "quá": 0.3, "cực kỳ": 0.4, "vô cùng": 0.4,
    "hơi": -0.2, "cũng": -0.1, "tạm": -0.1, "khá": -0.05,
}

AGENT_QUALITY_KEYWORDS: dict[str, list[str]] = {
    "responsive": [
        "nhanh", "trả lời ngay", "phản hồi nhanh", "hỗ trợ ngay",
        "xử lý nhanh",
    ],
    "empathetic": [
        "hiểu", "thông cảm", "chia sẻ", "xin lỗi", "cảm ơn anh/chị",
        "để em kiểm tra",
    ],
    "effective": [
        "đã xử lý", "đã giải quyết", "đã hoàn", "đã gửi", "đã cập nhật",
        "sẽ chuyển", "đã chuyển",
    ],
    "poor": [
        "không biết", "không thể", "không hỗ trợ", "phải đợi",
        "không có quyền", "chịu", "chưa có", "đang bận",
    ],
}

RESOLUTION_SIGNALS: dict[str, list[str]] = {
    "resolved": [
        "đã xong", "đã giải quyết", "đã hoàn thành", "đã nhận được",
        "ok rồi ạ", "cảm ơn ạ", "hài lòng", "tốt rồi",
    ],
    "partial": [
        "tạm được", "cũng được", "đợi thêm", "sẽ kiểm tra lại",
        "để xem sao",
    ],
    "unresolved": [
        "vẫn chưa", "vẫn không", "vẫn bị", "không giải quyết được",
        "không hài lòng", "sẽ không quay lại",
    ],
}


def _detect_turn_emotion(text: str) -> tuple[str, float]:
    """Detect emotion and intensity per turn."""
    lower = text.lower()
    best_emotion = "neutral"
    best_hits = 0

    for emotion, keywords in TURN_EMOTION_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in lower)
        if hits > best_hits:
            best_hits = hits
            best_emotion = emotion

    intensity = 0.5 if best_hits == 0 else min(1.0, 0.4 + best_hits * 0.15)
    # Boost intensity with modifiers
    for mod, boost in INTENSITY_MODIFIERS.items():
        if mod in lower:
            intensity = min(1.0, intensity + boost)

    return best_emotion, round(intensity, 2)


def _detect_resolution(turns: list[dict[str, Any]]) -> tuple[str, float, int | None]:
    """Detect resolution quality from final turns."""
    # Check last 3 customer turns
    customer_turns = [t for t in turns if t.get("role") == "customer"]
    if not customer_turns:
        return "unknown", 0.0, None

    last_texts = " ".join(t.get("text", "").lower() for t in customer_turns[-3:])

    for quality, signals in RESOLUTION_SIGNALS.items():
        hits = sum(1 for s in signals if s in last_texts)
        if hits >= 2:
            confidence = min(0.95, 0.55 + hits * 0.15)

            # Find turn where resolution happened
            resolved_turn = None
            for i, turn in enumerate(customer_turns):
                turn_text = turn.get("text", "").lower()
                if any(s in turn_text for s in RESOLUTION_SIGNALS["resolved"]):
                    resolved_turn = turn.get("turn")
                    break
            return quality, round(confidence, 2), resolved_turn

    return "unresolved", 0.55, None


def _score_agent(agent_turns: list[dict[str, Any]]) -> dict[str, Any]:
    """Score agent performance across dimensions."""
    if not agent_turns:
        return {"overall": 5.0, "responsive": 5.0, "empathetic": 5.0, "effective": 5.0, "notes": []}

    agent_texts = [t.get("text", "").lower() for t in agent_turns]
    all_text = " ".join(agent_texts)

    responsive = sum(1 for kw in AGENT_QUALITY_KEYWORDS["responsive"] if kw in all_text)
    empathetic = sum(1 for kw in AGENT_QUALITY_KEYWORDS["empathetic"] if kw in all_text)
    effective = sum(1 for kw in AGENT_QUALITY_KEYWORDS["effective"] if kw in all_text)
    poor = sum(1 for kw in AGENT_QUALITY_KEYWORDS["poor"] if kw in all_text)

    # Score 1-10
    r_score = min(10, 5 + responsive * 2 - poor)
    e_score = min(10, 5 + empathetic * 2 - poor)
    f_score = min(10, 5 + effective * 3 - poor * 2)

    notes = []
    if poor > 2:
        notes.append("Agent thiếu quyền hạn hoặc kiến thức để xử lý")
    if responsive > 2 and effective > 2:
        notes.append("Agent xử lý nhanh và hiệu quả")
    if empathetic < 1 and poor > 0:
        notes.append("Agent thiếu sự đồng cảm với khách hàng")

    return {
        "overall": round((r_score + e_score + f_score) / 3, 1),
        "responsive": round(r_score, 1),
        "empathetic": round(e_score, 1),
        "effective": round(f_score, 1),
        "notes": notes,
    }


def _detect_escalation(turns: list[dict[str, Any]]) -> dict[str, Any]:
    """Detect escalation points in the conversation."""
    escalation_triggers = [
        "gặp quản lý", "gặp sếp", "cấp trên", "tổng đài", "khiếu nại",
        "báo cáo", "pháp luật", "kiện", "đăng lên", "facebook",
    ]
    customer_turns = [t for t in turns if t.get("role") == "customer"]

    for turn in customer_turns:
        turn_text = turn.get("text", "").lower()
        for trigger in escalation_triggers:
            if trigger in turn_text:
                return {
                    "escalation_detected": True,
                    "turn": turn.get("turn"),
                    "trigger": trigger,
                    "text": turn.get("text", "")[:200],
                }

    # Check if unresolved + angry → implicit escalation risk
    emotions = [_detect_turn_emotion(t.get("text", "")) for t in customer_turns[-2:]]
    if any(e[0] in ("angry", "frustrated") for e in emotions):
        return {
            "escalation_detected": True,
            "turn": customer_turns[-1].get("turn"),
            "trigger": "emotion_escalation_risk",
            "text": "Khách hàng thể hiện sự tức giận ở cuối hội thoại mà chưa được giải quyết",
        }

    return {"escalation_detected": False, "turn": None, "trigger": None, "text": None}


# ---------------------------------------------------------------------------
# LLM prompt
# ---------------------------------------------------------------------------

CONVERSATION_LLM_SYSTEM_PROMPT = """\
Bạn là Conversation Analyst cho Guardian CSKH. Phân tích transcript hội thoại
đa turn giữa khách hàng và agent chăm sóc khách hàng.

NHIỆM VỤ:
1. Với MỖI turn của customer, gán emotion và intensity (lưu ý emotion trajectory).
2. Đánh giá agent performance: responsive, empathetic, effective (thang 1-10).
3. Xác định chất lượng giải quyết: resolved/partial/unresolved + turn resolved.
4. Phát hiện escalation point (turn + trigger).
5. Xác định sentiment_shift trajectory (improved/worsened/stable/volatile).
6. Ghi chú bất thường (vd: "KH đe dọa rời bỏ", "Agent né tránh vấn đề").

Trả JSON với các key: turn_analysis, agent_performance, resolution, escalation,
sentiment_trajectory, notes."""


def analyze_conversation(
    feedback: dict[str, Any],
    use_llm: bool = True,
) -> dict[str, Any] | None:
    """Analyze a single conversation feedback item.

    Parameters
    ----------
    feedback : dict
        Feedback item with 'transcript' list and related fields.
    use_llm : bool
        Enable LLM-powered analysis.

    Returns
    -------
    dict or None
        Structured conversation analysis, or None if not conversational data.
    """
    transcript = feedback.get("transcript") or []
    if not transcript:
        return None

    feedback_id = feedback.get("feedback_id")
    turns = [
        {
            "turn": t.get("turn", i + 1),
            "role": str(t.get("role", "")).lower(),
            "text": str(t.get("text", "")),
            "timestamp_offset_sec": t.get("timestamp_offset_sec"),
        }
        for i, t in enumerate(transcript)
    ]

    # --- LLM path ---
    if use_llm:
        client = DeepSeekClient(model="deepseek-v4-flash")
        llm_result = client.complete_json(
            CONVERSATION_LLM_SYSTEM_PROMPT,
            json.dumps({
                "transcript": turns,
                "metadata": {
                    "resolved": feedback.get("resolved"),
                    "escalated": feedback.get("escalated"),
                    "csat_score": feedback.get("csat_score"),
                    "duration_sec": feedback.get("duration_sec"),
                    "handling_time_minutes": feedback.get("handling_time_minutes"),
                },
            }, ensure_ascii=False),
            timeout_sec=30,
        )
        if llm_result:
            return {
                "feedback_id": feedback_id,
                "type": "conversation_analysis",
                **llm_result,
            }

    # --- Heuristic path ---
    turn_analysis = []
    for turn in turns:
        if turn["role"] != "customer":
            continue
        emotion, intensity = _detect_turn_emotion(turn["text"])
        turn_analysis.append({
            "turn": turn["turn"],
            "emotion": emotion,
            "intensity": intensity,
            "text_preview": turn["text"][:100],
        })

    agent_turns = [t for t in turns if t["role"] == "agent"]
    resolution_quality, resolution_conf, resolved_turn = _detect_resolution(turns)
    escalation = _detect_escalation(turns)

    # Trajectory
    if len(turn_analysis) >= 2:
        emotion_order = ["angry", "frustrated", "confused", "neutral", "satisfied", "grateful"]
        first_idx = emotion_order.index(turn_analysis[0]["emotion"]) if turn_analysis[0]["emotion"] in emotion_order else 3
        last_idx = emotion_order.index(turn_analysis[-1]["emotion"]) if turn_analysis[-1]["emotion"] in emotion_order else 3
        if last_idx > first_idx + 1:
            trajectory = "improved"
        elif last_idx < first_idx - 1:
            trajectory = "worsened"
        elif abs(last_idx - first_idx) <= 1 and first_idx == last_idx:
            trajectory = "stable"
        else:
            trajectory = "volatile"
    else:
        trajectory = "stable"

    return {
        "feedback_id": feedback_id,
        "type": "conversation_analysis",
        "turn_analysis": turn_analysis,
        "agent_performance": _score_agent(agent_turns),
        "resolution": {
            "quality": resolution_quality,
            "confidence": resolution_conf,
            "resolved_at_turn": resolved_turn,
        },
        "escalation": escalation,
        "sentiment_trajectory": trajectory,
        "notes": [],
    }


def analyze_conversations(
    feedbacks: list[dict[str, Any]],
    use_llm: bool = True,
) -> list[dict[str, Any]]:
    """Analyze all conversational feedbacks in a batch.

    Only processes items that have a 'transcript' field.
    """
    results: list[dict[str, Any]] = []
    for item in feedbacks:
        analysis = analyze_conversation(item, use_llm=use_llm)
        if analysis:
            results.append(analysis)
    return results


def conversation_summary(analyses: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate conversation analyses into summary metrics."""
    if not analyses:
        return {"total_conversations": 0}

    total = len(analyses)
    resolved = sum(1 for a in analyses if a.get("resolution", {}).get("quality") == "resolved")
    escalations = sum(1 for a in analyses if a.get("escalation", {}).get("escalation_detected"))

    agent_scores = [
        a.get("agent_performance", {}).get("overall", 5.0)
        for a in analyses
        if a.get("agent_performance")
    ]
    avg_agent_score = round(sum(agent_scores) / len(agent_scores), 1) if agent_scores else 0.0

    trajectories = [a.get("sentiment_trajectory", "stable") for a in analyses]
    trajectory_counts = {t: trajectories.count(t) for t in set(trajectories)}

    return {
        "total_conversations": total,
        "resolution_rate": round(resolved / total * 100, 1) if total else 0,
        "escalation_rate": round(escalations / total * 100, 1) if total else 0,
        "avg_agent_score": avg_agent_score,
        "trajectory_distribution": trajectory_counts,
        "conversations": analyses,
    }


# ---------------------------------------------------------------------------
# CLI demo
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from agents.common import configure_stdout_utf8

    configure_stdout_utf8()
    feedbacks = load_demo_feedbacks()
    conversational = [f for f in feedbacks if f.get("transcript")]
    print(f"Conversational items: {len(conversational)}/{len(feedbacks)}")

    analyses = analyze_conversations(conversational)
    summary = conversation_summary(analyses)
    print(json.dumps(summary, ensure_ascii=False, indent=2)[:3000])
