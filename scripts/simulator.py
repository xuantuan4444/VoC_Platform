from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from agents.common import load_demo_feedbacks


def _post_json(url: str, payload: Any, timeout_sec: int = 60) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout_sec) as response:
        return json.loads(response.read().decode("utf-8"))


def run_batch(url: str, limit: int | None) -> None:
    feedbacks = load_demo_feedbacks(limit=limit)
    response = _post_json(f"{url.rstrip('/')}/api/ingest", {"feedbacks": feedbacks})
    print(json.dumps({
        "received": response.get("received"),
        "inserted": response.get("inserted"),
        "duplicates": response.get("duplicates"),
        "cumulative_feedback_count": response.get("cumulative_feedback_count"),
        "errors": response.get("errors", []),
    }, ensure_ascii=False, indent=2))


def run_stream(url: str, limit: int | None, delay_sec: float, spike_delay_sec: float, chunk_size: int) -> None:
    feedbacks = load_demo_feedbacks(limit=limit)
    endpoint = f"{url.rstrip('/')}/api/ingest"
    for index in range(0, len(feedbacks), chunk_size):
        chunk = feedbacks[index : index + chunk_size]
        response = _post_json(endpoint, {"feedbacks": chunk})
        last_ts = chunk[-1].get("timestamp")
        print(
            f"pushed={len(chunk)} inserted={response.get('inserted')} "
            f"cumulative={response.get('cumulative_feedback_count')} "
            f"last_timestamp={last_ts} errors={len(response.get('errors', []))}"
        )
        sleep_for = spike_delay_sec if any(item.get("is_spike_event") for item in chunk) else delay_sec
        time.sleep(sleep_for)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Push local VoC demo data into the ingest API.")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="FastAPI base URL.")
    parser.add_argument("--limit", type=int, default=None, help="Limit feedback count.")
    parser.add_argument("--mode", choices=["batch", "stream"], default="batch", help="Batch sends all data once; stream sends chunks.")
    parser.add_argument("--delay", type=float, default=0.5, help="Delay between stream chunks.")
    parser.add_argument("--spike-delay", type=float, default=0.1, help="Delay when stream chunk contains spike events.")
    parser.add_argument("--chunk-size", type=int, default=50, help="Feedbacks per stream chunk.")
    args = parser.parse_args()

    try:
        if args.mode == "batch":
            run_batch(args.url, args.limit)
        else:
            run_stream(args.url, args.limit, args.delay, args.spike_delay, args.chunk_size)
    except urllib.error.URLError as exc:
        raise SystemExit(f"Cannot reach API at {args.url}: {exc}") from exc
