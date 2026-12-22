#!/usr/bin/env bash
# GradWall's Docker edition on an Ubuntu machine that also runs other things (a home server or test bench,
# e.g. a Mac mini with Jellyfin, WordPress and other containers), instead of a dedicated server Pi.
#
# The show network lives only on a SHOW PORT: an Ethernet port used for nothing else, usually a USB or
# Thunderbolt Ethernet adapter, cabled to the access point at the show. The machine's own network stays
# exactly as it is, and so do Docker's settings and your other services:
#   - GradWall answers only on the show addresses (10.42.0.1 staff, 10.43.0.1 uploads), plus a test port
#     on your home network (http://<this machine>:8090), so ports 80/443/8080 stay free for other things
#   - NetworkManager runs the show port only (it's installed if missing, and leaves every other port alone)
#   - two firewall rules let the show's screens and admin laptop through Docker's firewall to the internet
#   - the admin page can't shut this machine down, and backs up only to a USB stick named GRADWALL
#
#   sudo ./docker/setup-shared.sh --home-only                  just try it on your home network first (no
#                                                              show adapter needed; add --show-port later)
#   sudo ./docker/setup-shared.sh --list-ports                 which Ethernet ports this machine has
#   sudo ./docker/setup-shared.sh --show-port enx00e04c680001 --staff-ssid GradShow-Wall \
#        --guest-ssid GradShow-Share --guest-password 'share2026'
#   sudo ./docker/setup-shared.sh --check                      before each show: what would clash
#   sudo ./docker/setup-shared.sh --remove                     undo the show setup (keeps posts and photos)
#
# Options: --home-port 8090 (0 = none), --domain gradshow.internal, --guest-vlan 20, --guest-open
# Full guide: docs/SHARED-SERVER.md
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
DEST=/opt/gradwall
CONF=/etc/gradwall/shared.conf
NM_CONF=/etc/NetworkManager/conf.d/90-gradwall-show-port.conf
SHOW_PORT=""; HOME_PORT=8090; DOMAIN="gradshow.internal"; GUEST_VLAN=20
STAFF_SSID="GradShow-Wall"; G_SSID=""; G_PASS=""; G_OPEN=0; MODE=setup; HOME_ONLY=0
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a   # no apt pop-ups on a headless machine

while [ $# -gt 0 ]; do
  case "$1" in
    --show-port) SHOW_PORT="$2"; shift 2;;
    --home-port) HOME_PORT="$2"; shift 2;;
    --domain) DOMAIN="$(printf '%s' "$2" | tr '[:upper:]' '[:lower:]')"; shift 2;;
    --guest-vlan) GUEST_VLAN="$2"; shift 2;;
    --staff-ssid) STAFF_SSID="$2"; shift 2;;
    --guest-ssid) G_SSID="$2"; shift 2;;
    --guest-password) G_PASS="$2"; shift 2;;
    --guest-open) G_OPEN=1; shift;;
    --home-only) HOME_ONLY=1; shift;;
    --list-ports) MODE=list; shift;;
    --check) MODE=check; shift;;
    --remove) MODE=remove; shift;;
    -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0;;
    *) echo "Unknown option: $1 (try --help)"; exit 1;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "Please run with sudo:  sudo $0 $*"; exit 1; }

# ------------------------------------------------------------------ helpers
default_ifaces() { ip -4 route show default 2>/dev/null | sed -n 's/.* dev \([^ ]*\).*/\1/p' | sort -u; }
is_ethernet() {   # a physical Ethernet port (not Wi-Fi, not a bridge, VLAN, VPN or Docker network)
  local n="$1"
  [ -e "/sys/class/net/$n/device" ] && [ ! -d "/sys/class/net/$n/wireless" ] && [ "$(cat "/sys/class/net/$n/type" 2>/dev/null)" = 1 ]
}
list_ports() {
  local def n addrs state mac note
  def="$(default_ifaces)"
  printf '  %-18s %-19s %-6s %-24s %s\n' PORT MAC CABLE ADDRESS NOTE
  for n in /sys/class/net/*; do
    n="${n##*/}"
    is_ethernet "$n" || continue
    mac="$(cat "/sys/class/net/$n/address")"
    state="$( [ "$(cat "/sys/class/net/$n/carrier" 2>/dev/null)" = 1 ] && echo yes || echo no)"
    addrs="$(ip -4 -o addr show dev "$n" | awk '{print $4}' | paste -sd, -)"
    note=""
    grep -qx "$n" <<<"$def" && note="your home network (internet): never the show port"
    [ -z "$note" ] && [ "$(sed -n 's/^SHOW_PORT=//p' "$CONF" 2>/dev/null)" = "$n" ] && note="the show port"
    [ -z "$note" ] && [ -z "$addrs" ] && note="free: can be the show port"
    printf '  %-18s %-19s %-6s %-24s %s\n' "$n" "$mac" "$state" "${addrs:--}" "$note"
  done
}

