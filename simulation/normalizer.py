"""Platform-specific normalizers: CSV row → unified VoC feedback dict.

Each normalizer maps a raw payload from a simulation source into a dict
compatible with the VoC pipeline's normalized feedback format (brand, text,
data_origin, and metadata already populated so _normalize_input_feedbacks
treats them as pre-normalized).
"""

from __future__ import annotations

import json
from typing import Any


# ── helpers ──────────────────────────────────────────────────────────────────

def _bool(val: Any) -> int:
    """Convert string/bool to 0/1 int."""
    if isinstance(val, bool):
        return 1 if val else 0
    if isinstance(val, (int, float)):
        return 1 if val else 0
    s = str(val).strip().upper()
    return 1 if s in ("TRUE", "YES", "1", "T", "Y") else 0


def _float_or_none(val: Any) -> float | None:
    """Parse float; return None on failure."""
    if val is None or str(val).strip() in ("", "N/A", "None", "null"):
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _parse_transcript(raw: str | None) -> list[dict[str, Any]]:
    """Parse transcript JSON string → list of turn dicts."""
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def _join_customer_turns(transcript: list[dict[str, Any]]) -> str:
    """Join customer turns from a transcript into a single text."""
    parts = []
    for turn in transcript:
        role = str(turn.get("role", "")).lower()
        text = str(turn.get("text", "")).strip()
        if role == "customer" and text:
            parts.append(text)
    return " ".join(parts)


def _rating(val: Any) -> float | None:
    """Parse rating as float 1-5; return None if missing."""
    r = _float_or_none(val)
    if r is not None and 1 <= r <= 5:
        return r
    return None


def _pick_text(csv_row: dict[str, Any], *keys: str) -> str:
    """Return the first non-empty text value from the given keys."""
    for key in keys:
        v = str(csv_row.get(key, "")).strip()
        if v:
            return v
    return ""


_MISSING_VALUES = {"", "N/A", "NA", "None", "none", "null", "NULL", "nan", "NaN"}

PRODUCT_NAME_KEYS = ("product_name", "product", "item_name", "sku_name", "product_title")
CAMPAIGN_KEYS = (
    "campaign",
    "campaign_name",
    "promotion_name",
    "policy",
    "policy_name",
    # Threads source uses this field for the same business concept.
    "campaign_or_policy_mentioned",
)
AUDIT_KEYS = PRODUCT_NAME_KEYS + CAMPAIGN_KEYS + ("product_id", "metadata_json")


def _clean_value(value: Any) -> str | None:
    """Return a displayable string value, or None for empty placeholders."""
    if value is None:
        return None
    if isinstance(value, (dict, list, tuple, set)):
        return None
    text = str(value).strip()
    return None if text in _MISSING_VALUES else text


def _parse_metadata(raw: dict[str, Any]) -> dict[str, Any]:
    """Merge metadata and metadata_json into a dictionary without raising."""
    metadata: dict[str, Any] = {}
    raw_metadata = raw.get("metadata")
    if isinstance(raw_metadata, dict):
        metadata.update(raw_metadata)

    raw_metadata_json = raw.get("metadata_json")
    if isinstance(raw_metadata_json, dict):
        metadata.update(raw_metadata_json)
    elif isinstance(raw_metadata_json, str) and raw_metadata_json.strip():
        try:
            parsed = json.loads(raw_metadata_json)
            if isinstance(parsed, dict):
                metadata.update(parsed)
        except (json.JSONDecodeError, TypeError, ValueError):
            metadata["metadata_json_parse_error"] = True
            metadata["metadata_json_raw"] = raw_metadata_json
    return metadata


