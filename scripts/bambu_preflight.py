#!/usr/bin/env python3
"""Deterministic preflight, environment doctor, and AMS filament runway checks for Bambu Lab printers."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bambu_printers  # noqa: E402


DEFAULT_BAMBU_CLI_CANDIDATES = (
    Path.home() / "printing-press" / "library" / "bambu" / "bambu",
    Path.home() / "printing-press" / "library" / "bambu" / "bambu-pp-cli",
)
DEFAULT_BAMBU_STUDIO_BIN = Path("/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")
ACTIVE_TRAY_STATES = frozenset({11, 27})  # 11=idle loaded RFID/ready, 27=currently active in extruder
DEFAULT_SPOOL_WEIGHT_G = 1000.0
# AMS unit `info` bitfield (hex string): bits 0-3 = unit type, bits 8-11 = extruder the unit feeds (0xE = none).
AMS_TYPE_NAMES = {1: "ams", 2: "ams_lite", 3: "ams_2_pro", 4: "ams_ht"}
AMS_HT_TYPE = 4
AMS_HT_FIRST_ID = 128  # single-slot AMS HT units are numbered from 128
AMS_UNBOUND_EXTRUDER = 0xE
AMS_HT_EXIST_BIT_BASE = 16
DEFAULT_RUNWAY_MARGIN = 0.15


def resolve_bambu_cli(override: Optional[str] = None) -> Optional[Path]:
    """Locate the bambu CLI from explicit override, env var, PATH, or default Printing Press path."""
    candidates: List[Path] = []
    if override:
        candidates.append(Path(override).expanduser())
    env_cli = os.environ.get("BAMBU_CLI_PATH", "").strip()
    if env_cli:
        candidates.append(Path(env_cli).expanduser())
    for name in ("bambu", "bambu-pp-cli"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    candidates.extend(DEFAULT_BAMBU_CLI_CANDIDATES)
    for path in candidates:
        if path.is_file() and os.access(str(path), os.X_OK):
            return path
    return None


def _run_bambu_status(cli_path: Path, host: Optional[str] = None, timeout: int = 20) -> Tuple[int, str, str]:
    env = os.environ.copy()
    if host:
        env["BAMBU_HOST"] = host
    proc = subprocess.run(
        [str(cli_path), "printer", "status", "--json"],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _normalize_hex_color(raw: Any) -> str:
    text = str(raw or "").strip().lstrip("#").upper()
    if len(text) == 8:
        text = text[:6]
    if len(text) == 6 and all(ch in "0123456789ABCDEF" for ch in text):
        return f"#{text}"
    return "#000000"


def _safe_int(value: Any, default: int = -1) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_hex_bitmask(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return int(text, 16)
    except ValueError:
        return None


def _clean_rfid_id(raw: Any) -> Optional[str]:
    """Return an uppercase RFID identifier, or None when absent or all-zeros."""
    text = str(raw or "").strip().upper()
    if not text or all(ch == "0" for ch in text):
        return None
    return text


def slot_label(slot: int) -> str:
    """Bambu Studio style label for a 1-based global AMS slot: 1 -> A1, 5 -> B1."""
    idx = max(int(slot), 1) - 1
    return f"{chr(ord('A') + idx // 4)}{idx % 4 + 1}"


def _decode_ams_unit(unit: Mapping[str, Any], position: int) -> Dict[str, Any]:
    """Decode one AMS unit's id, type, and the extruder it feeds from the raw printer report."""
    ams_id = _safe_int(unit.get("id"), position)
    info = _parse_hex_bitmask(unit.get("info"))
    type_code = (info & 0xF) if info is not None else 0
    if type_code not in AMS_TYPE_NAMES:
        type_code = AMS_HT_TYPE if ams_id >= AMS_HT_FIRST_ID else 0
    device_extruder: Optional[int] = None
    if info is not None:
        bound = (info >> 8) & 0xF
        device_extruder = None if bound == AMS_UNBOUND_EXTRUDER else bound
    return {
        "ams_id": ams_id,
        "type": AMS_TYPE_NAMES.get(type_code, "ams"),
        "is_ht": type_code == AMS_HT_TYPE,
        "device_extruder": device_extruder,
    }


