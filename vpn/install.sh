#!/usr/bin/env bash
# Standalone installation. The running Chromium picks up PAC on its next start.
set -Eeuo pipefail
umask 077
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VPN="$ROOT/vpn"
CONF=/etc/telerepka/vpn
LIB=/usr/local/lib/telerepka/vpn
SHARE=/usr/local/share/telerepka
BACKUP=/var/lib/telerepka-vpn
LAUNCHER=/usr/local/lib/telerepka/kiosk-session
UNIT=/etc/systemd/system/telerepka-vpn.service
BINARY=/usr/local/bin/sing-box

[[ $EUID == 0 && "$(uname -m)" == aarch64 ]] || { echo "Run as root on Linux ARM64." >&2; exit 1; }
[[ $# == 0 || ( $# == 2 && $2 =~ ^[a-f0-9]{64}$ ) ]] || {
    echo "Usage: install.sh [OFFICIAL_ARCHIVE SHA256]" >&2; exit 2;
}
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

if [[ $# == 2 ]]; then
    cp -- "$1" "$tmp/release.tar.gz"
    digest=$2
else
    curl -fsSL --max-time 30 https://api.github.com/repos/SagerNet/sing-box/releases/latest -o "$tmp/release.json"
    metadata=$(python3 - "$tmp/release.json" <<'PY'
import json, re, sys
from pathlib import Path
release = json.loads(Path(sys.argv[1]).read_text())
tag = release["tag_name"]
if release["prerelease"] or release["draft"] or not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
    sys.exit("Expected an official stable release")
name = f"sing-box-{tag[1:]}-linux-arm64.tar.gz"
asset = next(a for a in release["assets"] if a["name"] == name)
url = f"https://github.com/SagerNet/sing-box/releases/download/{tag}/{name}"
digest = asset.get("digest", "")
if asset["browser_download_url"] != url or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
    sys.exit("Release asset metadata invalid")
print(url, digest.split(":")[1])
PY
)
    read -r url digest <<< "$metadata"
    curl -fsSL --max-time 120 "$url" -o "$tmp/release.tar.gz"
fi
printf '%s  %s\n' "$digest" "$tmp/release.tar.gz" | sha256sum --check --status
tar -tzf "$tmp/release.tar.gz" > "$tmp/members"
member=$(awk '/^sing-box-[0-9]+\.[0-9]+\.[0-9]+-linux-arm64\/sing-box$/{print; n++} END{if(n!=1)exit 1}' "$tmp/members")
tar -xOzf "$tmp/release.tar.gz" "$member" > "$tmp/sing-box"
chmod 755 "$tmp/sing-box"
"$tmp/sing-box" version

install -d -m 0700 "$BACKUP" "$CONF"
install -d -m 0755 "$LIB" "$SHARE"
if [[ -e "$BINARY" && ! -f "$BACKUP/binary-managed" ]]; then
    cp -a -- "$BINARY" "$BACKUP/sing-box.original"
fi
if [[ -e "$UNIT" && ! -f "$BACKUP/unit-managed" ]]; then
    echo "A non-managed telerepka-vpn.service already exists." >&2
    exit 1
fi
if [[ ! -f "$BACKUP/standard-unit" ]]; then
    enabled=$(systemctl is-enabled sing-box.service 2>/dev/null || true)
    active=$(systemctl is-active sing-box.service 2>/dev/null || true)
    printf '%s\n%s\n' "$enabled" "$active" > "$BACKUP/standard-unit"
fi
if ! id telerepka-vpn >/dev/null 2>&1; then
    useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin telerepka-vpn
fi
for name in proxy-domains.txt direct-domains.txt; do
    [[ -e "$CONF/$name" ]] || install -m 0644 "$VPN/$name" "$CONF/$name"
done
if [[ -L "$CONF/vless.key" ]]; then
    echo "Refusing a symbolic key file." >&2; exit 1
fi
if [[ ! -e "$CONF/vless.key" ]]; then
    (set -o noclobber; : > "$CONF/vless.key")
fi
[[ -f "$CONF/vless.key" ]] || { echo "Key is not a regular file." >&2; exit 1; }
chown root:root "$CONF/vless.key"
chmod 0600 "$CONF/vless.key"
python3 -B "$VPN/generate_pac.py" --output "$tmp/proxy.pac"
if [[ -f "$LAUNCHER" && ! -e "$BACKUP/kiosk-session.original" ]]; then
    cp -a -- "$LAUNCHER" "$BACKUP/kiosk-session.original"
fi
systemctl mask --now sing-box.service
systemctl stop telerepka-vpn.service 2>/dev/null || true
install -m 0755 "$tmp/sing-box" "$BINARY"
touch "$BACKUP/binary-managed"
install -m 0644 "$VPN"/{generate_config.py,generate_pac.py,status.py} "$LIB/"
install -m 0755 "$VPN"/{status.sh,refresh.sh} "$LIB/"
install -m 0644 "$VPN"/telerepka-vpn{.service,-refresh.service,-refresh.timer} /etc/systemd/system/
touch "$BACKUP/unit-managed"
install -m 0644 "$tmp/proxy.pac" "$SHARE/proxy.pac"
if [[ -f "$LAUNCHER" ]]; then
    install -m 0755 "$ROOT/kiosk/telerepka-kiosk-session" "$LAUNCHER"
    sha256sum "$LAUNCHER" > "$BACKUP/kiosk-session.installed.sha256"
fi
systemctl daemon-reload
systemctl enable --now telerepka-vpn.service telerepka-vpn-refresh.timer
