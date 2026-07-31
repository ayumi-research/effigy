#!/usr/bin/env python3
"""Generate ORIGINAL idle animations and poses — no third-party motion data.

Why this exists: the SillyTavern asset pack's animations are Mixamo-derived,
and Adobe prohibits "any type of free distribution of character or animation
raw files". So none of those clips (or anything converted from them) can ship
in a public repo. Everything this tool emits is synthesised from sine functions
and a mathematically-defined A-pose, so it is ours to license freely.

    ./make_idle_vrma.py pose      -o renderer/StandingBase.json
    ./make_idle_vrma.py idle      -o renderer/motions/idle_calm.vrma
    ./make_idle_vrma.py idle --flavour alert -o renderer/motions/idle_alert.vrma
    ./make_idle_vrma.py all       --out-dir build/original

LOOPING: every component completes an INTEGER number of cycles across the clip,
so the last frame equals the first by construction — no blending, no drift.
That's the one thing the borrowed clips mostly failed at (only greeting2 of 20
looped cleanly).

COORDINATE SPACE: output is VRM 1.0 normalized humanoid space, matching what
three-vrm writes to getNormalizedBoneNode().quaternion. Poses are emitted with
"vrmVersion": "1" so the renderer does NOT apply the 0.x X/Z flip.

The A-pose convention (arms rotate about Z, negative left / positive right) was
read off the existing reference poses — it's a property of the VRM rig, not
authored content.
"""
import argparse
import json
import math
import struct
import sys
from pathlib import Path

TAU = math.pi * 2


# ── quaternion helpers ───────────────────────────────────────────────────

def axis_quat(axis, rad):
    h = rad * 0.5
    s, c = math.sin(h), math.cos(h)
    return {"x": (s, 0, 0, c), "y": (0, s, 0, c), "z": (0, 0, s, c)}[axis]


def qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def compose(*quats):
    out = (0.0, 0.0, 0.0, 1.0)
    for q in quats:
        out = qmul(out, q)
    return out


def deg(d):
    return math.radians(d)


# ── the base standing pose ───────────────────────────────────────────────
# Identity is a T-pose in VRM normalized space. Arms come down by rotating
# about Z (negative left, positive right). A deliberate left/right asymmetry
# keeps it from reading as a mannequin — perfectly mirrored stances look dead.

def base_pose():
    return {
        "leftUpperArm":  compose(axis_quat("z", deg(-58.0)), axis_quat("x", deg(3.0))),
        "rightUpperArm": compose(axis_quat("z", deg(+54.0)), axis_quat("x", deg(2.0))),
        "leftLowerArm":  compose(axis_quat("z", deg(-12.0)), axis_quat("y", deg(-6.0))),
        "rightLowerArm": compose(axis_quat("z", deg(+9.0)),  axis_quat("y", deg(+5.0))),
        "leftShoulder":  axis_quat("z", deg(-4.0)),
        "rightShoulder": axis_quat("z", deg(+3.0)),
        "leftHand":      axis_quat("z", deg(-3.0)),
        "rightHand":     axis_quat("z", deg(+3.0)),
        # A touch of contrapposto: weight on one leg, torso counter-rotating.
        "hips":          compose(axis_quat("z", deg(1.4)), axis_quat("y", deg(-2.0))),
        "spine":         compose(axis_quat("z", deg(-0.8)), axis_quat("y", deg(1.2))),
        "chest":         axis_quat("z", deg(-0.4)),
        "neck":          compose(axis_quat("z", deg(0.5)), axis_quat("y", deg(0.8))),
        "head":          compose(axis_quat("z", deg(-0.3)), axis_quat("y", deg(-1.4))),
        "leftUpperLeg":  axis_quat("z", deg(-1.2)),
        "rightUpperLeg": axis_quat("z", deg(1.6)),
        "leftFoot":      axis_quat("y", deg(-4.0)),
        "rightFoot":     axis_quat("y", deg(6.0)),
    }


