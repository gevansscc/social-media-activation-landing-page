#!/usr/bin/env bash
# Lets the show's staff network (screens, admin laptop) reach the internet through this machine,
# on a machine where Docker manages the firewall (docker/setup-shared.sh). Docker drops forwarded
# traffic by default; these two rules in its DOCKER-USER chain let the staff network through, and
# nothing else. The upload network is never forwarded (deploy/guest/guest-firewall.nft drops it).
#   shared-forward.sh add | del
set -euo pipefail
CONF=/etc/gradwall/shared.conf
[ -f "$CONF" ] || exit 0
SHOW_PORT="$(sed -n 's/^SHOW_PORT=\([A-Za-z0-9._-]*\)$/\1/p' "$CONF" | tail -1)"
[ -n "$SHOW_PORT" ] || exit 0
command -v iptables >/dev/null || exit 0

RULES=("-i $SHOW_PORT -j ACCEPT" "-o $SHOW_PORT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT")
case "${1:-add}" in
  add)
    iptables -N DOCKER-USER 2>/dev/null || true
    for r in "${RULES[@]}"; do
      # shellcheck disable=SC2086
      iptables -C DOCKER-USER $r 2>/dev/null || iptables -I DOCKER-USER $r
    done;;
  del)
    for r in "${RULES[@]}"; do
      # shellcheck disable=SC2086
      while iptables -D DOCKER-USER $r 2>/dev/null; do :; done
    done;;
  *) echo "usage: $0 add|del"; exit 1;;
esac
