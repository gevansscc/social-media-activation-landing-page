#!/bin/bash
# Writes the container's nginx sites into /run/gradwall-nginx from the files in deploy/.
# Run by the entrypoint at start, and by setup-https.sh before a reload (to pick up a new certificate).
#
# On a server Pi the sites answer on every address. On a machine that also runs other things
# (docker/setup-shared.sh), /etc/gradwall.env narrows them so they don't take ports 80/443/8080 from
# other services on the home network:
#   GRADWALL_LISTEN=10.42.0.1         main site (walls, admin) only on the show's staff network
#   GRADWALL_GUEST_LISTEN=10.43.0.1   upload-only site only on the upload network
#   GRADWALL_HOME_PORT=8090           also the main site on this port on every address, to try it at home
#   GRADWALL_HOME_ONLY=1              only that test port (no show network yet): nothing on 80/443/8080
#   GRADWALL_PORT=8787                the backend's port on 127.0.0.1
set -euo pipefail
OUT="${GRADWALL_NGINX_OUT:-/run/gradwall-nginx}"
SRC="${GRADWALL_DEPLOY:-/opt/gradwall/deploy}"
TLS="${GRADWALL_TLS_DIR:-/etc/gradwall/tls}"
DOMAIN="${GRADWALL_DOMAIN:-gradshow.internal}"
STAFF="${GRADWALL_LISTEN:-}"
GUEST="${GRADWALL_GUEST_LISTEN:-}"
HOME_PORT="${GRADWALL_HOME_PORT:-}"
HOME_ONLY="${GRADWALL_HOME_ONLY:-0}"
BACKEND="${GRADWALL_PORT:-8787}"
HEALTH_PORT=8786          # loopback only: Docker's health check, whatever the other settings

ipv4='^([0-9]{1,3}\.){3}[0-9]{1,3}$'
[[ "$DOMAIN" =~ ^[a-z0-9.-]+$ ]] || { echo "GRADWALL_DOMAIN must be a plain lowercase name, e.g. gradshow.internal"; exit 1; }
[ -z "$STAFF" ] || [[ "$STAFF" =~ $ipv4 ]] || { echo "GRADWALL_LISTEN must be an IPv4 address, e.g. 10.42.0.1"; exit 1; }
[ -z "$GUEST" ] || [[ "$GUEST" =~ $ipv4 ]] || { echo "GRADWALL_GUEST_LISTEN must be an IPv4 address, e.g. 10.43.0.1"; exit 1; }
[ -z "$HOME_PORT" ] || [[ "$HOME_PORT" =~ ^[0-9]{2,5}$ ]] || { echo "GRADWALL_HOME_PORT must be a port number"; exit 1; }
[[ "$BACKEND" =~ ^[0-9]{2,5}$ ]] || { echo "GRADWALL_PORT must be a port number"; exit 1; }

mkdir -p "$OUT/tls"
rm -f "$OUT"/*.conf "$OUT"/tls/*.conf

if [ "$HOME_ONLY" = 1 ]; then   # trying it at home: the main site on the test port only, no upload site, no HTTPS
  [ -n "$HOME_PORT" ] || { echo "GRADWALL_HOME_ONLY=1 needs GRADWALL_HOME_PORT"; exit 1; }
  sed -E \
    -e "s|^    listen 80 default_server;|    listen $HOME_PORT default_server;\n    listen 127.0.0.1:$HEALTH_PORT;|" \
    -e "s|include /etc/gradwall/tls/\*\.conf;|include $OUT/tls/*.conf;|" \
    -e "s|127\.0\.0\.1:8787|127.0.0.1:$BACKEND|g" \
    "$SRC/nginx-gradwall.conf" > "$OUT/gradwall.conf"
  grep -q "listen 127.0.0.1:$HEALTH_PORT" "$OUT/gradwall.conf" || { echo "nginx-sites: the main site's listen line has changed; update docker/nginx-sites.sh"; exit 1; }
  exit 0
fi

# HTTPS snippets from setup-https.sh, with their "listen 443" narrowed the same way as port 80
for f in "$TLS"/*.conf; do
  [ -f "$f" ] || continue
  sed -E "s/^([[:space:]]*)listen 443/\1listen ${STAFF:+$STAFF:}443/" "$f" > "$OUT/tls/$(basename "$f")"
done

extra="    listen 127.0.0.1:$HEALTH_PORT;"
[ -n "$HOME_PORT" ] && extra="$extra\n    listen $HOME_PORT;"
sed -E \
  -e "s|^    listen 80 default_server;|    listen ${STAFF:+$STAFF:}80 default_server;\n$extra|" \
  -e "s|include /etc/gradwall/tls/\*\.conf;|include $OUT/tls/*.conf;|" \
  -e "s|127\.0\.0\.1:8787|127.0.0.1:$BACKEND|g" \
  "$SRC/nginx-gradwall.conf" > "$OUT/gradwall.conf"
sed -E \
  -e "s/__DOMAIN__/$DOMAIN/g" \
  -e "s|^    listen 8080;|    listen ${GUEST:+$GUEST:}8080;|" \
  -e "s|127\.0\.0\.1:8787|127.0.0.1:$BACKEND|g" \
  "$SRC/guest/nginx-gradwall-guest.conf" > "$OUT/gradwall-guest.conf"

grep -q "listen 127.0.0.1:$HEALTH_PORT" "$OUT/gradwall.conf" || { echo "nginx-sites: the main site's listen line has changed; update docker/nginx-sites.sh"; exit 1; }

# Binding to a show address before the show's network adapter is plugged in needs ip_nonlocal_bind on the host.
for addr in $STAFF $GUEST; do
  if ! python3 -c 'import socket, sys; socket.socket().bind((sys.argv[1], 0))' "$addr" 2>/dev/null; then
    echo "!! $addr isn't on this machine yet (show adapter unplugged?) and net.ipv4.ip_nonlocal_bind is off, so nginx can't start."
    echo "   On the host: sudo sysctl -w net.ipv4.ip_nonlocal_bind=1   (docker/setup-shared.sh sets this for you)"
  fi
done
