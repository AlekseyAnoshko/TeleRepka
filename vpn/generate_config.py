#!/usr/bin/env python3
"""Translate one VLESS URI without ever reporting credentials or endpoint values."""

import base64
import binascii
import grp
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

KEY = Path("/etc/telerepka/vpn/vless.key")
RUNTIME = Path("/run/telerepka-vpn")
STATUS = Path("/run/telerepka-vpn-status")
BINARY = "/usr/local/bin/sing-box"
FINGERPRINTS = {"chrome", "firefox", "edge", "safari", "360", "qq", "ios", "android",
                "random", "randomized"}
PARAMETERS = {"type", "security", "encryption", "flow", "sni", "fp", "pbk", "sid",
              "host", "path", "serviceName", "mode", "headerType", "alpn", "allowInsecure"}


class InvalidConfig(ValueError):
    """Only public, fixed diagnostic messages."""


def reject(message):
    raise InvalidConfig(message)


def hostname(value):
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        ascii_name = value.encode("idna").decode("ascii")
        if not re.fullmatch(r"(?=.{1,253}$)[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?"
                            r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?)*\.?", ascii_name):
            reject("invalid hostname")
        if any(len(label) > 63 for label in ascii_name.rstrip(".").split(".")):
            reject("invalid hostname")
        return ascii_name


def query_parameters(query):
    values = {}
    for name, value in parse_qsl(query, keep_blank_values=True, strict_parsing=True,
                                 errors="strict", max_num_fields=32):
        if name not in PARAMETERS or name in values:
            reject("unsupported or repeated query parameter")
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            reject("control character in query parameter")
        values[name] = value
    return values


def tls_config(params, security, server):
    if security == "none":
        if params.keys() & {"sni", "fp", "alpn", "pbk", "sid"}:
            reject("TLS parameters require TLS or REALITY")
        return None
    tls = {"enabled": True, "server_name": hostname(params.get("sni", server)), "insecure": False}
    if "alpn" in params:
        protocols = params["alpn"].split(",")
        if not all(re.fullmatch(r"[A-Za-z0-9./_-]{1,32}", item) for item in protocols):
            reject("invalid ALPN")
        tls["alpn"] = protocols
    fingerprint = params.get("fp")
    if fingerprint is not None or security == "reality":
        if fingerprint not in FINGERPRINTS:
            reject("unsupported or missing fingerprint")
        tls["utls"] = {"enabled": True, "fingerprint": fingerprint}
    if security == "reality":
        public_key, short_id = params.get("pbk", ""), params.get("sid", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}=?", public_key):
            reject("invalid REALITY public key")
        if len(base64.urlsafe_b64decode(public_key.rstrip("=") + "=")) != 32:
            reject("invalid REALITY public key")
        if not re.fullmatch(r"(?:[0-9a-fA-F]{2}){0,8}", short_id):
            reject("invalid REALITY short ID")
        tls["reality"] = {"enabled": True, "public_key": public_key.rstrip("="),
                          "short_id": short_id.lower()}
    elif params.keys() & {"pbk", "sid"}:
        reject("REALITY parameters require REALITY")
    return tls


def transport_config(params, transport):
    allowed = {"tcp": {"headerType"}, "raw": {"headerType"},
               "ws": {"path", "host"}, "grpc": {"serviceName", "mode"}}[transport]
    if (params.keys() & {"headerType", "path", "host", "serviceName", "mode"}) - allowed:
        reject("parameter incompatible with transport")
    if transport in {"tcp", "raw"}:
        if params.get("headerType", "none") != "none":
            reject("unsupported TCP header type")
        return None
    if transport == "ws":
        path = params.get("path", "/")
        if not path.startswith("/"):
            reject("invalid WebSocket path")
        result = {"type": "ws", "path": path}
        if "host" in params:
            result["headers"] = {"Host": hostname(params["host"])}
        return result
    if params.get("mode", "gun") != "gun":
        reject("unsupported gRPC mode")
    service = params.get("serviceName", "")
    if not re.fullmatch(r"[A-Za-z0-9_./-]*", service):
        reject("invalid gRPC service name")
    return {"type": "grpc", "service_name": service}


