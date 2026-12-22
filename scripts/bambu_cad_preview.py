#!/usr/bin/env python3
"""Pure-stdlib CAD FDM printability linter, multi-view/cross-section PNG previewer, and SHA-256 receipt emitter."""

from __future__ import annotations

import argparse
import ast
import datetime
import fnmatch
import hashlib
import json
import math
import random
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bambu_hardware  # noqa: E402
import bambu_printers  # noqa: E402


DEFAULT_MIN_CHARACTER_HEIGHT_MM = 70.0
DEFAULT_Z_CONTACT_TOLERANCE_MM = 0.25
DEFAULT_NOZZLE_MM = 0.4
DEFAULT_OVERHANG_LIMIT_DEG = 45.0
DEFAULT_OVERHANG_MIN_AREA_MM2 = 25.0
DEFAULT_BED_MM = (256.0, 256.0, 256.0)
DEFAULT_WARP_AREA_PLA_MM2 = 20000.0
DEFAULT_WALL_PROBES = 2500

MATERIAL_SHRINK_FACTOR: Dict[str, float] = {
    "pla": 1.0,
    "pla-matte": 1.0,
    "pla-silk": 1.0,
    "pla-cf": 0.85,
    "petg-hf": 1.0,
    "petg": 1.0,
    "petg-cf": 0.9,
    "abs": 5.0,
    "asa": 5.0,
    "pc": 8.0,
    "pp": 8.0,
    "tpu": 1.0,
    "tpu-ams": 1.0,
    "pa-cf": 2.2,
    "paht-cf": 2.0,
    "pps-cf": 1.8,
    "ppa-cf": 2.0,
    "support-pla": 1.0,
}

RULE_LABELS: Dict[str, str] = {
    "solids": "not one piece",
    "mesh": "mesh has holes",
    "build_volume": "too big",
    "bed_exclude_zone": "hits cutter corner",
    "floating": "starts on air",
    "overhang": "steep slope",
    "min_wall": "thin wall",
    "hole_ceiling": "hole on air",
    "warp_risk": "corners lift",
    "stability": "tips over",
    "pin": "skinny pin",
    "character_scale": "too small",
    "bed_clip": "below bed",
    "hardware_height": "too tall for hardware",
    "profile_conflict": "conflicting rules",
    "collision": "parts overlap",
    "clearance": "too close",
    "occlusion": "blocks view",
}

PAINT_CODE_TO_SLOT = {code: slot for slot, code in bambu_printers.SLOT_TO_PAINT_CODE.items()}
DEFAULT_SLOT_RGB = {
    1: (230, 230, 230),
    2: (220, 60, 60),
    3: (45, 95, 220),
    4: (245, 200, 45),
    5: (40, 165, 90),
    6: (240, 130, 40),
    7: (140, 70, 200),
    8: (40, 40, 40),
}
PROD_NS = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}"
NPY_DTYPE_MAP = {
    "f4": "f",
    "f8": "d",
    "i1": "b",
    "u1": "B",
    "i2": "h",
    "u2": "H",
    "i4": "i",
    "u4": "I",
    "i8": "q",
    "u8": "Q",
}

# Compact 5x7 bitmap glyphs for panel labels (pure stdlib, no Pillow required).
_FONT_5X7: Dict[str, Tuple[int, ...]] = {
    "A": (0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "B": (0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E),
    "C": (0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E),
    "D": (0x1E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x1E),
    "E": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F),
    "F": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10),
    "G": (0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0F),
    "H": (0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "I": (0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "J": (0x07, 0x02, 0x02, 0x02, 0x12, 0x12, 0x0C),
    "K": (0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11),
    "L": (0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F),
    "M": (0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11),
    "N": (0x11, 0x19, 0x15, 0x13, 0x11, 0x11, 0x11),
    "O": (0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "P": (0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10),
    "Q": (0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D),
    "R": (0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11),
    "S": (0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E),
    "T": (0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "U": (0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "V": (0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04),
    "W": (0x11, 0x11, 0x11, 0x15, 0x15, 0x1B, 0x11),
    "X": (0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11),
    "Y": (0x11, 0x11, 0x0A, 0x04, 0x04, 0x04, 0x04),
    "Z": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F),
    "0": (0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E),
    "1": (0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "2": (0x0E, 0x11, 0x01, 0x06, 0x08, 0x10, 0x1F),
    "3": (0x1E, 0x01, 0x01, 0x0E, 0x01, 0x01, 0x1E),
    "4": (0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02),
    "5": (0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E),
    "6": (0x0E, 0x10, 0x1E, 0x11, 0x11, 0x11, 0x0E),
    "7": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08),
    "8": (0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E),
    "9": (0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C),
    "/": (0x01, 0x02, 0x02, 0x04, 0x08, 0x08, 0x10),
    ":": (0x00, 0x04, 0x04, 0x00, 0x04, 0x04, 0x00),
    ".": (0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C),
    "-": (0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00),
    "=": (0x00, 0x00, 0x1F, 0x00, 0x1F, 0x00, 0x00),
    "_": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x1F),
    " ": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00),
}


@dataclass(frozen=True)
class Finding:
    """Dual-audience geometric printability finding."""

    rule: str
    severity: str  # "fail" or "warn"
    message: str
    plain: str
    value: Optional[float] = None
    where: Optional[Tuple[float, float, float]] = None
    object_name: Optional[str] = None

    @property
    def label(self) -> str:
        return RULE_LABELS.get(self.rule, self.rule)

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "rule": self.rule,
            "severity": self.severity,
            "label": self.label,
            "message": self.message,
            "plain": self.plain,
        }
        if self.value is not None:
            out["value"] = round(float(self.value), 3)
        if self.where is not None:
            out["where"] = [round(float(v), 2) for v in self.where]
        if self.object_name is not None:
            out["object_name"] = self.object_name
        return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _hex_to_rgb(hex_str: str, fallback: Tuple[int, int, int]) -> Tuple[int, int, int]:
    cleaned = str(hex_str or "").strip().lstrip("#")
    if len(cleaned) >= 6:
        cleaned = cleaned[:6]
        try:
            return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
        except ValueError:
            return fallback
    return fallback


def _parse_transform(text: Optional[str]) -> Tuple[float, ...]:
    if not text:
        return (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
    vals = [float(x) for x in text.strip().split()]
    if len(vals) != 12:
        return (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
    return tuple(vals)


def _apply_transform(
    verts: Sequence[Tuple[float, float, float]],
    matrix: Tuple[float, ...],
) -> List[Tuple[float, float, float]]:
    m0, m1, m2, m3, m4, m5, m6, m7, m8, m9, m10, m11 = matrix
    return [
        (
            x * m0 + y * m3 + z * m6 + m9,
            x * m1 + y * m4 + z * m7 + m10,
            x * m2 + y * m5 + z * m8 + m11,
        )
        for x, y, z in verts
    ]


def _compose_transforms(inner: Tuple[float, ...], outer: Tuple[float, ...]) -> Tuple[float, ...]:
    """Compose 3MF row-vector affine transforms: first apply inner, then outer."""
    a = [
        [inner[0], inner[1], inner[2], 0.0],
        [inner[3], inner[4], inner[5], 0.0],
        [inner[6], inner[7], inner[8], 0.0],
        [inner[9], inner[10], inner[11], 1.0],
    ]
    b = [
        [outer[0], outer[1], outer[2], 0.0],
        [outer[3], outer[4], outer[5], 0.0],
        [outer[6], outer[7], outer[8], 0.0],
        [outer[9], outer[10], outer[11], 1.0],
    ]
    res = [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
    return (
        res[0][0], res[0][1], res[0][2],
        res[1][0], res[1][1], res[1][2],
        res[2][0], res[2][1], res[2][2],
        res[3][0], res[3][1], res[3][2],
    )


def _parse_stl(path: Path) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]]]:
    raw = path.read_bytes()
    vert_index: Dict[Tuple[float, float, float], int] = {}
    verts: List[Tuple[float, float, float]] = []
    faces: List[Tuple[int, int, int]] = []

    def add_v(x: float, y: float, z: float) -> int:
        key = (round(x, 6), round(y, 6), round(z, 6))
        idx = vert_index.get(key)
        if idx is None:
            idx = len(verts)
            vert_index[key] = idx
            verts.append(key)
        return idx

    is_binary = False
    if len(raw) >= 84:
        tri_count = struct.unpack("<I", raw[80:84])[0]
        if 84 + tri_count * 50 == len(raw):
            is_binary = True

    if is_binary:
        tri_count = struct.unpack("<I", raw[80:84])[0]
        offset = 84
        for _ in range(tri_count):
            vals = struct.unpack_from("<12fH", raw, offset)
            offset += 50
            faces.append(
                (
                    add_v(vals[3], vals[4], vals[5]),
                    add_v(vals[6], vals[7], vals[8]),
                    add_v(vals[9], vals[10], vals[11]),
                )
            )
    else:
        text = raw.decode("utf-8", errors="replace")
        tri: List[int] = []
        for line in text.splitlines():
            parts = line.strip().split()
            if len(parts) == 4 and parts[0].lower() == "vertex":
                tri.append(add_v(float(parts[1]), float(parts[2]), float(parts[3])))
                if len(tri) == 3:
                    faces.append((tri[0], tri[1], tri[2]))
                    tri = []
    return verts, faces


def _read_npy_bytes(raw: bytes) -> Tuple[Tuple[int, ...], List[Any]]:
    """Decode a 1D or 2D .npy binary buffer using Python stdlib only."""
    if len(raw) < 10 or raw[:6] != b"\x93NUMPY":
        raise ValueError("Invalid NPY header magic")
    major = raw[6]
    if major == 1:
        header_len = struct.unpack("<H", raw[8:10])[0]
        data_offset = 10 + header_len
        header_bytes = raw[10:data_offset]
    elif major in (2, 3):
        header_len = struct.unpack("<I", raw[8:12])[0]
        data_offset = 12 + header_len
        header_bytes = raw[12:data_offset]
    else:
        raise ValueError(f"Unsupported NPY format version {major}")
    meta = ast.literal_eval(header_bytes.decode("latin1").strip())
    descr = str(meta["descr"])
    fortran_order = bool(meta.get("fortran_order", False))
    shape = tuple(int(d) for d in meta["shape"])

    endian = "<"
    if descr[0] in ("<", ">", "="):
        endian = descr[0]
        type_key = descr[1:]
    elif descr[0] == "|":
        type_key = descr[1:]
    else:
        type_key = descr
    if type_key not in NPY_DTYPE_MAP:
        raise ValueError(f"Unsupported NPY dtype {descr!r}")
    fmt_char = NPY_DTYPE_MAP[type_key]
    total = 1
    for dim in shape:
        total *= dim
    flat = list(struct.unpack_from(f"{endian}{total}{fmt_char}", raw, data_offset))
    if len(shape) == 1:
        return shape, flat
    if len(shape) == 2:
        rows, cols = shape
        if fortran_order:
            return shape, [tuple(flat[r + c * rows] for c in range(cols)) for r in range(rows)]
        return shape, [tuple(flat[r * cols : (r + 1) * cols]) for r in range(rows)]
    raise ValueError(f"Expected 1D or 2D NPY array, got shape {shape}")


def _parse_npz(path: Path) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]], Optional[List[int]]]:
    """Load vertices, faces, and optional 0-based tri_colors from .npz using Python stdlib only."""
    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        if "vertices.npy" not in names or "faces.npy" not in names:
            raise ValueError(f"{path.name} must contain vertices.npy and faces.npy")
        _, v_rows = _read_npy_bytes(zf.read("vertices.npy"))
        _, f_rows = _read_npy_bytes(zf.read("faces.npy"))
        verts = [(float(v[0]), float(v[1]), float(v[2])) for v in v_rows]
        faces = [(int(f[0]), int(f[1]), int(f[2])) for f in f_rows]
        tri_colors: Optional[List[int]] = None
        if "tri_colors.npy" in names:
            _, c_vals = _read_npy_bytes(zf.read("tri_colors.npy"))
            tri_colors = [int(c) for c in c_vals]
    return verts, faces, tri_colors


def _weld_vertices(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    decimals: int = 4,
) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]]]:
    """Quantize and weld coincident vertices and drop degenerate faces."""
    pos_map: Dict[Tuple[float, float, float], int] = {}
    welded_verts: List[Tuple[float, float, float]] = []
    v_remap: List[int] = []
    for x, y, z in verts:
        key = (round(x, decimals), round(y, decimals), round(z, decimals))
        idx = pos_map.get(key)
        if idx is None:
            idx = len(welded_verts)
            pos_map[key] = idx
            welded_verts.append((float(x), float(y), float(z)))
        v_remap.append(idx)

    welded_faces: List[Tuple[int, int, int]] = []
    n_verts = len(v_remap)
    for a, b, c in faces:
        if a >= n_verts or b >= n_verts or c >= n_verts:
            continue
        ia, ib, ic = v_remap[a], v_remap[b], v_remap[c]
        if ia == ib or ib == ic or ic == ia:
            continue
        welded_faces.append((ia, ib, ic))
    return welded_verts, welded_faces


def _check_part_manifold(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
) -> Dict[str, Any]:
    """Check watertightness / 2-manifold edge invariant using quantized vertex positions."""
    if len(faces) < 4:
        return {"is_watertight": False, "open_edges": len(faces) * 3, "non_manifold_edges": 0}

    _, welded_faces = _weld_vertices(verts, faces, decimals=4)
    edge_counts: Counter = Counter()
    for ia, ib, ic in welded_faces:
        for u, v in ((ia, ib), (ib, ic), (ic, ia)):
            edge = (u, v) if u < v else (v, u)
            edge_counts[edge] += 1

    open_edges = sum(1 for cnt in edge_counts.values() if cnt == 1)
    non_manifold_edges = sum(1 for cnt in edge_counts.values() if cnt > 2)
    return {
        "is_watertight": open_edges == 0 and non_manifold_edges == 0 and len(edge_counts) >= 6,
        "open_edges": open_edges,
        "non_manifold_edges": non_manifold_edges,
    }


def _face_geom(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
) -> Tuple[List[Tuple[float, float, float]], List[float], List[Tuple[float, float, float]], float]:
    """Compute per-face unit normals, areas, centroids, and signed volume (flipping normals if mesh is inverted)."""
    normals: List[Tuple[float, float, float]] = []
    areas: List[float] = []
    centroids: List[Tuple[float, float, float]] = []
    signed_vol6 = 0.0

    for a, b, c in faces:
        ax, ay, az = verts[a]
        bx, by, bz = verts[b]
        cx, cy, cz = verts[c]
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        mag = math.sqrt(nx * nx + ny * ny + nz * nz)
        area = 0.5 * mag
        if mag > 1e-12:
            normals.append((nx / mag, ny / mag, nz / mag))
        else:
            normals.append((0.0, 0.0, 0.0))
        areas.append(area)
        centroids.append(((ax + bx + cx) / 3.0, (ay + by + cy) / 3.0, (az + bz + cz) / 3.0))
        signed_vol6 += ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)

    volume = signed_vol6 / 6.0
    if volume < -1e-6:
        normals = [(-nx, -ny, -nz) for nx, ny, nz in normals]
        volume = -volume
    return normals, areas, centroids, volume


def _check_connected_solids(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    object_name: str,
    multi_part: bool = False,
) -> List[Finding]:
    """Detect disconnected shells within a mesh part."""
    wverts, wfaces = _weld_vertices(verts, faces, decimals=4)
    if not wfaces:
        return []
    vert_to_faces: Dict[int, List[int]] = defaultdict(list)
    for fi, (a, b, c) in enumerate(wfaces):
        vert_to_faces[a].append(fi)
        vert_to_faces[b].append(fi)
        vert_to_faces[c].append(fi)

    visited = [False] * len(wfaces)
    raw_components: List[Tuple[float, int, Tuple[float, float, float]]] = []
    for start in range(len(wfaces)):
        if visited[start]:
            continue
        q = deque([start])
        visited[start] = True
        comp_faces: List[int] = []
        while q:
            fi = q.popleft()
            comp_faces.append(fi)
            for v in wfaces[fi]:
                for nb in vert_to_faces[v]:
                    if not visited[nb]:
                        visited[nb] = True
                        q.append(nb)
        vol6 = 0.0
        cx = cy = cz = 0.0
        for fi in comp_faces:
            a, b, c = wfaces[fi]
            ax, ay, az = wverts[a]
            bx, by, bz = wverts[b]
            cx_v, cy_v, cz_v = wverts[c]
            vol6 += ax * (by * cz_v - bz * cy_v) + ay * (bz * cx_v - bx * cz_v) + az * (bx * cy_v - by * cx_v)
            cx += (ax + bx + cx_v) / 3.0
            cy += (ay + by + cy_v) / 3.0
            cz += (az + bz + cz_v) / 3.0
        vol = vol6 / 6.0
        n_f = max(len(comp_faces), 1)
        raw_components.append((vol, len(comp_faces), (cx / n_f, cy / n_f, cz / n_f)))

    # If the overall mesh has inverted winding (negative total signed volume), flip signs before cavity filtering.
    total_signed = sum(item[0] for item in raw_components)
    sign = -1.0 if total_signed < -1e-6 else 1.0
    components = [
        (abs(vol), cnt, ctr)
        for vol, cnt, ctr in raw_components
        if vol * sign >= -1e-3
    ]

    if len(components) <= 1:
        return []
    components.sort(key=lambda item: (-item[0], -item[1]))
    largest_vol = components[0][0]
    stray_vol, _, stray_center = components[-1]
    severity = "warn" if multi_part else "fail"
    return [
        Finding(
            rule="solids",
            severity=severity,
            message=(
                f"Object {object_name} contains {len(components)} separate disconnected shells "
                f"(largest {largest_vol:.1f}mm3, smallest {stray_vol:.1f}mm3). Overlap touching features so they union cleanly."
            ),
            plain=f"this came out as {len(components)} separate pieces instead of one solid part",
            value=float(len(components)),
            where=stray_center,
            object_name=object_name,
        )
    ]


def printer_nozzle_volumes(
    printer: bambu_printers.PrinterProfile,
) -> List[Tuple[float, float, float]]:
    """Return each physical nozzle's printable envelope (x_span, bed_y, max_z)."""
    return [(n.x_range[1] - n.x_range[0], printer.bed_mm[1], n.max_z) for n in printer.nozzles]


def printer_build_volumes(
    printer: bambu_printers.PrinterProfile,
) -> Tuple[Tuple[float, float, float], Optional[Tuple[float, float, float]]]:
    """Return (largest volume one nozzle can print, volume every nozzle can reach or None if single-nozzle)."""
    volumes = printer_nozzle_volumes(printer)
    largest = max(volumes, key=lambda v: (v[0] * v[1] * v[2]))
    if not printer.is_multi_nozzle:
        return largest, None
    shared = bambu_printers.reach(printer)
    return largest, (shared["x_max"] - shared["x_min"], shared["y_max"] - shared["y_min"], shared["z_max"])


def _point_in_tri_2d(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
    cx: float,
    cy: float,
) -> bool:
    eps = 1e-9
    d1 = (px - bx) * (ay - by) - (ax - bx) * (py - by)
    d2 = (px - cx) * (by - cy) - (bx - cx) * (py - cy)
    d3 = (px - ax) * (cy - ay) - (cx - ax) * (py - ay)
    has_neg = (d1 < -eps) or (d2 < -eps) or (d3 < -eps)
    has_pos = (d1 > eps) or (d2 > eps) or (d3 > eps)
    return not (has_neg and has_pos)


