#!/usr/bin/env python3
"""Translate one VLESS URI without ever reporting credentials or endpoint values."""

import argparse
import base64
import binascii
import fcntl
import grp
import hashlib
import ipaddress
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from urllib.parse import parse_qsl, unquote, urlsplit

KEY = Path("/etc/telerepka/vpn/vless.key")
UPSTREAM_PROXY = Path("/etc/telerepka/vpn/upstream-http-proxy.conf")
UPSTREAM_BYPASS = Path("/etc/telerepka/vpn/upstream-bypass-domains.txt")
RUNTIME = Path("/run/telerepka-vpn")
STATUS = Path("/run/telerepka-vpn-status")
BINARY = "/usr/local/bin/sing-box"
CACHE_DIR = Path("/var/lib/telerepka-vpn")
CACHE = CACHE_DIR / "subscription.json"
MAX_RESPONSE = 1024 * 1024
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
    if parts.scheme != "vless" or not parts.username or parts.password is not None or parts.path not in {"", "/"}:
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


def read_upstream_proxy():
    """Optional root-owned HTTP CONNECT proxy; deliberately not the implicit environment."""
    try:
        fd = os.open(UPSTREAM_PROXY, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return ""
    with os.fdopen(fd, "rb") as stream:
        mode = os.fstat(stream.fileno())
        if mode.st_uid != 0 or not stat.S_ISREG(mode.st_mode) or stat.S_IMODE(mode.st_mode) != 0o600:
            reject("upstream proxy must be a root-owned regular file with mode 0600")
        raw = stream.read(1025)
        if len(raw) > 1024:
            reject("upstream proxy file too large")
        return raw.decode().strip()


def read_upstream_bypass():
    """Optional explicit suffix list; separate from internal DIRECT PAC zones."""
    try:
        fd = os.open(UPSTREAM_BYPASS, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return []
    with os.fdopen(fd, "rb") as stream:
        mode = os.fstat(stream.fileno())
        if mode.st_uid != 0 or not stat.S_ISREG(mode.st_mode) or stat.S_IMODE(mode.st_mode) != 0o600:
            reject("upstream bypass must be a root-owned regular file with mode 0600")
        raw = stream.read(8193)
        if len(raw) > 8192:
            reject("upstream bypass file too large")
    result = set()
    for line in raw.decode().splitlines():
        value = line.split("#", 1)[0].strip().lower().rstrip(".")
        if not value:
            continue
        value = hostname(value)
        try:
            ipaddress.ip_address(value)
        except ValueError:
            result.add(value)
        else:
            reject("upstream bypass must contain domain suffixes, not IP addresses")
    return sorted(result)


def apply_upstream_proxy(payload, url, bypass=()):
    """Add an explicit HTTP CONNECT detour to runtime only; keep cached VLESS intact."""
    if not url:
        return payload
    if any(c.isspace() or ord(c) < 32 for c in url):
        reject("invalid upstream proxy URL")
    try:
        parts = urlsplit(url)
        port = 80 if parts.port is None else parts.port
    except ValueError:
        reject("invalid upstream proxy URL")
    if (parts.scheme != "http" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.path not in ("", "/")
            or parts.query or parts.fragment or not 1 <= port <= 65535):
        reject("upstream proxy must be an unauthenticated HTTP URL")
    payload = json.loads(serialized(payload))
    outbound = next((o for o in payload["outbounds"] if o.get("type") == "vless"), None)
    if outbound is None or outbound.get("detour") or any(o.get("tag") == "upstream-http" for o in payload["outbounds"]):
        reject("unexpected VLESS outbound configuration")
    outbound["detour"] = "upstream-http"
    outbound.pop("domain_resolver", None)
    payload["outbounds"].append({
        "type": "http", "tag": "upstream-http",
        "server": hostname(parts.hostname), "server_port": port,
        "domain_resolver": "system",
    })
    if bypass:
        normalized = sorted({hostname(x.lower().rstrip(".")) for x in bypass})
        rule = {"domain": normalized, "domain_suffix": ["." + x for x in normalized],
                "action": "route", "outbound": "upstream-http"}
        payload["route"]["rules"] = [rule, *payload["route"].get("rules", [])]
    return payload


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


def https_url(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None
            or any(char.isspace() or ord(char) < 32 for char in url)):
        reject("invalid HTTPS subscription URL")
    return parts._replace(fragment="").geturl()


class HTTPSRedirect(HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return super().redirect_request(request, fp, code, msg, headers, https_url(newurl))


@contextmanager
def deadline(seconds):
    def expired(signum, frame):
        raise TimeoutError("operation deadline exceeded")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def fetch_subscription(url):
    opener = build_opener(ProxyHandler(), HTTPSRedirect())
    request = Request(https_url(url), headers={"Accept": "text/plain, application/octet-stream",
                                             "User-Agent": "TeleRepka-sing-box/1"})
    with deadline(15), opener.open(request, timeout=6) as response:
        body = response.read(MAX_RESPONSE + 1)
    if len(body) > MAX_RESPONSE:
        reject("subscription response exceeds 1 MiB")
    return body


def subscription_entries(body):
    lines = body.decode("utf-8-sig").splitlines()
    if not any(line.strip().startswith("vless://") for line in lines):
        encoded = b"".join(body.strip().split())
        decoded = base64.b64decode(encoded + b"=" * (-len(encoded) % 4),
                                   altchars=b"-_", validate=True)
        lines = decoded.decode("utf-8-sig").splitlines()
    return (line.strip() for line in lines if line.strip().startswith("vless://"))


def serialized(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n"


def check_config(payload):
    result = subprocess.run([BINARY, "check", "-c", "/dev/stdin"], input=serialized(payload),
                            text=True, timeout=5, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    return result.returncode == 0


def select_config(body):
    with deadline(20):
        for entry in subscription_entries(body):
            try:
                payload = parse_vless(entry)
                if check_config(payload):
                    return payload
            except (ValueError, binascii.Error, subprocess.TimeoutExpired):
                continue
    reject("subscription contains no compatible VLESS configuration")


def atomic_write(path, text, mode, group=0):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(text)
            stream.flush()
            os.chown(temporary, 0, group)
            temporary.chmod(mode)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def cached_config(source):
    try:
        entry = json.loads(CACHE.read_text())
        if entry["source_sha256"] == source and isinstance(entry["config"], dict):
            return entry["config"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def subscription_config(url, refresh):
    url = https_url(url)
    source = hashlib.sha256(url.encode()).hexdigest()
    old = cached_config(source)
    if old is not None and not refresh and check_config(old):
        return old, False
    payload = select_config(fetch_subscription(url))
    changed = payload != old
    if changed:
        atomic_write(CACHE, serialized({"source_sha256": source, "config": payload}), 0o600)
    return payload, changed


def run(refresh=False):
    try:
        key = read_key()
        if not key:
            if not refresh:
                write_status("key_missing")
            return 3 if refresh else 1
        if refresh and not key.startswith("https://"):
            return 3
        CACHE_DIR.mkdir(mode=0o700, exist_ok=True)
        with (CACHE_DIR / "subscription.lock").open("a") as lock:
            # Do not hold the lock across the systemctl call in the timer.
            os.fchmod(lock.fileno(), 0o600)
            with deadline(8):
                fcntl.flock(lock, fcntl.LOCK_EX)
            if key.startswith("https://"):
                payload, changed = subscription_config(key, refresh)
            else:
                payload = parse_vless(key)
                if not check_config(payload):
                    reject("sing-box configuration check failed")
                changed = False
            if refresh:
                return 0 if changed else 3
            proxy = read_upstream_proxy()
            if proxy:
                payload = apply_upstream_proxy(payload, proxy, read_upstream_bypass())
                if not check_config(payload):
                    reject("sing-box upstream proxy configuration check failed")
            group = grp.getgrnam("telerepka-vpn").gr_gid
            RUNTIME.mkdir(mode=0o750, exist_ok=True)
            os.chown(RUNTIME, 0, group)
            RUNTIME.chmod(0o750)
            atomic_write(RUNTIME / "config.json", serialized(payload), 0o640, group)
        write_status("configured")
        return 0
    except InvalidConfig as exc:
        print(f"VPN configuration rejected: {exc}", file=sys.stderr)
    except (OSError, ValueError, KeyError, binascii.Error, subprocess.SubprocessError):
        print("VPN configuration rejected: fetch, decode or validation failed", file=sys.stderr)
    if not refresh:
        write_status("configuration_error")
    return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    sys.exit(run(parser.parse_args().refresh))