def parse_vless(uri):
    if re.search(r"\s|[\x00-\x1f\x7f]|%(?![0-9a-fA-F]{2})", uri):
        reject("invalid VLESS URI encoding")
    parts = urlsplit(uri)
    if parts.scheme != "vless" or not parts.username or parts.password is not None or parts.path:
        reject("invalid VLESS URI structure")
    credential = str(uuid.UUID(unquote(parts.username, errors="strict")))
    if not parts.hostname or not parts.port:
        reject("missing endpoint")
    server = hostname(unquote(parts.hostname, errors="strict"))
    params = query_parameters(parts.query)
    transport, security = params.get("type", "tcp"), params.get("security", "none")
    if transport not in {"tcp", "raw", "ws", "grpc"} or security not in {"none", "tls", "reality"}:
        reject("unsupported transport or security type")
    if params.get("encryption", "none") != "none":
        reject("unsupported VLESS encryption")
    if params.get("allowInsecure", "0") not in {"0", "false"}:
        reject("TLS verification cannot be disabled")
    outbound = {"type": "vless", "tag": "vless", "server": server,
                "server_port": parts.port, "uuid": credential,
                "domain_resolver": "system"}
    if "flow" in params:
        flow = params["flow"]
        if flow and (flow != "xtls-rprx-vision" or transport not in {"tcp", "raw"}
                     or security == "none"):
            reject("unsupported XTLS flow or transport")
        if flow:
            outbound["flow"] = flow
    tls = tls_config(params, security, server)
    if tls:
        outbound["tls"] = tls
    transport_options = transport_config(params, transport)
    if transport_options:
        outbound["transport"] = transport_options
    return {"log": {"disabled": True},
            "dns": {"servers": [{"type": "local", "tag": "system"}]},
            "inbounds": [{"type": "mixed", "listen": "127.0.0.1", "listen_port": 10808,
                          "set_system_proxy": False}],
            "outbounds": [outbound], "route": {"final": "vless"}}


def read_key():
    try:
        fd = os.open(KEY, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return ""
    with os.fdopen(fd, "rb") as stream:
        mode = os.fstat(stream.fileno())
        if mode.st_uid != 0 or not stat.S_ISREG(mode.st_mode) or stat.S_IMODE(mode.st_mode) != 0o600:
            reject("key must be a root-owned regular file with mode 0600")
        raw = stream.read(16385)
        if len(raw) > 16384:
            reject("key file too large")
        return raw.decode().strip()


def write_status(status):
    with tempfile.NamedTemporaryFile(dir=STATUS.parent, prefix=".telerepka-vpn-status-",
                                     mode="w", delete=False) as stream:
        path = Path(stream.name)
        try:
            stream.write(status + "\n")
            stream.flush()
            path.chmod(0o644)
            path.replace(STATUS)
        finally:
            path.unlink(missing_ok=True)


def run():
    config = RUNTIME / "config.json"
    try:
        RUNTIME.mkdir(mode=0o750, exist_ok=True)
        group = grp.getgrnam("telerepka-vpn").gr_gid
        os.chown(RUNTIME, 0, group)
        RUNTIME.chmod(0o750)
        config.unlink(missing_ok=True)
        key = read_key()
        if not key:
            write_status("key_missing")
            return 1
        payload = parse_vless(key)
        with tempfile.NamedTemporaryFile(dir=RUNTIME, mode="w", delete=False) as stream:
            path = Path(stream.name)
            try:
                json.dump(payload, stream)
                stream.flush()
                subprocess.run([BINARY, "check", "-c", str(path)], check=True, timeout=10,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
                os.chown(path, 0, group)
                path.chmod(0o640)
                path.replace(config)
            finally:
                path.unlink(missing_ok=True)
        write_status("configured")
        return 0
    except InvalidConfig as exc:
        print(f"VPN configuration rejected: {exc}", file=sys.stderr)
    except (OSError, ValueError, KeyError, binascii.Error, subprocess.SubprocessError):
        print("VPN configuration rejected: invalid VLESS URI or sing-box validation failed",
              file=sys.stderr)
    write_status("configuration_error")
    return 1


if __name__ == "__main__":
    sys.exit(run())
