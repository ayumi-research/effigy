# Effigy

A fashioned body and voice for your AI agent — a self-hosted 3D avatar you talk
to out loud. Your microphone goes in, your agent thinks, and a VRM character
speaks back with lip-sync and expression, all running on your own hardware over
WebRTC.

![Effigy running the bundled Soul avatar — dark theme, idle motion, terminal and debug panels](media/effigy_sample_2.png)

> **Status: highly experimental.** This is a working proof of concept, not a
> hardened product. Expect rough edges, breaking changes without notice, and a
> setup that assumes you're comfortable reading logs and debugging. It runs; it
> has not been battle-tested across environments. Use it in that spirit.

You supply the brain (any AI agent). This repo is the **stage**: a browser
renderer, a LiveKit voice pipeline, and a local text-to-speech server — the parts
that turn a text agent into something you can speak with and watch.

## What you get

- A 3D avatar in the browser via [@pixiv/three-vrm](https://github.com/pixiv/three-vrm) — any VRM 1.0 model.
- A real voice loop: mic → speech-to-text → your agent → speech → the avatar's voice, over LiveKit/WebRTC.
- Lip-sync from the spoken audio, facial expression from the agent's emotion, and idle motion (breathing, blinking, gaze, sway).
- Local TTS via [Kokoro](https://github.com/remsky/Kokoro-FastAPI) — 54 voices, near real-time on CPU, Apache-2.0.
- No required cloud services. The only thing that leaves your machine is whatever your agent chooses to call.

## How it works

```
  Browser (mic + 3D avatar)                 Your machine / LAN
 ┌───────────────────────────┐        ┌──────────────────────────────┐
 │  three-vrm renderer :8080 │        │  LiveKit SFU :7880 (WebRTC)  │
 │  • getUserMedia (mic) ────┼──audio─┼─▶                            │
 │  • lip-sync + expression ◀┼──audio─┼── your agent publishes speech│
 │  • data-channel events ◀──┼────────┼── presence / transcript      │
 └───────────────────────────┘        └───────────────┬──────────────┘
                                                      │
                             ┌────────────────────────┴─────────────┐
                             │  Your agent (the brain — you supply) │
                             │   STT ─▶ LLM ─▶ TTS                  │
                             │   TTS ─▶ Kokoro :8880 (this repo)    │
                             └──────────────────────────────────────┘
```

The brain and the stage meet in a LiveKit room and exchange a small
[data-channel protocol](./specs/presence-api-v1.md) (presence/emotion, transcript,
speaking/listening). Any agent that joins the room and speaks it drives the
avatar. There's a first-class guide for [Hermes](https://github.com/NousResearch/hermes-agent);
anything else works via the protocol.

## Quick start

Bring up the stage (renderer + LiveKit + Kokoro TTS):

```bash
cd docker
docker compose up -d
```

Open `http://localhost:8080`. You'll see the avatar; Connect will report it can't
find a brain yet — that's the next step.

Wire an agent:

- **Hermes:** [`agent/CONNECT-HERMES.md`](./agent/CONNECT-HERMES.md) — plugin plus config, about ten minutes.
- **Anything else:** [`agent/BRING-YOUR-OWN.md`](./agent/BRING-YOUR-OWN.md) and the [protocol spec](./specs/presence-api-v1.md).

Then open the renderer on `localhost` or your LAN IP (the microphone needs a
secure origin — a plain remote IP won't prompt), click Connect, and talk.

If you're pointing an AI coding agent at this repo, start it on
[`AGENT.md`](./AGENT.md) — a step-by-step runbook with a check after each step.

## What's in here

| Path | What |
|---|---|
| [`AGENT.md`](./AGENT.md) | Setup runbook, written for an AI agent to execute |
| [`docker/compose.yml`](./docker/compose.yml) | The whole stage in one command |
| [`agent/CONNECT-HERMES.md`](./agent/CONNECT-HERMES.md) | Wire an existing Hermes agent |
| [`agent/config.example.yaml`](./agent/config.example.yaml) | Hermes config sections to merge |
| [`agent/BRING-YOUR-OWN.md`](./agent/BRING-YOUR-OWN.md) | Drive the avatar from any agent |
| [`ARCHITECTURE.md`](./ARCHITECTURE.md) | Components, ports, data-channel protocol |
| [`renderer/`](./renderer/) | The single-file renderer, an avatar, and idle clips |
| [`tools/`](./tools/) | Animation converters and generators |
| [`ASSETS.md`](./ASSETS.md) | What may and may not be redistributed — read before adding assets |
| [`AGENTS.md`](./AGENTS.md) | How to add your own animations |

## Making it yours

- **Avatar:** drop any VRM 1.0 file in `renderer/` and set `VRM_FILE` in the compose. Make one for free in [VRoid Studio](https://vroid.com/en/studio).
- **Voice:** any of Kokoro's 54 voices; set `voice:` in the agent config.
- **Personality:** your agent's system prompt. The stage is only the body.
- **Animations:** ships with generated, license-clean idle clips. The richer gestures are **free downloads you grab yourself** — most VRM animation packs (pixiv/VRoid, Mixamo, CMU-derived) are free to *use* but forbid *redistribution*, so we point at them rather than bundle them. See [**AGENTS.md → Finding example animation**](./AGENTS.md#finding-example-animation) for the sources and links, and [`ASSETS.md`](./ASSETS.md) for the terms.

![A customised setup — a user-supplied VRM with a fuller animation set](media/effigy_sample_1.png)

*What it can grow into once you bring your own avatar and add gestures — a fresh clone ships the Soul avatar and idle clips shown up top.*

## License

Code is MIT ([`LICENSE`](./LICENSE)). Bundled assets are redistributable; see
[`ASSETS.md`](./ASSETS.md) for provenance. Dependencies are permissive
(three.js and three-vrm, MIT; LiveKit, Apache-2.0; Kokoro, Apache-2.0).
