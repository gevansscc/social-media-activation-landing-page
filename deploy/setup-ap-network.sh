#!/usr/bin/env bash
# Run the show network through a dedicated Wi-Fi ACCESS POINT (better range than the Pi's own Wi-Fi).
# The Pi stays the router and gatekeeper; the access point only broadcasts the Wi-Fi.
#
#   internet ── Pi uplink (USB-Ethernet adapter, phone USB tethering, or the Pi's built-in Wi-Fi)
#                  │
#             SERVER PI  eth0 ═══ one cable ═══ PoE injector ═══ ACCESS POINT (on a stand, 8-10 ft up)
#                  ├─ staff network   untagged     10.42.0.1/24  → Wi-Fi "GradShow-Wall"  (screens, admin; internet)
#                  └─ upload network  VLAN 20      10.43.0.1/24  → Wi-Fi "GradShow-Share" (upload page only)
#
# Usage (on the server Pi, after install.sh):
#   sudo ./deploy/setup-ap-network.sh --staff-ssid GradShow-Wall --guest-ssid GradShow-Share --guest-password 'share2026'
#
# Options:
#   --trunk eth0             Pi port the access point is cabled to (default eth0, the built-in port)
#   --staff-vlan 0           VLAN for the staff network; 0 = untagged (default, simplest for most access points)
#   --guest-vlan 20          VLAN for the upload network (default 20); 0 = no upload network
#   --staff-ssid NAME        staff Wi-Fi name, printed on the setup sheet (the access point broadcasts it)
#   --guest-ssid NAME        upload Wi-Fi name: printed on the sheet and given to the wall's QR code
#   --guest-password PASS    upload Wi-Fi password (or --guest-open), for the QR code
#   --uplink-ssid NAME --uplink-password PASS [--uplink-iface wlan0]
#                            get internet from the venue Wi-Fi using the Pi's built-in Wi-Fi
#   --domain gradshow.internal   friendly address (see setup-hotspot.sh --help)
#   --remove                 remove this setup
set -euo pipefail

TRUNK="eth0"; STAFF_VLAN=0; GUEST_VLAN=20; STAFF_SSID="GradShow-Wall"; G_SSID=""; G_PASS=""; G_OPEN=0
UP_SSID=""; UP_PASS=""; UP_IFACE="wlan0"; DOMAIN="gradshow.internal"; REMOVE=0; DEST=/opt/gradwall
while [ $# -gt 0 ]; do
  case "$1" in
    --trunk) TRUNK="$2"; shift 2;;
    --staff-vlan) STAFF_VLAN="$2"; shift 2;;
    --guest-vlan) GUEST_VLAN="$2"; shift 2;;
    --staff-ssid) STAFF_SSID="$2"; shift 2;;
    --guest-ssid) G_SSID="$2"; shift 2;;
    --guest-password) G_PASS="$2"; shift 2;;
    --guest-open) G_OPEN=1; shift;;
    --uplink-ssid) UP_SSID="$2"; shift 2;;
    --uplink-password) UP_PASS="$2"; shift 2;;
    --uplink-iface) UP_IFACE="$2"; shift 2;;
    --domain) DOMAIN="$(printf '%s' "$2" | tr '[:upper:]' '[:lower:]')"; shift 2;;
    --remove) REMOVE=1; shift;;
    -h|--help) sed -n '/^set -euo/q;2,$p' "$0"; exit 0;;
    *) echo "Unknown option: $1 (try --help)"; exit 1;;
  esac
done

[ "$(id -u)" = 0 ] || { echo "Please run with sudo."; exit 1; }
command -v nmcli >/dev/null || { echo "NetworkManager (nmcli) is required. Raspberry Pi OS Bookworm or newer has it."; exit 1; }

remove_ours() {
  for c in gradwall-staff gradwall-trunk gradwall-guest gradwall-ap; do nmcli con delete "$c" >/dev/null 2>&1 || true; done
}

if [ "$REMOVE" = 1 ]; then
  remove_ours
  systemctl disable --now gradwall-guest-dns gradwall-guest-firewall 2>/dev/null || true
  rm -f /etc/systemd/system/gradwall-guest-*.service /etc/nginx/sites-enabled/gradwall-guest
  rm -f /etc/NetworkManager/dnsmasq-shared.d/gradwall.conf
  systemctl reload nginx 2>/dev/null || true
  echo "Access-point network setup removed."; exit 0
fi

