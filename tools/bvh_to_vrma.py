#!/usr/bin/env python3
"""Convert a VRM-rigged .bvh clip into a .vrma (VRM Animation) file.

Why: `~/effigy/docker/renderer/animations/VRM-Assets-Pack-For-Silly-Tavern-main/`
ships 112 BVH animations already retargeted to a VRM rig — their BVH joints are
literally the VRM humanoid bone names (hips, spine, chest, upperChest, neck,
head, leftUpperArm, ...). They cover the GoEmotions taxonomy (joy, anger,
curiosity, ...) with 2-3 variants each, and unlike the shipped .vrma files they
LOOP cleanly. The renderer already knows how to play .vrma, so converting is
the cheapest way to unlock all of them.

    ./bvh_to_vrma.py animation/neutral_idle.bvh -o vrma/neutral_idle.vrma
    ./bvh_to_vrma.py --batch animation/ --out vrma/ --only joy,anger,curiosity
    ./bvh_to_vrma.py --verify action_greeting.bvh greeting.vrma

ROTATION ORDER — resolved, do not re-litigate.
BVH declares per-joint channel order (here "Yrotation Xrotation Zrotation").
The default "as-listed" mode matches three.js BVHLoader exactly, which is the
convention that matters because three.js is what plays the result. From
examples/jsm/loaders/BVHLoader.js, readFrameData():

    case 'Yrotation':
        quat.setFromAxisAngle( vy, deg * Math.PI / 180 );
        keyframe.rotation.multiply( quat );      // compose in channel order

i.e. q = c0 * c1 * c2 over the channels as declared — "as-listed".

`--verify` compares a conversion against a known-good .vrma, but note there is
NO valid pair in this asset pack: the shipped .vrma files come from the
nitral-fork set, not from these BVH clips (action_greeting.bvh is 164 frames /
5.47s while greeting.vrma is 437 frames / 7.27s — different motions). Matching
durations elsewhere are coincidences. Keep --verify for when a real pair
exists; don't read meaning into it here.

Output space: rotations are written as-is into VRMC_vrm_animation. three-vrm
only negates X/Z when the TARGET model is VRM 0.x; our models are 1.0, so no
conversion is applied here. See references/vrm-formats-and-posture-system.
"""
import argparse
import base64
import json
import math
import re
import struct
import sys
from pathlib import Path

# ── BVH parsing ──────────────────────────────────────────────────────────


class Joint:
    __slots__ = ("name", "offset", "channels", "children", "parent", "index")

    def __init__(self, name, parent=None):
        self.name = name
        self.offset = (0.0, 0.0, 0.0)
        self.channels = []
        self.children = []
        self.parent = parent
        self.index = -1


def parse_bvh(path):
    """Return (root_joint, joints_in_order, frame_time, frames[list[list[float]]])."""
    text = Path(path).read_text(errors="ignore")
    head, _, motion = text.partition("MOTION")
    if not motion:
        raise ValueError(f"{path}: no MOTION section")

    tokens = head.replace("{", " { ").replace("}", " } ").split()
    joints, stack, i = [], [], 0
    root = None

    while i < len(tokens):
        tok = tokens[i]
        if tok in ("ROOT", "JOINT"):
            j = Joint(tokens[i + 1], stack[-1] if stack else None)
            j.index = len(joints)
            joints.append(j)
            if j.parent:
                j.parent.children.append(j)
            else:
                root = j
            stack.append(j)
            i += 2
        elif tok == "End":           # End Site — no channels, ignore
            depth = 0
            while i < len(tokens):
                if tokens[i] == "{":
                    depth += 1
                elif tokens[i] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
            i += 1
        elif tok == "OFFSET":
            stack[-1].offset = tuple(float(x) for x in tokens[i + 1:i + 4])
            i += 4
        elif tok == "CHANNELS":
            n = int(tokens[i + 1])
            stack[-1].channels = tokens[i + 2:i + 2 + n]
            i += 2 + n
        elif tok == "}":
            stack.pop()
            i += 1
        else:
            i += 1

    lines = [l for l in motion.splitlines() if l.strip()]
    frame_count = frame_time = None
    data_start = 0
    for k, line in enumerate(lines):
        m = re.match(r"\s*Frames:\s*(\d+)", line)
        if m:
            frame_count = int(m.group(1))
        m = re.match(r"\s*Frame Time:\s*([\d.eE+-]+)", line)
        if m:
            frame_time = float(m.group(1))
            data_start = k + 1
            break
    if frame_time is None:
        raise ValueError(f"{path}: no Frame Time")

    frames = [[float(x) for x in l.split()] for l in lines[data_start:]]
    if frame_count and len(frames) != frame_count:
        print(f"  ⚠ {Path(path).name}: header says {frame_count} frames, found {len(frames)}",
              file=sys.stderr)
    return root, joints, frame_time, frames


# ── Euler -> quaternion ──────────────────────────────────────────────────

