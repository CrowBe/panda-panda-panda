#!/usr/bin/env python3
"""Bambu Studio CLI slice gate with CAD receipt SHA-256 verification and AMS runway check."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import math
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import bambu_hardware  # noqa: E402
import bambu_preflight  # noqa: E402


DEFAULT_BAMBU_STUDIO_BIN = Path("/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")
BENIGN_SUCCESS_STRINGS = frozenset({"success", "success.", "ok", "ok."})


def _extract_plate_objects(
    exported_3mf: Path,
    plate_index: int = 1,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Extract skip-object identify_id map from Metadata/slice_info.config joined with Metadata/plate_<N>.json."""
    if not exported_3mf.is_file():
        return [], []
    try:
        with zipfile.ZipFile(exported_3mf, "r") as zf:
            names = set(zf.namelist())
            if "Metadata/slice_info.config" not in names:
                return [], []
            root = ET.fromstring(zf.read("Metadata/slice_info.config").decode("utf-8"))
            plate, _ = bambu_preflight._select_plate_from_xml(root, plate_index=plate_index)
            plate_json_member = f"Metadata/plate_{plate_index}.json"
            bbox_entries: Optional[List[Dict[str, Any]]] = None
            if plate_json_member in names:
                try:
                    pj = json.loads(zf.read(plate_json_member).decode("utf-8"))
                    raw_objs = pj.get("bbox_objects")
                    if isinstance(raw_objs, list):
                        bbox_entries = [
                            o for o in raw_objs
                            if isinstance(o, dict) and str(o.get("name") or "").strip().lower() != "wipe_tower"
                        ]
                except (json.JSONDecodeError, UnicodeDecodeError):
                    bbox_entries = None
    except (zipfile.BadZipFile, OSError, ET.ParseError, UnicodeDecodeError, ValueError):
        return [], []

    by_name: Dict[str, List[Dict[str, Any]]] = {}
    if bbox_entries is not None:
        for entry in bbox_entries:
            nm = str(entry.get("name") or "").strip()
            if nm:
                by_name.setdefault(nm, []).append(entry)

    slice_obj_els = plate.findall("object")
    slice_name_counts: Dict[str, int] = {}
    for el in slice_obj_els:
        nm = str(el.attrib.get("name") or "").strip()
        slice_name_counts[nm] = slice_name_counts.get(nm, 0) + 1

    plate_objects: List[Dict[str, Any]] = []
    notes: List[str] = []
    for el in slice_obj_els:
        raw_id = el.attrib.get("identify_id")
        identify_id: Optional[int] = None
        if raw_id is not None:
            try:
                identify_id = int(str(raw_id).strip())
            except ValueError:
                identify_id = None
        name = str(el.attrib.get("name") or "").strip()
        skipped = str(el.attrib.get("skipped", "false")).strip().lower() == "true"

        bbox_mm: Optional[List[float]] = None
        pick_id: Optional[int] = None
        if bbox_entries is None:
            bbox_status = "unavailable"
        else:
            matches = by_name.get(name) or []
            if len(matches) == 1 and slice_name_counts.get(name, 0) == 1:
                m = matches[0]
                raw_bbox = m.get("bbox")
                if isinstance(raw_bbox, list) and len(raw_bbox) == 4:
                    try:
                        vals = [round(float(v), 2) for v in raw_bbox]
                        if all(math.isfinite(v) for v in vals):
                            bbox_mm = vals
                    except (TypeError, ValueError):
                        bbox_mm = None
                if m.get("id") is not None:
                    try:
                        pick_id = int(m["id"])
                    except (TypeError, ValueError):
                        pick_id = None
                bbox_status = "matched"
            elif len(matches) > 1 or slice_name_counts.get(name, 0) > 1:
                bbox_status = "ambiguous"
                msg = f"Ambiguous plate_{plate_index}.json bbox mapping for duplicate object name {name!r}."
                if msg not in notes:
                    notes.append(msg)
            else:
                bbox_status = "unmatched"

        plate_objects.append(
            {
                "identify_id": identify_id,
                "pick_id": pick_id,
                "name": name,
                "skipped": skipped,
                "bbox_mm": bbox_mm,
                "bbox_status": bbox_status,
            }
        )
    return plate_objects, notes


