#!/usr/bin/env bash
# Set up a DISPLAY Pi (projector or vertical screen) to join the show network and open the wall
# full screen at every boot. Run on each display Pi, from the gradwall folder:
#
#   sudo ./deploy/setup-display.sh --ssid GradShow-Wall --password 'long-passphrase' --name "Projector"
#   sudo ./deploy/setup-display.sh --ssid GradShow-Wall --password '...' --name "Vertical 1" --layout portrait
#
# Options: --server 10.42.0.1 (default)   --layout landscape|portrait (default: follow the screen)
#          --sound            this screen has speakers: play voice messages and video sound here
#          --page listen      run the headphone listening station instead of the wall (touchscreen or mouse)
#          --user pi (desktop user that runs the browser; default: whoever ran sudo)
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Please run with sudo."; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"
SSID=""; PASS=""; NAME="$(hostname)"; LAYOUT=""; SERVER="10.42.0.1"; DUSER="${SUDO_USER:-pi}"; SOUND=0; PAGE="display"
while [ $# -gt 0 ]; do
  case "$1" in
    --ssid) SSID="$2"; shift 2;;
    --password) PASS="$2"; shift 2;;
    --name) NAME="$2"; shift 2;;
    --layout) LAYOUT="$2"; shift 2;;
    --server) SERVER="$2"; shift 2;;
    --user) DUSER="$2"; shift 2;;
    --sound) SOUND=1; shift;;
    --page) PAGE="$2"; shift 2;;
    -h|--help) sed -n '2,13p' "$0"; exit 0;;
    *) echo "Unknown option: $1"; exit 1;;
  esac
done
[ -n "$SSID" ] || { echo "Need --ssid (the show network name)"; exit 1; }
case "$PAGE" in display|listen) ;; *) echo "--page is display (the wall) or listen (listening station)"; exit 1;; esac
HOME_DIR="$(getent passwd "$DUSER" | cut -d: -f6)"
[ -n "$HOME_DIR" ] || { echo "No user $DUSER. Use --user <desktop user>"; exit 1; }

echo "==> Installing Chromium and curl (skipped if already installed)"
command -v chromium >/dev/null || command -v chromium-browser >/dev/null || { apt-get update -qq; apt-get install -y -qq chromium || apt-get install -y -qq chromium-browser; }
command -v curl >/dev/null || apt-get install -y -qq curl

echo "==> Joining show network \"$SSID\""
nmcli con delete gradwall-show 2>/dev/null || true
nmcli con add type wifi ifname wlan0 con-name gradwall-show autoconnect yes ssid "$SSID" \
  connection.autoconnect-priority 100 connection.autoconnect-retries 0 802-11-wireless.powersave 2 \
  ${PASS:+wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$PASS"}
nmcli con up gradwall-show || echo "!! Not in range of \"$SSID\" right now. It will join automatically when it is."

echo "==> Saving display settings to /etc/gradwall-display.env"
{
  printf 'WALL_SERVER=%q\n' "$SERVER"
  printf 'SCREEN_NAME=%q\n' "$NAME"
  printf 'LAYOUT=%q\n' "$LAYOUT"
  printf 'SOUND=%q\n' "$SOUND"
  printf 'PAGE=%q\n' "$PAGE"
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
echo "Check Wi-Fi strength from this spot with:  nmcli -f IN-USE,SSID,SIGNAL dev wifi"
echo "(60+ is solid; under 40, move the server Pi or use a USB Wi-Fi adapter with an antenna.)"
