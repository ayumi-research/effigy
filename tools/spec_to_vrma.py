#!/usr/bin/env python3
"""Convert a text-to-vrma motion `spec` (Euler-degree keyframes) into a .vrma.

The spec format comes from github.com/Kirakun0328/text-to-vrma (MIT): an LLM
emits per-bone keyframes as XYZ Euler degrees relative to the VRM T-pose rest,
which is the same normalized humanoid space our renderer animates in - so the
only real work is Euler->quaternion and packing the glTF.

Generating a spec with a local model costs nothing and the output is ours:
neither the MIT-licensed tool nor an LLM's numeric output carries the Mixamo
redistribution problem that keeps the borrowed clip library out of the public
build. See ASSETS.md.

    ./spec_to_vrma.py spec.json -o renderer/motions/idle_breath.vrma
    ./spec_to_vrma.py specs/*.json --out-dir build/generated

Hips TRANSLATION is always dropped, with no opt-out. The renderer composes
procedural motion over the mixer and has no foot-IK, so a hips track that
slides the body sideways without articulating the legs just makes the feet
skate - the exact artefact the borrowed clips had to be curated to avoid.
Hips ROTATION is kept, and an identity hips track is added when a clip has
none (see make_idle_vrma.write_vrma for why that is mandatory).
"""
import argparse
import json
import math
import struct
import sys
from pathlib import Path

# Reuse the writer that already produces clips this renderer loads.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_idle_vrma import write_vrma  # noqa: E402


def euler_xyz_to_quat(dx, dy, dz):
    """Match three.js Euler order 'XYZ', which is what the spec assumes."""
    hx, hy, hz = (math.radians(d) * 0.5 for d in (dx, dy, dz))
    cx, sx = math.cos(hx), math.sin(hx)
    cy, sy = math.cos(hy), math.sin(hy)
    cz, sz = math.cos(hz), math.sin(hz)
    return (
        sx * cy * cz + cx * sy * sz,
        cx * sy * cz - sx * cy * sz,
        cx * cy * sz + sx * sy * cz,
        cx * cy * cz - sx * sy * sz,
    )


# Ported from text-to-vrma's llm.js. The tool never sends raw LLM output to a
# rig: it clamps every bone through this table and then applies geometric
# corrections. Skipping that step is what produced a wave with the arm swung
# near-vertical and the shoulder visibly breaking.
ANGLE_LIMITS = {
    "leftHand": 25, "rightHand": 25,
    "leftUpperArm": 75, "rightUpperArm": 75,
    "neck": 45, "head": 70,
    "spine": 45, "chest": 45, "upperChest": 45,
    "leftFoot": 60, "rightFoot": 60,
}
DEFAULT_ANGLE_LIMIT = 175

# Their applyWaveCorrection caps the upper arm here: past this the forearm
# starts to cross the head and the deltoid tears.
WAVE_UPPER_ARM_CAP = 52.0
ELBOW_BENT = 60.0


def clamp_spec(spec):
    """Clamp to joint limits and fix the arm-over-head combination in place."""
    tracks = spec.get("tracks") or {}
    notes = []

    for bone, keys in tracks.items():
        lim = ANGLE_LIMITS.get(bone, DEFAULT_ANGLE_LIMIT)
        for k in keys:
            for i in range(3):
                if abs(k["r"][i]) > lim:
                    notes.append(f"{bone}.{'XYZ'[i]} {k['r'][i]:g}->{lim if k['r'][i] > 0 else -lim:g}")
                    k["r"][i] = lim if k["r"][i] > 0 else -lim
        # The knee is a hinge: X only, forward bend only.
        if bone.endswith("LowerLeg"):
            for k in keys:
                k["r"][0] = min(130.0, max(0.0, k["r"][0]))
                k["r"][1] = k["r"][2] = 0.0
        # A twisted forearm flies backwards; the prompt says keep X at zero.
        if bone.endswith("LowerArm"):
            for k in keys:
                k["r"][0] = 0.0

    # "Upper arm above 60 combined with an elbow past 60 puts the forearm over
    # the head" - cap the upper arm rather than straightening the elbow, so the
    # wave keeps its shape and only loses its excessive height.
    for side in ("left", "right"):
        ua, la = tracks.get(f"{side}UpperArm"), tracks.get(f"{side}LowerArm")
        if not (ua and la):
            continue
        for k in ua:
            near = min(la, key=lambda x: abs(x["t"] - k["t"]))
            if abs(near["t"] - k["t"]) < 0.25 and abs(near["r"][2]) > ELBOW_BENT:
                if abs(k["r"][2]) > WAVE_UPPER_ARM_CAP:
                    was = k["r"][2]
                    k["r"][2] = WAVE_UPPER_ARM_CAP if was > 0 else -WAVE_UPPER_ARM_CAP
                    notes.append(f"{side}UpperArm.Z {was:g}->{k['r'][2]:g} (elbow {near['r'][2]:g})")
    return notes