def _extract_waste_and_cost(
    exported_3mf: Path,
    plate_index: int = 1,
    total_weight_g: Optional[float] = None,
    reconciled_slot_grams: Optional[Mapping[int, float]] = None,
    reconciled_trusted: bool = True,
) -> Dict[str, Any]:
    """Stream plate_<N>.gcode line-by-line for model vs flush/prime-tower waste grams and estimate filament cost."""
    unavailable: Dict[str, Any] = {
        "waste_available": False,
        "cost_available": False,
        "total_g": round(float(total_weight_g), 2) if isinstance(total_weight_g, (int, float)) else None,
        "model_g": None,
        "flush_g": None,
        "prime_tower_g": None,
        "waste_g": None,
        "waste_ratio_pct": None,
        "estimated_filament_cost_usd": None,
        "cost_source": "unavailable",
    }
    if not exported_3mf.is_file():
        return unavailable

    # Stream G-code extrusion per tool directly from the zip stream (no full-file buffering).
    densities: List[float] = []
    diameters: List[float] = []
    relative_ext = False
    abs_e = 0.0
    in_flush = False
    in_tower = False
    active_tool = 0
    flush_mm_by_tool: Dict[int, float] = {}
    tower_mm_by_tool: Dict[int, float] = {}
    total_mm_by_tool: Dict[int, float] = {}
    has_ext_moves = False
    est_cost: Optional[float] = None
    cost_source = "unavailable"

    try:
        with zipfile.ZipFile(exported_3mf, "r") as zf:
            names = set(zf.namelist())
            gcode_member = f"Metadata/plate_{plate_index}.gcode"
            proj_costs: List[Optional[float]] = []
            if "Metadata/project_settings.config" in names:
                try:
                    proj = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))
                    for c in proj.get("filament_cost") or []:
                        try:
                            val = float(c)
                            proj_costs.append(val if (math.isfinite(val) and val > 0.0) else None)
                        except (TypeError, ValueError):
                            proj_costs.append(None)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    pass

            slot_grams: Dict[int, float] = {}
            if reconciled_slot_grams is not None:
                if reconciled_trusted:
                    for fid, ug in reconciled_slot_grams.items():
                        try:
                            f_id = int(fid)
                            g_val = float(ug)
                            if f_id > 0 and math.isfinite(g_val) and g_val > 0.0:
                                slot_grams[f_id] = g_val
                        except (TypeError, ValueError):
                            pass
            elif "Metadata/slice_info.config" in names:
                try:
                    root = ET.fromstring(zf.read("Metadata/slice_info.config").decode("utf-8"))
                    plate, _ = bambu_preflight._select_plate_from_xml(root, plate_index=plate_index)
                    for fel in plate.findall("filament"):
                        try:
                            fid = int(fel.attrib.get("id", "0"))
                            ug = float(fel.attrib.get("used_g", "0"))
                            if fid > 0 and math.isfinite(ug) and ug > 0:
                                slot_grams[fid] = ug
                        except ValueError:
                            pass
                except (ET.ParseError, ValueError, UnicodeDecodeError):
                    pass

            if slot_grams and proj_costs:
                total_usd = 0.0
                all_priced = True
                for fid, grams in slot_grams.items():
                    rate = proj_costs[fid - 1] if fid - 1 < len(proj_costs) else None
                    if rate is None:
                        all_priced = False
                        break
                    total_usd += (grams / 1000.0) * rate
                if all_priced:
                    est_cost = round(total_usd, 2)
                    cost_source = "reconciled_profile" if reconciled_slot_grams is not None else "project_profile"
            elif (
                reconciled_slot_grams is None
                and isinstance(total_weight_g, (int, float))
                and total_weight_g > 0
                and proj_costs
                and proj_costs[0] is not None
            ):
                est_cost = round((float(total_weight_g) / 1000.0) * proj_costs[0], 2)
                cost_source = "project_profile"

            if gcode_member not in names:
                return {
                    **unavailable,
                    "cost_available": est_cost is not None,
                    "estimated_filament_cost_usd": est_cost,
                    "cost_source": cost_source,
                }

            with zf.open(gcode_member, "r") as gcode_stream:
                for raw_bytes in gcode_stream:
                    line = raw_bytes.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    if line.startswith(";"):
                        if not densities:
                            m_den = bambu_preflight._RE_DENSITY_HEADER.match(line)
                            if m_den:
                                densities = bambu_preflight._parse_header_floats(m_den.group(1))
                                continue
                        if not diameters:
                            m_dia = bambu_preflight._RE_DIAMETER_HEADER.match(line)
                            if m_dia:
                                diameters = bambu_preflight._parse_header_floats(m_dia.group(1))
                                continue
                        if line == "; FLUSH_START":
                            in_flush = True
                        elif line == "; FLUSH_END":
                            in_flush = False
                        elif line.startswith("; FEATURE:"):
                            feat = line.split(":", 1)[1].strip().lower()
                            in_tower = feat == "prime tower"
                        continue

                    code = line.split(";", 1)[0].strip()
                    if not code:
                        continue
                    if bambu_preflight._RE_M83_CMD.match(code):
                        relative_ext = True
                        continue
                    if bambu_preflight._RE_M82_CMD.match(code):
                        relative_ext = False
                        continue
                    m_g92 = bambu_preflight._RE_G92_CMD.match(code)
                    if m_g92:
                        m_e = bambu_preflight._RE_E_PARAM.search(m_g92.group(1))
                        if m_e:
                            abs_e = float(m_e.group(1))
                        continue
                    m_m620 = bambu_preflight._RE_M620_CMD.match(code)
                    if m_m620:
                        m_slot = bambu_preflight._RE_M620_SLOT.search(m_m620.group(1).strip())
                        if m_slot:
                            s_idx = int(m_slot.group(1))
                            if s_idx < 255 and s_idx not in bambu_preflight.GCODE_UNLOAD_SENTINELS:
                                active_tool = s_idx
                        continue
                    m_tool = bambu_preflight._RE_TOOL_CMD.match(code)
                    if m_tool:
                        t_idx = int(m_tool.group(1))
                        if t_idx < 255 and t_idx not in bambu_preflight.GCODE_UNLOAD_SENTINELS:
                            active_tool = t_idx
                        continue
                    m_mv = bambu_preflight._RE_EXT_MOVE_CMD.match(code)
                    if m_mv:
                        m_e = bambu_preflight._RE_E_PARAM.search(m_mv.group(1))
                        if m_e:
                            e_val = float(m_e.group(1))
                            delta = e_val if relative_ext else (e_val - abs_e)
                            if not relative_ext:
                                abs_e = e_val
                            if delta != 0.0:
                                if delta > 0.0:
                                    has_ext_moves = True
                                total_mm_by_tool[active_tool] = total_mm_by_tool.get(active_tool, 0.0) + delta
                                if in_flush:
                                    flush_mm_by_tool[active_tool] = flush_mm_by_tool.get(active_tool, 0.0) + delta
                                elif in_tower:
                                    tower_mm_by_tool[active_tool] = tower_mm_by_tool.get(active_tool, 0.0) + delta
    except (zipfile.BadZipFile, OSError):
        return unavailable

    if not has_ext_moves:
        return {
            **unavailable,
            "cost_available": est_cost is not None,
            "estimated_filament_cost_usd": est_cost,
            "cost_source": cost_source,
        }

    def _sum_tool_grams(mm_map: Dict[int, float]) -> float:
        total_g = 0.0
        for tid, net_mm in mm_map.items():
            if net_mm <= 0.0:
                continue
            dia = diameters[tid] if tid < len(diameters) else (diameters[0] if diameters else bambu_preflight.DEFAULT_FILAMENT_DIAMETER_MM)
            dens = densities[tid] if tid < len(densities) else (densities[0] if densities else bambu_preflight.DEFAULT_FILAMENT_DENSITY_G_CM3)
            total_g += bambu_preflight._mm_to_grams(net_mm, dia, dens)
        return round(total_g, 2)

    flush_g = _sum_tool_grams(flush_mm_by_tool)
    tower_g = _sum_tool_grams(tower_mm_by_tool)
    parsed_total_g = _sum_tool_grams(total_mm_by_tool)
    eff_total_g = round(float(total_weight_g), 2) if isinstance(total_weight_g, (int, float)) and total_weight_g > 0 else parsed_total_g
    waste_g = round(min(eff_total_g, flush_g + tower_g), 2)
    model_g = round(max(0.0, eff_total_g - waste_g), 2)
    ratio = round((waste_g / eff_total_g) * 100.0, 1) if eff_total_g > 0 else 0.0

    return {
        "waste_available": True,
        "cost_available": est_cost is not None,
        "total_g": eff_total_g,
        "model_g": model_g,
        "flush_g": flush_g,
        "prime_tower_g": tower_g,
        "waste_g": waste_g,
        "waste_ratio_pct": ratio,
        "estimated_filament_cost_usd": est_cost,
        "cost_source": cost_source,
    }


