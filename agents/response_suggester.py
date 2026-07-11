"""Response Suggester — AI-powered CS reply drafting for VoC Platform.

Generates context-aware response templates for customer service agents based on:
  - Topic + sentiment + intent from upstream analysis
  - Customer emotion state
  - Similar resolved cases (semantic search)
  - Guardian brand tone guidelines

Output: Suggested reply with tone variants, resolution steps, and followup actions.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import DeepSeekClient, feedback_text


RESPONSE_LLM_SYSTEM_PROMPT = """\
Bạn là Response Suggester cho đội ngũ CSKH Guardian. Nhiệm vụ: gợi ý phản hồi
cho agent CSKH dựa trên phân tích feedback khách hàng.

QUY TẮC CHUNG:
1. Giọng điệu: chuyên nghiệp, đồng cảm, giải pháp-focused. Không máy móc.
2. Luôn bắt đầu bằng lời xin lỗi nếu khách hàng gặp vấn đề.
3. Đưa ra giải pháp CỤ THỂ, không chung chung.
4. Nếu vấn đề cần escalation → hướng dẫn agent cách escalate.
5. Kèm timeline dự kiến giải quyết.
6. Luôn kết thúc bằng lời cảm ơn và offer hỗ trợ thêm.

TONE VARIANTS (mỗi response cần có):
- empathetic: giọng đồng cảm, phù hợp với KH đang frustrated/angry
- solution_focused: giọng nhanh gọn, tập trung giải pháp, phù hợp KH neutral
- loyalty: giọng trân trọng, phù hợp KH loyal/positive

Trả JSON: {suggested_reply, tone_variants: {empathetic, solution_focused, loyalty},
resolution_steps: [{step, action, timeline}], escalation_guidance, followup_actions[]}"""


# Template-based responses for heuristic fallback (by topic)
RESPONSE_TEMPLATES: dict[str, dict[str, Any]] = {
    "giao hàng trễ": {
        "empathetic": (
            "Chào {customer},\n\n"
            "Guardian xin lỗi vì sự chậm trễ trong việc giao hàng đến anh/chị. "
            "Chúng tôi hiểu điều này đã gây bất tiện và làm ảnh hưởng đến trải nghiệm của anh/chị.\n\n"
            "Đơn hàng của anh/chị hiện đang được chúng tôi ưu tiên xử lý. "
            "Chúng tôi dự kiến giao hàng trong vòng 24-48 giờ tới.\n\n"
            "Để bù đắp, Guardian xin gửi tặng anh/chị voucher giảm giá 50k cho đơn hàng tiếp theo.\n\n"
            "Cảm ơn anh/chị đã kiên nhẫn. Nếu cần hỗ trợ thêm, vui lòng liên hệ hotline 1900.XXXX.\n\n"
            "Trân trọng,\nGuardian CSKH"
        ),
        "resolution_steps": [
            {"step": 1, "action": "Kiểm tra trạng thái đơn hàng trên hệ thống GHN", "timeline": "Ngay lập tức"},
            {"step": 2, "action": "Nếu quá SLA 48h → escalate lên team vận hành", "timeline": "Trong 1h"},
            {"step": 3, "action": "Gửi voucher xin lỗi 50k vào tài khoản KH", "timeline": "Sau khi xác nhận"},
        ],
    },
    "sản phẩm lỗi/hết hạn": {
        "empathetic": (
            "Chào {customer},\n\n"
            "Guardian xin lỗi chân thành vì sản phẩm anh/chị nhận được không đạt chất lượng. "
            "Đây là điều không nên xảy ra và chúng tôi rất lấy làm tiếc.\n\n"
            "Chúng tôi sẽ ngay lập tức gửi sản phẩm thay thế (hạn dùng mới) đến anh/chị "
            "MIỄN PHÍ. Đồng thời hoàn tiền 100% cho sản phẩm lỗi.\n\n"
            "Anh/chị vui lòng giữ lại sản phẩm để đối tác giao hàng thu hồi khi giao hàng mới.\n\n"
            "Cảm ơn anh/chị đã thông báo. Chúng tôi sẽ kiểm tra toàn bộ lô hàng liên quan.\n\n"
            "Trân trọng,\nGuardian CSKH"
        ),
        "resolution_steps": [
            {"step": 1, "action": "Xác nhận thông tin sản phẩm + lô hàng + hạn dùng", "timeline": "Ngay"},
            {"step": 2, "action": "Tạo đơn đổi trả + hoàn tiền", "timeline": "5 phút"},
            {"step": 3, "action": "Báo cáo lô hàng nghi ngờ cho team QA", "timeline": "Trong 1h"},
        ],
    },
    "thái độ nhân viên": {
        "empathetic": (
            "Chào {customer},\n\n"
            "Guardian chân thành xin lỗi về trải nghiệm không tốt của anh/chị với nhân viên của chúng tôi. "
            "Đây không phải là tiêu chuẩn dịch vụ mà Guardian hướng đến.\n\n"
            "Chúng tôi đã ghi nhận phản ánh này và sẽ làm việc trực tiếp với bộ phận liên quan "
            "để đảm bảo không lặp lại. Phản ánh của anh/chị rất giá trị để chúng tôi cải thiện.\n\n"
            "Nếu anh/chị cần hỗ trợ thêm về vấn đề ban đầu, tôi sẵn sàng giải quyết ngay.\n\n"
            "Cảm ơn anh/chị đã góp ý.\n\nTrân trọng,\nGuardian CSKH"
        ),
        "resolution_steps": [
            {"step": 1, "action": "Ghi nhận chi tiết phản ánh (thời gian, địa điểm, nhân viên)", "timeline": "Ngay"},
            {"step": 2, "action": "Chuyển phản ánh đến quản lý cửa hàng/bộ phận", "timeline": "Trong 1h"},
            {"step": 3, "action": "Follow up với KH sau 24h", "timeline": "24h"},
        ],
    },
    "default": {
        "empathetic": (
            "Chào {customer},\n\n"
            "Cảm ơn anh/chị đã liên hệ với Guardian. "
            "Chúng tôi đã ghi nhận phản ánh của anh/chị và sẽ xử lý trong thời gian sớm nhất.\n\n"
            "Anh/chị vui lòng cho chúng tôi biết thêm chi tiết nếu cần.\n\n"
            "Cảm ơn anh/chị.\n\nTrân trọng,\nGuardian CSKH"
        ),
        "resolution_steps": [
            {"step": 1, "action": "Xác nhận và phân loại phản ánh", "timeline": "Ngay"},
        ],
    },
}


def _generate_response(
    topic: str,
    sentiment: str,
    intent: str,
    emotion: str | None,
    feedback_text_val: str,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Generate a response suggestion for a feedback item."""

    if use_llm:
        client = DeepSeekClient(model="deepseek-v4-flash")
        llm_result = client.complete_json(
            RESPONSE_LLM_SYSTEM_PROMPT,
            json.dumps({
                "topic": topic,
                "sentiment": sentiment,
                "intent": intent,
                "emotion": emotion or "neutral",
                "feedback": feedback_text_val[:500],
                "brand": "Guardian (dược mỹ phẩm)",
            }, ensure_ascii=False),
            timeout_sec=30,
        )
        if llm_result:
            return {
                "suggested_reply": llm_result.get("suggested_reply", ""),
                "tone_variants": llm_result.get("tone_variants", {}),
                "resolution_steps": llm_result.get("resolution_steps", []),
                "escalation_guidance": llm_result.get("escalation_guidance"),
                "followup_actions": llm_result.get("followup_actions", []),
                "source": "llm",
            }

    # Heuristic fallback using templates
    template = RESPONSE_TEMPLATES.get(topic) or RESPONSE_TEMPLATES["default"]
    customer_name = "anh/chị"

    return {
        "suggested_reply": template["empathetic"].format(customer=customer_name),
        "tone_variants": {"empathetic": template["empathetic"].format(customer=customer_name)},
        "resolution_steps": template.get("resolution_steps", []),
        "escalation_guidance": "Escalate lên supervisor nếu KH không hài lòng sau 2 lần phản hồi.",
        "followup_actions": ["Gọi lại sau 24h để kiểm tra", "Gửi survey CSAT"],
        "source": "template",
    }