def normalize_printer_status(raw: Dict[str, Any], printer: Optional[str] = None) -> Dict[str, Any]:
    """Normalize raw `bambu printer status --json` payload into a stable slot-indexed schema.

    Slots are numbered across every AMS unit (unit A = 1-4, unit B = 5-8, ...; single-slot AMS HT units
    follow the four-slot units). On multi-nozzle printers each slot also reports the nozzle its unit feeds.
    """
    ams_outer = raw.get("ams") or {}
    ams_mid = ams_outer.get("ams") if isinstance(ams_outer, dict) else {}
    ams_units = ams_mid.get("ams") if isinstance(ams_mid, dict) else []
    if not isinstance(ams_units, list):
        ams_units = []

    printer_raw = raw.get("printer") or {}
    profile = (
        bambu_printers.get_printer(printer)
        if printer
        else bambu_printers.printer_from_model(printer_raw.get("model"))
    )
    if profile is None and os.environ.get(bambu_printers.PRINTER_ENV_VAR, "").strip():
        profile = bambu_printers.resolve_printer()

    exist_mask = _parse_hex_bitmask(ams_mid.get("tray_exist_bits")) if isinstance(ams_mid, dict) else None
    bbl_mask = _parse_hex_bitmask(ams_mid.get("tray_is_bbl_bits")) if isinstance(ams_mid, dict) else None
    read_done_mask = _parse_hex_bitmask(ams_mid.get("tray_read_done_bits")) if isinstance(ams_mid, dict) else None

    decoded = [(_decode_ams_unit(u, pos), u) for pos, u in enumerate(ams_units) if isinstance(u, dict)]
    regular = sorted((d for d in decoded if not d[0]["is_ht"]), key=lambda d: d[0]["ams_id"])
    ht_units = sorted((d for d in decoded if d[0]["is_ht"]), key=lambda d: d[0]["ams_id"])
    ht_first_slot = 4 * (max((d[0]["ams_id"] for d in regular), default=-1) + 1) + 1

    slots: List[Dict[str, Any]] = []
    units: List[Dict[str, Any]] = []
    for unit_info, unit in regular + ht_units:
        ams_id = unit_info["ams_id"]
        is_ht = unit_info["is_ht"]
        nozzle = (
            bambu_printers.nozzle_for_device_id(profile, unit_info["device_extruder"])
            if profile is not None and unit_info["device_extruder"] is not None
            else None
        )
        if nozzle is None and profile is not None and not profile.is_multi_nozzle:
            nozzle = profile.nozzles[0]
        ht_index = ams_id - AMS_HT_FIRST_ID if is_ht else 0
        unit_label = f"HT-{chr(ord('A') + max(ht_index, 0))}" if is_ht else chr(ord("A") + max(ams_id, 0))
        unit_slots: List[int] = []
        for idx, tray in enumerate(unit.get("tray") or []):
            if not isinstance(tray, dict):
                continue
            tray_id = _safe_int(tray.get("id"), idx)
            if is_ht:
                slot_num = ht_first_slot + ht_index + tray_id
                bit_index = AMS_HT_EXIST_BIT_BASE + ht_index + tray_id
                label = unit_label
            else:
                slot_num = ams_id * 4 + tray_id + 1
                bit_index = ams_id * 4 + tray_id
                label = f"{unit_label}{tray_id + 1}"
            state = _safe_int(tray.get("state"), 0)
            tray_type = str(tray.get("tray_type") or "").strip()
            remain_pct = _safe_int(tray.get("remain"), -1)
            weight_g = _safe_float(tray.get("tray_weight"), DEFAULT_SPOOL_WEIGHT_G)
            if weight_g <= 0:
                weight_g = DEFAULT_SPOOL_WEIGHT_G
            remain_unknown = remain_pct < 0
            remain_grams: Optional[float] = (
                None if remain_unknown else round(weight_g * float(remain_pct) / 100.0, 1)
            )
            bit = 1 << bit_index if tray_id >= 0 else 0
            present = bool(exist_mask & bit) if exist_mask is not None else (state in ACTIVE_TRAY_STATES or bool(tray_type))
            rfid_tag_uid = _clean_rfid_id(tray.get("tag_uid"))
            rfid_uuid = _clean_rfid_id(tray.get("tray_uuid"))
            tray_id_name = str(tray.get("tray_id_name") or "").strip() or None
            has_rfid_fields = ("tag_uid" in tray) or ("tray_uuid" in tray) or ("tray_id_name" in tray)
            if has_rfid_fields:
                # Bambu sets tray_is_bbl_bits even on manually configured Bambu profiles (GFA00)
                # whose RFID tag failed to read (all-zero tag_uid & tray_uuid, remain=-1).
                rfid_verified = bool(present and tray_type and (rfid_tag_uid or rfid_uuid or tray_id_name))
            else:
                rfid_verified = bool(bbl_mask & bit) if bbl_mask is not None else (not remain_unknown and bool(tray_type))
            rfid_read_done = bool(read_done_mask & bit) if read_done_mask is not None else None
            needs_manual_assignment = bool(present and (not tray_type or state not in ACTIVE_TRAY_STATES))
            if not present:
                slot_assignment_source = "empty"
            elif needs_manual_assignment:
                slot_assignment_source = "unassigned"
            elif rfid_verified:
                slot_assignment_source = "rfid"
            else:
                slot_assignment_source = "manual"
            unit_slots.append(slot_num)
            slots.append(
                {
                    "slot": slot_num,
                    "label": label,
                    "ams_id": ams_id,
                    "tray_id": tray_id,
                    "nozzle": nozzle.label if nozzle else None,
                    "extruder": nozzle.extruder if nozzle else None,
                    "hex": _normalize_hex_color(tray.get("tray_color")),
                    "type": tray_type,
                    "sub_brand": str(tray.get("tray_sub_brands") or "").strip(),
                    "state": state,
                    "present": present,
                    "rfid_verified": rfid_verified,
                    "rfid_read_done": rfid_read_done,
                    "rfid_tag_uid": rfid_tag_uid,
                    "rfid_uuid": rfid_uuid,
                    "tray_id_name": tray_id_name,
                    "slot_assignment_source": slot_assignment_source,
                    "needs_manual_assignment": needs_manual_assignment,
                    "remain_pct": remain_pct,
                    "tray_weight_g": round(weight_g, 1),
                    "remain_grams": remain_grams,
                    "remain_unknown": remain_unknown,
                }
            )
        units.append(
            {
                "ams_id": ams_id,
                "label": unit_label,
                "type": unit_info["type"],
                "slot_count": 1 if is_ht else 4,
                "slots": unit_slots,
                "nozzle": nozzle.label if nozzle else None,
                "extruder": nozzle.extruder if nozzle else None,
            }
        )

    job = raw.get("job") or {}
    temps = raw.get("temperatures") or {}
    return {
        "state": str(raw.get("state") or "UNKNOWN"),
        "print_error": _safe_int(raw.get("print_error"), 0),
        "printer": {
            "name": str(printer_raw.get("name") or ""),
            "model": str(printer_raw.get("model") or ""),
            "profile": profile.key if profile else None,
            "host_configured": bool(printer_raw.get("host")),
        },
        "job": {
            "name": str(job.get("name") or ""),
            "percent": _safe_int(job.get("percent"), 0),
            "current_layer": _safe_int(job.get("current_layer"), 0),
            "total_layers": _safe_int(job.get("total_layers"), 0),
            "remaining_minutes": _safe_int(job.get("remaining_minutes"), 0),
        },
        "temperatures": {
            "bed": _safe_float(temps.get("bed_temper"), 0.0),
            "bed_target": _safe_float(temps.get("bed_target_temper"), 0.0),
            "nozzle": _safe_float(temps.get("nozzle_temper"), 0.0),
            "nozzle_target": _safe_float(temps.get("nozzle_target_temper"), 0.0),
        },
        "ams_units": units,
        "ams_slots": slots,
    }


