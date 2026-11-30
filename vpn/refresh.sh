#!/usr/bin/env bash
set -eu
result=0
/usr/bin/python3 -B /usr/local/lib/telerepka/vpn/generate_config.py --refresh || result=$?
case "$result" in
    0) systemctl --no-block restart telerepka-vpn.service ;;
    3) exit 0 ;;
    *) exit "$result" ;;
esac