def _axis_quat(axis, deg):
    r = math.radians(deg) * 0.5
    s, c = math.sin(r), math.cos(r)
    return {
        "X": (s, 0.0, 0.0, c),
        "Y": (0.0, s, 0.0, c),
        "Z": (0.0, 0.0, s, c),
    }[axis]


def _qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def euler_channels_to_quat(channel_names, values, order_mode):
    """Compose per-channel axis rotations into one quaternion.

    order_mode:
      "as-listed"  q = c0 * c1 * c2   (channel order, left-to-right)
      "reversed"   q = c2 * c1 * c0
    """
    rots = [(name[0].upper(), val)
            for name, val in zip(channel_names, values)
            if name.lower().endswith("rotation")]
    if order_mode == "reversed":
        rots = list(reversed(rots))
    q = (0.0, 0.0, 0.0, 1.0)
    for axis, deg in rots:
        q = _qmul(q, _axis_quat(axis, deg))
    return q


# ── glTF / VRMA emission ─────────────────────────────────────────────────

def _pad4(b, fill=b"\x00"):
    """Pad a chunk to a 4-byte boundary.

    glTF requires the JSON chunk to be padded with trailing SPACES (0x20) and
    the BIN chunk with zeros. Padding JSON with nulls instead produces a file
    whose declared chunk length includes bytes json.loads() chokes on
    ("Extra data: line 1 column ..."), and it only bites when the JSON length
    isn't already 4-aligned — so most files load and a few mysteriously don't.
    """
    return b + fill * ((4 - len(b) % 4) % 4)


def build_vrma(joints, frame_time, frames, order_mode, name="clip"):
    """Assemble a .vrma (glTF binary + VRMC_vrm_animation) as bytes."""
    n_frames = len(frames)
    times = [i * frame_time for i in range(n_frames)]

    # Slice each frame's flat channel list per joint, in declaration order.
    cursor, layout = 0, []
    for j in joints:
        layout.append((j, cursor, len(j.channels)))
        cursor += len(j.channels)

    tracks = {}   # joint -> [quat per frame]
    for j, start, count in layout:
        if not any(c.lower().endswith("rotation") for c in j.channels):
            continue
        seq = []
        for fr in frames:
            vals = fr[start:start + count]
            seq.append(euler_channels_to_quat(j.channels, vals, order_mode))
        tracks[j] = seq

    # ── binary chunk: times, then each joint's quaternion stream ──
    blob = bytearray()
    views, accessors = [], []

    def add_accessor(payload, count, atype, comp_type, minmax=None):
        offset = len(blob)
        blob.extend(payload)
        blob.extend(b"\x00" * ((4 - len(blob) % 4) % 4))
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(payload)})
        acc = {"bufferView": len(views) - 1, "componentType": comp_type,
               "count": count, "type": atype}
        if minmax:
            acc["min"], acc["max"] = minmax
        accessors.append(acc)
        return len(accessors) - 1

    time_acc = add_accessor(
        struct.pack(f"<{n_frames}f", *times), n_frames, "SCALAR", 5126,
        minmax=([times[0]], [times[-1]]),   # REQUIRED by spec; the shipped
                                            # pack omits these on 9 clips,
                                            # which makes readers report 0.00s
    )

    nodes, channels, samplers, human_bones = [], [], [], {}
    for j, seq in tracks.items():
        node_idx = len(nodes)
        nodes.append({"name": j.name, "translation": list(j.offset)})
        human_bones[j.name] = {"node": node_idx}

        flat = [c for q in seq for c in q]
        rot_acc = add_accessor(struct.pack(f"<{len(flat)}f", *flat),
                               n_frames, "VEC4", 5126)
        samplers.append({"input": time_acc, "output": rot_acc, "interpolation": "LINEAR"})
        channels.append({"sampler": len(samplers) - 1,
                         "target": {"node": node_idx, "path": "rotation"}})

    gltf = {
        "asset": {"version": "2.0", "generator": "bvh_to_vrma.py"},
        "extensionsUsed": ["VRMC_vrm_animation"],
        "extensions": {
            "VRMC_vrm_animation": {
                "specVersion": "1.0",
                "humanoid": {"humanBones": human_bones},
            }
        },
        "nodes": nodes,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "scene": 0,
        "animations": [{"name": name, "channels": channels, "samplers": samplers}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": views,
        "accessors": accessors,
    }

    json_chunk = _pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b"\x20")
    bin_chunk = _pad4(bytes(blob), b"\x00")
    total = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    out = bytearray()
    out.extend(struct.pack("<4sII", b"glTF", 2, total))
    out.extend(struct.pack("<II", len(json_chunk), 0x4E4F534A))  # JSON
    out.extend(json_chunk)
    out.extend(struct.pack("<II", len(bin_chunk), 0x004E4942))   # BIN
    out.extend(bin_chunk)
    return bytes(out)


# ── verification against a known-good .vrma ──────────────────────────────