def fetch_status(
    cli_override: Optional[str] = None,
    host_override: Optional[str] = None,
    status_file: Optional[str] = None,
    ssdp_retry_delay: float = 1.0,
    printer: Optional[str] = None,
) -> Dict[str, Any]:
    """Load live status from the bambu CLI (with SSDP retry and BAMBU_HOST fallback) or from a JSON fixture."""
    if status_file:
        payload = json.loads(Path(status_file).read_text(encoding="utf-8"))
        if "ams_slots" in payload:
            return payload
        return normalize_printer_status(payload, printer=printer)

    cli_path = resolve_bambu_cli(cli_override)
    if cli_path is None:
        raise FileNotFoundError(
            "bambu CLI not found. Set BAMBU_CLI_PATH, add bambu to PATH, or install ~/printing-press/library/bambu/bambu."
        )

    fallback_host = (host_override or os.environ.get("BAMBU_HOST", "")).strip() or None
    rc, out, err = _run_bambu_status(cli_path, host=host_override)
    if rc != 0 and fallback_host and not host_override:
        rc, out, err = _run_bambu_status(cli_path, host=fallback_host)
    if rc != 0:
        # LAN SSDP discovery occasionally misses a single broadcast packet; retry once before failing.
        if ssdp_retry_delay > 0:
            time.sleep(ssdp_retry_delay)
        rc, out, err = _run_bambu_status(cli_path, host=host_override or fallback_host)
    if rc != 0:
        detail = (err or out or f"exit code {rc}").strip()
        raise RuntimeError(f"bambu printer status failed: {detail}")

    raw = json.loads(out)
    return normalize_printer_status(raw, printer=printer)


