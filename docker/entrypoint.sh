#!/bin/bash
# Starts the GradWall backend (as the unprivileged "gradwall" user) and nginx, and stops the
# container if either one exits, so Docker restarts the whole thing cleanly.
set -euo pipefail

DOMAIN="${GRADWALL_DOMAIN:-gradshow.internal}"
[ -n "${GRADWALL_ADMIN_PASSWORD:-}" ] || { echo "GRADWALL_ADMIN_PASSWORD is not set. Put it in /etc/gradwall.env on the Pi."; exit 1; }

# nginx sites: the main site, and the upload-only site for the sealed upload Wi-Fi
mkdir -p /var/lib/nginx
gradwall-nginx-sites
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
if [ "${GRADWALL_HOME_ONLY:-0}" = 1 ]; then
  echo "GradWall started (home test only: http://<this machine>:${GRADWALL_HOME_PORT:-8090}/)."
else
  echo "GradWall started (upload site answers as http://$DOMAIN on the upload network)."
fi

stop() { kill -TERM "$APP" "$NGINX" 2>/dev/null || true; }
trap 'stop; wait; exit 0' TERM INT
set +e
wait -n "$APP" "$NGINX"
CODE=$?
echo "A GradWall process stopped (exit $CODE); stopping the container so Docker restarts it."
stop; wait
exit "$CODE"
