#!/usr/bin/env python3
"""Extract a single frame from a .vrma clip as a static pose JSON.

A .vrma is glTF-binary carrying a `VRMC_vrm_animation` extension: humanoid
bone rotations sampled over time, in VRM *normalized* humanoid space - the
same space as `vrm.humanoid.getNormalizedBoneNode(name).quaternion` in
three-vrm. So a single frame lifted out of a clip is directly usable as a
static pose, which is a cheap way to build an idle-posture library without
authoring anything by hand.

    ./vrma_to_pose.py Relax.vrma --time 2.0 --name "Relax hold" -o poses/RelaxHold.json
    ./vrma_to_pose.py --survey vrma/          # list clips, durations, loopability

⚠ COORDINATE SPACE - the rule, and why.

VRM 0.x models face -Z; VRM 1.0 models face +Z. Converting a rotation between
the conventions negates X and Z. three-vrm-animation does exactly this when it
maps a VRMA onto a model, in createVRMAnimationClip():

    values.map((v, i) => metaVersion === "0" && i % 2 === 0 ? -v : v)

(even indices of a quaternion stream are x and z). It fires only when the
TARGET model is VRM 0.x. The repo model here (`soul.vrm`) is VRM 1.0, so
VRM 1.0, so no negation happens during VRMA playback - meaning frames lifted
out of a clip are already in the model's space and must NOT be flipped.

The hand-authored poses (Standing/AShape/DoublePeace) declare "vrmVersion":
"0", so the renderer negates X and Z for them. Files written by this tool
declare "vrmVersion": "1" and carry

    "space": "vrm-normalized"

as an explicit belt-and-braces marker. The renderer keys on vrmVersion and
treats `space` as an override.

⚠ If you ever point this at a VRM 0.x model, the extracted frames WILL need
the flip - the rule depends on the target model, not on the clip.
"""
import argparse
import array
import json
import os
import struct
import sys
from pathlib import Path

COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def parse_glb(path):
    """Return (gltf_json, binary_chunk) from a .glb / .vrma file."""
    with open(path, "rb") as f:
        magic, _version, _length = struct.unpack("<4sII", f.read(12))
        if magic != b"glTF":
            raise ValueError(f"{path}: not a glTF binary (magic={magic!r})")
        json_len, _json_type = struct.unpack("<II", f.read(8))
        gltf = json.loads(f.read(json_len).decode("utf-8"))
        f.read((4 - json_len % 4) % 4)  # chunk padding
        bin_len, _bin_type = struct.unpack("<II", f.read(8))
        return gltf, f.read(bin_len)


def read_accessor(gltf, buf, index):
    """Read a float accessor as a flat list. Enough for animation data."""
    acc = gltf["accessors"][index]
    if acc.get("componentType") != 5126:  # FLOAT
        raise ValueError(f"accessor {index}: expected float, got {acc.get('componentType')}")
    view = gltf["bufferViews"][acc["bufferView"]]
    offset = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    count = acc["count"] * COMPONENTS[acc["type"]]
    out = array.array("f")
    out.frombytes(buf[offset:offset + count * 4])
    return list(out), acc["count"]


def bone_rotation_tracks(gltf, buf):
    """{boneName: (times, [quat, ...])} for every animated humanoid rotation."""
    ext = gltf.get("extensions", {}).get("VRMC_vrm_animation", {})
    human_bones = ext.get("humanoid", {}).get("humanBones", {})
    if not human_bones:
        raise ValueError("no VRMC_vrm_animation.humanoid.humanBones - not a VRMA?")
    node_to_bone = {spec["node"]: name for name, spec in human_bones.items()}

    anim = gltf["animations"][0]
    tracks = {}
    for channel in anim["channels"]:
        target = channel["target"]
        if target.get("path") != "rotation":
            continue  # translation (hips root motion) has no slot in the pose schema
        bone = node_to_bone.get(target.get("node"))
        if not bone:
            continue
        sampler = anim["samplers"][channel["sampler"]]
        times, _ = read_accessor(gltf, buf, sampler["input"])
        flat, count = read_accessor(gltf, buf, sampler["output"])
        quats = [flat[i * 4:(i + 1) * 4] for i in range(count)]
        tracks[bone] = (times, quats)
    return tracks


def sample_at(times, quats, t):
    """Nearest-keyframe sample. Poses are held, so slerp precision is overkill."""
    if not times:
        return None
    best = min(range(len(times)), key=lambda i: abs(times[i] - t))
    return quats[best]


def clip_duration(tracks):
    return max((times[-1] for times, _ in tracks.values() if times), default=0.0)


def survey(directory):
    rows = []
    for path in sorted(Path(directory).glob("*.vrma")):
        try:
            gltf, buf = parse_glb(path)
            tracks = bone_rotation_tracks(gltf, buf)
        except Exception as exc:
            rows.append((path.stem, None, None, None, f"ERROR: {exc}"))
            continue
        dur = clip_duration(tracks)
        keys = max((len(t) for t, _ in tracks.values()), default=0)
        # Loopability: how far the first frame is from the last, summed over bones.
        drift = 0.0
        for _times, quats in tracks.values():
            drift += sum(abs(a - b) for a, b in zip(quats[0], quats[-1]))
        rows.append((path.stem, dur, keys, len(tracks), drift))

    print(f"{'clip':<18} {'dur':>6} {'keys':>5} {'bones':>6} {'drift':>7}  verdict")
    print("-" * 68)
    for name, dur, keys, bones, drift in rows:
        if dur is None:
            print(f"{name:<18} {drift}")
            continue
        verdict = "loop-clean" if drift < 0.5 else ("near-loop" if drift < 2.0 else "one-shot")
        print(f"{name:<18} {dur:6.2f} {keys:5} {bones:6} {drift:7.3f}  {verdict}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("vrma", nargs="?", help="source .vrma file")
    ap.add_argument("--time", "-t", type=float, default=None,
                    help="timestamp to sample (default: midpoint, usually the most settled frame)")
    ap.add_argument("--name", "-n", help="pose name written into the JSON")
    ap.add_argument("--out", "-o", help="output path (default: stdout)")
    ap.add_argument("--survey", metavar="DIR", help="survey a directory of .vrma files and exit")
    args = ap.parse_args()

    if args.survey:
        survey(args.survey)
        return 0
    if not args.vrma:
        ap.error("need a .vrma file (or --survey DIR)")

    gltf, buf = parse_glb(args.vrma)
    tracks = bone_rotation_tracks(gltf, buf)
    duration = clip_duration(tracks)
    t = args.time if args.time is not None else duration / 2.0

    data = {}
    for bone, (times, quats) in sorted(tracks.items()):
        q = sample_at(times, quats, t)
        if q:
            data[bone] = {"rotation": [round(v, 6) for v in q]}

    pose = {
        "name": args.name or Path(args.vrma).stem,
        "code": f"vrma:{Path(args.vrma).name}@{t:.2f}s",
        "vrmVersion": "1",
        # Tells the renderer these are already in its own space - do NOT flip.
        "space": "vrm-normalized",
        "data": data,
    }

    text = json.dumps(pose, indent=1)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text)
        print(f"✓ {args.out}  ({len(data)} bones, sampled {t:.2f}s of {duration:.2f}s)")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