def extract_required_grams(sliced_path: Path) -> Dict[int, float]:
    """Extract per-slot required grams from Bambu Studio CLI result.json or sliced .gcode.3mf."""
    if not sliced_path.is_file():
        raise FileNotFoundError(f"Sliced artifact not found: {sliced_path}")

    if sliced_path.suffix.lower() == ".json":
        data = json.loads(sliced_path.read_text(encoding="utf-8"))
        plates = data.get("sliced_plates") or []
        if not plates:
            raise ValueError(f"No sliced_plates entries found in {sliced_path}")
        filaments = plates[0].get("filaments") or []
        usage: Dict[int, float] = {}
        for item in filaments:
            slot = _safe_int(item.get("id"), 0)
            grams = _safe_float(item.get("total_used_g"), 0.0)
            if slot > 0 and grams > 0:
                usage[slot] = round(usage.get(slot, 0.0) + grams, 2)
        if not usage:
            raise ValueError(f"No filament gram totals found in {sliced_path}")
        return usage

    if sliced_path.suffix.lower() == ".3mf":
        with zipfile.ZipFile(sliced_path, "r") as zf:
            names = set(zf.namelist())
            if "Metadata/slice_info.config" not in names:
                raise ValueError(
                    f"{sliced_path.name} is an unsliced .3mf (missing Metadata/slice_info.config). "
                    "Pass Bambu Studio CLI result.json or a sliced .gcode.3mf."
                )
            xml_text = zf.read("Metadata/slice_info.config").decode("utf-8")
        root = ET.fromstring(xml_text)
        usage = {}
        for elem in root.iter("filament"):
            slot = _safe_int(elem.attrib.get("id"), 0)
            grams = _safe_float(elem.attrib.get("used_g"), 0.0)
            if slot > 0 and grams > 0:
                usage[slot] = round(usage.get(slot, 0.0) + grams, 2)
        if not usage:
            raise ValueError(f"Metadata/slice_info.config in {sliced_path.name} has no filament gram totals")
        return usage

    raise ValueError(f"Unsupported runway input {sliced_path.name}; expected result.json or sliced .gcode.3mf")


