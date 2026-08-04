#!/usr/bin/env python3
"""SOMA (Kimodo NPZ, somaskel77) -> VRM Animation (.vrma / VRMC_vrm_animation).

Usage:
    python3 soma_to_vrma.py <kimodo.npz> <source.vrm> <output.vrma> [--fps 30]
                            [--no-rest-align] [--preview out.ppm]

RETARGETING MODEL
-----------------
Both skeletons express joint orientations in a frame that is the identity at rest:

  * SOMA: `fk(local_rot_mats, root_positions)` composes `global[j] = global[parent] @ local[j]`
    with rest offsets carrying the bone directions, so identity local rotations reproduce
    the rest pose and every rest global rotation is the identity. (The converter *verifies*
    this: it recovers the rest offsets as `global[t,p]^T @ (posed[t,j] - posed[t,p])` and
    checks they are constant over time. A large residual means the assumption is wrong and
    the run aborts.)
  * VRM: VRMA rotation tracks are applied by the runtime (three-vrm / VOW) to the
    *normalized* humanoid rig, in which every bone's rest rotation is the identity and the
    bone axes are world-aligned. So an identity track = the avatar's rest pose.

That makes the retarget a re-parenting plus a rest-pose alignment:

    R_norm(v, t) = R_soma_world(map[v], t) @ A[v]
    R_local(v, t) = A[p]^T @ R_soma_world(map[p], t)^T @ R_soma_world(map[v], t) @ A[v]

where `p` is v's nearest *animated* ancestor in the VRM humanoid hierarchy (not v's SOMA
parent), so SOMA joints that have no VRM counterpart -- Spine2 when the avatar has no
upperChest, Neck1, the finger metacarpals -- are folded into the next mapped descendant
instead of being dropped. This is what makes it a retarget and not a copy-by-name.

`A[v]` is the minimal-arc rotation carrying the VRM rest bone direction onto the SOMA rest
bone direction (both measured in world space at rest, both skeletons' rest poses being
recovered from the data). It cancels a T-pose/A-pose mismatch between the two rest poses.
When the two rest poses agree, A[v] == I and the formula collapses to pure re-parenting.

COORDINATE SYSTEM
-----------------
Kimodo SOMA: right-handed, Y up, +Z forward, +X = character's left.
glTF / VRM 1.0: right-handed, Y up, +Z forward (VRM 1.0 flipped from VRM 0.x's -Z), and the
source VRM confirms +X = character's left (leftUpperArm sits at +X, toes at +Z of the foot).
The two conventions are identical, so *no axis flip and no handedness change is applied*.
VRM 0.x sources (`extensions.VRM`) face -Z and are rejected rather than silently mis-posed.

Deterministic: no randomness anywhere in this file.
"""

import argparse
import json
import math
import os
import struct
import sys

import numpy as np

from soma_skeleton import (
    JOINT_INDEX,
    JOINT_NAMES,
    NUM_JOINTS,
    PARENT_INDEX,
    ROOT_INDEX,
    check_against_definitions,
)

# ---------------------------------------------------------------------------
# 1. THE MAPPING (core deliverable)
# ---------------------------------------------------------------------------
# VRM humanoid bone -> SOMA joint. Ordered parent-first.
#
# Notes on the non-1:1 parts of the chain:
#   * SOMA has Spine1 -> Spine2 -> Chest where VRM has spine -> chest -> upperChest, so all
#     three map straight through. SOMA parents the shoulders and Neck1 to `Chest`, which lands
#     them under `upperChest` -- exactly the VRM convention. If the avatar has no upperChest,
#     `Chest`'s rotation is folded into neck/shoulders automatically by the re-parenting.
#   * SOMA has two neck joints, VRM one: `neck` -> Neck2 so that Neck1's bend is composed into
#     the neck track (via re-parenting from Chest) and `head` carries head rotation only.
#   * VRM has no finger metacarpals except the thumb's, so SOMA <Finger>1 (metacarpal) has no
#     target and is folded into the proximal bone; SOMA <Finger>2/3/4 -> proximal/intermediate/
#     distal. The thumb is 1:1 (Thumb1/2/3 -> metacarpal/proximal/distal).
#   * SOMA end effectors (*End, Jaw, LeftEye/RightEye) are intentionally unmapped: VRM's eye
#     bones are look-at targets driven separately, and the *End joints are leaf tips.
SOMA_TO_VRM = [
    ("hips", "Hips"),
    ("spine", "Spine1"),
    ("chest", "Spine2"),
    ("upperChest", "Chest"),
    ("neck", "Neck2"),
    ("head", "Head"),
    ("leftShoulder", "LeftShoulder"),
    ("leftUpperArm", "LeftArm"),
    ("leftLowerArm", "LeftForeArm"),
    ("leftHand", "LeftHand"),
    ("rightShoulder", "RightShoulder"),
    ("rightUpperArm", "RightArm"),
    ("rightLowerArm", "RightForeArm"),
    ("rightHand", "RightHand"),
    ("leftUpperLeg", "LeftLeg"),
    ("leftLowerLeg", "LeftShin"),
    ("leftFoot", "LeftFoot"),
    ("leftToes", "LeftToeBase"),
    ("rightUpperLeg", "RightLeg"),
    ("rightLowerLeg", "RightShin"),
    ("rightFoot", "RightFoot"),
    ("rightToes", "RightToeBase"),
]
for _side, _S in (("left", "Left"), ("right", "Right")):
    SOMA_TO_VRM += [
        (_side + "ThumbMetacarpal", _S + "HandThumb1"),
        (_side + "ThumbProximal", _S + "HandThumb2"),
        (_side + "ThumbDistal", _S + "HandThumb3"),
    ]
    for _vf, _sf in (("Index", "Index"), ("Middle", "Middle"), ("Ring", "Ring"), ("Little", "Pinky")):
        SOMA_TO_VRM += [
            (_side + _vf + "Proximal", _S + "Hand" + _sf + "2"),
            (_side + _vf + "Intermediate", _S + "Hand" + _sf + "3"),
            (_side + _vf + "Distal", _S + "Hand" + _sf + "4"),
        ]
