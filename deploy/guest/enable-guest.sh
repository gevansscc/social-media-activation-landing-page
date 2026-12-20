#!/usr/bin/env bash
# Seal off the upload network on a given interface. Used by setup-hotspot.sh (Pi broadcasts the
# upload Wi-Fi) and setup-ap-network.sh (an access point broadcasts it on a VLAN). It installs:
#   firewall  : guests reach only DHCP, DNS and the upload site; nothing forwarded anywhere
#   DHCP/DNS  : addresses 10.43.0.10-250; every name answers 10.43.0.1 (so the upload page pops up)
#   web site  : port 8080 upload-only site (guests' port 80 is redirected there)
#   Settings  : tells the wall the upload Wi-Fi name/password, so its QR code joins it
# The interface may not exist yet: the firewall matches it by name and DNS/DHCP waits for it.
#
#   sudo enable-guest.sh --iface eth0.20 --domain gradshow.internal [--ssid GradShow-Share] [--password '...']
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Please run with sudo."; exit 1; }
IFACE=""; DOMAIN="gradshow.internal"; G_SSID=""; G_PASS=""; DEST=/opt/gradwall
while [ $# -gt 0 ]; do
  case "$1" in
    --iface) IFACE="$2"; shift 2;;
    --domain) DOMAIN="$2"; shift 2;;
    --ssid) G_SSID="$2"; shift 2;;
    --password) G_PASS="$2"; shift 2;;
    *) echo "Unknown option: $1"; exit 1;;
  esac
done
[[ "$IFACE" =~ ^[A-Za-z0-9._-]{1,15}$ ]] || { echo "Need --iface (e.g. wlan1 or eth0.20)"; exit 1; }
[[ "$DOMAIN" =~ ^[a-z0-9.-]+$ ]] || { echo "Bad --domain"; exit 1; }
SRC="$DEST/deploy/guest"
[ -d "$SRC" ] || { echo "Run install.sh or docker/setup-pi.sh first (needs $SRC)."; exit 1; }
# Docker edition: the container serves the upload site, so there is no nginx on the Pi to configure.
DOCKER=0
if [ -f "$DEST/compose.yaml" ] && command -v docker >/dev/null && docker inspect gradwall >/dev/null 2>&1; then DOCKER=1; fi

# The backend itself, not nginx: on a shared machine nginx only answers on the show network.
backend_port() { sed -n 's/^GRADWALL_PORT=\([0-9]*\)$/\1/p' /etc/gradwall.env 2>/dev/null | tail -1 | grep . || echo 8787; }

command -v nft >/dev/null || apt-get install -y -qq nftables
mkdir -p /etc/gradwall
sed "s/__IFACE__/$IFACE/g" "$SRC/guest-firewall.nft" > /etc/gradwall/guest-firewall.nft
sed "s/__IFACE__/$IFACE/g" "$SRC/guest-dnsmasq.conf" > /etc/gradwall/guest-dnsmasq.conf
if [ "$DOCKER" = 0 ]; then
  sed "s/__DOMAIN__/$DOMAIN/g" "$SRC/nginx-gradwall-guest.conf" > /etc/nginx/sites-available/gradwall-guest
  ln -sf /etc/nginx/sites-available/gradwall-guest /etc/nginx/sites-enabled/gradwall-guest
fi
cp "$SRC/gradwall-guest-firewall.service" "$SRC/gradwall-guest-dns.service" /etc/systemd/system/
systemctl daemon-reload
# Firewall first, so the upload network is never up without it.
systemctl enable gradwall-guest-firewall >/dev/null
systemctl restart gradwall-guest-firewall
systemctl enable gradwall-guest-dns >/dev/null
systemctl restart gradwall-guest-dns
if [ "$DOCKER" = 1 ]; then
  # Give the container the friendly name; compose recreates it only if the name changed.
  touch /etc/gradwall.env
  sed -i '/^GRADWALL_DOMAIN=/d' /etc/gradwall.env
  echo "GRADWALL_DOMAIN=$DOMAIN" >> /etc/gradwall.env
  (cd "$DEST" && docker compose up -d >/dev/null 2>&1) || echo "    Couldn't restart the gradwall container: run  cd $DEST && sudo docker compose up -d"
  for _ in $(seq 1 30); do curl -fs -o /dev/null "http://127.0.0.1:$(backend_port)/api/health" && break; sleep 1; done
else
  nginx -t && systemctl reload nginx
fi
echo "    Upload network sealed on $IFACE (10.43.0.1, upload page at http://$DOMAIN/)."

# Tell the wall, so its QR code joins the upload Wi-Fi (uses the moderator password from install.sh).
if [ -n "$G_SSID" ] && [ -f /etc/gradwall.env ]; then
  # shellcheck disable=SC1091
  . /etc/gradwall.env
  BODY="$(python3 -c 'import json,sys; print(json.dumps({"guest_wifi_ssid": sys.argv[1], "guest_wifi_password": sys.argv[2]}))' "$G_SSID" "$G_PASS")"
  if curl -fs -o /dev/null -u "setup:${GRADWALL_ADMIN_PASSWORD:-}" -H "Content-Type: application/json" -d "$BODY" \
      "http://127.0.0.1:$(backend_port)/api/admin/settings"; then
    echo "    Wall QR code now joins \"$G_SSID\" (turn it on/off in Settings)."
  else
    echo "    Couldn't update Settings automatically: enter the upload Wi-Fi name and password in Settings."
  fi
fi
