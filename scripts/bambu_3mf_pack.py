#!/usr/bin/env python3
"""Bambu Studio .3mf packager, single-pass paint_color remapper, and pre-slice plate auditor."""

from __future__ import annotations

import argparse
import ast
import colorsys
import html
import json
import math
import os
import re
import struct
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bambu_cad_preview  # noqa: E402
import bambu_printers  # noqa: E402


OFFICIAL_P2S_PRESETS = bambu_printers.PRINTERS["p2s"].presets
SLOT_TO_PAINT_CODE = bambu_printers.SLOT_TO_PAINT_CODE
PAINT_CODE_TO_SLOT = {code: slot for slot, code in SLOT_TO_PAINT_CODE.items()}
PAINT_ATTR_RE = re.compile(r'paint_color="([^"]+)"')
BED_MIN_XY = 0.0
BED_MAX_XY = 256.0
DEFAULT_MIN_GAP_MM = 6.0
MIN_DARK_TO_LIGHT_FLUSH = 0.75
DEFAULT_TEMPLATE_PATH = bambu_printers.template_path(bambu_printers.PRINTERS["p2s"])
AUTO_PRIME_TOWER_BRIM_MM = 3.0
MAX_AUTO_FLUSH_MM3 = 900
DEFAULT_NOZZLE_VOLUME_MM3 = 130.0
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


def remap_paint_colors_xml(xml_text: str, mapping: Mapping[str, str]) -> str:
    """Remap all paint_color attributes in a single regex pass to avoid chained swap collisions."""
    if not mapping:
        return xml_text

    def _replace(match: re.Match) -> str:
        code = match.group(1)
        return f'paint_color="{mapping.get(code, code)}"'

    return PAINT_ATTR_RE.sub(_replace, xml_text)


def parse_slot_remap(spec: str) -> Dict[str, str]:
    """Parse slot remap spec like '1:3,2:4,3:2,4:1' or '4:0C,8:1C,0C:8,1C:4' into paint_color code map.

    Slots past 4 (a second AMS) work the same way ('1:5,5:1'). Because '8' is also the paint_color
    code of slot 2, write slot 8 with an 's' prefix on every token: 's1:s8,s8:s1'.
    """
    pairs: List[Tuple[str, str]] = []
    for pair in spec.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if ":" not in pair:
            raise ValueError(f"Invalid remap entry {pair!r}; expected 'src:dst'")
        src_raw, dst_raw = (p.strip() for p in pair.split(":", 1))
        pairs.append((src_raw, dst_raw))

    # Disambiguate '4' (both slot index 4 and slot-1 paint_color code "4"):
    # if any token is an explicit paint_color hex code ("8", "0C", "1C"), treat all tokens as paint_color codes.
    all_tokens = {tok for pair in pairs for tok in pair}
    explicit_slots = bool(all_tokens) and all(re.fullmatch(r"[sS]\d+", tok) for tok in all_tokens)
    if explicit_slots:
        pairs = [(src[1:], dst[1:]) for src, dst in pairs]
    use_slot_numbers = explicit_slots or (bool(all_tokens) and all_tokens.issubset({"1", "2", "3", "4", "5", "6", "7"}))

    result: Dict[str, str] = {}
    for src_raw, dst_raw in pairs:
        if use_slot_numbers:
            if int(src_raw) not in SLOT_TO_PAINT_CODE or int(dst_raw) not in SLOT_TO_PAINT_CODE:
                raise ValueError(f"Invalid remap entry {src_raw}:{dst_raw}; filament slots run 1-{max(SLOT_TO_PAINT_CODE)}")
            src_code = SLOT_TO_PAINT_CODE[int(src_raw)]
            dst_code = SLOT_TO_PAINT_CODE[int(dst_raw)]
        else:
            src_code = src_raw
            dst_code = dst_raw
        result[src_code] = dst_code
    return result


def remap_3mf_paint_colors(src_3mf: Path, dst_3mf: Path, mapping: Mapping[str, str]) -> Dict[str, Any]:
    """Copy a .3mf archive while remapping paint_color attributes atomically (safe for in-place paths)."""
    files_modified = 0
    replacements = 0
    dst_3mf.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".remap_", suffix=".3mf.tmp", dir=str(dst_3mf.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with zipfile.ZipFile(src_3mf, "r") as zin, zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                raw = zin.read(info.filename)
                if info.filename.endswith(".model"):
                    text = raw.decode("utf-8")
                    updated = remap_paint_colors_xml(text, mapping)
                    if updated != text:
                        files_modified += 1
                        replacements += len(PAINT_ATTR_RE.findall(text))
                    zout.writestr(info, updated.encode("utf-8"))
                else:
                    zout.writestr(info, raw)
        os.replace(str(tmp_path), str(dst_3mf))
    except Exception:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    return {
        "source": str(src_3mf),
        "output": str(dst_3mf),
        "files_modified": files_modified,
        "paint_attrs_scanned": replacements,
        "mapping": dict(mapping),
    }


def _parse_stl_mesh(path: Path) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]]]:
    """Parse binary or ASCII STL into deduplicated (vertices, faces) using Python stdlib only."""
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
            i0 = add_v(vals[3], vals[4], vals[5])
            i1 = add_v(vals[6], vals[7], vals[8])
            i2 = add_v(vals[9], vals[10], vals[11])
            faces.append((i0, i1, i2))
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


def _parse_npz_mesh(path: Path) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]], Optional[List[int]]]:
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


def _mesh_to_xml_object(
    obj_id: int,
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    uid: str,
    tri_colors: Optional[Sequence[int]] = None,
) -> str:
    v_lines = [f'     <vertex x="{v[0]:.6f}" y="{v[1]:.6f}" z="{v[2]:.6f}"/>' for v in verts]
    if tri_colors is None:
        t_lines = [f'     <triangle v1="{f[0]}" v2="{f[1]}" v3="{f[2]}"/>' for f in faces]
    else:
        if len(tri_colors) != len(faces):
            raise ValueError(f"tri_colors length ({len(tri_colors)}) does not match faces length ({len(faces)})")
        t_lines = []
        for f, c in zip(faces, tri_colors):
            slot = int(c) + 1
            if slot not in SLOT_TO_PAINT_CODE:
                raise ValueError(f"Invalid 0-based tri_colors index {c!r}; expected 0..{max(SLOT_TO_PAINT_CODE) - 1}")
            t_lines.append(f'     <triangle v1="{f[0]}" v2="{f[1]}" v3="{f[2]}" paint_color="{SLOT_TO_PAINT_CODE[slot]}"/>')
    return (
        f'  <object id="{obj_id}" p:UUID="{uid}" type="model">\n'
        f'   <mesh>\n'
        f'    <vertices>\n' + "\n".join(v_lines) + "\n"
        f'    </vertices>\n'
        f'    <triangles>\n' + "\n".join(t_lines) + "\n"
        f'    </triangles>\n'
        f'   </mesh>\n'
        f'  </object>'
    )


