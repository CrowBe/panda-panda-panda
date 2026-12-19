#!/usr/bin/env python3
"""Deterministic preflight, environment doctor, and AMS filament runway checks for Bambu Lab printers."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple, Union

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bambu_hms  # noqa: E402
import bambu_printers  # noqa: E402


DEFAULT_BAMBU_CLI_CANDIDATES = (
    Path.home() / "printing-press" / "library" / "bambu" / "bambu",
    Path.home() / "printing-press" / "library" / "bambu" / "bambu-pp-cli",
)
DEFAULT_BAMBU_STUDIO_BIN = Path("/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")
ACTIVE_TRAY_STATES = frozenset({11, 27})  # 11=idle loaded RFID/ready, 27=currently active in extruder
DROPOUT_TRAY_STATES = frozenset({9, 25})  # 9/25=AMS roller/RFID dropout states


def _has_valid_tray_color(raw: Any) -> bool:
    """Return True when raw tray_color or normalized hex is a valid, non-transparent color."""
    text = str(raw or "").strip().lstrip("#").upper()
    if len(text) == 8:
        # Alpha 00 (for example "00000000") marks an unassigned/empty color in Bambu telemetry.
        if text[6:] == "00":
            return False
        text = text[:6]
    return len(text) == 6 and all(ch in "0123456789ABCDEF" for ch in text)


def _tray_ready(
    state: int,
    tray_type: str,
    present: Optional[bool],
    ams_type: Optional[str],
    has_color: bool = True,
) -> bool:
    """A tray is ready when present (or omitted in legacy status) and either in an active state,
    or (AMS lite only) seated with an assigned material and valid color outside dropout states.

    A1s with an AMS lite were observed reporting state=3 (or no state at all) for seated non-RFID spools that had
    been assigned a material, so state alone cannot tell an assigned spool from an unassigned one there. Bambu Studio
    likewise treats a tray as ready once it has a color and a material type, without consulting `state`
    (DevAmsTray::is_tray_info_ready). The fallback is limited to AMS lite units and external spools (which report no
    tray state at all), excludes dropout states (9/25), and requires both presence and valid color so emptied or
    unassigned trays never pass.
    """
    if present is False:
        return False
    if ams_type == EXTERNAL_SPOOL_TYPE:
        return bool(present and tray_type and has_color and state not in DROPOUT_TRAY_STATES)
    if state in ACTIVE_TRAY_STATES:
        return True
    if state in DROPOUT_TRAY_STATES:
        return False
    return ams_type == "ams_lite" and bool(present and tray_type and has_color)


# External spools (Bambu Studio DevDefs.h): the printer reports them in `vir_slot` (dual nozzle) or `vt_tray`
# (single nozzle). Id 255 (VIRTUAL_TRAY_MAIN_ID) feeds device extruder 0, the right nozzle on the H2 family;
# 254 (VIRTUAL_TRAY_DEPUTY_ID) feeds device extruder 1, the left nozzle. Bambu Studio labels them Ext-R / Ext-L.
EXTERNAL_SPOOL_TYPE = "external"
EXTERNAL_SPOOL_IDS = {254: 1, 255: 0}  # vir_slot id -> device extruder


def _external_spools(raw: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """External spool reports from `printer status` (under `ams`) or a raw MQTT report, ordered left, right."""
    ams_outer = raw.get("ams") if isinstance(raw.get("ams"), dict) else {}
    ams_mid = ams_outer.get("ams") if isinstance(ams_outer.get("ams"), dict) else {}
    found: Dict[int, Dict[str, Any]] = {}
    sources: Tuple[Mapping[str, Any], ...] = (ams_outer, ams_mid, raw)
    for source in sources:
        vir = source.get("vir_slot")
        if isinstance(vir, list):
            for entry in vir:
                if isinstance(entry, dict):
                    vid = _safe_int(entry.get("id"), -1)
                    if vid in EXTERNAL_SPOOL_IDS:
                        found.setdefault(vid, entry | {"_vir_id": vid, "_source": "vir_slot"})
    if not found:
        for source in sources:
            vt = source.get("vt_tray")
            if isinstance(vt, dict):
                # Single-nozzle printers report one external spool; Bambu Studio files it as the main (255) spool.
                found.setdefault(255, vt | {"_vir_id": 255, "_source": "vt_tray"})
                break
    return [found[vid] for vid in sorted(found)]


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
    ams_outer = raw.get("ams") if isinstance(raw.get("ams"), dict) else {}
    # Support both `bambu-pp-cli` nested shape (ams.ams.ams) and raw MQTT shape (ams.ams list directly).
    if isinstance(ams_outer.get("ams"), dict):
        ams_mid: Mapping[str, Any] = ams_outer["ams"]
        ams_units = ams_mid.get("ams") if isinstance(ams_mid.get("ams"), list) else []
    elif isinstance(ams_outer.get("ams"), list):
        ams_mid = ams_outer
        ams_units = ams_outer["ams"]
    else:
        ams_mid = {}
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
            has_color = _has_valid_tray_color(tray.get("tray_color"))
            remain_pct = _safe_int(tray.get("remain"), -1)
            raw_weight_val = tray.get("tray_weight")
            has_raw_weight = "tray_weight" in tray and raw_weight_val not in (None, "")
            weight_g = _safe_float(raw_weight_val, DEFAULT_SPOOL_WEIGHT_G)
            weight_unknown = has_raw_weight and weight_g <= 0
            if weight_g <= 0:
                weight_g = DEFAULT_SPOOL_WEIGHT_G
            # A reported spool weight of 0 means no remaining grams can be derived (Bambu Studio's
            # get_filament_remain_weight returns nothing for it); an A1 sends remain=100 with it for every
            # hand-assigned spool, which the 1000 g default would otherwise turn into a full spool.
            remain_unknown = remain_pct < 0 or weight_unknown
            remain_grams: Optional[float] = (
                None if remain_unknown else round(weight_g * float(remain_pct) / 100.0, 1)
            )
            bit = 1 << bit_index if tray_id >= 0 else 0
            present = bool(exist_mask & bit) if exist_mask is not None else (state in ACTIVE_TRAY_STATES or bool(tray_type))
            raw_tag_supplied = "tag_uid" in tray and tray.get("tag_uid") is not None
            rfid_tag_uid = _clean_rfid_id(tray.get("tag_uid"))
            rfid_uuid = _clean_rfid_id(tray.get("tray_uuid"))
            tray_id_name = str(tray.get("tray_id_name") or "").strip() or None
            if raw_tag_supplied:
                # Bambu Studio (DevFilaSystem::IsBBL_Filament) treats tag_uid as authoritative:
                # an explicitly supplied empty/all-zero tag_uid means no RFID tag was read, even when
                # tray_is_bbl_bits or stale tray_uuid/tray_id_name remain.
                if not rfid_tag_uid:
                    rfid_uuid = None
                    tray_id_name = None
                rfid_verified = bool(present and tray_type and rfid_tag_uid)
            elif ("tray_uuid" in tray) or ("tray_id_name" in tray):
                rfid_verified = bool(present and tray_type and (rfid_uuid or tray_id_name))
            elif unit_info["type"] == "ams_lite":
                # AMS lite sets tray_is_bbl_bits even for hand-assigned generic spools.
                rfid_verified = False
            else:
                rfid_verified = bool(bbl_mask & bit) if bbl_mask is not None else (not remain_unknown and bool(tray_type))
            rfid_read_done = bool(read_done_mask & bit) if read_done_mask is not None else None
            ready = _tray_ready(state, tray_type, present, unit_info["type"], has_color=has_color)
            needs_manual_assignment = bool(present and (not tray_type or not ready))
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
                    "ams_type": unit_info["type"],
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
        # Optional per-AMS humidity & temperature telemetry (never conflate missing sensors with dry/OK).
        raw_hum_idx = unit.get("humidity")
        hum_idx: Optional[int] = None
        if raw_hum_idx not in (None, ""):
            parsed_idx = _safe_int(raw_hum_idx, -1)
            if parsed_idx > 0:
                hum_idx = parsed_idx
        raw_hum_pct = unit.get("humidity_raw")
        hum_pct: Optional[float] = None
        if raw_hum_pct not in (None, ""):
            try:
                v_pct = float(raw_hum_pct)
                if math.isfinite(v_pct) and 0.0 <= v_pct <= 100.0:
                    hum_pct = round(v_pct, 1)
            except (TypeError, ValueError):
                hum_pct = None
        raw_temp = unit.get("temp")
        unit_temp_c: Optional[float] = None
        if raw_temp not in (None, ""):
            try:
                v_temp = float(raw_temp)
                if math.isfinite(v_temp):
                    unit_temp_c = round(v_temp, 1)
            except (TypeError, ValueError):
                unit_temp_c = None
        unit_materials = [
            s["type"] for s in slots if s["slot"] in unit_slots and s.get("present") and s.get("type")
        ]
        hum_eval = bambu_hms.evaluate_unit_humidity(unit_info["type"], hum_idx, hum_pct, unit_materials)
        units.append(
            {
                "ams_id": ams_id,
                "label": unit_label,
                "type": unit_info["type"],
                "slot_count": 1 if is_ht else 4,
                "slots": unit_slots,
                "nozzle": nozzle.label if nozzle else None,
                "extruder": nozzle.extruder if nozzle else None,
                "humidity_index": hum_idx,
                "humidity_pct": hum_pct,
                "temp_c": unit_temp_c,
                "humidity_status": hum_eval["humidity_status"],
                "humidity_advisories": hum_eval["advisories"],
            }
        )

    # External spools take the slot numbers after every AMS and AMS HT slot, left (Ext-L) before right (Ext-R).
    next_slot = max([s["slot"] for s in slots] + [ht_first_slot - 1 + len(ht_units)]) + 1
    for spool in _external_spools(raw):
        vid = spool["_vir_id"]
        is_dual_ext = (profile is not None and profile.is_multi_nozzle) or spool.get("_source") == "vir_slot"
        nozzle = None
        if profile is not None:
            nozzle = (
                bambu_printers.nozzle_for_device_id(profile, EXTERNAL_SPOOL_IDS[vid])
                if profile.is_multi_nozzle
                else profile.nozzles[0]
            )
        label = ("Ext-L" if vid == 254 else "Ext-R") if is_dual_ext else "Ext"
        tray_type = str(spool.get("tray_type") or "").strip()
        has_color = _has_valid_tray_color(spool.get("tray_color"))
        present = bool(tray_type)
        state = _safe_int(spool.get("state"), 0)
        remain_pct = _safe_int(spool.get("remain"), -1)
        raw_weight_val = spool.get("tray_weight")
        has_raw_weight = "tray_weight" in spool and raw_weight_val not in (None, "")
        weight_g = _safe_float(raw_weight_val, DEFAULT_SPOOL_WEIGHT_G)
        # External holders do not weigh spools automatically; missing or <= 0 tray_weight leaves remaining grams unknown.
        weight_unknown = (not has_raw_weight) or (weight_g <= 0)
        if weight_g <= 0:
            weight_g = DEFAULT_SPOOL_WEIGHT_G
        remain_unknown = remain_pct < 0 or weight_unknown
        rfid_tag_uid = _clean_rfid_id(spool.get("tag_uid"))
        ready = _tray_ready(state, tray_type, present, EXTERNAL_SPOOL_TYPE, has_color=has_color)
        needs_manual_assignment = bool(present and not ready)
        rfid_verified = bool(present and ready and rfid_tag_uid)
        if not present:
            slot_assignment_source = "empty"
        elif needs_manual_assignment:
            slot_assignment_source = "unassigned"
        elif rfid_verified:
            slot_assignment_source = "rfid"
        else:
            slot_assignment_source = "manual"
        slots.append(
            {
                "slot": next_slot,
                "label": label,
                "ams_id": vid,
                "tray_id": 0,
                "ams_type": EXTERNAL_SPOOL_TYPE,
                "nozzle": nozzle.label if nozzle else None,
                "extruder": nozzle.extruder if nozzle else None,
                "hex": _normalize_hex_color(spool.get("tray_color")) if has_color else "",
                "type": tray_type,
                "sub_brand": str(spool.get("tray_sub_brands") or "").strip(),
                "state": state,
                "present": present,
                "rfid_verified": rfid_verified,
                "rfid_read_done": None,
                "rfid_tag_uid": rfid_tag_uid,
                "rfid_uuid": None,
                "tray_id_name": None,
                "slot_assignment_source": slot_assignment_source,
                "needs_manual_assignment": needs_manual_assignment,
                "remain_pct": remain_pct,
                "tray_weight_g": round(weight_g, 1),
                "remain_grams": None if remain_unknown else round(weight_g * float(remain_pct) / 100.0, 1),
                "remain_unknown": remain_unknown,
            }
        )
        next_slot += 1

    job = raw.get("job") or {}
    temps = raw.get("temperatures") or {}
    err_info = bambu_hms.decode_status_errors(raw)
    pe_int = _safe_int(raw.get("print_error"), 0)
    if pe_int == 0 and err_info["print_error_decoded"] and err_info["print_error_decoded"].get("raw_hex"):
        try:
            pe_int = int(err_info["print_error_decoded"]["raw_hex"], 16)
        except ValueError:
            pe_int = 0
    return {
        "state": str(raw.get("state") or "UNKNOWN"),
        "print_error": pe_int,
        "print_error_decoded": err_info["print_error_decoded"],
        "hms_telemetry_present": err_info["hms_telemetry_present"],
        "hms_alerts": err_info["hms_alerts"],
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


DEFAULT_FILAMENT_DENSITY_G_CM3 = 1.26
DEFAULT_FILAMENT_DIAMETER_MM = 1.75
GCODE_RECONCILE_MIN_DELTA_G = 1.0
GCODE_RECONCILE_MIN_REL_DIFF = 0.25
GCODE_PLAUSIBILITY_MIN_RATIO = 0.75
GCODE_PLAUSIBILITY_MAX_RATIO = 1.25
GCODE_UNLOAD_SENTINELS = frozenset({255, 65535, 65279})

_RE_VT_MARKER = re.compile(r"^\s*;\s*VT(\d+)\b", re.IGNORECASE)
_RE_DENSITY_HEADER = re.compile(r"^\s*;\s*filament_density\s*[:=]\s*(.+)$", re.IGNORECASE)
_RE_DIAMETER_HEADER = re.compile(r"^\s*;\s*filament_diameter\s*[:=]\s*(.+)$", re.IGNORECASE)
_RE_M620_CMD = re.compile(r"^M620(?:\s+|$)(.*)$", re.IGNORECASE)
_RE_M620_SLOT = re.compile(r"\bS(\d+)([A-Z]?)\b", re.IGNORECASE)
_RE_TOOL_CMD = re.compile(r"^T(\d+)(?:\s|$)", re.IGNORECASE)
_RE_M82_CMD = re.compile(r"^M82(?:\s|$)", re.IGNORECASE)
_RE_M83_CMD = re.compile(r"^M83(?:\s|$)", re.IGNORECASE)
_RE_G92_CMD = re.compile(r"^G92(?:\s+|$)(.*)$", re.IGNORECASE)
_RE_EXT_MOVE_CMD = re.compile(r"^G0?[0-35](?:\s+|$)(.*)$", re.IGNORECASE)
_RE_E_PARAM = re.compile(r"(?:^|\s)E([+-]?(?:\d+\.?\d*|\.\d+))(?=\s|$)", re.IGNORECASE)
_RE_FLOAT_TOKEN = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)")


@dataclass
class GcodeParseResult:
    """Structured output from parsing Bambu Studio G-code filament extrusion."""

    grams_by_slot: Dict[int, float] = field(default_factory=dict)
    observed_slots: List[int] = field(default_factory=list)
    complete: bool = True
    total_grams: float = 0.0
    unattributed_startup_grams: float = 0.0
    unsupported_reason: Optional[str] = None
    warnings: List[str] = field(default_factory=list)


@dataclass
class ReconciledSlotGrams:
    """Per-slot filament grams with provenance after comparing slice metadata against G-code."""

    grams: Dict[int, float]
    metadata_grams: Dict[int, float]
    gcode_grams: Dict[int, float]
    source: str
    plate_index: int = 1
    warnings: List[str] = field(default_factory=list)
    discrepancies: List[Dict[str, Any]] = field(default_factory=list)
    gcode_complete: Optional[bool] = None


def _parse_header_floats(raw: str) -> List[float]:
    vals: List[float] = []
    for tok in _RE_FLOAT_TOKEN.findall(raw):
        try:
            v = float(tok)
            if math.isfinite(v) and v > 0.0:
                vals.append(v)
        except ValueError:
            pass
    return vals


def _mm_to_grams(length_mm: float, diameter_mm: float, density_g_cm3: float) -> float:
    area_mm2 = math.pi * ((diameter_mm * 0.5) ** 2)
    volume_cm3 = (area_mm2 * length_mm) / 1000.0
    return volume_cm3 * density_g_cm3


def parse_gcode_filament_grams(gcode_source: Union[str, Iterable[str]]) -> GcodeParseResult:
    """Parse per-slot net extruded filament grams from Bambu Studio G-code.

    Tracks M82 (absolute, Marlin startup default) vs M83 (relative), G92 E<val> resets,
    initial ;VT<n> marker (attributing pre-VT startup prime-line extrusion to that initial tool),
    M620 S<n>A / T<n> tool changes, and M620 S255 / T255 / T65535 / T65279 unloads.
    Detects unsupported multi-hotend/H2D tool syntax and returns complete=False so callers
    retain metadata safely without lowering runway requirements.
    """
    lines = gcode_source.splitlines() if isinstance(gcode_source, str) else gcode_source

    densities: List[float] = []
    diameters: List[float] = []
    # Marlin/Bambu starts in absolute extrusion mode (M82) until M83 is seen.
    relative_extrusion = False
    abs_e = 0.0
    active_tool: Optional[int] = None
    first_tool_seen = False
    startup_mm = 0.0
    mm_by_tool: Dict[int, float] = {}
    observed_tools: set[int] = set()
    complete = True
    unsupported_reason: Optional[str] = None
    warnings: List[str] = []

    for raw_line in lines:
        if not raw_line:
            continue
        stripped = raw_line.strip()
        if not stripped:
            continue

        # Header & special comment directives checked before stripping ';' comments.
        if stripped.startswith(";"):
            m_vt = _RE_VT_MARKER.match(stripped)
            if m_vt:
                t_idx = int(m_vt.group(1))
                if t_idx in GCODE_UNLOAD_SENTINELS:
                    active_tool = None
                elif t_idx >= 255:
                    complete = False
                    unsupported_reason = unsupported_reason or f"unsupported_vt_tool:VT{t_idx}"
                else:
                    if not first_tool_seen and startup_mm != 0.0:
                        mm_by_tool[t_idx] = mm_by_tool.get(t_idx, 0.0) + startup_mm
                        startup_mm = 0.0
                    active_tool = t_idx
                    first_tool_seen = True
                    observed_tools.add(t_idx)
                continue
            if not densities:
                m_den = _RE_DENSITY_HEADER.match(stripped)
                if m_den:
                    densities = _parse_header_floats(m_den.group(1))
                    continue
            if not diameters:
                m_dia = _RE_DIAMETER_HEADER.match(stripped)
                if m_dia:
                    diameters = _parse_header_floats(m_dia.group(1))
                    continue
            continue

        code = stripped.split(";", 1)[0].strip()
        if not code:
            continue

        if _RE_M83_CMD.match(code):
            relative_extrusion = True
            continue
        if _RE_M82_CMD.match(code):
            relative_extrusion = False
            continue

        m_g92 = _RE_G92_CMD.match(code)
        if m_g92:
            m_e = _RE_E_PARAM.search(m_g92.group(1))
            if m_e:
                abs_e = float(m_e.group(1))
            continue

        m_m620 = _RE_M620_CMD.match(code)
        if m_m620:
            rest = m_m620.group(1).strip()
            if not rest:
                continue
            # Multi-hotend / H2D M620 modes (e.g. M620 M, hotend suffix L/R, or slot >= 256)
            m_slot = _RE_M620_SLOT.search(rest)
            if m_slot:
                s_idx = int(m_slot.group(1))
                suffix = (m_slot.group(2) or "").upper()
                if suffix and suffix != "A":
                    complete = False
                    unsupported_reason = unsupported_reason or f"unsupported_m620_suffix:{code}"
                    continue
                if s_idx in GCODE_UNLOAD_SENTINELS:
                    active_tool = None
                    continue
                if s_idx >= 255:
                    complete = False
                    unsupported_reason = unsupported_reason or f"unsupported_m620_slot:{code}"
                    continue
                active_tool = s_idx
                first_tool_seen = True
                observed_tools.add(s_idx)
            elif re.search(r"\b[MLR]\b", rest, re.IGNORECASE):
                complete = False
                unsupported_reason = unsupported_reason or f"unsupported_m620_mode:{code}"
            continue

        m_tool = _RE_TOOL_CMD.match(code)
        if m_tool:
            t_idx = int(m_tool.group(1))
            if t_idx in GCODE_UNLOAD_SENTINELS:
                active_tool = None
                continue
            if t_idx >= 255:
                complete = False
                unsupported_reason = unsupported_reason or f"unsupported_tool_cmd:T{t_idx}"
                continue
            active_tool = t_idx
            first_tool_seen = True
            observed_tools.add(t_idx)
            continue

        m_move = _RE_EXT_MOVE_CMD.match(code)
        if m_move:
            m_e = _RE_E_PARAM.search(m_move.group(1))
            if not m_e:
                continue
            e_val = float(m_e.group(1))
            if relative_extrusion:
                delta_e = e_val
            else:
                delta_e = e_val - abs_e
                abs_e = e_val
            if active_tool is None:
                if not first_tool_seen:
                    startup_mm += delta_e
            else:
                mm_by_tool[active_tool] = mm_by_tool.get(active_tool, 0.0) + delta_e

    grams_by_slot: Dict[int, float] = {}
    for t_idx in sorted(mm_by_tool):
        net_mm = mm_by_tool[t_idx]
        if net_mm <= 0.0:
            continue
        density = densities[t_idx] if t_idx < len(densities) else DEFAULT_FILAMENT_DENSITY_G_CM3
        diameter = diameters[t_idx] if t_idx < len(diameters) else DEFAULT_FILAMENT_DIAMETER_MM
        g = round(_mm_to_grams(net_mm, diameter, density), 2)
        if g > 0.0:
            grams_by_slot[t_idx + 1] = g

    unattributed_g = 0.0
    if startup_mm > 0.0:
        d0 = densities[0] if densities else DEFAULT_FILAMENT_DENSITY_G_CM3
        dia0 = diameters[0] if diameters else DEFAULT_FILAMENT_DIAMETER_MM
        unattributed_g = round(_mm_to_grams(startup_mm, dia0, d0), 2)
        if unattributed_g > 0.5:
            complete = False
            unsupported_reason = unsupported_reason or "unattributed_startup_extrusion"
            warnings.append(
                f"G-code contained {unattributed_g}g of extrusion before any active tool was identified; "
                "retaining slice metadata."
            )

    if unsupported_reason:
        warnings.append(
            f"G-code parser encountered unsupported machine/tool syntax ({unsupported_reason}); "
            "retaining slice metadata."
        )

    total_g = round(sum(grams_by_slot.values()), 2)
    return GcodeParseResult(
        grams_by_slot=grams_by_slot,
        observed_slots=sorted(t + 1 for t in observed_tools),
        complete=complete,
        total_grams=total_g,
        unattributed_startup_grams=unattributed_g,
        unsupported_reason=unsupported_reason,
        warnings=warnings,
    )


def _plate_index_from_xml_element(plate_elem: ET.Element, fallback_ordinal: int) -> int:
    for meta in plate_elem.findall("metadata"):
        if meta.attrib.get("key") == "index":
            idx = _safe_int(meta.attrib.get("value"), 0)
            if idx > 0:
                return idx
    return fallback_ordinal


def _select_plate_from_xml(root: ET.Element, plate_index: Optional[int] = None) -> Tuple[ET.Element, int]:
    plates = root.findall("plate")
    if not plates:
        raise ValueError("No <plate> elements found in XML metadata.")
    indexed = [(_plate_index_from_xml_element(p, i + 1), p) for i, p in enumerate(plates)]
    if plate_index is not None:
        for idx, p in indexed:
            if idx == plate_index:
                return p, idx
        available = [idx for idx, _ in indexed]
        raise ValueError(f"Plate {plate_index} not found in XML metadata (available plates: {available}).")
    if len(indexed) > 1:
        available = [idx for idx, _ in indexed]
        raise ValueError(
            f"Multi-plate archive has plates {available}; pass an explicit plate_index to avoid ambiguity."
        )
    return indexed[0][1], indexed[0][0]


def _select_plate_from_json(data: Mapping[str, Any], plate_index: Optional[int] = None) -> Tuple[Dict[str, Any], int]:
    plates = data.get("sliced_plates") or []
    if not plates:
        raise ValueError("No sliced_plates entries found in result.json.")
    indexed: List[Tuple[int, Dict[str, Any]]] = []
    for i, p in enumerate(plates):
        if not isinstance(p, dict):
            continue
        p_idx = _safe_int(p.get("index"), 0)
        if p_idx <= 0:
            p_idx = i + 1
        indexed.append((p_idx, p))
    if not indexed:
        raise ValueError("No valid sliced_plates objects found in result.json.")
    if plate_index is not None:
        for idx, p in indexed:
            if idx == plate_index:
                return p, idx
        available = [idx for idx, _ in indexed]
        raise ValueError(f"Plate {plate_index} not found in result.json (available plates: {available}).")
    if len(indexed) > 1:
        available = [idx for idx, _ in indexed]
        raise ValueError(
            f"Multi-plate result.json has plates {available}; pass an explicit plate_index to avoid ambiguity."
        )
    return indexed[0][1], indexed[0][0]


def extract_gcode_grams_from_3mf(
    sliced_3mf: Optional[Path],
    plate_index: int = 1,
    sibling_gcode: Optional[Path] = None,
) -> Optional[GcodeParseResult]:
    """Stream and parse Metadata/plate_<plate_index>.gcode from a sliced .gcode.3mf (or verified sibling file)."""
    member = f"Metadata/plate_{plate_index}.gcode"
    if sliced_3mf is not None and sliced_3mf.is_file():
        try:
            with zipfile.ZipFile(sliced_3mf, "r") as zf:
                if member in set(zf.namelist()):
                    with zf.open(member, "r") as raw_fh:
                        lines = (raw.decode("utf-8", errors="replace") for raw in raw_fh)
                        return parse_gcode_filament_grams(lines)
        except (zipfile.BadZipFile, OSError):
            pass

    if sibling_gcode is not None and sibling_gcode.is_file():
        with sibling_gcode.open("r", encoding="utf-8", errors="replace") as fh:
            return parse_gcode_filament_grams(fh)

    return None


def reconcile_slot_grams(
    metadata_grams: Mapping[int, float],
    gcode_result: Optional[GcodeParseResult],
    plate_index: int = 1,
) -> ReconciledSlotGrams:
    """Reconcile Bambu Studio slice metadata grams against parsed plate G-code extrusion.

    Protects against Bambu Studio 2.9 CLI initial-extruder misattribution while guaranteeing
    that an incomplete or implausible G-code parse never lowers runway requirements.
    """
    meta_clean = {int(k): round(float(v), 2) for k, v in metadata_grams.items() if int(k) > 0 and float(v) > 0.0}
    if gcode_result is None:
        return ReconciledSlotGrams(
            grams=dict(meta_clean),
            metadata_grams=meta_clean,
            gcode_grams={},
            source="slice_metadata",
            plate_index=plate_index,
            gcode_complete=None,
        )

    gc_clean = {
        int(k): round(float(v), 2) for k, v in gcode_result.grams_by_slot.items() if int(k) > 0 and float(v) > 0.0
    }
    warnings = list(gcode_result.warnings)

    if not gc_clean:
        return ReconciledSlotGrams(
            grams=dict(meta_clean),
            metadata_grams=meta_clean,
            gcode_grams=gc_clean,
            source="slice_metadata_incomplete_gcode" if not gcode_result.complete else "slice_metadata",
            plate_index=plate_index,
            warnings=warnings,
            gcode_complete=gcode_result.complete,
        )

    union_slots = sorted(set(meta_clean) | set(gc_clean))
    discrepancies: List[Dict[str, Any]] = []
    for slot in union_slots:
        m_val = meta_clean.get(slot, 0.0)
        g_val = gc_clean.get(slot, 0.0)
        delta = round(g_val - m_val, 2)
        rel = None if m_val <= 0.0 else round(abs(delta) / m_val, 3)
        if abs(delta) > GCODE_RECONCILE_MIN_DELTA_G and (m_val <= 0.0 or (rel is not None and rel > GCODE_RECONCILE_MIN_REL_DIFF)):
            discrepancies.append({
                "slot": slot,
                "metadata_g": m_val,
                "gcode_g": g_val,
                "delta_g": delta,
                "rel_diff": rel,
            })

    meta_total = round(sum(meta_clean.values()), 2)
    gc_total = round(sum(gc_clean.values()), 2)
    plausible_total = True
    if meta_total > 1.0:
        ratio = gc_total / meta_total
        plausible_total = GCODE_PLAUSIBILITY_MIN_RATIO <= ratio <= GCODE_PLAUSIBILITY_MAX_RATIO

    if not gcode_result.complete or not plausible_total:
        if not plausible_total:
            warnings.append(
                f"Parsed G-code total ({gc_total}g) diverged outside plausibility bounds vs slice metadata "
                f"({meta_total}g); keeping conservative per-slot max for runway safety."
            )
        # Never lower runway requirements from an incomplete or implausible parse.
        guarded = {
            slot: round(max(meta_clean.get(slot, 0.0), gc_clean.get(slot, 0.0)), 2)
            for slot in union_slots
            if max(meta_clean.get(slot, 0.0), gc_clean.get(slot, 0.0)) > 0.0
        }
        return ReconciledSlotGrams(
            grams=guarded if not plausible_total and discrepancies else dict(meta_clean),
            metadata_grams=meta_clean,
            gcode_grams=gc_clean,
            source="slice_metadata_incomplete_gcode" if not gcode_result.complete else "slice_metadata_guarded",
            plate_index=plate_index,
            warnings=warnings,
            discrepancies=discrepancies,
            gcode_complete=gcode_result.complete,
        )

    if discrepancies:
        parts = [f"Slot {d['slot']} ({d['metadata_g']}g metadata vs {d['gcode_g']}g gcode)" for d in discrepancies]
        warnings.append(
            "Bambu Studio slice metadata disagreed with plate G-code extrusion on "
            + ", ".join(parts)
            + "; using parsed G-code per-slot totals."
        )
        return ReconciledSlotGrams(
            grams=dict(gc_clean),
            metadata_grams=meta_clean,
            gcode_grams=gc_clean,
            source="gcode_reconciled",
            plate_index=plate_index,
            warnings=warnings,
            discrepancies=discrepancies,
            gcode_complete=True,
        )

    return ReconciledSlotGrams(
        grams=dict(meta_clean),
        metadata_grams=meta_clean,
        gcode_grams=gc_clean,
        source="slice_metadata",
        plate_index=plate_index,
        warnings=warnings,
        discrepancies=[],
        gcode_complete=True,
    )


def extract_reconciled_slot_grams(
    sliced_path: Path,
    gcode_3mf: Optional[Path] = None,
    plate_index: Optional[int] = None,
    sibling_gcode: Optional[Path] = None,
) -> ReconciledSlotGrams:
    """Extract per-slot filament grams from result.json or .gcode.3mf and reconcile with plate G-code."""
    if not sliced_path.is_file():
        raise FileNotFoundError(f"Sliced artifact not found: {sliced_path}")

    resolved_plate = 1
    meta_usage: Dict[int, float] = {}
    archive_for_gcode = gcode_3mf

    if sliced_path.suffix.lower() == ".json":
        data = json.loads(sliced_path.read_text(encoding="utf-8"))
        plate_obj, resolved_plate = _select_plate_from_json(data, plate_index=plate_index)
        filaments = plate_obj.get("filaments") or []
        for item in filaments:
            slot = _safe_int(item.get("id"), 0)
            grams = _safe_float(item.get("total_used_g"), 0.0)
            if slot > 0 and grams > 0:
                meta_usage[slot] = round(meta_usage.get(slot, 0.0) + grams, 2)
        if not meta_usage:
            raise ValueError(f"No filament gram totals found in {sliced_path}")
    elif sliced_path.suffix.lower() == ".3mf":
        archive_for_gcode = archive_for_gcode or sliced_path
        with zipfile.ZipFile(sliced_path, "r") as zf:
            names = set(zf.namelist())
            if "Metadata/slice_info.config" not in names:
                raise ValueError(
                    f"{sliced_path.name} is an unsliced .3mf (missing Metadata/slice_info.config). "
                    "Pass Bambu Studio CLI result.json or a sliced .gcode.3mf."
                )
            xml_text = zf.read("Metadata/slice_info.config").decode("utf-8")
        root = ET.fromstring(xml_text)
        plate_elem, resolved_plate = _select_plate_from_xml(root, plate_index=plate_index)
        for elem in plate_elem.findall("filament"):
            slot = _safe_int(elem.attrib.get("id"), 0)
            grams = _safe_float(elem.attrib.get("used_g"), 0.0)
            if slot > 0 and grams > 0:
                meta_usage[slot] = round(meta_usage.get(slot, 0.0) + grams, 2)
        if not meta_usage:
            raise ValueError(f"Metadata/slice_info.config in {sliced_path.name} has no filament gram totals")
    else:
        raise ValueError(f"Unsupported runway input {sliced_path.name}; expected result.json or sliced .gcode.3mf")

    gcode_result = extract_gcode_grams_from_3mf(
        archive_for_gcode,
        plate_index=resolved_plate,
        sibling_gcode=sibling_gcode,
    )
    return reconcile_slot_grams(meta_usage, gcode_result, plate_index=resolved_plate)


def extract_required_grams(sliced_path: Path, plate_index: Optional[int] = None) -> Dict[int, float]:
    """Extract per-slot required grams from Bambu Studio CLI result.json or sliced .gcode.3mf."""
    return extract_reconciled_slot_grams(sliced_path, plate_index=plate_index).grams


def extract_filament_nozzles(archive_path: Path, plate_index: Optional[int] = None) -> Dict[int, int]:
    return plate_nozzle_info(archive_path, plate_index=plate_index)[1]


def plate_nozzle_info(archive_path: Path, plate_index: Optional[int] = None) -> Tuple[Optional[str], Dict[int, int]]:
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
            try:
                plate, _ = _select_plate_from_xml(root, plate_index=plate_index)
            except ValueError:
                if plate_index is not None:
                    raise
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
    advisories: List[str] = []

    device = status.get("printer") or {}
    model_profile = bambu_printers.printer_from_model(device.get("model"))
    status_profile = bambu_printers.printer_from_model(device.get("profile"))
    live_profile = model_profile or status_profile
    plate_profile = bambu_printers.printer_from_model(printer) if printer else None
    if plate_profile is not None:
        mismatched = next(
            (p for p in (model_profile, status_profile) if p is not None and p.key != plate_profile.key),
            None,
        )
        if mismatched is not None:
            blockers.append(
                f"Plate targets {plate_profile.name} but live AMS status is from {mismatched.name}; "
                f"repack/slice for {mismatched.key} or verify the target printer."
            )
    profile = plate_profile or live_profile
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

        present = info.get("present") if "present" in info else None
        has_color = _has_valid_tray_color(info.get("hex")) if "hex" in info else True
        if not _tray_ready(state, str(info.get("type") or ""), present, info.get("ams_type"), has_color=has_color):
            if present is False:
                msg = f"Slot {name} is empty (present=false, state={state})."
            else:
                msg = f"Slot {name} state={state} is not loaded/ready (expected 11 or 27)."
            blockers.append(msg)
            checks.append({"slot": slot, "required_g": needed, "buffered_g": buffered, "status": "BLOCKED", "reason": msg})
            continue

        if info.get("remain_unknown") or info.get("remain_grams") is None:
            reported = "reports remain=-1" if _safe_int(info.get("remain_pct"), -1) < 0 else "has no measured remaining amount"
            msg = f"Slot {name} {reported} (non-RFID or unmeasured spool); verify physically >= {buffered}g."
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

    # Surface active HMS / print_error diagnostics and wet AMS bay advisories without conflating them with UNKNOWN_RUNWAY.
    pe_decoded = status.get("print_error_decoded")
    if isinstance(pe_decoded, Mapping) and pe_decoded.get("severity") == "fatal":
        blockers.append(f"Active fatal printer error {pe_decoded.get('code')}: {pe_decoded.get('description')}")
    elif isinstance(pe_decoded, Mapping) and pe_decoded.get("severity") in ("serious", "common"):
        advisories.append(f"Active printer error {pe_decoded.get('code')}: {pe_decoded.get('description')}")

    for alert in status.get("hms_alerts") or []:
        if not isinstance(alert, Mapping):
            continue
        if alert.get("severity") == "fatal":
            blockers.append(f"Active fatal HMS alert {alert.get('code')}: {alert.get('description')}")
        else:
            advisories.append(f"Active HMS alert {alert.get('code')}: {alert.get('description')}")

    required_slot_set = set(required_grams)
    for unit in status.get("ams_units") or []:
        if not isinstance(unit, Mapping):
            continue
        unit_slot_nums = set(int(s) for s in (unit.get("slots") or []))
        if unit_slot_nums & required_slot_set and unit.get("humidity_status") == "warning":
            for msg in unit.get("humidity_advisories") or []:
                advisories.append(f"AMS {unit.get('label', '?')}: {msg}")

    verdict = "BLOCKED" if blockers else ("UNKNOWN_RUNWAY" if warnings else "PROCEED")
    return {
        "verdict": verdict,
        "margin": margin,
        "checks": checks,
        "blockers": blockers,
        "warnings": warnings,
        "advisories": advisories,
    }


def resolve_bambu_studio_bin(override: Optional[str] = None) -> Optional[Path]:
    """Locate the Bambu Studio CLI binary across macOS, Linux, and Windows.

    An explicit `override` is authoritative: if it does not point to an executable file,
    return None rather than silently falling back to another installed copy.
    """
    if override:
        explicit = Path(override).expanduser()
        return explicit if (explicit.is_file() and os.access(str(explicit), os.X_OK)) else None
    candidates: List[Path] = []
    env_studio = os.environ.get("BAMBU_STUDIO_BIN", "").strip()
    if env_studio:
        candidates.append(Path(env_studio).expanduser())
    candidates.append(DEFAULT_BAMBU_STUDIO_BIN)
    for name in ("bambu-studio", "BambuStudio", "BambuStudio.exe", "bambu-studio.exe"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    candidates.extend(
        (
            Path("/var/lib/flatpak/exports/bin/com.bambulab.BambuStudio"),
            Path.home() / ".local" / "share" / "flatpak" / "exports" / "bin" / "com.bambulab.BambuStudio",
            Path("/usr/bin/bambu-studio"),
            Path("/usr/local/bin/bambu-studio"),
            Path("C:/Program Files/Bambu Studio/bambu-studio.exe"),
        )
    )
    for path in candidates:
        if path.is_file() and os.access(str(path), os.X_OK):
            return path
    return None


def run_doctor(cli_override: Optional[str] = None, studio_override: Optional[str] = None) -> Dict[str, Any]:
    """Check required core binaries and optional 3D Python libraries without failing on optional gaps."""
    cli_path = resolve_bambu_cli(cli_override)
    studio_path = resolve_bambu_studio_bin(studio_override)
    cua_bin = shutil.which("cua-driver")

    core = {
        "bambu_cli": {"status": "ok" if cli_path else "missing", "path": str(cli_path) if cli_path else None},
        "bambu_studio": {
            "status": "ok" if studio_path else "missing",
            "path": str(studio_path) if studio_path else None,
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
    p_run.add_argument("--plate", type=int, default=None, help="Explicit 1-based plate index (required for multi-plate archives).")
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
            rec = extract_reconciled_slot_grams(Path(args.sliced), plate_index=args.plate)
            printer, nozzles = plate_nozzle_info(Path(args.sliced), plate_index=rec.plate_index)
            status = fetch_status(
                cli_override=args.bambu_cli, host_override=args.host, status_file=args.status_file, printer=args.printer or printer
            )
            result = evaluate_runway(
                rec.grams, status, margin=args.margin, filament_nozzles=nozzles, printer=args.printer or printer
            )
            if rec.warnings:
                result["warnings"] = list(result.get("warnings") or []) + rec.warnings
            result["gram_source"] = rec.source
            result["plate_index"] = rec.plate_index
            print(json.dumps(result, indent=2))
            return 0 if result["verdict"] in ("PROCEED", "UNKNOWN_RUNWAY") else 2
    except Exception as exc:
        print(json.dumps({"verdict": "BLOCKED", "error": str(exc)}, indent=2))
        return 2

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
