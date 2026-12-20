# GradWall in one container: the Python backend + nginx (main site on :80 and :443, upload-only site on :8080),
# plus ffmpeg, which turns every video into an MP4 the screens can play.
# Runs with the host's network (see compose.yaml): the Pi itself does the Wi-Fi, VLANs and firewall.
FROM debian:trixie-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends nginx python3 ffmpeg ca-certificates util-linux \
 && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled/* /etc/nginx/conf.d/* \
 && groupadd --system --gid 10001 gradwall \
 && useradd --system --uid 10001 --gid gradwall --home-dir /opt/gradwall --shell /usr/sbin/nologin gradwall

WORKDIR /opt/gradwall
COPY server/ server/
COPY web/ web/
COPY deploy/nginx-gradwall.conf deploy/
COPY deploy/guest/nginx-gradwall-guest.conf deploy/guest/
COPY docker/nginx.conf /etc/nginx/nginx.conf
COPY docker/entrypoint.sh /usr/local/bin/gradwall-entrypoint
COPY docker/nginx-sites.sh /usr/local/bin/gradwall-nginx-sites
RUN chmod 755 /usr/local/bin/gradwall-entrypoint /usr/local/bin/gradwall-nginx-sites && python3 -m compileall -q server

ENV GRADWALL_DATA=/opt/gradwall/data \
    PYTHONUNBUFFERED=1
VOLUME /opt/gradwall/data
EXPOSE 80 443 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8786/api/health', timeout=4)"

ENTRYPOINT ["/usr/local/bin/gradwall-entrypoint"]