def _apply_affine_3x4(verts: Sequence[Tuple[float, float, float]], transform_str: str) -> List[Tuple[float, float, float]]:
    vals = [float(x) for x in transform_str.split()]
    if len(vals) != 12:
        raise ValueError(f"Expected 12-float 3MF transform matrix, got {len(vals)}")
    m00, m01, m02, m10, m11, m12, m20, m21, m22, tx, ty, tz = vals
    out: List[Tuple[float, float, float]] = []
    for x, y, z in verts:
        out.append(
            (
                x * m00 + y * m10 + z * m20 + tx,
                x * m01 + y * m11 + z * m21 + ty,
                x * m02 + y * m12 + z * m22 + tz,
            )
        )
    return out


def _extract_object_bboxes_from_3mf(zf: zipfile.ZipFile) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Compute world-space XY/Z bounding boxes recursively across nested 3MF components."""
    root_xml = ET.fromstring(zf.read("3D/3dmodel.model").decode("utf-8"))
    ns_core = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
    ns_prod = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}"
    archive_names = set(zf.namelist())

    model_objects: Dict[Tuple[str, str], ET.Element] = {}
    mesh_cache: Dict[Tuple[str, str], List[Tuple[float, float, float]]] = {}

    def _load_model(model_path: str) -> None:
        key_prefix = model_path.lstrip("/")
        if key_prefix not in archive_names:
            return
        tree = ET.fromstring(zf.read(key_prefix).decode("utf-8"))
        for obj in tree.findall(f".//{ns_core}object"):
            oid = obj.attrib.get("id", "")
            model_objects[(key_prefix, oid)] = obj
            mesh_el = obj.find(f"{ns_core}mesh")
            if mesh_el is not None:
                pts = [
                    (float(v.attrib["x"]), float(v.attrib["y"]), float(v.attrib["z"]))
                    for v in mesh_el.findall(f".//{ns_core}vertex")
                ]
                if pts:
                    mesh_cache[(key_prefix, oid)] = pts

    for name in sorted(archive_names):
        if name.endswith(".model"):
            _load_model(name)

    unresolved: List[str] = []

    def _collect_object_points(
        model_path: str,
        oid: str,
        visited: FrozenSet[Tuple[str, str]],
    ) -> List[Tuple[float, float, float]]:
        norm_path = model_path.lstrip("/")
        key = (norm_path, oid)
        if key in visited:
            unresolved.append(f"Cyclic 3MF component reference at {norm_path}#{oid}")
            return []
        obj_el = model_objects.get(key)
        if obj_el is None:
            unresolved.append(f"Unresolved 3MF component reference {norm_path}#{oid}")
            return []

        pts: List[Tuple[float, float, float]] = []
        direct = mesh_cache.get(key)
        if direct:
            pts.extend(direct)

        next_visited = visited | {key}
        comps_el = obj_el.find(f"{ns_core}components")
        if comps_el is not None:
            for comp in comps_el.findall(f"{ns_core}component"):
                c_path = comp.attrib.get(f"{ns_prod}path") or comp.attrib.get("path") or norm_path
                c_id = comp.attrib.get("objectid", "")
                c_tf = comp.attrib.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0")
                sub_pts = _collect_object_points(c_path, c_id, next_visited)
                if sub_pts:
                    pts.extend(_apply_affine_3x4(sub_pts, c_tf))
        return pts

    bboxes: List[Dict[str, Any]] = []
    for item in root_xml.findall(f".//{ns_core}build/{ns_core}item"):
        oid = item.attrib.get("objectid", "")
        item_tf = item.attrib.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0")
        pts = _collect_object_points("3D/3dmodel.model", oid, frozenset())
        if not pts:
            unresolved.append(f"Build item objectid={oid} resolved to zero vertices")
            continue
        world = _apply_affine_3x4(pts, item_tf)
        xs = [p[0] for p in world]
        ys = [p[1] for p in world]
        zs = [p[2] for p in world]
        bboxes.append(
            {
                "object_id": oid,
                "x_min": round(min(xs), 2),
                "x_max": round(max(xs), 2),
                "y_min": round(min(ys), 2),
                "y_max": round(max(ys), 2),
                "z_min": round(min(zs), 2),
                "z_max": round(max(zs), 2),
            }
        )
    return bboxes, unresolved


def _extract_prime_tower_bbox(
    proj: Mapping[str, Any], printer: Optional[bambu_printers.PrinterProfile] = None
) -> Optional[Dict[str, float]]:
    """Compute the XY footprint (including brim and rib) of an enabled Bambu Studio Prime Tower."""
    tower_x, tower_y, tower_w = (printer or bambu_printers.PRINTERS["p2s"]).prime_tower_defaults
    if str(proj.get("enable_prime_tower", "1")).strip() != "1":
        return None

    def _first_float(val: Any, default: float) -> float:
        if isinstance(val, list) and val:
            val = val[0]
        try:
            return float(val)
        except (TypeError, ValueError):
            return default

    tx = _first_float(proj.get("wipe_tower_x"), tower_x)
    ty = _first_float(proj.get("wipe_tower_y"), tower_y)
    width = max(10.0, _first_float(proj.get("prime_tower_width"), tower_w))
    brim = _first_float(proj.get("prime_tower_brim_width"), AUTO_PRIME_TOWER_BRIM_MM)
    if brim < 0.0:  # -1 asks Bambu Studio to size the brim itself
        brim = AUTO_PRIME_TOWER_BRIM_MM
    rib = _first_float(proj.get("prime_tower_rib_width"), 8.0) if str(proj.get("prime_tower_rib_wall", "0")) == "1" else 0.0
    depth = max(width, 35.0)
    return {
        "x_min": round(tx - brim, 2),
        "x_max": round(tx + width + brim, 2),
        "y_min": round(ty - brim, 2),
        "y_max": round(ty + depth + rib + brim, 2),
    }


def _hex_to_unit_rgb(hex_color: str) -> Tuple[float, float, float]:
    text = str(hex_color or "").strip().lstrip("#")
    if len(text) < 6:
        raise ValueError(f"Invalid filament color {hex_color!r}; expected #RRGGBB")
    return tuple(int(text[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def estimate_flush_volume(src_hex: str, dst_hex: str, nozzle_volume_mm3: float) -> int:
    """Purge volume in mm3 for swapping src -> dst color on one nozzle.

    Port of Bambu Studio's color-distance formula (FlushVolCalculator in libslic3r/FlushVolCalc.cpp): a
    hue/saturation distance and a luminance step, combined and offset by the nozzle's melt-zone volume.
    It reproduces the flush table in Bambu's own dual-nozzle sample project. Bambu Studio may refine these
    with measured data for some printers; its "Auto-Calc" button in the flushing volumes dialog applies that.
    """
    src_r, src_g, src_b = _hex_to_unit_rgb(src_hex)
    dst_r, dst_g, dst_b = _hex_to_unit_rgb(dst_hex)
    src_h, src_s, src_v = colorsys.rgb_to_hsv(src_r, src_g, src_b)
    dst_h, dst_s, dst_v = colorsys.rgb_to_hsv(dst_r, dst_g, dst_b)
    dx = math.cos(2 * math.pi * src_h) * src_s * src_v - math.cos(2 * math.pi * dst_h) * dst_s * dst_v
    dy = math.sin(2 * math.pi * src_h) * src_s * src_v - math.sin(2 * math.pi * dst_h) * dst_s * dst_v
    hs_dist = min(1.2, math.hypot(dx, dy))

    src_lumi = src_r * 0.3 + src_g * 0.59 + src_b * 0.11
    dst_lumi = dst_r * 0.3 + dst_g * 0.59 + dst_b * 0.11
    if dst_lumi >= src_lumi:  # going lighter shows contamination most
        lumi_flush = (dst_lumi - src_lumi) ** 0.7 * 560.0
    else:
        lumi_flush = (src_lumi - dst_lumi) * 80.0
        hs_dist = min(0.67 * dst_v + 0.33 * src_v, hs_dist)
    hs_flush = 230.0 * hs_dist
    volume = float(int(max(math.sqrt(hs_flush**2 + lumi_flush**2 + hs_flush * lumi_flush), 60.0)))
    if dst_lumi * 255.0 < 75.0 / 255.0 and src_lumi * 255.0 > 180.0 / 255.0:
        volume *= 1.3  # Bambu Studio 2.9 adds 30% when the target color is pure black
    return min(int(volume + nozzle_volume_mm3), MAX_AUTO_FLUSH_MM3)


def build_flush_matrix(colors: Sequence[str], nozzle_volumes_mm3: Sequence[float]) -> List[str]:
    """Bambu Studio `flush_volumes_matrix`: for each nozzle, a row per source color and a column per target."""
    matrix: List[str] = []
    for nozzle_volume in nozzle_volumes_mm3:
        for src_idx, src in enumerate(colors):
            for dst_idx, dst in enumerate(colors):
                matrix.append("0" if src_idx == dst_idx else str(estimate_flush_volume(src, dst, nozzle_volume)))
    return matrix


def project_nozzle_volumes(proj: Mapping[str, Any], printer: bambu_printers.PrinterProfile) -> List[float]:
    """Melt-zone volume of each nozzle's standard hotend, read from the project's printer settings."""
    volumes = proj.get("nozzle_volume") or []
    owners = [str(v) for v in (proj.get("printer_extruder_id") or [])]
    result: List[float] = []
    for nozzle in printer.nozzles:
        try:
            result.append(float(volumes[owners.index(str(nozzle.extruder))]))
        except (ValueError, IndexError, TypeError):
            result.append(DEFAULT_NOZZLE_VOLUME_MM3)
    return result


def _sync_filament_colors_from_ams(
    proj: Dict[str, Any], ams_status: Mapping[str, Any], printer: bambu_printers.PrinterProfile
) -> List[int]:
    """Copy live AMS spool colors into the project and rebuild its flush table to match. Returns synced slots."""
    colors = list(proj.get("filament_colour") or [])
    synced: List[int] = []
    for slot in ams_status.get("ams_slots") or []:
        number = int(slot.get("slot") or 0)
        hex_color = str(slot.get("hex") or "")
        if not 1 <= number <= len(colors) or not slot.get("present") or not re.fullmatch(r"#[0-9A-Fa-f]{6}", hex_color):
            continue
        colors[number - 1] = hex_color.upper()
        synced.append(number)
    if synced:
        proj["filament_colour"] = colors
        proj["flush_volumes_matrix"] = build_flush_matrix(colors, project_nozzle_volumes(proj, printer))
    return sorted(synced)


def _flush_multiplier_value(raw: Any) -> float:
    """Lowest flush multiplier in a project (multi-nozzle printers store one value per nozzle)."""
    values = raw if isinstance(raw, list) else [raw]
    try:
        return min(float(v) for v in values) if values else 0.0
    except (TypeError, ValueError):
        return 0.0


def _read_plate_filament_map(
    ms_root: Optional[ET.Element], proj: Mapping[str, Any]
) -> Tuple[str, List[int]]:
    """Return (filament_map_mode, per-filament extruder ids); plate metadata wins over project settings."""
    mode = str(proj.get("filament_map_mode") or bambu_printers.FILAMENT_MAP_MODE_AUTO)
    raw_map: Any = proj.get("filament_map") or []
    if ms_root is not None:
        plate = ms_root.find("plate")
        if plate is not None:
            meta = {m.attrib.get("key"): m.attrib.get("value", "") for m in plate.findall("metadata")}
            if meta.get("filament_map_mode"):
                mode = str(meta["filament_map_mode"])
            if meta.get("filament_maps"):
                raw_map = str(meta["filament_maps"]).split()
    values: List[int] = []
    for item in raw_map if isinstance(raw_map, list) else [raw_map]:
        try:
            values.append(int(str(item).strip()))
        except ValueError:
            values.append(0)
    return mode, values


def audit_3mf(
    path: Path,
    allow_low_flush_blocks: bool = False,
    min_gap_mm: float = DEFAULT_MIN_GAP_MM,
    printer: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate .3mf presets, parent extruder metadata, flush floor, HueForge infill, nozzle reach, and bed clearance."""
    errors: List[str] = []
    warnings: List[str] = []

    if not path.is_file():
        return {"verdict": "BLOCKED", "errors": [f"File not found: {path}"], "warnings": []}

    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        if "Metadata/project_settings.config" not in names:
            errors.append("Missing Metadata/project_settings.config")
            proj: Dict[str, Any] = {}
        else:
            proj = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))

        if "Metadata/model_settings.config" not in names:
            errors.append("Missing Metadata/model_settings.config")
            ms_root: Optional[ET.Element] = None
        else:
            ms_root = ET.fromstring(zf.read("Metadata/model_settings.config").decode("utf-8"))

        # 0. Which printer is this plate for? An explicit override wins, then the project itself.
        project_model = str(proj.get("printer_model") or "").strip()
        if printer:
            profile = bambu_printers.get_printer(printer)
            detected = bambu_printers.printer_from_project(proj)
            if detected is not None and detected.key != profile.key:
                errors.append(
                    f"Plate was packed for {detected.name} (printer_model={project_model!r}) but audited as {profile.name}; "
                    f"repack with --printer {profile.key}."
                )
        else:
            detected = bambu_printers.printer_from_project(proj)
            if detected is None and project_model:
                errors.append(
                    f"printer_model={project_model!r} is not a supported printer ({sorted(bambu_printers.PRINTERS)})."
                )
            profile = detected or bambu_printers.PRINTERS[bambu_printers.DEFAULT_PRINTER_KEY]
        tag = profile.key.upper()

        # 1. Preset ID validation
        preset_id = str(proj.get("print_settings_id") or "")
        inherits = str(proj.get("inherits") or "")
        if preset_id not in profile.presets:
            errors.append(
                f"print_settings_id={preset_id!r} is not an official installed {tag} preset ({sorted(profile.presets)})"
            )
        if inherits not in profile.presets:
            errors.append(f"inherits={inherits!r} is not an official installed {tag} preset")

        # 2. HueForge 100% infill pattern rule
        density = str(proj.get("sparse_infill_density") or "").strip()
        pattern = str(proj.get("sparse_infill_pattern") or "").strip().lower()
        if density == "100%" and pattern == "rectilinear":
            errors.append(
                "sparse_infill_pattern='rectilinear' is rejected by Bambu Studio at 100% density; use 'alignedrectilinear'."
            )

        # 3. Parent <object> extruder metadata + multi-color detection
        extruders_used = set()
        if ms_root is not None:
            for obj in ms_root.findall("object"):
                oid = obj.attrib.get("id", "?")
                obj_meta = {m.attrib.get("key"): m.attrib.get("value") for m in obj.findall("metadata") if "key" in m.attrib}
                if "extruder" not in obj_meta or not str(obj_meta["extruder"]).strip():
                    errors.append(
                        f"Object id={oid} ({obj_meta.get('name', 'unnamed')}) is missing parent <metadata key='extruder'/>; "
                        "single-part objects silently revert to Extruder 1 without it."
                    )
                else:
                    extruders_used.add(str(obj_meta["extruder"]))
                for part in obj.findall("part"):
                    for pm in part.findall("metadata"):
                        if pm.attrib.get("key") == "extruder" and pm.attrib.get("value"):
                            extruders_used.add(str(pm.attrib["value"]))

        has_paint_color = False
        painted_slots = set()
        for fname in names:
            if fname.endswith(".model"):
                model_text = zf.read(fname).decode("utf-8", errors="ignore")
                if 'paint_color="' in model_text:
                    has_paint_color = True
                    if not profile.is_multi_nozzle:
                        break
                    for code in set(PAINT_ATTR_RE.findall(model_text)):
                        if code in PAINT_CODE_TO_SLOT:
                            painted_slots.add(PAINT_CODE_TO_SLOT[code])

        is_multicolor = has_paint_color or len(extruders_used) > 1

        # 3b. Multi-nozzle printers: every filament prints from one nozzle, and each nozzle misses part of the plate.
        filaments_used = sorted({int(e) for e in extruders_used if str(e).isdigit()} | painted_slots)
        filament_map_mode, filament_map = _read_plate_filament_map(ms_root, proj)
        nozzles_used: List[int] = []
        nozzles_pinned = False
        if profile.is_multi_nozzle:
            valid_extruders = {n.extruder for n in profile.nozzles}
            if filament_map_mode == bambu_printers.FILAMENT_MAP_MODE_MANUAL:
                nozzles_pinned = True
                for slot in filaments_used:
                    if slot > len(filament_map) or filament_map[slot - 1] not in valid_extruders:
                        got = filament_map[slot - 1] if slot <= len(filament_map) else None
                        errors.append(
                            f"Filament {slot} has no valid nozzle in filament_maps (got {got!r}); "
                            f"{profile.name} nozzles are {sorted(valid_extruders)}."
                        )
                        nozzles_pinned = False
                    else:
                        nozzles_used.append(filament_map[slot - 1])
                nozzles_used = sorted(set(nozzles_used))
            elif is_multicolor:
                warnings.append(
                    f"filament_map_mode={filament_map_mode!r} lets Bambu Studio choose which {profile.name} nozzle prints each "
                    "filament. If that differs from where the spools are loaded the Send dialog cannot map them; "
                    "repack with --ams-status or --filament-nozzles to pin each filament to its nozzle."
                )

        # 4. Dark-to-light flush multiplier floor
        flush_val = _flush_multiplier_value(proj.get("flush_multiplier", "1.0"))
        if is_multicolor and flush_val < MIN_DARK_TO_LIGHT_FLUSH and not allow_low_flush_blocks:
            errors.append(
                f"flush_multiplier={flush_val} is below {MIN_DARK_TO_LIGHT_FLUSH} on a multi-color plate "
                "(risks dark-to-light bleed on detail areas). Raise to >=0.75 or pass --allow-low-flush-blocks."
            )

        # 4b. Arachne + >=0.20mm Flow::spacing() crash advisory & coarse multi-color detail warning
        try:
            layer_h_val = float(proj.get("layer_height") or 0.0)
        except (TypeError, ValueError):
            layer_h_val = 0.0
        wall_gen = str(proj.get("wall_generator") or "classic").strip().lower()
        if wall_gen == "arachne" and layer_h_val >= 0.20:
            warnings.append(
                f"wall_generator='arachne' with layer_height={layer_h_val}mm can trigger Bambu Studio CLI "
                "Flow::spacing() negative-spacing failures on curved inlaid lettering; prefer 'classic' at >=0.20mm or <=0.16mm with 'arachne'."
            )
        if is_multicolor and layer_h_val >= 0.24:
            warnings.append(
                f"Multi-color plate uses coarse layer_height={layer_h_val}mm; upward-facing curved faces/eyes/beaks "
                "will show concentric bullseye stair-stepping. Use <=0.16mm (or 0.08mm HueForge) for detailed art."
            )

        # 5. Bed bounds + pairwise XY collision + Prime Tower reserve check
        if "3D/3dmodel.model" in names:
            bboxes, unresolved_refs = _extract_object_bboxes_from_3mf(zf)
            errors.extend(unresolved_refs)
        else:
            bboxes = []
            errors.append("Missing 3D/3dmodel.model")

        bed_x, bed_y, bed_z = profile.bed_mm
        pinned_reach = bambu_printers.reach(profile, nozzles_used) if (nozzles_pinned and nozzles_used) else None
        shared_reach = bambu_printers.reach(profile)
        for b in bboxes:
            span = f"X=[{b['x_min']}..{b['x_max']}], Y=[{b['y_min']}..{b['y_max']}]"
            if b["x_min"] < BED_MIN_XY or b["x_max"] > bed_x or b["y_min"] < BED_MIN_XY or b["y_max"] > bed_y:
                errors.append(f"Object id={b['object_id']} exceeds {profile.bed_label} bed bounds: {span}")
                continue
            if b["z_max"] > bed_z:
                errors.append(f"Object id={b['object_id']} is {b['z_max']}mm tall; {profile.name} prints up to {bed_z:g}mm.")
                continue
            if not profile.is_multi_nozzle:
                continue
            if pinned_reach is not None:
                labels = "+".join(n.label for n in profile.nozzles if n.extruder in nozzles_used)
                if b["x_min"] < pinned_reach["x_min"] or b["x_max"] > pinned_reach["x_max"]:
                    if b["x_max"] - b["x_min"] > pinned_reach["x_max"] - pinned_reach["x_min"]:
                        fix = "it is wider than that reach"
                    elif b["x_min"] < pinned_reach["x_min"]:
                        fix = f"move it at least {pinned_reach['x_min'] - b['x_min']:.1f}mm in +X"
                    else:
                        fix = f"move it at least {b['x_max'] - pinned_reach['x_max']:.1f}mm in -X"
                    errors.append(
                        f"Object id={b['object_id']} is outside the area the {labels} nozzle(s) can reach "
                        f"(X {pinned_reach['x_min']:g}-{pinned_reach['x_max']:g}mm): {span}; {fix}."
                    )
                elif b["z_max"] > pinned_reach["z_max"]:
                    errors.append(
                        f"Object id={b['object_id']} is {b['z_max']}mm tall; the {labels} nozzle(s) print up to "
                        f"{pinned_reach['z_max']:g}mm."
                    )
            elif (
                b["x_min"] < shared_reach["x_min"] or b["x_max"] > shared_reach["x_max"] or b["z_max"] > shared_reach["z_max"]
            ):
                warnings.append(
                    f"Object id={b['object_id']} leaves the volume every {profile.name} nozzle can reach "
                    f"(X {shared_reach['x_min']:g}-{shared_reach['x_max']:g}mm, Z {shared_reach['z_max']:g}mm); "
                    f"only one nozzle can print it: {span}, Z={b['z_max']}"
                )
        for i in range(len(bboxes)):
            for j in range(i + 1, len(bboxes)):
                a, b = bboxes[i], bboxes[j]
                ox = min(a["x_max"], b["x_max"]) - max(a["x_min"], b["x_min"])
                oy = min(a["y_max"], b["y_max"]) - max(a["y_min"], b["y_min"])
                if ox > -min_gap_mm and oy > -min_gap_mm:
                    errors.append(
                        f"XY clearance violation between object id={a['object_id']} and id={b['object_id']} "
                        f"(overlap_x={ox:.1f}mm, overlap_y={oy:.1f}mm, min_gap={min_gap_mm}mm)"
                    )

        prime_tower_bbox = _extract_prime_tower_bbox(proj, profile)
        if prime_tower_bbox is not None:
            for b in bboxes:
                ox = min(b["x_max"], prime_tower_bbox["x_max"]) - max(b["x_min"], prime_tower_bbox["x_min"])
                oy = min(b["y_max"], prime_tower_bbox["y_max"]) - max(b["y_min"], prime_tower_bbox["y_min"])
                if ox > -min_gap_mm and oy > -min_gap_mm:
                    errors.append(
                        f"Object id={b['object_id']} collides with or encroaches on Prime Tower (+brim) zone "
                        f"X=[{prime_tower_bbox['x_min']}..{prime_tower_bbox['x_max']}], "
                        f"Y=[{prime_tower_bbox['y_min']}..{prime_tower_bbox['y_max']}] "
                        f"(min_gap={min_gap_mm}mm)"
                    )

    return {
        "verdict": "PROCEED" if not errors else "BLOCKED",
        "path": str(path),
        "printer": profile.key,
        "preset": preset_id,
        "filaments_used": filaments_used,
        "filament_map_mode": filament_map_mode if profile.is_multi_nozzle else None,
        "nozzles_used": [n.label for n in profile.nozzles if n.extruder in nozzles_used],
        "is_multicolor": is_multicolor,
        "has_paint_color": has_paint_color,
        "flush_multiplier": flush_val,
        "min_gap_mm": min_gap_mm,
        "prime_tower_bbox": prime_tower_bbox,
        "objects": bboxes,
        "errors": errors,
        "warnings": warnings,
    }


