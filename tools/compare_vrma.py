#!/usr/bin/env python3
"""Compare two sets of .vrma clips — are they the same animation?

Written to answer a licensing question, not a curiosity one: nine of the
gesture clips that reached us through a repository with no licence carry the
exact filenames of pixiv VRoid Project's official VRMA pack. If they are in
fact that pack, the official download can replace them and the whole set
becomes redistributable under VRoid's terms with a credit line.

"Identical" is checked at three levels, because a re-export can change the
bytes without changing the animation:

  1. SHA-256        — same file
  2. structure      — same bones, key count, duration
  3. motion         — same rotations, within a tolerance

Level 3 is the one that matters. A file that fails 1 and 2 but passes 3 is the
same animation repackaged, which is still evidence of common origin — but only
the official download is safe to ship, whatever the comparison says.

    ./compare_vrma.py OFFICIAL_DIR SUSPECT_DIR
"""
import argparse
import hashlib
import json
import math
import struct
import sys
from pathlib import Path


def read_gltf(path):
    b = path.read_bytes()
    if b[:4] != b"glTF":
        raise ValueError("not a glTF binary")
    total = struct.unpack("<4sII", b[:12])[2]
    off, js, bin_ = 12, None, b""
    while off < total:
        ln, ty = struct.unpack("<II", b[off:off + 8])
        chunk = b[off + 8:off + 8 + ln]
        if ty == 0x4E4F534A:
            js = json.loads(chunk.decode("utf-8").rstrip("\x00 "))
        elif ty == 0x004E4942:
            bin_ = chunk
        off += 8 + ln
    return js, bin_


def accessor(js, bin_, idx):
    a = js["accessors"][idx]
    bv = js["bufferViews"][a["bufferView"]]
    n = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[a["type"]]
    base = bv.get("byteOffset", 0)
    return [struct.unpack_from(f"<{n}f", bin_, base + i * 4 * n)
            for i in range(a["count"])]


def describe(path):
    js, bin_ = read_gltf(path)
    ext = js.get("extensions", {}).get("VRMC_vrm_animation", {})
    bones = (ext.get("humanoid", {}) or {}).get("humanBones", {}) or {}
    node2bone = {v["node"]: k for k, v in bones.items()}
    anim = (js.get("animations") or [{}])[0]
    tracks = {}
    for ch in anim.get("channels", []):
        if ch["target"]["path"] != "rotation":
            continue
        bone = node2bone.get(ch["target"]["node"])
        if not bone:
            continue
        s = anim["samplers"][ch["sampler"]]
        tracks[bone] = (accessor(js, bin_, s["input"]),
                        accessor(js, bin_, s["output"]))
    dur = max((t[-1][0] for t, _ in tracks.values() if t), default=0.0)
    return {
        "sha": hashlib.sha256(path.read_bytes()).hexdigest(),
        "size": path.stat().st_size,
        "bones": set(tracks),
        "keys": sum(len(t) for t, _ in tracks.values()),
        "duration": round(dur, 3),
        "tracks": tracks,
    }


def motion_delta(a, b, samples=48):
    """Max angular difference between two clips, in degrees, over common bones."""
    common = a["bones"] & b["bones"]
    if not common:
        return None, 0
    dur = min(a["duration"], b["duration"])
    if dur <= 0:
        return None, len(common)

    def sample(track, t):
        times, rots = track
        if t <= times[0][0]:
            return rots[0]
        for i in range(len(times) - 1):
            if t <= times[i + 1][0]:
                span = times[i + 1][0] - times[i][0]
                f = 0.0 if span <= 0 else (t - times[i][0]) / span
                return [rots[i][k] + (rots[i + 1][k] - rots[i][k]) * f for k in range(4)]
        return rots[-1]

    worst = 0.0
    for i in range(samples):
        t = dur * i / (samples - 1)
        for bone in common:
            qa, qb = sample(a["tracks"][bone], t), sample(b["tracks"][bone], t)
            dot = min(1.0, abs(sum(x * y for x, y in zip(qa, qb))))
            worst = max(worst, 2 * math.degrees(math.acos(dot)))
    return worst, len(common)


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("official")
    ap.add_argument("suspect")
    ap.add_argument("--tolerance", type=float, default=0.5,
                    help="degrees of angular difference still called a match")
    a = ap.parse_args()

    off_dir, sus_dir = Path(a.official), Path(a.suspect)
    official = {p.stem.lower(): p for p in off_dir.rglob("*.vrma")}
    suspect = {p.stem.lower(): p for p in sus_dir.rglob("*.vrma")}
    shared = sorted(set(official) & set(suspect))

    print(f"official: {len(official)} clips in {off_dir}")
    print(f"suspect : {len(suspect)} clips in {sus_dir}")
    print(f"shared filenames: {len(shared)}\n")
    if not shared:
        print("No filenames in common — compare by hand.")
        return 1

    print(f"{'clip':22} {'bytes':>7} {'struct':>7} {'max °':>8}  verdict")
    print("-" * 62)
    verdicts = {}
    for name in shared:
        try:
            x, y = describe(official[name]), describe(suspect[name])
        except Exception as e:
            print(f"{name:22} {'ERR':>7}  {e}")
            verdicts[name] = "error"
            continue
        same_bytes = x["sha"] == y["sha"]
        same_struct = (x["bones"] == y["bones"] and x["keys"] == y["keys"]
                       and abs(x["duration"] - y["duration"]) < 0.01)
        delta, ncommon = motion_delta(x, y)
        if same_bytes:
            v = "IDENTICAL"
        elif delta is None:
            v = "no common bones"
        elif delta <= a.tolerance:
            v = "same motion"
        elif delta <= 5:
            v = f"close — check by eye ({delta:.1f}°)"
        else:
            v = "DIFFERENT"
        verdicts[name] = v
        print(f"{name:22} {'yes' if same_bytes else 'no':>7} "
              f"{'yes' if same_struct else 'no':>7} "
              f"{(f'{delta:.2f}' if delta is not None else '-'):>8}  {v}")

    ok = sum(1 for v in verdicts.values() if v in ("IDENTICAL", "same motion"))
    print(f"\n{ok}/{len(shared)} match.")
    if ok == len(shared):
        print("Every shared clip is the same animation as the official pack.")
    print("\nShip the OFFICIAL files regardless — provenance you can point at is\n"
          "the whole point. Credit: \"Character animation credits to pixiv Inc.'s\n"
          "VRoid Project\".")
    return 0


if __name__ == "__main__":
    sys.exit(main())
