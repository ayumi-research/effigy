#!/bin/bash
set -e

echo "╔══════════════════════════════════════════════╗"
echo "║  Hermes Effigy — Docker Server      ║"
echo "╚══════════════════════════════════════════════╝"
echo ""

# ── Generate livekit.yaml from env vars ──────────────────────
cat > /app/livekit.yaml << YAML
port: ${LIVEKIT_PORT:-7880}
bind_addresses:
  - 0.0.0.0
rtc:
  tcp_port: ${LIVEKIT_RTC_PORT:-7881}
  port_range_start: 50000
  port_range_end: 60000
  use_external_ip: true
keys:
  ${LIVEKIT_API_KEY:-avatar-dev-key}: ${LIVEKIT_API_SECRET:-avatar-dev-secret}
room:
  enabled_codecs:
    - mime: audio/opus
  max_participants: 10
logging:
  level: info
YAML

echo "LiveKit config:"
cat /app/livekit.yaml
echo ""

# ── Patch index.html with the correct VRM filename ───────────
# Rewrite the VRM_URL assignment itself rather than matching a literal
# filename: the old pattern was "sample\.vrm", which never matched the
# shipped "sample_chan.vrm", so VRM_FILE was silently a no-op.
if [ -n "$VRM_FILE" ]; then
    if grep -q "const VRM_URL" /app/renderer/index.html; then
        sed -i -E "s|const VRM_URL = '[^']*';|const VRM_URL = '${VRM_FILE}';|" \
            /app/renderer/index.html
        echo "Renderer: using VRM file '${VRM_FILE}'"
    else
        echo "⚠ Renderer: could not find 'const VRM_URL' in index.html —" \
             "VRM_FILE='${VRM_FILE}' not applied"
    fi
    if [ ! -f "/app/renderer/${VRM_FILE}" ]; then
        echo "⚠ VRM file '/app/renderer/${VRM_FILE}' is not present — the avatar" \
             "will fail to load. Bake it into docker/renderer/ or mount it at" \
             "/app/renderer/${VRM_FILE}."
    fi
fi

# ── Start LiveKit server ─────────────────────────────────────
echo "Starting LiveKit server on port ${LIVEKIT_PORT:-7880}..."
livekit-server --config /app/livekit.yaml &
LIVEKIT_PID=$!

# Wait for LiveKit to be ready. It answers a plain GET with 406 (it wants a
# WebSocket upgrade), so "any HTTP response" — not "200" — means it's up.
sleep 2
LK_CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 \
    "http://localhost:${LIVEKIT_PORT:-7880}/" 2>/dev/null || echo 000)
if [ "$LK_CODE" != "000" ]; then
    echo "✓ LiveKit server is up (HTTP ${LK_CODE})"
else
    echo "⚠ LiveKit server may still be starting..."
fi

# ── Start combined avatar server (renderer + token) ─────────
echo "Starting avatar server (renderer + tokens) on port ${RENDERER_PORT:-8080}..."
python3 /app/avatar_server.py &
AVATAR_PID=$!

sleep 1
if curl -sf http://localhost:${RENDERER_PORT:-8080}/health >/dev/null 2>&1; then
    echo "✓ Avatar server is up"
else
    echo "⚠ Avatar server may still be starting..."
fi

echo ""
echo "╔══════════════════════════════════════════════╗"
echo "║  Avatar server is running!                   ║"
echo "║                                              ║"
echo "║  Browser:  http://localhost:${RENDERER_PORT:-8080}/          ║"
echo "║  LiveKit:  ws://localhost:${LIVEKIT_PORT:-7880}              ║"
echo "║  Token:    http://localhost:${RENDERER_PORT:-8080}/token      ║"
echo "║                                              ║"
echo "║  Configure Hermes .env:                     ║"
echo "║    LIVEKIT_URL=ws://<host>:${LIVEKIT_PORT:-7880}             ║"
echo "║    LIVEKIT_API_KEY=${LIVEKIT_API_KEY:-avatar-dev-key}           ║"
echo "║    LIVEKIT_API_SECRET=***                    ║"
echo "║    LIVEKIT_ROOM=${LIVEKIT_ROOM:-effigy}          ║"
echo "╚══════════════════════════════════════════════╝"

# ── Supervise ────────────────────────────────────────────────
# If EITHER service exits, stop the container so the orchestrator's restart
# policy (restart: unless-stopped) brings the whole stage back cleanly —
# instead of lingering "up" with one dead half.
wait -n
echo "⚠ A service exited (livekit=${LIVEKIT_PID} avatar=${AVATAR_PID}) —" \
     "shutting the container down so it can restart."
kill "$LIVEKIT_PID" "$AVATAR_PID" 2>/dev/null || true
exit 1