def _load_project_settings(
    template_3mf: Optional[Path],
    template_json: Optional[Path],
    printer: Optional[bambu_printers.PrinterProfile] = None,
) -> Dict[str, Any]:
    if template_3mf is not None:
        with zipfile.ZipFile(template_3mf, "r") as zf:
            return json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))
    profile = printer or bambu_printers.PRINTERS[bambu_printers.DEFAULT_PRINTER_KEY]
    cfg_path = template_json or bambu_printers.template_path(profile)
    if not cfg_path.is_file():
        raise FileNotFoundError(
            f"{profile.key.upper()} project settings template not found at {cfg_path}. Pass --template-3mf or --template-json."
        )
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def _resolve_pack_printer(
    explicit: Optional[str],
    manifest: Mapping[str, Any],
    template_3mf: Optional[Path],
    template_json: Optional[Path],
) -> Tuple[bambu_printers.PrinterProfile, Dict[str, Any]]:
    """Choose the printer (flag > manifest > custom template > $PANDA_PRINTER > P2S) and load its template."""
    requested = explicit or manifest.get("printer")
    custom_template = template_3mf is not None or template_json is not None
    if requested or not custom_template:
        profile = bambu_printers.resolve_printer(explicit, manifest.get("printer"))
        proj = _load_project_settings(template_3mf, template_json, profile)
        template_printer = bambu_printers.printer_from_project(proj)
        if custom_template and template_printer is not None and template_printer.key != profile.key:
            raise ValueError(
                f"Template is a {template_printer.name} project but the plate targets {profile.name}; "
                f"pass a {profile.name} template or --printer {template_printer.key}."
            )
        return profile, proj
    proj = _load_project_settings(template_3mf, template_json)
    return bambu_printers.printer_from_project(proj) or bambu_printers.resolve_printer(), proj


