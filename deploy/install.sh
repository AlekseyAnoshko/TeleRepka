#!/usr/bin/env bash
# New Repka Pi 4: Ubuntu 22.04, GDM, Snap Chromium.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TARGET_USER=""
WITH_KIOSK=0
DRY_RUN=0
while (($#)); do
  case "$1" in
    --user) [[ $# -ge 2 ]] || { echo "Missing --user value" >&2; exit 2; }; TARGET_USER="$2"; shift 2 ;;
    --with-kiosk) WITH_KIOSK=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) echo "sudo bash deploy/install.sh --user USER [--with-kiosk] [--dry-run]"; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ $EUID == 0 ]] || { echo "Run with sudo" >&2; exit 1; }
[[ -n "$TARGET_USER" ]] && id "$TARGET_USER" >/dev/null || { echo "Specify existing --user USER" >&2; exit 1; }
[[ "$ROOT" =~ ^/[a-zA-Z0-9_./-]+$ && "$TARGET_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo "Unsupported project path or user name" >&2; exit 1; }
TARGET_UID="$(id -u "$TARGET_USER")"
[[ "$TARGET_UID" != 0 ]] || { echo "Use a non-root kiosk user" >&2; exit 1; }
[[ -f "$ROOT/app.py" && -f "$ROOT/requirements.txt" && -f "$ROOT/kiosk/setup-kiosk-session.sh" ]] || {
  echo "Run from a complete TeleRepka checkout" >&2; exit 1;
}
[[ "$(uname -m)" == "aarch64" ]] || echo "WARNING: only aarch64 was tested"
if [[ $WITH_KIOSK == 1 && ! -f /etc/gdm3/custom.conf ]]; then
  echo "GDM is required for --with-kiosk" >&2; exit 1
fi
if [[ -e /etc/systemd/system/lab-hub-kiosk.service ]] || systemctl is-active --quiet lab-hub-kiosk.service || systemctl is-active --quiet lab-hub.service; then
  echo "Refusing to replace an active TeleRepka installation" >&2; exit 1
fi
echo "Repository: $ROOT; kiosk user: $TARGET_USER; GDM kiosk: $WITH_KIOSK"
if [[ $DRY_RUN == 1 ]]; then
  echo "DRY RUN: apt Python/venv/curl/x11/snapd; Snap Chromium; pip requirements;"
  echo "Create Flask, independent sensor services, hardware access rules and health timer;"
  echo "with kiosk: install Chromium user unit (normal GPU profile), GDM autologin and HDMI audio."
  echo "No changes made. See deploy/README.md."
  exit 0
fi
apt-get update
apt-get install -y python3 python3-venv python3-pip git curl x11-xserver-utils snapd util-linux
if [[ $WITH_KIOSK == 1 ]]; then
  apt-get install -y xdotool wmctrl pulseaudio-utils
fi
if [[ $WITH_KIOSK == 1 && ! -x /snap/bin/chromium ]]; then
  systemctl enable --now snapd.socket
  snap install chromium
fi
if [[ $WITH_KIOSK == 1 && ! -x /snap/bin/chromium ]]; then
  echo "Chromium Snap missing" >&2; exit 1
fi
if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  python3 -m venv "$ROOT/.venv"
fi
"$ROOT/.venv/bin/python" -m pip install -r "$ROOT/requirements.txt"
install -d -m 700 /etc/telerepka
if [[ ! -f /etc/telerepka/lab-hub.env ]]; then
  secret="$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
  printf 'LAB_HUB_SECRET=%s\n' "$secret" > /etc/telerepka/lab-hub.env
  chmod 600 /etc/telerepka/lab-hub.env
fi
UNIT=/etc/systemd/system/lab-hub-kiosk.service
if [[ -e "$UNIT" ]]; then
  cp -a "$UNIT" "$UNIT.before-telerepka-$(date +%Y%m%d-%H%M%S)"
fi
cat > "$UNIT" <<EOF
[Unit]
Description=TeleRepka Flask server (Chromium runs in GDM session)
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=$ROOT
EnvironmentFile=/etc/telerepka/lab-hub.env
Environment=TELEREPKA_SENSOR_WORKERS=1
Environment=DISPLAY=:0
Environment=XAUTHORITY=/run/user/$TARGET_UID/gdm/Xauthority
ExecStart=$ROOT/.venv/bin/python $ROOT/app.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
if ! getent group i2c >/dev/null; then groupadd --system i2c; fi
getent group dialout >/dev/null
# Allow only the required I2C adapter; UART uses the standard dialout group.
install -d /etc/udev/rules.d
printf 'SUBSYSTEM=="i2c-dev", KERNEL=="i2c-1", GROUP="i2c", MODE="0660"\n' > /etc/udev/rules.d/90-telerepka-i2c.rules
udevadm control --reload-rules
udevadm trigger --subsystem-match=i2c-dev --sysname-match=i2c-1
# Generate the worker unit for the actual checkout and user.
sed -e "s|^User=aaf$|User=$TARGET_USER|" \
    -e "s|/home/aaf/git/TeleRepka|$ROOT|g" \
    "$ROOT/deploy/telerepka-sensor@.service" > /etc/systemd/system/telerepka-sensor@.service
install -D -m 644 "$ROOT/deploy/telerepka-health.py" /usr/local/lib/telerepka/telerepka-health.py
install -D -m 644 "$ROOT/deploy/telerepka_telemetry.py" /usr/local/lib/telerepka/telerepka_telemetry.py
install -m 644 "$ROOT/deploy/telerepka-health.service" "$ROOT/deploy/telerepka-health.timer" /etc/systemd/system/
install -d /etc/default
RECOVER=flask
if [[ $WITH_KIOSK == 1 ]]; then
  RECOVER=flask,chromium
  bash "$ROOT/kiosk/setup-kiosk-session.sh" --user "$TARGET_USER"
  bash "$ROOT/deploy/setup-hdmi-audio.sh" --user "$TARGET_USER"
fi
printf 'TELEREPKA_KIOSK_USER=%s\nTELEREPKA_PROJECT_ROOT=%s\nTELEREPKA_WITH_KIOSK=%s\nTELEREPKA_HEALTH_RECOVER=%s\n' "$TARGET_USER" "$ROOT" "$WITH_KIOSK" "$RECOVER" > /etc/default/telerepka-health
systemctl daemon-reload
systemctl enable --now lab-hub-kiosk.service
systemctl enable --now telerepka-sensor@bme280.service telerepka-sensor@mhz19b.service
systemctl enable --now telerepka-health.timer
echo "Installed. Check: sudo bash deploy/check.sh"
echo "If --with-kiosk: reboot manually with sudo reboot"
echo "Sensor wiring/overlays, hotspot, TLS/reverse proxy and photo frames require separate configuration."
echo "Hardware watchdog and optional service removal are not applied automatically."
