# Asset provenance

What may and may not be redistributed. Check this before adding anything to the
public repo - several of the assets this project *uses* locally cannot ship.

## Shippable

| Asset | Source | Terms |
|---|---|---|
| `renderer/soul.vrm` | Created by Z in VRoid Studio 2.14.0 | Author's own work. Embedded `VRMC_vrm.meta`: `avatarPermission: everyone`, `allowRedistribution: true`, `modification: allowModificationRedistribution`, `commercialUsage: corporation`, `creditNotation: unnecessary`, `allowExcessivelySexualUsage: true`. Verified 2026-08-04. |
| `renderer/idle_speak.vrma`<br>`renderer/idle_attentive.vrma`<br>`renderer/StandingBase.json` | Idles: Kimodo-generated (NVIDIA Kimodo-SOMA text→motion → VRMA via `tools/soma_to_vrma.py`) | Original work. Generated model output - NVIDIA Open Model License §2.4 disclaims ownership of outputs, so these are free to redistribute. Loop-clean (drift 0.000, verified `tools/vrma_to_pose.py --survey`). Replaced the old sine-generated `idle_calm`/`idle_alert` (subpar, removed). |
| `renderer/emotion_happy.vrma`<br>`renderer/emotion_sad.vrma`<br>`renderer/emotion_angry.vrma`<br>`renderer/emotion_thinking.vrma`<br>`renderer/emotion_surprised.vrma`<br>`renderer/emotion_afraid.vrma` | Kimodo-generated (same chain as idles) | Same as above - redistributable original one-shot emotion gestures. |
| `tools/*` | This project | - |
| `renderer/index.html` (core) | This project | - |

VRoid Studio output is owned by its creator: *"All Intellectual Property Rights
… shall belong to the Users who created such works."* `soul.vrm` carries correctly-
declared export permissions (`allowRedistribution: true`, `commercialUsage:
corporation`) - Z's own work, verified 2026-08-04.

## NOT shippable

All of it now lives under **`assets-local/`**, which is gitignored. Nothing in
the public build context (`docker/renderer/`) references it.

| Asset | Why |
|---|---|
| `assets-local/animations/` (112 BVH, 362 MB) | Mixamo-derived. Adobe permits use in your own projects royalty-free but prohibits *"any type of free distribution of character or animation raw files"*. The pack itself ships with **no LICENSE file at all**. |
| `assets-local/vrma/` (20 gesture clips) | All 20 came out of the SillyTavern pack, so they inherit its problem. **But 9 of them** (`greeting`, `greeting2`, `hello`, `model pose`, `motion_pose`, `peace sign`, `shoot`, `show full body`, `spin`) are named exactly like pixiv's official VRMA pack and are very likely copies of it rather than Mixamo conversions - see the note below. |
| `assets-local/motions-final/`, `vrma-all/`, `vrma-bvh/` | Converter output from the same source. |
| `assets-local/Standing.json`, `assets-local/poses/` (`AShape`, `DoublePeace`, `mood_*`) | From OWNverse tooling; provenance unestablished. |
| `mei.vrm`, `model.vrm` | Private avatar, not for release. |

Users fetch and convert the SillyTavern pack **locally**, which is within
Adobe's terms. Ship the converter (`tools/bvh_to_vrma.py`), never its output.

### pixiv's VRMA pack - usable, but NOT redistributable

pixiv's VRoid Project publishes a [free seven-clip VRMA
pack](https://vroid.booth.pm/items/5512385). Its terms permit commercial use
by individuals and companies with the credit *"Animation credits to pixiv
Inc.'s VRoid Project"* - but they also prohibit:

> Distributing these motions or their alterations without permission in a way
> that can be rigged or extracted.

A `.vrma` committed to a repository, or served over HTTP from a public
instance, is exactly that. **So this pack cannot ship, and cannot be hosted by
the public build either** - rendered output (video, a running local instance)
is fine; the raw file is not. Same shape as the Mixamo restriction.

Verified 2026-07-28 by all-pairs motion comparison (`tools/compare_vrma.py`):
each official clip's nearest match is its same-named local counterpart, 1:1
across all six shared names, at 2.5–10.7° - re-exports onto a modified rig
rather than copies. So **six of our gesture clips derive from this pack**
(`show full body`, `greeting`, `peace sign`, `shoot`, `spin`, `model pose`) and
inherit its terms. `greeting2`, `hello` and `motion_pose` match nothing in it
and remain unattributed.

The official download lives in `assets-local/vrma-pixiv-official/` for local
use. It is a better base than the retargeted copies - cleaner provenance, and
the credit line is a known quantity.

**Self-hosters who want these gestures:** they're a [free download from
BOOTH](https://vroid.booth.pm/items/5512385). Grab the seven `VRMA_*.vrma`,
drop them in `renderer/` (mapped to the manifest's friendly names - `VRMA_01`→
`show full body`, `02`→`greeting`, `03`→`peace sign`, `04`→`shoot`, `05`→`spin`,
`06`→`model pose`), and run with `?assetPack=full`. Keep the credit line
*"Animation credits to pixiv Inc.'s VRoid Project"* for commercial use, and note
the terms bar sexual/violent content. We can't ship them for you - that's the
redistribution line - but grabbing them yourself is exactly what the licence
allows.

## How the split is enforced

`BUILD_DEFAULTS.assetPack` in `renderer/index.html` selects which manifest the
renderer uses:

- **`clean`** (the default) - only the generated, redistributable originals.
  `VRMA_FILES` carries the six `emotion_*` gestures, `MOTION_FILES` is
  `['idle_speak','idle_attentive']`, and the base posture is `StandingBase.json`.
- **`full`** - everything, including any non-redistributable clips you add locally.

Override per-visit with `?assetPack=full`, or change the default in
`renderer/index.html`. Deleting the files alone is not enough: the manifests are
compiled into the renderer, so a build that references a file it cannot include
would 404 on every start - the manifest is switched, not just the files removed.

## Dependencies (all permissive)

three.js (MIT) · @pixiv/three-vrm (MIT) · livekit-client (Apache 2.0) ·
livekit-server (Apache 2.0) · aiohttp (Apache 2.0) · PyJWT (MIT)

## Checking a VRM's embedded licence

Every VRM carries machine-readable terms in `extensions.VRMC_vrm.meta`
(VRM 1.0) or `extensions.VRM.meta` (0.x). Read them before shipping *any*
model - the fields that matter are `allowRedistribution`, `modification`,
`commercialUsage`, `creditNotation` and `avatarPermission`.