def _ams_counts_from_status(status: Mapping[str, Any], printer: bambu_printers.PrinterProfile) -> Optional[List[str]]:
    """Build Bambu Studio's per-nozzle `extruder_ams_count` ("1#<single-slot units>|4#<four-slot units>")."""
    units = status.get("ams_units")
    if not isinstance(units, list) or not units:
        return None
    counts = {n.extruder: {1: 0, 4: 0} for n in printer.nozzles}
    for unit in units:
        extruder = unit.get("extruder")
        if extruder in counts:
            counts[extruder][1 if int(unit.get("slot_count") or 4) == 1 else 4] += 1
    return [f"1#{counts[n.extruder][1]}|4#{counts[n.extruder][4]}" for n in printer.nozzles]


def _resolve_filament_nozzles(
    printer: bambu_printers.PrinterProfile,
    manifest: Mapping[str, Any],
    filament_nozzles: Any,
    ams_status: Optional[Mapping[str, Any]],
) -> Tuple[Dict[int, int], str]:
    """Return ({slot: extruder id}, source) from the flag, the manifest, or live AMS status, in that order."""
    for source, spec in (("--filament-nozzles", filament_nozzles), ("manifest filament_nozzles", manifest.get("filament_nozzles"))):
        mapping = bambu_printers.parse_filament_nozzles(spec, printer)
        if mapping:
            return mapping, source
    if ams_status is not None:
        mapping = bambu_printers.filament_nozzles_from_status(ams_status, printer)
        if mapping:
            return mapping, "live AMS status"
    return {}, ""


