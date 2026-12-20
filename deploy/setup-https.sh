#!/usr/bin/env bash
# HTTPS on the staff network, with the show's own certificate authority (no internet needed).
# Run on the server Pi after install.sh (or docker/setup-pi.sh) and the network script:
#   sudo /opt/gradwall/deploy/setup-https.sh
#
# What it does:
#   - Makes a small certificate authority (CA) the first time. It can ONLY vouch for the show's
#     address (gradshow.internal) and the staff network (10.42.0.x), so even if its key leaked it
#     couldn't be used to fake any other website. Its key stays in /etc/gradwall/ca (root only).
#   - Issues the server certificate (valid 397 days, the most Apple devices accept) and turns on
#     https:// in nginx. The moderation page then always opens over https://.
#   - Walls, BrightSign players, the listening station and guests' phones carry on over http://.
#
# Install the CA once on each staff device that opens the moderation page, from
#   http://gradshow.internal/gradshow-ca.crt   (README, section 3, "HTTPS for the moderation page")
# Run the script again any time: it keeps the same CA (devices keep trusting it) and renews the
# server certificate. It makes a new CA only if the show's address changed.
#
# Options:
#   --domain gradshow.internal   the show's address (default: the one the network script set up)
#   --remove                     turn HTTPS off again (keeps the CA, so devices needn't reinstall it)
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Please run with sudo:  sudo $0"; exit 1; }

DEST=/opt/gradwall
TLS="${GRADWALL_TLS_DIR:-/etc/gradwall/tls}"   # server certificate, key, CA certificate, nginx snippet
CA="${GRADWALL_CA_DIR:-/etc/gradwall/ca}"      # the CA's private key: never leaves the Pi, never in the container
STAFF_IP=10.42.0.1
STAFF_NET=10.42.0.0/255.255.255.0
DOMAIN=""; REMOVE=0; RELOAD=1

while [ $# -gt 0 ]; do
  case "$1" in
    --domain) DOMAIN="$(printf '%s' "${2:-}" | tr '[:upper:]' '[:lower:]')"; shift 2;;
    --remove) REMOVE=1; shift;;
    --no-reload) RELOAD=0; shift;;          # for testing
    -h|--help) sed -n '2,22p' "$0"; exit 0;;
    *) echo "Unknown option: $1 (try --help)"; exit 1;;
  esac
done

# The show's address: as given, or as the network script set it up, or the default.
if [ -z "$DOMAIN" ] && [ -f /etc/NetworkManager/dnsmasq-shared.d/gradwall.conf ]; then
  DOMAIN="$(sed -n 's|^address=/\([^/]*\)/.*|\1|p' /etc/NetworkManager/dnsmasq-shared.d/gradwall.conf | head -1)"
fi
if [ -z "$DOMAIN" ] && [ -f /etc/gradwall.env ]; then
  DOMAIN="$(sed -n 's/^GRADWALL_DOMAIN=//p' /etc/gradwall.env | head -1)"