def extract_filament_nozzles(archive_path: Path) -> Dict[int, int]:
    return plate_nozzle_info(archive_path)[1]


def plate_nozzle_info(archive_path: Path) -> Tuple[Optional[str], Dict[int, int]]:
    """Read printer key and {filament slot: extruder id} from a packed or sliced .3mf for a multi-nozzle printer.

    Returns an empty map for single-nozzle printers, unknown printers, and anything that is not a .3mf.
    A sliced archive reports the nozzles Bambu Studio actually used; a packed one only when pinned (Manual).
    """
    if archive_path.suffix.lower() != ".3mf" or not archive_path.is_file():
        return None, {}
    with zipfile.ZipFile(archive_path, "r") as zf:
        names = set(zf.namelist())
        profile: Optional[bambu_printers.PrinterProfile] = None
        if "Metadata/project_settings.config" in names:
            try:
                profile = bambu_printers.printer_from_project(json.loads(zf.read("Metadata/project_settings.config")))
            except (ValueError, UnicodeDecodeError):
                profile = None
        raw_map = ""
        for member, needs_manual in (("Metadata/slice_info.config", False), ("Metadata/model_settings.config", True)):
            if member not in names:
                continue
            try:
                root = ET.fromstring(zf.read(member))
            except ET.ParseError:
                continue
            plate = root.find("plate")
            if plate is None:
                continue
            meta = {m.attrib.get("key"): m.attrib.get("value", "") for m in plate.findall("metadata")}
            if profile is None:
                profile = bambu_printers.printer_from_model(meta.get("printer_model_id"))
            if needs_manual and meta.get("filament_map_mode") != bambu_printers.FILAMENT_MAP_MODE_MANUAL:
                continue
            if meta.get("filament_maps"):
                raw_map = meta["filament_maps"]
                break
    if profile is None or not profile.is_multi_nozzle or not raw_map:
        return profile.key if profile else None, {}
    valid = {n.extruder for n in profile.nozzles}
    result: Dict[int, int] = {}
    for idx, item in enumerate(raw_map.split()):
        extruder = _safe_int(item, 0)
        if extruder in valid:
            result[idx + 1] = extruder
    return profile.key, result


