#!/bin/bash
# Starts the GradWall backend (as the unprivileged "gradwall" user) and nginx, and stops the
# container if either one exits, so Docker restarts the whole thing cleanly.
set -euo pipefail

DOMAIN="${GRADWALL_DOMAIN:-gradshow.internal}"
[[ "$DOMAIN" =~ ^[a-z0-9.-]+$ ]] || { echo "GRADWALL_DOMAIN must be a plain lowercase name, e.g. gradshow.internal"; exit 1; }
[ -n "${GRADWALL_ADMIN_PASSWORD:-}" ] || { echo "GRADWALL_ADMIN_PASSWORD is not set. Put it in /etc/gradwall.env on the Pi."; exit 1; }

# nginx sites: the main site, and the upload-only site for the sealed upload Wi-Fi
mkdir -p /run/gradwall-nginx /var/lib/nginx
cp /opt/gradwall/deploy/nginx-gradwall.conf /run/gradwall-nginx/gradwall.conf
sed "s/__DOMAIN__/$DOMAIN/g" /opt/gradwall/deploy/guest/nginx-gradwall-guest.conf > /run/gradwall-nginx/gradwall-guest.conf
nginx -t -q

# Photos and the database live on the Pi (bind mount); make sure the app can write them
# and nginx can read the photos.
umask 022
mkdir -p "$GRADWALL_DATA/media"
find "$GRADWALL_DATA" ! -user gradwall -exec chown gradwall:gradwall {} +

setpriv --reuid=gradwall --regid=gradwall --init-groups --inh-caps=-all \
  python3 /opt/gradwall/server/app.py "$@" &
APP=$!
nginx -g 'daemon off;' &
NGINX=$!
echo "GradWall started (upload site answers as http://$DOMAIN on the upload network)."

stop() { kill -TERM "$APP" "$NGINX" 2>/dev/null || true; }
trap 'stop; wait; exit 0' TERM INT
set +e
wait -n "$APP" "$NGINX"
CODE=$?
echo "A GradWall process stopped (exit $CODE); stopping the container so Docker restarts it."
stop; wait
exit "$CODE"
