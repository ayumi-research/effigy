# Working on this repo

Notes for anyone - human or agent - adding animation to the avatar renderer.
Read `ASSETS.md` first: several things this project *uses* locally cannot be
redistributed, and that constraint shapes most of what follows.

## Where things live

```
renderer/index.html        the renderer (single HTML file); the animation manifests live inside it
renderer/*.vrma            the motion clips it loads (idle_speak, idle_attentive, the emotion_* gestures, and any you add)
renderer/StandingBase.json base standing posture
docker/renderer/           the Docker build context - a copy of renderer/, baked into the image
tools/                     the converters and generators
```

There is one build. You edit `renderer/index.html` directly and add `.vrma`
clips next to it. If you serve via the Docker image, keep `docker/renderer/` in
sync (it's the image's build context) - copy the same files there and rebuild.

Clips whose licence does **not** allow redistribution must not be committed. Keep
them in a gitignored directory (the shipped `.gitignore` already excludes
`assets-local/`) and add them at deploy time only.

## The one rule that is not negotiable

**Nothing derived from Mixamo goes in the public tree.** Adobe allows use in
your own projects royalty-free but forbids "any type of free distribution of
character or animation raw files", and a format conversion does not launder
that. This covers the SillyTavern BVH pack, every `.vrma` converted from it,
and any pose harvested out of one.

Those assets live under `assets-local/`, which is gitignored. The public build
context is `docker/renderer/` - if a file is in there, it ships. Check before
adding anything.

## Adding an animation

### 1. Get a clip

Three routes, in rough order of how much work they are:

**Generate one.** `tools/make_idle_vrma.py` synthesises idles from sine
functions and a mathematically-defined A-pose. No third-party data, loop drift
exactly zero, ours to license. (The currently-shipped idles `idle_speak` /
`idle_attentive` are instead Kimodo-generated via `tools/soma_to_vrma.py` -
see the next route - but this tool remains for synthetic idles.)

```bash
./tools/make_idle_vrma.py all --out-dir build/original
```

**Generate with Kimodo (the shipped idles + emotion gestures).** NVIDIA
Kimodo-SOMA text→motion produces `.npz` rotation matrices; `tools/soma_to_vrma.py`
converts to `.vrma` (rotation-matrix based, not lossy BVH). Generated output is
original work - NVIDIA's Open Model License disclaims ownership of model output,
so these are free to redistribute and compatible with this repo's MIT license.

```bash
python3 tools/soma_to_vrma.py <kimodo.npz> <source.vrm> <output.vrma>
```