def evaluate_runway(
    required_grams: Dict[int, float],
    status: Dict[str, Any],
    margin: float = DEFAULT_RUNWAY_MARGIN,
    filament_nozzles: Optional[Mapping[int, int]] = None,
    printer: Optional[str] = None,
) -> Dict[str, Any]:
    """Compare required per-slot filament grams (and, on multi-nozzle printers, nozzles) against live AMS status."""
    slot_map = {int(s["slot"]): s for s in status.get("ams_slots") or []}
    checks: List[Dict[str, Any]] = []
    blockers: List[str] = []
    warnings: List[str] = []

    device = status.get("printer") or {}
    profile = bambu_printers.printer_from_model(printer or device.get("profile") or device.get("model"))
    if profile and profile.is_multi_nozzle:
        missing = sorted(set(required_grams) - set(filament_nozzles or {}))
        if missing:
            blockers.append(
                f"Cannot verify {profile.name} nozzle assignments for filament slots {missing}. "
                "Use a sliced .gcode.3mf with a complete filament map instead of result.json alone."
            )

    for slot in sorted(required_grams):
        needed = round(float(required_grams[slot]), 2)
        buffered = round(needed * (1.0 + margin), 2)
        info = slot_map.get(slot)
        name = str((info or {}).get("label") or slot_label(slot))
        if not info:
            msg = f"Slot {name} required ({needed}g) is missing from live AMS."
            blockers.append(msg)
            checks.append({"slot": slot, "required_g": needed, "buffered_g": buffered, "status": "BLOCKED", "reason": msg})
            continue

        sliced_extruder = (filament_nozzles or {}).get(slot)
        live_extruder = info.get("extruder")
        if sliced_extruder is not None and live_extruder is None:
            msg = f"Cannot verify nozzle {sliced_extruder} for filament {slot}: slot {name} has no known nozzle."
            blockers.append(msg)
            checks.append({"slot": slot, "required_g": needed, "buffered_g": buffered, "status": "BLOCKED", "reason": msg})
            continue
        if sliced_extruder is not None and int(sliced_extruder) != int(live_extruder):
            msg = (
                f"Filament {slot} was sliced for nozzle {sliced_extruder} but slot {name} feeds the "
                f"{info.get('nozzle')} nozzle ({live_extruder}); repack with --ams-status (or fix --filament-nozzles) "
                "so the slice matches where the spool is loaded."
            )
            blockers.append(msg)
            checks.append({"slot": slot, "required_g": needed, "buffered_g": buffered, "status": "BLOCKED", "reason": msg})
            continue

        state = int(info.get("state", 0))
        if info.get("needs_manual_assignment"):
            msg = (
                f"Slot {name} has a spool physically seated (state={state}) without RFID/material assignment; "
                "assign filament type and color in Bambu Studio Device tab before sending so slots are not mis-mapped."
            )
            blockers.append(msg)
            checks.append({"slot": slot, "required_g": needed, "buffered_g": buffered, "status": "BLOCKED", "reason": msg})
            continue

        if state not in ACTIVE_TRAY_STATES:
            msg = f"Slot {name} state={state} is not loaded/ready (expected 11 or 27)."
            blockers.append(msg)
            checks.append({"slot": slot, "required_g": needed, "buffered_g": buffered, "status": "BLOCKED", "reason": msg})
            continue

        if info.get("remain_unknown") or info.get("remain_grams") is None:
            msg = f"Slot {name} reports remain=-1 (non-RFID or unmeasured spool); verify physically >= {buffered}g."
            warnings.append(msg)
            checks.append({"slot": slot, "required_g": needed, "buffered_g": buffered, "status": "UNKNOWN_RUNWAY", "reason": msg})
            continue

        avail = float(info["remain_grams"])
        if avail < buffered:
            deficit = round(buffered - avail, 1)
            msg = f"Slot {name} short by {deficit}g (have {avail}g, need {buffered}g incl. {int(margin*100)}% buffer)."
            blockers.append(msg)
            checks.append(
                {
                    "slot": slot,
                    "required_g": needed,
                    "buffered_g": buffered,
                    "available_g": avail,
                    "status": "BLOCKED",
                    "reason": msg,
                }
            )
            continue

        checks.append(
            {
                "slot": slot,
                "required_g": needed,
                "buffered_g": buffered,
                "available_g": avail,
                "status": "OK",
            }
        )

    verdict = "BLOCKED" if blockers else ("UNKNOWN_RUNWAY" if warnings else "PROCEED")
    return {
        "verdict": verdict,
        "margin": margin,
        "checks": checks,
        "blockers": blockers,
        "warnings": warnings,
    }