SOMA_TO_VRM = dict(SOMA_TO_VRM)

# VRM 1.0 humanoid hierarchy (parent -> children), used for re-parenting and node layout.
VRM_HIER = {
    "hips": ["spine", "leftUpperLeg", "rightUpperLeg"],
    "spine": ["chest"],
    "chest": ["upperChest"],
    "upperChest": ["neck", "leftShoulder", "rightShoulder"],
    "neck": ["head"],
    # leftEye/rightEye/jaw are deliberately absent: SOMA has them but VRM drives eyes from
    # VRMC_vrm lookAt and jaw from expressions, so a motion clip should not pin them.
    "leftShoulder": ["leftUpperArm"],
    "leftUpperArm": ["leftLowerArm"],
    "leftLowerArm": ["leftHand"],
    "rightShoulder": ["rightUpperArm"],
    "rightUpperArm": ["rightLowerArm"],
    "rightLowerArm": ["rightHand"],
    "leftUpperLeg": ["leftLowerLeg"],
    "leftLowerLeg": ["leftFoot"],
    "leftFoot": ["leftToes"],
    "rightUpperLeg": ["rightLowerLeg"],
    "rightLowerLeg": ["rightFoot"],
    "rightFoot": ["rightToes"],
}
for _side in ("left", "right"):
    VRM_HIER[_side + "Hand"] = [
        _side + "ThumbMetacarpal", _side + "IndexProximal", _side + "MiddleProximal",
        _side + "RingProximal", _side + "LittleProximal",
    ]
    VRM_HIER[_side + "ThumbMetacarpal"] = [_side + "ThumbProximal"]
    VRM_HIER[_side + "ThumbProximal"] = [_side + "ThumbDistal"]
    for _f in ("Index", "Middle", "Ring", "Little"):
        VRM_HIER[_side + _f + "Proximal"] = [_side + _f + "Intermediate"]
        VRM_HIER[_side + _f + "Intermediate"] = [_side + _f + "Distal"]

VRM_BONES = list(VRM_HIER.keys())
for _kids in VRM_HIER.values():
    for _k in _kids:
        if _k not in VRM_BONES:
            VRM_BONES.append(_k)
VRM_PARENT = {}
for _p, _kids in VRM_HIER.items():
    for _k in _kids:
        VRM_PARENT[_k] = _p

# Which child bone defines a bone's direction, for the rest-pose alignment. Bones absent from
# this table (leaves and the hips) get A = I: the hips has no single bone axis, and leaf bones
# have no rest direction to align.
VRM_TIP = {
    "spine": "chest", "chest": "upperChest", "upperChest": "neck", "neck": "head",
    "leftShoulder": "leftUpperArm", "leftUpperArm": "leftLowerArm",
    "leftLowerArm": "leftHand", "leftHand": "leftMiddleProximal",
    "rightShoulder": "rightUpperArm", "rightUpperArm": "rightLowerArm",
    "rightLowerArm": "rightHand", "rightHand": "rightMiddleProximal",
    "leftUpperLeg": "leftLowerLeg", "leftLowerLeg": "leftFoot", "leftFoot": "leftToes",
    "rightUpperLeg": "rightLowerLeg", "rightLowerLeg": "rightFoot", "rightFoot": "rightToes",
}
for _side in ("left", "right"):
    VRM_TIP[_side + "ThumbMetacarpal"] = _side + "ThumbProximal"
    VRM_TIP[_side + "ThumbProximal"] = _side + "ThumbDistal"
    for _f in ("Index", "Middle", "Ring", "Little"):
        VRM_TIP[_side + _f + "Proximal"] = _side + _f + "Intermediate"
        VRM_TIP[_side + _f + "Intermediate"] = _side + _f + "Distal"


# ---------------------------------------------------------------------------
# 2. rotation helpers (numpy only, no scipy)
# ---------------------------------------------------------------------------
def mats_to_quats(R):
    """[...,3,3] rotation matrices -> [...,4] quaternions as [x,y,z,w] (glTF order).

    Shepperd's method: pick the branch with the largest divisor so it stays conditioned for
    every rotation, including 180-degree ones where the naive trace formula degenerates.
    """
    R = np.asarray(R, dtype=np.float64)
    flat = R.reshape(-1, 3, 3)
    n = len(flat)
    q = np.empty((n, 4))
    m00, m01, m02 = flat[:, 0, 0], flat[:, 0, 1], flat[:, 0, 2]
    m10, m11, m12 = flat[:, 1, 0], flat[:, 1, 1], flat[:, 1, 2]
    m20, m21, m22 = flat[:, 2, 0], flat[:, 2, 1], flat[:, 2, 2]
    tr = m00 + m11 + m22
    # candidate divisors, 4*component^2 for w, x, y, z
    cand = np.stack([1.0 + tr, 1.0 + m00 - m11 - m22, 1.0 - m00 + m11 - m22, 1.0 - m00 - m11 + m22], 1)
    branch = np.argmax(cand, axis=1)
    s = 2.0 * np.sqrt(np.maximum(cand[np.arange(n), branch], 1e-20))
    b = branch == 0
    q[b, 3] = 0.25 * s[b]; q[b, 0] = (m21[b] - m12[b]) / s[b]
    q[b, 1] = (m02[b] - m20[b]) / s[b]; q[b, 2] = (m10[b] - m01[b]) / s[b]
    b = branch == 1
    q[b, 0] = 0.25 * s[b]; q[b, 3] = (m21[b] - m12[b]) / s[b]
    q[b, 1] = (m01[b] + m10[b]) / s[b]; q[b, 2] = (m02[b] + m20[b]) / s[b]
    b = branch == 2
    q[b, 1] = 0.25 * s[b]; q[b, 3] = (m02[b] - m20[b]) / s[b]
    q[b, 0] = (m01[b] + m10[b]) / s[b]; q[b, 2] = (m12[b] + m21[b]) / s[b]
    b = branch == 3
    q[b, 2] = 0.25 * s[b]; q[b, 3] = (m10[b] - m01[b]) / s[b]
    q[b, 0] = (m02[b] + m20[b]) / s[b]; q[b, 1] = (m12[b] + m21[b]) / s[b]
    q /= np.linalg.norm(q, axis=1, keepdims=True)
    return q.reshape(R.shape[:-2] + (4,))


