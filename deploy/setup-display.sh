#!/usr/bin/env bash
# Set up a DISPLAY Pi (projector or vertical screen) to join the show network and open the wall
# full screen at every boot. Run on each display Pi, from the gradwall folder:
#
#   sudo ./deploy/setup-display.sh --ssid GradShow-Wall --password 'long-passphrase' --name "Projector"
#   sudo ./deploy/setup-display.sh --ssid GradShow-Wall --password '...' --name "Vertical 1" --layout portrait
#   sudo ./deploy/setup-display.sh --wired --name "Projector"          cabled to the show's switch, no Wi-Fi
#   sudo ./deploy/setup-display.sh --wired --name "Projector" --sound --reel projector   with the projector reel
#
# Options: --wired            use the Ethernet port (add --ssid/--password too for Wi-Fi as a backup if the cable fails)
#          --server 10.42.0.1 (default)   --layout landscape|portrait (default: follow the screen)
#          --sound            this screen has speakers: play voice messages and video sound here
#          --reel projector   also play the projector reel (images and videos from the admin page's Projector)
#          --reel posters     also play the poster reel (portrait screens)
#          --page listen      run the headphone listening station instead of the wall (touchscreen or mouse)
#          --user pi (desktop user that runs the browser; default: whoever ran sudo)
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Please run with sudo."; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"
SSID=""; PASS=""; WIRED=0; NAME="$(hostname)"; LAYOUT=""; SERVER="10.42.0.1"; DUSER="${SUDO_USER:-pi}"; SOUND=0; PAGE="display"; REEL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --wired) WIRED=1; shift;;
    --ssid) SSID="$2"; shift 2;;
    --password) PASS="$2"; shift 2;;
    --name) NAME="$2"; shift 2;;
    --layout) LAYOUT="$2"; shift 2;;
    --server) SERVER="$2"; shift 2;;
    --user) DUSER="$2"; shift 2;;
    --sound) SOUND=1; shift;;
    --page) PAGE="$2"; shift 2;;
    --reel) REEL="$2"; shift 2;;
    -h|--help) sed -n '2,18p' "$0"; exit 0;;
    *) echo "Unknown option: $1"; exit 1;;
  esac
done
[ -n "$SSID" ] || [ "$WIRED" = 1 ] || { echo "Need --ssid (the staff Wi-Fi name), or --wired for a screen on a cable"; exit 1; }
case "$PAGE" in display|listen) ;; *) echo "--page is display (the wall) or listen (listening station)"; exit 1;; esac
case "$REEL" in ""|projector|posters) ;; *) echo "--reel is projector or posters"; exit 1;; esac
HOME_DIR="$(getent passwd "$DUSER" | cut -d: -f6)"
[ -n "$HOME_DIR" ] || { echo "No user $DUSER. Use --user <desktop user>"; exit 1; }

echo "==> Installing Chromium and curl (skipped if already installed)"
command -v chromium >/dev/null || command -v chromium-browser >/dev/null || { apt-get update -qq; apt-get install -y -qq chromium || apt-get install -y -qq chromium-browser; }
command -v curl >/dev/null || apt-get install -y -qq curl

nmcli con delete gradwall-show 2>/dev/null || true
nmcli con delete gradwall-wired 2>/dev/null || true
ETH=""
if [ "$WIRED" = 1 ]; then
  # The Ethernet port: eth0 on a Pi, or the first wired port on anything else.
  for n in eth0 /sys/class/net/*; do
    n="${n##*/}"
    [ -e "/sys/class/net/$n/device" ] && [ "$(cat "/sys/class/net/$n/type" 2>/dev/null)" = 1 ] && \
      [ ! -e "/sys/class/net/$n/wireless" ] && { ETH="$n"; break; }
  done
  [ -n "$ETH" ] || { echo "No Ethernet port found on this machine."; exit 1; }
  echo "==> Show network on the cable ($ETH)"
  # Addresses come from the server, like on Wi-Fi. The cable always wins over Wi-Fi when both are up.
  nmcli con add type ethernet ifname "$ETH" con-name gradwall-wired autoconnect yes ipv4.method auto \
    ipv4.route-metric 50 connection.autoconnect-priority 200 connection.autoconnect-retries 0 >/dev/null
  nmcli con up gradwall-wired >/dev/null 2>&1 || echo "!! No cable or no answer from the server on $ETH yet. It connects by itself once it's plugged in."
fi
if [ -n "$SSID" ]; then
  echo "==> Joining show network \"$SSID\"$([ "$WIRED" = 1 ] && echo " (backup, if the cable fails)")"
  nmcli con add type wifi ifname wlan0 con-name gradwall-show autoconnect yes ssid "$SSID" \
    connection.autoconnect-priority 100 connection.autoconnect-retries 0 802-11-wireless.powersave 2 \
    ipv4.route-metric 600 ${PASS:+wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$PASS"} >/dev/null
  nmcli con up gradwall-show >/dev/null 2>&1 || echo "!! Not in range of \"$SSID\" right now. It will join automatically when it is."
fi

echo "==> Saving display settings to /etc/gradwall-display.env"
{
  printf 'WALL_SERVER=%q\n' "$SERVER"
  printf 'SCREEN_NAME=%q\n' "$NAME"
  printf 'LAYOUT=%q\n' "$LAYOUT"
  printf 'SOUND=%q\n' "$SOUND"
  printf 'PAGE=%q\n' "$PAGE"
  printf 'REEL=%q\n' "$REEL"
} > /etc/gradwall-display.env
install -m 755 "$SRC/kiosk.sh" /usr/local/bin/gradwall-kiosk

echo "==> Starting the wall at login for $DUSER"
mkdir -p "$HOME_DIR/.config/autostart"
cat > "$HOME_DIR/.config/autostart/gradwall.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=GradWall
Exec=/usr/local/bin/gradwall-kiosk
X-GNOME-Autostart-enabled=true
DESK
chown -R "$DUSER:" "$HOME_DIR/.config/autostart"

if command -v raspi-config >/dev/null; then
  raspi-config nonint do_boot_behaviour B4 || true   # boot to desktop, logged in automatically
  raspi-config nonint do_blanking 1 || true          # never blank the screen
fi

echo
echo "Done. Reboot to start the wall:  sudo reboot"
if [ "$PAGE" = listen ]; then
  echo "This Pi will open the listening station. Plug in headphones (or speakers) and a touchscreen or mouse."
else
  echo "This screen will appear in the admin page under Screens as \"$NAME\"$([ "$SOUND" = 1 ] && echo ", with sound on")."
fi
if [ "$WIRED" = 1 ]; then
  echo "Check the cable from this spot with:  nmcli -f DEVICE,STATE,CONNECTION dev   ($ETH should say connected)"
  echo "and that it got a show address:       ip -4 addr show $ETH   (10.42.0.x)"
else
  echo "Check Wi-Fi strength from this spot with:  nmcli -f IN-USE,SSID,SIGNAL dev wifi"
  echo "(60+ is solid; under 40, move the server Pi or use a USB Wi-Fi adapter with an antenna.)"
fi