def _compute_pause_layers(pause_z_mm: Sequence[float], initial_layer_h: float, layer_h: float) -> List[Dict[str, Any]]:
    """Map requested pause Z heights (mm) to 1-based Bambu Studio layer numbers."""
    layers: List[Dict[str, Any]] = []
    init_h = max(initial_layer_h, 0.04)
    lh = max(layer_h, 0.04)
    for z_val in sorted(set(float(z) for z in pause_z_mm)):
        if z_val <= 0.0:
            raise ValueError(f"pause_z height must be > 0mm, got {z_val}")
        if z_val <= init_h:
            layer_num = 1
        else:
            layer_num = 1 + int(round((z_val - init_h) / lh))
        layers.append({"z_mm": round(z_val, 3), "layer": max(1, layer_num)})
    return layers


def pack_from_manifest(
    manifest_path: Path,
    out_path: Path,
    template_3mf: Optional[Path] = None,
    template_json: Optional[Path] = None,
    mode: Optional[str] = None,
    material: Optional[str] = None,
    auto_brim: bool = True,
    pause_z: Optional[Sequence[float]] = None,
    printer: Optional[str] = None,
    filament_nozzles: Any = None,
    ams_status: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a complete Bambu Studio .3mf archive from a JSON plate manifest."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base_dir = manifest_path.parent
    profile, proj = _resolve_pack_printer(printer, manifest, template_3mf, template_json)
    preset_overrides = proj.pop(bambu_printers.PRESET_OVERRIDES_KEY, None) or {}
    if ams_status is not None:
        status_printer = bambu_printers.printer_from_model((ams_status.get("printer") or {}).get("model"))
        if status_printer is not None and status_printer.key != profile.key:
            raise ValueError(
                f"AMS status comes from a {status_printer.name} but the plate targets {profile.name}; "
                f"pass --printer {status_printer.key}."
            )

    resolved_mode = str(mode or manifest.get("mode") or "art").strip().lower()
    if resolved_mode not in ("art", "functional", "hueforge"):
        raise ValueError(f"Unsupported pack mode {resolved_mode!r}; expected art, functional, or hueforge")
    resolved_material = str(material or manifest.get("material") or "pla").strip().lower()

    preset = str(manifest.get("preset") or profile.default_presets[resolved_mode])
    preset_note: Optional[str] = None
    if preset not in profile.presets:
        # A manifest written for another supported printer still packs: use this printer's preset at that layer height.
        translated = bambu_printers.translate_preset(preset, profile)
        if translated is None:
            raise ValueError(
                f"Unsupported preset {preset!r} for {profile.name}; expected one of {sorted(profile.presets)}"
            )
        preset_note = f"preset {preset!r} is not a {profile.name} preset; using {translated!r}"
        preset = translated
    # Bundled templates carry the settings that differ between a printer's official presets.
    for key, val in (preset_overrides.get(preset) or {}).items():
        proj[key] = val
    layer_height = str(manifest.get("layer_height") or preset.split("mm", 1)[0])
    proj["print_settings_id"] = preset
    proj["inherits"] = preset
    proj["layer_height"] = layer_height
    proj["initial_layer_print_height"] = "0.16" if resolved_mode == "hueforge" else layer_height
    flush_multiplier = str(manifest.get("flush_multiplier", "0.80"))
    # Multi-nozzle projects store one flush multiplier per nozzle.
    proj["flush_multiplier"] = (
        [flush_multiplier] * len(profile.nozzles) if profile.is_multi_nozzle else flush_multiplier
    )
    proj["enable_prime_tower"] = "1"
    proj["timelapse_type"] = "0"

    mode_notes: List[str] = [preset_note] if preset_note else []
    if resolved_mode == "functional":
        proj["sparse_infill_pattern"] = "gyroid"
        proj["sparse_infill_density"] = "10%"
        proj["wall_loops"] = "3"
        mode_notes.append("functional mode: gyroid 10% infill, 3 wall loops")
    elif resolved_mode == "hueforge":
        proj["layer_height"] = "0.08"
        proj["initial_layer_print_height"] = "0.16"
        proj["sparse_infill_density"] = "100%"
        proj["sparse_infill_pattern"] = "alignedrectilinear"
        proj["enable_support"] = "0"
        mode_notes.append("hueforge mode: 0.08mm layers, 0.16mm first layer, 100% alignedrectilinear, zero supports")

    explicit_overrides = dict(manifest.get("project_overrides") or {})
    for key, val in explicit_overrides.items():
        proj[key] = val if isinstance(val, (list, dict)) else str(val)

    objects_spec = manifest.get("objects") or []
    if not objects_spec:
        raise ValueError("Plate manifest must define at least one entry in 'objects'")

    obj_model_files: Dict[str, str] = {}
    root_objects_xml: List[str] = []
    build_items_xml: List[str] = []
    model_settings_objs: List[str] = []
    plate_instances_xml: List[str] = []
    rels_3d: List[str] = []
    brim_triggers: List[Dict[str, Any]] = []

    filament_count = len(proj.get("filament_colour") or []) or profile.max_filaments
    filaments_used: set = set()
    default_transform = f"1 0 0 0 1 0 0 0 1 {profile.default_center[0]} {profile.default_center[1]} 0.0"

    next_part_id = 1
    next_root_id = 100
    for idx, spec in enumerate(objects_spec):
        obj_file_idx = idx + 1
        obj_rel_path = f"/3D/Objects/object_{obj_file_idx}.model"
        rels_3d.append(
            f' <Relationship Target="{obj_rel_path}" Id="rel-{obj_file_idx}" '
            f'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        )
        comp_xml: List[str] = []
        ms_parts_xml: List[str] = []
        sub_objs_xml: List[str] = []
        total_faces = 0
        merged_verts: List[Tuple[float, float, float]] = []
        merged_faces: List[Tuple[int, int, int]] = []
        parts = spec.get("parts") or []
        if not parts:
            raise ValueError(f"Object {spec.get('name', idx)!r} has no parts")

        for part in parts:
            part_id = next_part_id
            next_part_id += 1
            p_uuid, c_uuid = str(uuid.uuid4()), str(uuid.uuid4())
            src_path = Path(part["source"])
            if not src_path.is_absolute():
                src_path = (base_dir / src_path).resolve()
            ext = int(part.get("extruder", 1))
            filaments_used.add(ext)
            suffix = src_path.suffix.lower()

            if suffix == ".stl":
                verts, faces = _parse_stl_mesh(src_path)
                sub_objs_xml.append(_mesh_to_xml_object(part_id, verts, faces, p_uuid))
                fc = len(faces)
            elif suffix == ".npz":
                verts, faces, tri_colors = _parse_npz_mesh(src_path)
                filaments_used.update(int(c) + 1 for c in tri_colors or [])
                sub_objs_xml.append(_mesh_to_xml_object(part_id, verts, faces, p_uuid, tri_colors=tri_colors))
                fc = len(faces)
            else:
                raise ValueError(f"Unsupported part mesh format {src_path.name}; use .stl or .npz")

            v_off = len(merged_verts)
            merged_verts.extend(verts)
            merged_faces.extend((a + v_off, b + v_off, c + v_off) for a, b, c in faces)

            total_faces += fc
            comp_xml.append(
                f'    <component p:path="{obj_rel_path}" objectid="{part_id}" p:UUID="{c_uuid}" '
                f'transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
            )
            part_name_esc = html.escape(str(part.get("name", spec["name"])), quote=True)
            ms_parts_xml.append(
                f'    <part id="{part_id}" subtype="normal_part" uuid="{c_uuid}">\n'
                f'      <metadata key="name" value="{part_name_esc}"/>\n'
                f'      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n'
                f'      <metadata key="extruder" value="{ext}"/>\n'
                f'      <mesh_stat face_count="{fc}" edges_fixed="0" degenerate_facets="0" '
                f'facets_removed="0" facets_reversed="0" backwards_edges="0"/>\n'
                f'    </part>'
            )

        item_tf_str = str(spec.get("transform", default_transform))
        if auto_brim and merged_verts and merged_faces:
            world_verts = _apply_affine_3x4(merged_verts, item_tf_str)
            for finding in bambu_cad_preview.check_mesh_brim_triggers(
                world_verts, merged_faces, material=resolved_material, object_name=str(spec["name"])
            ):
                brim_triggers.append(finding.to_dict())

        obj_model_files[f"3D/Objects/object_{obj_file_idx}.model"] = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<model unit="millimeter" xml:lang="en-US" '
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
            'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
            'requiredextensions="p">\n'
            ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
            ' <resources>\n' + "\n".join(sub_objs_xml) + "\n"
            ' </resources>\n'
            '</model>\n'
        )

        root_id = next_root_id
        next_root_id += 1
        root_uuid, item_uuid = str(uuid.uuid4()), str(uuid.uuid4())
        obj_ext = int(spec.get("extruder", parts[0].get("extruder", 1)))
        filaments_used.add(obj_ext)
        extra_meta = "".join(
            f'    <metadata key="{html.escape(str(k), quote=True)}" value="{html.escape(str(v), quote=True)}"/>\n'
            for k, v in (spec.get("metadata") or {}).items()
        )
        root_objects_xml.append(
            f'  <object id="{root_id}" p:UUID="{root_uuid}" type="model">\n'
            f'   <components>\n' + "\n".join(comp_xml) + "\n"
            f'   </components>\n'
            f'  </object>'
        )
        build_items_xml.append(
            f'  <item objectid="{root_id}" p:UUID="{item_uuid}" '
            f'transform="{html.escape(item_tf_str, quote=True)}" printable="1"/>'
        )
        obj_name_esc = html.escape(str(spec["name"]), quote=True)
        model_settings_objs.append(
            f'  <object id="{root_id}">\n'
            f'    <metadata key="name" value="{obj_name_esc}"/>\n'
            f'    <metadata key="extruder" value="{obj_ext}"/>\n'
            f'    <metadata face_count="{total_faces}"/>\n'
            f'{extra_meta}' + "\n".join(ms_parts_xml) + "\n"
            f'  </object>'
        )
        plate_instances_xml.append(
            f'    <model_instance>\n'
            f'      <metadata key="object_id" value="{root_id}"/>\n'
            f'      <metadata key="instance_id" value="0"/>\n'
            f'      <metadata key="identify_id" value="{100 + idx}"/>\n'
            f'    </model_instance>'
        )

    too_high = sorted(f for f in filaments_used if f < 1 or f > filament_count)
    if too_high:
        raise ValueError(
            f"Plate uses filament slot(s) {too_high} but the {profile.name} template defines {filament_count} filaments (1-{filament_count})."
        )

    # Multi-nozzle printers: pin each filament to the nozzle its spool feeds, or leave it to Bambu Studio.
    filament_map_mode = bambu_printers.FILAMENT_MAP_MODE_AUTO
    filament_map = [1] * filament_count
    nozzle_report: Dict[str, str] = {}
    colors_synced: List[int] = []
    if profile.is_multi_nozzle:
        nozzle_map, nozzle_source = _resolve_filament_nozzles(profile, manifest, filament_nozzles, ams_status)
        if nozzle_map:
            missing = sorted(f for f in filaments_used if f not in nozzle_map)
            if missing:
                raise ValueError(
                    f"No nozzle known for filament slot(s) {missing} (from {nozzle_source}). "
                    "Load those AMS slots or list every used slot in --filament-nozzles, e.g. '1:right,2:right,5:left'."
                )
            spare = nozzle_map[min(filaments_used)]
            filament_map = [nozzle_map.get(slot, spare) for slot in range(1, filament_count + 1)]
            filament_map_mode = bambu_printers.FILAMENT_MAP_MODE_MANUAL
            labels = {n.extruder: n.label for n in profile.nozzles}
            nozzle_report = {str(slot): labels[nozzle_map[slot]] for slot in sorted(filaments_used)}
            mode_notes.append(
                f"{profile.name} nozzles pinned from {nozzle_source}: "
                + ", ".join(f"filament {slot} -> {label}" for slot, label in nozzle_report.items())
            )
        else:
            mode_notes.append(
                f"{profile.name} nozzle assignment left to Bambu Studio ({filament_map_mode}); pass --ams-status or "
                "--filament-nozzles so each filament is sliced for the nozzle its spool is loaded on"
            )
        proj["filament_map"] = [str(v) for v in filament_map]
        proj["filament_map_mode"] = filament_map_mode
        ams_counts = _ams_counts_from_status(ams_status, profile) if ams_status is not None else None
        if ams_counts:
            proj["extruder_ams_count"] = ams_counts
        # Slice with the colors that are actually loaded: previews stay honest and purge volumes fit the real swaps.
        if ams_status is not None and not {"filament_colour", "flush_volumes_matrix"} & set(explicit_overrides):
            colors_synced = _sync_filament_colors_from_ams(proj, ams_status, profile)
            if colors_synced:
                mode_notes.append(
                    "filament colors and flush volumes set from live AMS slots " + ", ".join(str(c) for c in colors_synced)
                )
    elif filament_nozzles or manifest.get("filament_nozzles"):
        raise ValueError(f"filament_nozzles only applies to multi-nozzle printers; {profile.name} has one nozzle.")

    # Geometry-driven auto-brim escalation unless caller explicitly set brim overrides
    auto_brim_applied = False
    if auto_brim and brim_triggers and "brim_type" not in explicit_overrides and "brim_width" not in explicit_overrides:
        proj["brim_type"] = "outer_only"
        proj["brim_width"] = "5"
        auto_brim_applied = True
        rules = sorted({t["rule"] for t in brim_triggers})
        mode_notes.append(f"auto-brim enabled (outer_only, 5mm) triggered by: {', '.join(rules)}")

    # Embedded hardware pause-layer G-code metadata (M400 U1 pauses Bambu printers cleanly)
    raw_pauses = list(manifest.get("pause_z") or []) + list(pause_z or [])
    pause_layers: List[Dict[str, Any]] = []
    custom_gcode_xml: Optional[str] = None
    if raw_pauses:
        pause_layers = _compute_pause_layers(
            raw_pauses,
            initial_layer_h=float(proj.get("initial_layer_print_height") or proj.get("layer_height") or 0.2),
            layer_h=float(proj.get("layer_height") or 0.2),
        )
        layer_entries = "\n".join(
            f'    <layer top_z="{pl["z_mm"]:.3f}" type="2" extruder="1" color="" extra="M400 U1"/>'
            for pl in pause_layers
        )
        custom_gcode_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<custom_gcodes_per_layer>\n'
            '  <plate>\n'
            '    <plate_info id="1"/>\n'
            f'{layer_entries}\n'
            '    <mode value="SingleAsMulti"/>\n'
            '  </plate>\n'
            '</custom_gcodes_per_layer>\n'
        )
        mode_notes.append(
            "embedded pause layers: " + ", ".join(f"L{pl['layer']} (Z={pl['z_mm']}mm)" for pl in pause_layers)
        )

    plate_name = html.escape(str(manifest.get("plate_name") or out_path.stem), quote=True)
    root_3dmodel_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
        'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
        'requiredextensions="p">\n'
        ' <metadata name="Application">BambuStudio-02.09.02.62</metadata>\n'
        ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
        f' <metadata name="Title">{plate_name}</metadata>\n'
        ' <resources>\n' + "\n".join(root_objects_xml) + "\n"
        ' </resources>\n'
        f' <build p:UUID="{uuid.uuid4()}">\n' + "\n".join(build_items_xml) + "\n"
        ' </build>\n'
        '</model>\n'
    )
    model_settings_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<config>\n' + "\n".join(model_settings_objs) + "\n"
        '  <plate>\n'
        '    <metadata key="plater_id" value="1"/>\n'
        f'    <metadata key="plater_name" value="{plate_name}"/>\n'
        '    <metadata key="locked" value="false"/>\n'
        f'    <metadata key="filament_map_mode" value="{filament_map_mode}"/>\n'
        f'    <metadata key="filament_maps" value="{" ".join(str(v) for v in filament_map)}"/>\n'
        f'    <metadata key="filament_volume_maps" value="{" ".join(["0"] * filament_count)}"/>\n'
        + "\n".join(plate_instances_xml) + "\n"
        '  </plate>\n'
        '  <assemble>\n'
        '  </assemble>\n'
        '</config>\n'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
        ' <Default Extension="png" ContentType="image/png"/>\n'
        ' <Default Extension="gcode" ContentType="text/x.gcode"/>\n'
        '</Types>\n'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
        '</Relationships>\n'
    )
    model_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        + "\n".join(rels_3d) + "\n"
        '</Relationships>\n'
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        zout.writestr("[Content_Types].xml", content_types)
        zout.writestr("_rels/.rels", root_rels)
        zout.writestr("3D/3dmodel.model", root_3dmodel_xml)
        zout.writestr("3D/_rels/3dmodel.model.rels", model_rels)
        for rel_file, xml in obj_model_files.items():
            zout.writestr(rel_file, xml)
        zout.writestr("Metadata/model_settings.config", model_settings_xml)
        zout.writestr("Metadata/project_settings.config", json.dumps(proj, indent=2))
        if custom_gcode_xml is not None:
            zout.writestr("Metadata/custom_gcode_per_layer.xml", custom_gcode_xml)

    return {
        "verdict": "PROCEED",
        "output": str(out_path),
        "printer": profile.key,
        "preset": preset,
        "filaments_used": sorted(filaments_used),
        "filament_map_mode": filament_map_mode if profile.is_multi_nozzle else None,
        "filament_nozzles": nozzle_report,
        "filament_colors_synced": colors_synced,
        "mode": resolved_mode,
        "material": resolved_material,
        "auto_brim_applied": auto_brim_applied,
        "brim_triggers": brim_triggers,
        "pause_layers": pause_layers,
        "notes": mode_notes,
        "object_count": len(objects_spec),
        "bytes": out_path.stat().st_size,
    }


