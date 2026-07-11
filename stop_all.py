"""Stop all running VoC system processes."""
import os, signal, sys
from pathlib import Path

pid_file = Path(__file__).resolve().parent / "data" / "running_pids.txt"

if not pid_file.exists():
    print("No running_pids.txt found. Trying to kill by port...")
    import subprocess
    ports = [8101, 8102, 8103, 8104, 8105, 8106, 8000, 9000]
    for port in ports:
        try:
            result = subprocess.run(
                f'netstat -ano | findstr ":{port} "',
                shell=True, capture_output=True, text=True
            )
            for line in result.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 5:
                    pid = parts[-1]
                    if pid.isdigit():
                        os.kill(int(pid), signal.SIGTERM)
                        print(f"  Killed PID {pid} on port {port}")
        except Exception as e:
            print(f"  Port {port}: {e}")
    sys.exit(0)

pids = []
with open(pid_file) as f:
    for line in f:
        parts = line.strip().split("\t")
        if parts:
            pids.append((int(parts[0]), parts[1] if len(parts) > 1 else "?", parts[2] if len(parts) > 2 else "?"))

for pid, kind, name in pids:
    try:
        os.kill(pid, signal.SIGTERM)
        print(f"  Stopped [{pid}] {kind}:{name}")
    except OSError:
        print(f"  Already dead [{pid}] {kind}:{name}")

pid_file.unlink()
print("All processes stopped.")
