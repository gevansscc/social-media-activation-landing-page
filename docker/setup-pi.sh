#!/usr/bin/env bash
# Server Pi, Docker edition. On a fresh Raspberry Pi OS Lite (64-bit), from the gradwall folder:
#   sudo ./docker/setup-pi.sh
# Installs Docker (official packages), copies GradWall to /opt/gradwall, asks for the moderator
# password, then builds and starts the "gradwall" container. Safe to run again to update.
# The Pi itself keeps the networking (Wi-Fi, VLANs, upload-network firewall): after this, run
# deploy/setup-ap-network.sh or deploy/setup-hotspot.sh exactly as in the README.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Please run with sudo:  sudo ./docker/setup-pi.sh"; exit 1; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"
DEST=/opt/gradwall

ARCH="$(dpkg --print-architecture)"
case "$ARCH" in
  arm64|amd64) ;;
  *) echo "This is a 32-bit ($ARCH) system, such as a Raspberry Pi 2. Docker no longer supports 32-bit"
     echo "Raspberry Pi OS, so use the plain installer instead (same app, no container):  sudo ./install.sh"
     exit 1;;
esac
# shellcheck disable=SC1091
. /etc/os-release
case "${ID:-}" in ubuntu) DIST=ubuntu;; *) DIST=debian;; esac   # Raspberry Pi OS 64-bit reports debian
CODENAME="${VERSION_CODENAME:?cannot tell which OS release this is}"

# This script gives the machine to GradWall (it changes Docker's settings and turns off a host nginx).
# On a machine that also runs other things, use docker/setup-shared.sh instead.
if [ -f /etc/gradwall/shared.conf ]; then
  echo "This machine is set up to share with other services. Use:  sudo ./docker/setup-shared.sh"; exit 1
fi
if command -v docker >/dev/null 2>&1; then
  OTHERS="$(docker ps -a --format '{{.Names}}' 2>/dev/null | grep -vx gradwall | paste -sd, - || true)"
  if [ -n "$OTHERS" ]; then
    echo "Docker here already runs other containers ($OTHERS). This script would change Docker's network"
    echo "settings and cut them off. Use the shared-machine setup instead:  sudo ./docker/setup-shared.sh --help"
    exit 1
  fi
fi

echo "==> Base packages"
apt-get update -qq
apt-get install -y -qq ca-certificates curl nftables python3 >/dev/null

if ! docker compose version >/dev/null 2>&1; then
  echo "==> Installing Docker from download.docker.com ($DIST $CODENAME, $ARCH)"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/$DIST/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$ARCH signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$DIST $CODENAME stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -qq
  apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
fi

# Docker normally adds firewall rules that block forwarded traffic, which would cut the screens and
# admin laptop off from the internet the Pi shares. GradWall uses the host network, so turn that off.
echo "==> Docker settings (/etc/docker/daemon.json)"
mkdir -p /etc/docker
if [ -f /etc/docker/daemon.json ] && ! cmp -s /etc/docker/daemon.json "$SRC/docker/daemon.json"; then
  cp /etc/docker/daemon.json "/etc/docker/daemon.json.bak.$(date +%s)"
  echo "    (your previous daemon.json was backed up next to it)"
fi
if ! cmp -s "$SRC/docker/daemon.json" /etc/docker/daemon.json 2>/dev/null; then
  cp "$SRC/docker/daemon.json" /etc/docker/daemon.json
  systemctl restart docker
fi
systemctl enable --now docker >/dev/null 2>&1

# A non-Docker install from install.sh would hold port 80.
if systemctl is-enabled gradwall >/dev/null 2>&1; then
  echo "==> Turning off the non-Docker GradWall service (the container replaces it; data is kept)"
  systemctl disable --now gradwall >/dev/null 2>&1 || true
fi
if systemctl is-enabled nginx >/dev/null 2>&1; then
  echo "==> Turning off the Pi's own nginx (nginx runs inside the container)"
  systemctl disable --now nginx >/dev/null 2>&1 || true
fi

echo "==> Copying GradWall to $DEST"
mkdir -p "$DEST"
if [ "$SRC" != "$DEST" ]; then
  rm -rf "$DEST/server" "$DEST/web" "$DEST/deploy" "$DEST/docker"
  cp -r "$SRC/server" "$SRC/web" "$SRC/deploy" "$SRC/docker" "$SRC/Dockerfile" "$SRC/compose.yaml" "$SRC/.dockerignore" "$DEST/"
fi
chmod +x "$DEST"/deploy/*.sh "$DEST"/deploy/guest/*.sh "$DEST"/docker/*.sh
mkdir -p "$DEST/data/media"
chown -R 10001:10001 "$DEST/data"     # the container's "gradwall" user
install -d -m 755 /etc/gradwall /etc/gradwall/tls   # HTTPS certificate (deploy/setup-https.sh), shared read-only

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
  umask 022
  echo "Saved in /etc/gradwall.env (to change it later: edit it, then run this script again)."
fi

echo "==> Building and starting the container (the first build takes a few minutes)"
cd "$DEST"
docker compose up -d --build --remove-orphans
docker image prune -f >/dev/null 2>&1 || true

printf "==> Waiting for GradWall"
for _ in $(seq 1 60); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' gradwall 2>/dev/null)" = healthy ] && break
  printf "."; sleep 2
done
echo
if [ "$(docker inspect -f '{{.State.Health.Status}}' gradwall 2>/dev/null)" != healthy ]; then
  echo "GradWall did not come up. Last log lines:"; docker logs --tail 20 gradwall; exit 1
fi

echo "==> Host helper: set the clock, back up to a USB stick, shut down (from the admin page)"
install -m 644 "$DEST/deploy/host/gradwall-host.service" "$DEST/deploy/host/gradwall-host.path" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now gradwall-host.path >/dev/null 2>&1
python3 "$DEST/deploy/host/gradwall-host.py" status || echo "    (the host helper didn't start; see: sudo journalctl -u gradwall-host)"

IP="$(hostname -I | awk '{print $1}')"
cat <<DONE

Done. GradWall is running in Docker and starts by itself at every boot.
  Wall:        http://$IP/display/
  Moderation:  http://$IP/admin/

Next: make the show network (README section 3):
  sudo $DEST/deploy/setup-ap-network.sh --staff-ssid GradShow-Wall --guest-ssid GradShow-Share --guest-password 'share2026'
  (or, without an access point: sudo $DEST/deploy/setup-hotspot.sh --ssid GradShow-Wall --password '...')
Then HTTPS for the moderation page (optional, recommended):
  sudo $DEST/deploy/setup-https.sh

Handy:
  sudo docker ps                         is it running (and healthy)?
  sudo docker logs -f gradwall           live log
  sudo docker restart gradwall           restart it
DONE