def _load_ams_status(path: Optional[str]) -> Optional[Dict[str, Any]]:
    """Read saved printer status; raw `bambu printer status --json` output is normalized on the fly."""
    if not path:
        return None
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if "ams_slots" in payload:
        return payload
    import bambu_preflight  # local import: preflight is only needed for raw status payloads

    return bambu_preflight.normalize_printer_status(payload)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Bambu Studio .3mf packager, paint remapper, and plate auditor.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_remap = sub.add_parser("remap-paint", help="Remap paint_color attributes in a .3mf in a single collision-free pass.")
    p_remap.add_argument("--input", required=True, help="Source .3mf path.")
    p_remap.add_argument("--output", required=True, help="Destination .3mf path.")
    p_remap.add_argument("--map", required=True, help="Slot or paint_color map, e.g. '1:3,2:4,3:2,4:1'.")

    printer_keys = sorted(bambu_printers.PRINTERS)
    p_audit = sub.add_parser("audit", help="Validate .3mf presets, extruder tags, flush floor, nozzle reach, and bed clearance.")
    p_audit.add_argument("--printer", choices=printer_keys, default=None, help="Printer the plate must target (default: read from the .3mf).")
    p_audit.add_argument("--input", required=True, help="Path to .3mf archive to audit.")
    p_audit.add_argument("--allow-low-flush-blocks", action="store_true", help="Allow flush_multiplier < 0.75 for solid block plates.")
    p_audit.add_argument("--min-gap-mm", type=float, default=DEFAULT_MIN_GAP_MM, help="Minimum XY clearance between objects in mm (default 6.0).")

    p_pack = sub.add_parser("pack", help="Pack STL/NPZ parts from a JSON plate manifest into a Bambu Studio .3mf.")
    p_pack.add_argument("--manifest", required=True, help="Path to JSON plate manifest.")
    p_pack.add_argument("--output", required=True, help="Output .3mf path.")
    p_pack.add_argument("--template-3mf", default=None, help="Optional reference .3mf to source project_settings.config.")
    p_pack.add_argument("--template-json", default=None, help="Optional JSON template overriding the bundled printer template.")
    p_pack.add_argument("--printer", choices=printer_keys, default=None, help="Target printer (default: manifest 'printer', then $PANDA_PRINTER, then p2s).")
    p_pack.add_argument("--filament-nozzles", default=None, help="Dual-nozzle printers: nozzle per filament slot, e.g. 'R,R,L,L' or '1:right,5:left'.")
    p_pack.add_argument("--ams-status", default=None, help="Dual-nozzle printers: saved `bambu_preflight.py status` JSON; pins each filament to the nozzle its AMS feeds and uses the loaded spool colors.")
    p_pack.add_argument("--mode", choices=("art", "functional", "hueforge"), default=None, help="Preset optimization mode (default art or manifest mode).")
    p_pack.add_argument("--material", choices=("pla", "petg", "abs", "asa", "pc", "pp"), default=None, help="Filament material for warp-risk auto-brim scaling.")
    p_pack.add_argument("--no-auto-brim", action="store_true", help="Disable automatic 5mm outer brim on warp_risk/stability findings.")
    p_pack.add_argument("--pause-z", action="append", type=float, default=[], help="Insert Bambu M400 U1 pause at Z height in mm (repeatable, for embedded magnets/nuts).")

    args = parser.parse_args(argv)
    try:
        if args.command == "remap-paint":
            mapping = parse_slot_remap(args.map)
            res = remap_3mf_paint_colors(Path(args.input), Path(args.output), mapping)
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "audit":
            res = audit_3mf(
                Path(args.input),
                allow_low_flush_blocks=args.allow_low_flush_blocks,
                min_gap_mm=args.min_gap_mm,
                printer=args.printer,
            )
            print(json.dumps(res, indent=2))
            return 0 if res["verdict"] == "PROCEED" else 2

        if args.command == "pack":
            res = pack_from_manifest(
                Path(args.manifest),
                Path(args.output),
                template_3mf=Path(args.template_3mf) if args.template_3mf else None,
                template_json=Path(args.template_json) if args.template_json else None,
                mode=args.mode,
                material=args.material,
                auto_brim=not args.no_auto_brim,
                pause_z=args.pause_z,
                printer=args.printer,
                filament_nozzles=args.filament_nozzles,
                ams_status=_load_ams_status(args.ams_status),
            )
            print(json.dumps(res, indent=2))
            return 0
    except Exception as exc:
        print(json.dumps({"verdict": "BLOCKED", "error": str(exc)}, indent=2))
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
