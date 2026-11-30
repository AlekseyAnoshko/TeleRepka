#!/usr/bin/env python3
"""Build a standalone PAC script, with no credentials or network lookups."""

import argparse
import json
import os
import re
import tempfile
from pathlib import Path


def domains(path):
    result = set()
    for number, line in enumerate(path.read_text().splitlines(), 1):
        value = line.split("#", 1)[0].strip().rstrip(".").lower()
        if not value:
            continue
        value = value.encode("idna").decode("ascii")
        labels = value.split(".")
        if len(value) > 253 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                                      for label in labels):
            raise ValueError(f"Invalid domain in {path.name}, line {number}")
        result.add(value)
    return sorted(result)


def generate(proxy, direct):
    return """var proxyDomains = %s;
var directDomains = %s;

function matchesSuffix(host, domains) {
    for (var i = 0; i < domains.length; i++) {
        var suffix = domains[i];
        if (host === suffix || host.slice(-(suffix.length + 1)) === "." + suffix)
            return true;
    }
    return false;
}

function FindProxyForURL(url, host) {
    host = host.toLowerCase().replace(/\\.$/, "");
    // Single-label hosts and IP literals (including IPv6) never reach the proxy.
    if (host.indexOf(".") < 0 || host.indexOf(":") >= 0 ||
        /^\\d{1,3}(\\.\\d{1,3}){3}$/.test(host) ||
        matchesSuffix(host, directDomains))
        return "DIRECT";
    if (matchesSuffix(host, proxyDomains))
        return "PROXY 127.0.0.1:10808";
    return "DIRECT";
}
""" % (json.dumps(proxy, separators=(",", ":")), json.dumps(direct, separators=(",", ":")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("/etc/telerepka/vpn"))
    parser.add_argument("--output", type=Path, default=Path("/usr/local/share/telerepka/proxy.pac"))
    args = parser.parse_args()
    content = generate(domains(args.directory / "proxy-domains.txt"),
                       domains(args.directory / "direct-domains.txt"))
    if len(content.encode()) > 32768:
        parser.error("PAC exceeds 32 KiB")
    with tempfile.NamedTemporaryFile(dir=args.output.parent, mode="w", delete=False) as stream:
        path = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.chmod(path, 0o644)
            path.replace(args.output)
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