def _extract_slice_info_metrics(exported_3mf: Path, plate_index: Optional[int] = None) -> Dict[str, Any]:
    """Parse prediction_seconds and weight_g from Metadata/slice_info.config inside a sliced .gcode.3mf."""
    if not exported_3mf.is_file():
        return {}
    try:
        with zipfile.ZipFile(exported_3mf, "r") as zf:
            if "Metadata/slice_info.config" not in set(zf.namelist()):
                return {}
            root = ET.fromstring(zf.read("Metadata/slice_info.config").decode("utf-8"))
    except (zipfile.BadZipFile, OSError, ET.ParseError, UnicodeDecodeError):
        return {}

    metrics: Dict[str, Any] = {}
    try:
        plate, _ = bambu_preflight._select_plate_from_xml(root, plate_index=plate_index)
    except ValueError:
        return metrics
    for meta in plate.findall("metadata"):
        key = meta.attrib.get("key")
        val = meta.attrib.get("value")
        if key == "prediction" and val is not None:
            try:
                metrics["prediction_seconds"] = int(round(float(val)))
            except ValueError:
                pass
        elif key == "weight" and val is not None:
            try:
                metrics["weight_g"] = round(float(val), 2)
            except ValueError:
                pass
    obj_els = plate.findall("object")
    if obj_els:
        active_objs = [el for el in obj_els if str(el.attrib.get("skipped", "false")).strip().lower() != "true"]
        metrics["object_count"] = len(active_objs)
    return metrics


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def detect_3mf_color_profile(path: Path) -> Dict[str, Any]:
    """Detect whether a .3mf uses paint_color triangles or multiple extruders."""
    has_paint_color = False
    extruders = set()
    with zipfile.ZipFile(path, "r") as zf:
        for name in zf.namelist():
            if name.endswith(".model"):
                text = zf.read(name).decode("utf-8", errors="replace")
                if 'paint_color="' in text:
                    has_paint_color = True
            elif name == "Metadata/model_settings.config":
                try:
                    root = ET.fromstring(zf.read(name))
                    for meta in root.iter("metadata"):
                        if meta.attrib.get("key") == "extruder":
                            val = meta.attrib.get("value", "").strip()
                            if val.isdigit():
                                extruders.add(int(val))
                except ET.ParseError:
                    pass
    is_multicolor = has_paint_color or len(extruders) > 1
    return {
        "has_paint_color": has_paint_color,
        "extruders": sorted(extruders),
        "is_multicolor": is_multicolor,
    }


def normalize_export_filename(export_name: Optional[str], input_path: Path) -> str:
    """Return a bare relative .gcode.3mf filename (never an absolute path) for Bambu Studio CLI --export-3mf."""
    raw = (export_name or f"{input_path.stem}.gcode.3mf").strip()
    if not raw:
        raise ValueError("Export filename cannot be empty.")
    # Strip any directory components so Bambu Studio CLI never double-joins outputdir + absolute path.
    bare = Path(raw.replace("\\", "/")).name
    if not bare or bare in (".", "..") or "/" in bare or "\\" in bare:
        raise ValueError(f"Invalid --export-3mf filename {export_name!r}; must resolve to a bare relative filename.")
    if not bare.endswith(".3mf"):
        bare = f"{bare}.gcode.3mf"
    return bare


