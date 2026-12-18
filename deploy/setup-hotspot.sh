#!/usr/bin/env bash
# Turn the SERVER Pi into the show's private Wi-Fi network and internet gateway.
#
#   Screens + admin laptop ))) Wi-Fi "GradShow-Wall" ))) SERVER PI ===(uplink)=== internet
#                                     10.42.0.0/24          10.42.0.1
#
# The uplink can be: Ethernet (best), a phone on USB tethering, or a second USB Wi-Fi adapter.
# Devices on the show network get internet through the Pi as well (so the admin laptop can open
# original posts). The server answers at http://gradshow.internal (choose another name with --domain)
# and always at http://10.42.0.1 as a fallback.
#
# Usage (on the server Pi, after install.sh):
#   sudo ./deploy/setup-hotspot.sh --ssid GradShow-Wall --password 'long-passphrase'
# Options:
#   --ap-iface wlan0        Wi-Fi interface that broadcasts the show network (default wlan0).
#                           For more range, plug in a USB Wi-Fi adapter with an antenna and use it here.
#   --band bg|a             bg = 2.4 GHz (default: longer range, better through walls); a = 5 GHz (faster, shorter)
#   --channel 1|6|11        2.4 GHz channel (default 6). Pick the least crowded one: nmcli dev wifi list
#   --uplink-ssid NAME --uplink-password PASS [--uplink-iface wlan1]
#                           connect a SECOND Wi-Fi adapter to the venue's internet Wi-Fi
#   --domain gradshow.internal
#                           friendly address on the show network. Ending it in .internal is safest: that
#                           ending is reserved for private networks, so it never clashes with a real site.
#                           A name under a domain the program owns (e.g. wall.yourschool.edu) also works.
#   --country US            Wi-Fi regulatory country (default US)
#   --guest-ssid GradShow-Share --guest-password 'simple-pass'   (or --guest-open for no password)
#                           ALSO broadcast a sealed-off UPLOAD Wi-Fi on a second adapter (--guest-iface, default
#                           wlan1). Guests on it reach only the upload page: not the screens, not the admin
#                           page, not the internet, and not each other. The page pops up when they join.
#   --guest-iface wlan1     adapter for the upload Wi-Fi (a USB adapter; needs to support AP mode)
#   --guest-channel 11      its 2.4 GHz channel (default 11, away from the show network's channel 6)
#   --remove                take the hotspot (and upload Wi-Fi) down and delete them
set -euo pipefail

SSID="GradShow-Wall"; PASS=""; DOMAIN="gradshow.internal"; AP_IFACE="wlan0"; BAND="bg"; CHANNEL="6"; COUNTRY="US"
UP_SSID=""; UP_PASS=""; UP_IFACE="wlan1"; REMOVE=0
G_SSID=""; G_PASS=""; G_OPEN=0; G_IFACE="wlan1"; G_CHANNEL="11"; DEST=/opt/gradwall
while [ $# -gt 0 ]; do
  case "$1" in
    --ssid) SSID="$2"; shift 2;;
    --password) PASS="$2"; shift 2;;
    --ap-iface) AP_IFACE="$2"; shift 2;;
    --band) BAND="$2"; shift 2;;
    --channel) CHANNEL="$2"; shift 2;;
    --country) COUNTRY="$2"; shift 2;;
    --domain) DOMAIN="$(printf '%s' "$2" | tr '[:upper:]' '[:lower:]')"; shift 2;;
    --uplink-ssid) UP_SSID="$2"; shift 2;;
    --uplink-password) UP_PASS="$2"; shift 2;;
    --uplink-iface) UP_IFACE="$2"; shift 2;;
    --guest-ssid) G_SSID="$2"; shift 2;;
    --guest-password) G_PASS="$2"; shift 2;;
    --guest-open) G_OPEN=1; shift;;
    --guest-iface) G_IFACE="$2"; shift 2;;
    --guest-channel) G_CHANNEL="$2"; shift 2;;
    --remove) REMOVE=1; shift;;
    -h|--help) sed -n '/^set -euo/q;2,$p' "$0"; exit 0;;
    *) echo "Unknown option: $1 (try --help)"; exit 1;;
  esac