def quats_to_mats(q):
    """[...,4] quaternions [x,y,z,w] -> [...,3,3] rotation matrices."""
    q = np.asarray(q, dtype=np.float64)
    q = q / np.linalg.norm(q, axis=-1, keepdims=True)
    x, y, z, w = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    return np.stack([
        1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w),
        2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w),
        2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y),
    ], -1).reshape(q.shape[:-1] + (3, 3))


def make_continuous(q):
    """Flip quaternion signs so consecutive frames stay on the same hemisphere.

    LINEAR interpolation of a track that jumps between q and -q takes the long way round and
    shows up as a visible snap, so this has to happen before the track is written out.
    """
    q = q.copy()
    for i in range(1, len(q)):
        if np.dot(q[i], q[i - 1]) < 0:
            q[i] = -q[i]
    return q


def min_arc_rotation(a, b):
    """Smallest rotation matrix taking unit vector `a` onto unit vector `b`."""
    a = a / (np.linalg.norm(a) + 1e-12)
    b = b / (np.linalg.norm(b) + 1e-12)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    s = float(np.linalg.norm(v))
    if s < 1e-9:
        if c > 0:
            return np.eye(3)
        # antiparallel: rotate 180 degrees about any axis orthogonal to a
        axis = np.cross(a, [1.0, 0.0, 0.0])
        if np.linalg.norm(axis) < 1e-6:
            axis = np.cross(a, [0.0, 1.0, 0.0])
        axis /= np.linalg.norm(axis)
        K = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
        return np.eye(3) + 2 * K @ K
    K = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + K + K @ K * ((1 - c) / (s * s))


def rot_angle_deg(R):
    return math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(R) - 1) / 2))))


# ---------------------------------------------------------------------------
# 3. load the Kimodo NPZ
# ---------------------------------------------------------------------------
def _squeeze_sample(a, ndim):
    """save_kimodo_npz stores a single sample; drop a leading length-1 sample axis."""
    a = np.asarray(a, dtype=np.float64)
    while a.ndim > ndim and a.shape[0] == 1:
        a = a[0]
    return a


def load_kimodo_npz(path):
    z = np.load(path, allow_pickle=False)
    keys = list(z.keys())
    out = {"keys": keys}

    local = _squeeze_sample(z["local_rot_mats"], 4) if "local_rot_mats" in z else None
    glob = _squeeze_sample(z["global_rot_mats"], 4) if "global_rot_mats" in z else None
    if local is None and glob is None:
        raise SystemExit("NPZ has neither local_rot_mats nor global_rot_mats; nothing to retarget")
    ref = local if local is not None else glob
    if ref.ndim != 4 or ref.shape[-2:] != (3, 3):
        raise SystemExit("expected rotation matrices of shape [T,J,3,3], got %s" % (ref.shape,))
    T, J = ref.shape[0], ref.shape[1]
    if J != NUM_JOINTS:
        raise SystemExit(
            "this converter targets somaskel77 (%d joints); NPZ has %d. Expand somaskel30 output "
            "with SOMASkeleton30.output_to_SOMASkeleton77() first." % (NUM_JOINTS, J))

    # Prefer the model's own global rotations; fall back to FK along the SOMA parent chain.
    if glob is not None:
        out["global_rot_mats"] = glob
        out["global_source"] = "global_rot_mats (from NPZ)"
    else:
        g = np.empty_like(local)
        g[:, ROOT_INDEX] = local[:, ROOT_INDEX]
        for j in range(1, NUM_JOINTS):
            g[:, j] = g[:, PARENT_INDEX[j]] @ local[:, j]
        out["global_rot_mats"] = g
        out["global_source"] = "FK of local_rot_mats over the SOMA parent chain"
    out["local_rot_mats"] = local

    posed = _squeeze_sample(z["posed_joints"], 3) if "posed_joints" in z else None
    if posed is not None and posed.shape[:2] != (T, J):
        posed = None
    out["posed_joints"] = posed

    root = None
    for key in ("root_positions", "smooth_root_pos"):
        if key in z:
            cand = _squeeze_sample(z[key], 2)
            if cand.shape == (T, 3):
                root, out["root_source"] = cand, key
                break
    if root is None and posed is not None:
        root, out["root_source"] = posed[:, ROOT_INDEX], "posed_joints[:, root]"
    if root is None:
        root, out["root_source"] = np.zeros((T, 3)), "none present -> zero hips translation"
    out["root_positions"] = root
    out["T"] = T
    return out


