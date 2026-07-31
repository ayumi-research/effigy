# Presence API Specification v1.0

**Codename:** Presence API  
**Status:** Draft  
**Date:** 2026-07-23  
**Authors:** Zoltan (ayumi.town), Mei (Hermes AI Core)

---

> **Transport note.** This document describes the transport-agnostic *intent*
> model. In this repo the protocol is bound to **LiveKit**: presence/intent
> events travel over the data channel and audio over a WebRTC track (not the
> "WebSocket + out-of-band audio" of the original draft). For the concrete event
> list as wired here, see [`../ARCHITECTURE.md`](../ARCHITECTURE.md). The intent
> semantics below (emotion, energy, activity, attention) are unchanged.

## 1. Purpose

A minimal, transport-agnostic protocol that lets an AI Core communicate its **presence** - what it's doing, how it's feeling, where its attention is - to one or more renderer clients in real time.

The AI Core never specifies animations, bone transforms, or direct visual commands. It publishes **intent**. The renderer interprets that intent into animation. This separation lets any compliant renderer (Godot, web, mobile, future engines) connect to any compliant AI core.

## 2. Design Principles

1. **Intent, not animation.** The API says "happy and excited," not "raise left arm 30 degrees."
2. **Renderer-sovereign.** The renderer owns all visual interpretation. Two renderers can render the same presence stream completely differently and both are correct.
3. **Graceful degradation.** Every field is either required-and-always-present or optional-with-sane-defaults. A renderer that only understands `activity` and `emotion` should work.
4. **Local-first.** No cloud dependencies. The WebSocket runs on localhost or LAN. All data stays on-premises.
5. **Extensible.** Unknown message types and fields MUST be ignored (not rejected). This allows forward-compatible evolution.
6. **Latency-tolerant.** The protocol is designed for sub-second update latency, but does not guarantee hard real-time. Renderers MUST smooth between states, never snap.
7. **Audio-first pipeline.** The protocol does not transport audio. Audio is delivered out-of-band (HTTP or local file). The renderer does its own lip-sync from the actual audio waveform.

---

## 3. Transport

### 3.1 Primary Transport: WebSocket

- **URL:** `ws://<host>:<port>/ws/presence`
- **Protocol:** WebSocket (RFC 6455), JSON text frames only (no binary)
- **Encoding:** UTF-8 JSON, one message per frame
- **Heartbeat:** Server sends `{"type":"ping","timestamp":"<ISO8601>"}` every 15 seconds. Client responds with `{"type":"pong","timestamp":"<ISO8601>"}`. If no pong within 10 seconds, server may close the connection. If client receives no ping for 30 seconds, client should reconnect.

### 3.2 Message Flow

```
AI Core ──text──> Tagger ──presence_update──> WebSocket Server ──broadcast──> Renderer(s)
                    │
                    └──TTS tags──> TTS Engine ──audio file──> Renderer (HTTP fetch)
```

The Tagger is the primary publisher. The AI Core itself never connects to the WebSocket directly - the Tagger acts as the bridge, reading AI Core output and emitting presence messages.

### 3.3 Connection Lifecycle

**On client connect:**
- Server immediately sends a `state_snapshot` message containing the current presence state
- Client initializes its renderer state from this snapshot

**On client disconnect:**
- Server logs the disconnect but does not change presence state
- Renderer should fall back to idle animation after a configurable timeout (default: 5 seconds without any message)

**On tagger disconnect (publisher loss):**
- Server broadcasts `{"type":"presence_update","activity":"idle","emotion":"calm","energy":0.3,"attention":"nothing","source":"system","timestamp":"<ISO>","seq":<N>}`
- This signals "AI went away, go to safe idle"

---

## 4. Message Types

All messages share these common fields:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `type` | string | yes | Message type identifier |
| `timestamp` | string | yes | ISO 8601 UTC timestamp |
| `source` | string | yes | Publisher identifier (e.g. `"tagger"`, `"system"`, `"ruview"`) |
| `seq` | integer | yes | Per-source sequence number, monotonically increasing. Used for ordering and dedup. |