def read_vrma_tracks(path):
    import array
    with open(path, "rb") as f:
        f.read(12)
        jl, _ = struct.unpack("<II", f.read(8))
        gltf = json.loads(f.read(jl).decode("utf-8"))
        f.read((4 - jl % 4) % 4)
        bl, _ = struct.unpack("<II", f.read(8))
        buf = f.read(bl)

    def acc(i):
        a = gltf["accessors"][i]
        v = gltf["bufferViews"][a["bufferView"]]
        off = v.get("byteOffset", 0) + a.get("byteOffset", 0)
        comp = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[a["type"]]
        arr = array.array("f")
        arr.frombytes(buf[off:off + a["count"] * comp * 4])
        return list(arr), a["count"], comp

    hb = gltf["extensions"]["VRMC_vrm_animation"]["humanoid"]["humanBones"]
    node2bone = {s["node"]: b for b, s in hb.items()}
    anim = gltf["animations"][0]
    out = {}
    for ch in anim["channels"]:
        if ch["target"].get("path") != "rotation":
            continue
        bone = node2bone.get(ch["target"]["node"])
        if not bone:
            continue
        flat, count, comp = acc(anim["samplers"][ch["sampler"]]["output"])
        out[bone] = [flat[i * 4:(i + 1) * 4] for i in range(count)]
    return out


def quat_angle(a, b):
    d = abs(sum(x * y for x, y in zip(a, b)))
    return math.degrees(2 * math.acos(max(-1.0, min(1.0, d))))


def verify(bvh_path, ref_vrma, orders=("as-listed", "reversed")):
    """Convert with each rotation order and report which matches the reference."""
    _root, joints, ft, frames = parse_bvh(bvh_path)
    ref = read_vrma_tracks(ref_vrma)
    print(f"reference {Path(ref_vrma).name}: {len(ref)} bones, "
          f"{len(next(iter(ref.values())))} frames")
    print(f"source    {Path(bvh_path).name}: {len(joints)} joints, {len(frames)} frames\n")

    for order in orders:
        data = build_vrma(joints, ft, frames, order, name="probe")
        tmp = Path("/tmp/_bvh_probe.vrma")
        tmp.write_bytes(data)
        mine = read_vrma_tracks(tmp)
        shared = sorted(set(mine) & set(ref))
        if not shared:
            print(f"{order:<10} no shared bones")
            continue
        n = min(len(next(iter(mine.values()))), len(next(iter(ref.values()))))
        step = max(1, n // 40)
        diffs = []
        for bone in shared:
            for i in range(0, n, step):
                diffs.append(quat_angle(mine[bone][i], ref[bone][i]))
        diffs.sort()
        print(f"{order:<10} bones={len(shared):<3} "
              f"median={diffs[len(diffs)//2]:6.2f}°  mean={sum(diffs)/len(diffs):6.2f}°  "
              f"p90={diffs[int(len(diffs)*0.9)]:6.2f}°")
    print("\nLowest error wins. Sub-degree means the convention is confirmed.")


# ── CLI ──────────────────────────────────────────────────────────────────

def convert_one(src, dst, order):
    _root, joints, ft, frames = parse_bvh(src)
    data = build_vrma(joints, ft, frames, order, name=Path(src).stem)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    Path(dst).write_bytes(data)
    dur = len(frames) * ft
    print(f"✓ {Path(dst).name:<28} {dur:5.2f}s  {len(frames):>4} frames  {len(joints)} joints")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bvh", nargs="?")
    ap.add_argument("-o", "--out")
    ap.add_argument("--order", default="as-listed", choices=["as-listed", "reversed"])
    ap.add_argument("--batch", metavar="DIR", help="convert every .bvh in DIR")
    ap.add_argument("--out-dir", "--out_dir", dest="out_dir", metavar="DIR")
    ap.add_argument("--only", help="comma-separated stems to include when batching")
    ap.add_argument("--verify", nargs=2, metavar=("BVH", "REF_VRMA"),
                    help="convert BVH and compare against a known-good .vrma")
    args = ap.parse_args()

    if args.verify:
        verify(args.verify[0], args.verify[1])
        return 0

    if args.batch:
        if not args.out_dir:
            ap.error("--batch needs --out-dir")
        only = set(args.only.split(",")) if args.only else None
        srcs = sorted(Path(args.batch).glob("*.bvh"))
        if only:
            srcs = [p for p in srcs if p.stem in only]
        if not srcs:
            print("no matching .bvh files", file=sys.stderr)
            return 1
        for p in srcs:
            try:
                convert_one(p, Path(args.out_dir) / f"{p.stem}.vrma", args.order)
            except Exception as exc:
                print(f"✗ {p.name}: {exc}", file=sys.stderr)
        return 0

    if not args.bvh:
        ap.error("need a .bvh (or --batch DIR, or --verify)")
    convert_one(args.bvh, args.out or Path(args.bvh).with_suffix(".vrma"), args.order)
    return 0


if __name__ == "__main__":
    sys.exit(main())