# What would collide with the show on this machine: anything answering on ports 53/80/443/8080 on every
# address (or on the show's own addresses), and containers that publish those ports. Linux won't let a
# listener on every address share a port with GradWall's listener on 10.42.0.1, so whichever starts second
# fails; and Docker's published ports also catch traffic for every address on the machine, the show's included.
check_clashes() {
  local found=0 lport port proc addr name ports pol
  echo "==> Checking for clashes with the show network"
  while read -r lport proc; do
    port="${lport##*:}"; addr="${lport%:*}"
    case "$addr" in 0.0.0.0|"*"|"[::]"|::) ;; *) continue;; esac      # every address (GradWall's own use 10.42/43.0.1)
    case "$port" in 53|80|443|8080) ;; *) continue;; esac
    name="$(sed -n 's/.*(("\([^"]*\)".*/\1/p' <<<"$proc")"
    case "$name" in docker-proxy|"") continue;; esac      # containers are reported by name below
    echo "  !! $name answers on port $port on every address, so GradWall can't use that port for the show."
    echo "     Stop it before the show (e.g. sudo systemctl stop $name), or set it to listen on your home address only."
    found=1
  done < <(ss -Hltnp 2>/dev/null | awk '{print $4, $6}' | sort -u)
  if command -v docker >/dev/null; then
    while IFS=$'\t' read -r name ports; do
      [ "$name" = gradwall ] && continue
      for port in 80 443 8080 53; do
        if grep -qE "(^|, )(0\.0\.0\.0|\[::\]|::|10\.4[23]\.0\.1):$port->" <<<"$ports"; then
          pol="$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$name" 2>/dev/null || true)"
          echo "  !! Container \"$name\" publishes port $port on every address: GradWall can't start next to it (and it would take the show's traffic)."
          echo "     Before the show:  sudo docker stop $name"
          [ "$pol" = always ] && echo "     (Its restart policy is \"always\", so it comes back when Docker restarts: sudo docker update --restart unless-stopped $name)"
          found=1
        fi
      done
    done < <(docker ps --format '{{.Names}}\t{{.Ports}}' 2>/dev/null)
  fi
  if ip -4 route show | grep -vE "dev ${SHOW_PORT:-NONE}([. ]|$)" | grep -qE '^10\.4[23]\.0\.0/'; then
    echo "  !! Another network on this machine already uses 10.42.0.x or 10.43.0.x (ip route shows it). The show needs those."
    found=1
  fi
  [ "$found" = 0 ] && echo "  Nothing in the way: the show's ports are free."
  return $found
}

# ------------------------------------------------------------------ list / check
if [ "$MODE" = list ]; then
  echo "Ethernet ports on this machine:"; list_ports
  echo
  echo "Plug in the USB/Thunderbolt Ethernet adapter for the show, run this again, and use its name with --show-port."
  echo "USB adapters are usually called enx + their hardware address (e.g. enx00e04c680001)."
  exit 0
fi
if [ "$MODE" = check ]; then
  # shellcheck disable=SC1090
  [ -f "$CONF" ] && . "$CONF"
  check_clashes && exit 0 || exit 1
fi