def _seg_intersects_aabb_2d(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    zx0: float,
    zy0: float,
    zx1: float,
    zy1: float,
) -> bool:
    """Liang-Barsky 2D segment vs open-interior AABB overlap test (touching only on boundary does not count)."""
    dx = x1 - x0
    dy = y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - zx0), (dx, zx1 - x0), (-dy, y0 - zy0), (dy, zy1 - y0)):
        if abs(p) < 1e-12:
            if q <= 1e-6:
                return False
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return False
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return False
                if r < t1:
                    t1 = r
    return t1 - t0 > 1e-6


def mesh_overlaps_xy_zone(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    zone: Tuple[float, float, float, float],
) -> bool:
    """Return True iff any triangle's XY projection strictly overlaps the 2D keepout rectangle."""
    zx0, zy0, zx1, zy1 = zone
    eps = 1e-6
    corners = (
        (zx0 + eps, zy0 + eps),
        (zx1 - eps, zy0 + eps),
        (zx1 - eps, zy1 - eps),
        (zx0 + eps, zy1 - eps),
        ((zx0 + zx1) * 0.5, (zy0 + zy1) * 0.5),
    )
    for a, b, c in faces:
        ax, ay = verts[a][0], verts[a][1]
        bx, by = verts[b][0], verts[b][1]
        cx, cy = verts[c][0], verts[c][1]
        if max(ax, bx, cx) <= zx0 + eps or min(ax, bx, cx) >= zx1 - eps:
            continue
        if max(ay, by, cy) <= zy0 + eps or min(ay, by, cy) >= zy1 - eps:
            continue
        # 1. Any vertex strictly inside the keepout zone
        for vx, vy in ((ax, ay), (bx, by), (cx, cy)):
            if zx0 + eps < vx < zx1 - eps and zy0 + eps < vy < zy1 - eps:
                return True
        # 2. Any keepout corner or center inside the 2D triangle
        for px, py in corners:
            if _point_in_tri_2d(px, py, ax, ay, bx, by, cx, cy):
                return True
        # 3. Any triangle edge cuts through the interior of the keepout zone
        if (
            _seg_intersects_aabb_2d(ax, ay, bx, by, zx0, zy0, zx1, zy1)
            or _seg_intersects_aabb_2d(bx, by, cx, cy, zx0, zy0, zx1, zy1)
            or _seg_intersects_aabb_2d(cx, cy, ax, ay, zx0, zy0, zx1, zy1)
        ):
            return True
    return False


def _fits_volume(size_mm: Sequence[float], volume_mm: Tuple[float, float, float]) -> bool:
    sx, sy, sz = float(size_mm[0]), float(size_mm[1]), float(size_mm[2])
    bx, by, bz = volume_mm
    fits_xy = (sx <= bx + 1e-3 and sy <= by + 1e-3) or (sy <= bx + 1e-3 and sx <= by + 1e-3)
    return fits_xy and sz <= bz + 1e-3


def _check_build_volume(
    size_mm: Sequence[float],
    bed_mm: Tuple[float, float, float],
    object_name: str,
    shared_mm: Optional[Tuple[float, float, float]] = None,
    nozzle_volumes: Optional[Sequence[Tuple[float, float, float]]] = None,
) -> List[Finding]:
    """Check whether object extents fit inside the configured build volume (allowing 90-deg XY rotation).

    On multi-nozzle printers `nozzle_volumes` lists each physical nozzle's envelope independently so a tall
    narrow part (e.g. 20x20x322mm on H2C right nozzle) passes while a part exceeding every single nozzle
    fails. `shared_mm` is the smaller volume every nozzle can reach.
    """
    sx, sy, sz = float(size_mm[0]), float(size_mm[1]), float(size_mm[2])
    bx, by, bz = bed_mm
    candidates = list(nozzle_volumes) if nozzle_volumes else [bed_mm]
    if any(_fits_volume(size_mm, vol) for vol in candidates):
        if shared_mm is None or _fits_volume(size_mm, shared_mm):
            return []
        return [
            Finding(
                rule="build_volume",
                severity="warn",
                message=(
                    f"Object {object_name} ({sx:.1f} x {sy:.1f} x {sz:.1f}mm) exceeds the "
                    f"{shared_mm[0]:.0f} x {shared_mm[1]:.0f} x {shared_mm[2]:.0f}mm volume every nozzle can reach; "
                    "it can only print from one nozzle, so all of its filaments must be loaded on that nozzle."
                ),
                plain=f"this part ({sx:.0f} x {sy:.0f} x {sz:.0f}mm) is too big to print with both nozzles",
                value=max(sx, sy, sz),
                object_name=object_name,
            )
        ]
    return [
        Finding(
            rule="build_volume",
            severity="fail",
            message=(
                f"Object {object_name} ({sx:.1f} x {sy:.1f} x {sz:.1f}mm) exceeds the "
                f"{bx:.0f} x {by:.0f} x {bz:.0f}mm build volume."
            ),
            plain=f"this part ({sx:.0f} x {sy:.0f} x {sz:.0f}mm) is too big for the print bed",
            value=max(sx, sy, sz),
            object_name=object_name,
        )
    ]


def _check_overhang(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    normals: Sequence[Tuple[float, float, float]],
    areas: Sequence[float],
    centroids: Sequence[Tuple[float, float, float]],
    bed_z: float,
    overhang_limit_deg: float,
    object_name: str,
) -> List[Finding]:
    """Sum area of downward-facing triangles above the bed steeper than overhang_limit_deg."""
    # Angle from horizontal is 90 - overhang_limit_deg; downward normal component -nz > cos(90 - limit) = sin(limit).
    # Wait: a horizontal ceiling has nz = -1 (90 deg from vertical, 0 deg from horizontal).
    # A 45 deg overhang has nz = -cos(45) = -0.707. Steeper (closer to flat) has -nz > cos(90 - limit) = sin(limit).
    # Example: limit=45 -> threshold=cos(45)=0.707; limit=60 (more permissive, steeper allowed) -> threshold=sin(60)=0.866.
    threshold = math.cos(math.radians(90.0 - overhang_limit_deg))
    steep_area = 0.0
    worst_area = -1.0
    worst_center: Optional[Tuple[float, float, float]] = None

    for fi, (a, b, c) in enumerate(faces):
        downward = -normals[fi][2]
        if downward <= threshold:
            continue
        max_z = max(verts[a][2], verts[b][2], verts[c][2])
        if max_z <= bed_z + 0.05:
            continue
        area = areas[fi]
        steep_area += area
        if area > worst_area:
            worst_area = area
            worst_center = centroids[fi]

    if steep_area < DEFAULT_OVERHANG_MIN_AREA_MM2:
        return []
    return [
        Finding(
            rule="overhang",
            severity="warn",
            message=(
                f"Object {object_name} has {steep_area:.1f}mm2 facing downward steeper than "
                f"{overhang_limit_deg:.0f} deg above the bed; add a 45-deg corbel, reorient, or enable supports."
            ),
            plain="parts of this overhang air and will need supports or a 45-degree sloped underside",
            value=steep_area,
            where=worst_center,
            object_name=object_name,
        )
    ]


def _ray_hits_triangle(
    ox: float,
    oy: float,
    oz: float,
    dx: float,
    dy: float,
    dz: float,
    v0: Tuple[float, float, float],
    v1: Tuple[float, float, float],
    v2: Tuple[float, float, float],
) -> Optional[float]:
    """Moller-Trumbore ray-triangle intersection returning positive distance t or None."""
    e1x, e1y, e1z = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
    e2x, e2y, e2z = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
    px = dy * e2z - dz * e2y
    py = dz * e2x - dx * e2z
    pz = dx * e2y - dy * e2x
    det = e1x * px + e1y * py + e1z * pz
    if abs(det) < 1e-12:
        return None
    inv_det = 1.0 / det
    sx, sy, sz = ox - v0[0], oy - v0[1], oz - v0[2]
    u = (sx * px + sy * py + sz * pz) * inv_det
    if u < 0.0 or u > 1.0:
        return None
    qx = sy * e1z - sz * e1y
    qy = sz * e1x - sx * e1z
    qz = sx * e1y - sy * e1x
    v = (dx * qx + dy * qy + dz * qz) * inv_det
    if v < 0.0 or u + v > 1.0:
        return None
    t = (e2x * qx + e2y * qy + e2z * qz) * inv_det
    return t if t > 0.0 else None


def _check_floating_regions(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    bed_z: float,
    z_tolerance_mm: float,
    object_name: str,
) -> List[Finding]:
    """Detect local Z-minimum plateaus starting strictly above the bed with only air underneath."""
    wverts, wfaces = _weld_vertices(verts, faces, decimals=4)
    if not wfaces:
        return []
    wnormals, _, wcentroids, _ = _face_geom(wverts, wfaces)
    adj: Dict[int, set] = defaultdict(set)
    vert_faces: Dict[int, List[int]] = defaultdict(list)
    for fi, (a, b, c) in enumerate(wfaces):
        adj[a].add(b)
        adj[a].add(c)
        adj[b].add(a)
        adj[b].add(c)
        adj[c].add(a)
        adj[c].add(b)
        vert_faces[a].append(fi)
        vert_faces[b].append(fi)
        vert_faces[c].append(fi)

    z_eps = 0.05
    visited = [False] * len(wverts)
    findings: List[Finding] = []
    for start in range(len(wverts)):
        if visited[start] or start not in adj:
            continue
        z0 = wverts[start][2]
        if z0 <= bed_z + z_tolerance_mm:
            continue
        # BFS over flat-Z plateau at z0
        plateau: List[int] = []
        q = deque([start])
        visited[start] = True
        is_local_min = True
        while q:
            u = q.popleft()
            plateau.append(u)
            for nb in adj[u]:
                z_nb = wverts[nb][2]
                if z_nb < z0 - z_eps:
                    is_local_min = False
                elif abs(z_nb - z0) <= z_eps and not visited[nb]:
                    visited[nb] = True
                    q.append(nb)
        if not is_local_min or not plateau:
            continue

        # Identify flat horizontal faces belonging to this plateau.
        # An upward-facing plateau (nz > 0.5) is a top-opening blind pocket / tray floor sitting on solid material.
        plateau_set = set(plateau)
        down_face_pts: List[Tuple[float, float, float]] = []
        up_face_count = 0
        for u in plateau:
            for fi in vert_faces[u]:
                a, b, c = wfaces[fi]
                if a in plateau_set and b in plateau_set and c in plateau_set:
                    if wnormals[fi][2] > 0.5:
                        up_face_count += 1
                    elif wnormals[fi][2] < -0.5:
                        down_face_pts.append(wcentroids[fi])

        if up_face_count > 0 and not down_face_pts:
            continue

        # Pick an on-surface probe point (prefer an actual downward face centroid so rings don't probe their hole)
        if down_face_pts:
            px, py, pz = down_face_pts[0]
        else:
            px, py, pz = wverts[plateau[0]]

        # Cast a -Z ray from slightly below the plateau; an odd hit count means the point below is INSIDE solid plastic
        # (e.g. floor of a blind pocket/tray), and a hit within 0.25mm means direct support below.
        hit_count = 0
        supported_directly = False
        # Tiny deterministic XY jitter avoids hitting shared triangle edges directly
        ox, oy, oz = px + 1.37e-4, py + 2.11e-4, pz - 0.02
        for a, b, c in wfaces:
            v0, v1, v2 = wverts[a], wverts[b], wverts[c]
            if min(v0[2], v1[2], v2[2]) > oz:
                continue
            if max(v0[0], v1[0], v2[0]) < ox - 1e-4 or min(v0[0], v1[0], v2[0]) > ox + 1e-4:
                continue
            if max(v0[1], v1[1], v2[1]) < oy - 1e-4 or min(v0[1], v1[1], v2[1]) > oy + 1e-4:
                continue
            hit = _ray_hits_triangle(ox, oy, oz, 0.0, 0.0, -1.0, v0, v1, v2)
            if hit is not None:
                hit_count += 1
                if hit < 0.25:
                    supported_directly = True
        if supported_directly or (hit_count % 2 == 1):
            continue

        cx = sum(wverts[u][0] for u in plateau) / len(plateau)
        cy = sum(wverts[u][1] for u in plateau) / len(plateau)
        cz = sum(wverts[u][2] for u in plateau) / len(plateau)
        findings.append(
            Finding(
                rule="floating",
                severity="fail",
                message=(
                    f"Object {object_name} has a floating region starting in mid-air at Z={cz:.2f}mm "
                    f"(above bed Z={bed_z:.2f}mm) with nothing underneath."
                ),
                plain=f"part of this starts in mid-air at {cz:.1f}mm above the bed with nothing under it",
                value=cz - bed_z,
                where=(cx, cy, cz),
                object_name=object_name,
            )
        )
        break
    return findings


def _check_min_wall(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    normals: Sequence[Tuple[float, float, float]],
    areas: Sequence[float],
    centroids: Sequence[Tuple[float, float, float]],
    min_wall_mm: float,
    object_name: str,
) -> List[Finding]:
    """Cast inward-normal rays from face centroids against opposing near-parallel faces using a 3D spatial grid."""
    if min_wall_mm <= 0.0 or not faces:
        return []

    cell = max(2.0, 2.0 * min_wall_mm)
    inv_cell = 1.0 / cell
    grid: Dict[Tuple[int, int, int], List[int]] = defaultdict(list)
    large_faces: List[int] = []
    valid_probes: List[int] = []

    for fi, (a, b, c) in enumerate(faces):
        if areas[fi] <= 1e-6:
            continue
        valid_probes.append(fi)
        v0, v1, v2 = verts[a], verts[b], verts[c]
        ix0 = int(math.floor((min(v0[0], v1[0], v2[0]) - min_wall_mm) * inv_cell))
        iy0 = int(math.floor((min(v0[1], v1[1], v2[1]) - min_wall_mm) * inv_cell))
        iz0 = int(math.floor((min(v0[2], v1[2], v2[2]) - min_wall_mm) * inv_cell))
        ix1 = int(math.floor((max(v0[0], v1[0], v2[0]) + min_wall_mm) * inv_cell))
        iy1 = int(math.floor((max(v0[1], v1[1], v2[1]) + min_wall_mm) * inv_cell))
        iz1 = int(math.floor((max(v0[2], v1[2], v2[2]) + min_wall_mm) * inv_cell))
        span = (ix1 - ix0 + 1) * (iy1 - iy0 + 1) * (iz1 - iz0 + 1)
        if span > 256:
            large_faces.append(fi)
        else:
            for gx in range(ix0, ix1 + 1):
                for gy in range(iy0, iy1 + 1):
                    for gz in range(iz0, iz1 + 1):
                        grid[(gx, gy, gz)].append(fi)

    if len(valid_probes) > DEFAULT_WALL_PROBES:
        rng = random.Random(0)
        valid_probes = rng.sample(valid_probes, DEFAULT_WALL_PROBES)

    min_hit_floor = min_wall_mm * 0.01
    limit = min_wall_mm * 0.95 - 1e-3
    thinnest = math.inf
    worst_where: Optional[Tuple[float, float, float]] = None

    for pi in valid_probes:
        ox, oy, oz = centroids[pi]
        nx, ny, nz = normals[pi]
        dx, dy, dz = -nx, -ny, -nz
        key = (
            int(math.floor(ox * inv_cell)),
            int(math.floor(oy * inv_cell)),
            int(math.floor(oz * inv_cell)),
        )
        candidates = grid.get(key)
        if not candidates and not large_faces:
            continue
        for fi in (candidates or ()) if not large_faces else (*(candidates or ()), *large_faces):
            if fi == pi:
                continue
            fn = normals[fi]
            # Opposing near-parallel wall: outward normal of opposite wall points along inward ray.
            if fn[0] * dx + fn[1] * dy + fn[2] * dz <= 0.90:
                continue
            a, b, c = faces[fi]
            dist = _ray_hits_triangle(ox, oy, oz, dx, dy, dz, verts[a], verts[b], verts[c])
            if dist is not None and min_hit_floor < dist < thinnest:
                thinnest = dist
                worst_where = (ox, oy, oz)

    if thinnest >= limit:
        return []
    return [
        Finding(
            rule="min_wall",
            severity="warn",
            message=(
                f"Object {object_name} has a {thinnest:.2f}mm wall section, under the {min_wall_mm:.2f}mm "
                f"minimum reliable wall thickness for this nozzle."
            ),
            plain=f"a wall is only {thinnest:.2f}mm thick and may print weak or leave gaps",
            value=thinnest,
            where=worst_where,
            object_name=object_name,
        )
    ]


def _check_hole_ceiling(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    bed_z: float,
    object_name: str,
) -> List[Finding]:
    """Detect flat downward ceilings above the bed containing an inner hole opening upward (prints rim on air)."""
    wverts, wfaces = _weld_vertices(verts, faces, decimals=4)
    if not wfaces:
        return []
    normals, _, _, _ = _face_geom(wverts, wfaces)

    # Map undirected edge -> incident faces across the whole mesh
    all_edge_faces: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    down_faces: List[int] = []
    for fi, (a, b, c) in enumerate(wfaces):
        for u, v in ((a, b), (b, c), (c, a)):
            all_edge_faces[(u, v) if u < v else (v, u)].append(fi)
        if normals[fi][2] < -0.97:
            z_min = min(wverts[a][2], wverts[b][2], wverts[c][2])
            z_max = max(wverts[a][2], wverts[b][2], wverts[c][2])
            if z_min > bed_z + 0.05 and (z_max - z_min) <= 0.05:
                down_faces.append(fi)

    if not down_faces:
        return []

    down_set = set(down_faces)
    visited: set = set()
    findings: List[Finding] = []

    for start in down_faces:
        if start in visited:
            continue
        z_plane = wverts[wfaces[start][0]][2]
        patch: List[int] = []
        q = deque([start])
        visited.add(start)
        while q:
            fi = q.popleft()
            patch.append(fi)
            a, b, c = wfaces[fi]
            for u, v in ((a, b), (b, c), (c, a)):
                e = (u, v) if u < v else (v, u)
                for nb in all_edge_faces[e]:
                    if nb in down_set and nb not in visited:
                        if abs(wverts[wfaces[nb][0]][2] - z_plane) <= 0.05:
                            visited.add(nb)
                            q.append(nb)

        # Boundary edges of this flat downward patch
        patch_set = set(patch)
        patch_edge_count: Counter = Counter()
        for fi in patch:
            a, b, c = wfaces[fi]
            for u, v in ((a, b), (b, c), (c, a)):
                patch_edge_count[(u, v) if u < v else (v, u)] += 1
        boundary_edges = [e for e, cnt in patch_edge_count.items() if cnt == 1]
        if len(boundary_edges) < 6:
            continue

        # Connected components of boundary edges -> loops
        b_adj: Dict[int, List[Tuple[int, Tuple[int, int]]]] = defaultdict(list)
        for e in boundary_edges:
            u, v = e
            b_adj[u].append((v, e))
            b_adj[v].append((u, e))

        seen_v: set = set()
        loops: List[Tuple[float, List[int], List[Tuple[int, int]]]] = []
        for v_start in list(b_adj.keys()):
            if v_start in seen_v:
                continue
            lv: List[int] = []
            le: set = set()
            lq = deque([v_start])
            seen_v.add(v_start)
            while lq:
                u = lq.popleft()
                lv.append(u)
                for nb, e in b_adj[u]:
                    le.add(e)
                    if nb not in seen_v:
                        seen_v.add(nb)
                        lq.append(nb)
            xs = [wverts[u][0] for u in lv]
            ys = [wverts[u][1] for u in lv]
            span = max(max(xs) - min(xs), max(ys) - min(ys))
            loops.append((span, lv, list(le)))

        if len(loops) < 2:
            continue
        loops.sort(key=lambda item: -item[0])

        # Inspect inner loops (all loops smaller than the outer boundary loop)
        for span, lv, le in loops[1:]:
            if span < 0.5:
                continue
            up_neighbors = 0
            down_neighbors = 0
            for e in le:
                for fi in all_edge_faces[e]:
                    if fi in patch_set:
                        continue
                    a, b, c = wfaces[fi]
                    zs = (wverts[a][2], wverts[b][2], wverts[c][2])
                    if max(zs) > z_plane + 0.05:
                        up_neighbors += 1
                    if min(zs) < z_plane - 0.05:
                        down_neighbors += 1
            # A hole rising up through the ceiling has wall faces going UP (+Z), not a pillar going DOWN (-Z).
            if up_neighbors > 0 and down_neighbors == 0:
                cx = sum(wverts[u][0] for u in lv) / len(lv)
                cy = sum(wverts[u][1] for u in lv) / len(lv)
                findings.append(
                    Finding(
                        rule="hole_ceiling",
                        severity="warn",
                        message=(
                            f"Object {object_name} has a {span:.1f}mm hole starting on a bridged ceiling "
                            f"at Z={z_plane:.2f}mm; use 2 sacrificial bridge layers (counterbore steps) so the rim does not print on air."
                        ),
                        plain=f"a {span:.1f}mm hole starts in mid-air over an open pocket underneath it",
                        value=span,
                        where=(cx, cy, z_plane),
                        object_name=object_name,
                    )
                )
    return findings