def sample(keys, t):
    """Linear interpolation in Euler space - the spec's own stated convention."""
    s = sorted(keys, key=lambda k: k["t"])
    if t <= s[0]["t"]:
        return s[0]["r"]
    for a, b in zip(s, s[1:]):
        if t <= b["t"]:
            span = b["t"] - a["t"]
            f = 0.0 if span <= 0 else (t - a["t"]) / span
            return [a["r"][i] + (b["r"][i] - a["r"][i]) * f for i in range(3)]
    return s[-1]["r"]


def convert(spec, fps, drop_static=True):
    dur = float(spec["duration"])
    tracks = {b: k for b, k in (spec.get("tracks") or {}).items() if k}

    if drop_static:
        # The LLM pads its output with bones it declares but never moves (60-75%
        # of tracks on idle clips). Such a track says "stay at rest", which the
        # rest pose already says - but it costs file size and, worse, claims the
        # bone in the mixer so procedural layers can no longer touch it.
        #
        # Only drop a track that is static AND sits at identity. A track held
        # constant at a NON-identity angle is load-bearing: leftUpperArm pinned
        # at Z=-70 is what keeps the arms down, and dropping it leaves the
        # character in a T-pose.
        live, dropped = {}, []
        for b, keys in tracks.items():
            travel = max(
                max(k["r"][i] for k in keys) - min(k["r"][i] for k in keys)
                for i in range(3)
            )
            at_rest = all(abs(c) < 0.5 for k in keys for c in k["r"])
            if travel >= 0.5 or not at_rest:
                live[b] = keys
            else:
                dropped.append(b)
        tracks, dropped = live, sorted(dropped)
    else:
        dropped = []

    n = int(round(dur * fps))
    times = [i / fps for i in range(n + 1)]
    out = {}
    for bone, keys in tracks.items():
        seq = [euler_xyz_to_quat(*sample(keys, t)) for t in times]
        if spec.get("loop"):
            seq[-1] = seq[0]   # guarantee exact closure
        out[bone] = seq
    return times, out, dropped


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("specs", nargs="+")
    ap.add_argument("-o", "--out")
    ap.add_argument("--out-dir")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--keep-static", action="store_true",
                    help="keep tracks the spec declares but never moves")
    a = ap.parse_args()

    if a.out and len(a.specs) > 1:
        ap.error("-o takes a single spec; use --out-dir for several")

    for path in a.specs:
        spec = json.loads(Path(path).read_text())
        name = spec.get("name") or Path(path).stem
        for note in clamp_spec(spec):
            print(f"  clamped {note}")
        times, tracks, dropped = convert(spec, a.fps, not a.keep_static)
        if not tracks:
            print(f"✗ {path}: every track is static - nothing to write")
            continue

        dest = Path(a.out) if a.out else Path(a.out_dir or ".") / f"{Path(path).stem}.vrma"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(write_vrma(times, tracks, name))

        drift = sum(abs(x - y) for b in tracks
                    for x, y in zip(tracks[b][0], tracks[b][-1]))
        flag = "loop-clean" if drift < 1e-6 else f"drift={drift:.4f}"
        print(f"✓ {dest}  {times[-1]:.1f}s  {len(times)} keys  "
              f"{len(tracks)} bones  {flag}"
              + (f"  (dropped {len(dropped)} static: {', '.join(dropped)})" if dropped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
