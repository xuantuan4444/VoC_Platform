from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "data"

GUARDIAN_SOURCES = {
    "shopee",
    "lazada",
    "tiktokshop",
    "grabmart",
    "guardian_ecom",
    "social_facebook",
    "community_webtretho",
    "live_chat",
    "call_center",
    "cskh_ticket",
}


def configure_stdout_utf8() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass


configure_stdout_utf8()


def load_env() -> None:
    """Load simple KEY=VALUE pairs without requiring python-dotenv."""
    candidates = [ROOT_DIR / ".env", ROOT_DIR / ".env" / ".env"]
    for path in candidates:
        if not path.is_file():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_json(path: Path, default: Any) -> Any:
    if not path.exists() or path.stat().st_size == 0:
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def load_taxonomy() -> dict[str, list[str]]:
    return load_json(DATA_DIR / "taxonomy.json", {})


def parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def feedback_text(feedback: dict[str, Any]) -> str:
    if feedback.get("raw_text"):
        return str(feedback["raw_text"])
    transcript = feedback.get("transcript") or []
    customer_turns = [
        str(turn.get("text", ""))
        for turn in transcript
        if str(turn.get("role", "")).lower() == "customer"
    ]
    return " ".join(customer_turns).strip()


def source_to_brand(source: str | None) -> str:
    source = source or ""
    if source == "competitor_hasaki":
        return "Hasaki"
    if source == "competitor_watsons":
        return "Watsons"
    return "Guardian"


def normalize_feedback(feedback: dict[str, Any], data_origin: str) -> dict[str, Any]:
    normalized = dict(feedback)
    source = normalized.get("source")
    normalized["brand"] = source_to_brand(source)
    normalized["data_origin"] = data_origin
    normalized["text"] = feedback_text(normalized)
    normalized.setdefault("metadata", {})
    return normalized


def load_demo_feedbacks(limit: int | None = None) -> list[dict[str, Any]]:
    """Load local demo data and avoid double-counting competitor reviews."""
    synthetic = load_json(DATA_DIR / "synthetic_reviews.json", [])
    conversations = load_json(DATA_DIR / "synthetic_conversations.json", [])
    competitor_real = load_json(DATA_DIR / "competitor_reviews_real.json", [])
    use_real_competitors = bool(competitor_real)

    feedbacks: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def add_many(items: list[dict[str, Any]], origin: str, skip_synthetic_competitors: bool = False) -> None:
        for item in items:
            source = item.get("source")
            if skip_synthetic_competitors and source in {"competitor_hasaki", "competitor_watsons"}:
                continue
            feedback_id = str(item.get("feedback_id", ""))
            if feedback_id and feedback_id in seen_ids:
                continue
            if feedback_id:
                seen_ids.add(feedback_id)
            feedbacks.append(normalize_feedback(item, origin))

    add_many(synthetic, "synthetic", skip_synthetic_competitors=use_real_competitors)
    add_many(competitor_real, "real")
    add_many(conversations, "synthetic")

    feedbacks.sort(key=lambda item: item.get("timestamp") or "")
    if limit is not None:
        feedbacks = feedbacks[:limit]
    return feedbacks


def sentiment_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    counts = Counter(item.get("overall_sentiment") or item.get("sentiment", "neutral") for item in items)
    return {
        "positive": int(counts.get("positive", 0)),
        "neutral": int(counts.get("neutral", 0)),
        "negative": int(counts.get("negative", 0)),
    }


def topic_names(topic_result: dict[str, Any]) -> list[str]:
    """Extract flat topic name list from structured topic output.

    Handles both legacy format (list of strings) and new format (list of dicts
    with 'topic' key).
    """
    topics = topic_result.get("topics") or []
    if not topics:
        return ["chất lượng sản phẩm"]
    if isinstance(topics[0], str):
        return topics
    return [t.get("topic", "chất lượng sản phẩm") for t in topics if isinstance(t, dict)]


def bounded_sample(items: list[Any], limit: int) -> list[Any]:
    return list(items[:limit])


def extract_json_object(text: str) -> dict[str, Any] | None:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(r"```$", "", text).strip()
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not match:
        return None
    try:
        value = json.loads(match.group(0))
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        return None


class DeepSeekClient:
    """Small OpenAI-compatible LLM client (supports DeepSeek & Qwen).

    Provider is selected via VOC_LLM_PROVIDER env var:
      - "deepseek" (default) → DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL / DEEPSEEK_MODEL
      - "qwen"              → QWEN_API_KEY   / QWEN_BASE_URL   / QWEN_MODEL

    LLM calls are disabled unless VOC_USE_LLM=true and the chosen provider's
    API key is set.
    """

    def __init__(self, model: str, temperature: float = 0.0) -> None:
        load_env()
        provider = os.getenv("VOC_LLM_PROVIDER", "deepseek").strip().lower()

        if provider == "qwen":
            self.api_key = os.getenv("QWEN_API_KEY", "")
            self.base_url = os.getenv("QWEN_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1").rstrip("/")
            self.model = os.getenv("QWEN_MODEL", model)
        else:
            self.api_key = os.getenv("DEEPSEEK_API_KEY", "")
            self.base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
            self.model = os.getenv("DEEPSEEK_MODEL", model)

        self.temperature = temperature
        self.enabled = bool(self.api_key) and os.getenv("VOC_USE_LLM", "").lower() in {"1", "true", "yes"}

    def complete_json(self, system_prompt: str, user_prompt: str, timeout_sec: int | None = None) -> dict[str, Any] | None:
        if timeout_sec is None:
            timeout_sec = int(os.getenv("VOC_LLM_TIMEOUT", "60"))
        if not self.enabled:
            return None

        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
        }
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        debug = os.getenv("VOC_DEBUG", "").lower() in {"1", "true", "yes", "on"}
        t0 = time.perf_counter()
        if debug:
            print(
                f"[DEBUG {time.strftime('%H:%M:%S')}] LLM START model={self.model} "
                f"timeout={timeout_sec}s system_chars={len(system_prompt)} user_chars={len(user_prompt)}",
                file=sys.stderr,
                flush=True,
            )
        try:
            with urllib.request.urlopen(request, timeout=timeout_sec) as response:
                body = json.loads(response.read().decode("utf-8"))
            if debug:
                print(
                    f"[DEBUG {time.strftime('%H:%M:%S')}] LLM HTTP OK elapsed={time.perf_counter() - t0:.3f}s",
                    file=sys.stderr,
                    flush=True,
                )
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            if debug:
                print(
                    f"[DEBUG {time.strftime('%H:%M:%S')}] LLM FALLBACK elapsed={time.perf_counter() - t0:.3f}s "
                    f"type={type(exc).__name__} error={exc}",
                    file=sys.stderr,
                    flush=True,
                )
            return None

        content = (
            body.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )
        parsed = extract_json_object(content)
        if debug:
            print(
                f"[DEBUG {time.strftime('%H:%M:%S')}] LLM PARSE "
                f"status={'ok' if parsed is not None else 'none'} content_chars={len(content)}",
                file=sys.stderr,
                flush=True,
            )
        return parsed
