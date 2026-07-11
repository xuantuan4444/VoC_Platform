"""Multimodal Analyzer — Image content analysis for VoC feedback.

Analyzes product images attached to customer feedback to detect:
  - Product defects (broken, damaged, leaking)
  - Expiry date visibility on packaging
  - Package condition
  - Advertised vs actual product mismatch
  - Label/dosage information for pharma products

Architecture:
  - Primary: multimodal LLM (DeepSeek-VL or GPT-4o vision) — API call
  - Fallback: text-based heuristics using image_caption metadata
  - Demo mode: simulates analysis from text description

Output enriches the feedback with visual evidence for:
  - Root Cause Agent (image confirms product defect)
  - Alert Engine (image shows expired product → urgency boost)
  - Dashboard (visual evidence cards)
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import DeepSeekClient, feedback_text, load_demo_feedbacks


# ---------------------------------------------------------------------------
# Multimodal API client (extends DeepSeekClient with image support)
# ---------------------------------------------------------------------------

MULTIMODAL_SYSTEM_PROMPT = """\
Bạn là Multimodal Quality Inspector cho Guardian (chuỗi bán lẻ dược mỹ phẩm).
Nhiệm vụ: Phân tích ảnh sản phẩm trong feedback khách hàng.

PHÂN TÍCH:
1. Nội dung ảnh: mô tả ngắn gọn những gì nhìn thấy trong ảnh.
2. Phát hiện khuyết tật: sản phẩm có bị hỏng, vỡ, rò rỉ, móp méo, đổi màu không?
3. Hạn sử dụng: có nhìn thấy ngày hết hạn trên bao bì không? Nếu có, ngày đó là gì?
   So với hiện tại (tháng 7/2026), sản phẩm còn hạn hay đã hết?
4. Tình trạng đóng gói: hộp/thùng/bao bì có bị rách, ẩm, móp không?
5. Sự khác biệt: ảnh sản phẩm có khác với mô tả/quảng cáo không?
6. Thông tin nhãn mác: với dược phẩm, có thấy liều lượng, thành phần, hướng dẫn sử dụng không?