def _convex_hull_2d(points: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """Monotone chain 2D convex hull returning vertices in CCW order."""
    pts = sorted(set((round(p[0], 4), round(p[1], 4)) for p in points))
    if len(pts) <= 2:
        return pts

    def cross(o: Tuple[float, float], a: Tuple[float, float], b: Tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: List[Tuple[float, float]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0.0:
            lower.pop()
        lower.append(p)
    upper: List[Tuple[float, float]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0.0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _point_outside_ccw_hull(px: float, py: float, hull: Sequence[Tuple[float, float]], tol: float = 1.0) -> bool:
    """Return True if (px, py) lies strictly outside a CCW convex polygon by more than tol mm."""
    n = len(hull)
    if n < 3:
        return False
    for i in range(n):
        x1, y1 = hull[i]
        x2, y2 = hull[(i + 1) % n]
        ex, ey = x2 - x1, y2 - y1
        elen = math.hypot(ex, ey) or 1.0
        # Signed distance to the left (inside) of directed edge (x1,y1)->(x2,y2)
        signed = (ex * (py - y1) - ey * (px - x1)) / elen
        if signed < -tol:
            return True
    return False


def _check_warp_and_stability(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    normals: Sequence[Tuple[float, float, float]],
    areas: Sequence[float],
    centroids: Sequence[Tuple[float, float, float]],
    bed_z: float,
    z_max: float,
    material: str,
    object_name: str,
) -> List[Finding]:
    """Check large first-layer warp risk and bed-contact tipping stability."""
    findings: List[Finding] = []
    bed_area = 0.0
    bed_pts: List[Tuple[float, float]] = []

    for fi, (a, b, c) in enumerate(faces):
        v0, v1, v2 = verts[a], verts[b], verts[c]
        if max(v0[2], v1[2], v2[2]) <= bed_z + 0.05 and normals[fi][2] < -0.5:
            bed_area += areas[fi]
            bed_pts.append((v0[0], v0[1]))
            bed_pts.append((v1[0], v1[1]))
            bed_pts.append((v2[0], v2[1]))

    if not bed_pts:
        for x, y, z in verts:
            if z <= bed_z + 0.10:
                bed_pts.append((x, y))

    mat_key = material.lower().strip()
    shrink = MATERIAL_SHRINK_FACTOR.get(mat_key, 1.0)
    warp_limit = DEFAULT_WARP_AREA_PLA_MM2 / shrink
    if bed_area > warp_limit:
        bx_min = min(p[0] for p in bed_pts) if bed_pts else 0.0
        by_min = min(p[1] for p in bed_pts) if bed_pts else 0.0
        findings.append(
            Finding(
                rule="warp_risk",
                severity="warn",
                message=(
                    f"Object {object_name} has {bed_area:.0f}mm2 on the bed in {mat_key.upper()} "
                    f"(limit {warp_limit:.0f}mm2); round vertical corners >= 8mm, rib the floor, or add a 5mm outer brim."
                ),
                plain=f"large {bed_area:.0f}mm2 base can peel its corners while cooling; add a brim or rounded corners",
                value=bed_area,
                where=(bx_min, by_min, bed_z),
                object_name=object_name,
            )
        )

    height = z_max - bed_z
    if bed_pts and height > 1.0:
        total_area = sum(areas) or 1.0
        com_x = sum(centroids[i][0] * areas[i] for i in range(len(faces))) / total_area
        com_y = sum(centroids[i][1] * areas[i] for i in range(len(faces))) / total_area
        hull = _convex_hull_2d(bed_pts)
        bxs = [p[0] for p in bed_pts]
        bys = [p[1] for p in bed_pts]
        min_base = min(max(bxs) - min(bxs), max(bys) - min(bys))
        aspect = height / max(min_base, 0.5)

        if len(hull) >= 3 and _point_outside_ccw_hull(com_x, com_y, hull, tol=1.0):
            findings.append(
                Finding(
                    rule="stability",
                    severity="warn",
                    message=(
                        f"Object {object_name} center of mass ({com_x:.1f}, {com_y:.1f}) overhangs its bed-contact "
                        f"footprint; add a brim, reorient, or add breakaway support fins."
                    ),
                    plain="this part is unbalanced on the bed and may tip over while printing",
                    value=aspect,
                    where=(com_x, com_y, bed_z),
                    object_name=object_name,
                )
            )
        elif height > 40.0 and aspect > 10.0:
            findings.append(
                Finding(
                    rule="stability",
                    severity="warn",
                    message=(
                        f"Object {object_name} stands {height:.1f}mm tall on a {min_base:.1f}mm base span "
                        f"(aspect {aspect:.1f}:1 > 10:1); add an outer brim or lay flat."
                    ),
                    plain=f"this part is very tall ({height:.0f}mm) for its narrow base ({min_base:.1f}mm) and may tip over",
                    value=aspect,
                    where=(com_x, com_y, z_max),
                    object_name=object_name,
                )
            )
    return findings


def _check_skinny_pins(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    normals: Sequence[Tuple[float, float, float]],
    bed_z: float,
    z_max: float,
    object_name: str,
) -> List[Finding]:
    """Detect tall slender free-standing vertical pins (< 5mm diameter and height > 2 * diameter), excluding internal bores."""
    height = z_max - bed_z
    if height < 6.0 or not faces:
        return []

    n_slices = 14
    step = height / (n_slices + 1)
    tracks: List[Dict[str, Any]] = []

    for si in range(1, n_slices + 1):
        z_cut = bed_z + si * step
        segs: List[Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]] = []
        for fi, (a, b, c) in enumerate(faces):
            va, vb, vc = verts[a], verts[b], verts[c]
            zmin = min(va[2], vb[2], vc[2])
            zmax = max(va[2], vb[2], vc[2])
            if not (zmin < z_cut < zmax):
                continue
            pts: List[Tuple[float, float]] = []
            for p, q in ((va, vb), (vb, vc), (vc, va)):
                if (p[2] < z_cut <= q[2]) or (q[2] < z_cut <= p[2]):
                    dz = q[2] - p[2]
                    if abs(dz) > 1e-12:
                        t = (z_cut - p[2]) / dz
                        pts.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
            if len(pts) >= 2:
                nx, ny, _ = normals[fi]
                segs.append((pts[0], pts[1], (nx, ny)))

        if not segs:
            continue

        node_adj: Dict[Tuple[int, int], List[Tuple[Tuple[int, int], int]]] = defaultdict(list)
        node_xy: Dict[Tuple[int, int], Tuple[float, float]] = {}
        for seg_idx, (p, q, _) in enumerate(segs):
            kp = (int(round(p[0] * 100)), int(round(p[1] * 100)))
            kq = (int(round(q[0] * 100)), int(round(q[1] * 100)))
            node_xy[kp] = p
            node_xy[kq] = q
            node_adj[kp].append((kq, seg_idx))
            node_adj[kq].append((kp, seg_idx))

        seen: set = set()
        small_loops: List[Tuple[float, float, float]] = []
        for nk in node_adj:
            if nk in seen:
                continue
            q = deque([nk])
            seen.add(nk)
            xs: List[float] = []
            ys: List[float] = []
            loop_segs: set = set()
            while q:
                u = q.popleft()
                ux, uy = node_xy[u]
                xs.append(ux)
                ys.append(uy)
                for nb, seg_idx in node_adj[u]:
                    loop_segs.add(seg_idx)
                    if nb not in seen:
                        seen.add(nb)
                        q.append(nb)
            dx = max(xs) - min(xs)
            dy = max(ys) - min(ys)
            dia = max(dx, dy)
            if 0.4 < dia < 5.0 and min(dx, dy) > 0.3:
                cx = (min(xs) + max(xs)) * 0.5
                cy = (min(ys) + max(ys)) * 0.5
                # Distinguish solid external pins (outward XY normals point away from loop center)
                # from internal cylindrical screw bores (normals point inward toward loop center).
                radial_dot = 0.0
                for seg_idx in loop_segs:
                    p, q_pt, (nx, ny) = segs[seg_idx]
                    mx = 0.5 * (p[0] + q_pt[0])
                    my = 0.5 * (p[1] + q_pt[1])
                    radial_dot += nx * (mx - cx) + ny * (my - cy)
                if radial_dot > 0.0:
                    small_loops.append((cx, cy, dia))

        for cx, cy, dia in small_loops:
            matched = None
            for tr in tracks:
                if tr["last_slice"] == si - 1 and math.hypot(tr["cx"] - cx, tr["cy"] - cy) < max(2.5, dia):
                    matched = tr
                    break
            if matched is not None:
                matched["cx"] = cx
                matched["cy"] = cy
                matched["max_dia"] = max(matched["max_dia"], dia)
                matched["z_top"] = z_cut
                matched["last_slice"] = si
                matched["count"] += 1
            else:
                tracks.append(
                    {
                        "cx": cx,
                        "cy": cy,
                        "max_dia": dia,
                        "z_bot": z_cut,
                        "z_top": z_cut,
                        "last_slice": si,
                        "count": 1,
                    }
                )

    for tr in tracks:
        if tr["count"] < 2:
            continue
        # Account for half-step above and below observed slices
        pin_h = (tr["z_top"] - tr["z_bot"]) + step
        dia = tr["max_dia"]
        if dia < 5.0 and pin_h > 2.0 * dia and pin_h >= 6.0:
            return [
                Finding(
                    rule="pin",
                    severity="warn",
                    message=(
                        f"Object {object_name} has a slender vertical pin (~{dia:.1f}mm across, ~{pin_h:.1f}mm tall); "
                        f"pins under 5mm are hollow perimeter tubes that snap at the base. Thicken >= 5mm or use a steel dowel."
                    ),
                    plain=f"a skinny vertical pin ({dia:.1f}mm wide, {pin_h:.0f}mm tall) is likely to snap off",
                    value=dia,
                    where=(tr["cx"], tr["cy"], tr["z_top"]),
                    object_name=object_name,
                )
            ]
    return []


def _parse_model_objects(
    model_xml: bytes,
) -> Tuple[
    Dict[str, ET.Element],
    Dict[str, Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]], Optional[List[int]], bool]],
]:
    root = ET.fromstring(model_xml)
    obj_els: Dict[str, ET.Element] = {}
    meshes: Dict[str, Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]], Optional[List[int]], bool]] = {}
    for obj in root.iter():
        if not obj.tag.endswith("}object") and obj.tag != "object":
            continue
        oid = obj.attrib.get("id", "")
        obj_els[oid] = obj
        mesh_el = None
        for child in obj:
            if child.tag.endswith("}mesh") or child.tag == "mesh":
                mesh_el = child
                break
        if mesh_el is None:
            continue

        verts: List[Tuple[float, float, float]] = []
        faces: List[Tuple[int, int, int]] = []
        tri_slots: List[int] = []
        has_paint = False
        for section in mesh_el:
            if section.tag.endswith("}vertices") or section.tag == "vertices":
                for v in section:
                    verts.append(
                        (
                            float(v.attrib.get("x", "0")),
                            float(v.attrib.get("y", "0")),
                            float(v.attrib.get("z", "0")),
                        )
                    )
            elif section.tag.endswith("}triangles") or section.tag == "triangles":
                for t in section:
                    faces.append((int(t.attrib["v1"]), int(t.attrib["v2"]), int(t.attrib["v3"])))
                    paint = t.attrib.get("paint_color")
                    if paint:
                        has_paint = True
                        tri_slots.append(PAINT_CODE_TO_SLOT.get(paint, 1))
                    else:
                        tri_slots.append(0)
        meshes[oid] = (verts, faces, tri_slots if has_paint else None, has_paint)
    return obj_els, meshes


def _load_3mf_scene(path: Path, apply_build_transform: bool = True) -> Dict[str, Any]:
    """Load objects recursively across nested 3MF components, flagging any unresolved references.

    When apply_build_transform=False, component-local geometry (including nested component transforms) is preserved
    while build-plate <item transform=...> offsets are stripped so assemble-check can apply explicit assembly poses.
    """
    palette: Dict[int, Tuple[int, int, int]] = dict(DEFAULT_SLOT_RGB)
    object_extruders: Dict[str, int] = {}
    part_extruders: Dict[Tuple[str, str], int] = {}
    object_names: Dict[str, str] = {}

    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        if "Metadata/project_settings.config" in names:
            try:
                proj = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))
                colors = proj.get("filament_colour") or []
                for idx, hex_color in enumerate(colors, start=1):
                    palette[idx] = _hex_to_rgb(hex_color, DEFAULT_SLOT_RGB.get(idx, (180, 180, 180)))
            except Exception:
                pass

        if "Metadata/model_settings.config" in names:
            try:
                ms_root = ET.fromstring(zf.read("Metadata/model_settings.config"))
                for obj_el in ms_root.findall("object"):
                    oid = obj_el.attrib.get("id", "")
                    for meta in obj_el.findall("metadata"):
                        key = meta.attrib.get("key")
                        val = meta.attrib.get("value", "")
                        if key == "name" and val:
                            object_names[oid] = val
                        elif key == "extruder" and val.isdigit():
                            object_extruders[oid] = int(val)
                    for part_el in obj_el.findall("part"):
                        pid = part_el.attrib.get("id", "")
                        for meta in part_el.findall("metadata"):
                            if meta.attrib.get("key") == "extruder":
                                val = meta.attrib.get("value", "")
                                if val.isdigit():
                                    part_extruders[(oid, pid)] = int(val)
            except Exception:
                pass

        if "3D/3dmodel.model" not in names:
            raise ValueError(f"{path.name} is missing 3D/3dmodel.model")

        model_cache: Dict[
            str,
            Tuple[
                Dict[str, ET.Element],
                Dict[str, Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]], Optional[List[int]], bool]],
            ],
        ] = {}

        def get_model(rel_path: str) -> Optional[
            Tuple[
                Dict[str, ET.Element],
                Dict[str, Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]], Optional[List[int]], bool]],
            ]
        ]:
            norm = rel_path.lstrip("/")
            if norm not in model_cache:
                if norm not in names:
                    return None
                model_cache[norm] = _parse_model_objects(zf.read(norm))
            return model_cache[norm]

        main_root = ET.fromstring(zf.read("3D/3dmodel.model"))
        main_objs, _ = get_model("3D/3dmodel.model") or ({}, {})

        build_items: List[Tuple[str, Tuple[float, ...]]] = []
        for el in main_root.iter():
            if el.tag.endswith("}item") or el.tag == "item":
                build_items.append((el.attrib.get("objectid", ""), _parse_transform(el.attrib.get("transform"))))
        if not build_items:
            for oid in main_objs:
                build_items.append((oid, _parse_transform(None)))

        scene_objects: List[Dict[str, Any]] = []
        unresolved_refs: List[str] = []
        any_paint = False
        extruders_used = set()

        def resolve_parts(
            root_oid: str,
            model_path: str,
            oid: str,
            accum_tf: Tuple[float, ...],
            default_ext: int,
            visited: FrozenSet[Tuple[str, str]],
        ) -> List[Dict[str, Any]]:
            nonlocal any_paint
            norm_path = model_path.lstrip("/")
            key = (norm_path, oid)
            if key in visited:
                unresolved_refs.append(f"Cyclic 3MF component reference at {norm_path}#{oid}")
                return []
            loaded = get_model(norm_path)
            if loaded is None:
                unresolved_refs.append(f"Missing 3MF model file {norm_path} referenced by object {root_oid}")
                return []
            obj_els, meshes = loaded
            obj_el = obj_els.get(oid)
            if obj_el is None:
                unresolved_refs.append(f"Unresolved 3MF component {norm_path}#{oid} referenced by object {root_oid}")
                return []

            collected: List[Dict[str, Any]] = []
            next_visited = visited | {key}
            ext_here = part_extruders.get((root_oid, oid), default_ext)

            if oid in meshes:
                raw_verts, faces, tri_slots, has_paint = meshes[oid]
                t_verts = _apply_transform(raw_verts, accum_tf)
                if has_paint and tri_slots:
                    any_paint = True
                    resolved_slots = [s if s > 0 else ext_here for s in tri_slots]
                    extruders_used.update(resolved_slots)
                else:
                    resolved_slots = [ext_here] * len(faces)
                    extruders_used.add(ext_here)
                collected.append(
                    {
                        "part_id": oid,
                        "verts": t_verts,
                        "faces": faces,
                        "tri_slots": resolved_slots,
                        "has_paint": has_paint,
                    }
                )

            for child in obj_el:
                if child.tag.endswith("}components") or child.tag == "components":
                    for comp in child:
                        sub_path = comp.attrib.get(f"{PROD_NS}path") or comp.attrib.get("path") or norm_path
                        sub_id = comp.attrib.get("objectid", "")
                        comp_tf = _parse_transform(comp.attrib.get("transform"))
                        combined_tf = _compose_transforms(comp_tf, accum_tf)
                        collected.extend(
                            resolve_parts(root_oid, sub_path, sub_id, combined_tf, ext_here, next_visited)
                        )
            return collected

        identity_tf = _parse_transform(None)
        for build_idx, (oid, item_tf) in enumerate(build_items):
            obj_default_ext = object_extruders.get(oid, 1)
            root_tf = item_tf if apply_build_transform else identity_tf
            parts = resolve_parts(oid, "3D/3dmodel.model", oid, root_tf, obj_default_ext, frozenset())
            if parts:
                scene_objects.append(
                    {
                        "id": oid,
                        "build_index": build_idx,
                        "name": object_names.get(oid, f"object_{oid}"),
                        "parts": parts,
                    }
                )
            else:
                unresolved_refs.append(f"Build item objectid={oid} resolved to no inspectable mesh parts")

    return {
        "objects": scene_objects,
        "palette": palette,
        "has_paint_color": any_paint,
        "extruders_used": sorted(extruders_used),
        "unresolved_refs": unresolved_refs,
    }