# ---------------------------------------------------------------------------
# 4. recover the SOMA rest pose from the data
# ---------------------------------------------------------------------------
def recover_soma_rest(posed, global_rots):
    """Recover per-joint rest offsets from posed joints + global rotations.

    With the offsets-only FK convention, posed[t,j] - posed[t,p] == global[t,p] @ offset[j] for
    all t, so offset[j] is recoverable and must be constant over time. The spread over frames is
    returned as the check on that convention.
    """
    T, J = posed.shape[0], posed.shape[1]
    rest = np.zeros((J, 3))
    resid = 0.0
    for j in range(J):
        p = PARENT_INDEX[j]
        if p < 0:
            continue
        d = posed[:, j] - posed[:, p]                        # [T,3] world bone vector
        o = np.einsum("tji,tj->ti", global_rots[:, p], d)     # global[t,p]^T @ d[t]
        rest[j] = o.mean(axis=0)
        resid = max(resid, float(np.abs(o - rest[j]).max()))
    # rest positions relative to the hips
    pos = np.zeros((J, 3))
    for j in range(1, J):
        pos[j] = pos[PARENT_INDEX[j]] + rest[j]
    return pos, resid


# ---------------------------------------------------------------------------
# 5. read the source VRM
# ---------------------------------------------------------------------------
def read_gltf(path):
    with open(path, "rb") as f:
        magic, _ver, _total = struct.unpack("<III", f.read(12))
        if magic != 0x46546C67:
            raise SystemExit("%s is not a GLB (bad magic)" % path)
        clen, _ctype = struct.unpack("<II", f.read(8))
        return json.loads(f.read(clen))


def read_vrm(path):
    """Return (humanoid bone -> node index, humanoid bone -> world rest position)."""
    g = read_gltf(path)
    exts = g.get("extensions", {})
    if "VRMC_vrm" not in exts:
        if "VRM" in exts:
            raise SystemExit(
                "%s is VRM 0.x. VRM 0.x avatars face -Z while Kimodo motion is +Z-forward, so it "
                "would come out backwards. Upgrade the avatar to VRM 1.0 first." % path)
        raise SystemExit("%s has no VRMC_vrm extension" % path)
    hb = exts["VRMC_vrm"]["humanoid"]["humanBones"]
    node_of = {n: i["node"] for n, i in hb.items() if isinstance(i, dict) and "node" in i}

    parent = {}
    for i, n in enumerate(g["nodes"]):
        for c in n.get("children", []):
            parent[c] = i
    cache = {}

    def world(i):
        if i in cache:
            return cache[i]
        n = g["nodes"][i]
        if "matrix" in n:
            M = np.array(n["matrix"], dtype=np.float64).reshape(4, 4).T
            R, t = M[:3, :3], M[:3, 3]
        else:
            R = quats_to_mats(np.array(n.get("rotation", [0, 0, 0, 1]), dtype=np.float64))
            t = np.array(n.get("translation", [0, 0, 0]), dtype=np.float64)
        if i in parent:
            pR, pt = world(parent[i])
            cache[i] = (pR @ R, pt + pR @ t)
        else:
            cache[i] = (R, t)
        return cache[i]

    rest_pos = {b: world(ni)[1].copy() for b, ni in node_of.items()}
    rest_rot = {b: world(ni)[0].copy() for b, ni in node_of.items()}
    return node_of, rest_pos, rest_rot


# ---------------------------------------------------------------------------
# 6. retarget
# ---------------------------------------------------------------------------
def compute_alignment(soma_rest, vrm_rest, bones, enabled):
    """A[v]: minimal rotation from the VRM rest bone direction to the SOMA rest bone direction."""
    A, report = {}, {}
    for v in bones:
        A[v] = np.eye(3)
        tip = VRM_TIP.get(v)
        if not enabled or tip is None or tip not in vrm_rest or v not in vrm_rest:
            continue
        s_v, s_tip = SOMA_TO_VRM.get(v), SOMA_TO_VRM.get(tip)
        if s_v is None or s_tip is None or soma_rest is None:
            continue
        d_soma = soma_rest[JOINT_INDEX[s_tip]] - soma_rest[JOINT_INDEX[s_v]]
        d_vrm = vrm_rest[tip] - vrm_rest[v]
        if np.linalg.norm(d_soma) < 1e-6 or np.linalg.norm(d_vrm) < 1e-6:
            continue
        A[v] = min_arc_rotation(d_vrm, d_soma)
        report[v] = rot_angle_deg(A[v])
    return A, report


def retarget(npz, vrm_bones, soma_rest, vrm_rest, align_enabled):
    """Return (animated bone list, {bone: quats [T,4]}, {bone: parent bone or None}, align report)."""
    gr = npz["global_rot_mats"]
    animated = [v for v in VRM_BONES if v in SOMA_TO_VRM and v in vrm_bones]
    A, align_report = compute_alignment(soma_rest, vrm_rest, animated, align_enabled)

    animated_set = set(animated)
    eff_parent = {}
    for v in animated:
        p = VRM_PARENT.get(v)
        while p is not None and p not in animated_set:
            p = VRM_PARENT.get(p)
        eff_parent[v] = p

    quats = {}
    for v in animated:
        j = JOINT_INDEX[SOMA_TO_VRM[v]]
        Rv = gr[:, j] @ A[v]                        # normalized-rig world rotation
        p = eff_parent[v]
        if p is None:
            local = Rv                              # hips: local == world in the normalized rig
        else:
            jp = JOINT_INDEX[SOMA_TO_VRM[p]]
            Rp = gr[:, jp] @ A[p]
            local = np.einsum("tji,tjk->tik", Rp, Rv)   # Rp^T @ Rv
        quats[v] = make_continuous(mats_to_quats(local))
    return animated, quats, eff_parent, align_report