# ── idle motion ──────────────────────────────────────────────────────────
# Each entry: bone -> list of (axis, amplitude_deg, cycles_over_clip, phase).
# `cycles` MUST be an integer for the clip to loop seamlessly.

FLAVOURS = {
    "calm": {
        "chest":         [("x", 1.10, 2, 0.00)],   # breathing, ~2 breaths/clip
        "spine":         [("x", 0.45, 2, 0.10)],
        "upperChest":    [("x", 0.55, 2, 0.05)],
        "neck":          [("x", 0.40, 2, 0.30), ("z", 0.55, 1, 0.00)],
        "head":          [("y", 1.30, 1, 0.20), ("z", 0.60, 1, 0.55)],
        "hips":          [("z", 0.70, 1, 0.00), ("y", 0.50, 1, 0.25)],
        "leftUpperArm":  [("x", 0.90, 2, 0.00), ("z", 0.50, 1, 0.10)],
        "rightUpperArm": [("x", 0.90, 2, 0.50), ("z", 0.50, 1, 0.60)],
        "leftLowerArm":  [("x", 0.60, 2, 0.15)],
        "rightLowerArm": [("x", 0.60, 2, 0.65)],
        "leftShoulder":  [("z", 0.45, 2, 0.00)],
        "rightShoulder": [("z", 0.45, 2, 0.50)],
    },
    "alert": {
        "chest":         [("x", 1.50, 3, 0.00)],
        "spine":         [("x", 0.60, 3, 0.10)],
        "upperChest":    [("x", 0.70, 3, 0.05)],
        "neck":          [("x", 0.70, 2, 0.30), ("z", 0.90, 2, 0.00)],
        "head":          [("y", 2.40, 2, 0.20), ("z", 1.00, 1, 0.55)],
        "hips":          [("z", 1.10, 1, 0.00), ("y", 0.80, 1, 0.25)],
        "leftUpperArm":  [("x", 1.40, 3, 0.00), ("z", 0.80, 1, 0.10)],
        "rightUpperArm": [("x", 1.40, 3, 0.50), ("z", 0.80, 1, 0.60)],
        "leftLowerArm":  [("x", 0.90, 3, 0.15)],
        "rightLowerArm": [("x", 0.90, 3, 0.65)],
        "leftShoulder":  [("z", 0.70, 3, 0.00)],
        "rightShoulder": [("z", 0.70, 3, 0.50)],
    },
}


def build_frames(flavour, duration, fps):
    motion = FLAVOURS[flavour]
    base = base_pose()
    bones = sorted(set(base) | set(motion))
    n = int(round(duration * fps))
    tracks = {b: [] for b in bones}

    for i in range(n):
        u = i / n                      # 0..1 across the clip, exclusive of 1
        for bone in bones:
            q = base.get(bone, (0.0, 0.0, 0.0, 1.0))
            for axis, amp, cycles, phase in motion.get(bone, []):
                a = math.sin((u * cycles + phase) * TAU) * deg(amp)
                q = qmul(q, axis_quat(axis, a))
            tracks[bone].append(q)

    # Close the loop explicitly: repeat frame 0 as the final keyframe so the
    # clip's duration covers the full cycle and start == end exactly.
    for bone in bones:
        tracks[bone].append(tracks[bone][0])
    times = [i / fps for i in range(n + 1)]
    return times, tracks


# ── glTF / VRMA writer ───────────────────────────────────────────────────