done

[ "$(id -u)" = 0 ] || { echo "Please run with sudo."; exit 1; }
command -v nmcli >/dev/null || { echo "NetworkManager (nmcli) is required. Raspberry Pi OS Bookworm or newer has it."; exit 1; }

if [ "$REMOVE" = 1 ]; then
  nmcli con delete gradwall-ap 2>/dev/null || true
  nmcli con delete gradwall-guest 2>/dev/null || true
  systemctl disable --now gradwall-guest-dns gradwall-guest-firewall 2>/dev/null || true
  rm -f /etc/systemd/system/gradwall-guest-*.service /etc/nginx/sites-enabled/gradwall-guest
  systemctl reload nginx 2>/dev/null || true
  rm -f /etc/NetworkManager/dnsmasq-shared.d/gradwall.conf
  echo "Hotspot removed."; exit 0
fi

[ ${#PASS} -ge 8 ] || { echo "Choose a Wi-Fi password of at least 8 characters: --password '...'"; exit 1; }
if [ -n "$G_SSID" ]; then
  [ "$G_OPEN" = 1 ] || [ ${#G_PASS} -ge 8 ] || {
    echo "Upload Wi-Fi: give --guest-password (8+ characters) or --guest-open for a network with no password."; exit 1; }
  [ "$G_OPEN" = 1 ] && G_PASS=""
  [ "$G_IFACE" != "$AP_IFACE" ] || { echo "The upload Wi-Fi needs its own adapter (--guest-iface), not $AP_IFACE."; exit 1; }
  [ -z "$UP_SSID" ] || [ "$G_IFACE" != "$UP_IFACE" ] || {
    echo "$G_IFACE can't be both the venue uplink and the upload Wi-Fi. Use a third adapter (--guest-iface wlan2) or Ethernet."; exit 1; }
  [ "$SSID" != "$G_SSID" ] || { echo "Give the upload Wi-Fi a different name from the show network."; exit 1; }
  [ -d "$DEST/deploy/guest" ] || { echo "Run install.sh or docker/setup-pi.sh first (needs $DEST/deploy/guest)."; exit 1; }
  nmcli dev show "$G_IFACE" >/dev/null 2>&1 || { echo "No adapter $G_IFACE for the upload Wi-Fi. Plug in the USB Wi-Fi adapter. Available:"; nmcli -t -f DEVICE,TYPE dev; exit 1; }
fi
[[ "$DOMAIN" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || {
  echo "--domain must look like gradshow.internal (letters, numbers, hyphens, at least one dot)"; exit 1; }
case "${DOMAIN##*.}" in
  app|dev|page|new|day|foo|bank|insurance|mov|zip|esq|nexus|phd|prof|meme|boo|rsvp|channel|ing|soy|dad|eat|fly|how|here)
    echo "!! .${DOMAIN##*.} addresses only work over HTTPS in browsers, so http://$DOMAIN would fail."
    echo "   Use a .internal name instead, e.g. --domain gradshow.internal"; exit 1;;
  local) echo "!! .local is handled by Bonjour/mDNS, which many Android phones and TVs ignore. Use .internal."; exit 1;;
esac
[ "$BAND" = "a" ] && [ "$CHANNEL" = "6" ] && CHANNEL=36
nmcli dev show "$AP_IFACE" >/dev/null 2>&1 || { echo "No interface $AP_IFACE. Available:"; nmcli -t -f DEVICE,TYPE dev; exit 1; }

command -v raspi-config >/dev/null && raspi-config nonint do_wifi_country "$COUNTRY" || iw reg set "$COUNTRY" || true
rfkill unblock wifi 2>/dev/null || true

# Optional: second Wi-Fi adapter as the internet uplink.
if [ -n "$UP_SSID" ]; then
  [ "$UP_IFACE" = "$AP_IFACE" ] && { echo "The uplink and the hotspot need two different Wi-Fi adapters."; exit 1; }
  echo "==> Connecting $UP_IFACE to venue Wi-Fi \"$UP_SSID\""
  nmcli con delete gradwall-uplink 2>/dev/null || true
  nmcli con add type wifi ifname "$UP_IFACE" con-name gradwall-uplink autoconnect yes ssid "$UP_SSID" \
    ${UP_PASS:+wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$UP_PASS"} 802-11-wireless.powersave 2
  nmcli con up gradwall-uplink || echo "!! Could not join \"$UP_SSID\" yet. Check the name and password, then: sudo nmcli con up gradwall-uplink"
fi

# Stop the hotspot adapter from joining other networks it remembers.
for c in $(nmcli -t -f NAME,DEVICE con show --active | awk -F: -v d="$AP_IFACE" '$2==d{print $1}'); do
  [ "$c" != "gradwall-ap" ] && nmcli con down "$c" || true
done

echo "==> Creating hotspot \"$SSID\" on $AP_IFACE"
nmcli con delete gradwall-ap 2>/dev/null || true
nmcli con add type wifi ifname "$AP_IFACE" con-name gradwall-ap autoconnect yes ssid "$SSID" \
  connection.autoconnect-priority 100 \
  802-11-wireless.mode ap 802-11-wireless.band "$BAND" 802-11-wireless.channel "$CHANNEL" 802-11-wireless.powersave 2 \
  wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp wifi-sec.psk "$PASS" \
  ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method disabled

# Friendly name on the show network:  http://$DOMAIN  ->  10.42.0.1
# The Pi's own DNS server answers this name for every device on the show network.
mkdir -p /etc/NetworkManager/dnsmasq-shared.d
printf 'address=/%s/10.42.0.1\n' "$DOMAIN" > /etc/NetworkManager/dnsmasq-shared.d/gradwall.conf
grep -q "[[:space:]]$DOMAIN\$" /etc/hosts || printf '10.42.0.1\t%s\n' "$DOMAIN" >> /etc/hosts

nmcli con up gradwall-ap
sleep 2

# ------------------------------------------------------------------ sealed-off upload Wi-Fi
if [ -n "$G_SSID" ]; then
  echo "==> Creating sealed-off upload Wi-Fi \"$G_SSID\" on $G_IFACE"
  "$DEST/deploy/guest/enable-guest.sh" --iface "$G_IFACE" --domain "$DOMAIN" --ssid "$G_SSID" --password "$G_PASS"
  nmcli con delete gradwall-guest 2>/dev/null || true
  if [ -n "$G_PASS" ]; then SEC=(wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp wifi-sec.psk "$G_PASS"); else SEC=(); fi
  nmcli con add type wifi ifname "$G_IFACE" con-name gradwall-guest autoconnect yes ssid "$G_SSID" \
    802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel "$G_CHANNEL" 802-11-wireless.powersave 2 \
    802-11-wireless.ap-isolation 1 "${SEC[@]}" \
    ipv4.method manual ipv4.addresses 10.43.0.1/24 ipv4.never-default yes ipv6.method disabled
  nmcli con up gradwall-guest
fi

echo
echo "Show network is up."
echo "  Wi-Fi name:     $SSID"
echo "  Wall:           http://$DOMAIN/display/"
echo "  Moderation:     http://$DOMAIN/admin/"
echo "  Phone upload:   http://$DOMAIN/submit/"
echo "  Fallback:       http://10.42.0.1 (always works, even if a device ignores the Pi's DNS)"
if [ -n "$G_SSID" ]; then
  echo
  echo "Upload Wi-Fi is up (sealed off: upload page only, no internet)."
  if [ -n "$G_PASS" ]; then echo "  Wi-Fi name:     $G_SSID   password: $G_PASS"; else echo "  Wi-Fi name:     $G_SSID   (open, no password)"; fi
  echo "  Upload page:    pops up on joining, or http://$DOMAIN/"
fi
echo
if curl -fs -m 5 -o /dev/null https://bsky.social; then
  echo "Internet: OK. The Pi can reach the social networks and shares the connection with the show network."
else
  echo "Internet: NOT reachable yet. Plug in Ethernet, or USB-tether a phone, or use --uplink-ssid with a second"
  echo "Wi-Fi adapter. The wall and uploads keep working offline; only new social posts wait."
fi