def verify_cad_receipt(
    input_path: Path,
    input_sha256: str,
    color_profile: Dict[str, Any],
    receipt_path: Optional[Path],
    skip_cad_receipt: bool,
    allow_no_png_ci: bool,
) -> Tuple[List[str], List[str], Dict[str, Any]]:
    """Enforce SHA-256-matched cad-preview-receipt.json fail-closed on multi-color plates."""
    blockers: List[str] = []
    warnings: List[str] = []
    info: Dict[str, Any] = {
        "required": True,
        "skipped": False,
        "verified": False,
        "receipt_path": None,
    }

    if skip_cad_receipt:
        if color_profile["is_multicolor"]:
            blockers.append(
                "--skip-cad-receipt is disallowed for multi-color or paint_color .3mf plates. "
                "Run bambu_cad_preview.py inspect on the packed .3mf first."
            )
            return blockers, warnings, info
        info["required"] = False
        info["skipped"] = True
        warnings.append("CAD preview receipt explicitly skipped via --skip-cad-receipt on single-color part.")
        return blockers, warnings, info

    candidate = receipt_path
    if candidate is None:
        auto_candidate = input_path.with_name("cad-preview-receipt.json")
        if auto_candidate.is_file():
            candidate = auto_candidate

    if candidate is None or not candidate.is_file():
        blockers.append(
            "Missing cad-preview-receipt.json. Run scripts/bambu_cad_preview.py inspect "
            f"--input {input_path.name} before slicing."
        )
        return blockers, warnings, info

    info["receipt_path"] = str(candidate.resolve())
    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
    except Exception as exc:
        blockers.append(f"Failed to parse CAD preview receipt {candidate}: {exc}")
        return blockers, warnings, info

    if data.get("verdict") != "PASS":
        blockers.append(f"CAD preview receipt verdict is {data.get('verdict')!r} (expected 'PASS').")
    if data.get("input_sha256") != input_sha256:
        blockers.append(
            "CAD preview receipt SHA-256 mismatch (stale receipt after .3mf edit). "
            f"Expected {input_sha256[:12]}..., receipt has {str(data.get('input_sha256', ''))[:12]}...."
        )
    if not data.get("timestamp"):
        blockers.append("CAD preview receipt missing UTC timestamp.")

    png_ok = bool(data.get("png_generated"))
    if not png_ok:
        if allow_no_png_ci:
            warnings.append("CAD preview receipt has png_generated=false (permitted via --allow-no-png-ci).")
        else:
            blockers.append(
                "CAD preview receipt has png_generated=false. Render the 4-angle turnaround PNG "
                "(or pass --allow-no-png-ci in headless CI)."
            )

    info["verified"] = len(blockers) == 0
    info["receipt_timestamp"] = data.get("timestamp")
    info["png_generated"] = png_ok
    info["png_path"] = data.get("png_path")
    return blockers, warnings, info


def verify_assembly_receipt(
    input_path: Path,
    input_sha256: str,
    assembly_receipt: Optional[Path],
) -> Tuple[List[str], List[str], Optional[Dict[str, Any]]]:
    """Verify SHA-256-bound assembly-check-receipt.json when explicitly provided or auto-discovered beside input."""
    candidate = assembly_receipt
    explicit = candidate is not None
    if candidate is None:
        sibling = input_path.with_name("assembly-check-receipt.json")
        if sibling.is_file():
            candidate = sibling
    if candidate is None:
        return [], [], None

    blockers: List[str] = []
    warnings: List[str] = []
    info: Dict[str, Any] = {
        "required": explicit,
        "verified": False,
        "receipt_path": str(candidate.resolve()) if candidate.exists() else str(candidate),
    }
    if not candidate.is_file():
        blockers.append(
            f"Assembly receipt not found at {candidate}. Run scripts/bambu_cad_preview.py assemble-check first."
        )
        return blockers, warnings, info

    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
    except Exception as exc:
        blockers.append(f"Failed to parse assembly receipt {candidate}: {exc}")
        return blockers, warnings, info

    verdict = data.get("verdict")
    if verdict != "OK":
        blockers.append(f"Assembly check receipt verdict is {verdict!r} (expected 'OK').")
    if data.get("input_sha256") != input_sha256:
        blockers.append(
            "Assembly check receipt input_sha256 mismatch (stale receipt after .3mf edit). "
            f"Expected {input_sha256[:12]}..., receipt has {str(data.get('input_sha256', ''))[:12]}...."
        )
    poses_sha = data.get("poses_sha256")
    if not poses_sha:
        blockers.append("Assembly check receipt is missing poses_sha256.")
    else:
        poses_path_raw = data.get("poses_path")
        poses_p = candidate.parent / (poses_path_raw or "")
        if not poses_p.is_file():
            blockers.append("Missing assembly poses file; rerun assemble-check.")
        elif sha256_file(poses_p) != poses_sha:
            blockers.append("Assembly check receipt poses_sha256 mismatch (stale receipt after poses JSON edit).")

    info["verified"] = len(blockers) == 0
    info["verdict"] = verdict
    info["assembled_height_mm"] = data.get("assembled_height_mm")
    return blockers, warnings, info