def run_doctor(cli_override: Optional[str] = None, studio_override: Optional[str] = None) -> Dict[str, Any]:
    """Check required core binaries and optional 3D Python libraries without failing on optional gaps."""
    cli_path = resolve_bambu_cli(cli_override)
    studio_path = Path(studio_override).expanduser() if studio_override else DEFAULT_BAMBU_STUDIO_BIN
    cua_bin = shutil.which("cua-driver")

    core = {
        "bambu_cli": {"status": "ok" if cli_path else "missing", "path": str(cli_path) if cli_path else None},
        "bambu_studio": {
            "status": "ok" if (studio_path.is_file() and os.access(str(studio_path), os.X_OK)) else "missing",
            "path": str(studio_path) if studio_path.is_file() else None,
        },
        "cua_driver": {"status": "ok" if cua_bin else "missing", "path": cua_bin},
    }
    optional_libs = {}
    for mod in ("numpy", "PIL", "scipy", "trimesh", "manifold3d"):
        present = importlib.util.find_spec(mod) is not None
        optional_libs[mod] = "ok" if present else "optional_missing"

    ffmpeg_bin = shutil.which("ffmpeg")
    optional_media = {
        "ffmpeg": {"status": "ok" if ffmpeg_bin else "optional_missing", "path": ffmpeg_bin},
    }

    missing_core = [k for k, v in core.items() if v["status"] != "ok"]
    return {
        "verdict": "OK" if not missing_core else "MISSING_CORE",
        "missing_core": missing_core,
        "core": core,
        "optional_3d_libs": optional_libs,
        "optional_media_tools": optional_media,
        "python_version": sys.version.split()[0],
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Bambu printer preflight, doctor, and AMS runway checks.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Fetch normalized live printer and AMS slot status JSON.")
    p_status.add_argument("--bambu-cli", default=None, help="Explicit path to bambu CLI binary.")
    p_status.add_argument("--host", default=None, help="Optional LAN host override (passed via BAMBU_HOST).")
    p_status.add_argument("--status-file", default=None, help="Read printer status JSON from a local file instead of live CLI.")
    p_status.add_argument("--printer", default=None, choices=sorted(bambu_printers.PRINTERS), help="Printer profile (default: detected from the printer's reported model).")

    p_doc = sub.add_parser("doctor", help="Check bambu CLI, Bambu Studio, cua-driver, and optional 3D Python libs.")
    p_doc.add_argument("--bambu-cli", default=None, help="Explicit path to bambu CLI binary.")
    p_doc.add_argument("--bambu-studio", default=None, help="Explicit path to BambuStudio CLI binary.")

    p_run = sub.add_parser("runway", help="Check sliced filament grams against live AMS remaining runway.")
    p_run.add_argument("--sliced", required=True, help="Path to Bambu Studio CLI result.json or sliced .gcode.3mf.")
    p_run.add_argument("--bambu-cli", default=None, help="Explicit path to bambu CLI binary.")
    p_run.add_argument("--host", default=None, help="Optional LAN host override.")
    p_run.add_argument("--status-file", default=None, help="Optional saved status JSON instead of querying live printer.")
    p_run.add_argument("--margin", type=float, default=DEFAULT_RUNWAY_MARGIN, help="Safety buffer fraction (default 0.15).")
    p_run.add_argument("--printer", default=None, choices=sorted(bambu_printers.PRINTERS), help="Printer profile (default: detected from the printer's reported model).")

    args = parser.parse_args(argv)

    try:
        if args.command == "doctor":
            result = run_doctor(cli_override=args.bambu_cli, studio_override=args.bambu_studio)
            print(json.dumps(result, indent=2))
            return 0 if result["verdict"] == "OK" else 1

        if args.command == "status":
            result = fetch_status(
                cli_override=args.bambu_cli, host_override=args.host, status_file=args.status_file, printer=args.printer
            )
            print(json.dumps(result, indent=2))
            return 0

        if args.command == "runway":
            required = extract_required_grams(Path(args.sliced))
            printer, nozzles = plate_nozzle_info(Path(args.sliced))
            status = fetch_status(
                cli_override=args.bambu_cli, host_override=args.host, status_file=args.status_file, printer=args.printer or printer
            )
            result = evaluate_runway(
                required, status, margin=args.margin, filament_nozzles=nozzles, printer=args.printer or printer
            )
            print(json.dumps(result, indent=2))
            return 0 if result["verdict"] in ("PROCEED", "UNKNOWN_RUNWAY") else 2
    except Exception as exc:
        print(json.dumps({"verdict": "BLOCKED", "error": str(exc)}, indent=2))
        return 2

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
