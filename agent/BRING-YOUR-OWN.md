# Drive the avatar from any agent

The avatar doesn't care what your brain is. It joins a **LiveKit room** and
follows a tiny contract. Implement that contract in whatever stack you like
(Python, Node, Go - LiveKit has SDKs for all of them) and the face comes alive.

Use this if you're **not** on Hermes. (If you are, `CONNECT-HERMES.md` does all
of this for you.)

---

## The contract

Your agent is just another participant in the room. It must:

**1. Join the room.**
Get a token from the stage's token server, then connect:
```
GET http://<host>:8080/token?identity=my-agent&room=effigy  ->  {"token": "..."}
# connect to ws://<host>:7880 with that token
```
Or mint the JWT yourself with the LiveKit API key/secret (the same
`avatar-dev-key`/`avatar-dev-secret` the stage uses) - a `roomJoin` grant scoped
to the room. **Use any identity except `avatar-browser` or `presence-bridge`** -
the renderer treats every *other* participant as "the agent voice."

**2. Subscribe to the user's mic.**
The browser (`avatar-browser`) publishes an audio track. Subscribe to it - that's
the user speaking. Buffer it, run voice-activity detection, and cut utterances on
a silence gap (~1–1.5s works well).

**3. Transcribe → think → synthesize.**
Run your own STT on each utterance, feed the transcript to your LLM, and
synthesize the reply with your TTS. (This repo ships **Kokoro** on `:8880` with an
OpenAI-compatible `/v1/audio/speech` - you're welcome to use it.)

**4. Publish the speech back.**
Publish your synthesized audio as a **local audio track** in the room. The
renderer plays whatever the agent participant publishes and lip-syncs to it. Pause
your mic subscription while you're speaking so you don't transcribe your own voice
(echo).

**5. Emit data-channel events so she animates.**
Over the LiveKit data channel, publish these as JSON (see the table in
[`../ARCHITECTURE.md`](../ARCHITECTURE.md) and the full spec in
[`../specs/presence-api-v1.md`](../specs/presence-api-v1.md)):

| When | Event | Payload |
|---|---|---|
| You detect the user started talking | `agent:listening-start` | - |
| You start the LLM call | `agent:thinking-start` | - |
| You have the reply text | `presence_update` | `{"emotion": "...", "energy": 0.0–1.0}` |
| You have the reply text | `agent:agent-transcript` | `{"transcript": "...", "final": true}` |
| You start playing audio | `agent:speaking-start` | - |
| Audio finished | `agent:speaking-stop` | - |
| User barges in | `interrupt` | - |

Only `presence_update` (emotion) and publishing the audio track are strictly
required to look alive; the rest add polish (indicators, transcript, barge-in).

**Emotions** the renderer maps: `happy`, `sad`, `angry`, `surprised`, `relaxed`,
`neutral` (+ `energy` scales the intensity and whether the body moves). Anything
unmapped falls back to neutral.

---

## Minimal loop (pseudocode)

```
room = livekit.connect(url, token)                       # identity = "my-agent"
audio_out = room.publish_audio_track()

on room.track_subscribed(track from "avatar-browser"):
    for utterance in vad_segment(track):                 # cut on silence
        publish_data({"type": "agent:thinking-start"})
        text  = stt(utterance)
        reply = llm(text)
        publish_data({"type": "presence_update",
                      "emotion": classify(reply), "energy": 0.7})
        publish_data({"type": "agent:agent-transcript",
                      "transcript": reply, "final": True})
        pcm = tts(reply)                                  # e.g. POST kokoro :8880
        publish_data({"type": "agent:speaking-start"})
        pause_mic(); audio_out.play(pcm); resume_mic()
        publish_data({"type": "agent:speaking-stop"})
```

That's the whole thing. The reference implementation is the `hermes_livekit`
plugin (the predecessor to [hermes-realtime](https://github.com/kortexa-ai/hermes-realtime)) - a good read even if you're not
using Hermes; the adapter's audio buffering, VAD, and publish path are exactly
what steps 2 and 4 need.

---

## Gotchas (they'll bite you too)

- **Mic needs a secure origin.** The *browser* side only captures on
  HTTPS or `http://localhost` by default. Your agent side is unaffected,
  but if the user "connects" and you never get audio, that's why.
- **Key/secret must match.** The token you use must be signed with the same
  LiveKit key/secret the stage runs, or you can't join.
- **Don't transcribe your own TTS.** Pause/mute the mic subscription during
  playback, or add an ~0.3s guard after - otherwise you loop.