def evaluate_payload_budget(
    weight_g: Optional[float],
    object_count: Optional[int],
    hardware_ids: Optional[Sequence[str]],
    max_weight_g: Optional[float],
    allow_overweight: bool = False,
) -> Tuple[List[str], List[str], Optional[Dict[str, Any]]]:
    """Validate sliced weight against hardware single-shell limits and explicit whole-plate caps."""
    if max_weight_g is not None:
        mw = float(max_weight_g)
        if not math.isfinite(mw) or mw <= 0.0:
            raise ValueError(f"--max-weight-g must be finite and > 0, got {max_weight_g}")

    hw_specs: List[Dict[str, Any]] = []
    hw_caps: List[float] = []
    for hid in hardware_ids or []:
        raw = str(hid or "").strip()
        if not raw:
            raise ValueError("--hardware value must be non-empty.")
        spec_entry = bambu_hardware.resolve_hardware_spec(raw)
        cad_spec = spec_entry.get("cad_spec") or {}
        hw_w = cad_spec.get("max_shell_weight_g")
        if hw_w is not None:
            hw_w_f = float(hw_w)
            if not math.isfinite(hw_w_f) or hw_w_f <= 0.0:
                raise ValueError(f"Hardware {raw!r} has invalid max_shell_weight_g={hw_w!r}")
            hw_caps.append(hw_w_f)
        hw_specs.append(
            {
                "id": spec_entry["id"],
                "source": spec_entry["source"],
                "max_shell_weight_g": float(hw_w) if hw_w is not None else None,
            }
        )

    hw_max_shell_weight_g = min(hw_caps) if hw_caps else None
    plate_cap_g = float(max_weight_g) if max_weight_g is not None else None
    if hw_max_shell_weight_g is None and plate_cap_g is None:
        return [], [], (
            {"hardware_specs": hw_specs, "verdict": "NO_WEIGHT_CAP"} if hw_specs else None
        )

    blockers: List[str] = []
    warnings: List[str] = []

    valid_weight: Optional[float] = None
    if weight_g is not None:
        try:
            wf = float(weight_g)
            if wf > 0.0 and wf == wf and wf != float("inf"):
                valid_weight = round(wf, 2)
        except (TypeError, ValueError):
            valid_weight = None

    if valid_weight is None:
        blockers.append(
            "Sliced plate weight_g is missing or invalid; cannot verify payload weight budget."
        )
    else:
        if plate_cap_g is not None and valid_weight > plate_cap_g + 1e-6:
            msg = f"Sliced plate weight {valid_weight}g exceeds --max-weight-g {plate_cap_g}g."
            if allow_overweight:
                warnings.append(msg + " (permitted via --allow-overweight)")
            else:
                blockers.append(msg)

        if hw_max_shell_weight_g is not None:
            hw_names = ", ".join(h["id"] for h in hw_specs if h["max_shell_weight_g"] is not None)
            if object_count is None or object_count != 1:
                msg = (
                    f"Cannot certify single-shell hardware weight budget <= {hw_max_shell_weight_g}g ({hw_names}) "
                    f"on a plate with object_count={object_count} (slice_info.config reports plate-wide grams only). "
                    "Slice the shell alone as a 1-object plate to verify its real weight (or pass --allow-overweight)."
                )
                if allow_overweight:
                    warnings.append(msg)
                else:
                    blockers.append(msg)
            elif valid_weight > hw_max_shell_weight_g + 1e-6:
                msg = (
                    f"Sliced shell weight {valid_weight}g exceeds hardware max_shell_weight_g "
                    f"{hw_max_shell_weight_g}g ({hw_names}). Use thinner walls (2 loops) and lightning infill."
                )
                if allow_overweight:
                    warnings.append(msg + " (permitted via --allow-overweight)")
                else:
                    blockers.append(msg)

    report = {
        "hardware_specs": hw_specs,
        "hardware_max_shell_weight_g": hw_max_shell_weight_g,
        "plate_max_weight_g": plate_cap_g,
        "sliced_weight_g": valid_weight,
        "object_count": object_count,
        "allow_overweight": bool(allow_overweight),
        "verdict": "PASS" if not blockers else "BLOCKED",
    }
    return blockers, warnings, report


def extract_plate_preview(
    exported_3mf: Path,
    out_dir: Path,
    plate_index: int = 1,
) -> Tuple[Optional[Path], Optional[str]]:
    """Extract Metadata/plate_<plate_index>.png from a sliced .gcode.3mf archive, returning (path, error)."""
    if not exported_3mf.is_file():
        return None, f"Exported sliced archive missing at {exported_3mf}"
    member = f"Metadata/plate_{plate_index}.png"
    try:
        with zipfile.ZipFile(exported_3mf, "r") as zf:
            if member not in zf.namelist():
                return None, f"Exported sliced archive {exported_3mf.name} is missing {member}"
            data = zf.read(member)
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                return None, f"{member} in {exported_3mf.name} is not a valid PNG"
            dst = out_dir / f"plate_{plate_index}.png"
            dst.write_bytes(data)
            return dst, None
    except zipfile.BadZipFile:
        return None, f"Exported sliced archive {exported_3mf.name} is corrupt (not a valid ZIP/.3mf)"