# ---------------------------------------------------------------------------
# 7. write the VRMA
# ---------------------------------------------------------------------------
class BinBuilder:
    def __init__(self):
        self.bin = bytearray()
        self.views = []
        self.accessors = []

    def add(self, values, comp_count, minmax=False):
        arr = np.asarray(values, dtype=np.float32).reshape(-1)
        while len(self.bin) % 4:
            self.bin += b"\x00"
        off = len(self.bin)
        self.bin += arr.tobytes()
        self.views.append({"buffer": 0, "byteOffset": off, "byteLength": arr.nbytes})
        acc = {
            "bufferView": len(self.views) - 1, "componentType": 5126,
            "count": len(arr) // comp_count,
            "type": {1: "SCALAR", 3: "VEC3", 4: "VEC4"}[comp_count],
        }
        if minmax:
            m = arr.reshape(-1, comp_count)
            acc["min"] = [float(x) for x in m.min(0)]
            acc["max"] = [float(x) for x in m.max(0)]
        self.accessors.append(acc)
        return len(self.accessors) - 1


def write_glb(gltf, bindata, path):
    """glTF 2.0 GLB: JSON chunk padded with spaces, BIN chunk padded with zeros."""
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    bn = bytes(bindata)
    bn += b"\x00" * (-len(bn) % 4)
    total = 12 + 8 + len(js) + (8 + len(bn) if bn else 0)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, total))
        f.write(struct.pack("<II", len(js), 0x4E4F534A)); f.write(js)
        if bn:
            f.write(struct.pack("<II", len(bn), 0x004E4942)); f.write(bn)


def build_vrma(animated, quats, hips_translation, times, soma_rest, hips_height, out_path):
    """Build the VRMC_vrm_animation GLB, addressed by humanoid bone name."""
    nodes = [{"name": b} for b in VRM_BONES]
    idx = {b: i for i, b in enumerate(VRM_BONES)}
    for p, kids in VRM_HIER.items():
        nodes[idx[p]]["children"] = [idx[k] for k in kids]

    # Rest translations: the SOMA rest skeleton, so the clip carries its own rest pose. The hips
    # rest height is what three-vrm divides by when it rescales hips translation onto an avatar
    # of a different size, so it must be non-zero and in the same units as the track.
    if soma_rest is not None:
        for b in VRM_BONES:
            s = SOMA_TO_VRM.get(b)
            if s is None:
                continue
            pb = VRM_PARENT.get(b)
            ps = SOMA_TO_VRM.get(pb) if pb else None
            if ps is None:
                t = soma_rest[JOINT_INDEX[s]].copy()
                t[1] += hips_height if pb is None else 0.0
            else:
                t = soma_rest[JOINT_INDEX[s]] - soma_rest[JOINT_INDEX[ps]]
            nodes[idx[b]]["translation"] = [float(x) for x in t]
    else:
        nodes[idx["hips"]]["translation"] = [0.0, float(hips_height), 0.0]

    bb = BinBuilder()
    t_acc = bb.add(times, 1, minmax=True)
    samplers, channels = [], []
    for b in animated:
        out = bb.add(quats[b], 4)
        samplers.append({"input": t_acc, "interpolation": "LINEAR", "output": out})
        channels.append({"sampler": len(samplers) - 1, "target": {"node": idx[b], "path": "rotation"}})
    if hips_translation is not None:
        out = bb.add(hips_translation, 3)
        samplers.append({"input": t_acc, "interpolation": "LINEAR", "output": out})
        channels.append({"sampler": len(samplers) - 1, "target": {"node": idx["hips"], "path": "translation"}})

    gltf = {
        "asset": {"version": "2.0", "generator": "soma_to_vrma.py"},
        "scene": 0, "scenes": [{"nodes": [idx["hips"]]}], "nodes": nodes,
        "animations": [{"name": "soma_retarget", "channels": channels, "samplers": samplers}],
        "accessors": bb.accessors, "bufferViews": bb.views,
        "buffers": [{"byteLength": len(bb.bin)}],
        "extensionsUsed": ["VRMC_vrm_animation"],
        "extensions": {"VRMC_vrm_animation": {
            "specVersion": "1.0",
            # only the bones this clip actually drives; unlisted nodes stay as tree structure
            "humanoid": {"humanBones": {b: {"node": idx[b]} for b in animated}},
        }},
    }
    write_glb(gltf, bb.bin, out_path)
    return len(nodes), len(channels)


# ---------------------------------------------------------------------------
# 8. verification: re-read the GLB and run FK on the real avatar rig
# ---------------------------------------------------------------------------
def read_glb_chunks(path):
    with open(path, "rb") as f:
        magic, ver, total = struct.unpack("<III", f.read(12))
        size = os.path.getsize(path)
        chunks = []
        while f.tell() < size:
            clen, ctype = struct.unpack("<II", f.read(8))
            chunks.append((ctype, clen, f.read(clen)))
    return magic, ver, total, size, chunks