### 4.1 `presence_update`

The core message. Publishes the AI's current presence state. Sent whenever the AI's state changes meaningfully.

```json
{
  "type": "presence_update",
  "timestamp": "2026-07-23T14:32:01.234Z",
  "source": "tagger",
  "seq": 42,

  "activity": "speaking",
  "emotion": "excited",
  "energy": 0.85,
  "attention": "user",

  "pose_hints": {
    "head_tilt": -0.1,
    "lean": 0.2,
    "arm_raise": "none"
  },

  "speech_metadata": {
    "audio_url": "http://your-host:8080/audio/abc123.wav",
    "audio_duration_ms": 3200,
    "visemes": false,
    "transcript": "Look at this!"
  }
}
```

---

### Field Reference

#### `activity` (required)

What the AI is doing right now. Explicit state machine:

| Value | Description | Renderer Behavior (suggested) |
|-------|-------------|-------------------------------|
| `idle` | No active task, waiting for input | Slow breathing, occasional head movement, relaxed posture |
| `thinking` | Processing input, generating response | Hand to chin or looking up, reduced movement, focused gaze |
| `listening` | Receiving user input (text or voice) | Head tilted slightly, attentive posture, eyes tracking |
| `speaking` | Audio is playing or about to play | Lip-sync active, gestures aligned to speech, head facing user |
| `reading` | Reading a document or long content | Eyes scanning, head slightly down, quieter posture |
| `waiting` | Finished speaking, awaiting user response | Relaxed but attentive, slight lean forward |
| `sleeping` | System idle for extended period | Closed eyes, slow breathing, minimal movement |

**State transitions** (renderer-owned, but tagger should follow):

```
idle ───> thinking ───> speaking ───> waiting ───> idle
                                        │
listening ───> thinking                  └──> idle (if no response after 30s)

any ───> sleeping (after 10 min of no activity)
sleeping ───> idle (on new user input)
```

#### `emotion` (required)

Current emotional state. One value at a time.

Standard values:
`happy`, `excited`, `curious`, `playful`, `calm`, `content`, `warm`, `thinking`, `focused`, `determined`, `sad`, `tired`, `frustrated`, `surprised`, `amused`, `smug`

Custom emotions: Renderers MUST accept unknown emotion values. Unknown emotions should fall back to a neutral expression with the `energy` value modulating intensity.

Future: namespace-prefixed custom emotions (e.g. `"custom:sheepish"`) for proprietary extensions.

#### `energy` (required)

Float `0.0` to `1.0`. Modulates everything.

| Range | Effect (renderer discretion) |
|-------|------|
| 0.0-0.2 | Drowsy, slow, minimal movement |
| 0.2-0.4 | Relaxed, calm pace |
| 0.4-0.6 | Normal, alert |
| 0.6-0.8 | Energetic, bigger gestures |
| 0.8-1.0 | Intense, fast, large movements |

Energy affects:
- Idle animation speed and amplitude
- Gesture speed and amplitude
- Blink rate
- Head movement frequency and range
- Breathing depth and rate

#### `attention` (required)

Where the AI's attention is directed:

| Value | Description | Renderer Behavior (suggested) |
|-------|-------------|-------------------------------|
| `user` | Focused on the user | Head and eyes toward camera/user position |
| `screen` | Looking at something on screen | Head and eyes toward screen offset |
| `thinking` | Internal processing | Eyes up or closed, inward focus |
| `nothing` | No specific attention | Relaxed gaze, slow drift |

#### `pose_hints` (optional)

Abstract suggestions for body posture. All values are suggestions - the renderer MAY ignore them.