Trả JSON với các key: contents, defect_detected, defect_description, expiry_concern,
expiry_date, package_condition, ad_mismatch, label_info, confidence.
"""


class MultimodalClient:
    """OpenAI-compatible multimodal client (works with GPT-4o, DeepSeek-VL, etc.).

    Falls back gracefully when no API key or image analysis not available.
    """

    def __init__(self) -> None:
        provider = os.getenv("VOC_LLM_PROVIDER", "deepseek").strip().lower()
        if provider == "qwen":
            key = os.getenv("QWEN_API_KEY", "")
            base = os.getenv("QWEN_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1").rstrip("/")
            model_env = os.getenv("VOC_VISION_MODEL")
            self.model = model_env or os.getenv("QWEN_MODEL", "qwen3.7-plus")
        else:
            key = os.getenv("DEEPSEEK_API_KEY", "") or os.getenv("OPENAI_API_KEY", "")
            base = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
            model_env = os.getenv("VOC_VISION_MODEL")
            self.model = model_env or os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
        self.api_key = key
        self.base_url = os.getenv("VOC_VISION_BASE_URL", f"{base}/chat/completions") if "/chat/completions" not in base else base
        self.enabled = bool(self.api_key) and os.getenv("VOC_USE_LLM", "").lower() in {"1", "true", "yes"}

    def analyze_image(self, image_url: str, context_text: str = "", timeout_sec: int = 30) -> dict[str, Any] | None:
        """Send image + text to multimodal LLM for analysis.

        Parameters
        ----------
        image_url : str
            URL or base64 data URI of the image.
        context_text : str
            Accompanying feedback text for context.
        """
        if not self.enabled:
            return None

        user_content: list[dict[str, Any]] = [
            {"type": "text", "text": f"Feedback text: {context_text[:500]}"},
            {"type": "image_url", "image_url": {"url": image_url}},
        ]

        payload = {
            "model": self.model,
            "temperature": 0.0,
            "messages": [
                {"role": "system", "content": MULTIMODAL_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": 500,
        }

        request = urllib.request.Request(
            f"{self.base_url}/chat/completions" if "/chat/completions" not in self.base_url else self.base_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_sec) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            return None

        content = (
            body.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )
        return _extract_json(content)


def _extract_json(text: str) -> dict[str, Any] | None:
    import re
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(r"```$", "", text).strip()
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if match:
            try:
                value = json.loads(match.group(0))
                return value if isinstance(value, dict) else None
            except json.JSONDecodeError:
                return None
    return None


# ---------------------------------------------------------------------------
# Heuristic fallback (text-based image analysis from caption)
# ---------------------------------------------------------------------------

def _heuristic_image_analysis(feedback: dict[str, Any]) -> dict[str, Any]:
    """Heuristic image analysis from image_caption and raw_text when LLM unavailable."""
    caption = feedback.get("image_caption") or ""
    raw_text = feedback.get("raw_text") or ""
    combined = f"{caption} {raw_text}".lower()

    # Defect detection from text
    defect_keywords = ["hỏng", "vỡ", "rò", "chảy", "móp", "bể", "rách", "nứt", "trầy", "hư"]
    defect_detected = any(kw in combined for kw in defect_keywords)
    defect_desc = next((kw for kw in defect_keywords if kw in combined), None)

    # Expiry concern
    expiry_keywords = ["hết hạn", "hsd", "date", "exp", "hạn dùng", "hạn sử dụng"]
    expiry_concern = any(kw in combined for kw in expiry_keywords)
    # Try to extract date
    import re
    date_match = re.search(r'(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})', combined)
    expiry_date = date_match.group(1) if date_match else None

    # Package condition
    package_bad = ["móp", "rách", "bể", "ẩm", "vỡ", "hở", "lỏng"]
    package_good = ["kỹ", "chắc chắn", "cẩn thận", "đẹp", "nguyên vẹn"]
    if any(kw in combined for kw in package_bad):
        package_condition = "damaged"
    elif any(kw in combined for kw in package_good):
        package_condition = "good"
    else:
        package_condition = "unknown"

    return {
        "contents": caption or "Không có mô tả ảnh",
        "defect_detected": defect_detected,
        "defect_description": defect_desc or "Không phát hiện",
        "expiry_concern": expiry_concern,
        "expiry_date": expiry_date,
        "package_condition": package_condition,
        "ad_mismatch": False,
        "label_info": None,
        "confidence": 0.55 if defect_detected or expiry_concern else 0.4,
        "method": "heuristic_text",
    }


# ---------------------------------------------------------------------------
# Main analysis
# ---------------------------------------------------------------------------

def analyze_image_feedback(
    feedback: dict[str, Any],
    use_llm: bool = True,
) -> dict[str, Any] | None:
    """Analyze image content for a single feedback item.

    Parameters
    ----------
    feedback : dict
        Feedback item with has_image, image_caption, image_url fields.
    use_llm : bool
        Enable multimodal LLM analysis.

    Returns
    -------
    dict or None
        Image analysis result, or None if feedback has no image.
    """
    has_image = feedback.get("has_image")
    if not has_image:
        return None

    feedback_id = feedback.get("feedback_id")
    image_url = feedback.get("image_url")
    caption = feedback.get("image_caption") or ""
    raw_text = feedback_text(feedback)

    # --- LLM multimodal path ---
    if use_llm and image_url:
        client = MultimodalClient()
        result = client.analyze_image(image_url, f"{caption} {raw_text}")
        if result:
            result["feedback_id"] = feedback_id
            result["method"] = "multimodal_llm"
            return result

    # --- Heuristic path ---
    analysis = _heuristic_image_analysis(feedback)
    analysis["feedback_id"] = feedback_id
    return analysis


def analyze_images(
    feedbacks: list[dict[str, Any]],
    use_llm: bool = True,
) -> list[dict[str, Any]]:
    """Analyze images across all feedbacks that have them."""
    results: list[dict[str, Any]] = []
    for item in feedbacks:
        analysis = analyze_image_feedback(item, use_llm=use_llm)
        if analysis:
            results.append(analysis)
    return results


def image_analysis_summary(analyses: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate image analyses into summary metrics."""
    if not analyses:
        return {"total_images": 0}

    defect_count = sum(1 for a in analyses if a.get("defect_detected"))
    expiry_count = sum(1 for a in analyses if a.get("expiry_concern"))
    damage_count = sum(1 for a in analyses if a.get("package_condition") == "damaged")

    return {
        "total_images": len(analyses),
        "defect_rate": round(defect_count / len(analyses) * 100, 1),
        "expiry_concern_rate": round(expiry_count / len(analyses) * 100, 1),
        "damaged_package_rate": round(damage_count / len(analyses) * 100, 1),
        "analyses": analyses,
    }


# ---------------------------------------------------------------------------
# CLI demo
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from agents.common import configure_stdout_utf8

    configure_stdout_utf8()
    feedbacks = load_demo_feedbacks()
    with_images = [f for f in feedbacks if f.get("has_image")]
    print(f"Items with images: {len(with_images)}/{len(feedbacks)}")

    analyses = analyze_images(with_images)
    summary = image_analysis_summary(analyses)
    print(json.dumps(summary, ensure_ascii=False, indent=2)[:2000])
