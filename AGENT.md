# Setup runbook (for an AI agent)

You are an AI agent setting up **Effigy** for your human. Follow these
steps **in order**. Each has a **Verify** - do not proceed past a failing verify;
fix it first (the fixes are linked). Report the outcome of each step to your human.

> Tell your human up front: this project is **highly experimental** - a proof of
> concept, not a hardened product. Expect to debug. Set that expectation before
> you begin.

Assume nothing about the environment - check it (Step 0).

---

## Step 0 - Environment

```bash
docker --version && docker compose version    # need Docker + Compose
```
Ask your human two things before continuing:
1. **Which agent runs the brain?** If they run [Hermes](https://github.com/NousResearch/hermes-agent), you'll use `agent/CONNECT-HERMES.md`. Otherwise `agent/BRING-YOUR-OWN.md`.
2. **A VRM avatar** - use the bundled `soul.vrm`, or drop a supplied VRM 1.0 file in `docker/renderer/` and set `VRM_FILE` in `docker/compose.yml`.

**Verify:** Docker and Compose both report versions.

---

## Step 1 - Bring up the stage

```bash
(cd docker && docker compose up -d --build)
```
This starts LiveKit (`:7880`), the renderer and token endpoint (`:8080`),
and Kokoro TTS (`:8880`).

**Verify:**
```bash
./checkup.sh
```
Every line should say `ok`. If `kokoro` isn't up yet it's still pulling its model
- wait ~30s and re-run. If the compose is slow or failing on the UDP port range,
switch the `avatar` service to `network_mode: host` (see the comment in
`docker/compose.yml`). The check also confirms Kokoro actually *synthesizes*, not
just that it's alive.

---

## Step 2 - Wire the brain

**Hermes:** follow **[`agent/CONNECT-HERMES.md`](./agent/CONNECT-HERMES.md)** exactly -
verify that the compatible legacy `livekit` plugin is installed, set the `LIVEKIT_*` env, merge
[`agent/config.example.yaml`](./agent/config.example.yaml), restart. That guide's
five gotchas are the difference between "works" and "silently replies only in
text" - don't skip its verify steps.

**Other agent:** follow **[`agent/BRING-YOUR-OWN.md`](./agent/BRING-YOUR-OWN.md)** -
join the LiveKit room, subscribe to the browser's audio, run your own STT→LLM→TTS,
publish speech back, and emit the data-channel events from
[`specs/presence-api-v1.md`](./specs/presence-api-v1.md).

**Verify (Hermes):** the gateway log shows `livekit connected` and the room being
watched/joined; and the in-environment TTS test returns `success: true` (both
commands are in `CONNECT-HERMES.md` §4). **Verify (other):** your agent appears
as a participant in the room and publishes an audio track.

---

## Step 3 - End-to-end test

Tell your human to open **`http://localhost:8080` or the HTTPS deployment URL**,
click **Connect**, and say something.

**Verify:** she transcribes their speech, the brain responds, and **she speaks
back** with lip-sync. If she hears but only *types* back, it's almost always
gotcha #1 or #2 in `CONNECT-HERMES.md` (write-guard `TMPDIR`, or the missing
dummy `tts.openai.api_key`).

---

## Step 4 - Make it theirs (optional)

- **Voice:** change `tts.openai.voice` to any of Kokoro's 54 (`af_heart`, `af_bella`, …).
- **Avatar:** follow the avatar steps in the [README](README.md#making-it-yours).
- **Animations:** ships with idles and emotion gestures; add clips per [`AGENTS.md`](./AGENTS.md). Respect [`ASSETS.md`](./ASSETS.md) - most free packs forbid *redistribution* (bundle nothing you didn't make or that isn't explicitly redistributable).
- **Personality:** that's the brain's system prompt, not the stage.

---

## If something's wrong

- **Connects but she can't hear you** → insecure origin. Use HTTPS or reach the renderer over `localhost` with an SSH tunnel.
- **Hears you, replies only in text** → `CONNECT-HERMES.md` gotchas #1 (`TMPDIR`) and #2 (dummy `api_key`).
- **Never replies to speech at all** → STT is on `openai` instead of `local` (gotcha #4).
- **No audio track / can't join** → LiveKit key/secret mismatch between the stage env and the agent env.

Full component/port/protocol reference: [`ARCHITECTURE.md`](./ARCHITECTURE.md).
