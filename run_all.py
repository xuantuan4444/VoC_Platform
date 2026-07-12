"""Launch full VoC simulation + scheduled batch analysis system.

Starts:
  1. 6 platform mock servers (ports 8101-8106)
  2. 6 CSV producers (push data to platform servers)
  3. Crawler (collect platform records -> landing.db)
  4. Optional process scheduler (periodic LangGraph batch, independent from crawler)
  5. Simulation Monitor web UI (port 9000)
  6. VoC Dashboard API (port 8000)

Usage:
    python run_all.py                         # full system, process after previous run + 30s
    python run_all.py --process-interval 300  # process after previous run + 300s
    python run_all.py --once                  # poll once, run one batch bridge pass
    python run_all.py --no-bridge             # ingestion only, no LangGraph pipeline
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


DEMO_PLATFORM_SEED_COUNTS = {
    "shopee": 8,
    "tiktokshop": 8,
    "guardian_ecom": 7,
    "chat": 7,
    "competitor": 7,
    "threads": 7,
}
DEMO_LANDING_SEED_COUNTS = {
    "shopee": 2,
    "tiktokshop": 2,
    "guardian_ecom": 1,
    "chat": 1,
    "competitor": 1,
    "threads": 1,
}


def bootstrap_demo_initial_state() -> None:
    """Seed a clean simulation to start with 44 platform records and 36 backlog.

    The monitor computes:
        Current backlog = platform_records - landing_records
    Therefore seed 44 platform records and 8 landing records.
    Existing runtime data is never overwritten; this only runs on an empty reset.
    """
    from simulation.config import get_source
    from simulation.producers.engine import external_id, read_csv_rows
    from simulation.storage import LandingStore, PlatformStore, SimulationStateStore, utc_now

    landing = LandingStore()
    state = SimulationStateStore()
    platform_total = 0
    for source in DEMO_PLATFORM_SEED_COUNTS:
        platform_total += int(PlatformStore(source).metadata().get("stored_records", 0))
    landing_total = int(landing.totals().get("records", 0))
    if platform_total or landing_total:
        print(f"Demo bootstrap skipped: platform_records={platform_total}, landing_records={landing_total}")
        return

    seeded_platform = 0
    seeded_landing = 0
    for source, platform_count in DEMO_PLATFORM_SEED_COUNTS.items():
        config = get_source(source)
        rows = read_csv_rows(config.csv_path)
        selected = rows[:platform_count]
        events = []
        for index, row in enumerate(selected):
            events.append({
                "external_id": external_id(config, row, index),
                "source_created_at": row.get(config.timestamp_column) if config.timestamp_column else utc_now(),
                "raw_payload": row,
            })
        store = PlatformStore(source)
        if events:
            store.ingest(events)
            seeded_platform += len(events)

        landing_count = min(DEMO_LANDING_SEED_COUNTS.get(source, 0), len(events))
        if landing_count:
            page = store.page(after_cursor=0, limit=landing_count)
            landing.save_page(source, list(page.get("items") or []), int(page.get("next_cursor", 0)))
            seeded_landing += landing_count

        state.update_producer(
            source,
            row_index=len(events),
            emitted_count=len(events),
            total_rows=len(rows),
            status="running" if len(events) < len(rows) else "completed",
            interval_seconds=config.producer_interval_seconds,
            last_emit_at=utc_now() if events else None,
            last_error=None,
        )
        state.set_control(source, producer_interval_seconds=config.producer_interval_seconds, crawler_poll_seconds=config.crawler_poll_seconds)

    print(f"Demo bootstrap seeded: platform_records={seeded_platform}, landing_records={seeded_landing}, current_backlog={seeded_platform - seeded_landing}")


def _stream_output(proc: subprocess.Popen, name: str) -> None:
    """Forward a subprocess' stdout without blocking the main supervisor loop."""
    if proc.stdout is None:
        return
    for line in proc.stdout:
        print(f"[{name}] {line}", end="", flush=True)


def _start_stream_thread(proc: subprocess.Popen, name: str) -> None:
    thread = threading.Thread(target=_stream_output, args=(proc, name), daemon=True)
    thread.start()