def _load_scene(path: Path, apply_build_transform: bool = True) -> Dict[str, Any]:
    suffix = path.suffix.lower()
    if suffix == ".3mf":
        return _load_3mf_scene(path, apply_build_transform=apply_build_transform)
    if suffix == ".stl":
        verts, faces = _parse_stl(path)
        return {
            "objects": [
                {
                    "id": "1",
                    "name": path.stem,
                    "parts": [
                        {
                            "part_id": "1",
                            "verts": verts,
                            "faces": faces,
                            "tri_slots": [1] * len(faces),
                            "has_paint": False,
                        }
                    ],
                }
            ],
            "palette": dict(DEFAULT_SLOT_RGB),
            "has_paint_color": False,
            "extruders_used": [1],
            "unresolved_refs": [],
        }
    if suffix == ".npz":
        verts, faces, tri_colors = _parse_npz(path)
        if tri_colors is not None:
            if len(tri_colors) != len(faces):
                raise ValueError(f"tri_colors length ({len(tri_colors)}) does not match faces length ({len(faces)})")
            slots: List[int] = []
            max_slot = max(bambu_printers.SLOT_TO_PAINT_CODE)
            for c in tri_colors:
                slot = int(c) + 1
                if slot not in bambu_printers.SLOT_TO_PAINT_CODE:
                    raise ValueError(f"Invalid 0-based tri_colors index {c!r}; expected 0..{max_slot - 1}")
                slots.append(slot)
        else:
            slots = [1] * len(faces)
        palette = dict(DEFAULT_SLOT_RGB)
        for s in set(slots):
            if s not in palette:
                palette[s] = DEFAULT_SLOT_RGB[((s - 1) % len(DEFAULT_SLOT_RGB)) + 1]
        return {
            "objects": [
                {
                    "id": "1",
                    "name": path.stem,
                    "parts": [
                        {
                            "part_id": "1",
                            "verts": verts,
                            "faces": faces,
                            "tri_slots": slots,
                            "has_paint": tri_colors is not None,
                        }
                    ],
                }
            ],
            "palette": palette,
            "has_paint_color": tri_colors is not None,
            "extruders_used": sorted(set(slots)),
            "unresolved_refs": [],
        }
    raise ValueError(f"Unsupported input format {path.name}; expected .3mf, .stl, or .npz")


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag)
    crc = zlib.crc32(data, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _write_rgb_png(out_path: Path, width: int, height: int, rgb: bytearray) -> None:
    """Encode an RGB bytearray to a valid PNG file using Python stdlib zlib + struct only."""
    row_stride = width * 3
    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)
        start = y * row_stride
        raw_rows.extend(rgb[start : start + row_stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(png_bytes)


def _draw_text(buf: bytearray, width: int, height: int, x0: int, y0: int, text: str, rgb: Tuple[int, int, int]) -> None:
    r, g, b = rgb
    cursor_x = x0
    for ch in text.upper():
        glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for row_idx, bits in enumerate(glyph):
            py = y0 + row_idx
            if py < 0 or py >= height:
                continue
            for col_idx in range(5):
                if bits & (1 << (4 - col_idx)):
                    px = cursor_x + col_idx
                    if 0 <= px < width:
                        off = (py * width + px) * 3
                        buf[off] = r
                        buf[off + 1] = g
                        buf[off + 2] = b
        cursor_x += 6


def _clip_triangle_plane(
    v0: Tuple[float, float, float],
    v1: Tuple[float, float, float],
    v2: Tuple[float, float, float],
    axis_idx: int,
    cut_pos: float,
) -> List[Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]]:
    """Clip triangle to half-space coord[axis_idx] <= cut_pos using cyclic Sutherland-Hodgman (preserves winding)."""
    limit = cut_pos + 1e-6
    poly = (v0, v1, v2)

    def interp(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> Tuple[float, float, float]:
        denom = b[axis_idx] - a[axis_idx]
        t = (cut_pos - a[axis_idx]) / denom if abs(denom) > 1e-12 else 0.0
        return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), a[2] + t * (b[2] - a[2]))

    out: List[Tuple[float, float, float]] = []
    for i in range(3):
        a = poly[i]
        b = poly[(i + 1) % 3]
        a_in = a[axis_idx] <= limit
        b_in = b[axis_idx] <= limit
        if a_in and b_in:
            out.append(b)
        elif a_in and not b_in:
            out.append(interp(a, b))
        elif not a_in and b_in:
            out.append(interp(a, b))
            out.append(b)

    if len(out) < 3:
        return []
    if len(out) == 3:
        return [(out[0], out[1], out[2])]
    return [(out[0], out[1], out[2]), (out[0], out[2], out[3])]


def _parse_cut_spec(cut_spec: Optional[str]) -> Optional[Tuple[int, float, str]]:
    if not cut_spec:
        return None
    if "=" not in cut_spec:
        raise ValueError(f"Invalid --cut {cut_spec!r}; expected AXIS=MM such as 'z=5.0' or 'x=0'")
    axis_str, val_str = cut_spec.split("=", 1)
    axis_str = axis_str.strip().lower()
    if axis_str not in ("x", "y", "z"):
        raise ValueError(f"Invalid --cut axis {axis_str!r}; expected x, y, or z")
    return ("xyz".index(axis_str), float(val_str.strip()), f"{axis_str.upper()}={float(val_str.strip()):g}")


def _fill_triangle_zbuf(
    buf: bytearray,
    zbuf: List[float],
    width: int,
    height: int,
    p0: Tuple[float, float, float],
    p1: Tuple[float, float, float],
    p2: Tuple[float, float, float],
    rgb: Tuple[int, int, int],
) -> None:
    """Rasterize a 2D-projected triangle (x, y, depth) into RGB + z-buffer (larger depth is closer)."""
    pts = sorted((p0, p1, p2), key=lambda p: p[1])
    (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = pts
    if y2 - y0 < 0.25:
        return

    y_start = max(0, int(math.ceil(y0)))
    y_end = min(height - 1, int(math.floor(y2)))
    if y_start > y_end:
        return

    r, g, b = rgb
    dy_total = y2 - y0
    dy_top = y1 - y0
    dy_bot = y2 - y1

    for y in range(y_start, y_end + 1):
        t_long = (y - y0) / dy_total
        xa = x0 + (x2 - x0) * t_long
        za = z0 + (z2 - z0) * t_long
        if y < y1 and dy_top > 1e-6:
            t_s = (y - y0) / dy_top
            xb = x0 + (x1 - x0) * t_s
            zb = z0 + (z1 - z0) * t_s
        elif dy_bot > 1e-6:
            t_s = (y - y1) / dy_bot
            xb = x1 + (x2 - x1) * t_s
            zb = z1 + (z2 - z1) * t_s
        else:
            xb, zb = x1, z1

        if xa > xb:
            xa, xb = xb, xa
            za, zb = zb, za
        xs = max(0, int(math.ceil(xa)))
        xe = min(width - 1, int(math.floor(xb)))
        if xs <= xe:
            dx = xb - xa
            dz = (zb - za) / dx if dx > 1e-6 else 0.0
            row_base = y * width
            for x in range(xs, xe + 1):
                z = za + (x - xa) * dz if dx > 1e-6 else za
                idx = row_base + x
                if z > zbuf[idx]:
                    zbuf[idx] = z
                    off = idx * 3
                    buf[off] = r
                    buf[off + 1] = g
                    buf[off + 2] = b


def _draw_line_zbuf(
    buf: bytearray,
    zbuf: List[float],
    width: int,
    height: int,
    p0: Tuple[float, float, float],
    p1: Tuple[float, float, float],
    rgb: Tuple[int, int, int],
    depth_bias: float = 0.8,
) -> None:
    """Draw a depth-tested 1px crease line over the z-buffer."""
    x0, y0, z0 = p0
    x1, y1, z1 = p1
    steps = int(max(abs(x1 - x0), abs(y1 - y0)))
    if steps < 1:
        return
    r, g, b = rgb
    inv = 1.0 / steps
    for i in range(steps + 1):
        t = i * inv
        px = int(round(x0 + (x1 - x0) * t))
        py = int(round(y0 + (y1 - y0) * t))
        if 0 <= px < width and 0 <= py < height:
            idx = py * width + px
            z = z0 + (z1 - z0) * t + depth_bias
            if z >= zbuf[idx]:
                off = idx * 3
                buf[off] = r
                buf[off + 1] = g
                buf[off + 2] = b


def _extract_crease_edges(
    centered: Sequence[
        Tuple[
            Tuple[float, float, float],
            Tuple[float, float, float],
            Tuple[float, float, float],
            Tuple[float, float, float],
            Tuple[int, int, int],
        ]
    ],
    angle_deg: float = 25.0,
    max_edges: int = 8000,
) -> List[Tuple[Tuple[float, float, float], Tuple[float, float, float]]]:
    """Find sharp dihedral crease edges (> angle_deg) for visual edge clarity."""
    if len(centered) > 40000:
        return []
    cos_thresh = math.cos(math.radians(angle_deg))
    edge_map: Dict[Tuple[Tuple[int, int, int], Tuple[int, int, int]], List[Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]]] = defaultdict(list)

    def qk(p: Tuple[float, float, float]) -> Tuple[int, int, int]:
        return (int(round(p[0] * 1000)), int(round(p[1] * 1000)), int(round(p[2] * 1000)))

    for p0, p1, p2, nrm, _ in centered:
        q0, q1, q2 = qk(p0), qk(p1), qk(p2)
        for a, b, qa, qb in ((p0, p1, q0, q1), (p1, p2, q1, q2), (p2, p0, q2, q0)):
            key = (qa, qb) if qa < qb else (qb, qa)
            edge_map[key].append((a, b, nrm))

    creases: List[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = []
    for entries in edge_map.values():
        if len(entries) == 1:
            creases.append((entries[0][0], entries[0][1]))
        elif len(entries) >= 2:
            n0 = entries[0][2]
            n1 = entries[1][2]
            dot = n0[0] * n1[0] + n0[1] * n1[1] + n0[2] * n1[2]
            if dot < cos_thresh:
                creases.append((entries[0][0], entries[0][1]))
        if len(creases) >= max_edges:
            break
    return creases


def _view_preset_list(views_mode: str) -> Tuple[List[Tuple[str, float, float]], int]:
    """Return ([(label, az_deg, el_deg), ...], cols) for the requested view preset."""
    if views_mode == "operator":
        return (
            [
                ("ISO FRONT-L", -38.0, -24.0),
                ("ISO BACK-R", 142.0, -24.0),
                ("TOP PLAN", 0.0, -89.5),
                ("UNDERSIDE", -38.0, 28.0),
            ],
            2,
        )
    if views_mode == "assembly":
        return (
            [
                ("FRONT ORTHO", 0.0, 0.0),
                ("3/4 LEFT", -38.0, -16.0),
                ("3/4 RIGHT", 38.0, -16.0),
                ("SIDE", 90.0, 0.0),
            ],
            2,
        )
    if views_mode == "full":
        return (
            [
                ("FRONT", 0.0, -14.0),
                ("3/4 LEFT", -38.0, -18.0),
                ("3/4 RIGHT", 38.0, -18.0),
                ("REAR", 180.0, -14.0),
                ("TOP PLAN", 0.0, -89.5),
                ("UNDERSIDE", -38.0, 28.0),
            ],
            3,
        )
    return (
        [
            ("FRONT", 0.0, -14.0),
            ("3/4 LEFT", -38.0, -18.0),
            ("3/4 RIGHT", 38.0, -18.0),
            ("REAR", 180.0, -14.0),
        ],
        2,
    )


def _render_turnaround_png(
    scene: Dict[str, Any],
    out_png: Path,
    title: str,
    panel_size: int = 240,
    views_mode: str = "turnaround",
    cut: Optional[Tuple[int, float, str]] = None,
) -> Tuple[bool, Optional[str]]:
    """Render multi-angle colored PNG with z-buffer, crease edge strokes, and optional cross-section cut."""
    raw_tris: List[Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float], Tuple[int, int, int]]] = []
    palette: Dict[int, Tuple[int, int, int]] = scene["palette"]

    for obj in scene["objects"]:
        for part in obj["parts"]:
            verts = part["verts"]
            faces = part["faces"]
            tri_slots = part["tri_slots"]
            for idx, (a, b, c) in enumerate(faces):
                if a >= len(verts) or b >= len(verts) or c >= len(verts):
                    continue
                slot = tri_slots[idx] if idx < len(tri_slots) else 1
                rgb = palette.get(slot, DEFAULT_SLOT_RGB.get(slot, (180, 180, 180)))
                raw_tris.append((verts[a], verts[b], verts[c], rgb))

    if not raw_tris:
        return False, "No triangles available to render."

    min_x = min_y = min_z = math.inf
    max_x = max_y = max_z = -math.inf
    for v0, v1, v2, _ in raw_tris:
        for x, y, z in (v0, v1, v2):
            if x < min_x: min_x = x
            if x > max_x: max_x = x
            if y < min_y: min_y = y
            if y > max_y: max_y = y
            if z < min_z: min_z = z
            if z > max_z: max_z = z

    tris = raw_tris
    if cut is not None:
        axis_idx, cut_pos, _ = cut
        clipped: List[Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float], Tuple[int, int, int]]] = []
        for v0, v1, v2, rgb in raw_tris:
            for c0, c1, c2 in _clip_triangle_plane(v0, v1, v2, axis_idx, cut_pos):
                clipped.append((c0, c1, c2, rgb))
        if not clipped:
            return False, f"Cross-section cut {cut[2]} clipped all triangles."
        tris = clipped

    cx0 = (min_x + max_x) * 0.5
    cy0 = (min_y + max_y) * 0.5
    cz0 = (min_z + max_z) * 0.5
    extent = max(max_x - min_x, max_y - min_y, max_z - min_z, 1e-6)

    centered: List[Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float], Tuple[int, int, int]]] = []
    for v0, v1, v2, rgb in tris:
        p0 = (v0[0] - cx0, v0[1] - cy0, v0[2] - cz0)
        p1 = (v1[0] - cx0, v1[1] - cy0, v1[2] - cz0)
        p2 = (v2[0] - cx0, v2[1] - cy0, v2[2] - cz0)
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        nlen = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        centered.append((p0, p1, p2, (nx / nlen, ny / nlen, nz / nlen), rgb))

    creases = _extract_crease_edges(centered)
    views, cols = _view_preset_list(views_mode)
    rows = (len(views) + cols - 1) // cols

    margin = 12
    header_h = 26
    canvas_w = panel_size * cols + margin * (cols + 1)
    canvas_h = panel_size * rows + margin * (rows + 1) + header_h
    canvas = bytearray(bytes((24, 27, 32)) * (canvas_w * canvas_h))
    header_label = f"CAD PREVIEW: {title[:36]}" + (f" [CUT {cut[2]}]" if cut else "")
    _draw_text(canvas, canvas_w, canvas_h, margin, 9, header_label, (235, 240, 248))

    lx, ly, lz = 0.35, -0.55, 0.76
    ll = math.sqrt(lx * lx + ly * ly + lz * lz)
    lx, ly, lz = lx / ll, ly / ll, lz / ll

    scale = (panel_size * 0.76) / extent
    pcx = panel_size * 0.5
    pcy = panel_size * 0.52

    for idx, (label, az_deg, el_deg) in enumerate(views):
        az = math.radians(az_deg)
        el = math.radians(el_deg)
        cz_a, sz_a = math.cos(az), math.sin(az)
        ce, se = math.cos(el), math.sin(el)

        def rot_pt(pt: Tuple[float, float, float]) -> Tuple[float, float, float]:
            x, y, z = pt
            rx = x * cz_a + y * sz_a
            ry = -x * sz_a + y * cz_a
            ry2 = ry * ce + z * se
            rz2 = -ry * se + z * ce
            return rx, ry2, rz2

        panel = bytearray(bytes((36, 40, 48)) * (panel_size * panel_size))
        zbuf = [-math.inf] * (panel_size * panel_size)

        # Subtle ground shadow ellipse for elevated views (el < 0)
        if el_deg < -5.0 and el_deg > -80.0:
            bed_rel_z = min_z - cz0
            ex = max((max_x - min_x) * 0.58, 1.0)
            ey = max((max_y - min_y) * 0.58, 1.0)
            shadow_pts: List[Tuple[float, float]] = []
            for k in range(24):
                ang = (2.0 * math.pi * k) / 24.0
                rq = rot_pt((ex * math.cos(ang), ey * math.sin(ang), bed_rel_z))
                shadow_pts.append((pcx + rq[0] * scale, pcy - rq[2] * scale))
            s_center = rot_pt((0.0, 0.0, bed_rel_z))
            sc2 = (pcx + s_center[0] * scale, pcy - s_center[2] * scale, -1e9)
            for k in range(24):
                p_a = shadow_pts[k]
                p_b = shadow_pts[(k + 1) % 24]
                _fill_triangle_zbuf(
                    panel,
                    zbuf,
                    panel_size,
                    panel_size,
                    sc2,
                    (p_a[0], p_a[1], -1e9),
                    (p_b[0], p_b[1], -1e9),
                    (28, 31, 38),
                )

        # Reset zbuf after ground shadow so geometry always renders over shadow
        zbuf = [-math.inf] * (panel_size * panel_size)

        for p0, p1, p2, nrm, rgb in centered:
            q0 = rot_pt(p0)
            q1 = rot_pt(p1)
            q2 = rot_pt(p2)
            rn = rot_pt(nrm)
            # Viewing direction in rotated space is along +Y (eye is at -Y looking toward +Y); closer is smaller ry -> depth = -ry
            facing_eye = rn[1] < 0.0
            dot = abs(rn[0] * lx + rn[1] * ly + rn[2] * lz)
            shade = min(1.0, max(0.28, 0.34 + 0.66 * dot))
            if cut is not None and not facing_eye:
                # Distinct cut-interior back-face tint so internal walls & cavities read immediately
                base_col = (196, 128, 92)
            else:
                base_col = rgb
            shaded = (int(base_col[0] * shade), int(base_col[1] * shade), int(base_col[2] * shade))
            _fill_triangle_zbuf(
                panel,
                zbuf,
                panel_size,
                panel_size,
                (pcx + q0[0] * scale, pcy - q0[2] * scale, -q0[1]),
                (pcx + q1[0] * scale, pcy - q1[2] * scale, -q1[1]),
                (pcx + q2[0] * scale, pcy - q2[2] * scale, -q2[1]),
                shaded,
            )

        # Depth-tested crease edges for crisp readability
        edge_rgb = (18, 22, 28)
        for ea, eb in creases:
            qa = rot_pt(ea)
            qb = rot_pt(eb)
            _draw_line_zbuf(
                panel,
                zbuf,
                panel_size,
                panel_size,
                (pcx + qa[0] * scale, pcy - qa[2] * scale, -qa[1]),
                (pcx + qb[0] * scale, pcy - qb[2] * scale, -qb[1]),
                edge_rgb,
                depth_bias=extent * 0.008,
            )

        border = bytes((70, 78, 92))
        panel[0 : panel_size * 3] = border * panel_size
        last_row = (panel_size - 1) * panel_size * 3
        panel[last_row : last_row + panel_size * 3] = border * panel_size
        for py in range(panel_size):
            l_off = py * panel_size * 3
            r_off = l_off + (panel_size - 1) * 3
            panel[l_off : l_off + 3] = border
            panel[r_off : r_off + 3] = border
        _draw_text(panel, panel_size, panel_size, 8, 8, label, (240, 244, 250))

        col_idx = idx % cols
        row_idx = idx // cols
        px = margin + col_idx * (panel_size + margin)
        py = header_h + margin + row_idx * (panel_size + margin)
        for row in range(panel_size):
            src_off = row * panel_size * 3
            dst_off = ((py + row) * canvas_w + px) * 3
            canvas[dst_off : dst_off + panel_size * 3] = panel[src_off : src_off + panel_size * 3]

    _write_rgb_png(out_png, canvas_w, canvas_h, canvas)
    return True, None


