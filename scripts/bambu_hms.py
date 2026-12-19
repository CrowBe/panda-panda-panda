#!/usr/bin/env python3
"""Pure-stdlib Bambu Lab HMS / print_error decoder and AMS humidity / drying planner."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bambu_printers  # noqa: E402


DEFAULT_HMS_DIRS = (
    Path.home() / "Library" / "Application Support" / "BambuStudio" / "hms" / "local",
    Path.home() / ".config" / "BambuStudio" / "hms" / "local",
)

# Top-byte module IDs in Bambu HMS and device_error codes.
MODULE_NAMES: Dict[str, str] = {
    "01": "Motion / Stepper",
    "02": "Print / Slicer",
    "03": "MC / Motion & Heatbed",
    "04": "Laser / Cutter Module",
    "05": "Mainboard / AP & Network",
    "07": "AMS / Filament Feed",
    "08": "Extruder / Toolhead",
    "0C": "Camera / Lidar / AI Vision",
    "12": "AMS / Filament System",
    "18": "AMS Active Drying / Heater",
    "FF": "System / General",
}

# Severity levels encoded in the upper 16 bits of HMS `code` (bits 16..31).
HMS_SEVERITY_MAP: Dict[int, str] = {
    1: "fatal",
    2: "serious",
    3: "common",
    4: "info",
}

# Curated offline fallback catalogs (kept strictly separate: 16-hex device_hms vs 8-hex device_error).
BUILTIN_DEVICE_ERROR_CATALOG: Dict[str, Dict[str, str]] = {
    "07008006": {
        "description": "AMS slot filament assist motor overloaded (possible spool tangle or flange pinch).",
        "severity": "serious",
        "runbook": "ams_tangle_overload",
    },
    "07008007": {
        "description": "AMS failed to feed filament into the toolhead extruder (resistance or tangle).",
        "severity": "serious",
        "runbook": "ams_tangle_overload",
    },
    "07008010": {
        "description": "AMS failed to pull back filament from the toolhead (filament snagged or stuck).",
        "severity": "serious",
        "runbook": "ams_tangle_overload",
    },
    "07008003": {
        "description": "AMS failed to pull back filament to the spool; check PTFE path and spool rotation.",
        "severity": "serious",
        "runbook": "ams_tangle_overload",
    },
    "07008004": {
        "description": "AMS failed to feed filament out of the first-stage feeder.",
        "severity": "serious",
        "runbook": "ams_tangle_overload",
    },
    "07008005": {
        "description": "AMS failed to unload filament; check cutter blade and extruder gears.",
        "severity": "serious",
        "runbook": "ams_tangle_overload",
    },
    "07002000": {
        "description": "AMS slot ran out of filament or broke upstream of the sensor.",
        "severity": "serious",
        "runbook": "ams_runout",
    },
    "07004000": {
        "description": "AMS mapping conflict: assigned filament slot is empty or mismatched.",
        "severity": "serious",
        "runbook": "ams_mapping_mismatch",
    },
    "07004500": {
        "description": "External spool ran out of filament or is not detected by extruder sensor.",
        "severity": "serious",
        "runbook": "ams_runout",
    },
    "03004000": {
        "description": "Print canceled by user or host command.",
        "severity": "info",
        "runbook": "print_canceled",
    },
    "0300400C": {
        "description": "Print paused by user or custom layer pause (M400 U1 hardware insert).",
        "severity": "info",
        "runbook": "layer_pause_resume",
    },
    "03008004": {
        "description": "Heatbed temperature abnormal; check bed thermistor and cable.",
        "severity": "fatal",
        "runbook": "thermal_fault",
    },
    "03008005": {
        "description": "Nozzle temperature abnormal or failed to heat to target.",
        "severity": "fatal",
        "runbook": "thermal_fault",
    },
    "05004002": {
        "description": "SD card or internal storage read/write error while loading print file.",
        "severity": "serious",
        "runbook": "storage_fault",
    },
    "0C004001": {
        "description": "Possible spaghetti or print detachment detected by AI vision.",
        "severity": "serious",
        "runbook": "spaghetti_inspection",
    },
    "0C004002": {
        "description": "First-layer inspection flagged a defect or foreign object on the build plate.",
        "severity": "serious",
        "runbook": "first_layer_inspection",
    },
    "0C004003": {
        "description": "Build plate localization marker not recognized or wrong plate installed.",
        "severity": "common",
        "runbook": "build_plate_check",
    },
    "12008006": {
        "description": "AMS assist motor overloaded while feeding or retracting filament.",
        "severity": "serious",
        "runbook": "ams_tangle_overload",
    },
    "12FF8006": {
        "description": "Filament tangle detected on active AMS spool.",
        "severity": "serious",
        "runbook": "ams_tangle_overload",
    },
    "18008001": {
        "description": "AMS active drying heater or temperature sensor fault.",
        "severity": "serious",
        "runbook": "ams_drying_fault",
    },
}

BUILTIN_DEVICE_HMS_CATALOG: Dict[str, Dict[str, str]] = {
    "0700010000020001": {
        "description": "AMS assist motor is overloaded; filament may be tangled or pinched at the spool flange.",
        "runbook": "ams_tangle_overload",
    },
    "0700010000020002": {
        "description": "AMS failed to pull back filament; check spool friction and PTFE path.",
        "runbook": "ams_tangle_overload",
    },
    "0700200000020001": {
        "description": "AMS slot filament ran out during print.",
        "runbook": "ams_runout",
    },
    "0700210000020001": {
        "description": "AMS filament broken inside hub or PTFE tube.",
        "runbook": "ams_tangle_overload",
    },
    "0700400000020001": {
        "description": "AMS humidity is high; dry filament or replace desiccant.",
        "runbook": "ams_high_humidity",
    },
    "0300010000010001": {
        "description": "Heatbed temperature is abnormal; heater or thermistor fault.",
        "runbook": "thermal_fault",
    },
    "0300020000010001": {
        "description": "Hotend nozzle temperature is abnormal; heater or thermistor fault.",
        "runbook": "thermal_fault",
    },
    "03000A0000010001": {
        "description": "Homing Z axis failed; check nozzle tip and build plate clearance.",
        "runbook": "homing_fault",
    },
    "03000D0000020001": {
        "description": "Filament cutter lever appears stuck; inspect toolhead cutter arm.",
        "runbook": "cutter_stuck",
    },
    "0300100000020001": {
        "description": "Toolhead front cover fell off or magnetic sensor opened.",
        "runbook": "toolhead_cover",
    },
    "0300120000020001": {
        "description": "Extruder filament sensor triggered unexpectedly; possible clog or snapped strand.",
        "runbook": "extruder_clog",
    },
    "0500020000010001": {
        "description": "MC board communication lost or firmware mismatch.",
        "runbook": "controller_restart",
    },
    "0500030000020001": {
        "description": "SD card missing or unreadable; re-seat or format FAT32 card.",
        "runbook": "storage_fault",
    },
    "0C00010000010001": {
        "description": "Micro-lidar or vision camera failed self-check; clean lens and check ribbon cable.",
        "runbook": "vision_sensor",
    },
    "0C00030000020004": {
        "description": "Spaghetti or detached extrusion detected on the build plate.",
        "runbook": "spaghetti_inspection",
    },
    "0C00030000020005": {
        "description": "Nozzle clumping detected; inspect hotend silicone sock before resuming.",
        "runbook": "extruder_clog",
    },
    "0C00030000030001": {
        "description": "Build plate localization marker mismatch; verify the correct plate type is seated.",
        "runbook": "build_plate_check",
    },
    "1200200000020001": {
        "description": "AMS slot filament tangle or excessive feed resistance detected.",
        "runbook": "ams_tangle_overload",
    },
    "1800010000020001": {
        "description": "AMS active drying heater failed to reach target temperature; verify external PSU and bus cable.",
        "runbook": "ams_drying_fault",
    },
}

RUNBOOKS: Dict[str, List[str]] = {
    "ams_tangle_overload": [
        "Leave the print paused; do NOT yank filament out of a clamped AMS feeder funnel.",
        "Open the AMS lid and rotate the affected spool slightly backward by hand to create 5-10 cm of slack.",
        "Lift any pinched strand out of the spool-flange crack or uncross the buried loop with fingers (never pliers).",
        "Confirm two-piece reusable refill spool halves are twist-locked shut, close the lid, and tap Retry / Resume.",
    ],
    "ams_runout": [
        "Leave the print paused and load a matching replacement spool into the empty bay (or allow AMS auto-refill).",
        "Verify the filament feeds cleanly into the funnel and tap Resume.",
    ],
    "ams_mapping_mismatch": [
        "Verify every required slot is seated and assigned in Bambu Studio Device tab (`needs_manual_assignment: false`).",
        "Check `bambu_preflight.py status` and re-match AMS slots in the Send dialog before retrying.",
    ],
    "ams_high_humidity": [
        "Dry hygroscopic filaments (PETG, TPU, PA, PC, ABS, ASA) before long prints and refresh AMS desiccant.",
        "Run `bambu_hms.py drying-plan --material <mat> --ams-type <type>` for safe temperatures.",
    ],
    "ams_drying_fault": [
        "Verify the AMS 2 Pro / AMS HT power supply and 6-pin bus cable are seated firmly.",
        "Confirm drying temperature is >= 45 C and within unit limits (65 C AMS 2 Pro, 85 C AMS HT).",
    ],
    "layer_pause_resume": [
        "Insert scheduled hardware (magnets, nuts, NFC tags) flush below the active layer plane.",
        "Double-check magnet polarity, clear debris from the bed, and tap Resume.",
    ],
    "spaghetti_inspection": [
        "Inspect the live camera immediately; if one part on a multi-object plate detached, skip its `identify_id` via Skip Object rather than aborting the whole plate.",
        "If the only object detached, stop the print and clean the PEI sheet with warm soap and water.",
    ],
    "first_layer_inspection": [
        "Inspect first-layer adhesion on camera; cancel early if corners are lifting or bed debris is present.",
    ],
    "build_plate_check": [
        "Verify the physical plate matches `curr_bed_type` in the sliced `.gcode.3mf` (Textured PEI, Smooth PEI, Cool Plate SuperTack).",
    ],
    "cutter_stuck": [
        "Power off or keep print paused, check that the front-left cutter lever moves freely, and clear any filament stub.",
    ],
    "extruder_clog": [
        "Unload filament, check for heat creep or partial nozzle clog, and run a cold pull or needle clear before resuming.",
    ],
    "thermal_fault": [
        "Stop the print and let the machine cool; inspect hotend/heatbed thermistor connectors before powering back on.",
    ],
    "homing_fault": [
        "Ensure the build plate is clear of parts and seated flat against the rear alignment tabs, then re-home.",
    ],
    "toolhead_cover": [
        "Inspect for a collision or purged-filament pileup that knocked the magnetic cover loose, clear it, and reseat the cover.",
    ],
    "storage_fault": [
        "Re-seat or replace the microSD card and re-upload the `.gcode.3mf` archive.",
    ],
    "vision_sensor": [
        "Wipe the camera / lidar lens gently with a microfiber cloth and power-cycle if the self-check repeats.",
    ],
    "controller_restart": [
        "Power-cycle the printer once idle and verify firmware versions in Bambu Studio / Bambu Handy.",
    ],
    "print_canceled": [
        "Let the build plate cool below 30 C before removing failed flat PLA prints.",
    ],
}

# Material hygroscopicity & safe drying targets (temperature C, duration hours, max RH %, min humidity index 1..5).
# Hardware caps: Bambu AMS 2 Pro max 65 C, AMS HT max 85 C, minimum drying command temperature 45 C, PLA capped <= 55 C.
MATERIAL_DRYING_PROFILES: Dict[str, Dict[str, Any]] = {
    "pla": {"temp_c": 50, "max_safe_temp_c": 55, "hours": 6, "max_rh_pct": 55, "min_index": 2, "hygroscopic": False},
    "pla-matte": {"temp_c": 50, "max_safe_temp_c": 55, "hours": 6, "max_rh_pct": 55, "min_index": 2, "hygroscopic": False},
    "pla-silk": {"temp_c": 50, "max_safe_temp_c": 55, "hours": 6, "max_rh_pct": 50, "min_index": 2, "hygroscopic": False},
    "pla-cf": {"temp_c": 55, "max_safe_temp_c": 55, "hours": 8, "max_rh_pct": 45, "min_index": 2, "hygroscopic": True},
    "petg": {"temp_c": 60, "max_safe_temp_c": 65, "hours": 8, "max_rh_pct": 40, "min_index": 3, "hygroscopic": True},
    "petg-hf": {"temp_c": 60, "max_safe_temp_c": 65, "hours": 8, "max_rh_pct": 40, "min_index": 3, "hygroscopic": True},
    "petg-cf": {"temp_c": 65, "max_safe_temp_c": 65, "hours": 8, "max_rh_pct": 35, "min_index": 3, "hygroscopic": True},
    "tpu": {"temp_c": 55, "max_safe_temp_c": 65, "hours": 8, "max_rh_pct": 40, "min_index": 3, "hygroscopic": True},
    "tpu-ams": {"temp_c": 60, "max_safe_temp_c": 65, "hours": 8, "max_rh_pct": 40, "min_index": 3, "hygroscopic": True},
    "abs": {"temp_c": 65, "max_safe_temp_c": 80, "hours": 8, "max_rh_pct": 40, "min_index": 3, "hygroscopic": True},
    "asa": {"temp_c": 65, "max_safe_temp_c": 80, "hours": 8, "max_rh_pct": 40, "min_index": 3, "hygroscopic": True},
    "pc": {"temp_c": 80, "max_safe_temp_c": 85, "hours": 8, "max_rh_pct": 25, "min_index": 4, "hygroscopic": True},
    "pa": {"temp_c": 80, "max_safe_temp_c": 85, "hours": 10, "max_rh_pct": 25, "min_index": 4, "hygroscopic": True},
    "pa-cf": {"temp_c": 80, "max_safe_temp_c": 85, "hours": 10, "max_rh_pct": 25, "min_index": 4, "hygroscopic": True},
    "paht-cf": {"temp_c": 80, "max_safe_temp_c": 85, "hours": 10, "max_rh_pct": 25, "min_index": 4, "hygroscopic": True},
    "ppa-cf": {"temp_c": 85, "max_safe_temp_c": 85, "hours": 10, "max_rh_pct": 25, "min_index": 4, "hygroscopic": True},
    "pps-cf": {"temp_c": 85, "max_safe_temp_c": 85, "hours": 10, "max_rh_pct": 25, "min_index": 4, "hygroscopic": True},
    "pva": {"temp_c": 55, "max_safe_temp_c": 60, "hours": 8, "max_rh_pct": 25, "min_index": 4, "hygroscopic": True},
    "support-pla": {"temp_c": 50, "max_safe_temp_c": 55, "hours": 6, "max_rh_pct": 40, "min_index": 3, "hygroscopic": True},
}

AMS_DRYING_CAPABILITIES: Dict[str, Dict[str, Any]] = {
    "ams_lite": {"active_drying": False, "min_temp_c": None, "max_temp_c": None, "sealed": False},
    "ams": {"active_drying": False, "min_temp_c": None, "max_temp_c": None, "sealed": True},
    "external": {"active_drying": False, "min_temp_c": None, "max_temp_c": None, "sealed": False},
    "ams_2_pro": {"active_drying": True, "min_temp_c": 45, "max_temp_c": 65, "sealed": True},
    "ams_ht": {"active_drying": True, "min_temp_c": 45, "max_temp_c": 85, "sealed": True},
}

_LOCAL_CATALOG_CACHE: Dict[str, Tuple[Dict[str, str], Dict[str, str]]] = {}


def _resolve_hms_dir(hms_dir: Optional[Path] = None) -> Optional[Path]:
    if hms_dir is not None:
        return hms_dir if hms_dir.is_dir() else None
    env_dir = os.environ.get("BAMBU_HMS_DIR", "").strip()
    if env_dir:
        p = Path(env_dir).expanduser()
        return p if p.is_dir() else None
    for candidate in DEFAULT_HMS_DIRS:
        if candidate.is_dir():
            return candidate
    return None


def load_local_hms_catalogs(hms_dir: Optional[Path] = None) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Load Bambu Studio's local English HMS and device_error tables when installed on disk."""
    resolved = _resolve_hms_dir(hms_dir)
    if resolved is None:
        return {}, {}
    cache_key = str(resolved.resolve())
    if cache_key in _LOCAL_CATALOG_CACHE:
        return _LOCAL_CATALOG_CACHE[cache_key]

    device_hms: Dict[str, str] = {}
    device_error: Dict[str, str] = {}
    for path in sorted(resolved.glob("hms_en_*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            continue
        for entry in (data.get("device_hms") or {}).get("en") or []:
            if isinstance(entry, dict):
                code = str(entry.get("ecode") or "").strip().upper()
                intro = str(entry.get("intro") or "").strip()
                if len(code) == 16 and intro and code not in device_hms:
                    device_hms[code] = intro
        for entry in (data.get("device_error") or {}).get("en") or []:
            if isinstance(entry, dict):
                code = str(entry.get("ecode") or "").strip().upper()
                intro = str(entry.get("intro") or "").strip()
                if len(code) == 8 and intro and code not in device_error:
                    device_error[code] = intro

    _LOCAL_CATALOG_CACHE[cache_key] = (device_hms, device_error)
    return device_hms, device_error


def _normalize_material_key(material: Any) -> str:
    text = str(material or "").strip().lower().replace("_", "-")
    text = re.sub(r"\s+", "-", text)
    if text in MATERIAL_DRYING_PROFILES:
        return text
    if text.startswith("pla-cf"):
        return "pla-cf"
    if text.startswith("petg-cf"):
        return "petg-cf"
    if text.startswith("petg-hf"):
        return "petg-hf"
    if text.startswith("petg"):
        return "petg"
    if text.startswith("tpu-ams") or "tpu-for-ams" in text:
        return "tpu-ams"
    if text.startswith("tpu"):
        return "tpu"
    if text.startswith("paht-cf"):
        return "paht-cf"
    if text.startswith("ppa-cf"):
        return "ppa-cf"
    if text.startswith("pps-cf"):
        return "pps-cf"
    if text.startswith("pa-cf") or text.startswith("pa6-cf"):
        return "pa-cf"
    if text.startswith("pa"):
        return "pa"
    if text.startswith("abs"):
        return "abs"
    if text.startswith("asa"):
        return "asa"
    if text.startswith("pc"):
        return "pc"
    if text.startswith("pva"):
        return "pva"
    if "support" in text and "pla" in text:
        return "support-pla"
    if text.startswith("pla"):
        return "pla"
    return text or "pla"


def _module_for_hex(hex_code: str) -> str:
    prefix = hex_code[:2].upper()
    return MODULE_NAMES.get(prefix, f"Module 0x{prefix}")


def _format_hms_16(hex16: str) -> str:
    h = hex16.upper()
    return f"HMS_{h[0:4]}_{h[4:8]}_{h[8:12]}_{h[12:16]}"


def _format_error_8(hex8: str) -> str:
    h = hex8.upper()
    return f"{h[0:4]}-{h[4:8]}"


def _wiki_url_for_hms(hex16: str) -> str:
    h = hex16.upper()
    return f"https://wiki.bambulab.com/en/x1/troubleshooting/hmscode/{h[0:4]}_{h[4:8]}_{h[8:12]}_{h[12:16]}"


def _wiki_url_for_error(hex8: str) -> str:
    h = hex8.upper()
    return f"https://wiki.bambulab.com/en/hms/error-code/{h[0:4]}_{h[4:8]}"


def decode_hms_entry(attr: int, code: int, hms_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Decode one raw Bambu MQTT `hms` item (`{"attr": int, "code": int}`) into 16-hex `device_hms` info."""
    attr_u32 = int(attr) & 0xFFFFFFFF
    code_u32 = int(code) & 0xFFFFFFFF
    hex16 = f"{attr_u32:08X}{code_u32:08X}"
    return decode_hms_hex16(hex16, hms_dir=hms_dir)


def decode_hms_hex16(hex16: str, hms_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Decode a canonical 16-hex-digit `device_hms` code."""
    raw_text = str(hex16).strip().upper()
    if raw_text.startswith("HMS_"):
        raw_text = raw_text[4:]
    elif raw_text.startswith("0X"):
        raw_text = raw_text[2:]
    if not re.fullmatch(r"[0-9A-F_\-:\s]+", raw_text):
        raise ValueError(f"Expected 16 hex characters for device_hms code, got {hex16!r}")
    clean = re.sub(r"[_\-:\s]+", "", raw_text)
    if len(clean) != 16:
        raise ValueError(f"Expected 16 hex characters for device_hms code, got {hex16!r}")
    sev_num = int(clean[8:12], 16)
    severity = HMS_SEVERITY_MAP.get(sev_num, "common")
    local_hms, _ = load_local_hms_catalogs(hms_dir)
    builtin = BUILTIN_DEVICE_HMS_CATALOG.get(clean)
    local_desc = local_hms.get(clean)

    runbook_id = builtin["runbook"] if builtin else None
    if local_desc:
        description = local_desc
        source = "local_bambu_studio"
        catalog_match = True
    elif builtin:
        description = builtin["description"]
        source = "builtin_catalog"
        catalog_match = True
    else:
        description = f"Unrecognized HMS alert in {_module_for_hex(clean)} ({_format_hms_16(clean)})."
        source = "heuristic"
        catalog_match = False

    return {
        "catalog": "device_hms",
        "raw_hex": clean,
        "code": _format_hms_16(clean),
        "module": _module_for_hex(clean),
        "severity": severity,
        "description": description,
        "catalog_match": catalog_match,
        "source": source,
        "wiki_url": _wiki_url_for_hms(clean),
        "runbook_id": runbook_id,
        "runbook_steps": list(RUNBOOKS[runbook_id]) if runbook_id and runbook_id in RUNBOOKS else [],
    }


def _parse_print_error_hex8(raw_error: Any) -> Optional[str]:
    """Normalize raw `print_error` (int, hex string like '0700-8006', or '0x07008006') into 8 uppercase hex chars."""
    if raw_error is None or raw_error == "" or isinstance(raw_error, bool):
        return None
    if isinstance(raw_error, int):
        val = raw_error & 0xFFFFFFFF
        return None if val == 0 else f"{val:08X}"
    text = str(raw_error).strip()
    if not text or text == "0":
        return None
    if text.lower().startswith("0x"):
        hex_body = text[2:]
        if not re.fullmatch(r"[0-9A-Fa-f]{1,8}", hex_body):
            raise ValueError(f"Unrecognized hex print_error value {raw_error!r}")
        val = int(hex_body, 16) & 0xFFFFFFFF
        return None if val == 0 else f"{val:08X}"
    if "-" in text or "_" in text or ":" in text or any(ch in "abcdefABCDEF" for ch in text):
        if not re.fullmatch(r"[0-9A-Fa-f_\-:\s]+", text):
            raise ValueError(f"Unrecognized print_error value {raw_error!r}")
        cleaned = re.sub(r"[_\-:\s]+", "", text).upper()
        if not cleaned or all(ch == "0" for ch in cleaned):
            return None
        if len(cleaned) <= 8:
            return cleaned.zfill(8)
        raise ValueError(f"print_error code {raw_error!r} exceeds 8 hex digits")
    if text.isdigit():
        if len(text) == 8 and text.startswith("0"):
            return None if all(ch == "0" for ch in text) else text.upper()
        val = int(text, 10) & 0xFFFFFFFF
        return None if val == 0 else f"{val:08X}"
    raise ValueError(f"Unrecognized print_error value {raw_error!r}")


def decode_print_error(raw_error: Any, hms_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Decode a Bambu 8-hex `device_error` / `print_error` value, or return None when zero/absent."""
    hex8 = _parse_print_error_hex8(raw_error)
    if hex8 is None:
        return None
    _, local_err = load_local_hms_catalogs(hms_dir)
    builtin = BUILTIN_DEVICE_ERROR_CATALOG.get(hex8)
    local_desc = local_err.get(hex8)

    runbook_id = builtin["runbook"] if builtin else None
    severity = builtin["severity"] if builtin else ("serious" if hex8[4] in ("8", "9", "A", "B", "C", "D", "E", "F") else "common")
    if local_desc:
        description = local_desc
        source = "local_bambu_studio"
        catalog_match = True
    elif builtin:
        description = builtin["description"]
        source = "builtin_catalog"
        catalog_match = True
    else:
        description = f"Unrecognized printer error in {_module_for_hex(hex8)} ({_format_error_8(hex8)})."
        source = "heuristic"
        catalog_match = False

    return {
        "catalog": "device_error",
        "raw_hex": hex8,
        "code": _format_error_8(hex8),
        "module": _module_for_hex(hex8),
        "severity": severity,
        "description": description,
        "catalog_match": catalog_match,
        "source": source,
        "wiki_url": _wiki_url_for_error(hex8),
        "runbook_id": runbook_id,
        "runbook_steps": list(RUNBOOKS[runbook_id]) if runbook_id and runbook_id in RUNBOOKS else [],
    }


def decode_code(token: str, hms_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Auto-classify and decode a single 16-hex HMS code or 8-hex print_error token."""
    raw = str(token or "").strip()
    if not raw:
        raise ValueError("Error code token cannot be empty.")
    stripped = raw.upper()
    if stripped.startswith("HMS_"):
        return decode_hms_hex16(stripped, hms_dir=hms_dir)
    hex_body = stripped[2:] if stripped.startswith("0X") else stripped
    if re.fullmatch(r"[0-9A-F_\-:\s]+", hex_body):
        cleaned = re.sub(r"[_\-:\s]+", "", hex_body)
        if len(cleaned) == 16:
            return decode_hms_hex16(cleaned, hms_dir=hms_dir)
    res = decode_print_error(raw, hms_dir=hms_dir)
    if res is None:
        raise ValueError(f"Code {token!r} represents zero / no active error.")
    return res


def decode_status_errors(raw_status: Mapping[str, Any], hms_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Decode `hms` list and raw `print_error` from raw or preflight-normalized printer status payloads."""
    hms_raw = raw_status.get("hms")
    if hms_raw is None and isinstance(raw_status.get("print"), Mapping):
        hms_raw = raw_status["print"].get("hms")

    alerts: List[Dict[str, Any]] = []
    if isinstance(hms_raw, list):
        hms_telemetry_present = True
        for item in hms_raw:
            if isinstance(item, Mapping) and "attr" in item and "code" in item:
                try:
                    alerts.append(decode_hms_entry(int(item["attr"]), int(item["code"]), hms_dir=hms_dir))
                except (TypeError, ValueError):
                    continue
            elif isinstance(item, str) and item.strip():
                try:
                    alerts.append(decode_code(item, hms_dir=hms_dir))
                except ValueError:
                    continue
    elif isinstance(raw_status.get("hms_alerts"), list):
        # Preserve already-normalized output from `bambu_preflight.py status`.
        hms_telemetry_present = bool(raw_status.get("hms_telemetry_present", True))
        for item in raw_status["hms_alerts"]:
            if isinstance(item, Mapping):
                alerts.append(dict(item))
            elif isinstance(item, str) and item.strip():
                try:
                    alerts.append(decode_code(item, hms_dir=hms_dir))
                except ValueError:
                    continue
    else:
        hms_telemetry_present = False

    raw_pe = raw_status.get("print_error")
    if raw_pe is None and isinstance(raw_status.get("print"), Mapping):
        raw_pe = raw_status["print"].get("print_error")
    print_error_telemetry_present = raw_pe is not None or ("print_error_decoded" in raw_status)
    print_error_decoded: Optional[Dict[str, Any]] = None
    if isinstance(raw_status.get("print_error_decoded"), Mapping) and raw_pe in (None, 0, "0", ""):
        print_error_decoded = dict(raw_status["print_error_decoded"])
    elif raw_pe is not None:
        try:
            print_error_decoded = decode_print_error(raw_pe, hms_dir=hms_dir)
        except ValueError:
            print_error_decoded = {
                "catalog": "device_error",
                "raw_hex": "",
                "code": str(raw_pe),
                "module": "Unknown",
                "severity": "serious",
                "description": f"Unparseable print_error value {raw_pe!r}.",
                "catalog_match": False,
                "source": "heuristic",
                "wiki_url": "",
                "runbook_id": None,
                "runbook_steps": [],
            }
    if print_error_decoded is None and isinstance(raw_status.get("print_error_decoded"), Mapping):
        print_error_decoded = dict(raw_status["print_error_decoded"])

    has_fatal = any(a.get("severity") == "fatal" for a in alerts) or bool(
        print_error_decoded and print_error_decoded.get("severity") == "fatal"
    )
    return {
        "hms_telemetry_present": hms_telemetry_present,
        "print_error_telemetry_present": print_error_telemetry_present,
        "hms_alerts": alerts,
        "print_error_decoded": print_error_decoded,
        "has_fatal": has_fatal,
    }


def plan_drying(
    material: str,
    ams_type: str = "ams_2_pro",
    printer: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute a hardware-safe Bambu drying plan honoring 45 C floor, PLA 55 C cap, printer enclosure, and unit limits."""
    mat_key = _normalize_material_key(material)
    profile = MATERIAL_DRYING_PROFILES.get(mat_key, MATERIAL_DRYING_PROFILES["pla"])
    unit_key = str(ams_type or "ams").strip().lower()
    cap = AMS_DRYING_CAPABILITIES.get(unit_key, AMS_DRYING_CAPABILITIES["ams"])
    printer_prof = bambu_printers.get_printer(printer) if printer else None
    enclosed_bed_ok = bool(printer_prof.enclosed) if printer_prof is not None else None

    target_temp = max(45, int(profile["temp_c"]))
    max_safe = int(profile["max_safe_temp_c"])
    hours = int(profile["hours"])

    if not cap["active_drying"]:
        if enclosed_bed_ok is False:
            note = (
                f"{unit_key} has no built-in active heater and {printer_prof.name} is open-frame "
                f"(enclosed bed drying is unsafe/unsupported); dry {mat_key.upper()} in an external filament dryer "
                f"at {target_temp} C for {hours}h (do not exceed {max_safe} C)."
            )
        elif enclosed_bed_ok is True:
            note = (
                f"{unit_key} has no built-in active heater; dry {mat_key.upper()} in an external filament dryer "
                f"or via {printer_prof.name}'s enclosed bed-drying cycle at {target_temp} C for {hours}h "
                f"(do not exceed {max_safe} C)."
            )
        else:
            note = (
                f"{unit_key} has no built-in active heater; dry {mat_key.upper()} in an external filament dryer "
                f"at {target_temp} C for {hours}h (do not exceed {max_safe} C)."
            )
        return {
            "verdict": "OK",
            "material": mat_key,
            "ams_type": unit_key,
            "printer": printer_prof.key if printer_prof else None,
            "enclosed_bed_drying_supported": enclosed_bed_ok,
            "supported": False,
            "recommended_temp_c": target_temp,
            "recommended_hours": hours,
            "note": note,
        }

    unit_max = int(cap["max_temp_c"])
    unit_min = int(cap["min_temp_c"])
    effective_temp = max(unit_min, min(target_temp, max_safe, unit_max))
    limited = target_temp > unit_max
    note = (
        f"{unit_key} caps at {unit_max} C, below ideal {target_temp} C for {mat_key.upper()}; "
        f"use AMS HT (up to 85 C) or an external dryer for best results."
        if limited
        else f"Safe for {unit_key}: dry {mat_key.upper()} at {effective_temp} C for {hours}h with tray rotation enabled."
    )
    return {
        "verdict": "OK",
        "material": mat_key,
        "ams_type": unit_key,
        "printer": printer_prof.key if printer_prof else None,
        "enclosed_bed_drying_supported": enclosed_bed_ok,
        "supported": True,
        "limited_by_unit_max": limited,
        "recommended_temp_c": effective_temp,
        "ideal_temp_c": target_temp,
        "recommended_hours": hours,
        "rotate_tray": True,
        "cooling_temp_c": 45,
        "note": note,
    }


def evaluate_unit_humidity(
    ams_type: str,
    humidity_index: Optional[int],
    humidity_pct: Optional[float],
    loaded_materials: Sequence[str],
) -> Dict[str, Any]:
    """Evaluate one AMS unit's humidity against its loaded materials, never conflating unknown telemetry with OK."""
    if humidity_index is None and humidity_pct is None:
        return {
            "humidity_status": "unknown",
            "advisories": [],
        }

    advisories: List[str] = []
    mats = [_normalize_material_key(m) for m in loaded_materials if str(m or "").strip()]
    if not mats:
        mats = ["pla"]

    worst_warn = False
    for mat in sorted(set(mats)):
        prof = MATERIAL_DRYING_PROFILES.get(mat, MATERIAL_DRYING_PROFILES["pla"])
        too_wet_pct = humidity_pct is not None and float(humidity_pct) > float(prof["max_rh_pct"])
        # Bambu humidity index runs 1 (wettest) .. 5 (driest)
        too_wet_idx = humidity_index is not None and int(humidity_index) > 0 and int(humidity_index) < int(prof["min_index"])
        if too_wet_pct or too_wet_idx:
            worst_warn = True
            plan = plan_drying(mat, ams_type)
            detail_parts = []
            if humidity_pct is not None:
                detail_parts.append(f"{humidity_pct:g}% RH (limit <= {prof['max_rh_pct']}%)")
            if humidity_index is not None:
                detail_parts.append(f"index {humidity_index}/5 (need >= {prof['min_index']}/5)")
            advisories.append(
                f"{mat.upper()} in humid {ams_type} ({', '.join(detail_parts)}): {plan['note']}"
            )

    return {
        "humidity_status": "warning" if worst_warn else "ok",
        "advisories": advisories,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Decode Bambu Lab HMS / print_error codes and plan safe AMS drying.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_dec = sub.add_parser("decode", help="Decode one or more HMS or print_error codes (or a status JSON via --status).")
    p_dec.add_argument("codes", nargs="*", help="16-hex HMS codes (e.g. HMS_0700_0100_0002_0001) or 8-hex print_error codes (e.g. 0700-8006).")
    p_dec.add_argument("--status", "--status-file", dest="status_file", default=None, help="Optional raw or normalized printer status JSON to inspect.")
    p_dec.add_argument("--hms-dir", default=None, help="Optional directory containing Bambu Studio hms_en_*.json files.")

    p_st = sub.add_parser("inspect-status", help="Decode HMS alerts, print_error, and AMS humidity from a status JSON file.")
    p_st.add_argument("--status-file", "--status", dest="status_file", required=True, help="Path to raw or normalized printer status JSON.")
    p_st.add_argument("--hms-dir", default=None, help="Optional directory containing Bambu Studio hms_en_*.json files.")

    p_dry = sub.add_parser("drying-plan", help="Compute a hardware-safe AMS drying recommendation.")
    p_dry.add_argument("--material", required=True, help="Filament material (e.g. PLA, PETG, TPU, ABS, ASA, PA-CF, PC).")
    p_dry.add_argument(
        "--ams-type",
        default="ams_2_pro",
        choices=sorted(AMS_DRYING_CAPABILITIES),
        help="AMS hardware unit type (default ams_2_pro).",
    )
    p_dry.add_argument("--printer", default=None, help="Optional Bambu printer key (checks enclosed vs open-frame bed drying).")

    args = parser.parse_args(argv)
    try:
        if args.command == "decode":
            hms_dir = Path(args.hms_dir).expanduser() if args.hms_dir else None
            if args.status_file and args.codes:
                raise ValueError("Pass either positional HMS/error codes or --status <status.json>, not both.")
            if args.status_file:
                raw = json.loads(Path(args.status_file).read_text(encoding="utf-8"))
                err_info = decode_status_errors(raw, hms_dir=hms_dir)
                print(json.dumps({"verdict": "OK", **err_info}, indent=2))
                return 0
            if not args.codes:
                raise ValueError("Provide at least one HMS/error code or pass --status <status.json>.")
            decoded = [decode_code(c, hms_dir=hms_dir) for c in args.codes]
            print(json.dumps({"verdict": "OK", "decoded": decoded}, indent=2))
            return 0
        if args.command == "inspect-status":
            hms_dir = Path(args.hms_dir).expanduser() if args.hms_dir else None
            raw = json.loads(Path(args.status_file).read_text(encoding="utf-8"))
            err_info = decode_status_errors(raw, hms_dir=hms_dir)
            print(json.dumps({"verdict": "OK", **err_info}, indent=2))
            return 0
        if args.command == "drying-plan":
            plan = plan_drying(args.material, args.ams_type, printer=args.printer)
            print(json.dumps(plan, indent=2))
            return 0
    except Exception as exc:
        print(json.dumps({"verdict": "ERROR", "error": str(exc)}, indent=2))
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
