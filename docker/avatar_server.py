#!/usr/bin/env python3
"""Combined static file + token server for the Hermes Avatar renderer.

Serves both the static VRM renderer files AND the LiveKit token endpoint
on a single port, so the browser can fetch /token from the same origin.
"""
import os
import time
import jwt
from aiohttp import web

# ── Config from environment ──────────────────────────────────
API_KEY = os.environ.get("LIVEKIT_API_KEY", "avatar-dev-key")
API_SECRET = os.environ.get("LIVEKIT_API_SECRET", "avatar-dev-secret")
ROOM_NAME = os.environ.get("LIVEKIT_ROOM", "effigy")
TOKEN_TTL = int(os.environ.get("TOKEN_TTL", "3600"))
RENDERER_DIR = os.environ.get("RENDERER_DIR", "/app/renderer")
PORT = int(os.environ.get("RENDERER_PORT", "8080"))

# ── Token generation (raw JWT, same as lk_token_server) ───────
def create_livekit_token(identity: str, room: str = None, ttl: int = TOKEN_TTL) -> str:
    now = int(time.time())
    payload = {
        "exp": now + ttl,
        "nbf": now,
        "iat": now,
        "iss": API_KEY,
        "sub": identity,
        "video": {
            "room": room or ROOM_NAME,
            "roomJoin": True,
            "canPublish": True,
            "canSubscribe": True,
        },
    }
    return jwt.encode(payload, API_SECRET, algorithm="HS256")

# ── Endpoints ─────────────────────────────────────────────────
async def handle_token(request):
    identity = request.query.get("identity", "avatar-browser")
    room = request.query.get("room") or ROOM_NAME
    token = create_livekit_token(identity, room)
    return web.json_response({"token": token})

async def handle_health(request):
    return web.json_response({"status": "ok"})

async def handle_index(request):
    """Serve index.html at /"""
    return web.FileResponse(os.path.join(RENDERER_DIR, "index.html"))

# ── CORS middleware ───────────────────────────────────────────
@web.middleware
async def cors_middleware(request, handler):
    if request.method == "OPTIONS":
        resp = web.Response(text="", status=204)
    else:
        resp = await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "*"
    return resp

# ── Main ─────────────────────────────────────────────────────
app = web.Application(middlewares=[cors_middleware])
app.router.add_get("/token", handle_token)
app.router.add_get("/health", handle_health)
app.router.add_get("/", handle_index)
# Serve static files from the renderer directory
app.router.add_static("/", RENDERER_DIR, show_index=False)

if __name__ == "__main__":
    print(f"Avatar server starting on port {PORT}")
    print(f"  Renderer: {RENDERER_DIR}")
    print(f"  Token endpoint: /token (room={ROOM_NAME})")
    print(f"  Health: /health")
    web.run_app(app, host="0.0.0.0", port=PORT, print=None)