def write_vrma(times, tracks, name):
    # three-vrm's VRMAnimationLoaderPlugin dereferences the hips node without
    # checking for it — it decomposes that node's world matrix to derive
    # restHipsPosition. A clip whose humanBones map omits `hips` therefore
    # throws "Cannot read properties of undefined (reading 'decompose')" and
    # never loads at all, so the motion silently does nothing. hips is a
    # required bone in the VRM humanoid spec anyway, so emit an identity track
    # when the animation itself doesn't move it.
    if "hips" not in tracks:
        tracks = dict(tracks)
        tracks["hips"] = [(0.0, 0.0, 0.0, 1.0)] * len(times)

    blob = bytearray()
    views, accessors = [], []

    def acc(payload, count, atype, minmax=None):
        off = len(blob)
        blob.extend(payload)
        blob.extend(b"\x00" * ((4 - len(blob) % 4) % 4))
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(payload)})
        a = {"bufferView": len(views) - 1, "componentType": 5126,
             "count": count, "type": atype}
        if minmax:
            a["min"], a["max"] = minmax
        accessors.append(a)
        return len(accessors) - 1

    t_acc = acc(struct.pack(f"<{len(times)}f", *times), len(times), "SCALAR",
                ([times[0]], [times[-1]]))

    nodes, channels, samplers, human_bones = [], [], [], {}
    for bone, seq in tracks.items():
        idx = len(nodes)
        nodes.append({"name": bone})
        human_bones[bone] = {"node": idx}
        flat = [c for q in seq for c in q]
        r_acc = acc(struct.pack(f"<{len(flat)}f", *flat), len(seq), "VEC4")
        samplers.append({"input": t_acc, "output": r_acc, "interpolation": "LINEAR"})
        channels.append({"sampler": len(samplers) - 1,
                         "target": {"node": idx, "path": "rotation"}})

    gltf = {
        "asset": {"version": "2.0", "generator": "make_idle_vrma.py (original work)"},
        "extensionsUsed": ["VRMC_vrm_animation"],
        "extensions": {"VRMC_vrm_animation": {
            "specVersion": "1.0", "humanoid": {"humanBones": human_bones}}},
        "nodes": nodes,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "scene": 0,
        "animations": [{"name": name, "channels": channels, "samplers": samplers}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": views,
        "accessors": accessors,
    }

    # JSON chunk pads with SPACES, BIN with zeros — see bvh_to_vrma.py.
    j = json.dumps(gltf, separators=(",", ":")).encode()
    j += b"\x20" * ((4 - len(j) % 4) % 4)
    b = bytes(blob)
    b += b"\x00" * ((4 - len(b) % 4) % 4)

    out = bytearray()
    out.extend(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(j) + 8 + len(b)))
    out.extend(struct.pack("<II", len(j), 0x4E4F534A)); out.extend(j)
    out.extend(struct.pack("<II", len(b), 0x004E4942)); out.extend(b)
    return bytes(out)


def write_pose(path, name="Standing (original)"):
    data = {b: {"rotation": [round(v, 6) for v in q]} for b, q in sorted(base_pose().items())}
    pose = {
        "name": name,
        "code": "generated:make_idle_vrma.py",
        "vrmVersion": "1",
        "space": "vrm-normalized",
        "license": "original work — synthesised, no third-party motion data",
        "data": data,
    }
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(pose, indent=1))
    print(f"✓ {path}  ({len(data)} bones)")


def write_idle(path, flavour, duration, fps):
    times, tracks = build_frames(flavour, duration, fps)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(write_vrma(times, tracks, Path(path).stem))
    drift = sum(abs(a - b) for bone in tracks
                for a, b in zip(tracks[bone][0], tracks[bone][-1]))
    print(f"✓ {path}  {duration:.1f}s  {len(times)} keys  "
          f"{len(tracks)} bones  loop drift={drift:.6f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["pose", "idle", "all"])
    ap.add_argument("-o", "--out")
    ap.add_argument("--out-dir", dest="out_dir")
    ap.add_argument("--flavour", default="calm", choices=sorted(FLAVOURS))
    ap.add_argument("--duration", type=float, default=8.0)
    ap.add_argument("--fps", type=int, default=30)
    a = ap.parse_args()

    if a.what == "pose":
        write_pose(a.out or "StandingBase.json")
    elif a.what == "idle":
        write_idle(a.out or f"idle_{a.flavour}.vrma", a.flavour, a.duration, a.fps)
    else:
        d = Path(a.out_dir or "build/original")
        write_pose(d / "StandingBase.json")
        write_idle(d / "idle_calm.vrma", "calm", 8.0, a.fps)
        write_idle(d / "idle_alert.vrma", "alert", 6.0, a.fps)
    return 0


if __name__ == "__main__":
    sys.exit(main())