def start_server(name: str, port: int) -> subprocess.Popen:
    cmd = [
        sys.executable, "-m", "uvicorn",
        f"simulation.servers.{name}:app",
        "--host", "0.0.0.0",
        "--port", str(port),
        "--log-level", "warning",
    ]
    return subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start_producer(name: str) -> subprocess.Popen:
    cmd = [sys.executable, "-m", f"simulation.producers.{name}"]
    return subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start_crawler(once: bool) -> subprocess.Popen:
    cmd = [sys.executable, "-m", "simulation.crawler.service"]
    if once:
        cmd.append("--once")
    return subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )


def start_process_scheduler(interval_seconds: float) -> subprocess.Popen:
    """Start processor loop; countdown begins after each batch finishes."""
    runtime_dir = ROOT / "data" / "simulation"
    status_path = runtime_dir / "process_scheduler.json"
    control_path = runtime_dir / "process_control.json"
    pause_path = runtime_dir / "crawler_pause.json"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    control_path.write_text(json.dumps({"interval_seconds": interval_seconds}, ensure_ascii=False, indent=2), encoding="utf-8")
    code = f"""
import json
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from simulation.bridge import PipelineBridge

status_path = Path({str(status_path)!r})
control_path = Path({str(control_path)!r})
pause_path = Path({str(pause_path)!r})
interval = {interval_seconds!r}
bridge = PipelineBridge()

def now():
    return datetime.now(timezone.utc)

def iso(dt):
    return dt.isoformat()

def read_interval():
    global interval
    try:
        data = json.loads(control_path.read_text(encoding='utf-8'))
        value = float(data.get('interval_seconds', interval))
        if value >= 1:
            interval = value
    except Exception:
        pass
    return interval


def set_crawler_pause(paused, reason='processor'):
    payload = {{'paused': bool(paused), 'reason': reason, 'updated_at': iso(now())}}
    pause_path.parent.mkdir(parents=True, exist_ok=True)
    pause_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')

def write_status(payload):
    payload.setdefault('component', 'process_scheduler')
    payload['interval_seconds'] = interval
    payload['updated_at'] = iso(now())
    status_path.parent.mkdir(parents=True, exist_ok=True)
    status_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')

read_interval()
set_crawler_pause(False, 'scheduler_starting')
initial_next_run = now() + timedelta(seconds=interval)
initial_status = {{
    'status': 'sleeping',
    'crawler_paused': False,
    'last_started_at': None,
    'last_finished_at': None,
    'last_duration_seconds': None,
    'next_run_at': iso(initial_next_run),
    'last_result': None,
}}
write_status(initial_status)
while True:
    current_interval = read_interval()
    target = initial_next_run
    initial_status['interval_seconds'] = current_interval
    initial_status['next_run_at'] = iso(target)
    write_status(initial_status)
    remaining = (target - now()).total_seconds()
    if remaining <= 0:
        break
    time.sleep(min(1.0, remaining))

while True:
    started_wall = now()
    started_perf = time.monotonic()
    set_crawler_pause(True, 'processor_running')
    write_status({{'status': 'running', 'last_started_at': iso(started_wall), 'next_run_at': None, 'crawler_paused': True}})
    try:
        result = bridge.process_all_sources()
        elapsed = time.monotonic() - started_perf
        finished = now()
        current_interval = read_interval()
        next_run = finished + timedelta(seconds=current_interval)
        set_crawler_pause(False, 'processor_sleeping')
        status = {{
            'status': 'sleeping',
            'crawler_paused': False,
            'last_started_at': iso(started_wall),
            'last_finished_at': iso(finished),
            'last_duration_seconds': elapsed,
            'next_run_at': iso(next_run),
            'last_result': result,
        }}
        write_status(status)
        print(json.dumps(status, ensure_ascii=False), flush=True)
    except Exception as exc:
        elapsed = time.monotonic() - started_perf
        finished = now()
        current_interval = read_interval()
        next_run = finished + timedelta(seconds=current_interval)
        set_crawler_pause(False, 'processor_error')
        status = {{
            'status': 'error',
            'crawler_paused': False,
            'last_started_at': iso(started_wall),
            'last_finished_at': iso(finished),
            'last_duration_seconds': elapsed,
            'next_run_at': iso(next_run),
            'error': str(exc)[:500],
        }}
        write_status(status)
        print(json.dumps(status, ensure_ascii=False), flush=True)
    while True:
        current_interval = read_interval()
        target = finished + timedelta(seconds=current_interval)
        status['interval_seconds'] = current_interval
        status['next_run_at'] = iso(target)
        write_status(status)
        remaining = (target - now()).total_seconds()
        if remaining <= 0:
            break
        time.sleep(min(1.0, remaining))
"""
    return subprocess.Popen(
        [sys.executable, "-u", "-c", code],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch full VoC simulation + scheduled batch analysis system")
    parser.add_argument("--once", action="store_true", help="Run crawler once, run one bridge pass, then keep servers up")
    parser.add_argument("--no-bridge", action="store_true", help="Disable scheduled LangGraph pipeline bridge")
    parser.add_argument("--process-interval", type=float, default=300.0, help="Seconds to wait after each batch processing run finishes")
    parser.add_argument("--no-monitor", action="store_true", help="Skip simulation monitor UI")
    parser.add_argument("--no-voc-api", action="store_true", help="Skip VoC dashboard API")
    args = parser.parse_args()

    # Keep crawler and processor decoupled. The crawler only moves platform
    # records into landing.db. The scheduler runs process_all_sources() on its
    # own cadence after the previous processing run has completed.
    os.environ["VOC_BRIDGE_ENABLED"] = "false"
    os.environ.setdefault("SIMULATION_PRODUCER_INITIAL_DELAY", "true")
    os.environ.setdefault("SIMULATION_CRAWLER_INITIAL_DELAY", "true")

    sources = [
        ("shopee", 8101),
        ("tiktokshop", 8102),
        ("guardian_ecom", 8103),
        ("chat", 8104),
        ("competitor", 8105),
        ("threads", 8106),
    ]

    processes: list[subprocess.Popen] = []

    bootstrap_demo_initial_state()

    print("=" * 60)
    print("Starting 6 platform mock servers...")
    for name, port in sources:
        proc = start_server(name, port)
        processes.append(proc)
        print(f"  [{proc.pid}] {name:20s} -> http://localhost:{port}")
    print("Waiting for servers to be ready...")
    time.sleep(3)

    print("\nStarting 6 CSV producers...")
    for name, _ in sources:
        proc = start_producer(name)
        processes.append(proc)
        print(f"  [{proc.pid}] {name}")
    time.sleep(1)

    print("\nStarting crawler (bridge=OFF; processor has its own timer)...")
    crawler_proc = start_crawler(args.once)
    processes.append(crawler_proc)
    _start_stream_thread(crawler_proc, "crawler")
    print(f"  [{crawler_proc.pid}] simulation.crawler.service")

    if not args.once and not args.no_bridge:
        print(f"\nStarting process scheduler: next run = previous finish + {args.process_interval:g}s...")
        processor_proc = start_process_scheduler(args.process_interval)
        processes.append(processor_proc)
        _start_stream_thread(processor_proc, "processor")
        print(f"  [{processor_proc.pid}] PipelineBridge.process_all_sources()")

    if not args.no_monitor:
        monitor_cmd = [
            sys.executable, "-m", "uvicorn",
            "simulation.monitor.app:app",
            "--host", "0.0.0.0",
            "--port", "9000",
            "--log-level", "warning",
        ]
        monitor_proc = subprocess.Popen(monitor_cmd, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        processes.append(monitor_proc)
        print("\n  Simulation Monitor: http://localhost:9000")

    if not args.no_voc_api:
        voc_cmd = [sys.executable, "api/dashboard_api.py"]
        voc_proc = subprocess.Popen(voc_cmd, cwd=str(ROOT))
        processes.append(voc_proc)
        print("  VoC Dashboard:      http://localhost:8000")
        print("  VoC API docs:       http://localhost:8000/docs")

    print("\n" + "=" * 60)
    print("SYSTEM RUNNING ? Press Ctrl+C to stop all")
    print("=" * 60)

    try:
        if args.once:
            crawler_proc.wait(timeout=120)
            if not args.no_bridge:
                print("\nCrawler finished. Running one batch bridge pass...")
                from simulation.bridge import PipelineBridge

                result = PipelineBridge().process_all_sources()
                print(json.dumps(result, ensure_ascii=False, indent=2))
            print("\nOnce mode finished. Press Ctrl+C to stop servers/dashboard.")

        while True:
            if not args.once and crawler_proc.poll() is not None:
                print("Crawler exited; stopping supervisor.")
                break
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        for proc in processes:
            try:
                proc.terminate()
            except Exception:
                pass
        time.sleep(1)
        for proc in processes:
            try:
                proc.kill()
            except Exception:
                pass
        print("All processes stopped.")


if __name__ == "__main__":
    main()
