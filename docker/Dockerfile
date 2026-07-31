# ── LiveKit Avatar Server ──────────────────────────────────────
# Universal Docker image for the Hermes presence avatar stack.
# Bundles: LiveKit server + combined renderer/token server
#
# Usage:
#   docker build -t hermes-avatar .
#   docker run -d \
#     --name avatar \
#     -p 7880:7880 \
#     -p 7881:7881 \
#     -p 8080:8080 \
#     -p 50000-60000:50000-60000/udp \
#     -e LIVEKIT_API_KEY=avatar-dev-key \
#     -e LIVEKIT_API_SECRET=avatar-dev-secret \
#     -e LIVEKIT_ROOM=effigy \
#     -e VRM_FILE=sample.vrm \
#     hermes-avatar
#
# Then point your browser to http://localhost:8080/
# Configure your Hermes agent to connect to ws://<host>:7880
# ────────────────────────────────────────────────────────────────

FROM python:3.11-slim AS base

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl wget ca-certificates && \
    rm -rf /var/lib/apt/lists/*

# ── Download LiveKit server ───────────────────────────────────
FROM base AS livekit-downloader
ARG LIVEKIT_VERSION=1.13.4
# TARGETARCH is provided by BuildKit (amd64 / arm64), so the image builds on
# both x86 servers and Apple Silicon / ARM boxes.
ARG TARGETARCH=amd64
RUN set -eu; \
    case "${TARGETARCH}" in \
        amd64) LK_ARCH=amd64 ;; \
        arm64) LK_ARCH=arm64 ;; \
        *) echo "unsupported arch ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    wget -qO /tmp/livekit.tar.gz \
    "https://github.com/livekit/livekit/releases/download/v${LIVEKIT_VERSION}/livekit_${LIVEKIT_VERSION}_linux_${LK_ARCH}.tar.gz" \
    && tar xzf /tmp/livekit.tar.gz -C /tmp/ \
    && cp /tmp/livekit-server /usr/local/bin/livekit-server \
    && chmod +x /usr/local/bin/livekit-server \
    && rm -rf /tmp/livekit*

# ── Final image ───────────────────────────────────────────────
FROM base AS app

RUN pip install --no-cache-dir aiohttp pyjwt

COPY --from=livekit-downloader /usr/local/bin/livekit-server /usr/local/bin/livekit-server

WORKDIR /app

# Copy combined avatar server (renderer + token endpoint)
COPY avatar_server.py /app/avatar_server.py

# Copy renderer files
COPY renderer/ /app/renderer/

# Copy entrypoint
COPY entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh

ENV LIVEKIT_API_KEY=avatar-dev-key
ENV LIVEKIT_API_SECRET=avatar-dev-secret
ENV LIVEKIT_ROOM=effigy
ENV TOKEN_TTL=3600
ENV RENDERER_PORT=8080
ENV LIVEKIT_PORT=7880
ENV LIVEKIT_RTC_PORT=7881
ENV RENDERER_DIR=/app/renderer
ENV VRM_FILE=soul.vrm

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD curl -sf http://localhost:8080/health || exit 1

EXPOSE 7880 7881 8080 50000-60000/udp

ENTRYPOINT ["/app/entrypoint.sh"]
