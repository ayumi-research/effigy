# Architecture

Effigy is three layers with a clean seam between them. You own the top
layer (the brain); this repo is the middle and bottom.

```
┌──────────────────────────────────────────────────────────────────┐
│  BRAIN  (you supply)   - STT ▶ LLM ▶ TTS, joins the room as agent  │
└───────────────▲───────────────────────────────┬──────────────────┘
                │ speech audio + data events     │ subscribes to mic audio
┌───────────────┴───────────────────────────────▼──────────────────┐
│  STAGE  (this repo)                                               │
│   • LiveKit SFU            - WebRTC transport, room-based          │
│   • Token server           - mints room-scoped JWTs for browsers  │
│   • Kokoro TTS             - OpenAI-compatible /v1/audio/speech    │
└───────────────▲───────────────────────────────┬──────────────────┘
                │ presence/transcript events     │ audio (both directions)
┌───────────────┴───────────────────────────────▼──────────────────┐
│  FACE  (this repo, browser)                                       │
│   • three-vrm renderer     - VRM model, idle, gaze, spring bones  │
│   • mic capture            - getUserMedia ▶ LiveKit               │
│   • lip-sync               - from the agent's spoken audio         │
│   • emotion/gesture        - driven by data-channel events         │
└──────────────────────────────────────────────────────────────────┘
```

## The seam

The brain and the stage never call each other directly. They meet in a **LiveKit
room**:

- The **browser** joins as `avatar-browser` and publishes the user's mic.
- The **agent** joins (any other identity) and publishes synthesized speech.
- The renderer treats *any participant that isn't `avatar-browser` or
  `presence-bridge`* as "the agent voice" - it plays that audio and lip-syncs to it.

That's the whole contract. Swap the brain freely; the face doesn't care.

## Ports

| Port | Proto | Service | Notes |
|---|---|---|---|
| 7880 | TCP | LiveKit signaling | WebSocket (`ws://`); `wss://` behind TLS |
| 7881 | TCP | LiveKit RTC | TCP media fallback |
| 8080 | TCP | Renderer and token server | static HTTP and `GET /token?identity=…&room=…` → `{token}` |
| 8880 | TCP | Kokoro TTS | OpenAI-compatible `/v1/audio/speech` |
| 50000–60000 | UDP | LiveKit media | WebRTC; narrow or use host networking |

The renderer connects to LiveKit on port 7880 and fetches a token from same-origin
`/token`. It can fall back to port 7882 when a deployment runs a standalone token
server. The token's room claim decides which room the browser joins - so which
agent answers.

## Data-channel protocol

The agent publishes these over the LiveKit data channel; the renderer consumes
them to animate. (Full reference: [`specs/presence-api-v1.md`](./specs/presence-api-v1.md).)

| Event | Payload | Effect in the renderer |
|---|---|---|
| `presence_update` | `{emotion, energy}` | Sets facial expression + mood-driven body motion |
| `agent:agent-transcript` | `{transcript, final}` | Renders the assistant's words in the transcript panel |
| `agent:listening-start` | - | "listening" indicator |
| `agent:thinking-start` | - | "thinking" indicator |
| `agent:speaking-start` / `-stop` | - | Speaking indicator; brackets lip-sync |
| `agent:session-reset` | `{identity?}` | Clears the conversation log |
| `interrupt` | - | Cuts current gesture/playback (barge-in) |

Inbound from the browser (`hermes-chat` topic) is plain text - typed messages and
gateway commands like `/new`. Speech goes over the **audio** track, not the data
channel.

## Secure-origin requirement

Browser microphone capture (`getUserMedia`) is only available on **secure
origins** such as HTTPS and `http://localhost`. Plain HTTP on a LAN IP
doesn't qualify by default. For public deployment, terminate TLS in front of the stage -
the renderer derives `ws://`/`wss://` from the page origin automatically.