# ------------------------------------------------------------------ remove
if [ "$MODE" = remove ]; then
  # shellcheck disable=SC1090
  [ -f "$CONF" ] && . "$CONF"
  if [ -x "$DEST/deploy/setup-ap-network.sh" ]; then "$DEST/deploy/setup-ap-network.sh" --remove || true; fi
  (cd "$DEST" 2>/dev/null && docker compose down) || true
  systemctl disable --now gradwall-forward.service gradwall-host.path 2>/dev/null || true
  "$DEST/docker/shared-forward.sh" del 2>/dev/null || true
  rm -f /etc/systemd/system/gradwall-forward.service /etc/systemd/system/gradwall-host.path /etc/systemd/system/gradwall-host.service
  rm -rf /etc/systemd/system/gradwall-host.service.d /etc/systemd/system/gradwall-host.path.d
  rm -f /etc/sysctl.d/60-gradwall.conf
  if command -v ufw >/dev/null; then   # the rules this script added (comment gradwall-...), newest first
    ufw status numbered 2>/dev/null | sed -n 's/^\[ *\([0-9]*\)\].*# gradwall-.*/\1/p' | sort -rn |
      while read -r n; do ufw --force delete "$n" >/dev/null || true; done
  fi
  if [ "${NM_INSTALLED_BY_GRADWALL:-0}" = 1 ]; then
    systemctl disable --now NetworkManager 2>/dev/null || true   # it was only here for the show port
  fi
  rm -f "$NM_CONF" "$CONF"
  systemctl daemon-reload
  if [ -L "$DEST/data" ]; then
    echo "Removed. Your posts, photos and settings are still in $(readlink "$DEST/data"); delete that folder to remove them too."
  else
    echo "Removed. Your posts, photos and settings are still in $DEST/data; delete that folder to remove them too."
  fi
  exit 0
fi

# ------------------------------------------------------------------ checks
command -v apt-get >/dev/null || { echo "This script is for Ubuntu or Debian (apt). See docs/SHARED-SERVER.md."; exit 1; }
ARCH="$(dpkg --print-architecture)"
case "$ARCH" in arm64|amd64) ;; *) echo "Docker needs a 64-bit system (this is $ARCH)."; exit 1;; esac
if [ "$HOME_ONLY" = 1 ]; then
  [ -z "$SHOW_PORT" ] || { echo "Use --home-only or --show-port, not both."; exit 1; }
  [ "$HOME_PORT" != 0 ] || { echo "--home-only needs a test port (--home-port 8090)."; exit 1; }
elif [ -z "$SHOW_PORT" ]; then
  echo "Which port is for the show? Ethernet ports on this machine:"; list_ports
  echo; echo "Run again with --show-port <name>. Plug the show's Ethernet adapter in first."
  echo "No adapter yet? Try it on your home network first:  sudo $0 --home-only"; exit 1
fi
if [ "$HOME_ONLY" = 0 ]; then
[[ "$SHOW_PORT" =~ ^[A-Za-z0-9_-]{1,15}$ ]] || { echo "--show-port must be a port name (letters and digits, up to 15)."; exit 1; }
[ -e "/sys/class/net/$SHOW_PORT" ] || { echo "There's no port called $SHOW_PORT. Is the adapter plugged in?"; list_ports; exit 1; }
is_ethernet "$SHOW_PORT" || { echo "$SHOW_PORT isn't a wired Ethernet port. The access point needs one."; exit 1; }
if grep -qx "$SHOW_PORT" <<<"$(default_ifaces)"; then
  echo "$SHOW_PORT is how this machine reaches your home network and the internet. The show needs a port of its own:"
  echo "a USB or Thunderbolt Ethernet adapter. (Using this one would hand out show addresses on your home network.)"
  exit 1
fi
OTHER_ADDR="$(ip -4 -o addr show dev "$SHOW_PORT" | awk '{print $4}' | grep -v '^10\.42\.0\.1/' || true)"
[ -z "$OTHER_ADDR" ] || { echo "$SHOW_PORT already has an address ($OTHER_ADDR), so something else uses it. Pick a free port."; exit 1; }
if command -v networkctl >/dev/null && networkctl list --no-legend 2>/dev/null | awk -v p="$SHOW_PORT" '$2 == p {print $5}' | grep -qE '^(configured|configuring)$'; then
  echo "$SHOW_PORT is set up in netplan (/etc/netplan/*.yaml), probably by a rule like 'en*'. Narrow that rule to your"
  echo "home port only (sudo netplan apply), then run this again, so the show port is left to GradWall."
  exit 1
fi
fi   # show port checks
if ! [[ "$GUEST_VLAN" =~ ^[0-9]{1,4}$ ]] || [ "$GUEST_VLAN" -gt 4094 ]; then
  echo "--guest-vlan is a number from 1 to 4094 (0 = no upload network)."; exit 1
