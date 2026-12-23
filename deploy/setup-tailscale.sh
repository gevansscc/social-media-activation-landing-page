#!/usr/bin/env bash
# Reach the moderation page (and upload posters and projector slides) from anywhere, privately, with Tailscale.
# Only devices signed in to YOUR Tailscale account can reach it; nothing is opened to the internet or to
# the venue's network. Run on the GradWall server (the Mac mini, or the server Pi), from the gradwall folder:
#
#   sudo ./deploy/setup-tailscale.sh            install Tailscale, sign in, and publish GradWall to your devices
#   sudo ./deploy/setup-tailscale.sh --status   show the address and whether it's on
#   sudo ./deploy/setup-tailscale.sh --remove   stop publishing GradWall (Tailscale itself stays installed)
#
# Options: --port N   the local port GradWall answers on (found by itself: 8786 under Docker, 80 on a Pi install)
#          --http     plain http:// over Tailscale (if your Tailscale account doesn't have HTTPS turned on)
# Then install Tailscale on your laptop or phone, sign in with the same account, and open the address this
# prints, for example https://mac-mini.tail1234.ts.net/admin/ (the moderation password is still asked).
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Please run with sudo."; exit 1; }
ACTION=setup; PORT=""; MODE=https
while [ $# -gt 0 ]; do
  case "$1" in
    --status) ACTION=status; shift;;
    --remove) ACTION=remove; shift;;
    --port) PORT="$2"; shift 2;;
    --http) MODE=http; shift;;
    -h|--help) sed -n '2,15p' "$0"; exit 0;;
    *) echo "Unknown option: $1"; exit 1;;
  esac
done
[ -z "$PORT" ] || [[ "$PORT" =~ ^[0-9]{1,5}$ ]] || { echo "--port is a port number"; exit 1; }

have_ts() { command -v tailscale >/dev/null 2>&1; }
ts_name() {   # this machine's name on your tailnet, e.g. mac-mini.tail1234.ts.net
  tailscale status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true
}
ts_ok() { tailscale status --json 2>/dev/null | python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("BackendState") != "Running")' 2>/dev/null; }

if [ "$ACTION" = status ]; then
  have_ts || { echo "Tailscale isn't installed. Run: sudo ./deploy/setup-tailscale.sh"; exit 1; }
  ts_ok || { echo "Tailscale is installed but not signed in. Run: sudo tailscale up"; exit 1; }
  echo "This server on your tailnet: $(ts_name)"
  tailscale serve status || true
  exit 0
fi

if [ "$ACTION" = remove ]; then
  have_ts && tailscale serve reset && echo "GradWall is no longer published to your Tailscale devices."
  if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
    if ufw status | grep -q gradwall-tailscale; then ufw --force delete allow in on tailscale0 >/dev/null || true; fi
  fi
  echo "Tailscale itself is still installed (sudo tailscale down to switch it off; sudo apt remove tailscale to remove it)."
  exit 0
fi

# 1. Which local port answers with GradWall: Docker's private copy of the site, or nginx on a Pi install.
if [ -z "$PORT" ]; then
  for p in 8786 80; do
    if curl -fs -m 3 "http://127.0.0.1:$p/api/health" >/dev/null 2>&1; then PORT=$p; break; fi
  done
  [ -n "$PORT" ] || { echo "GradWall isn't answering on this machine (tried 127.0.0.1:8786 and :80). Start it first, or give --port."; exit 1; }
fi
curl -fs -m 3 "http://127.0.0.1:$PORT/api/health" >/dev/null || { echo "Nothing answers on 127.0.0.1:$PORT/api/health. Is that GradWall's port?"; exit 1; }
echo "==> GradWall answers on 127.0.0.1:$PORT"

# GradWall's nginx must take remote devices' own addresses from Tailscale's header (real_ip_header):
# without it they'd count as this machine itself, which the voice booth trusts.
if command -v docker >/dev/null 2>&1 && docker inspect gradwall >/dev/null 2>&1; then
  docker exec gradwall grep -rqs real_ip_header /etc/nginx/ /run/gradwall-nginx/ \
    || { echo "The GradWall container is older than this script. Update it first: git pull, then rerun docker/setup-shared.sh"; exit 1; }
elif [ -d /etc/nginx ]; then
  grep -rqs real_ip_header /etc/nginx/ \
    || { echo "This server's GradWall nginx site is older than this script. Update it first (git pull, then rerun the install)."; exit 1; }
fi

# 2. Tailscale (its official installer, which adds its package repository) and sign-in.
if ! have_ts; then
  echo "==> Installing Tailscale"
  curl -fsSL https://tailscale.com/install.sh | sh
fi
systemctl enable --now tailscaled >/dev/null 2>&1 || true
if ! ts_ok; then
  echo "==> Signing in: open the link below on your laptop or phone and sign in (Google, Microsoft, GitHub or Apple)."
  tailscale up
fi
NAME="$(ts_name)"
[ -n "$NAME" ] || { echo "Tailscale is up but didn't say this machine's name. Check: tailscale status"; exit 1; }

# 3. A firewall here (ufw) would block what arrives over Tailscale.
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
  echo "==> ufw is on: allowing what arrives over Tailscale (your own devices only)"
  ufw allow in on tailscale0 comment gradwall-tailscale >/dev/null
fi

# 4. Publish GradWall to your Tailscale devices only (serve, not funnel: never to the public internet).
echo "==> Publishing GradWall to your Tailscale devices"
if [ "$MODE" = https ]; then
  if ! tailscale serve --bg --https=443 "http://127.0.0.1:$PORT"; then
    echo
    echo "Tailscale couldn't turn on HTTPS. In the Tailscale admin console (login.tailscale.com/admin/dns), turn on"
    echo "MagicDNS and HTTPS Certificates, then run this again. Or use plain http over Tailscale: add --http"
    exit 1
  fi
  URL="https://$NAME"
else
  tailscale serve --bg --http=80 "http://127.0.0.1:$PORT"
  URL="http://$NAME"
fi

echo
echo "Done. On a laptop or phone with Tailscale, signed in to the same account:"
echo "  moderation   $URL/admin/"
echo "  wall         $URL/display/        (a preview; the show's screens stay on the show network)"
echo "Nobody else can reach it: it isn't on the internet or the venue's network. The moderation password is still asked."