def _count_input_build_items(path: Path, plate_index: Optional[int] = None) -> Optional[int]:
    """Count objects on the selected plate of a .3mf archive without counting unrelated plates."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            # Prefer per-plate <model_instance> assignments from Metadata/model_settings.config when present
            if "Metadata/model_settings.config" in names:
                ms_root = ET.fromstring(zf.read("Metadata/model_settings.config"))
                plates = ms_root.findall("plate")
                if plates:
                    target_idx = int(plate_index) if plate_index is not None else 1
                    matched_plate = None
                    for pos, p_el in enumerate(plates, start=1):
                        pid = None
                        for meta in p_el.findall("metadata"):
                            if meta.attrib.get("key") == "plater_id":
                                pid = meta.attrib.get("value", "").strip()
                                break
                        if pid == str(target_idx) or (pid is None and pos == target_idx):
                            matched_plate = p_el
                            break
                    if matched_plate is not None:
                        instances = matched_plate.findall("model_instance")
                        if instances:
                            return len(instances)
                    # Multi-plate archive where selected plate had no countable instance entries -> unavailable
                    if len(plates) > 1 or target_idx != 1:
                        return None

            # Fallback to 3D/3dmodel.model <item> count ONLY for single-plate archives on plate 1
            if plate_index is not None and int(plate_index) != 1:
                return None
            if "3D/3dmodel.model" not in names:
                return None
            root = ET.fromstring(zf.read("3D/3dmodel.model"))
            items = [el for el in root.iter() if el.tag.endswith("}item") or el.tag == "item"]
            return len(items) if items else None
    except Exception:
        return None


def run_slice_gate(
    input_path: Path,
    output_dir: Path,
    export_name: Optional[str] = None,
    bambu_studio_bin: Optional[Path] = None,
    cad_receipt: Optional[Path] = None,
    skip_cad_receipt: bool = False,
    allow_no_png_ci: bool = False,
    check_runway: bool = False,
    status_file: Optional[str] = None,
    bambu_cli: Optional[str] = None,
    host: Optional[str] = None,
    runway_margin: float = bambu_preflight.DEFAULT_RUNWAY_MARGIN,
    mock_result_json: Optional[Path] = None,
    verdict_out: Optional[Path] = None,
    timeout: int = 300,
    plate_index: Optional[int] = None,
    hardware: Optional[Sequence[str]] = None,
    max_weight_g: Optional[float] = None,
    assembly_receipt: Optional[Path] = None,
    allow_overweight: bool = False,
) -> Dict[str, Any]:
    if not input_path.is_file():
        raise FileNotFoundError(f"Input .3mf file not found: {input_path}")
    # Fail fast on invalid weight cap or unknown hardware ID before invoking Bambu Studio
    if max_weight_g is not None:
        mw = float(max_weight_g)
        if not math.isfinite(mw) or mw <= 0.0:
            raise ValueError(f"--max-weight-g must be finite and > 0, got {max_weight_g}")
    for hid in hardware or []:
        spec_entry = bambu_hardware.resolve_hardware_spec(str(hid))
        hw_w = (spec_entry.get("cad_spec") or {}).get("max_shell_weight_g")
        if hw_w is not None and (not math.isfinite(float(hw_w)) or float(hw_w) <= 0.0):
            raise ValueError(f"Hardware {hid!r} has invalid max_shell_weight_g={hw_w!r}")

    output_dir.mkdir(parents=True, exist_ok=True)
    input_sha256 = sha256_file(input_path)
    color_profile = detect_3mf_color_profile(input_path)
    export_rel = normalize_export_filename(export_name, input_path)

    blockers: List[str] = []
    warnings: List[str] = []

    rcpt_blockers, rcpt_warnings, rcpt_info = verify_cad_receipt(
        input_path=input_path,
        input_sha256=input_sha256,
        color_profile=color_profile,
        receipt_path=cad_receipt,
        skip_cad_receipt=skip_cad_receipt,
        allow_no_png_ci=allow_no_png_ci,
    )
    blockers.extend(rcpt_blockers)
    warnings.extend(rcpt_warnings)

    asm_blockers, asm_warnings, asm_info = verify_assembly_receipt(
        input_path=input_path,
        input_sha256=input_sha256,
        assembly_receipt=assembly_receipt,
    )
    blockers.extend(asm_blockers)
    warnings.extend(asm_warnings)

    cli_command: Optional[List[str]] = None
    cli_returncode: Optional[int] = None
    result_json_path: Path
    exported_3mf = output_dir / export_rel

    input_resolved = input_path.resolve()
    exported_resolved = exported_3mf.resolve()
    if exported_resolved == input_resolved:
        raise ValueError(
            f"Export path {exported_3mf} resolves to the input file {input_path}. "
            "Use a separate --outputdir or distinct --export-name (e.g. <name>.gcode.3mf)."
        )

    # Clear stale preview/slice outputs only after verifying none alias the source input.
    for stale_png in output_dir.glob("plate_*.png"):
        if stale_png.is_file() and stale_png.resolve() != input_resolved:
            stale_png.unlink()
    slice_started_at: Optional[float] = None
    if mock_result_json is None:
        for stale_gc in output_dir.glob("plate_*.gcode"):
            if stale_gc.is_file() and stale_gc.resolve() != input_resolved:
                stale_gc.unlink()
        for stale in (output_dir / "result.json", exported_3mf):
            if stale.exists() and stale.resolve() != input_resolved:
                stale.unlink()

    if blockers and mock_result_json is None:
        result_json_path = output_dir / "result.json"
    elif mock_result_json is not None:
        result_json_path = mock_result_json
        cli_command = [
            str(bambu_studio_bin or DEFAULT_BAMBU_STUDIO_BIN),
            "--slice",
            "0",
            "--outputdir",
            str(output_dir.resolve()),
            "--export-3mf",
            export_rel,
            str(input_path.resolve()),
        ]
        cli_returncode = 0
    else:
        studio_bin = bambu_studio_bin or bambu_preflight.resolve_bambu_studio_bin() or DEFAULT_BAMBU_STUDIO_BIN
        if not (studio_bin.is_file() and os.access(str(studio_bin), os.X_OK)):
            blockers.append(
                f"Bambu Studio CLI not found or not executable at {studio_bin}. "
                "Install Bambu Studio, set BAMBU_STUDIO_BIN, or pass --bambu-studio <path>."
            )
            result_json_path = output_dir / "result.json"
        else:
            cli_command = [
                str(studio_bin),
                "--slice",
                "0",
                "--outputdir",
                str(output_dir.resolve()),
                "--export-3mf",
                export_rel,
                str(input_path.resolve()),
            ]
            # Safety guard: --export-3mf must strictly be a bare relative filename.
            assert "/" not in export_rel and "\\" not in export_rel
            slice_started_at = time.time()
            proc = subprocess.run(
                cli_command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            cli_returncode = proc.returncode
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
                blockers.append(f"Bambu Studio CLI exited with code {proc.returncode}: {detail[:300]}")
            result_json_path = output_dir / "result.json"

    resolved_plate = plate_index if plate_index is not None else 1
    slice_summary: Dict[str, Any] = {}
    if result_json_path.is_file():
        res_data = json.loads(result_json_path.read_text(encoding="utf-8"))
        rc_val = int(res_data.get("return_code", -1))
        warn_msg = str(res_data.get("warning_message") or "").strip()
        err_msg = str(res_data.get("error_string") or "").strip()

        if rc_val != 0:
            blockers.append(f"Bambu Studio result.json return_code={rc_val} (expected 0). error_string={err_msg!r}")
        if warn_msg:
            blockers.append(f"Bambu Studio emitted slice warning: {warn_msg}")
        if err_msg and not (rc_val == 0 and err_msg.lower() in BENIGN_SUCCESS_STRINGS):
            blockers.append(f"Bambu Studio emitted slice error: {err_msg}")

        plate0: Dict[str, Any] = {}
        try:
            plate0, resolved_plate = bambu_preflight._select_plate_from_json(res_data, plate_index=plate_index)
        except ValueError as exc:
            if res_data.get("sliced_plates"):
                blockers.append(str(exc))
        si_metrics = _extract_slice_info_metrics(exported_3mf, plate_index=resolved_plate)
        pred_sec = plate0.get("prediction")
        if pred_sec is None:
            pred_sec = si_metrics.get("prediction_seconds")
        weight_val = plate0.get("weight")
        if weight_val is None:
            weight_val = si_metrics.get("weight_g")
        obj_count = si_metrics.get("object_count")
        if obj_count is None:
            obj_count = _count_input_build_items(input_path, plate_index=resolved_plate)
        slice_summary = {
            "return_code": rc_val,
            "warning_message": warn_msg,
            "error_string": err_msg,
            "plate_index": resolved_plate,
            "prediction_seconds": pred_sec,
            "weight_g": weight_val,
            "object_count": obj_count,
            "filaments": plate0.get("filaments") or [],
        }
    elif mock_result_json is not None or cli_returncode == 0:
        blockers.append(f"Expected Bambu Studio result.json not found at {result_json_path}")

    # Only accept a loose sibling plate_<N>.gcode if it was produced by this live slice run
    # (prevents stale leftover G-code files from contaminating reconciliation).
    verified_sibling_gcode: Optional[Path] = None
    if slice_started_at is not None:
        cand_gcode = output_dir / f"plate_{resolved_plate}.gcode"
        if cand_gcode.is_file():
            try:
                if cand_gcode.stat().st_mtime >= slice_started_at - 1.0:
                    verified_sibling_gcode = cand_gcode
            except OSError:
                verified_sibling_gcode = None

    reconciled_grams: Optional[bambu_preflight.ReconciledSlotGrams] = None
    if result_json_path.is_file() and slice_summary.get("filaments"):
        try:
            reconciled_grams = bambu_preflight.extract_reconciled_slot_grams(
                result_json_path,
                gcode_3mf=exported_3mf if exported_3mf.is_file() else None,
                plate_index=resolved_plate,
                sibling_gcode=verified_sibling_gcode,
            )
            slice_summary["gram_source"] = reconciled_grams.source
            slice_summary["reconciled_filament_grams"] = {str(k): v for k, v in reconciled_grams.grams.items()}
            if reconciled_grams.gcode_grams:
                slice_summary["gcode_filament_grams"] = {str(k): v for k, v in reconciled_grams.gcode_grams.items()}
            warnings.extend(reconciled_grams.warnings)
        except Exception:
            reconciled_grams = None

    plate_preview, preview_err = extract_plate_preview(exported_3mf, output_dir, plate_index=resolved_plate)
    if preview_err:
        blockers.append(preview_err)

    advisories: List[str] = []
    slice_succeeded = cli_returncode == 0 and (not slice_summary or slice_summary.get("return_code") == 0)
    if slice_succeeded and exported_3mf.is_file():
        plate_objects, obj_notes = _extract_plate_objects(exported_3mf, plate_index=resolved_plate)
        advisories.extend(obj_notes)
        rec_grams_arg: Optional[Dict[int, float]] = None
        rec_trusted = True
        if reconciled_grams is not None:
            rec_grams_arg = reconciled_grams.grams
            # If reconciliation warned that G-code parsing failed or fell back under ambiguity, don't trust slot cost.
            rec_trusted = bool(reconciled_grams.grams) and not any(
                "retaining slice metadata" in w.lower() or "implausible" in w.lower()
                for w in (reconciled_grams.warnings or [])
            )
        elif slice_summary.get("filaments"):
            rec_grams_arg = {}
            rec_trusted = False
        waste_and_cost = _extract_waste_and_cost(
            exported_3mf,
            plate_index=resolved_plate,
            total_weight_g=slice_summary.get("weight_g"),
            reconciled_slot_grams=rec_grams_arg,
            reconciled_trusted=rec_trusted,
        )
    else:
        plate_objects = []
        waste_and_cost = _extract_waste_and_cost(Path(""), plate_index=resolved_plate, total_weight_g=None)

    runway_report: Optional[Dict[str, Any]] = None
    if (check_runway or status_file) and result_json_path.is_file():
        try:
            if reconciled_grams is None:
                reconciled_grams = bambu_preflight.extract_reconciled_slot_grams(
                    result_json_path,
                    gcode_3mf=exported_3mf if exported_3mf.is_file() else None,
                    plate_index=resolved_plate,
                    sibling_gcode=verified_sibling_gcode,
                )
                slice_summary["gram_source"] = reconciled_grams.source
                slice_summary["reconciled_filament_grams"] = {str(k): v for k, v in reconciled_grams.grams.items()}
                if reconciled_grams.gcode_grams:
                    slice_summary["gcode_filament_grams"] = {str(k): v for k, v in reconciled_grams.gcode_grams.items()}
                warnings.extend(reconciled_grams.warnings)
            required_g = reconciled_grams.grams
            packed_printer, packed_nozzles = bambu_preflight.plate_nozzle_info(input_path, plate_index=resolved_plate)
            sliced_printer, sliced_nozzles = bambu_preflight.plate_nozzle_info(exported_3mf, plate_index=resolved_plate)
            if packed_printer and sliced_printer and packed_printer != sliced_printer:
                blockers.append(
                    f"Packed plate targets {packed_printer} but sliced archive targets {sliced_printer}."
                )
            for slot in sorted(set(required_g) & set(packed_nozzles) & set(sliced_nozzles)):
                if int(packed_nozzles[slot]) != int(sliced_nozzles[slot]):
                    blockers.append(
                        f"Filament {slot} was packed for nozzle {packed_nozzles[slot]} but sliced for nozzle {sliced_nozzles[slot]}."
                    )
            status = bambu_preflight.fetch_status(
                printer=sliced_printer or packed_printer,
                cli_override=bambu_cli,
                host_override=host,
                status_file=status_file,
            )
            runway_report = bambu_preflight.evaluate_runway(
                required_g,
                status,
                margin=runway_margin,
                printer=sliced_printer or packed_printer,
                filament_nozzles={**packed_nozzles, **sliced_nozzles},
            )
            if runway_report["verdict"] == "BLOCKED":
                blockers.extend(runway_report["blockers"])
            elif runway_report["verdict"] == "UNKNOWN_RUNWAY":
                warnings.extend(runway_report["warnings"])
            advisories.extend(runway_report.get("advisories") or [])
        except Exception as exc:
            blockers.append(f"AMS runway check failed: {exc}")

    payload_blockers, payload_warnings, payload_budget = evaluate_payload_budget(
        weight_g=slice_summary.get("weight_g"),
        object_count=slice_summary.get("object_count"),
        hardware_ids=hardware,
        max_weight_g=max_weight_g,
        allow_overweight=allow_overweight,
    )
    blockers.extend(payload_blockers)
    warnings.extend(payload_warnings)

    verdict = "PROCEED" if not blockers else "BLOCKED"
    report = {
        "schema_version": "1.0",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": verdict,
        "input_path": str(input_path.resolve()),
        "input_sha256": input_sha256,
        "color_profile": color_profile,
        "export_3mf_arg": export_rel,
        "exported_3mf_path": str(exported_3mf.resolve()) if exported_3mf.is_file() else None,
        "exported_3mf_sha256": sha256_file(exported_3mf) if exported_3mf.is_file() else None,
        "plate_preview_png": str(plate_preview.resolve()) if plate_preview else None,
        "cli_command": cli_command,
        "cli_returncode": cli_returncode,
        "slice_source": "mock" if mock_result_json is not None else "studio" if slice_started_at else "not_run",
        "cad_receipt": rcpt_info,
        "assembly_receipt": asm_info,
        "payload_budget": payload_budget,
        "slice_summary": slice_summary,
        "plate_objects": plate_objects,
        "waste_and_cost": waste_and_cost,
        "runway": runway_report,
        "blockers": blockers,
        "warnings": warnings,
        "advisories": advisories,
    }

    target_verdict = verdict_out or (output_dir / "slice-gate-verdict.json")
    target_verdict.parent.mkdir(parents=True, exist_ok=True)
    target_verdict.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    report["verdict_path"] = str(target_verdict.resolve())
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Bambu Studio CLI slice gate with CAD receipt and AMS runway enforcement.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_slice = sub.add_parser("slice", help="Run Bambu Studio CLI slice, verify zero warnings, receipt SHA-256, and runway.")
    p_slice.add_argument("--input", required=True, help="Path to packed .3mf file.")
    p_slice.add_argument("--outputdir", required=True, help="Output directory for slice artifacts and verdict JSON.")
    p_slice.add_argument("--export-name", default=None, help="Bare relative .gcode.3mf filename for --export-3mf.")
    p_slice.add_argument("--bambu-studio", default=None, help="Override path to BambuStudio CLI binary.")
    p_slice.add_argument("--cad-receipt", default=None, help="Path to cad-preview-receipt.json (auto-discovered beside input if omitted).")
    p_slice.add_argument("--skip-cad-receipt", action="store_true", help="Opt out of CAD receipt (allowed ONLY for single-color parts).")
    p_slice.add_argument("--allow-no-png-ci", action="store_true", help="Allow png_generated=false in CAD receipt for headless CI.")
    p_slice.add_argument("--check-runway", action="store_true", help="Cross-check required filament grams against live AMS status.")
    p_slice.add_argument("--status-file", default=None, help="Saved printer status JSON for AMS runway check.")
    p_slice.add_argument("--bambu-cli", default=None, help="Explicit path to bambu CLI binary.")
    p_slice.add_argument("--host", default=None, help="Optional LAN host override for live AMS runway check.")
    p_slice.add_argument("--runway-margin", type=float, default=bambu_preflight.DEFAULT_RUNWAY_MARGIN, help="Safety buffer fraction (default 0.15).")
    p_slice.add_argument("--mock-result-json", default=None, help="Pre-generated Bambu Studio result.json for offline CI/testing.")
    p_slice.add_argument("--verdict-out", default=None, help="Explicit output path for slice-gate-verdict.json.")
    p_slice.add_argument("--timeout", type=int, default=300, help="Subprocess timeout in seconds (default 300).")
    p_slice.add_argument("--plate", type=int, default=None, help="Explicit 1-based plate index (required for multi-plate archives).")
    p_slice.add_argument("--hardware", action="append", default=[], help="Hardware mechanism ID to enforce single-shell max_shell_weight_g (repeatable).")
    p_slice.add_argument("--max-weight-g", type=float, default=None, help="Explicit whole-plate maximum weight budget in grams.")
    p_slice.add_argument("--assembly-receipt", default=None, help="Path to assembly-check-receipt.json (auto-discovered beside input if present).")
    p_slice.add_argument("--allow-overweight", action="store_true", help="Downgrade payload weight budget failures to warnings.")

    args = parser.parse_args(argv)
    try:
        if args.command == "slice":
            report = run_slice_gate(
                input_path=Path(args.input),
                output_dir=Path(args.outputdir),
                export_name=args.export_name,
                bambu_studio_bin=Path(args.bambu_studio) if args.bambu_studio else None,
                cad_receipt=Path(args.cad_receipt) if args.cad_receipt else None,
                skip_cad_receipt=args.skip_cad_receipt,
                allow_no_png_ci=args.allow_no_png_ci,
                check_runway=args.check_runway,
                status_file=args.status_file,
                bambu_cli=args.bambu_cli,
                host=args.host,
                runway_margin=args.runway_margin,
                mock_result_json=Path(args.mock_result_json) if args.mock_result_json else None,
                verdict_out=Path(args.verdict_out) if args.verdict_out else None,
                timeout=args.timeout,
                plate_index=args.plate,
                hardware=args.hardware,
                max_weight_g=args.max_weight_g,
                assembly_receipt=Path(args.assembly_receipt) if args.assembly_receipt else None,
                allow_overweight=args.allow_overweight,
            )
            print(json.dumps(report, indent=2))
            return 0 if report["verdict"] == "PROCEED" else 2
    except Exception as exc:
        print(json.dumps({"verdict": "BLOCKED", "error": str(exc)}, indent=2))
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
