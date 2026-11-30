"""Report VPN state without reading the key or testing remote connectivity."""

import json
import socket
import subprocess
from pathlib import Path

KEY = Path("/etc/telerepka/vpn/vless.key")
STATUS = Path("/run/telerepka-vpn-status")


def status():
    try:
        unit = subprocess.run(
            ["systemctl", "show", "telerepka-vpn.service", "-p", "ActiveState", "--value"],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        unit = "unknown"
    try:
        marker = STATUS.read_text().strip()
    except OSError:
        marker = ""
    try:
        key_present = KEY.stat().st_size > 0
    except FileNotFoundError:
        key_present = False
    except OSError:
        key_present = None
    if unit == "active":
        state = "running"
    elif key_present is False or (key_present is None and marker == "key_missing"):
        state = "key_missing"
    elif marker == "configuration_error":
        state = "configuration_error"
    else:
        state = "stopped"
    try:
        with socket.create_connection(("127.0.0.1", 10808), timeout=0.3):
            proxy_available = True
    except OSError:
        proxy_available = False
    return {"state": state, "unit": unit, "local_proxy_available": proxy_available,
            "remote_connection": "not_tested"}


if __name__ == "__main__":
    print(json.dumps(status(), separators=(",", ":")))