# ------------------------------------------------------------------ checks
[[ "$STAFF_VLAN" =~ ^[0-9]+$ && "$GUEST_VLAN" =~ ^[0-9]+$ ]] || { echo "VLAN ids are numbers (0 = untagged / none)."; exit 1; }
{ [ "$STAFF_VLAN" -le 4094 ] && [ "$GUEST_VLAN" -le 4094 ]; } || { echo "VLAN ids go up to 4094."; exit 1; }
[ "$GUEST_VLAN" = 0 ] || [ "$GUEST_VLAN" != "$STAFF_VLAN" ] || { echo "Staff and upload networks need different VLANs."; exit 1; }
[ "$GUEST_VLAN" != 1 ] || echo "!! VLAN 1 is often the access point's default/untagged VLAN. 20 is a safer choice."
[[ "$DOMAIN" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || {
  echo "--domain must look like gradshow.internal"; exit 1; }
if [ -n "$G_SSID" ]; then
  [ "$G_OPEN" = 1 ] || [ ${#G_PASS} -ge 8 ] || { echo "Give --guest-password (8+ characters) or --guest-open."; exit 1; }
  [ "$G_OPEN" = 1 ] && G_PASS=""
fi
nmcli dev show "$TRUNK" >/dev/null 2>&1 || { echo "No port $TRUNK. Available:"; nmcli -t -f DEVICE,TYPE dev; exit 1; }
[ -z "$UP_SSID" ] || [ "$UP_IFACE" != "$TRUNK" ] || { echo "The uplink can't be the access-point port."; exit 1; }
[ "$GUEST_VLAN" = 0 ] || [ -d "$DEST/deploy/guest" ] || { echo "Run install.sh or docker/setup-pi.sh first."; exit 1; }

# A VLAN's interface is "<port>.<vlan>" (eth0.20), or "gwvlan<vlan>" when that would pass Linux's
# 15-character limit (USB adapters are called enx + 12 characters).
vlan_if() { local n="$TRUNK.$1"; [ ${#n} -le 15 ] || n="gwvlan$1"; echo "$n"; }
STAFF_IF="$TRUNK"; [ "$STAFF_VLAN" != 0 ] && STAFF_IF="$(vlan_if "$STAFF_VLAN")"
GUEST_IF="$(vlan_if "$GUEST_VLAN")"

# ------------------------------------------------------------------ clean slate
echo "==> Replacing any earlier GradWall network setup (including the Pi's own hotspot)"
remove_ours
# Stop NetworkManager's automatic "Wired connection" on the access-point port, so the port
# only ever runs our networks (it must not hand the port to some other network).
while IFS=: read -r name type; do
  case "$name" in gradwall-*) continue;; esac
  [ "$type" = "802-3-ethernet" ] || continue
  bound="$(nmcli -g connection.interface-name con show "$name" 2>/dev/null || true)"
  active="$(nmcli -g GENERAL.DEVICES con show "$name" 2>/dev/null || true)"
  if [ "$bound" = "$TRUNK" ] || [ "$active" = "$TRUNK" ]; then
    nmcli con modify "$name" connection.autoconnect no || true
    nmcli con down "$name" >/dev/null 2>&1 || true
  fi
done < <(nmcli -t -f NAME,TYPE con show)

# ------------------------------------------------------------------ staff network (screens + admin, shares internet)
echo "==> Staff network on $STAFF_IF (10.42.0.1)"
SHARED=(ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method disabled connection.autoconnect-priority 100)
if [ "$STAFF_VLAN" = 0 ]; then
  nmcli con add type ethernet ifname "$TRUNK" con-name gradwall-staff autoconnect yes "${SHARED[@]}" >/dev/null
else
  nmcli con add type ethernet ifname "$TRUNK" con-name gradwall-trunk autoconnect yes \
    ipv4.method disabled ipv6.method disabled connection.autoconnect-priority 100 >/dev/null
  nmcli con add type vlan ifname "$STAFF_IF" dev "$TRUNK" id "$STAFF_VLAN" con-name gradwall-staff autoconnect yes "${SHARED[@]}" >/dev/null
fi
mkdir -p /etc/NetworkManager/dnsmasq-shared.d
printf 'address=/%s/10.42.0.1\n' "$DOMAIN" > /etc/NetworkManager/dnsmasq-shared.d/gradwall.conf
grep -q "[[:space:]]$DOMAIN\$" /etc/hosts || printf '10.42.0.1\t%s\n' "$DOMAIN" >> /etc/hosts

# ------------------------------------------------------------------ sealed-off upload network
if [ "$GUEST_VLAN" != 0 ]; then
  echo "==> Sealed-off upload network on $GUEST_IF (VLAN $GUEST_VLAN, 10.43.0.1)"
  "$DEST/deploy/guest/enable-guest.sh" --iface "$GUEST_IF" --domain "$DOMAIN" --ssid "$G_SSID" --password "$G_PASS"
  nmcli con add type vlan ifname "$GUEST_IF" dev "$TRUNK" id "$GUEST_VLAN" con-name gradwall-guest autoconnect yes \
    ipv4.method manual ipv4.addresses 10.43.0.1/24 ipv4.never-default yes ipv6.method disabled >/dev/null
fi

# ------------------------------------------------------------------ internet uplink over the Pi's own Wi-Fi
if [ -n "$UP_SSID" ]; then
  echo "==> Joining venue Wi-Fi \"$UP_SSID\" on $UP_IFACE for internet"
  nmcli con delete gradwall-uplink >/dev/null 2>&1 || true
  if [ -n "$UP_PASS" ]; then UPSEC=(wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$UP_PASS"); else UPSEC=(); fi
  nmcli con add type wifi ifname "$UP_IFACE" con-name gradwall-uplink autoconnect yes ssid "$UP_SSID" \
    802-11-wireless.powersave 2 "${UPSEC[@]}" >/dev/null
  nmcli con up gradwall-uplink >/dev/null || echo "!! Could not join \"$UP_SSID\" yet: check the name/password, then: sudo nmcli con up gradwall-uplink"
fi

nmcli con up gradwall-staff >/dev/null || echo "!! Staff network didn't start. Is the access point (or anything) plugged into $TRUNK?"
if [ "$GUEST_VLAN" != 0 ]; then nmcli con up gradwall-guest >/dev/null || echo "!! Upload network didn't start."; fi
sleep 2

# ------------------------------------------------------------------ setup sheet for the access point
VL() { [ "$1" = 0 ] && echo "none (untagged)" || echo "$1"; }
cat <<SHEET

==================================================================================
 Set up the ACCESS POINT like this (in its own app or web page):
==================================================================================
 Cabling      Pi $TRUNK → PoE injector "Data/LAN in"; injector "PoE out" → access point
              Wired screens: Pi $TRUNK → switch; the switch → injector (or a PoE switch port) → access point,
              and each screen into the switch (docs/NETWORK-TRAFFIC.md, "Wiring the screens")
 Mode         Access point / bridge mode. NOT router mode, and its own DHCP server OFF (if it has one).
              (The Pi hands out every address.)
 Management   leave on the default untagged network: it gets an address from the Pi.
 Admin login  change the default password; turn off WPS and remote/cloud access you don't use.

 Wi-Fi 1      Name "$STAFF_SSID"   security WPA2/WPA3 Personal, long staff passphrase
              VLAN: $(VL "$STAFF_VLAN")   bands: all it has   (admin laptop, staff, and any screens on Wi-Fi)
SHEET
if [ "$GUEST_VLAN" != 0 ]; then
  if [ -n "$G_PASS" ]; then GSEC="WPA2 Personal, password: $G_PASS"; elif [ -n "$G_SSID" ]; then GSEC="open (no password)"; else GSEC="WPA2 Personal with a simple password, or open"; fi
  cat <<SHEET
 Wi-Fi 2      Name "${G_SSID:-GradShow-Share}"   security $GSEC
              VLAN: $GUEST_VLAN   client/guest isolation: ON   (upload page only)
SHEET
fi
cat <<SHEET
 Placement    on a stand 8-10 ft up, central to the floor (and to any screens on Wi-Fi), clear of metal.
==================================================================================

 Server:      http://$DOMAIN   (fallback http://10.42.0.1)
 Screens:     run deploy/setup-display.sh on each: --wired (on the switch) or --ssid "$STAFF_SSID"
 Who's on:    cat /var/lib/NetworkManager/dnsmasq-*.leases   (staff: finds the access point's address)
SHEET
if [ "$GUEST_VLAN" != 0 ]; then
  cat <<SHEET

 CHECK THE SEAL with a phone on "${G_SSID:-GradShow-Share}" (a wrong VLAN on the access point
 puts guests on the staff network without any error):
   1. Its Wi-Fi details show an address starting 10.43.0.  (10.42.0.x = VLAN not set: fix it)
   2. http://$DOMAIN/admin/ shows the upload page, not a password prompt.
   3. Any website (e.g. http://example.com) also shows the upload page.
SHEET
fi
if curl -fs -m 5 -o /dev/null https://bsky.social; then
  echo " Internet:    OK, shared with the staff network."
else
  echo " Internet:    NOT reachable yet. Plug a USB-Ethernet adapter into the venue's network jack,"
  echo "              USB-tether a phone, or rerun with --uplink-ssid to use the venue Wi-Fi."
  echo "              (The wall and uploads keep working without it.)"
fi
