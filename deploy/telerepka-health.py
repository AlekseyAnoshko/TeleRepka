"""Probe TeleRepka components and optionally restart just the failed unit."""

import json
import os
import pwd
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from telerepka_telemetry import BOOT_ID, emit, heartbeat, process_sample, read

STATE = Path("/run/telerepka-health/state.json")
OWNER = "aaf"
THRESHOLD = 3
COOLDOWN = 120
WINDOW = 900
START_GRACE = 90
RECOVERY_UNITS = {
    "flask": "lab-hub-kiosk.service",
    "chromium": "telerepka-chromium.service",
    "xorg": "gdm.service",
}


def command(*args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=8 if "--browser-probe" in args else 3, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def user_command(*args):
    user = pwd.getpwnam(OWNER)
    return command("setpriv", f"--reuid={user.pw_uid}", f"--regid={user.pw_gid}",
                   "--init-groups", "env", f"HOME={user.pw_dir}", f"USER={OWNER}",
                   f"XDG_RUNTIME_DIR=/run/user/{user.pw_uid}", *args)


def get(path, port):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as response:
        return response.read(65536)


def probe_flask():
    try:
        return get("/healthz", 5000) == b"ok\n"
    except (OSError, ValueError):
        return False


def probe_browser_locally():
    import websocket

    ws = None
    try:
        browser = json.loads(get("/json/version", 9222))
        pages = json.loads(get("/json/list", 9222))
        tab = next((p for p in pages if p.get("type") == "page"), None)
        if tab is None:
            return False, browser.get("Browser")
        url = tab["webSocketDebuggerUrl"]
        if not url.startswith("ws://127.0.0.1:9222/devtools/page/"):
            return False, browser.get("Browser")
        ws = websocket.create_connection(url, timeout=2, origin="http://127.0.0.1:9222")
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": "1"}}))
        reply = json.loads(ws.recv())
        return reply.get("id") == 1 and "result" in reply, browser.get("Browser")
    except (OSError, ValueError, TypeError, KeyError, websocket.WebSocketException):
        return False, None
    finally:
        if ws is not None:
            ws.shutdown()


def probe_browser():
    output = user_command("/home/aaf/git/TeleRepka/.venv/bin/python", "-B",
                          __file__, "--browser-probe")
    if output is None:
        return False, None
    try:
        return tuple(json.loads(output))
    except (ValueError, TypeError):
        return False, None


def probe_xorg():
    uid = pwd.getpwnam(OWNER).pw_uid
    output = user_command("env", "DISPLAY=:0", f"XAUTHORITY=/run/user/{uid}/gdm/Xauthority",
                          "xrandr", "--current")
    result = {"available": output is not None, "mode": None}
    if output:
        result["mode"] = next((line.split()[0] for line in output.splitlines()
                               if "*" in line and line[:1].isspace()), None)
    return result


def recover(component):
    unit = RECOVERY_UNITS[component]
    if component == "chromium":
        return user_command("systemctl", "--user", "--no-block", "restart", unit) is not None
    return command("systemctl", "--no-block", "restart", unit) is not None


def load_state():
    try:
        state = json.loads(STATE.read_text())
        if state.get("boot_id") == BOOT_ID:
            return state
    except (OSError, ValueError):
        pass
    return {"boot_id": BOOT_ID, "failures": {}, "actions": {}}


def save_state(state):
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state))
    temporary.replace(STATE)


def vpn_status():
    helper = Path("/usr/local/lib/telerepka/vpn/status.py")
    if not helper.is_file():
        return None
    output = command("/usr/bin/python3", "-B", str(helper))
    try:
        return json.loads(output) if output is not None else {"state": "unknown"}
    except ValueError:
        return {"state": "unknown"}


def main():
    state = load_state()
    now = time.monotonic()
    xorg = probe_xorg()
    flask = probe_flask()
    browser, version = probe_browser()
    probes = {"flask": flask, "xorg": xorg["available"], "chromium": browser}
    monitor_state = {"flask": flask, "xorg": xorg["available"],
                     "chromium": browser if xorg["available"] and flask else None}
    allowed = set(os.getenv("TELEREPKA_HEALTH_RECOVER", "").split(","))
    for component, ok in monitor_state.items():
        previous = state.get("probes", {}).get(component)
        if previous != ok:
            emit("transition", component=component, available=ok)
        failures = state["failures"].get(component, 0) + 1 if ok is False else 0
        state["failures"][component] = failures
        actions = [t for t in state["actions"].get(component, []) if now - t < WINDOW]
        state["actions"][component] = actions
        if (component in allowed and now >= START_GRACE and failures >= THRESHOLD
                and len(actions) < 2 and (not actions or now - actions[-1] >= COOLDOWN)):
            actions.append(now)
            state["failures"][component] = 0
            save_state(state)
            emit("recovery", component=component, queued=recover(component), attempts=len(actions))
        elif failures == THRESHOLD:
            emit("failure_confirmed", component=component, recovery_enabled=component in allowed)
    state["probes"] = monitor_state
    if now - state.get("last_heartbeat", -60) >= 60:
        flask_pid = command("systemctl", "show", "-p", "MainPID", "--value", RECOVERY_UNITS["flask"])
        browser_pid = user_command("systemctl", "--user", "show", "-p", "MainPID", "--value",
                                   RECOVERY_UNITS["chromium"])
        sensors = {}
        for name in ("bme280", "mhz19b"):
            path = f"/run/telerepka-sensors/{name}.json"
            try:
                snapshot = json.loads(read(path))
                sensors[name] = {"age_s": round(now - snapshot["observed_at"], 1),
                                 "failures": snapshot["failures"]}
            except (ValueError, KeyError, TypeError):
                sensors[name] = None
        heartbeat(state, probes=probes, display=xorg, chromium=version, sensors=sensors,
                  vpn=vpn_status(),
                  flask_process=process_sample((flask_pid or "").strip()),
                  chromium_process=process_sample((browser_pid or "").strip()))
        state["last_heartbeat"] = now
    save_state(state)


if __name__ == "__main__":
    if sys.argv[1:] == ["--browser-probe"]:
        print(json.dumps(probe_browser_locally()))
    else:
        main()