def check_mesh_brim_triggers(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    material: str = "pla",
    object_name: str = "part",
) -> List[Finding]:
    """Lightweight warp_risk + stability check used by bambu_3mf_pack for auto-brim escalation."""
    if not verts or not faces:
        return []
    normals, areas, centroids, _ = _face_geom(verts, faces)
    zs = [v[2] for v in verts]
    return _check_warp_and_stability(
        verts=verts,
        faces=faces,
        normals=normals,
        areas=areas,
        centroids=centroids,
        bed_z=min(zs),
        z_max=max(zs),
        material=material,
        object_name=object_name,
    )


def _parse_accept_args(items: Optional[Sequence[str]]) -> Dict[str, int]:
    accepted: Dict[str, int] = {}
    for raw in items or ():
        if "=" not in raw:
            raise ValueError(f"Invalid --accept value {raw!r}; expected RULE=COUNT (e.g. overhang=1)")
        rule_name, count_str = raw.split("=", 1)
        rule_name = rule_name.strip()
        count = int(count_str.strip())
        if count < 0:
            raise ValueError(f"--accept count must be >= 0, got {count}")
        accepted[rule_name] = count
    return accepted


def _printer_from_3mf(path: Path) -> Optional[bambu_printers.PrinterProfile]:
    """Read the target printer out of a packed .3mf (None when it has no recognizable project settings)."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "Metadata/project_settings.config" not in zf.namelist():
                return None
            return bambu_printers.printer_from_project(json.loads(zf.read("Metadata/project_settings.config")))
    except (zipfile.BadZipFile, ValueError, UnicodeDecodeError):
        return None


def _nozzle_from_3mf(path: Path) -> Optional[float]:
    """Read the declared nozzle diameter (mm) directly from a .3mf's project_settings.config, independent of --printer."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "Metadata/project_settings.config" not in zf.namelist():
                return None
            proj = json.loads(zf.read("Metadata/project_settings.config"))
            size = bambu_printers.project_nozzle(proj)
            return float(size) if size is not None else None
    except (zipfile.BadZipFile, ValueError, UnicodeDecodeError):
        return None


def _parse_bed_arg(bed_str: Optional[str]) -> Optional[Tuple[float, float, float]]:
    if bed_str is None:
        return None
    parts = [float(x.strip()) for x in bed_str.split(",")]
    if len(parts) != 3 or any(v <= 0 for v in parts):
        raise ValueError(f"Invalid --bed {bed_str!r}; expected 'X,Y,Z' positive mm values")
    return (parts[0], parts[1], parts[2])


def _resolve_hardware_height_cap(
    hardware_ids: Optional[Sequence[str]],
) -> Tuple[Optional[float], List[Dict[str, Any]]]:
    """Resolve strictest max_shell_height_mm across one or more hardware IDs (inventory-first)."""
    if not hardware_ids:
        return None, []
    resolved: List[Dict[str, Any]] = []
    caps: List[float] = []
    for hid in hardware_ids:
        raw = str(hid or "").strip()
        if not raw:
            raise ValueError("--hardware value must be non-empty.")
        spec_entry = bambu_hardware.resolve_hardware_spec(raw)
        cad_spec = spec_entry.get("cad_spec") or {}
        max_h = cad_spec.get("max_shell_height_mm")
        if max_h is not None:
            max_h_f = float(max_h)
            if not math.isfinite(max_h_f) or max_h_f <= 0.0:
                raise ValueError(f"Hardware {raw!r} has invalid max_shell_height_mm={max_h!r}")
            caps.append(max_h_f)
        resolved.append(
            {
                "id": spec_entry["id"],
                "source": spec_entry["source"],
                "max_shell_height_mm": float(max_h) if max_h is not None else None,
                "max_shell_weight_g": float(cad_spec["max_shell_weight_g"])
                if cad_spec.get("max_shell_weight_g") is not None
                else None,
                "recommended_profile": cad_spec.get("recommended_profile"),
            }
        )
    return (min(caps) if caps else None), resolved


