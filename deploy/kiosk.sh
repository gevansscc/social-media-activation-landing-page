#!/usr/bin/env bash
# Open the wall full screen (projector, TV or portrait screen).
#   ./kiosk.sh                                   wall on this Pi, layout follows the screen shape
#   SCREEN_NAME=Projector ./kiosk.sh             name shown in the admin "Screens" list
#   LAYOUT=portrait ./kiosk.sh                   force the 1080x1920 layout
#   WALL_SERVER=10.42.0.1 ./kiosk.sh             show the wall served by the server Pi
#   SOUND=1 ./kiosk.sh                           this screen has speakers: play voice messages and video sound
#   PAGE=listen ./kiosk.sh                       the headphone listening station instead of the wall
#   REEL=projector ./kiosk.sh                    also play the projector reel (REEL=posters: the poster reel)
# setup-display.sh writes these settings to /etc/gradwall-display.env, which is read here.
[ -f /etc/gradwall-display.env ] && . /etc/gradwall-display.env
SERVER="${WALL_SERVER:-localhost}"
QUERY=""
urlenc() { python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1]))' "$1" 2>/dev/null || printf '%s' "$1" | sed 's/ /%20/g; s/&/%26/g'; }
[ -n "${SCREEN_NAME:-}" ] && QUERY="name=$(urlenc "$SCREEN_NAME")"
[ -n "${LAYOUT:-}" ] && QUERY="${QUERY:+$QUERY&}layout=$LAYOUT"
[ "${SOUND:-0}" = 1 ] && QUERY="${QUERY:+$QUERY&}sound=1"
case "${REEL:-}" in projector|posters) QUERY="${QUERY:+$QUERY&}reel=$REEL";; esac
if [ "${PAGE:-display}" = listen ]; then
  URL="http://$SERVER/listen/"
else
  URL="http://$SERVER/display/${QUERY:+?$QUERY}"
fi
BROWSER="$(command -v chromium || command -v chromium-browser)"
[ -z "$BROWSER" ] && { echo "Chromium not found. Install it: sudo apt install chromium"; exit 1; }

# Wait for the show network and the server (up to ~3 minutes after power-on).
for _ in $(seq 1 90); do curl -fs -m 2 "http://$SERVER/api/health" >/dev/null && break; sleep 2; done

# Keep the browser running: if it crashes or is closed, it comes back.
while true; do
  "$BROWSER" --kiosk --noerrdialogs --disable-infobars --no-first-run \
    --disable-session-crashed-bubble --disable-features=Translate --password-store=basic \
    --autoplay-policy=no-user-gesture-required --check-for-update-interval=31536000 \
    --overscroll-history-navigation=0 --disable-pinch "$URL"
  sleep 3
done
