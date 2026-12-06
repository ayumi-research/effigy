# Connect your Hermes agent to the avatar

This repo ships the **stage** - the 3D renderer, a LiveKit SFU, and a Kokoro TTS
server. It does **not** ship a brain. If you already run a
[Hermes agent](https://github.com/NousResearch/hermes-agent), this guide wires it
to the stage so your agent can see and be heard through the avatar.

If you *don't* run Hermes, see [`BRING-YOUR-OWN.md`](./BRING-YOUR-OWN.md) - the
avatar only speaks a small LiveKit data-channel protocol, so any agent can drive
it.

> Every step below has a **verify** line. Do them in order; if a verify fails,
> fix it before moving on. Half this guide exists because we hit each of these
> the hard way.

---

## 0. Prerequisites

- A working Hermes agent (`hermes gateway run` starts cleanly on its own).
- The stage running: `cd docker && docker compose up -d` (brings up LiveKit,
  the renderer, and Kokoro). See the repo [`README.md`](../README.md).
- The stage and Hermes can reach each other on the network (same host is
  simplest - LiveKit `:7880`, renderer and tokens `:8080`, and Kokoro `:8880`
  are all local then).

**Verify the stage:**
```bash
curl -s -o /dev/null -w "renderer %{http_code}\n"  http://localhost:8080/
curl -s -o /dev/null -w "kokoro   %{http_code}\n"  http://localhost:8880/v1/audio/voices
```
Both should be `200`.

---

## 1. Check the LiveKit plugin

This guide and `config.example.yaml` require the legacy Hermes plugin
(`hermes_livekit`), registered as `livekit` under `hermes_agent.plugins`.
Use a compatible version already installed in your Hermes environment. The
upstream repository now ships [`hermes-realtime`](https://github.com/kortexa-ai/hermes-realtime)
with the `realtime` entry point. For a fresh install, follow upstream's
[rollback instructions](https://github.com/kortexa-ai/hermes-realtime#upgrade-from-hermes-livekit)
if you have a known-compatible legacy commit, or use the
[bring-your-own-agent guide](./BRING-YOUR-OWN.md) to wire the stage.

**Verify the plugin is discoverable:**
```bash
python -c "from importlib.metadata import entry_points as e; \
print([x.name for x in e(group='hermes_agent.plugins')])"
# -> should include 'livekit'
```

---

## 2. Point Hermes at the stage (env)

Add to your Hermes `.env` (`$HERMES_HOME/.env`):

```env
LIVEKIT_URL=ws://<stage-host>:7880          # ws://localhost:7880 if same host
LIVEKIT_API_KEY=avatar-dev-key              # must match the stage's key
LIVEKIT_API_SECRET=avatar-dev-secret        # must match the stage's secret
LIVEKIT_ROOM=effigy
LIVEKIT_AGENT_NAME=YourAgent
LIVEKIT_HOME_CHANNEL=effigy
LIVEKIT_ALLOWED_USERS=avatar-browser
```

The key/secret **must match** what the stage's token server signs with (default
`avatar-dev-key` / `avatar-dev-secret` - change both in the stage env *and* here
for anything internet-facing).

---

## 3. Config: STT, TTS, and the plugin

Merge these into your Hermes `config.yaml` (full example in
[`config.example.yaml`](./config.example.yaml)):

```yaml
plugins:
  enabled: [livekit]        # add livekit to whatever you already run

stt:
  enabled: true
  provider: local           # 'local' == in-process faster-whisper. NOT 'openai'.
  local:
    model: base             # base is fast + fine; small/medium for accuracy
  language: en

tts:
  provider: openai          # OpenAI-compatible - points at Kokoro, not OpenAI
  openai:
    model: kokoro
    voice: af_heart         # any of Kokoro's 54 voices
    base_url: http://<stage-host>:8880/v1
    api_key: local-no-key   # MUST be non-empty (see gotcha #2) - Kokoro ignores it

voice:
  auto_tts: true            # speak every reply on the voice surface
```

Install faster-whisper if your Hermes doesn't already have the `voice` extra:
```bash
uv pip install faster-whisper==1.2.1 sounddevice
```

---

## 4. Start and verify

```bash
hermes gateway restart
```

**Verify - the agent joined the room:**
```bash
grep -iE "livekit connected|Room .* (empty|joining)" $HERMES_HOME/logs/gateway.log | tail -3
# -> "livekit connected" and it watching/joining effigy
```

**Verify - TTS actually generates** (this is the one that bites; run it from the
Hermes environment):
```python
from tools.tts_tool import text_to_speech_tool, check_tts_requirements
print(check_tts_requirements())                       # -> True
print(text_to_speech_tool(text="testing", output_path="/tmp/t.mp3")[:120])
# -> {"success": true, ...}
```
If `check_tts_requirements()` is `False`, you skipped gotcha #2.

**Verify - end to end:** open `http://localhost:8080` or the HTTPS deployment URL
(the mic needs a secure origin, gotcha #3), click **Connect**, and talk. She should transcribe, think, and *speak back*.

---

## Gotchas (all of these cost us real time)

**1. `HERMES_WRITE_SAFE_ROOT` breaks auto-TTS silently (Dockerized Hermes only).**
The auto-voice-reply writes its audio to `tempfile.gettempdir()` (`/tmp`). If
your Hermes image sets `HERMES_WRITE_SAFE_ROOT` (the official image sets it to
`/opt/data`), the write-guard rejects `/tmp` and TTS silently falls back to
text - *no error in the log*. Fix: point temp files inside the safe root:
```yaml
# docker-compose / run env for Hermes
environment:
  - TMPDIR=/opt/data/tmp      # and: mkdir the dir, ensure it's writable
```

**2. The `openai` TTS provider requires a non-empty `api_key` - even for a local
server.** Kokoro (and cb-turbo, etc.) ignore the key because `base_url` points at
them, but `check_tts_requirements()` returns `False` if neither
`tts.openai.api_key` nor `OPENAI_API_KEY`/`VOICE_TOOLS_OPENAI_KEY` is set - and
then TTS never runs, with *no error*. Set `api_key: local-no-key` (any string).

**3. The mic needs a secure origin.** Browsers only expose `getUserMedia` on
secure origins such as HTTPS or `http://localhost`. If Connect succeeds but she
never hears you, check the page origin. Use `localhost` directly or through an SSH
tunnel. For an HTTPS deployment, terminate TLS and the renderer will use `wss://`.

**4. STT provider is `local`, not `openai`.** The built-in `openai` STT provider
sends audio to `api.openai.com` regardless of `base_url` and 401s on a
placeholder key → empty transcript → the agent simply never replies to speech.
Use `provider: local` (in-process faster-whisper).

**5. Plugin/Hermes version skew.** If the plugin logs
`registered unknown hook '<name>'`, it's built against a different Hermes
version than yours. It's usually benign (other hooks still register), but if
behavior is off, align the plugin and Hermes versions.