| Field | Type | Range | Description |
|-------|------|-------|-------------|
| `head_tilt` | float | -1.0 to 1.0 | Head tilt (negative = left, positive = right) |
| `lean` | float | -1.0 to 1.0 | Body lean (negative = back, positive = forward) |
| `arm_raise` | string | `none`, `left`, `right`, `both` | Suggest arm movement |
| `hip_shift` | float | -1.0 to 1.0 | Weight shift (negative = left hip, positive = right hip) |
| `gaze_x` | float | -1.0 to 1.0 | Eye gaze horizontal offset (relative to attention target) |
| `gaze_y` | float | -1.0 to 1.0 | Eye gaze vertical offset |

If `pose_hints` is omitted entirely, the renderer maintains its current pose and transitions naturally.

#### `speech_metadata` (optional, only present during `speaking` activity)

| Field | Type | Description |
|-------|------|-------------|
| `audio_url` | string | HTTP URL where the renderer can fetch the audio file |
| `audio_duration_ms` | integer | Duration of the audio in milliseconds |
| `visemes` | boolean | Whether viseme data is included (default: false - renderer does its own lip-sync) |
| `viseme_data` | array | Optional: pre-computed viseme timestamps. If absent, renderer analyzes audio waveform. |
| `transcript` | string | The text being spoken (for subtitle display or fallback) |
| `sentence_index` | integer | For long responses split into sentences, which sentence this is (0-indexed) |
| `sentence_total` | integer | Total sentences in this response |

**Audio fetch protocol:**
- Renderer fetches audio via HTTP GET to `audio_url`
- Audio format: WAV (16-bit PCM, mono, 22050 Hz recommended for low latency)
- Audio is available at the URL for at least 60 seconds after the `presence_update` is sent
- Renderer should fetch immediately on receiving `speech_metadata` and begin playback
- If audio_url is unreachable, renderer should display the transcript (if available) and log an error

### 4.2 `gesture`

One-shot event. Not a continuous state. Fires when a specific expressive moment happens.

