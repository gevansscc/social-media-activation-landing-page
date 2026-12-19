#!/usr/bin/env bash
# One-time setup on Raspberry Pi OS (Bookworm or newer). Run from this folder:  sudo ./install.sh
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Please run with sudo:  sudo ./install.sh"; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST=/opt/gradwall

echo "==> Installing nginx, python3, ffmpeg (for videos) and openssl (for HTTPS)"
apt-get update -qq
apt-get install -y -qq nginx python3 curl ffmpeg openssl >/dev/null

echo "==> Creating service user and copying files to $DEST"
id gradwall &>/dev/null || useradd --system --home-dir "$DEST" --shell /usr/sbin/nologin gradwall
mkdir -p "$DEST"
if [ "$SRC" != "$DEST" ]; then
  rm -rf "$DEST/server" "$DEST/web" "$DEST/deploy"
  cp -r "$SRC/server" "$SRC/web" "$SRC/deploy" "$DEST/"
fi
mkdir -p "$DEST/data/media"
chown -R gradwall:gradwall "$DEST/data"
chmod 755 "$DEST" "$DEST/data" "$DEST/data/media"
chmod +x "$DEST/deploy/kiosk.sh" "$DEST/deploy/setup-https.sh"
install -d -m 755 /etc/gradwall /etc/gradwall/tls   # HTTPS certificate, once deploy/setup-https.sh has made it

if [ ! -f /etc/gradwall.env ]; then
  echo
  echo "Choose a password for the moderation page (letters and numbers are safest)."
  while true; do
    read -rsp "Password: " PW; echo
    [ ${#PW} -ge 6 ] && break
    echo "Use at least 6 characters."
  done
  umask 077
  printf 'GRADWALL_ADMIN_PASSWORD=%s\n' "$PW" > /etc/gradwall.env
  echo "Saved in /etc/gradwall.env (edit it, then: sudo systemctl restart gradwall)"
fi

echo "==> Setting up nginx and the gradwall service"
cp "$DEST/deploy/gradwall.service" /etc/systemd/system/gradwall.service
cp "$DEST/deploy/nginx-gradwall.conf" /etc/nginx/sites-available/gradwall
ln -sf /etc/nginx/sites-available/gradwall /etc/nginx/sites-enabled/gradwall
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl daemon-reload
systemctl enable --now gradwall
systemctl restart gradwall
systemctl enable nginx
systemctl reload nginx || systemctl restart nginx

echo "==> Host helper: set the clock, back up to a USB stick, shut down (from the admin page)"
install -m 644 "$DEST/deploy/host/gradwall-host.service" "$DEST/deploy/host/gradwall-host.path" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now gradwall-host.path >/dev/null 2>&1
python3 "$DEST/deploy/host/gradwall-host.py" status || echo "    (the host helper didn't start; see: sudo journalctl -u gradwall-host)"

sleep 1
IP="$(hostname -I | awk '{print $1}')"
echo
echo "Done."
echo "  Wall:        http://$IP/display/"
echo "  Moderation:  http://$IP/admin/"
echo "  Phone page:  http://$IP/submit/"
echo
echo "Next:"
echo "  1. Make the show network. With a Wi-Fi access point on the Pi's Ethernet port (recommended):"
echo "       sudo $DEST/deploy/setup-ap-network.sh --staff-ssid GradShow-Wall --guest-ssid GradShow-Share --guest-password 'share2026'"
echo "     Or with the Pi's own Wi-Fi (small rooms, Plan B):"
echo "       sudo $DEST/deploy/setup-hotspot.sh --ssid GradShow-Wall --password 'choose-a-passphrase'"
echo "     On the show network the server is then at http://gradshow.internal (fallback http://10.42.0.1)."
echo "  2. HTTPS for the moderation page (optional, recommended):  sudo $DEST/deploy/setup-https.sh"
echo "  3. Set up each screen Pi with deploy/setup-display.sh (see README, section 3)."
echo "  4. Open http://gradshow.internal/admin/ > Settings and set the hashtag."
