#!/usr/bin/env bash
# Keep user-edited domain lists, key and the rollback archive.
set -Eeuo pipefail
[[ $EUID == 0 ]] || { echo "Run with sudo." >&2; exit 1; }
backup=/var/lib/telerepka-vpn
[[ -f "$backup/unit-managed" ]] || { echo "No managed installation."; exit 0; }
systemctl disable --now telerepka-vpn-refresh.timer telerepka-vpn.service
systemctl stop telerepka-vpn-refresh.service
rm -f /etc/systemd/system/telerepka-vpn{.service,-refresh.service,-refresh.timer} /usr/local/share/telerepka/proxy.pac
if [[ -f "$backup/kiosk-session.original" && -f "$backup/kiosk-session.installed.sha256" ]] &&
    sha256sum --check --status "$backup/kiosk-session.installed.sha256"; then
    install -m 0755 "$backup/kiosk-session.original" /usr/local/lib/telerepka/kiosk-session
fi
if [[ -f "$backup/binary-managed" ]]; then
    if [[ -e "$backup/sing-box.original" ]]; then
        cp -a --remove-destination "$backup/sing-box.original" /usr/local/bin/sing-box
    else
        rm -f /usr/local/bin/sing-box
    fi
fi
rm -f /usr/local/lib/telerepka/vpn/{generate_config.py,generate_pac.py,status.py,status.sh,refresh.sh}
rm -f /run/telerepka-vpn-status
mapfile -t standard < "$backup/standard-unit"
if [[ "${standard[0]:-}" != masked* && -L /etc/systemd/system/sing-box.service ]] &&
    [[ "$(readlink /etc/systemd/system/sing-box.service)" == /dev/null ]]; then
    systemctl unmask sing-box.service
fi
systemctl daemon-reload
if [[ "${standard[0]:-}" == enabled ]]; then systemctl enable sing-box.service; fi
if [[ "${standard[1]:-}" == active ]]; then systemctl start sing-box.service; fi
rm -f "$backup"/{unit-managed,binary-managed,standard-unit,kiosk-session.installed.sha256}
echo "VPN integration removed. Restart the kiosk Chromium to unload the PAC."