def inspect_cad(
    input_path: Path,
    profile: str = "standard",
    min_character_height_mm: float = DEFAULT_MIN_CHARACTER_HEIGHT_MM,
    z_tolerance_mm: float = DEFAULT_Z_CONTACT_TOLERANCE_MM,
    allow_non_watertight: bool = False,
    render_png: bool = True,
    out_png: Optional[Path] = None,
    receipt_path: Optional[Path] = None,
    material: str = "pla",
    nozzle_mm: Optional[float] = None,
    min_wall_mm: Optional[float] = None,
    overhang_limit_deg: float = DEFAULT_OVERHANG_LIMIT_DEG,
    bed_mm: Optional[Tuple[float, float, float]] = None,
    accepted: Optional[Mapping[str, int]] = None,
    strict_warnings: bool = False,
    views: str = "turnaround",
    cut: Optional[str] = None,
    printer: Optional[str] = None,
    hardware: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    if not input_path.is_file():
        raise FileNotFoundError(f"Input CAD/3MF file not found: {input_path}")

    # Build volume: an explicit bed wins; otherwise use the printer (flag, then the .3mf, then $PANDA_PRINTER, then P2S).
    printer_profile = bambu_printers.get_printer(printer) if printer else None
    if printer_profile is None and input_path.suffix.lower() == ".3mf":
        printer_profile = _printer_from_3mf(input_path)
    if printer_profile is None:
        printer_profile = bambu_printers.resolve_printer()
    shared_mm: Optional[Tuple[float, float, float]] = None
    nozzle_volumes: Optional[List[Tuple[float, float, float]]] = None
    if bed_mm is None:
        bed_mm, shared_mm = printer_build_volumes(printer_profile)
        nozzle_volumes = printer_nozzle_volumes(printer_profile)

    hw_max_height_mm, hw_specs = _resolve_hardware_height_cap(hardware)

    # Nozzle: explicit, then the size a packed .3mf was set up for (even if --printer was passed), then 0.4 mm.
    if nozzle_mm is None:
        plate_nozzle = _nozzle_from_3mf(input_path) if input_path.suffix.lower() == ".3mf" else None
        nozzle_mm = plate_nozzle if plate_nozzle is not None else DEFAULT_NOZZLE_MM
    resolved_min_wall = float(min_wall_mm) if min_wall_mm is not None else round(2.5 * float(nozzle_mm), 3)
    parsed_cut = _parse_cut_spec(cut)
    accepted_map: Dict[str, int] = dict(accepted or {})

    scene = _load_scene(input_path)
    blockers: List[str] = list(scene.get("unresolved_refs") or [])
    warnings: List[str] = []
    raw_findings: List[Finding] = []

    eff_char_floor = (
        min_character_height_mm
        if abs(min_character_height_mm - DEFAULT_MIN_CHARACTER_HEIGHT_MM) > 1e-6 or nozzle_mm >= 0.4
        else round(DEFAULT_MIN_CHARACTER_HEIGHT_MM * (nozzle_mm / 0.4), 1)
    )

    if (
        profile == "detailed-character"
        and hw_max_height_mm is not None
        and hw_max_height_mm < eff_char_floor
    ):
        raw_findings.append(
            Finding(
                rule="profile_conflict",
                severity="fail",
                message=(
                    f"Conflicting height rules: --profile detailed-character requires >= {eff_char_floor:.1f}mm "
                    f"(for a {nozzle_mm:g}mm nozzle), but hardware cap requires <= {hw_max_height_mm:.1f}mm "
                    f"({', '.join(h['id'] for h in hw_specs)}). "
                    "Use --profile simple-block (chunky low-detail shell with flat bed-printed face inlay) for small wind-up shells."
                ),
                plain=(
                    f"detailed-character needs >= {eff_char_floor:.0f}mm, which conflicts with the "
                    f"<= {hw_max_height_mm:.0f}mm hardware height limit; switch to --profile simple-block"
                ),
                value=hw_max_height_mm,
            )
        )

    if not scene["objects"]:
        blockers.append(f"No inspectable 3D mesh objects found in {input_path.name}")

    obj_reports: List[Dict[str, Any]] = []
    plate_min = [math.inf, math.inf, math.inf]
    plate_max = [-math.inf, -math.inf, -math.inf]
    total_triangles = 0
    all_watertight = True

    for obj in scene["objects"]:
        omin = [math.inf, math.inf, math.inf]
        omax = [-math.inf, -math.inf, -math.inf]
        obj_tris = 0
        obj_verts = 0
        obj_open = 0
        obj_non_manifold = 0
        obj_watertight = True

        merged_verts: List[Tuple[float, float, float]] = []
        merged_faces: List[Tuple[int, int, int]] = []

        for part in obj["parts"]:
            verts = part["verts"]
            faces = part["faces"]
            v_off = len(merged_verts)
            merged_verts.extend(verts)
            merged_faces.extend((a + v_off, b + v_off, c + v_off) for a, b, c in faces)

            obj_verts += len(verts)
            obj_tris += len(faces)
            for x, y, z in verts:
                omin[0] = min(omin[0], x)
                omin[1] = min(omin[1], y)
                omin[2] = min(omin[2], z)
                omax[0] = max(omax[0], x)
                omax[1] = max(omax[1], y)
                omax[2] = max(omax[2], z)
            mf = _check_part_manifold(verts, faces)
            obj_open += mf["open_edges"]
            obj_non_manifold += mf["non_manifold_edges"]
            if not mf["is_watertight"]:
                obj_watertight = False

        if obj_tris == 0:
            blockers.append(f"Object {obj['name']} has zero triangles.")
            continue

        total_triangles += obj_tris
        for axis in range(3):
            plate_min[axis] = min(plate_min[axis], omin[axis])
            plate_max[axis] = max(plate_max[axis], omax[axis])

        size = [round(omax[i] - omin[i], 2) for i in range(3)]
        z_min = round(omin[2], 3)
        z_max = round(omax[2], 3)
        obj_name = str(obj["name"])
        floating = z_min > z_tolerance_mm

        if floating:
            raw_findings.append(
                Finding(
                    rule="floating",
                    severity="fail",
                    message=f"Object {obj_name} floats above Z=0 (z_min={z_min}mm > {z_tolerance_mm}mm tolerance).",
                    plain=f"this part sits {z_min:.1f}mm above the print bed instead of touching it",
                    value=z_min,
                    where=((omin[0] + omax[0]) * 0.5, (omin[1] + omax[1]) * 0.5, z_min),
                    object_name=obj_name,
                )
            )
        elif z_min < -0.5:
            raw_findings.append(
                Finding(
                    rule="bed_clip",
                    severity="warn",
                    message=f"Object {obj_name} extends below Z=0 (z_min={z_min}mm); check bed clipping.",
                    plain=f"bottom of part dips {abs(z_min):.1f}mm below the bed plane",
                    value=z_min,
                    object_name=obj_name,
                )
            )

        if not obj_watertight:
            all_watertight = False
            raw_findings.append(
                Finding(
                    rule="mesh",
                    severity="warn" if allow_non_watertight else "fail",
                    message=(
                        f"Object {obj_name} is not watertight "
                        f"(open_edges={obj_open}, non_manifold_edges={obj_non_manifold})."
                    ),
                    plain="the mesh has open holes or non-manifold edges that the slicer has to guess at",
                    value=float(obj_open + obj_non_manifold),
                    object_name=obj_name,
                )
            )

        if profile == "detailed-character":
            if size[2] < eff_char_floor:
                raw_findings.append(
                    Finding(
                        rule="character_scale",
                        severity="fail",
                        message=(
                            f"Object {obj_name} height {size[2]}mm is below the {eff_char_floor:.1f}mm "
                            f"detailed-character floor for a {nozzle_mm:g}mm nozzle (risks smeared face/eye bands). "
                            f"Scale up to >= {eff_char_floor:.0f}mm or switch to --profile simple-block."
                        ),
                        plain=f"detailed character is only {size[2]:.0f}mm tall (needs >= {eff_char_floor:.0f}mm for crisp facial details)",
                        value=size[2],
                        object_name=obj_name,
                    )
                )

        if input_path.suffix.lower() == ".3mf" and printer_profile.bed_exclude_zones:
            for zx0, zy0, zx1, zy1 in printer_profile.bed_exclude_zones:
                if (
                    omin[0] < zx1 - 1e-6
                    and omax[0] > zx0 + 1e-6
                    and omin[1] < zy1 - 1e-6
                    and omax[1] > zy0 + 1e-6
                    and mesh_overlaps_xy_zone(merged_verts, merged_faces, (zx0, zy0, zx1, zy1))
                ):
                    raw_findings.append(
                        Finding(
                            rule="bed_exclude_zone",
                            severity="fail",
                            message=(
                                f"Object {obj_name} (X=[{omin[0]:.1f}..{omax[0]:.1f}], Y=[{omin[1]:.1f}..{omax[1]:.1f}]) "
                                f"overlaps {printer_profile.name} bed exclusion zone "
                                f"X=[{zx0:g}..{zx1:g}], Y=[{zy0:g}..{zy1:g}] (filament cutter keepout)."
                            ),
                            plain=f"this part overlaps the {printer_profile.name} front-left filament cutter corner",
                            value=max(0.0, min(omax[0], zx1) - max(omin[0], zx0)),
                            where=(min(omax[0], zx1), min(omax[1], zy1), max(0.0, omin[2])),
                            object_name=obj_name,
                        )
                    )

        if hw_max_height_mm is not None and size[2] > hw_max_height_mm + 1e-6:
            raw_findings.append(
                Finding(
                    rule="hardware_height",
                    severity="fail",
                    message=(
                        f"Object {obj_name} height {size[2]}mm exceeds hardware max_shell_height_mm "
                        f"{hw_max_height_mm:.1f}mm ({', '.join(h['id'] for h in hw_specs)}). "
                        "Lower shell height and center of gravity so the mechanism does not stall or tip."
                    ),
                    plain=f"part is {size[2]:.1f}mm tall, over the {hw_max_height_mm:.0f}mm limit for this mechanism",
                    value=size[2],
                    object_name=obj_name,
                )
            )

        # Expanded pure-stdlib FDM physics checks
        normals, areas, centroids, _ = _face_geom(merged_verts, merged_faces)
        multi_part = len(obj["parts"]) > 1

        raw_findings.extend(_check_connected_solids(merged_verts, merged_faces, obj_name, multi_part=multi_part))
        raw_findings.extend(
            _check_build_volume(size, bed_mm, obj_name, shared_mm=shared_mm, nozzle_volumes=nozzle_volumes)
        )
        if not floating:
            raw_findings.extend(_check_floating_regions(merged_verts, merged_faces, omin[2], z_tolerance_mm, obj_name))
        raw_findings.extend(
            _check_overhang(merged_verts, merged_faces, normals, areas, centroids, omin[2], overhang_limit_deg, obj_name)
        )
        if profile != "hueforge":
            raw_findings.extend(
                _check_min_wall(merged_verts, merged_faces, normals, areas, centroids, resolved_min_wall, obj_name)
            )
        raw_findings.extend(_check_hole_ceiling(merged_verts, merged_faces, omin[2], obj_name))
        raw_findings.extend(
            _check_warp_and_stability(merged_verts, merged_faces, normals, areas, centroids, omin[2], z_max, material, obj_name)
        )
        raw_findings.extend(_check_skinny_pins(merged_verts, merged_faces, normals, omin[2], z_max, obj_name))

        obj_reports.append(
            {
                "id": obj["id"],
                "name": obj_name,
                "vertex_count": obj_verts,
                "triangle_count": obj_tris,
                "bbox_min": [round(v, 3) for v in omin],
                "bbox_max": [round(v, 3) for v in omax],
                "size_mm": size,
                "z_min": z_min,
                "floating": floating,
                "is_watertight": obj_watertight,
                "open_edges": obj_open,
                "non_manifold_edges": obj_non_manifold,
            }
        )

    # Apply --accept RULE=COUNT baseline suppression
    by_rule_counts: Counter = Counter(f.rule for f in raw_findings)
    active_findings: List[Finding] = []
    accepted_findings: List[Finding] = []
    for f in raw_findings:
        limit = accepted_map.get(f.rule, 0)
        if limit > 0 and by_rule_counts[f.rule] <= limit:
            accepted_findings.append(f)
        else:
            active_findings.append(f)

    active_findings.sort(key=lambda f: (f.severity != "fail", f.rule))
    for f in active_findings:
        if f.severity == "fail" or (strict_warnings and f.severity == "warn"):
            blockers.append(f.message)
        else:
            warnings.append(f.message)

    png_generated = False
    png_path_str: Optional[str] = None
    render_note: Optional[str] = None
    if render_png and total_triangles > 0:
        target_png = out_png or input_path.with_name(f"{input_path.stem}_turnaround.png")
        ok, note = _render_turnaround_png(
            scene,
            target_png,
            title=input_path.name,
            views_mode=views,
            cut=parsed_cut,
        )
        png_generated = ok
        png_path_str = str(target_png.resolve()) if ok else None
        render_note = note
        if note:
            warnings.append(note)

    verdict = "PASS" if not blockers else "BLOCKED"
    receipt = {
        "schema_version": "2.0",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input_path": str(input_path.resolve()),
        "input_name": input_path.name,
        "input_sha256": sha256_file(input_path),
        "profile": profile,
        "material": material.lower(),
        "nozzle_mm": nozzle_mm,
        "min_wall_mm": resolved_min_wall,
        "overhang_limit_deg": overhang_limit_deg,
        "printer": printer_profile.key,
        "bed_mm": list(bed_mm),
        "all_nozzle_reach_mm": list(shared_mm) if shared_mm else None,
        "views": views,
        "cut": parsed_cut[2] if parsed_cut else None,
        "hardware_specs": hw_specs,
        "hardware_max_height_mm": hw_max_height_mm,
        "verdict": verdict,
        "blockers": blockers,
        "warnings": warnings,
        "findings": [f.to_dict() for f in active_findings],
        "accepted_findings": [f.to_dict() for f in accepted_findings],
        "png_generated": png_generated,
        "png_path": png_path_str,
        "render_note": render_note,
        "objects": obj_reports,
        "plate_summary": {
            "object_count": len(obj_reports),
            "total_triangles": total_triangles,
            "size_mm": [round(plate_max[i] - plate_min[i], 2) for i in range(3)] if total_triangles else [0.0, 0.0, 0.0],
            "z_min": round(plate_min[2], 3) if total_triangles else 0.0,
            "z_max": round(plate_max[2], 3) if total_triangles else 0.0,
            "is_watertight": all_watertight and total_triangles > 0,
            "has_paint_color": bool(scene["has_paint_color"]),
            "extruders_used": scene["extruders_used"],
        },
    }

    target_receipt = receipt_path or input_path.with_name("cad-preview-receipt.json")
    target_receipt.parent.mkdir(parents=True, exist_ok=True)
    target_receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    receipt["receipt_path"] = str(target_receipt.resolve())
    return receipt


# ---------------------------------------------------------------------------
# Pure-stdlib assembled-state collision, clearance, and occlusion verification
# ---------------------------------------------------------------------------

def _vsub(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> Tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _vdot(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _vcross(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> Tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _mesh_bbox(verts: Sequence[Tuple[float, float, float]]) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
    if not verts:
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    xs = [v[0] for v in verts]
    ys = [v[1] for v in verts]
    zs = [v[2] for v in verts]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _transform_verts_pose(
    verts: Sequence[Tuple[float, float, float]],
    translate: Sequence[float],
    rotate_deg: Sequence[float],
    pivot: Tuple[float, float, float],
) -> List[Tuple[float, float, float]]:
    """Apply extrinsic XYZ Euler rotation (Rx -> Ry -> Rz) around pivot, then translate."""
    rx, ry, rz = (math.radians(float(rotate_deg[0])), math.radians(float(rotate_deg[1])), math.radians(float(rotate_deg[2])))
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    px, py, pz = pivot
    tx, ty, tz = float(translate[0]), float(translate[1]), float(translate[2])

    # R = Rz * Ry * Rx
    r00 = cz * cy
    r01 = cz * sy * sx - sz * cx
    r02 = cz * sy * cx + sz * sx
    r10 = sz * cy
    r11 = sz * sy * sx + cz * cx
    r12 = sz * sy * cx - cz * sx
    r20 = -sy
    r21 = cy * sx
    r22 = cy * cx

    out: List[Tuple[float, float, float]] = []
    for x, y, z in verts:
        dx, dy, dz = x - px, y - py, z - pz
        nx = r00 * dx + r01 * dy + r02 * dz + px + tx
        ny = r10 * dx + r11 * dy + r12 * dz + py + ty
        nz = r20 * dx + r21 * dy + r22 * dz + pz + tz
        out.append((nx, ny, nz))
    return out


def _segment_intersects_triangle(
    p0: Tuple[float, float, float],
    p1: Tuple[float, float, float],
    v0: Tuple[float, float, float],
    v1: Tuple[float, float, float],
    v2: Tuple[float, float, float],
) -> bool:
    """Bounded Moller-Trumbore segment [p0, p1] vs triangle (v0, v1, v2)."""
    eps = 1e-7
    d = _vsub(p1, p0)
    e1 = _vsub(v1, v0)
    e2 = _vsub(v2, v0)
    h = _vcross(d, e2)
    a = _vdot(e1, h)
    if abs(a) < 1e-10:
        return False
    f = 1.0 / a
    s = _vsub(p0, v0)
    u = f * _vdot(s, h)
    if u < -eps or u > 1.0 + eps:
        return False
    q = _vcross(s, e1)
    v = f * _vdot(d, q)
    if v < -eps or (u + v) > 1.0 + eps:
        return False
    t = f * _vdot(e2, q)
    return (-eps <= t <= 1.0 + eps)


def _orient2d(a: Tuple[float, float], b: Tuple[float, float], c: Tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_seg2d(a: Tuple[float, float], b: Tuple[float, float], p: Tuple[float, float], eps: float = 1e-7) -> bool:
    return (
        min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
    )


def _seg2d_intersect(
    a1: Tuple[float, float],
    a2: Tuple[float, float],
    b1: Tuple[float, float],
    b2: Tuple[float, float],
) -> bool:
    eps = 1e-7
    o1 = _orient2d(a1, a2, b1)
    o2 = _orient2d(a1, a2, b2)
    o3 = _orient2d(b1, b2, a1)
    o4 = _orient2d(b1, b2, a2)
    if ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and (
        (o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)
    ):
        return True
    if abs(o1) <= eps and _on_seg2d(a1, a2, b1, eps):
        return True
    if abs(o2) <= eps and _on_seg2d(a1, a2, b2, eps):
        return True
    if abs(o3) <= eps and _on_seg2d(b1, b2, a1, eps):
        return True
    if abs(o4) <= eps and _on_seg2d(b1, b2, a2, eps):
        return True
    return False


def _pt_in_tri2d(
    p: Tuple[float, float],
    a: Tuple[float, float],
    b: Tuple[float, float],
    c: Tuple[float, float],
) -> bool:
    eps = 1e-7
    d1 = _orient2d(a, b, p)
    d2 = _orient2d(b, c, p)
    d3 = _orient2d(c, a, p)
    has_neg = (d1 < -eps) or (d2 < -eps) or (d3 < -eps)
    has_pos = (d1 > eps) or (d2 > eps) or (d3 > eps)
    return not (has_neg and has_pos)


def _coplanar_triangles_overlap(
    a0: Tuple[float, float, float],
    a1: Tuple[float, float, float],
    a2: Tuple[float, float, float],
    b0: Tuple[float, float, float],
    b1: Tuple[float, float, float],
    b2: Tuple[float, float, float],
    nb: Tuple[float, float, float],
) -> bool:
    nlen = math.sqrt(_vdot(nb, nb))
    if nlen < 1e-12:
        return False
    tol = 1e-5 * nlen
    if (
        abs(_vdot(_vsub(a0, b0), nb)) > tol
        or abs(_vdot(_vsub(a1, b0), nb)) > tol
        or abs(_vdot(_vsub(a2, b0), nb)) > tol
    ):
        return False
    ax, ay, az = abs(nb[0]), abs(nb[1]), abs(nb[2])
    if ax >= ay and ax >= az:
        i0, i1 = 1, 2
    elif ay >= ax and ay >= az:
        i0, i1 = 0, 2
    else:
        i0, i1 = 0, 1
    pa = ((a0[i0], a0[i1]), (a1[i0], a1[i1]), (a2[i0], a2[i1]))
    pb = ((b0[i0], b0[i1]), (b1[i0], b1[i1]), (b2[i0], b2[i1]))
    for i in range(3):
        ea0, ea1 = pa[i], pa[(i + 1) % 3]
        for j in range(3):
            if _seg2d_intersect(ea0, ea1, pb[j], pb[(j + 1) % 3]):
                return True
    return _pt_in_tri2d(pa[0], pb[0], pb[1], pb[2]) or _pt_in_tri2d(pb[0], pa[0], pa[1], pa[2])


def _triangles_intersect(
    a0: Tuple[float, float, float],
    a1: Tuple[float, float, float],
    a2: Tuple[float, float, float],
    b0: Tuple[float, float, float],
    b1: Tuple[float, float, float],
    b2: Tuple[float, float, float],
) -> bool:
    # Fast AABB reject
    if (
        max(a0[0], a1[0], a2[0]) < min(b0[0], b1[0], b2[0]) - 1e-7
        or min(a0[0], a1[0], a2[0]) > max(b0[0], b1[0], b2[0]) + 1e-7
        or max(a0[1], a1[1], a2[1]) < min(b0[1], b1[1], b2[1]) - 1e-7
        or min(a0[1], a1[1], a2[1]) > max(b0[1], b1[1], b2[1]) + 1e-7
        or max(a0[2], a1[2], a2[2]) < min(b0[2], b1[2], b2[2]) - 1e-7
        or min(a0[2], a1[2], a2[2]) > max(b0[2], b1[2], b2[2]) + 1e-7
    ):
        return False

    for p0, p1 in ((a0, a1), (a1, a2), (a2, a0)):
        if _segment_intersects_triangle(p0, p1, b0, b1, b2):
            return True
    for p0, p1 in ((b0, b1), (b1, b2), (b2, b0)):
        if _segment_intersects_triangle(p0, p1, a0, a1, a2):
            return True
    nb = _vcross(_vsub(b1, b0), _vsub(b2, b0))
    return _coplanar_triangles_overlap(a0, a1, a2, b0, b1, b2, nb)


def _point_tri_dist2(
    p: Tuple[float, float, float],
    a: Tuple[float, float, float],
    b: Tuple[float, float, float],
    c: Tuple[float, float, float],
) -> float:
    """Exact squared distance from point p to triangle (a, b, c) (Ericson RTCD)."""
    ab = _vsub(b, a)
    ac = _vsub(c, a)
    ap = _vsub(p, a)
    d1 = _vdot(ab, ap)
    d2 = _vdot(ac, ap)
    if d1 <= 0.0 and d2 <= 0.0:
        return _vdot(ap, ap)
    bp = _vsub(p, b)
    d3 = _vdot(ab, bp)
    d4 = _vdot(ac, bp)
    if d3 >= 0.0 and d4 <= d3:
        return _vdot(bp, bp)
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / (d1 - d3) if abs(d1 - d3) > 1e-12 else 0.0
        q = (a[0] + v * ab[0], a[1] + v * ab[1], a[2] + v * ab[2])
        dq = _vsub(p, q)
        return _vdot(dq, dq)
    cp = _vsub(p, c)
    d5 = _vdot(ab, cp)
    d6 = _vdot(ac, cp)
    if d6 >= 0.0 and d5 <= d6:
        return _vdot(cp, cp)
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / (d2 - d6) if abs(d2 - d6) > 1e-12 else 0.0
        q = (a[0] + w * ac[0], a[1] + w * ac[1], a[2] + w * ac[2])
        dq = _vsub(p, q)
        return _vdot(dq, dq)
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        denom = (d4 - d3) + (d5 - d6)
        w = (d4 - d3) / denom if abs(denom) > 1e-12 else 0.0
        bc = _vsub(c, b)
        q = (b[0] + w * bc[0], b[1] + w * bc[1], b[2] + w * bc[2])
        dq = _vsub(p, q)
        return _vdot(dq, dq)
    denom = va + vb + vc
    if abs(denom) <= 1e-12:
        return _vdot(ap, ap)
    v = vb / denom
    w = vc / denom
    q = (a[0] + ab[0] * v + ac[0] * w, a[1] + ab[1] * v + ac[1] * w, a[2] + ab[2] * v + ac[2] * w)
    dq = _vsub(p, q)
    return _vdot(dq, dq)


def _seg_seg_dist2(
    p1: Tuple[float, float, float],
    q1: Tuple[float, float, float],
    p2: Tuple[float, float, float],
    q2: Tuple[float, float, float],
) -> float:
    """Exact squared distance between 3D segments [p1, q1] and [p2, q2] (Ericson RTCD)."""
    d1 = _vsub(q1, p1)
    d2 = _vsub(q2, p2)
    r = _vsub(p1, p2)
    a = _vdot(d1, d1)
    e = _vdot(d2, d2)
    f = _vdot(d2, r)
    eps = 1e-12
    if a <= eps and e <= eps:
        return _vdot(r, r)
    if a <= eps:
        s = 0.0
        t = max(0.0, min(1.0, f / e))
    else:
        c = _vdot(d1, r)
        if e <= eps:
            t = 0.0
            s = max(0.0, min(1.0, -c / a))
        else:
            b = _vdot(d1, d2)
            denom = a * e - b * b
            s = max(0.0, min(1.0, (b * f - c * e) / denom)) if denom > eps else 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t = 0.0
                s = max(0.0, min(1.0, -c / a))
            elif t > 1.0:
                t = 1.0
                s = max(0.0, min(1.0, (b - c) / a))
    c1 = (p1[0] + d1[0] * s, p1[1] + d1[1] * s, p1[2] + d1[2] * s)
    c2 = (p2[0] + d2[0] * t, p2[1] + d2[1] * t, p2[2] + d2[2] * t)
    diff = _vsub(c1, c2)
    return _vdot(diff, diff)


def _triangle_triangle_dist(
    a0: Tuple[float, float, float],
    a1: Tuple[float, float, float],
    a2: Tuple[float, float, float],
    b0: Tuple[float, float, float],
    b1: Tuple[float, float, float],
    b2: Tuple[float, float, float],
) -> float:
    best = math.inf
    edges_a = ((a0, a1), (a1, a2), (a2, a0))
    edges_b = ((b0, b1), (b1, b2), (b2, b0))
    for ea0, ea1 in edges_a:
        for eb0, eb1 in edges_b:
            d2 = _seg_seg_dist2(ea0, ea1, eb0, eb1)
            if d2 < best:
                best = d2
    for pt in (a0, a1, a2):
        d2 = _point_tri_dist2(pt, b0, b1, b2)
        if d2 < best:
            best = d2
    for pt in (b0, b1, b2):
        d2 = _point_tri_dist2(pt, a0, a1, a2)
        if d2 < best:
            best = d2
    return math.sqrt(max(0.0, best))


def _connected_component_sample_points(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
) -> List[Tuple[float, float, float]]:
    """Return one representative vertex from each connected triangle component so buried sub-solids cannot escape containment checks."""
    if not verts or not faces:
        return []
    adj: Dict[int, List[int]] = defaultdict(list)
    used_verts: List[int] = []
    seen_in_faces: set = set()
    for a, b, c in faces:
        adj[a].append(b)
        adj[a].append(c)
        adj[b].append(a)
        adj[b].append(c)
        adj[c].append(a)
        adj[c].append(b)
        for idx in (a, b, c):
            if idx not in seen_in_faces:
                seen_in_faces.add(idx)
                used_verts.append(idx)

    visited: set = set()
    samples: List[Tuple[float, float, float]] = []
    for start in used_verts:
        if start in visited:
            continue
        samples.append(verts[start])
        q = deque([start])
        visited.add(start)
        while q:
            cur = q.popleft()
            for nxt in adj.get(cur, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    q.append(nxt)
    return samples


def _point_in_mesh(
    pt: Tuple[float, float, float],
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    bmin: Tuple[float, float, float],
    bmax: Tuple[float, float, float],
) -> bool:
    if (
        pt[0] < bmin[0] - 1e-6 or pt[0] > bmax[0] + 1e-6
        or pt[1] < bmin[1] - 1e-6 or pt[1] > bmax[1] + 1e-6
        or pt[2] < bmin[2] - 1e-6 or pt[2] > bmax[2] + 1e-6
    ):
        return False
    # Irrational-slope ray avoids hitting shared edges/vertices on axis-aligned CAD meshes
    dx, dy, dz = 0.9238795325, 0.3431227191, 0.1715613595
    hits = 0
    for a, b, c in faces:
        t = _ray_hits_triangle(*pt, dx, dy, dz, verts[a], verts[b], verts[c])
        if t is not None and t > 1e-6:
            hits += 1
    return (hits % 2) == 1


def _check_pair_collision_and_clearance(
    inst_a: Dict[str, Any],
    inst_b: Dict[str, Any],
    min_clearance_mm: float,
    max_tri_pair_tests: int = 250000,
) -> Tuple[str, Optional[float]]:
    """Exact pure-stdlib triangle-triangle intersection, containment, and clearance check between two posed instances.

    Returns (status, min_distance_mm) where status in {'clear', 'collision', 'clearance', 'inconclusive'}.
    """
    amin, amax = inst_a["bbox_min"], inst_a["bbox_max"]
    bmin, bmax = inst_b["bbox_min"], inst_b["bbox_max"]
    pad = max(float(min_clearance_mm), 1e-4)
    ox0 = max(amin[0], bmin[0]) - pad
    oy0 = max(amin[1], bmin[1]) - pad
    oz0 = max(amin[2], bmin[2]) - pad
    ox1 = min(amax[0], bmax[0]) + pad
    oy1 = min(amax[1], bmax[1]) + pad
    oz1 = min(amax[2], bmax[2]) + pad
    if ox0 > ox1 or oy0 > oy1 or oz0 > oz1:
        return "clear", None

    va, fa = inst_a["verts"], inst_a["faces"]
    vb, fb = inst_b["verts"], inst_b["faces"]

    def filter_tris(
        verts: Sequence[Tuple[float, float, float]],
        faces: Sequence[Tuple[int, int, int]],
    ) -> List[Tuple[int, Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float, float, float, float]]]:
        out = []
        for idx, (i0, i1, i2) in enumerate(faces):
            p0, p1, p2 = verts[i0], verts[i1], verts[i2]
            tx0 = min(p0[0], p1[0], p2[0])
            tx1 = max(p0[0], p1[0], p2[0])
            if tx1 < ox0 or tx0 > ox1:
                continue
            ty0 = min(p0[1], p1[1], p2[1])
            ty1 = max(p0[1], p1[1], p2[1])
            if ty1 < oy0 or ty0 > oy1:
                continue
            tz0 = min(p0[2], p1[2], p2[2])
            tz1 = max(p0[2], p1[2], p2[2])
            if tz1 < oz0 or tz0 > oz1:
                continue
            out.append((idx, p0, p1, p2, (tx0, ty0, tz0, tx1, ty1, tz1)))
        return out

    cand_a = filter_tris(va, fa)
    cand_b = filter_tris(vb, fb)

    if cand_a and cand_b:
        span = max(ox1 - ox0, oy1 - oy0, oz1 - oz0, 1.0)
        cell = max(min_clearance_mm * 2.0, span / 12.0, 2.0)
        inv_cell = 1.0 / cell
        grid: Dict[Tuple[int, int, int], List[int]] = defaultdict(list)
        for bi, (_, _, _, _, (bx0, by0, bz0, bx1, by1, bz1)) in enumerate(cand_b):
            gx0 = int(math.floor((bx0 - pad) * inv_cell))
            gx1 = int(math.floor((bx1 + pad) * inv_cell))
            gy0 = int(math.floor((by0 - pad) * inv_cell))
            gy1 = int(math.floor((by1 + pad) * inv_cell))
            gz0 = int(math.floor((bz0 - pad) * inv_cell))
            gz1 = int(math.floor((bz1 + pad) * inv_cell))
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    for gz in range(gz0, gz1 + 1):
                        grid[(gx, gy, gz)].append(bi)

        min_dist = math.inf
        tests = 0
        for ai, (_, a0, a1, a2, (ax0, ay0, az0, ax1, ay1, az1)) in enumerate(cand_a):
            gx0 = int(math.floor(ax0 * inv_cell))
            gx1 = int(math.floor(ax1 * inv_cell))
            gy0 = int(math.floor(ay0 * inv_cell))
            gy1 = int(math.floor(ay1 * inv_cell))
            gz0 = int(math.floor(az0 * inv_cell))
            gz1 = int(math.floor(az1 * inv_cell))
            seen_b: set = set()
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    for gz in range(gz0, gz1 + 1):
                        bucket = grid.get((gx, gy, gz))
                        if not bucket:
                            continue
                        for bi in bucket:
                            if bi in seen_b:
                                continue
                            seen_b.add(bi)
                            _, b0, b1, b2, (bx0, by0, bz0, bx1, by1, bz1) = cand_b[bi]
                            if (
                                ax1 + pad < bx0 or ax0 - pad > bx1
                                or ay1 + pad < by0 or ay0 - pad > by1
                                or az1 + pad < bz0 or az0 - pad > bz1
                            ):
                                continue
                            tests += 1
                            if tests > max_tri_pair_tests:
                                return "inconclusive", None
                            if _triangles_intersect(a0, a1, a2, b0, b1, b2):
                                return "collision", 0.0
                            if min_clearance_mm > 0.0:
                                d = _triangle_triangle_dist(a0, a1, a2, b0, b1, b2)
                                if d < min_dist:
                                    min_dist = d
    else:
        min_dist = math.inf

    # Containment check (wholly nested solid or buried sub-solid in a multipart mesh with zero surface crossing)
    if (
        amin[0] <= bmax[0] and amax[0] >= bmin[0]
        and amin[1] <= bmax[1] and amax[1] >= bmin[1]
        and amin[2] <= bmax[2] and amax[2] >= bmin[2]
    ):
        pts_b = inst_b.get("component_sample_pts") or (vb[:1] if vb else [])
        for pt in pts_b:
            if _point_in_mesh(pt, va, fa, amin, amax):
                return "collision", 0.0
        pts_a = inst_a.get("component_sample_pts") or (va[:1] if va else [])
        for pt in pts_a:
            if _point_in_mesh(pt, vb, fb, bmin, bmax):
                return "collision", 0.0

    if min_clearance_mm > 0.0 and min_dist < min_clearance_mm - 1e-6:
        return "clearance", round(min_dist, 3)
    return "clear", (round(min_dist, 3) if min_dist < math.inf else None)


_FACING_PROJECTION = {
    "-Y": lambda p: (p[0], p[2], -p[1]),   # eye at -Y looking +Y: nearer = smaller Y -> larger depth = -Y
    "+Y": lambda p: (-p[0], p[2], p[1]),
    "-X": lambda p: (-p[1], p[2], -p[0]),
    "+X": lambda p: (p[1], p[2], p[0]),
    "-Z": lambda p: (p[0], p[1], -p[2]),
    "+Z": lambda p: (p[0], -p[1], p[2]),
}


def _check_occlusion_zone(
    zone: Mapping[str, Any],
    instances: Sequence[Dict[str, Any]],
    resolution: int = 160,
) -> List[Dict[str, Any]]:
    """Depth-tested orthographic silhouette occlusion check for a protected zone."""
    name = str(zone.get("name") or "protected_zone")
    facing = str(zone.get("facing") or "-Y").strip().upper()
    if facing not in _FACING_PROJECTION:
        raise ValueError(f"no_occlude_zones[{name!r}] has invalid facing {facing!r}; choose from {sorted(_FACING_PROJECTION)}")
    box = zone.get("box_mm")
    if not isinstance(box, list) or len(box) != 2 or len(box[0]) != 3 or len(box[1]) != 3:
        raise ValueError(f"no_occlude_zones[{name!r}] requires box_mm: [[x0,y0,z0],[x1,y1,z1]]")
    x0, y0, z0 = (min(float(box[0][i]), float(box[1][i])) for i in range(3))
    x1, y1, z1 = (max(float(box[0][i]), float(box[1][i])) for i in range(3))
    patterns = zone.get("protect_from")
    if not isinstance(patterns, list) or not patterns:
        raise ValueError(f"no_occlude_zones[{name!r}] requires non-empty protect_from pattern list")

    matched_instances: List[Dict[str, Any]] = []
    seen_ids: set = set()
    for pat in patterns:
        pat_str = str(pat)
        hits = [
            inst for inst in instances
            if fnmatch.fnmatch(inst["instance_id"], pat_str) or fnmatch.fnmatch(inst["object_name"], pat_str)
        ]
        if not hits:
            raise ValueError(
                f"no_occlude_zones[{name!r}] protect_from pattern {pat_str!r} matched zero posed instances."
            )
        for inst in hits:
            if inst["instance_id"] not in seen_ids:
                seen_ids.add(inst["instance_id"])
                matched_instances.append(inst)

    proj = _FACING_PROJECTION[facing]
    box_corners = [
        (cx, cy, cz)
        for cx in (x0, x1)
        for cy in (y0, y1)
        for cz in (z0, z1)
    ]
    p_corners = [proj(c) for c in box_corners]
    u_min = min(p[0] for p in p_corners)
    u_max = max(p[0] for p in p_corners)
    v_min = min(p[1] for p in p_corners)
    v_max = max(p[1] for p in p_corners)
    zone_front_depth = max(p[2] for p in p_corners)
    u_span = max(u_max - u_min, 1e-4)
    v_span = max(v_max - v_min, 1e-4)

    # Map [u_min..u_max] x [v_min..v_max] onto [2..resolution-3]
    margin = 2.0
    usable = float(resolution - 4)
    su = usable / u_span
    sv = usable / v_span

    def to_px(pt: Tuple[float, float, float]) -> Tuple[float, float, float]:
        u, v, d = proj(pt)
        return (margin + (u - u_min) * su, margin + (v_max - v) * sv, d)

    # Zone silhouette pixels: exact rectangle inside [2..resolution-3]
    zone_rgb = bytearray(resolution * resolution * 3)
    zone_zbuf = [-math.inf] * (resolution * resolution)
    r0 = (margin, margin, zone_front_depth)
    r1 = (margin + usable, margin, zone_front_depth)
    r2 = (margin + usable, margin + usable, zone_front_depth)
    r3 = (margin, margin + usable, zone_front_depth)
    _fill_triangle_zbuf(zone_rgb, zone_zbuf, resolution, resolution, r0, r1, r2, (255, 255, 255))
    _fill_triangle_zbuf(zone_rgb, zone_zbuf, resolution, resolution, r0, r2, r3, (255, 255, 255))
    zone_pixels = [idx for idx, z in enumerate(zone_zbuf) if z > -1e30]
    if not zone_pixels:
        return []

    violations: List[Dict[str, Any]] = []
    for inst in matched_instances:
        acc_rgb = bytearray(resolution * resolution * 3)
        acc_zbuf = [-math.inf] * (resolution * resolution)
        verts = inst["verts"]
        for i0, i1, i2 in inst["faces"]:
            _fill_triangle_zbuf(
                acc_rgb,
                acc_zbuf,
                resolution,
                resolution,
                to_px(verts[i0]),
                to_px(verts[i1]),
                to_px(verts[i2]),
                (255, 0, 0),
            )
        occluded_px = sum(1 for idx in zone_pixels if acc_zbuf[idx] > zone_zbuf[idx] + 1e-3)
        if occluded_px >= max(4, int(len(zone_pixels) * 0.005)):
            pct = round(100.0 * occluded_px / len(zone_pixels), 1)
            violations.append(
                {
                    "zone": name,
                    "facing": facing,
                    "instance_id": inst["instance_id"],
                    "object_name": inst["object_name"],
                    "occluded_pct": pct,
                }
            )
    return violations


def assemble_check(
    input_path: Path,
    poses_path: Path,
    out_png: Optional[Path] = None,
    receipt_path: Optional[Path] = None,
    min_clearance_mm: float = 0.0,
    hardware: Optional[Sequence[str]] = None,
    render_png: bool = True,
    max_tri_pair_tests: int = 250000,
    additional_plates: Sequence[Path] = (),
) -> Dict[str, Any]:
    """Check local meshes, numbering build indices consecutively across the supplied plates."""
    if not input_path.is_file():
        raise FileNotFoundError(f"Input CAD/3MF file not found: {input_path}")
    if not poses_path.is_file():
        raise FileNotFoundError(f"Assembly poses file not found: {poses_path}")
    if not math.isfinite(float(min_clearance_mm)) or float(min_clearance_mm) < 0.0:
        raise ValueError(f"min_clearance_mm must be finite and >= 0, got {min_clearance_mm}")

    hw_max_height_mm, hw_specs = _resolve_hardware_height_cap(hardware)
    poses_cfg = json.loads(poses_path.read_text(encoding="utf-8"))
    if not isinstance(poses_cfg, dict) or not isinstance(poses_cfg.get("poses"), list) or not poses_cfg["poses"]:
        raise ValueError(f"{poses_path.name} must contain a non-empty 'poses' list.")

    # Strip build-plate <item transform=...> offsets while keeping component-local geometry intact
    scene = _load_scene(input_path, apply_build_transform=False)
    for plate in additional_plates:
        extra = _load_scene(plate, apply_build_transform=False)
        if extra["palette"] != scene["palette"]:
            raise ValueError("Assembly plates need a shared palette")
        scene["unresolved_refs"].extend(extra["unresolved_refs"])
        for obj in extra["objects"]:
            obj["build_index"] = len(scene["objects"])
            scene["objects"].append(obj)
    if scene.get("unresolved_refs"):
        raise ValueError("Unresolved 3MF references: " + "; ".join(scene["unresolved_refs"]))

    by_name: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_id: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_build_idx: Dict[int, Dict[str, Any]] = {}
    for fallback_idx, obj in enumerate(scene["objects"]):
        bidx = int(obj.get("build_index", fallback_idx))
        obj["build_index"] = bidx
        by_name[str(obj["name"])].append(obj)
        by_id[str(obj["id"])].append(obj)
        by_build_idx[bidx] = obj

    exclude_patterns = [str(p) for p in (poses_cfg.get("exclude") or [])]
    posed_instances: List[Dict[str, Any]] = []
    used_build_indices: set = set()
    seen_inst_ids: set = set()

    for idx, entry in enumerate(poses_cfg["poses"]):
        if not isinstance(entry, dict):
            raise ValueError(f"poses[{idx}] must be a JSON object.")
        build_idx_ref = entry.get("build_index")
        obj_id_ref = entry.get("object_id")
        obj_name_ref = entry.get("object")

        if build_idx_ref is not None:
            if isinstance(build_idx_ref, bool) or not isinstance(build_idx_ref, int):
                raise ValueError(f"poses[{idx}] build_index must be an integer, got {build_idx_ref!r}.")
            src_obj = by_build_idx.get(build_idx_ref)
            if src_obj is None:
                raise ValueError(f"poses[{idx}] references unknown build_index {build_idx_ref!r}.")
            if obj_id_ref is not None and str(src_obj["id"]) != str(obj_id_ref):
                raise ValueError(f"poses[{idx}] build_index {build_idx_ref} has object_id {src_obj['id']!r}, not {obj_id_ref!r}.")
            if obj_name_ref is not None and str(src_obj["name"]) != str(obj_name_ref):
                raise ValueError(f"poses[{idx}] build_index {build_idx_ref} has name {src_obj['name']!r}, not {obj_name_ref!r}.")
        elif obj_id_ref is not None:
            matches = by_id.get(str(obj_id_ref)) or []
            if len(matches) == 0:
                raise ValueError(f"poses[{idx}] references unknown object_id {obj_id_ref!r}.")
            if len(matches) > 1:
                raise ValueError(
                    f"poses[{idx}] object_id {obj_id_ref!r} appears in {len(matches)} repeated build items; "
                    "specify 'build_index' to pose each copy explicitly."
                )
            src_obj = matches[0]
        elif obj_name_ref is not None:
            matches = by_name.get(str(obj_name_ref)) or []
            if len(matches) == 0:
                raise ValueError(
                    f"poses[{idx}] references unknown object {obj_name_ref!r}. Available: {sorted(by_name)}"
                )
            if len(matches) > 1:
                raise ValueError(
                    f"poses[{idx}] object name {obj_name_ref!r} is ambiguous ({len(matches)} build items); "
                    "specify 'build_index' (or unique 'object_id')."
                )
            src_obj = matches[0]
        else:
            raise ValueError(f"poses[{idx}] must specify 'object', 'object_id', or 'build_index'.")

        inst_id = str(entry.get("instance_id") or src_obj["name"])
        if inst_id in seen_inst_ids:
            raise ValueError(f"Duplicate instance_id {inst_id!r} in {poses_path.name}.")
        seen_inst_ids.add(inst_id)
        used_build_indices.add(int(src_obj["build_index"]))

        translate = entry.get("translate") or [0.0, 0.0, 0.0]
        rotate_deg = entry.get("rotate_deg") or [0.0, 0.0, 0.0]
        if len(translate) != 3 or len(rotate_deg) != 3:
            raise ValueError(f"poses[{idx}] translate and rotate_deg must each have 3 numbers.")

        raw_all_verts: List[Tuple[float, float, float]] = []
        for part in src_obj["parts"]:
            raw_all_verts.extend(part["verts"])
        rmin, rmax = _mesh_bbox(raw_all_verts)

        pivot_spec = entry.get("pivot", "origin")
        if pivot_spec == "origin":
            pivot = (0.0, 0.0, 0.0)
        elif pivot_spec == "bbox_center":
            pivot = ((rmin[0] + rmax[0]) * 0.5, (rmin[1] + rmax[1]) * 0.5, (rmin[2] + rmax[2]) * 0.5)
        elif isinstance(pivot_spec, list) and len(pivot_spec) == 3:
            pivot = (float(pivot_spec[0]), float(pivot_spec[1]), float(pivot_spec[2]))
        else:
            raise ValueError(f"poses[{idx}] invalid pivot {pivot_spec!r}; use 'origin', 'bbox_center', or [x,y,z].")

        posed_parts = []
        merged_verts: List[Tuple[float, float, float]] = []
        merged_faces: List[Tuple[int, int, int]] = []
        for part in src_obj["parts"]:
            tv = _transform_verts_pose(part["verts"], translate, rotate_deg, pivot)
            v_off = len(merged_verts)
            merged_verts.extend(tv)
            merged_faces.extend((a + v_off, b + v_off, c + v_off) for a, b, c in part["faces"])
            posed_parts.append(
                {
                    "part_id": part["part_id"],
                    "verts": tv,
                    "faces": part["faces"],
                    "tri_slots": part["tri_slots"],
                    "has_paint": part["has_paint"],
                }
            )
        bmin, bmax = _mesh_bbox(merged_verts)
        posed_instances.append(
            {
                "instance_id": inst_id,
                "build_index": int(src_obj["build_index"]),
                "object_id": str(src_obj["id"]),
                "object_name": str(src_obj["name"]),
                "role": str(entry.get("role") or "part"),
                "parts": posed_parts,
                "verts": merged_verts,
                "faces": merged_faces,
                "component_sample_pts": _connected_component_sample_points(merged_verts, merged_faces),
                "bbox_min": bmin,
                "bbox_max": bmax,
            }
        )

    # Every .3mf build item (including repeated copies of the same objectid) must be posed or explicitly excluded
    unaccounted = []
    for obj in scene["objects"]:
        bidx = int(obj["build_index"])
        oid = str(obj["id"])
        oname = str(obj["name"])
        if bidx in used_build_indices:
            continue
        item_key = f"{oid}#{bidx}"
        if any(fnmatch.fnmatch(oname, pat) or pat in (oid, item_key) for pat in exclude_patterns):
            continue
        unaccounted.append(f"{oname}[build_index={bidx}]")
    if unaccounted:
        raise ValueError(
            f"Build items in {input_path.name} are neither posed nor excluded in {poses_path.name}: {sorted(unaccounted)}"
        )

    # Validate allowed_contacts
    allowed_pairs: set = set()
    for pair in poses_cfg.get("allowed_contacts") or []:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError(f"Invalid allowed_contacts entry {pair!r}; expected [instance_a, instance_b].")
        a_id, b_id = str(pair[0]), str(pair[1])
        if a_id not in seen_inst_ids or b_id not in seen_inst_ids:
            raise ValueError(f"allowed_contacts references unknown instance_id in {pair!r}.")
        allowed_pairs.add(tuple(sorted((a_id, b_id))))

    findings: List[Finding] = []
    collisions: List[Dict[str, Any]] = []
    clearance_violations: List[Dict[str, Any]] = []
    inconclusive_pairs: List[Dict[str, Any]] = []
    pair_checks: List[Dict[str, Any]] = []

    for i in range(len(posed_instances)):
        for j in range(i + 1, len(posed_instances)):
            ia, ib = posed_instances[i], posed_instances[j]
            key = tuple(sorted((ia["instance_id"], ib["instance_id"])))
            if key in allowed_pairs:
                pair_checks.append({"pair": list(key), "status": "allowed_contact", "min_distance_mm": None})
                continue
            status, dist_mm = _check_pair_collision_and_clearance(
                ia, ib, min_clearance_mm=min_clearance_mm, max_tri_pair_tests=max_tri_pair_tests
            )
            pair_checks.append({"pair": list(key), "status": status, "min_distance_mm": dist_mm})
            if status == "collision":
                collisions.append({"pair": list(key), "min_distance_mm": 0.0})
                findings.append(
                    Finding(
                        rule="collision",
                        severity="fail",
                        message=f"Assembled parts collide: {key[0]} intersects {key[1]}.",
                        plain=f"{key[0]} and {key[1]} physically bump into each other when assembled",
                        value=0.0,
                        object_name=f"{key[0]}+{key[1]}",
                    )
                )
            elif status == "clearance":
                clearance_violations.append({"pair": list(key), "min_distance_mm": dist_mm})
                findings.append(
                    Finding(
                        rule="clearance",
                        severity="fail",
                        message=(
                            f"Assembled parts {key[0]} and {key[1]} have only {dist_mm}mm clearance "
                            f"(below --min-clearance-mm {min_clearance_mm}mm)."
                        ),
                        plain=f"{key[0]} and {key[1]} are only {dist_mm}mm apart when assembled",
                        value=dist_mm,
                        object_name=f"{key[0]}+{key[1]}",
                    )
                )
            elif status == "inconclusive":
                inconclusive_pairs.append({"pair": list(key)})
                findings.append(
                    Finding(
                        rule="collision",
                        severity="fail",
                        message=f"Collision check for {key[0]} vs {key[1]} exceeded triangle test budget ({max_tri_pair_tests}); result is INCONCLUSIVE.",
                        plain=f"could not finish collision test between {key[0]} and {key[1]} within triangle budget",
                        object_name=f"{key[0]}+{key[1]}",
                    )
                )

    occlusions: List[Dict[str, Any]] = []
    for zone in poses_cfg.get("no_occlude_zones") or []:
        for occ in _check_occlusion_zone(zone, posed_instances):
            occlusions.append(occ)
            findings.append(
                Finding(
                    rule="occlusion",
                    severity="fail",
                    message=(
                        f"Assembled part {occ['instance_id']} blocks {occ['occluded_pct']}% of protected zone "
                        f"{occ['zone']!r} from {occ['facing']} view."
                    ),
                    plain=f"{occ['instance_id']} covers {occ['occluded_pct']}% of {occ['zone']} from the front",
                    value=occ["occluded_pct"],
                    object_name=occ["instance_id"],
                )
            )

    # Assembled overall bounding box & hardware height budget
    all_mins = [inst["bbox_min"] for inst in posed_instances]
    all_maxs = [inst["bbox_max"] for inst in posed_instances]
    asm_min = [round(min(b[k] for b in all_mins), 3) for k in range(3)]
    asm_max = [round(max(b[k] for b in all_maxs), 3) for k in range(3)]
    asm_size = [round(asm_max[k] - asm_min[k], 2) for k in range(3)]
    asm_height = asm_size[2]

    if hw_max_height_mm is not None and asm_height > hw_max_height_mm + 1e-6:
        findings.append(
            Finding(
                rule="hardware_height",
                severity="fail",
                message=(
                    f"Assembled height {asm_height}mm exceeds hardware max_shell_height_mm "
                    f"{hw_max_height_mm:.1f}mm ({', '.join(h['id'] for h in hw_specs)})."
                ),
                plain=f"assembled height is {asm_height:.1f}mm, over the {hw_max_height_mm:.0f}mm mechanism limit",
                value=asm_height,
            )
        )

    assembled_scene = {
        "objects": [
            {"id": inst["instance_id"], "name": inst["instance_id"], "parts": inst["parts"]}
            for inst in posed_instances
        ],
        "palette": scene["palette"],
        "has_paint_color": scene["has_paint_color"],
        "extruders_used": scene["extruders_used"],
        "unresolved_refs": [],
    }
    png_generated = False
    png_path_str: Optional[str] = None
    render_note: Optional[str] = None
    if render_png:
        target_png = out_png or input_path.with_name(f"{input_path.stem}_assembled.png")
        ok, note = _render_turnaround_png(
            assembled_scene,
            target_png,
            title=f"ASSEMBLED {input_path.name}",
            views_mode="assembly",
        )
        png_generated = ok
        png_path_str = str(target_png.resolve()) if ok else None
        render_note = note

    blockers = [f.message for f in findings]
    if inconclusive_pairs and not collisions and not clearance_violations and not occlusions and not (
        hw_max_height_mm is not None and asm_height > hw_max_height_mm + 1e-6
    ):
        verdict = "INCONCLUSIVE"
    elif blockers:
        verdict = "FAIL"
    else:
        verdict = "OK"

    receipt: Dict[str, Any] = {
        "schema_version": "1.0",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input_path": str(input_path.resolve()),
        "input_name": input_path.name,
        "input_sha256": sha256_file(input_path),
        "poses_path": str(poses_path.resolve()),
        "poses_sha256": sha256_file(poses_path),
        "euler_order": "extrinsic_XYZ",
        "min_clearance_mm": float(min_clearance_mm),
        "hardware_specs": hw_specs,
        "hardware_max_height_mm": hw_max_height_mm,
        "assembled_bbox_min": asm_min,
        "assembled_bbox_max": asm_max,
        "assembled_size_mm": asm_size,
        "assembled_height_mm": asm_height,
        "verdict": verdict,
        "blockers": blockers,
        "collisions": collisions,
        "clearance_violations": clearance_violations,
        "inconclusive_pairs": inconclusive_pairs,
        "occlusions": occlusions,
        "pair_checks": pair_checks,
        "findings": [f.to_dict() for f in findings],
        "png_generated": png_generated,
        "png_path": png_path_str,
        "render_note": render_note,
    }
    if additional_plates:
        receipt["plate_sha256"] = [receipt["input_sha256"], *(sha256_file(p) for p in additional_plates)]
    target_receipt = receipt_path or input_path.with_name("assembly-check-receipt.json")
    target_receipt.parent.mkdir(parents=True, exist_ok=True)
    target_receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    receipt["receipt_path"] = str(target_receipt.resolve())
    return receipt


def _rotation_matrix_align_down(normal: Tuple[float, float, float]) -> Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]:
    """Build a right-handed orthonormal 3x3 rotation matrix (det=+1) mapping unit `normal` to (0, 0, -1)."""
    nx, ny, nz = normal
    nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
    if nlen < 1e-12:
        return ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    nx, ny, nz = nx / nlen, ny / nlen, nz / nlen
    # Target z-axis is -normal so R @ normal = (0, 0, -1)
    rz = (-nx, -ny, -nz)
    # Pick a stable reference axis not parallel to rz
    ref = (1.0, 0.0, 0.0) if abs(rz[0]) < 0.85 else (0.0, 1.0, 0.0)
    # rx = normalize(cross(ref, rz)) -> wait: cross(ry, rz) = rx, so build ry = normalize(cross(rz, ref)), rx = cross(ry, rz)
    ry_raw = (
        rz[1] * ref[2] - rz[2] * ref[1],
        rz[2] * ref[0] - rz[0] * ref[2],
        rz[0] * ref[1] - rz[1] * ref[0],
    )
    ry_len = math.sqrt(ry_raw[0] ** 2 + ry_raw[1] ** 2 + ry_raw[2] ** 2) or 1.0
    ry = (ry_raw[0] / ry_len, ry_raw[1] / ry_len, ry_raw[2] / ry_len)
    rx = (
        ry[1] * rz[2] - ry[2] * rz[1],
        ry[2] * rz[0] - ry[0] * rz[2],
        ry[0] * rz[1] - ry[1] * rz[0],
    )
    return (rx, ry, rz)


def _euler_xyz_deg_from_matrix(
    mat: Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]
) -> List[float]:
    """Extract extrinsic XYZ Euler angles in degrees from an orthonormal 3x3 rotation matrix."""
    r00, r01, r02 = mat[0]
    r10, r11, r12 = mat[1]
    r20, r21, r22 = mat[2]
    sy = max(-1.0, min(1.0, -r20))
    y = math.asin(sy)
    if abs(abs(sy) - 1.0) > 1e-6:
        x = math.atan2(r21, r22)
        z = math.atan2(r10, r00)
    else:
        x = math.atan2(-r12, r11)
        z = 0.0
    return [round(math.degrees(x), 2), round(math.degrees(y), 2), round(math.degrees(z), 2)]


def score_orientations(
    input_path: Path,
    *,
    printer: Optional[str] = None,
    overhang_limit_deg: float = DEFAULT_OVERHANG_LIMIT_DEG,
    max_face_candidates: int = 6,
) -> Dict[str, Any]:
    """Score canonical + largest planar face print orientations by overhang area, bed contact, stability, and printer fit."""
    if not input_path.is_file():
        raise FileNotFoundError(f"Input CAD/3MF file not found: {input_path}")

    printer_profile = bambu_printers.get_printer(printer) if printer else None
    if printer_profile is None and input_path.suffix.lower() == ".3mf":
        printer_profile = _printer_from_3mf(input_path)
    if printer_profile is None:
        printer_profile = bambu_printers.resolve_printer()
    bed_mm, _ = printer_build_volumes(printer_profile)
    bed_x, bed_y, bed_z = bed_mm

    scene = _load_scene(input_path)
    if scene.get("unresolved_refs"):
        raise ValueError("Unresolved 3MF references: " + "; ".join(scene["unresolved_refs"]))
    verts: List[Tuple[float, float, float]] = []
    faces: List[Tuple[int, int, int]] = []
    for obj in scene["objects"]:
        for part in obj["parts"]:
            off = len(verts)
            verts.extend(part["verts"])
            faces.extend((a + off, b + off, c + off) for a, b, c in part["faces"])

    if not verts or not faces:
        raise ValueError(f"No triangles found in {input_path.name}")

    tri_normals: List[Tuple[float, float, float]] = []
    tri_areas: List[float] = []
    total_area = 0.0
    for a, b, c in faces:
        v0, v1, v2 = verts[a], verts[b], verts[c]
        e1x, e1y, e1z = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
        e2x, e2y, e2z = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
        cx = e1y * e2z - e1z * e2y
        cy = e1z * e2x - e1x * e2z
        cz = e1x * e2y - e1y * e2x
        mag = math.sqrt(cx * cx + cy * cy + cz * cz)
        area = 0.5 * mag
        tri_areas.append(area)
        total_area += area
        if mag > 1e-12:
            tri_normals.append((cx / mag, cy / mag, cz / mag))
        else:
            tri_normals.append((0.0, 0.0, 0.0))

    # Build canonical 6 axis-down orientations (each maps the named face normal onto the build plate -Z).
    canonical: List[Tuple[str, Tuple[float, float, float]]] = [
        ("as_modeled (-Z down)", (0.0, 0.0, -1.0)),
        ("flipped_upside_down (+Z down)", (0.0, 0.0, 1.0)),
        ("lay_on_+X", (1.0, 0.0, 0.0)),
        ("lay_on_-X", (-1.0, 0.0, 0.0)),
        ("lay_on_+Y", (0.0, 1.0, 0.0)),
        ("lay_on_-Y", (0.0, -1.0, 0.0)),
    ]
    candidates_spec: List[Tuple[str, Tuple[float, float, float]]] = list(canonical)

    # Cluster face normals (~5 deg tolerance) to find the largest distinct planar faces.
    cos_cluster = math.cos(math.radians(5.0))
    clusters: List[Dict[str, Any]] = []
    for n, area in zip(tri_normals, tri_areas):
        if area <= 1e-6 or (n[0] == 0.0 and n[1] == 0.0 and n[2] == 0.0):
            continue
        matched = False
        for cl in clusters:
            cn = cl["normal"]
            if n[0] * cn[0] + n[1] * cn[1] + n[2] * cn[2] >= cos_cluster:
                cl["area"] += area
                matched = True
                break
        if not matched:
            clusters.append({"normal": n, "area": area})
    clusters.sort(key=lambda c: -c["area"])

    added_faces = 0
    for cl in clusters:
        if added_faces >= max_face_candidates:
            break
        n = cl["normal"]
        if any(n[0] * ex[0] + n[1] * ex[1] + n[2] * ex[2] >= cos_cluster for _, ex in candidates_spec):
            continue
        added_faces += 1
        candidates_spec.append((f"planar_face_{added_faces}", n))

    overhang_sin = math.sin(math.radians(max(1.0, min(89.0, overhang_limit_deg))))
    scored: List[Dict[str, Any]] = []
    for label, down_normal in candidates_spec:
        if label == "as_modeled (-Z down)":
            mat = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        else:
            mat = _rotation_matrix_align_down(down_normal)
        r0, r1, r2 = mat
        rot_verts = [
            (
                r0[0] * x + r0[1] * y + r0[2] * z,
                r1[0] * x + r1[1] * y + r1[2] * z,
                r2[0] * x + r2[1] * y + r2[2] * z,
            )
            for x, y, z in verts
        ]
        xs = [p[0] for p in rot_verts]
        ys = [p[1] for p in rot_verts]
        zs = [p[2] for p in rot_verts]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        z_min, z_max = min(zs), max(zs)
        dx, dy, dz = x_max - x_min, y_max - y_min, z_max - z_min

        bed_contact_mm2 = 0.0
        overhang_mm2 = 0.0
        bed_z_tol = z_min + 0.15
        for fi, (a, b, c) in enumerate(faces):
            area = tri_areas[fi]
            if area <= 1e-9:
                continue
            n = tri_normals[fi]
            rnz = r2[0] * n[0] + r2[1] * n[1] + r2[2] * n[2]
            fz_max = max(rot_verts[a][2], rot_verts[b][2], rot_verts[c][2])
            if fz_max <= bed_z_tol and rnz < -0.5:
                bed_contact_mm2 += area
            elif rnz < -overhang_sin:
                overhang_mm2 += area

        overhang_pct = (overhang_mm2 / total_area) * 100.0 if total_area > 0.0 else 0.0
        footprint_area = max(dx * dy, 1.0)
        bed_contact_ratio = min(1.0, bed_contact_mm2 / footprint_area)
        aspect_ratio = dz / max(min(dx, dy), 0.5)
        fits_direct = dx <= bed_x + 1e-6 and dy <= bed_y + 1e-6 and dz <= bed_z + 1e-6
        fits_rot90 = dy <= bed_x + 1e-6 and dx <= bed_y + 1e-6 and dz <= bed_z + 1e-6
        if not fits_direct and fits_rot90:
            # Left-multiply by +90 deg Z rotation so returned matrix, Euler angles, and size genuinely fit the bed.
            mat = (
                (-mat[1][0], -mat[1][1], -mat[1][2]),
                (mat[0][0], mat[0][1], mat[0][2]),
                mat[2],
            )
            dx, dy = dy, dx
            fits_bed = True
        else:
            fits_bed = fits_direct

        score = (
            100.0
            - 2.2 * overhang_pct
            + 18.0 * bed_contact_ratio
            - 2.5 * max(0.0, aspect_ratio - 2.0)
            - 0.05 * dz
            - (0.0 if fits_bed else 60.0)
        )
        scored.append(
            {
                "label": label,
                "score": round(score, 2),
                "fits_build_volume": fits_bed,
                "size_mm": [round(dx, 2), round(dy, 2), round(dz, 2)],
                "bed_contact_mm2": round(bed_contact_mm2, 2),
                "overhang_mm2": round(overhang_mm2, 2),
                "overhang_pct": round(overhang_pct, 2),
                "aspect_ratio": round(aspect_ratio, 2),
                "rotation_matrix_3x3": [[round(v, 6) for v in row] for row in mat],
                "euler_xyz_deg": _euler_xyz_deg_from_matrix(mat),
            }
        )

    scored.sort(key=lambda item: (not item["fits_build_volume"], -item["score"], item["overhang_mm2"], item["size_mm"][2]))
    return {
        "verdict": "OK",
        "input_path": str(input_path.resolve()),
        "printer": printer_profile.key,
        "bed_mm": [round(bed_x, 2), round(bed_y, 2), round(bed_z, 2)],
        "overhang_limit_deg": overhang_limit_deg,
        "recommended": scored[0],
        "candidates": scored,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pure-stdlib pre-slice CAD FDM physics linter and multi-view/cross-section previewer."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ins = sub.add_parser("inspect", help="Inspect a .3mf/.stl/.npz, run FDM physics checks, render PNG, and emit SHA-256 receipt.")
    p_ins.add_argument("--input", required=True, help="Path to packed .3mf, .stl, or .npz mesh.")
    p_ins.add_argument(
        "--profile",
        choices=("standard", "detailed-character", "simple-block", "hueforge"),
        default="standard",
        help="Geometry profile (detailed-character enforces >= 70mm height; hueforge skips thin-wall check on 0.08mm relief).",
    )
    p_ins.add_argument("--min-character-height", type=float, default=DEFAULT_MIN_CHARACTER_HEIGHT_MM, help="Minimum height in mm for detailed-character profile (default 70.0).")
    p_ins.add_argument("--z-tolerance", type=float, default=DEFAULT_Z_CONTACT_TOLERANCE_MM, help="Maximum allowed z_min above 0mm before flagging floating geometry (default 0.25).")
    p_ins.add_argument("--material", choices=tuple(MATERIAL_SHRINK_FACTOR.keys()), default="pla", help="Filament material for warp-risk scaling (default pla).")
    p_ins.add_argument("--nozzle", type=float, default=None, help="Nozzle diameter in mm; derives default min_wall = 2.5x nozzle (default: the packed .3mf's nozzle, else 0.4).")
    p_ins.add_argument("--min-wall", type=float, default=None, help="Explicit minimum wall thickness in mm (overrides 2.5x nozzle).")
    p_ins.add_argument("--overhang-limit", type=float, default=DEFAULT_OVERHANG_LIMIT_DEG, help="Max unsupported overhang angle from vertical in degrees (default 45.0).")
    p_ins.add_argument("--printer", choices=sorted(bambu_printers.PRINTERS), default=None, help="Printer whose build volume applies (default: read from the .3mf, then $PANDA_PRINTER, then p2s).")
    p_ins.add_argument("--bed", default=None, help="Explicit build volume X,Y,Z in mm (overrides --printer; P2S is 256,256,256).")
    p_ins.add_argument("--hardware", action="append", default=[], help="Hardware mechanism ID to enforce max_shell_height_mm and profile compatibility (repeatable).")
    p_ins.add_argument("--accept", action="append", default=[], help="Accept known findings baseline as RULE=COUNT (repeatable).")
    p_ins.add_argument("--strict-warnings", action="store_true", help="Treat printability warnings as blocking failures.")
    p_ins.add_argument("--views", choices=("turnaround", "operator", "assembly", "full"), default="turnaround", help="Preview panel layout (turnaround=4 angles, operator=iso/back/top/underside, assembly=front-ortho/3-4/side, full=6-panel).")
    p_ins.add_argument("--cut", default=None, help="Cross-section clipping plane AXIS=MM (e.g. 'z=5.0' or 'x=0').")
    p_ins.add_argument("--allow-non-watertight", action="store_true", help="Downgrade open/non-manifold edges to warnings.")
    p_ins.add_argument("--no-render", action="store_true", help="Skip PNG rendering.")
    p_ins.add_argument("--out-png", default=None, help="Explicit output path for preview PNG.")
    p_ins.add_argument("--receipt", default=None, help="Explicit output path for cad-preview-receipt.json.")

    p_asm = sub.add_parser("assemble-check", help="Place .3mf objects at assembled poses, check collisions/occlusions/height, render assembly views, and emit SHA-256 receipt.")
    p_asm.add_argument("--input", required=True, help="Path to packed .3mf file.")
    p_asm.add_argument("--poses", required=True, help="Path to assembly_poses.json mapping objects to assembled transforms.")
    p_asm.add_argument("--out-png", default=None, help="Explicit output path for assembled 4-view PNG.")
    p_asm.add_argument("--out-json", default=None, help="Explicit output path for assembly-check-receipt.json.")
    p_asm.add_argument("--min-clearance-mm", type=float, default=0.0, help="Minimum required gap in mm between non-contact parts (default 0.0).")
    p_asm.add_argument("--hardware", action="append", default=[], help="Hardware mechanism ID to enforce assembled max_shell_height_mm (repeatable).")
    p_asm.add_argument("--no-render", action="store_true", help="Skip assembled PNG rendering.")
    p_asm.add_argument("--fail-on-collision", action="store_true", help="Exit non-zero if verdict is FAIL or INCONCLUSIVE.")

    p_ori = sub.add_parser("orient", help="Score print orientations by overhang area, bed contact, stability, and printer build volume.")
    p_ori.add_argument("--input", required=True, help="Path to .3mf, .stl, or .npz mesh.")
    p_ori.add_argument("--printer", choices=sorted(bambu_printers.PRINTERS), default=None, help="Target Bambu printer key.")
    p_ori.add_argument("--overhang-limit", type=float, default=DEFAULT_OVERHANG_LIMIT_DEG, help="Overhang angle threshold from vertical in degrees (default 45.0).")

    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            result = inspect_cad(
                input_path=Path(args.input),
                profile=args.profile,
                min_character_height_mm=args.min_character_height,
                z_tolerance_mm=args.z_tolerance,
                allow_non_watertight=args.allow_non_watertight,
                render_png=not args.no_render,
                out_png=Path(args.out_png) if args.out_png else None,
                receipt_path=Path(args.receipt) if args.receipt else None,
                material=args.material,
                nozzle_mm=args.nozzle,
                min_wall_mm=args.min_wall,
                overhang_limit_deg=args.overhang_limit,
                bed_mm=_parse_bed_arg(args.bed),
                accepted=_parse_accept_args(args.accept),
                strict_warnings=args.strict_warnings,
                views=args.views,
                cut=args.cut,
                printer=args.printer,
                hardware=args.hardware,
            )
            print(json.dumps(result, indent=2))
            return 0 if result["verdict"] == "PASS" else 2
        if args.command == "assemble-check":
            result = assemble_check(
                input_path=Path(args.input),
                poses_path=Path(args.poses),
                out_png=Path(args.out_png) if args.out_png else None,
                receipt_path=Path(args.out_json) if args.out_json else None,
                min_clearance_mm=args.min_clearance_mm,
                hardware=args.hardware,
                render_png=not args.no_render,
            )
            print(json.dumps(result, indent=2))
            if args.fail_on_collision and result["verdict"] != "OK":
                return 2
            return 0
        if args.command == "orient":
            result = score_orientations(
                input_path=Path(args.input),
                printer=args.printer,
                overhang_limit_deg=args.overhang_limit,
            )
            print(json.dumps(result, indent=2))
            return 0
    except Exception as exc:
        print(json.dumps({"verdict": "BLOCKED", "error": str(exc)}, indent=2))
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