def verify_glb(path):
    magic, ver, total, size, chunks = read_glb_chunks(path)
    ok = []
    ok.append(("magic == 0x46546C67", magic == 0x46546C67))
    ok.append(("version == 2", ver == 2))
    ok.append(("header length == file size", total == size))
    ok.append(("chunk 0 is JSON", len(chunks) > 0 and chunks[0][0] == 0x4E4F534A))
    ok.append(("chunk 1 is BIN", len(chunks) > 1 and chunks[1][0] == 0x004E4942))
    ok.append(("all chunk lengths 4-byte aligned", all(c[1] % 4 == 0 for c in chunks)))
    g = json.loads(chunks[0][2])
    ok.append(("VRMC_vrm_animation in extensionsUsed", "VRMC_vrm_animation" in g.get("extensionsUsed", [])))
    ok.append(("VRMC_vrm_animation extension present", "VRMC_vrm_animation" in g.get("extensions", {})))
    ok.append(("buffer byteLength matches BIN chunk",
               len(chunks) > 1 and g["buffers"][0]["byteLength"] <= chunks[1][1]))
    return g, chunks[1][2] if len(chunks) > 1 else b"", ok


def read_accessor(g, binf, i):
    a = g["accessors"][i]
    bv = g["bufferViews"][a["bufferView"]]
    nc = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[a["type"]]
    off = bv["byteOffset"] + a.get("byteOffset", 0)
    raw = binf[off:off + a["count"] * nc * 4]
    return np.frombuffer(raw, dtype="<f4").astype(np.float64).reshape(a["count"], nc)


def fk_on_avatar(g, binf, vrm_rest_pos, vrm_rest_rot, frame_idx):
    """Apply the clip's rotations to the real avatar rig and return world joint positions.

    Mirrors what three-vrm does: the clip's rotation for a bone is that bone's local rotation in
    the normalized rig, so the normalized world rotation is the product down the animated chain,
    and each bone's world position follows its parent by the avatar's own rest bone vector.
    """
    name_of = {i: n.get("name") for i, n in enumerate(g["nodes"])}
    anim = g["animations"][0]
    tracks = {}
    hips_t = None
    for ch in anim["channels"]:
        s = anim["samplers"][ch["sampler"]]
        vals = read_accessor(g, binf, s["output"])
        b = name_of[ch["target"]["node"]]
        if ch["target"]["path"] == "rotation":
            tracks[b] = vals
        elif b == "hips":
            hips_t = vals

    Rn, pos = {}, {}
    order = [b for b in VRM_BONES if b in vrm_rest_pos]
    for b in order:
        q = tracks.get(b)
        L = quats_to_mats(q[frame_idx]) if q is not None else np.eye(3)
        p = VRM_PARENT.get(b)
        while p is not None and p not in Rn:
            p = VRM_PARENT.get(p)
        if p is None:
            Rn[b] = L
            pos[b] = (hips_t[frame_idx].copy() if hips_t is not None else vrm_rest_pos[b].copy())
        else:
            Rn[b] = Rn[p] @ L
            pos[b] = pos[p] + Rn[p] @ (vrm_rest_pos[b] - vrm_rest_pos[p])
    return pos, Rn


PREVIEW_BONES = [
    ("hips", "spine"), ("spine", "chest"), ("chest", "upperChest"), ("upperChest", "neck"),
    ("neck", "head"), ("upperChest", "leftShoulder"), ("leftShoulder", "leftUpperArm"),
    ("leftUpperArm", "leftLowerArm"), ("leftLowerArm", "leftHand"),
    ("upperChest", "rightShoulder"), ("rightShoulder", "rightUpperArm"),
    ("rightUpperArm", "rightLowerArm"), ("rightLowerArm", "rightHand"),
    ("hips", "leftUpperLeg"), ("leftUpperLeg", "leftLowerLeg"), ("leftLowerLeg", "leftFoot"),
    ("leftFoot", "leftToes"), ("hips", "rightUpperLeg"), ("rightUpperLeg", "rightLowerLeg"),
    ("rightLowerLeg", "rightFoot"), ("rightFoot", "rightToes"),
]


def write_preview(frames_pos, path, cell=200):
    """Stick-figure filmstrip, side view (world Z right, world Y up). Left limbs drawn brighter."""
    n = len(frames_pos)
    W, H = cell * n, cell
    img = np.zeros((H, W, 3), dtype=np.uint8)
    # frame each figure on its own extent, so the clip's forward travel doesn't shrink it
    per = [np.array(list(fp.values())) for fp in frames_pos]
    span = max(max(np.ptp(p[:, 1]), np.ptp(p[:, 2])) for p in per) * 1.1
    cy = float(np.mean([(p[:, 1].max() + p[:, 1].min()) / 2 for p in per]))

    def line(x0, y0, x1, y1, col):
        steps = max(2, int(max(abs(x1 - x0), abs(y1 - y0))) + 1)
        for k in range(steps + 1):
            x = int(round(x0 + (x1 - x0) * k / steps)); y = int(round(y0 + (y1 - y0) * k / steps))
            if 0 <= x < W and 0 <= y < H:
                img[y, x] = col

    for fi, fp in enumerate(frames_pos):
        cz = np.mean([p[2] for p in fp.values()])
        ox = fi * cell

        def proj(p):
            return (ox + cell / 2 + (p[2] - cz) / span * cell, cell / 2 - (p[1] - cy) / span * cell)
        for a, b in PREVIEW_BONES:
            if a in fp and b in fp:
                col = (255, 120, 120) if "left" in b.lower() else (
                    (120, 160, 255) if "right" in b.lower() else (230, 230, 230))
                (x0, y0), (x1, y1) = proj(fp[a]), proj(fp[b])
                line(x0, y0, x1, y1, col)
    with open(path, "wb") as f:
        f.write(("P6\n%d %d\n255\n" % (W, H)).encode())
        f.write(img.tobytes())


