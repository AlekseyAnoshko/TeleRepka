#!/usr/bin/env bash
# Apply or restore one optional service group. Keep the state file off the device too.
set -euo pipefail
action=${1:-}
group=${2:-}
state=${3:-}

case "$group" in
    printing) units=(cups-browsed.service cups.service cups.socket cups.path) ;;
    modem) units=(ModemManager.service) ;;
    *) echo "Usage: $0 {inspect|apply|restore} {printing|modem} STATE_FILE" >&2; exit 2 ;;
esac

inspect() {
    local unit enabled active
    for unit in "${units[@]}"; do
        enabled=$(systemctl is-enabled "$unit" 2>/dev/null || true)
        active=$(systemctl is-active "$unit" 2>/dev/null || true)
        case "$enabled/$active" in
            enabled/active|enabled/inactive|disabled/active|disabled/inactive|static/active|static/inactive)
                printf '%s %s %s\n' "$unit" "$enabled" "$active" ;;
            *) echo "Unsupported state for $unit: $enabled/$active" >&2; return 1 ;;
        esac
    done
}

case "$action" in
    inspect) inspect ;;
    apply)
        [[ -n "$state" && ! -e "$state" && $EUID -eq 0 ]]
        snapshot=$(inspect)
        (umask 077; set -o noclobber; printf '%s\n' "$snapshot" > "$state")
        while read -r unit enabled active; do
            if [[ "$enabled" == enabled ]]; then systemctl disable "$unit"; fi
        done <<< "$snapshot"
        systemctl stop "${units[@]}"
        ;;
    restore)
        [[ -n "$state" && -r "$state" && $EUID -eq 0 ]]
        mapfile -t snapshot < "$state"
        [[ ${#snapshot[@]} -eq ${#units[@]} ]]
        for index in "${!units[@]}"; do
            read -r unit enabled active extra <<< "${snapshot[$index]}"
            [[ "$unit" == "${units[$index]}" && -z "${extra:-}" ]]
            [[ "$enabled" =~ ^(enabled|disabled|static)$ && "$active" =~ ^(active|inactive)$ ]]
        done
        for entry in "${snapshot[@]}"; do
            read -r unit enabled active <<< "$entry"
            case "$enabled" in
                enabled) systemctl enable "$unit" ;;
                disabled) systemctl disable "$unit" ;;
            esac
        done
        for entry in "${snapshot[@]}"; do
            read -r unit enabled active <<< "$entry"
            if [[ "$active" == active ]]; then
                systemctl start "$unit"
            else
                systemctl stop "$unit"
            fi
        done
        ;;
    *) exit 2 ;;
esac