```json
{
  "type": "gesture",
  "timestamp": "2026-07-23T14:32:01.500Z",
  "source": "tagger",
  "seq": 43,

  "gesture": "wave",
  "intensity": 0.7,
  "duration_hint_ms": 1200
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `gesture` | string | yes | Gesture identifier (see standard gestures below) |
| `intensity` | float | no (default 0.5) | 0.0-1.0, modulates amplitude |
| `duration_hint_ms` | integer | no (default 1000) | Suggested duration in milliseconds |

**Standard gestures:**
`wave`, `nod`, `shake_head`, `shrug`, `point`, `thinking_pose`, `clap`, `facepalm`, `fist_pump`, `stretch`

Custom gestures: Same namespace convention as emotions. Renderers MUST ignore unknown gestures.

### 4.3 `interrupt`

Fires when the user interrupts the AI mid-response. The renderer should immediately stop any playing audio and animation, and transition to `listening`.

```json
{
  "type": "interrupt",
  "timestamp": "2026-07-23T14:32:03.000Z",
  "source": "tagger",
  "seq": 44,
  "reason": "user_input"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `reason` | string | no | `"user_input"`, `"system"`, `"timeout"` |

### 4.4 `state_snapshot`

Sent on client connect. Contains the current full presence state so the renderer can initialize.

```json
{
  "type": "state_snapshot",
  "timestamp": "2026-07-23T14:32:01.000Z",
  "source": "system",
  "seq": 0,

  "activity": "idle",
  "emotion": "calm",
  "energy": 0.3,
  "attention": "nothing"
}
```

Fields are the same as `presence_update` minus `speech_metadata` and `pose_hints` (those are transient and not snapshotted).

### 4.5 `environment` (optional)

Published by sensing systems (e.g., RuView WiFi sensing, camera-based presence detection). Not by the tagger.

```json
{
  "type": "environment",
  "timestamp": "2026-07-23T14:32:01.000Z",
  "source": "ruview",
  "seq": 100,

  "user_present": true,
  "user_count": 1,
  "user_direction": "left",
  "user_distance": 2.5,
  "room_ambient": "normal"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `user_present` | boolean | yes | Is a user detected in the room? |
| `user_count` | integer | no | Number of people detected |
| `user_direction` | string | no | `"left"`, `"center"`, `"right"`, `"away"` - rough direction from screen/avatar |
| `user_distance` | float | no | Approximate distance in meters (if available) |
| `room_ambient` | string | no | `"quiet"`, `"normal"`, `"loud"` - ambient noise level |

The renderer uses this to:
- Turn the avatar's head toward the user when `user_present` is true
- Wake from sleeping when user enters
- Adjust speaking volume/energy based on distance

### 4.6 `ping` / `pong`

Heartbeat messages. See §3.1.

```json
{"type":"ping","timestamp":"2026-07-23T14:32:01.000Z","source":"system","seq":0}
{"type":"pong","timestamp":"2026-07-23T14:32:01.100Z","source":"renderer","seq":0}
```

---

## 5. Sequencing & Ordering

### 5.1 Sequence Numbers

Each source maintains its own monotonically increasing sequence counter starting at 0. The sequence number helps renderers:
- Detect missed messages (gap in sequence)
- Deduplicate (same seq seen twice)
- Order messages from the same source

Cross-source ordering is by `timestamp`. If timestamps are equal, order is undefined (renderers should not depend on sub-millisecond cross-source ordering).

### 5.2 Backpressure

If a renderer is slow and messages pile up:
- `presence_update` messages: keep only the latest. Drop older updates. This is safe because presence is continuous state - only the current state matters.
- `gesture` messages: queue up to 3, then drop oldest. Gestures are discrete events and shouldn't be lost entirely, but shouldn't pile up either.
- `interrupt` messages: always deliver immediately, bypass any queue.
- `environment` messages: keep only the latest.

### 5.3 Ordering Guarantees

- Within a single source: messages are delivered in `seq` order. If seq 42 arrives after seq 43, the renderer should apply seq 43's state and ignore the stale seq 42 message.
- Across sources: best-effort by timestamp. No hard guarantee.
- `interrupt` always wins - if an interrupt arrives, any queued `speech_metadata` or `presence_update` with `activity: "speaking"` should be discarded.

---

## 6. Activity State Machine

The tagger is responsible for publishing state transitions. The renderer is responsible for animating them.

```
                    ┌─────────┐
              ┌─────│ sleeping │◄──────────────────────────┐
              │     └────┬────┘                            │
              │          │ user input                      │ 10 min no activity
              │          ▼                                 │
              │     ┌─────────┐    user input          ┌────┴───┐
              │     │  idle   │──────────────────────>│listening│
              │     └────┬────┘                      └────┬────┘
              │          │ start processing               │
              │          ▼                                ▼
              │     ┌─────────┐                      ┌─────────┐
              │     │thinking │─────────────────────>│ speaking │
              │     └────┬────┘                      └────┬────┘
              │          │                                 │
              │          │ done speaking                    │ audio finished
              │          ▼                                 ▼
              │     ┌─────────┐                      ┌─────────┐
              │     │ waiting │                      │  idle   │
              │     └────┬────┘                      └─────────┘
              │          │ 30s no response
              └──────────┘
```

**State transition rules for the tagger:**

1. **idle → thinking**: When the AI Core starts generating a response
2. **thinking → speaking**: When TTS audio is ready and about to play
3. **speaking → waiting**: When audio playback is estimated to be complete
4. **waiting → idle**: After 30 seconds with no user response, or immediately if user starts typing
5. **idle → sleeping**: After 10 minutes of no activity
6. **sleeping → idle**: On any user input
7. **listening → thinking**: When user input is complete and processing begins
8. **any → listening**: On `interrupt` with `reason: "user_input"`
9. **any → idle**: On publisher disconnect (system-generated)

**Renderer responsibilities:**
- Smooth transitions between states (never snap). Suggested transition time: 300-500ms for emotion, 200-300ms for activity.
- Each state has its own idle animation set. The renderer blends between them.
- `thinking` and `speaking` states can have dynamic intensity based on `energy`.

---

## 7. Emotional Tagger Interface

The tagger is the bridge between the AI Core and the Presence API. It has two outputs for every AI Core response: a Presence API message stream and TTS paraling tags.

### 7.1 Input

The tagger receives:
1. **AI Core text output** - the raw text the AI generated
2. **AI Core state signals** - whether the AI is thinking, done thinking, idle, etc. These come from the Hermes plugin (Block 3).

### 7.2 Output A: Presence API

The tagger publishes `presence_update` messages as described in §4.1.

### 7.3 Output B: TTS Paraling Tags

The same emotion classification is mapped to your TTS engine paraling tags, injected into the text before sending to TTS.

**Emotion → Paraling Tag Mapping:**

| Emotion | Paraling Tag(s) | Notes |
|---------|------------------|-------|
| happy | (none) | Happy is the default cheerful tone |
| excited | (none, higher pitch) | Pitch handled by TTS config |
| curious | (none) | Curious is a tone, not a paraling |
| playful | [giggle] | Insert at natural laugh points |
| calm | [exhale] | Insert at start of response |
| content | [sigh] | Relieved sigh at natural points |
| warm | (none) | Warm is a tone |
| thinking | (none) | Silence/hesitation is natural |
| focused | (none) | Direct, clear speech |
| determined | (none) | Firm, clear |
| sad | [sigh] | Heavier, slower sigh |
| tired | [exhale] | Long, slow exhale |
| frustrated | [groan] | At natural frustration points |
| surprised | [gasp] | At the surprising moment |
| amused | [laughter] | Natural laugh points |
| smug | [humming] | Satisfied little hum |

**Rules:**
- Tags are inserted at natural sentence boundaries or emotional peaks
- Maximum 1-2 tags per sentence
- Tags never replace words - they're prefixed/injected
- No emojis. Ever. The tagger must strip emojis from the text before TTS.
- The tagger must not alter the meaning of the text

### 7.4 Processing Pipeline

```
AI Core text output
       │
       ▼
  ┌─────────┐
  │ Strip   │  Remove emojis, clean text
  │ emojis  │
  └────┬────┘
       │
       ▼
  ┌─────────┐
  │ Emotion │  Classify emotion + energy from text
  │ Classify│  Output: emotion string, energy float
  └────┬────┘
       │
       ├──> Presence API: presence_update message
       │
       ▼
  ┌─────────┐
  │ Paraling │  Inject [tags] into text at natural points
  │ Inject  │  Output: tagged text for TTS
  └────┬────┘
       │
       ▼
  TTS Engine (your TTS engine)
```

### 7.5 Sentence-Level Emotion (Future)

For long responses, the tagger can split text into sentences and emit a `presence_update` before each sentence's audio plays. This enables mid-response emotion shifts (e.g., starts curious, gets excited).

In v1, the tagger emits one `presence_update` per response. The `sentence_index` and `sentence_total` fields in `speech_metadata` are reserved for future streaming support.

---

## 8. Failure Modes & Graceful Degradation

### 8.1 Tagger Crash

- The WebSocket server detects publisher disconnect
- Server broadcasts a system `presence_update` with `activity: "idle"`, `emotion: "calm"`, `energy: 0.3`
- Renderer transitions to idle over 1-2 seconds
- Tagger should be supervised (systemd/Docker) and auto-restart

### 8.2 WebSocket Server Crash

- Renderer detects no ping for 30 seconds
- Renderer falls back to idle animation
- Renderer attempts reconnection with exponential backoff: 1s, 2s, 4s, 8s, max 30s
- On reconnect, receives `state_snapshot` and resumes

### 8.3 TTS Timeout / Failure

- If TTS fails, the tagger should NOT publish `speech_metadata`
- The tagger publishes `presence_update` with `activity: "speaking"` and `speech_metadata.transcript` only (no `audio_url`)
- The renderer displays the transcript (if it supports subtitles) and does a "silent speaking" animation
- Alternatively, the tagger can skip `speaking` entirely and go straight to `waiting`

### 8.4 Audio Fetch Failure

- Renderer cannot fetch `audio_url` within 3 seconds
- Renderer falls back to transcript display
- Renderer logs error
- Does not retry (the audio may not exist yet)

### 8.5 Renderer Crash

- No impact on the rest of the system
- On renderer restart, it connects, receives `state_snapshot`, resumes
- No state is lost on the server side (server is stateless regarding renderers)

### 8.6 RuView / Environment Sensor Failure

- No `environment` messages are published
- Renderer continues without environment awareness
- Avatar does not turn head toward user, but all other behavior continues normally
- This is purely a degradation, not a failure

### 8.7 Network Partition (renderer on different machine)

- Same as WebSocket server crash from renderer's perspective
- Same as renderer crash from server's perspective
- Both sides degrade gracefully and reconnect when network is restored

---

## 9. Multi-Client Support

### 9.1 Broadcast Model

The WebSocket server broadcasts all messages to all connected clients. There is no per-client state, no per-client customization.

### 9.2 Multiple Renderers

Multiple renderers can connect simultaneously (e.g., a desktop renderer and a browser renderer on a tablet). Both receive the same message stream.

### 9.3 Client Identification

Clients SHOULD send a `client_hello` message on connect (before receiving `state_snapshot`):

```json
{
  "type": "client_hello",
  "timestamp": "2026-07-23T14:32:01.000Z",
  "source": "renderer",
  "seq": 0,
  "client_id": "renderer-desktop",
  "client_type": "godot",
  "version": "1.0",
  "capabilities": ["speech_metadata", "pose_hints", "environment", "gesture"]
}
```

The server uses `capabilities` to optionally filter messages (e.g., don't send `environment` to a client that doesn't support it). In v1, this filtering is optional - renderers should ignore unknown message types anyway.

### 9.4 Multiple AI Cores (Future)

v1 supports a single AI Core (single tagger publisher). Future versions may support multiple AI cores, each with their own `source` identifier. The `source` field in messages enables this. For now, the server only accepts messages from one configured publisher.

---

## 10. Security & Privacy

### 10.1 Network Scope

- The WebSocket server binds to `0.0.0.0:<port>` but is intended for LAN use only
- No authentication in v1 (trusted local network)
- Future: API key authentication for remote clients

### 10.2 Data Flow

```
AI Core (text) → Tagger (local) → WebSocket Server (local) → Renderer (LAN)
                    │
                    └──> TTS Engine (local)
```

No data leaves the local network. The tagger runs on the server. The WebSocket server runs on the server. TTS runs on the server. The renderer runs on the server or any LAN device.

### 10.3 Audio Files

- Audio files are served via HTTP from the server
- Files are temporary, deleted after 60 seconds
- No persistent storage of audio

### 10.4 Logging

- The WebSocket server logs connection events and errors
- The tagger logs emotion classification decisions (for debugging)
- No message content is logged by the server (privacy)
- The tagger may log text content locally for debugging, configurable via environment variable

---

## 13. Versioning

- This is v1.0-draft
- Breaking changes increment the major version
- Additive changes (new fields, new message types) are backward-compatible
- Unknown fields and message types MUST be ignored by clients and servers
- The `version` field in `client_hello` indicates which spec version the client implements

---

## 14. Changelog

| Date | Version | Changes |
|------|---------|---------|
| 2026-07-23 | 0.1-draft | Initial draft, created during research phase |
| 2026-07-23 | 1.0-draft | Full spec with failure modes, multi-client, state machine, tagger interface, security |

---

*This specification is part of the Effigy project. Feedback and contributions welcome.*
