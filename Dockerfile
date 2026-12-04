FROM ubuntu:24.04

ARG VERSION=0.1.5
ARG CLOUDFLARED_VERSION=2026.10.7
ARG CLOUDFLARED_SHA256=1f99fb518b83dec2ba8d870a7cc991d82a77e6196295a3d2754ba17ab9f91872
ARG NOVNC_VERSION=v1.6.0
ARG NOVNC_COMMIT=a8dfd6a3ea3c74244f5ebdaa5a7f1023007a7820

LABEL org.opencontainers.image.title="mt4-runtime" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.source="https://github.com/skyphusion-labs/mt4-runtime" \
      org.opencontainers.image.description="Wine and cloudflared runtime. MetaTrader 4 is installed by the operator at start."

ENV DEBIAN_FRONTEND=noninteractive \
    DISPLAY=:99 \
    WINEPREFIX=/home/trader/.mt4 \
    WINEDEBUG=-all \
    WINEDLLOVERRIDES="mscoree,mshtml=" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/opt/mt4-runtime \
    HOME=/home/trader

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        wget \
        xvfb \
        x11-utils \
        xauth \
        procps \
        python3 \
        python3.12 \
        python3.12-venv \
        python3-pip \
        git \
        tini \
        xdotool \
        openbox \
        fonts-liberation \
        x11vnc \
        python3-websockify \
    && rm -rf /var/lib/apt/lists/*

RUN dpkg --add-architecture i386 \
    && mkdir -pm755 /etc/apt/keyrings \
    && wget -O /etc/apt/keyrings/winehq-archive.key https://dl.winehq.org/wine-builds/winehq.key \
    && wget -NP /etc/apt/sources.list.d/ https://dl.winehq.org/wine-builds/ubuntu/dists/noble/winehq-noble.sources \
    && apt-get update \
    && apt-get install -y --install-recommends --allow-downgrades \
        winehq-stable=10.0.0.0~noble-1 \
        wine-stable=10.0.0.0~noble-1 \
        wine-stable-amd64=10.0.0.0~noble-1 \
        wine-stable-i386:i386=10.0.0.0~noble-1 \
    && apt-mark hold winehq-stable wine-stable wine-stable-amd64 wine-stable-i386:i386 \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL -o /tmp/cloudflared \
        "https://github.com/cloudflare/cloudflared/releases/download/${CLOUDFLARED_VERSION}/cloudflared-linux-amd64" \
    && echo "${CLOUDFLARED_SHA256}  /tmp/cloudflared" | sha256sum -c - \
    && install -m 0755 /tmp/cloudflared /usr/local/bin/cloudflared \
    && rm -f /tmp/cloudflared \
    && cloudflared --version

# noVNC is static files. The tag is cloned and its commit must match the
# pin, so a moved tag fails the build. Only the page, its scripts and its
# licence texts are kept. defaults.json makes the page connect and scale
# on open. mandatory.json pins the socket to the page's own origin, so a
# ?host= in the URL cannot point it elsewhere. An empty index.html in each
# folder stops websockify, which has no switch for it, listing them.
RUN git clone --depth 1 --branch "${NOVNC_VERSION}" https://github.com/novnc/noVNC /tmp/novnc \
    && test "$(git -C /tmp/novnc rev-parse HEAD)" = "${NOVNC_COMMIT}" \
    && mkdir -p /opt/novnc \
    && cp -r /tmp/novnc/app /tmp/novnc/core /tmp/novnc/vendor \
        /tmp/novnc/vnc.html /tmp/novnc/LICENSE.txt /opt/novnc/ \
    && mkdir -p /opt/novnc/docs \
    && cp /tmp/novnc/docs/LICENSE.* /opt/novnc/docs/ \
    && printf '{"autoconnect": true, "reconnect": true, "resize": "scale"}\n' \
        >/opt/novnc/defaults.json \
    && printf '{"host": "", "port": "", "path": "websockify", "encrypt": true}\n' \
        >/opt/novnc/mandatory.json \
    && find /opt/novnc -mindepth 1 -type d -exec touch '{}/index.html' ';' \
    && ln -s vnc.html /opt/novnc/index.html \
    && rm -rf /tmp/novnc

# Ubuntu 24.04 images already have a user at uid 1000. useradd exits 4
# when that uid is taken, so remove it before creating trader.
RUN if getent passwd ubuntu >/dev/null; then userdel -r ubuntu; fi \
    && useradd --create-home --shell /bin/bash --uid 1000 --user-group trader \
    && mkdir -p /opt/mt4-runtime /home/trader/.mt4 /home/trader/log /var/run/mt4 \
    && chown -R trader:trader /home/trader /var/run/mt4

# Root runs the entrypoint and the healthcheck, so everything under
# /opt/mt4-runtime is owned by root and not writable by trader: 0755 for
# directories and scripts, 0644 for the rest. Nothing there is written at
# run time (PYTHONDONTWRITEBYTECODE is set); trader state lives under
# /home/trader and /var/run/mt4.
COPY --chown=root:root mt4runtime /opt/mt4-runtime/mt4runtime
COPY --chown=root:root entrypoint.sh /opt/mt4-runtime/entrypoint.sh
COPY --chown=root:root scripts/ /opt/mt4-runtime/scripts/
RUN chown -R root:root /opt/mt4-runtime \
    && find /opt/mt4-runtime -type d -exec chmod 0755 '{}' + \
    && find /opt/mt4-runtime -type f -exec chmod 0644 '{}' + \
    && chmod 0755 /opt/mt4-runtime/entrypoint.sh /opt/mt4-runtime/scripts/*.sh

VOLUME ["/home/trader/.mt4"]
WORKDIR /home/trader
HEALTHCHECK --interval=30s --timeout=10s --start-period=180s --retries=3 \
    CMD ["/opt/mt4-runtime/scripts/healthcheck.sh"]
ENTRYPOINT ["/usr/bin/tini", "--", "/opt/mt4-runtime/entrypoint.sh"]
