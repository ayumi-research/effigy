#!/usr/bin/env python3
"""
Simple LiveKit token server for the presence avatar browser.
Generates JWT tokens that let browsers join LiveKit rooms.
Runs alongside the main LiveKit server.

Usage:
  python3 lk_token_server.py  # runs on port 7882

Environment:
  LIVEKIT_API_KEY=avatar-dev-key
  LIVEKIT_API_SECRET=avatar-dev-secret
  LIVEKIT_ROOM=effigy
"""

import json
import os
import time
import jwt
import asyncio
from aiohttp import web

@web.middleware
async def cors_middleware(request, handler):
    if request.method == 'OPTIONS':
        resp = web.Response(text='', status=204)
    else:
        resp = await handler(request)
    resp.headers['Access-Control-Allow-Origin'] = '*'
    resp.headers['Access-Control-Allow-Methods'] = 'GET, OPTIONS'
    resp.headers['Access-Control-Allow-Headers'] = '*'
    return resp

LIVEKIT_API_KEY = os.getenv("LIVEKIT_API_KEY", "avatar-dev-key")
LIVEKIT_API_SECRET = os.getenv("LIVEKIT_API_SECRET", "avatar-dev-secret")
LIVEKIT_ROOM = os.getenv("LIVEKIT_ROOM", "effigy")
TOKEN_TTL = int(os.getenv("TOKEN_TTL", "3600"))
PORT = int(os.getenv("TOKEN_SERVER_PORT", "7882"))


def create_livekit_token(identity: str, room: str = None, ttl: int = TOKEN_TTL) -> str:
    """Create a LiveKit access token (JWT)."""
    now = int(time.time())
    payload = {
        "exp": now + ttl,
        "nbf": now,
        "iat": now,
        "iss": LIVEKIT_API_KEY,
        "sub": identity,
        "video": {
            "room": room or LIVEKIT_ROOM,
            "roomJoin": True,
            "canPublish": True,
            "canSubscribe": True,
        },
    }
    token = jwt.encode(payload, LIVEKIT_API_SECRET, algorithm="HS256")
    return token


async def handle_token(request):
    """GET /token?identity=avatar-browser"""
    identity = request.query.get("identity", "avatar-browser")
    room = request.query.get("room") or LIVEKIT_ROOM

    token = create_livekit_token(identity, room)
    return web.json_response({"token": token})


async def handle_health(request):
    return web.json_response({"status": "ok"})


async def main():
    app = web.Application(middlewares=[cors_middleware])
    app.router.add_get("/", handle_health)
    app.router.add_get("/health", handle_health)
    app.router.add_get("/token", handle_token)

    print(f"LiveKit token server starting on port {PORT}")
    print(f"  API Key: {LIVEKIT_API_KEY}")
    print(f"  Room: {LIVEKIT_ROOM}")
    print(f"  Token TTL: {TOKEN_TTL}s")

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    print(f"Token server ready at http://0.0.0.0:{PORT}/token")

    # Keep running
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