def suggest_response(
    feedback: dict[str, Any],
    use_llm: bool = True,
) -> dict[str, Any]:
    """Generate a response suggestion for a single feedback item.

    Parameters
    ----------
    feedback : dict
        Annotated feedback item with topic, sentiment, intent, emotion fields.
    use_llm : bool
        Enable LLM-powered generation.

    Returns
    -------
    dict with suggested_reply, tone_variants, resolution_steps, escalation_guidance
    """
    topic = feedback.get("primary_topic") or (
        feedback.get("topics", [""])[0] if feedback.get("topics") else "chất lượng sản phẩm"
    )
    sentiment = feedback.get("sentiment", "neutral")
    intent = feedback.get("intent", "khiếu nại")
    emotion = feedback.get("emotion") or (
        feedback.get("sentiment_details", {}).get("emotion")
    )
    text = feedback_text(feedback)

    return {
        "feedback_id": feedback.get("feedback_id"),
        **_generate_response(topic, sentiment, intent, emotion, text, use_llm=use_llm),
    }


def batch_suggest_responses(
    feedbacks: list[dict[str, Any]],
    max_items: int = 20,
    use_llm: bool = True,
) -> list[dict[str, Any]]:
    """Generate responses for prioritized CS queue items."""
    # Filter to Guardian + negative/urgent items
    cs_items = [
        f for f in feedbacks
        if f.get("brand") == "Guardian"
        and (f.get("sentiment") == "negative" or f.get("urgency", {}).get("is_urgent"))
    ]
    cs_items.sort(key=lambda f: (
        f.get("urgency", {}).get("urgency_score", 0)
    ), reverse=True)

    return [suggest_response(f, use_llm=use_llm) for f in cs_items[:max_items]]


# ---------------------------------------------------------------------------
# CLI demo
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from agents.aggregation import aggregate_feedback
    from agents.common import configure_stdout_utf8, load_demo_feedbacks
    from agents.sentiment import analyze_sentiments
    from agents.topic_intent import analyze_topics

    configure_stdout_utf8()
    feedbacks = load_demo_feedbacks(limit=10)
    s = analyze_sentiments(feedbacks)
    t = analyze_topics(feedbacks, s)
    a = aggregate_feedback(feedbacks, s, t)

    annotated = a["annotated_feedbacks"]
    responses = batch_suggest_responses(annotated, max_items=3)
    for r in responses:
        print(f"\n=== {r['feedback_id']} (source: {r.get('source')}) ===")
        print(r["suggested_reply"][:300])
        print(f"Steps: {len(r.get('resolution_steps', []))}")