# ---------------------------------------------------------------------------
# 9. CLI
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Retarget a Kimodo SOMA NPZ onto a VRM humanoid (.vrma)")
    ap.add_argument("npz"); ap.add_argument("source_vrm"); ap.add_argument("output_vrma")
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--no-rest-align", action="store_true",
                    help="skip the SOMA/VRM rest-pose alignment (pure re-parenting)")
    ap.add_argument("--preview", metavar="OUT.ppm", help="write a stick-figure filmstrip of the result")
    args = ap.parse_args()

    print("=== SOMA -> VRMA ===")
    print("skeleton:", check_against_definitions())

    npz = load_kimodo_npz(args.npz)
    T = npz["T"]
    print("npz: %s  keys=%s" % (args.npz, npz["keys"]))
    print("  frames=%d joints=%d fps=%.3g  duration=%.2fs" % (T, NUM_JOINTS, args.fps, T / args.fps))
    print("  world rotations from: %s" % npz["global_source"])
    print("  root trajectory from: %s" % npz["root_source"])

    # SOMA rest pose, recovered from the data
    soma_rest, hips_height = None, 0.0
    if npz["posed_joints"] is not None:
        soma_rest, resid = recover_soma_rest(npz["posed_joints"], npz["global_rot_mats"])
        print("  rest offsets recovered from posed_joints, max drift over frames: %.2e m" % resid)
        if resid > 1e-3:
            raise SystemExit(
                "rest offsets are not constant (%.3e m). The NPZ does not follow the "
                "offsets-only FK convention this retarget assumes; aborting rather than "
                "producing a silently wrong clip." % resid)
        hips_height = float(-soma_rest[:, 1].min())
        print("  SOMA rest hips height: %.3f m" % hips_height)
    else:
        print("  posed_joints absent -> no rest-pose alignment, hips rest height from trajectory")
        hips_height = float(np.median(npz["root_positions"][:, 1])) or 1.0

    node_of, vrm_rest_pos, _vrm_rest_rot = read_vrm(args.source_vrm)
    print("source vrm: %s  (%d humanoid bones)" % (args.source_vrm, len(node_of)))

    align_enabled = not args.no_rest_align and soma_rest is not None
    animated, quats, eff_parent, align_report = retarget(
        npz, node_of, soma_rest, vrm_rest_pos, align_enabled)

    # ---- mapping report ----
    print("\n--- SOMA -> VRM mapping (%d animated bones) ---" % len(animated))
    print("%-24s %-22s %-18s %s" % ("VRM bone", "SOMA joint", "re-parented under", "rest-align"))
    for v in animated:
        p = eff_parent[v]
        pdesc = "-" if p is None else "%s (%s)" % (p, SOMA_TO_VRM[p])
        a = align_report.get(v)
        print("%-24s %-22s %-18s %s" % (v, SOMA_TO_VRM[v], pdesc, "-" if a is None else "%.1f deg" % a))

    folded = []
    for v in animated:
        s = SOMA_TO_VRM[v]
        p = eff_parent[v]
        ps = SOMA_TO_VRM[p] if p else None
        # SOMA joints strictly between ps and s on the SOMA chain are absorbed into v's track
        cur = JOINT_INDEX[s]
        chain = []
        while True:
            cur = PARENT_INDEX[cur]
            if cur < 0 or (ps is not None and cur == JOINT_INDEX[ps]):
                break
            chain.append(JOINT_NAMES[cur])
        if ps is None:
            chain = []
        if chain:
            folded.append((v, list(reversed(chain))))
    if folded:
        print("\nSOMA joints with no VRM bone, folded into the next mapped descendant:")
        for v, chain in folded:
            print("  %-24s <- %s" % (v, " -> ".join(chain)))

    unmapped_soma = [n for n in JOINT_NAMES if n not in set(SOMA_TO_VRM.values())]
    dropped_vrm = [v for v in SOMA_TO_VRM if v not in node_of]
    print("\nSOMA joints never mapped (%d): %s" % (len(unmapped_soma), ", ".join(unmapped_soma)))
    print("VRM bones in the map but absent from this avatar (%d): %s"
          % (len(dropped_vrm), ", ".join(dropped_vrm) or "none"))
    unused_vrm = [b for b in node_of if b not in SOMA_TO_VRM]
    print("Avatar humanoid bones left at rest (%d): %s" % (len(unused_vrm), ", ".join(sorted(unused_vrm))))

    # ---- write ----
    times = np.arange(T, dtype=np.float64) / args.fps
    root = npz["root_positions"]
    hips_tr = root.copy() if np.abs(root).max() > 0 else np.zeros((T, 3))
    n_nodes, n_channels = build_vrma(animated, quats, hips_tr, times, soma_rest,
                                     hips_height, args.output_vrma)
    print("\nwrote %s  (%d bytes, %d nodes, %d channels)"
          % (args.output_vrma, os.path.getsize(args.output_vrma), n_nodes, n_channels))

    # ---- verify ----
    print("\n--- verification ---")
    g, binf, checks = verify_glb(args.output_vrma)
    rot_bones = sorted({g["nodes"][c["target"]["node"]]["name"]
                        for c in g["animations"][0]["channels"] if c["target"]["path"] == "rotation"})
    checks.append(("rotation channels on all %d mapped bones" % len(animated), set(rot_bones) == set(animated)))
    checks.append(("hips translation channel present",
                   any(c["target"]["path"] == "translation" and g["nodes"][c["target"]["node"]]["name"] == "hips"
                       for c in g["animations"][0]["channels"])))
    checks.append(("hips rest translation non-zero (needed for runtime hip rescaling)",
                   abs(g["nodes"][[i for i, n in enumerate(g["nodes"]) if n["name"] == "hips"][0]]
                       .get("translation", [0, 0, 0])[1]) > 1e-6))
    allq = np.concatenate([quats[b] for b in animated])
    checks.append(("all quaternions normalized (max err %.2e)"
                   % np.abs(np.linalg.norm(allq, axis=1) - 1).max(),
                   np.allclose(np.linalg.norm(allq, axis=1), 1.0, atol=1e-6)))
    checks.append(("no NaN/Inf in any track", bool(np.isfinite(allq).all() and np.isfinite(hips_tr).all())))
    maxjump = max(float(np.abs(np.diff(quats[b], axis=0)).max()) for b in animated) if T > 1 else 0.0
    checks.append(("no quaternion hemisphere flips (max frame delta %.3f)" % maxjump, maxjump < 0.5))

    for label, good in checks:
        print("  [%s] %s" % ("PASS" if good else "FAIL", label))
    failed = [l for l, ok in checks if not ok]

    # FK the clip onto the real avatar rig
    print("\n--- FK on %s ---" % os.path.basename(args.source_vrm))
    sample = sorted({0, T // 4, T // 2, (3 * T) // 4, T - 1})
    frames = [fk_on_avatar(g, binf, vrm_rest_pos, None, i)[0] for i in range(T)]
    rest_len = {(a, b): np.linalg.norm(vrm_rest_pos[b] - vrm_rest_pos[a])
                for a, b in PREVIEW_BONES if a in vrm_rest_pos and b in vrm_rest_pos}
    max_len_err = max(
        abs(np.linalg.norm(fp[b] - fp[a]) - L)
        for fp in frames for (a, b), L in rest_len.items() if a in fp and b in fp)
    print("  bone lengths preserved to %.2e m (rig stays rigid)" % max_len_err)
    print("  %-6s %8s %8s %8s %8s %8s %8s" % ("frame", "head.y", "hips.y", "Ltoes.y", "Rtoes.y", "Lhand.y", "Rhand.y"))
    for i in sample:
        fp = frames[i]
        print("  %-6d %8.3f %8.3f %8.3f %8.3f %8.3f %8.3f" % (
            i, fp["head"][1], fp["hips"][1], fp["leftToes"][1], fp["rightToes"][1],
            fp["leftHand"][1], fp["rightHand"][1]))
    # The decisive accuracy check: does the posed avatar point each bone the same way the source
    # motion does? For a (bone, tip) pair that is a direct SOMA parent/child, the retarget is
    # exact and the error must be ~0. Pairs that span a folded SOMA joint (a joint with no VRM
    # bone, e.g. Neck1 under upperChest) legitimately differ by that joint's bend.
    if npz["posed_joints"] is not None:
        posed = npz["posed_joints"]
        print("\n  bone direction vs source motion (deg, over all %d frames):" % T)
        worst_direct = 0.0
        rows = []
        for v in animated:
            tip = VRM_TIP.get(v)
            if tip is None or tip not in vrm_rest_pos or tip not in SOMA_TO_VRM:
                continue
            js, jt = JOINT_INDEX[SOMA_TO_VRM[v]], JOINT_INDEX[SOMA_TO_VRM[tip]]
            src = posed[:, jt] - posed[:, js]
            tgt = np.array([frames[i][tip] - frames[i][v] for i in range(T)])
            src /= np.linalg.norm(src, axis=1, keepdims=True)
            tgt /= np.linalg.norm(tgt, axis=1, keepdims=True)
            err = np.degrees(np.arccos(np.clip((src * tgt).sum(1), -1, 1)))
            direct = PARENT_INDEX[jt] == js
            rows.append((float(err.max()), v, direct))
            if direct:
                worst_direct = max(worst_direct, float(err.max()))
        for e, v, direct in sorted(rows, reverse=True)[:6]:
            print("    %-24s %6.2f  %s" % (v, e, "" if direct else "(spans a folded SOMA joint)"))
        checks.append(("source bone directions reproduced exactly where 1:1 (worst %.3f deg)"
                       % worst_direct, worst_direct < 0.05))
        print("  [%s] %s" % ("PASS" if checks[-1][1] else "FAIL", checks[-1][0]))
        if not checks[-1][1]:
            failed.append(checks[-1][0])

    lf = np.array([fp["leftToes"][1] for fp in frames])
    rf = np.array([fp["rightToes"][1] for fp in frames])
    hy = np.array([fp["head"][1] for fp in frames])
    hipy = np.array([fp["hips"][1] for fp in frames])
    ground = min(lf.min(), rf.min())
    print("  head above hips in every frame: %s" % bool((hy > hipy).all()))
    print("  toes never above hips: %s" % bool((lf < hipy).all() and (rf < hipy).all()))
    print("  toe lift range: L %.3f m, R %.3f m (lowest toe y=%.3f)" % (lf.max() - lf.min(), rf.max() - rf.min(), ground))
    if lf.std() > 1e-4 and rf.std() > 1e-4:
        corr = float(np.corrcoef(lf, rf)[0, 1])
        print("  L/R toe height correlation: %+.2f (negative = alternating gait)" % corr)
    lr_asym = abs(np.mean(lf) - np.mean(rf))
    print("  mean L/R toe height asymmetry: %.4f m" % lr_asym)
    travel = np.linalg.norm(frames[-1]["hips"][[0, 2]] - frames[0]["hips"][[0, 2]])
    print("  hips travel over clip: %.3f m (%.2f m/s)" % (travel, travel / max(times[-1], 1e-6)))

    if args.preview:
        write_preview([frames[i] for i in sample], args.preview)
        print("  wrote preview %s" % args.preview)

    print("\n%s" % ("ALL CHECKS PASSED" if not failed else "FAILED: " + "; ".join(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