fi
DOMAIN="${DOMAIN:-gradshow.internal}"
[[ "$DOMAIN" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || {
  echo "--domain must look like gradshow.internal"; exit 1; }

docker_edition() { command -v docker >/dev/null 2>&1 && docker inspect gradwall >/dev/null 2>&1; }

reload_nginx() {
  [ "$RELOAD" = 1 ] || return 0
  if docker_edition; then
    grep -q "gradwall/tls" "$DEST/compose.yaml" 2>/dev/null || {
      echo "!! $DEST/compose.yaml is from an older GradWall. Run docker/setup-pi.sh from the new copy first."; exit 1; }
    (cd "$DEST" && docker compose up -d >/dev/null)   # picks up the certificate folder if it's new
    sleep 2
    docker exec gradwall gradwall-nginx-sites 2>/dev/null || true   # rewrites the HTTPS snippet for this machine
    docker exec gradwall nginx -t -q && docker exec gradwall nginx -s reload
  else
    grep -q "gradwall/tls" /etc/nginx/sites-available/gradwall 2>/dev/null || {
      echo "!! The nginx site is from an older GradWall. Run install.sh from the new copy first (it keeps your data)."; exit 1; }
    nginx -t -q && systemctl reload nginx
  fi
}

if [ "$REMOVE" = 1 ]; then
  rm -f "$TLS/nginx-https.conf" "$TLS/server.crt" "$TLS/server.key"
  reload_nginx
  echo "HTTPS is off. The moderation page is back on http://$DOMAIN/admin/."
  echo "The CA is kept in $CA, so devices that trust it needn't reinstall it if you turn HTTPS on again."
  exit 0
fi

command -v openssl >/dev/null 2>&1 || { echo "==> Installing openssl"; apt-get install -y -qq openssl >/dev/null; }
install -d -m 755 "$(dirname "$TLS")" "$TLS"   # nginx serves the CA certificate from here
install -d -m 700 "$CA"
umask 077
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT

# ---- the CA (once; again only if the show's address changed)
if [ -f "$CA/ca.key" ] && [ -f "$TLS/gradwall-ca.crt" ] &&
   openssl x509 -in "$TLS/gradwall-ca.crt" -noout -ext nameConstraints 2>/dev/null | tr -d ' ' | grep -Fxq "DNS:$DOMAIN"; then
  if openssl x509 -in "$TLS/gradwall-ca.crt" -noout -checkend $((60 * 86400)) >/dev/null; then
    echo "==> Keeping the show's CA (devices that trust it carry on trusting it)"
    NEW_CA=0
  else
    echo "==> The show's CA expires within 60 days: making a new one"
    NEW_CA=1
  fi
else
  NEW_CA=1
fi
if [ "$NEW_CA" = 1 ]; then
  echo "==> Making the show's certificate authority for $DOMAIN"
  cat > "$WORK/ca.cnf" <<EOF
[req]
distinguished_name = dn
prompt = no
x509_extensions = ca_ext
[dn]
CN = GradWall show CA for $DOMAIN ($(date +%Y-%m-%d))
O = GradWall
[ca_ext]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
nameConstraints = critical, permitted;DNS:$DOMAIN, permitted;IP:$STAFF_NET
EOF
  openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/ca.key"
  openssl req -new -x509 -sha256 -days 1095 -key "$WORK/ca.key" -config "$WORK/ca.cnf" -out "$WORK/ca.crt"
  install -m 600 "$WORK/ca.key" "$CA/ca.key"
  install -m 644 "$WORK/ca.crt" "$TLS/gradwall-ca.crt"
fi

# ---- the server certificate (every run: a fresh key, valid 397 days)
echo "==> Issuing the certificate for https://$DOMAIN and https://$STAFF_IP"
cat > "$WORK/srv.cnf" <<EOF
[req]
distinguished_name = dn
prompt = no
[dn]
CN = $DOMAIN
[srv_ext]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = serverAuth
subjectAltName = DNS:$DOMAIN, IP:$STAFF_IP
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
EOF
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/server.key"
openssl req -new -sha256 -key "$WORK/server.key" -config "$WORK/srv.cnf" -out "$WORK/server.csr"
openssl x509 -req -sha256 -days 397 -in "$WORK/server.csr" -CA "$TLS/gradwall-ca.crt" -CAkey "$CA/ca.key" \
  -set_serial "0x$(openssl rand -hex 16)" -extfile "$WORK/srv.cnf" -extensions srv_ext -out "$WORK/server.crt" 2>/dev/null
openssl verify -CAfile "$TLS/gradwall-ca.crt" "$WORK/server.crt" >/dev/null
install -m 600 "$WORK/server.key" "$TLS/server.key"
install -m 644 "$WORK/server.crt" "$TLS/server.crt"

# ---- nginx: included by the main site (deploy/nginx-gradwall.conf); the upload Wi-Fi never gets port 443
cat > "$WORK/nginx-https.conf" <<EOF
# Made by setup-https.sh. Delete it (or run setup-https.sh --remove) to turn HTTPS off.
listen 443 ssl;
ssl_certificate     $TLS/server.crt;
ssl_certificate_key $TLS/server.key;
ssl_protocols TLSv1.2 TLSv1.3;
ssl_session_cache shared:gradwall_tls:1m;
ssl_session_timeout 1d;
set \$gradwall_https 1;
EOF
install -m 644 "$WORK/nginx-https.conf" "$TLS/nginx-https.conf"
reload_nginx

FP="$(openssl x509 -in "$TLS/gradwall-ca.crt" -noout -fingerprint -sha256 | cut -d= -f2)"
FP1="$(openssl x509 -in "$TLS/gradwall-ca.crt" -noout -fingerprint -sha1 | cut -d= -f2 | tr -d :)"
cat <<DONE

Done. The moderation page is now https://$DOMAIN/admin/ (http:// sends you there).
The walls and the upload Wi-Fi are unchanged (http://).

Server certificate valid until: $(openssl x509 -in "$TLS/server.crt" -noout -enddate | cut -d= -f2)
  Run this script again before then (it keeps the same CA).

$( [ "$NEW_CA" = 1 ] && echo "NEW CA: install it on each staff device that opens the moderation page" || echo "Same CA as before: devices that already trust it need nothing")
  Download it on the show network:  http://$DOMAIN/gradshow-ca.crt
  (or copy $TLS/gradwall-ca.crt on a USB stick)
  Before trusting it, check its fingerprint matches:
    SHA-256  $FP
    SHA-1    $FP1   (the "Thumbprint" Windows shows)
  How to install it on Mac, Windows, iPhone/iPad, Android and Chromebook: README section 3.
DONE