def _first_from(mapping: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = _clean_value(mapping.get(key))
        if value:
            return value
    return None


def _canonical_product_name(raw: dict[str, Any], metadata: dict[str, Any]) -> str | None:
    return _first_from(metadata, PRODUCT_NAME_KEYS) or _first_from(raw, PRODUCT_NAME_KEYS)


def _canonical_campaign(raw: dict[str, Any], metadata: dict[str, Any]) -> str | None:
    return _first_from(metadata, CAMPAIGN_KEYS) or _first_from(raw, CAMPAIGN_KEYS)


def _enrich_metadata(raw: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
    """Preserve source-specific audit fields and parsed metadata_json."""
    enriched = dict(_parse_metadata(raw))
    enriched.update(metadata)
    for key in AUDIT_KEYS:
        value = raw.get(key)
        if key not in enriched and _clean_value(value):
            enriched[key] = value
    return enriched


def _finalize_feedback(
    raw: dict[str, Any],
    feedback: dict[str, Any],
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Attach canonical source fields required by downstream dashboard models."""
    enriched_metadata = _enrich_metadata(raw, metadata)
    feedback["metadata"] = enriched_metadata
    feedback["product_name"] = _canonical_product_name(raw, enriched_metadata)
    feedback["campaign"] = _canonical_campaign(raw, enriched_metadata)
    return feedback


# ── per-platform normalizers ─────────────────────────────────────────────────

def normalize_shopee(raw: dict[str, Any]) -> dict[str, Any]:
    """Shopee CSV (31 columns) → unified feedback."""
    text = _pick_text(raw, "raw_text")
    metadata = {
        "shop_name": raw.get("shop_name", ""),
        "seller_response": raw.get("seller_response", ""),
        "seller_response_present": _bool(raw.get("seller_response_present", False)),
        "original_sentiment": raw.get("sentiment", ""),
        "original_topic": raw.get("topic", ""),
        "original_intent": raw.get("intent", ""),
        "helpful_count": int(raw.get("helpful_count", 0)),
        "has_image": _bool(raw.get("has_image", False)),
        "has_video": _bool(raw.get("has_video", False)),
        "media_count": int(raw.get("media_count", 0)),
        "buyer_username_masked": raw.get("buyer_username_masked", ""),
        "sub_category": raw.get("sub_category", ""),
        "product_line": raw.get("product_line", ""),
    }
    if raw.get("review_text_present"):
        v = _bool(raw.get("review_text_present"))
        metadata["review_text_present"] = v

    return _finalize_feedback(raw, {
        "feedback_id": str(raw.get("feedback_id", "")),
        "source": "shopee",
        "channel_type": "review",
        "brand": "Guardian",
        "product_category": str(raw.get("main_category", "unknown")),
        "raw_text": text,
        "text": text,
        "rating": _rating(raw.get("rating")),
        "timestamp": str(raw.get("timestamp", "")),
        "is_spike_event": _bool(raw.get("is_spike_event", False)),
        "data_origin": "simulation",
        "metadata": metadata,
    }, metadata)


def normalize_tiktokshop(raw: dict[str, Any]) -> dict[str, Any]:
    """TikTok Shop CSV (32 columns) → unified feedback."""
    text = _pick_text(raw, "raw_text")
    metadata = {
        "shop_name": raw.get("shop_name", ""),
        "creator_or_affiliate_id": raw.get("creator_or_affiliate_id", ""),
        "video_or_live_session_id": raw.get("video_or_live_session_id", ""),
        "is_livestream_order": _bool(raw.get("is_livestream_order", False)),
        "voucher_used": _bool(raw.get("voucher_used", False)),
        "promotion_name": raw.get("promotion_name", ""),
        "original_sentiment": raw.get("sentiment", ""),
        "original_topic": raw.get("topic", ""),
        "original_intent": raw.get("intent", ""),
        "helpful_count": int(raw.get("helpful_count", 0)),
        "has_image": _bool(raw.get("has_image", False)),
        "has_video": _bool(raw.get("has_video", False)),
        "media_count": int(raw.get("media_count", 0)),
        "buyer_username_masked": raw.get("buyer_username_masked", ""),
        "sub_category": raw.get("sub_category", ""),
        "product_line": raw.get("product_line", ""),
    }
    if raw.get("review_text_present"):
        metadata["review_text_present"] = _bool(raw.get("review_text_present"))

    return _finalize_feedback(raw, {
        "feedback_id": str(raw.get("feedback_id", "")),
        "source": "tiktokshop",
        "channel_type": "review",
        "brand": "Guardian",
        "product_category": str(raw.get("main_category", "unknown")),
        "raw_text": text,
        "text": text,
        "rating": _rating(raw.get("rating")),
        "timestamp": str(raw.get("timestamp", "")),
        "is_spike_event": _bool(raw.get("is_spike_event", False)),
        "data_origin": "simulation",
        "metadata": metadata,
    }, metadata)


def normalize_guardian_ecom(raw: dict[str, Any]) -> dict[str, Any]:
    """Guardian E-commerce website CSV (35 columns) → unified feedback."""
    text = _pick_text(raw, "raw_text")
    metadata = {
        "website_name": raw.get("website_name", ""),
        "membership_tier": raw.get("membership_tier", ""),
        "device_type": raw.get("device_type", ""),
        "browser_or_app": raw.get("browser_or_app", ""),
        "payment_method": raw.get("payment_method", ""),
        "delivery_method": raw.get("delivery_method", ""),
        "store_pickup_selected": _bool(raw.get("store_pickup_selected", False)),
        "voucher_used": _bool(raw.get("voucher_used", False)),
        "promotion_name": raw.get("promotion_name", ""),
        "original_sentiment": raw.get("sentiment", ""),
        "original_topic": raw.get("topic", ""),
        "original_intent": raw.get("intent", ""),
        "helpful_count": int(raw.get("helpful_count", 0)),
        "has_image": _bool(raw.get("has_image", False)),
        "has_video": _bool(raw.get("has_video", False)),
        "media_count": int(raw.get("media_count", 0)),
        "customer_id_masked": raw.get("customer_id_masked", ""),
        "order_id_masked": raw.get("order_id_masked", ""),
        "sub_category": raw.get("sub_category", ""),
        "product_line": raw.get("product_line", ""),
    }

    return _finalize_feedback(raw, {
        "feedback_id": str(raw.get("feedback_id", "")),
        "source": "guardian_ecom",
        "channel_type": "website_review",
        "brand": "Guardian",
        "product_category": str(raw.get("main_category", "unknown")),
        "raw_text": text,
        "text": text,
        "rating": _rating(raw.get("rating")),
        "timestamp": str(raw.get("timestamp", "")),
        "is_spike_event": _bool(raw.get("is_spike_event", False)),
        "data_origin": "simulation",
        "metadata": metadata,
    }, metadata)


def normalize_chat(raw: dict[str, Any]) -> dict[str, Any]:
    """Customer Chat CSV (32 columns) → unified feedback."""
    transcript = _parse_transcript(raw.get("transcript_json"))
    customer_text = _join_customer_turns(transcript)
    # Fall back to transcript_text or raw_text if no customer turns extracted
    text = customer_text or _pick_text(raw, "transcript_text", "raw_text",
                                       "customer_first_message")

    metadata = {
        "customer_id_masked": raw.get("customer_id_masked", ""),
        "case_id_masked": raw.get("case_id_masked", ""),
        "order_id_masked": raw.get("order_id_masked", ""),
        "contact_reason": raw.get("contact_reason", ""),
        "original_topic": raw.get("topic", ""),
        "original_intent": raw.get("intent", ""),
        "original_sentiment": raw.get("sentiment", ""),
        "severity": raw.get("severity", ""),
        "resolved": _bool(raw.get("resolved", False)),
        "escalated": _bool(raw.get("escalated", False)),
        "csat_score": _float_or_none(raw.get("csat_score")),
        "handling_time_minutes": _float_or_none(raw.get("handling_time_minutes")),
        "first_response_time_sec": _float_or_none(raw.get("first_response_time_sec")),
        "duration_sec": _float_or_none(raw.get("duration_sec")),
        "turn_count": int(raw.get("turn_count", 0)) if raw.get("turn_count") else None,
        "is_followup_of": raw.get("is_followup_of", ""),
        "followup_required": _bool(raw.get("followup_required", False)),
        "followup_team": raw.get("followup_team", ""),
        "transcript": transcript,
        "sub_category": raw.get("sub_category", ""),
        "product_line": raw.get("product_line", ""),
    }

    return _finalize_feedback(raw, {
        "feedback_id": str(raw.get("interaction_id", "")),
        "source": "chat",
        "channel_type": "chat",
        "brand": "Guardian",
        "product_category": str(raw.get("main_category", "unknown")),
        "raw_text": text,
        "text": text,
        "rating": None,  # chat doesn't have star ratings
        "timestamp": str(raw.get("timestamp", "")),
        "is_spike_event": _bool(raw.get("is_spike_event", False)),
        "data_origin": "simulation",
        "csat_score": _float_or_none(raw.get("csat_score")),
        "handling_time_minutes": _float_or_none(raw.get("handling_time_minutes")),
        "is_escalated": _bool(raw.get("escalated", False)),
        "is_followup_of": str(raw.get("is_followup_of", "")) if str(raw.get("is_followup_of", "")) not in ("", "N/A") else None,
        "metadata": metadata,
    }, metadata)


def normalize_competitor(raw: dict[str, Any]) -> dict[str, Any]:
    """Competitor Reviews CSV (31 columns) → unified feedback."""
    text = _pick_text(raw, "raw_text")
    competitor_name = str(raw.get("competitor_name", "Unknown"))

    metadata = {
        "competitor_name": competitor_name,
        "benchmark_dimension": raw.get("benchmark_dimension", ""),
        "competitor_strength_flag": _bool(raw.get("competitor_strength_flag", False)),
        "competitor_weakness_flag": _bool(raw.get("competitor_weakness_flag", False)),
        "official_response": raw.get("official_response", ""),
        "official_response_present": _bool(raw.get("official_response_present", False)),
        "original_sentiment": raw.get("sentiment", ""),
        "original_topic": raw.get("topic", ""),
        "original_intent": raw.get("intent", ""),
        "helpful_count": int(raw.get("helpful_count", 0)),
        "has_image": _bool(raw.get("has_image", False)),
        "has_video": _bool(raw.get("has_video", False)),
        "media_count": int(raw.get("media_count", 0)),
        "buyer_username_masked": raw.get("buyer_username_masked", ""),
        "sub_category": raw.get("sub_category", ""),
        "product_line": raw.get("product_line", ""),
    }

    return _finalize_feedback(raw, {
        "feedback_id": str(raw.get("feedback_id", "")),
        "source": "competitor",
        "channel_type": "review",
        "brand": competitor_name,  # "Hasaki" or "Watsons" — NOT Guardian
        "product_category": str(raw.get("main_category", "unknown")),
        "raw_text": text,
        "text": text,
        "rating": _rating(raw.get("rating")),
        "timestamp": str(raw.get("timestamp", "")),
        "is_spike_event": _bool(raw.get("is_spike_event", False)),
        "data_origin": "simulation",
        "metadata": metadata,
    }, metadata)


def normalize_threads(raw: dict[str, Any]) -> dict[str, Any]:
    """Community Threads CSV (34 columns) → unified feedback."""
    text = _pick_text(raw, "post_text", "raw_text")

    metadata = {
        "thread_id": raw.get("thread_id", ""),
        "post_id": raw.get("post_id", ""),
        "parent_post_id": raw.get("parent_post_id", ""),
        "is_original_post": _bool(raw.get("is_original_post", False)),
        "is_reply": _bool(raw.get("is_reply", False)),
        "is_quote_or_repost": _bool(raw.get("is_quote_or_repost", False)),
        "author_handle_masked": raw.get("author_handle_masked", ""),
        "author_type": raw.get("author_type", ""),
        "brand_mentioned": raw.get("brand_mentioned", ""),
        "business_area": raw.get("business_area", ""),
        "campaign_or_policy_mentioned": raw.get("campaign_or_policy_mentioned", ""),
        "product_mentioned": _bool(raw.get("product_mentioned", False)),
        "store_branch_mentioned": raw.get("store_branch_mentioned", ""),
        "parent_post_text": raw.get("parent_post_text", ""),
        "has_media": _bool(raw.get("has_media", False)),
        "media_type": raw.get("media_type", ""),
        "like_count": int(raw.get("like_count", 0)),
        "reply_count": int(raw.get("reply_count", 0)),
        "repost_count": int(raw.get("repost_count", 0)),
        "share_count": int(raw.get("share_count", 0)),
        "view_count": int(raw.get("view_count", 0)),
        "original_sentiment": raw.get("sentiment", ""),
        "original_topic": raw.get("topic", ""),
        "original_intent": raw.get("intent", ""),
        "text_language": raw.get("text_language", ""),
        "sub_category": raw.get("sub_category", ""),
        "product_line": raw.get("product_line", ""),
    }

    return _finalize_feedback(raw, {
        "feedback_id": str(raw.get("feedback_id", "")),
        "source": "threads",
        "channel_type": "social",
        "brand": "Guardian",
        "product_category": str(raw.get("main_category", "unknown")),
        "raw_text": text,
        "text": text,
        "rating": None,  # threads don't have star ratings
        "timestamp": str(raw.get("timestamp", "")),
        "is_spike_event": _bool(raw.get("is_spike_event", False)),
        "data_origin": "simulation",
        "metadata": metadata,
    }, metadata)


# ── dispatcher ───────────────────────────────────────────────────────────────

_NORMALIZERS = {
    "shopee": normalize_shopee,
    "tiktokshop": normalize_tiktokshop,
    "guardian_ecom": normalize_guardian_ecom,
    "chat": normalize_chat,
    "competitor": normalize_competitor,
    "threads": normalize_threads,
}


def normalize(source: str, raw_payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize a raw CSV payload from a simulation source into a unified
    VoC feedback dict ready for the insight pipeline.

    Parameters
    ----------
    source : str
        Simulation source name (one of the 6 configured sources).
    raw_payload : dict
        Raw CSV row as a dict (as stored in landing.db raw_events.payload).

    Returns
    -------
    dict
        Unified feedback dict with brand, text, data_origin, and metadata
        populated. Can be passed directly to run_pipeline_with_graph().
    """
    fn = _NORMALIZERS.get(source)
    if fn is None:
        raise ValueError(
            f"Unknown simulation source: {source!r}. "
            f"Expected one of: {', '.join(sorted(_NORMALIZERS))}"
        )
    return fn(raw_payload)