fi
GUEST_IF="$SHOW_PORT.$GUEST_VLAN"; [ ${#GUEST_IF} -le 15 ] || GUEST_IF="gwvlan$GUEST_VLAN"   # as setup-ap-network.sh names it
[[ "$HOME_PORT" =~ ^[0-9]{1,5}$ ]] || { echo "--home-port is a port number (0 = none)."; exit 1; }
if [ "$HOME_PORT" != 0 ] && ss -Hltn "sport = :$HOME_PORT" | grep -q . && ! docker inspect gradwall >/dev/null 2>&1; then
  echo "Port $HOME_PORT is already in use here. Choose another with --home-port."; exit 1
fi
if [ -n "$G_SSID" ]; then
  [ "$G_OPEN" = 1 ] || [ ${#G_PASS} -ge 8 ] || { echo "Give --guest-password (8+ characters) or --guest-open."; exit 1; }
fi

# ------------------------------------------------------------------ packages
NM_WAS_THERE=0
systemctl is-active --quiet NetworkManager 2>/dev/null && NM_WAS_THERE=1
[ -f "$CONF" ] && grep -q '^NM_INSTALLED_BY_GRADWALL=1' "$CONF" && NM_WAS_THERE=0   # we added it on an earlier run

# NetworkManager runs only the show port, unless it already runs this machine's network (Ubuntu Desktop).
# Written before NetworkManager is installed, so it never touches your home port, not even once.
if [ "$NM_WAS_THERE" = 0 ] && [ "$HOME_ONLY" = 0 ]; then   # (home test only: no NetworkManager)
  mkdir -p "$(dirname "$NM_CONF")"
  cat > "$NM_CONF" <<EOF
# Made by GradWall's docker/setup-shared.sh: NetworkManager runs the show's port (and its VLANs), nothing else.
[keyfile]
unmanaged-devices=*,except:interface-name:$SHOW_PORT,except:interface-name:$SHOW_PORT.*,except:interface-name:gwvlan*
EOF
fi

apt-get update -qq
if [ "$HOME_ONLY" = 1 ]; then
  echo "==> Packages (Docker if missing)"
  apt-get install -y -qq ca-certificates curl python3 >/dev/null
else
  echo "==> Packages (NetworkManager, nftables, Docker if missing)"
  apt-get install -y -qq ca-certificates curl nftables iptables python3 network-manager dnsmasq-base >/dev/null
fi
if ! docker compose version >/dev/null 2>&1; then
  # shellcheck disable=SC1091
  . /etc/os-release
  case "${ID:-}" in ubuntu) DIST=ubuntu;; *) DIST=debian;; esac
  echo "==> Installing Docker from download.docker.com ($DIST ${VERSION_CODENAME:-}, $ARCH)"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/$DIST/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$ARCH signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$DIST ${VERSION_CODENAME:?} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -qq
  apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
fi
systemctl enable --now docker >/dev/null 2>&1
if [ "$HOME_ONLY" = 0 ]; then
  systemctl enable NetworkManager >/dev/null 2>&1
  systemctl restart NetworkManager
  for _ in $(seq 1 20); do nmcli -t -f DEVICE dev 2>/dev/null | grep -qx "$SHOW_PORT" && break; sleep 0.5; done
fi

mkdir -p /etc/gradwall
cat > "$CONF" <<EOF
# docker/setup-shared.sh: GradWall shares this machine with other things.
SHOW_PORT=$SHOW_PORT
NM_INSTALLED_BY_GRADWALL=$([ "$NM_WAS_THERE" = 0 ] && echo 1 || echo 0)
HOME_ONLY=$HOME_ONLY
EOF

# nginx binds the show addresses even while the show adapter is unplugged (at home)
echo "net.ipv4.ip_nonlocal_bind = 1" > /etc/sysctl.d/60-gradwall.conf
sysctl -q -p /etc/sysctl.d/60-gradwall.conf

# ------------------------------------------------------------------ GradWall
echo "==> Copying GradWall to $DEST"
mkdir -p "$DEST"
if [ "$SRC" != "$DEST" ]; then
  rm -rf "$DEST/server" "$DEST/web" "$DEST/deploy" "$DEST/docker"
  cp -r "$SRC/server" "$SRC/web" "$SRC/deploy" "$SRC/docker" "$SRC/Dockerfile" "$SRC/compose.yaml" "$SRC/.dockerignore" "$DEST/"
fi
chmod +x "$DEST"/deploy/*.sh "$DEST"/deploy/guest/*.sh "$DEST"/docker/*.sh
# Docker from the Snap store (Ubuntu Server offers it) can't see /opt, so the data lives in the one folder it
# can (/var/snap/docker/common), and /opt/gradwall/data points there for everything else.
SNAP_DATA=/var/snap/docker/common/gradwall-data
if [[ "$(docker info --format '{{.DockerRootDir}}' 2>/dev/null)" == /var/snap/docker/* ]]; then
  echo "    Docker is the Snap version: GradWall's data goes in $SNAP_DATA"
  mkdir -p "$SNAP_DATA"
  if [ -d "$DEST/data" ] && [ ! -L "$DEST/data" ]; then
    cp -a "$DEST/data/." "$SNAP_DATA/"
    rm -rf "${DEST:?}/data"
  fi
  ln -sfn "$SNAP_DATA" "$DEST/data"
  # Snap Docker's own sandbox stops containers with no-new-privileges from starting ("exec /sbin/docker-init:
  # operation not permitted"). The rest of the lock-down (read-only, no capabilities, not root) stays.
  printf 'GRADWALL_DATA_DIR=%s\nGRADWALL_NO_NEW_PRIVILEGES=false\n' "$SNAP_DATA" > "$DEST/.env"
else
  rm -f "$DEST/.env"
fi
mkdir -p "$DEST/data/media"
chown -R 10001:10001 "$DEST/data/"     # the container's "gradwall" user (the / follows the Snap link)
install -d -m 755 /etc/gradwall/tls

if [ ! -f /etc/gradwall.env ] || ! grep -q '^GRADWALL_ADMIN_PASSWORD=.' /etc/gradwall.env; then
  echo
  echo "Choose a password for the moderation page (letters and numbers are safest)."
  while true; do
    read -rsp "Password: " PW; echo
    [ ${#PW} -ge 6 ] && break
    echo "Use at least 6 characters."
  done
  ( umask 077; printf 'GRADWALL_ADMIN_PASSWORD=%s\n' "$PW" > /etc/gradwall.env )
fi
# Answer only on the show network (+ the home test port), so other services keep ports 80/443/8080.
# (--home-only: just the test port, so nothing else on this machine has to give up 80 or 8080.)
sed -i '/^GRADWALL_\(LISTEN\|GUEST_LISTEN\|HOME_PORT\|HOME_ONLY\)=/d' /etc/gradwall.env
if [ "$HOME_ONLY" = 1 ]; then
  { echo "GRADWALL_HOME_ONLY=1"; echo "GRADWALL_HOME_PORT=$HOME_PORT"; } >> /etc/gradwall.env
else
  { echo "GRADWALL_LISTEN=10.42.0.1"; echo "GRADWALL_GUEST_LISTEN=10.43.0.1"
    [ "$HOME_PORT" != 0 ] && echo "GRADWALL_HOME_PORT=$HOME_PORT"; } >> /etc/gradwall.env
fi

echo "==> Building and starting the GradWall container (the first build takes a few minutes)"
(cd "$DEST" && docker compose up -d --build --remove-orphans)
printf "==> Waiting for GradWall"
for _ in $(seq 1 60); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' gradwall 2>/dev/null)" = healthy ] && break
  printf "."; sleep 2
done
echo
[ "$(docker inspect -f '{{.State.Health.Status}}' gradwall 2>/dev/null)" = healthy ] || {
  echo "GradWall did not come up. Last log lines:"; docker logs --tail 20 gradwall; exit 1; }

if [ "$HOME_ONLY" = 1 ]; then
  if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q '^Status: active'; then
    echo "==> ufw is on: opening the test port $HOME_PORT"
    ufw allow "$HOME_PORT/tcp" comment gradwall-home-test >/dev/null
  fi
else
echo "==> Firewall: let the show's staff network through to the internet"
install -m 644 "$DEST/docker/gradwall-forward.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable gradwall-forward.service >/dev/null 2>&1
systemctl restart gradwall-forward.service
if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q '^Status: active'; then
  echo "    ufw is on: allowing the show network"
  ufw allow in on "$SHOW_PORT" comment gradwall-staff >/dev/null
  ufw route allow in on "$SHOW_PORT" comment gradwall-staff >/dev/null
  [ "$HOME_PORT" = 0 ] || ufw allow "$HOME_PORT/tcp" comment gradwall-home-test >/dev/null
  if [ "$GUEST_VLAN" != 0 ]; then
    for r in "53" "67 proto udp" "8080 proto tcp"; do
      # shellcheck disable=SC2086
      ufw allow in on "$GUEST_IF" to any port $r comment gradwall-upload >/dev/null
    done
  fi
fi
fi   # show firewall

echo "==> Host helper: clock, USB backups (only to a stick named GRADWALL), no shutting down from the admin page"
# The helper never follows links in the data folder, so with Snap Docker it's given the real folder.
DATA_REAL="$(readlink -f "$DEST/data")"
mkdir -p /etc/systemd/system/gradwall-host.service.d /etc/systemd/system/gradwall-host.path.d
cat > /etc/systemd/system/gradwall-host.service.d/shared.conf <<EOF
# docker/setup-shared.sh: this machine runs other things too.
[Service]
Environment=GRADWALL_ALLOW_SHUTDOWN=0 GRADWALL_BACKUP_LABEL=GRADWALL GRADWALL_DATA=$DATA_REAL
EOF
if [ "$DATA_REAL" != "$DEST/data" ]; then
  printf '# docker/setup-shared.sh: the data folder is elsewhere (Snap Docker).\n[Path]\nDirectoryNotEmpty=%s/host/requests\n' \
    "$DATA_REAL" > /etc/systemd/system/gradwall-host.path.d/shared.conf
else
  rm -f /etc/systemd/system/gradwall-host.path.d/shared.conf
fi
install -m 644 "$DEST/deploy/host/gradwall-host.service" "$DEST/deploy/host/gradwall-host.path" /etc/systemd/system/
systemctl daemon-reload
systemctl enable gradwall-host.path >/dev/null 2>&1
systemctl restart gradwall-host.path
GRADWALL_ALLOW_SHUTDOWN=0 GRADWALL_BACKUP_LABEL=GRADWALL GRADWALL_DATA="$DATA_REAL" python3 "$DEST/deploy/host/gradwall-host.py" status || true

HOST_IP="$(ip -4 -o route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')"
if [ "$HOME_ONLY" = 1 ]; then
  cat <<DONE

Done. GradWall runs in Docker beside your other services, on your home network only, and starts at every boot.
  Moderation page:   http://${HOST_IP:-<this machine>}:$HOME_PORT/admin/
  The wall:          http://${HOST_IP:-<this machine>}:$HOME_PORT/display/
  Phone uploads:     http://${HOST_IP:-<this machine>}:$HOME_PORT/submit/
  Listening station: http://${HOST_IP:-<this machine>}:$HOME_PORT/listen/
  Voice booth:       through an SSH tunnel (docs/SHARED-SERVER.md, step 5)

Your network settings weren't touched. For the show, plug in a USB Ethernet adapter and run this again with
--show-port (sudo $DEST/docker/setup-shared.sh --list-ports shows its name). Posts, photos and settings stay.
Undo:              sudo $DEST/docker/setup-shared.sh --remove
DONE
  exit 0
fi

echo "==> The show network on $SHOW_PORT"
NETARGS=(--trunk "$SHOW_PORT" --guest-vlan "$GUEST_VLAN" --staff-ssid "$STAFF_SSID" --domain "$DOMAIN")
[ -n "$G_SSID" ] && NETARGS+=(--guest-ssid "$G_SSID")
[ "$G_OPEN" = 1 ] && NETARGS+=(--guest-open)
[ -n "$G_PASS" ] && NETARGS+=(--guest-password "$G_PASS")
"$DEST/deploy/setup-ap-network.sh" "${NETARGS[@]}" || echo "!! The show network setup reported a problem (above)."

echo
check_clashes || echo "     (Run  sudo $DEST/docker/setup-shared.sh --check  again before the show.)"
cat <<DONE

Done. GradWall runs in Docker beside your other services, and starts by itself at every boot.
  At home, to try it:   http://${HOST_IP:-<this machine>}:$HOME_PORT/admin/   (and /display/)
  At the show:          http://$DOMAIN/admin/   on the staff Wi-Fi ($STAFF_SSID)
  The show port:        $SHOW_PORT, cabled to the access point's PoE injector. Never plug it into your home network.

Before each show:       sudo $DEST/docker/setup-shared.sh --check
HTTPS (optional):       sudo $DEST/deploy/setup-https.sh
Undo:                   sudo $DEST/docker/setup-shared.sh --remove
DONE
