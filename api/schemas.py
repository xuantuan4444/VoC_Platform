from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agents.common import load_taxonomy


ALLOWED_SOURCES = {
    "shopee", "lazada", "tiktokshop", "grabmart", "guardian_ecom",
    "social_facebook", "community_webtretho", "competitor_hasaki", "competitor_watsons",
    "live_chat", "call_center", "cskh_ticket",
}
ALLOWED_CATEGORIES = set(load_taxonomy().get("product_categories", []))


class TranscriptTurn(BaseModel):
    model_config = ConfigDict(extra="allow")
    turn: int
    role: str
    text: str = Field(min_length=1)
    timestamp_offset_sec: int | float | None = None


class FeedbackIn(BaseModel):
    """Unified API contract for flat feedback and multi-turn conversations."""
    model_config = ConfigDict(
        extra="allow",
        json_schema_extra={
            "examples": [{
                "feedback_id": "fb_api_001",
                "source": "shopee",
                "channel_type": "review",
                "timestamp": "2026-07-09T12:00:00+07:00",
                "product_category": "chăm sóc da",
                "raw_text": "Đơn giao trễ ba ngày và chưa có cập nhật.",
                "rating": 2,
                "data_origin": "ingested",
            }]
        },
    )

    feedback_id: str | None = None
    source: str
    channel_type: str
    timestamp: str
    product_category: str
    raw_text: str | None = None
    transcript: list[TranscriptTurn] | None = None
    rating: int | float | None = None
    data_origin: str = "ingested"

    @field_validator("source")
    @classmethod
    def valid_source(cls, value: str) -> str:
        if value not in ALLOWED_SOURCES:
            raise ValueError(f"source must be one of {sorted(ALLOWED_SOURCES)}")
        return value

    @field_validator("product_category")
    @classmethod
    def valid_category(cls, value: str) -> str:
        if value not in ALLOWED_CATEGORIES:
            raise ValueError(f"product_category must match taxonomy: {sorted(ALLOWED_CATEGORIES)}")
        return value

    @field_validator("timestamp")
    @classmethod
    def valid_timestamp(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("timestamp must be ISO 8601") from exc
        if parsed.tzinfo is None:
            raise ValueError("timestamp must include timezone")
        return value

    @field_validator("rating")
    @classmethod
    def valid_rating(cls, value: int | float | None) -> int | float | None:
        if value is not None and not 1 <= float(value) <= 5:
            raise ValueError("rating must be between 1 and 5")
        return value

    @model_validator(mode="after")
    def has_customer_content(self) -> "FeedbackIn":
        if not (self.raw_text and self.raw_text.strip()) and not self.transcript:
            raise ValueError("raw_text or transcript is required")
        return self


class IngestEnvelope(BaseModel):
    feedbacks: list[FeedbackIn] = Field(min_length=1, max_length=1000)

    @model_validator(mode="before")
    @classmethod
    def accept_single_list_or_envelope(cls, value: Any) -> Any:
        if isinstance(value, list):
            return {"feedbacks": value}
        if isinstance(value, dict) and "feedbacks" not in value and value.get("source"):
            return {"feedbacks": [value]}
        return value


class AlertStatusUpdate(BaseModel):
    status: str

    @field_validator("status")
    @classmethod
    def valid_status(cls, value: str) -> str:
        if value not in {"open", "acknowledged", "resolved"}:
            raise ValueError("status must be open, acknowledged, or resolved")
        return value


class IngestResponse(BaseModel):
    run_id: str
    received: int
    inserted: int
    duplicates: int
    cumulative_feedback_count: int
    analysis_as_of: str
    window_start: str
    execution_engine: str
    errors: list[dict[str, str]]
    result: dict[str, Any]