**Describe one.** [text-to-vrma](https://github.com/Kirakun0328/text-to-vrma)
(MIT) turns text into a keyframe *spec*; `tools/spec_to_vrma.py` converts that
spec to `.vrma`. Point its LLM-keyframe mode at any OpenAI-compatible endpoint
- a local model works and costs nothing. Generated output is yours: NVIDIA's
Open Model Agreement, which covers its ARDY engine, explicitly disclaims
ownership of model output.

```bash
./tools/spec_to_vrma.py spec.json -o renderer/my_clip.vrma
```

Read the honest limits below before investing in this route.

**Convert one.** `tools/bvh_to_vrma.py` handles BVH already retargeted to a VRM
humanoid rig (joints named as VRM humanoid bones - no retargeting step).

```bash
./tools/bvh_to_vrma.py --batch some_dir/ --out-dir build/converted
```

Ship the converter, never its output, when the source is Mixamo.

### 2. Register it

Animation is driven by a handful of manifest constants in `renderer/index.html`.
Search for each by name (they move as the file changes, so don't trust a line
number):

| constant | what it holds |
|---|---|
| `CLEAN_MOTIONS` | clips the renderer loads by default - the standard library |
| `MOTION_FILES` | every clip that gets a ▶ audition button |
| `IDLE_MOTIONS` | the pool the idle rotation draws from |
| `EMOTION_MOTION` | emotion name → clip |
| `POSTURE_SOURCES` | base standing pose |
| `POSE_FILES` | timed pose holds |
| `VRMA_FILES` | one-shot gesture clips |

Add your clip to `MOTION_FILES` first and audition it with the ▶ button. Promote
it into `IDLE_MOTIONS` only after watching it loop for a while - a clip that
reads fine once can be unbearable on repeat.

Edit `renderer/index.html` directly; that is the source. If you serve via Docker,
copy the edited file and the new `.vrma` into `docker/renderer/` and rebuild the
image.

(The constants are gated behind an `assetPack` switch - the default `clean` pack
is what most deployments run. A `full` pack exists for setups that add
non-redistributable clips locally; the split only matters if you use it.)

### 3. Verify it

```bash
./tools/vrma_to_pose.py --survey renderer/
```

Reports duration, keys, bones and loop drift per clip. `loop-clean` means first
and last frame match exactly; anything else visibly snaps.

## Three traps that have each cost a debugging session

**Every clip needs a `hips` bone, even an identity track.** three-vrm's loader
dereferences the hips node unconditionally to compute `restHipsPosition`, so a
clip without one throws `Cannot read properties of undefined (reading
'decompose')`, never loads, and its button silently does nothing - with no
error in the renderer's status line. `write_vrma` injects one automatically;
if you build `.vrma` some other way, do the same.

**A constant keyframe track does not author its bone.** three.js writes no
change for a track whose values never vary, so a bone pinned at a fixed angle
is left exactly where the previous frame ended. This is not hypothetical: it
let the procedural layer's ±1°/frame hip shift integrate to 156° in eight
seconds, which read as the whole body tumbling in mid-air.

**Procedural offsets must stay inside the frame guard.** Every procedural layer
(breathing, sway, auto-gesture, lip-sync) composes with
`bone.quaternion.multiply()`, which is only bounded if something rewrites the
bone each frame. Combined with the trap above, that is not guaranteed. The
whole procedural pass in `animate()` is therefore bracketed by
`beginProceduralFrame()` / `endProceduralFrame()`, which restore a per-bone base
when nothing else has authored it. **Do not add a bare `.multiply()` on a bone
outside that bracket.** Eyes are the documented exception: `updateGaze()` writes
them absolutely and owns them outright.

## What generated animation is currently good and bad at

Measured, not assumed - an LLM given text-to-vrma's own prompt produced five
clips with zero violations of the constraints that prompt states, so the joint
limits and loop closure come out right.

It is usable for **upper-body, head and arm motion with a described target
form**, and for subtle idles.

It fails at:

- **Legs and weight transfer.** Asked to shift weight side to side, it left both
  upper-leg tracks at zero and faked it with a 4–5 cm hip translation - textbook
  foot-slide. Anything needing a mocap prior is out of reach.
- **Timing.** This is the harder one. Linearly interpolating Euler keyframes
  gives every joint a constant angular velocity, so a motion starts, holds and
  stops at the same speed - no ease, no overlap between joints, no
  follow-through. A generated wave was anatomically legal and still read as
  construction machinery. Those qualities live in *key spacing*, and a model
  emitting sparse keys at round timestamps will not produce them. Fixing it
  needs easing and per-joint phase offsets, not a better prompt.

So: generate idles and simple gestures, and treat anything gestural and fast as
unsolved.

## Debugging the renderer

There is no substitute for watching the rig. `window.currentVrm` and
`window.currentMixer` are exposed for this. Useful things to sample:

```js
// angle of a bone away from rest, in degrees - watch for unbounded growth
const n = currentVrm.humanoid.getNormalizedBoneNode('hips');
2 * Math.acos(Math.min(1, Math.abs(n.quaternion.w))) * 180 / Math.PI;
```

A bone whose angle climbs steadily rather than oscillating is integrating -
see the third trap above.

Headless, Playwright drives it fine. Note that `window.currentVrm` is the only
handle into the module scope; if you need to know whether something *moves*
rather than what it is, diffing canvas pixels across frames is more robust than
reaching for internals.

## Finding example animation

- **[pixiv VRoid Project's VRMA pack](https://vroid.booth.pm/items/5512385)** - seven official `.vrma` gestures, free, good quality, and the cleanest third-party motion available for *local* use. Commercial use is permitted with the credit *"Animation credits to pixiv Inc.'s VRoid Project"*. **It still cannot ship:** the terms prohibit "distributing these motions or their alterations … in a way that can be rigged or extracted", which covers both committing the file and serving it from a public instance. Rendered output is fine; the raw `.vrma` is not. Read its Readme yourself rather than trusting a summary - the permissions are widely quoted and this restriction is widely omitted.
- **[VRM Assets Pack for SillyTavern](https://github.com/test157t/VRM-Assets-Pack-For-Silly-Tavern)** - 112 BVH clips already retargeted to a VRM humanoid rig and named on the GoEmotions taxonomy. Loops cleanly, converts with `bvh_to_vrma.py`, and is the fastest way to a large library. **Mixamo-derived - its own README names mixamo.com as the source - so fetch and convert locally, never commit.** It ships with no LICENSE file at all.
- **[text-to-vrma](https://github.com/Kirakun0328/text-to-vrma)** - generate your own from text. Its bundled pixiv AvatarSample models are *not* MIT; take the generator, not the samples.
- **[VRoid Hub](https://hub.vroid.com/)** - models and some motion. Every VRM embeds machine-readable licence terms in `extensions.VRMC_vrm.meta`; read `allowRedistribution`, `modification`, `commercialUsage`, `creditNotation` and `avatarPermission` before shipping anything.
- **VRoid Studio** - output is owned by whoever created it, so a model you make yourself is yours to redistribute once you set the export metadata to match.
