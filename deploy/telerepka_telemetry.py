"""Write bounded, local TeleRepka telemetry to journald."""

import json
import re
import subprocess
import time
from pathlib import Path

BOOT_ID = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
GPU_EVENTS = re.compile(r"INSTR_INVALID_PC|js fault|gpu.*(fault|hang|reset|timeout)", re.I)


def emit(event, **fields):
    print(json.dumps({
        "event": event, "boot_id": BOOT_ID,
        "realtime": round(time.time(), 3), "monotonic": round(time.monotonic(), 3),
        **fields,
    }, separators=(",", ":")), flush=True)


def read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def kernel_sample(state):
    try:
        result = subprocess.run([
            "journalctl", "-k", "-b", "-n", "16", "--no-pager", "-o", "json",
            "-g", r"INSTR_INVALID_PC|js fault|GPU.*(fault|hang|reset|timeout)|EVENT=(plugin|plugout)",
        ], capture_output=True, text=True, timeout=3)
        if result.returncode == 1 and not result.stdout and not result.stderr:
            return {"gpu": 0, "hdmi": 0}
        result.check_returncode()
        latest = state.get("kernel_latest", 0)
        newest = latest
        counts = {"gpu": 0, "hdmi": 0}
        for line in result.stdout.splitlines():
            item = json.loads(line)
            stamp = int(item["__MONOTONIC_TIMESTAMP"])
            if stamp > latest:
                kind = "gpu" if GPU_EVENTS.search(item["MESSAGE"]) else "hdmi"
                counts[kind] += 1
                newest = max(stamp, newest)
        state["kernel_latest"] = newest
        return counts
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None


def process_sample(pid):
    if not pid or pid == "0":
        return {}
    status = read(f"/proc/{pid}/status")
    rss = re.search(r"^VmRSS:\s+(\d+)", status, re.M)
    try:
        descriptors = len(list(Path(f"/proc/{pid}/fd").iterdir()))
    except OSError:
        descriptors = None
    return {"pid": pid, "rss_kib": int(rss[1]) if rss else None, "fd": descriptors}


def heartbeat(state, **fields):
    memory = {
        line.split(":")[0]: int(line.split()[1])
        for line in read("/proc/meminfo").splitlines()
        if line.startswith(("MemAvailable:", "SwapFree:"))
    }
    temperatures = {
        read(zone / "type"): read(zone / "temp")
        for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*"))[:8]
    }
    emit("heartbeat", kernel_sample=kernel_sample(state),
         memory_kib=memory, temperatures_millic=temperatures,
         load=read("/proc/loadavg").split()[:3],
         pressure={name: read(f"/proc/pressure/{name}") for name in ("cpu", "memory", "io")},
         **fields)
