#!/usr/bin/env python3
"""Pure-stdlib measurement provenance ledger, ISO fastener/fit lookup tables, and empirical tolerance history."""

from __future__ import annotations

import argparse
import datetime
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_PPP_HOME = Path(os.environ.get("PPP_HOME") or (Path.home() / ".panda-panda-panda"))
DEFAULT_HISTORY_PATH = DEFAULT_PPP_HOME / "data" / "tolerance_history.json"
# Fit-test history is kept per printer; $PANDA_PRINTER (e.g. h2d) picks the default one.
DEFAULT_PRINTER = (os.environ.get("PANDA_PRINTER") or "P2S").strip().upper() or "P2S"

# ISO metric fastener dimensions in mm (ISO 273 clearance, ISO 4762 cap head, ISO 10642 flat head, ISO 4032 hex nut).
ISO_FASTENERS: Dict[str, Dict[str, float]] = {
    "M2": {
        "thread_mm": 2.0,
        "clearance_close_mm": 2.2,
        "clearance_medium_mm": 2.4,
        "cap_head_dia_mm": 3.8,
        "cap_head_height_mm": 2.0,
        "flat_head_dia_mm": 3.8,
        "nut_across_flats_mm": 4.0,
        "nut_across_corners_mm": 4.4,
        "nut_thickness_mm": 1.6,
        "min_boss_wall_mm": 2.0,
    },
    "M2.5": {
        "thread_mm": 2.5,
        "clearance_close_mm": 2.7,
        "clearance_medium_mm": 2.9,
        "cap_head_dia_mm": 4.5,
        "cap_head_height_mm": 2.5,
        "flat_head_dia_mm": 4.7,
        "nut_across_flats_mm": 5.0,
        "nut_across_corners_mm": 5.5,
        "nut_thickness_mm": 2.0,
        "min_boss_wall_mm": 2.5,
    },
    "M3": {
        "thread_mm": 3.0,
        "clearance_close_mm": 3.2,
        "clearance_medium_mm": 3.4,
        "cap_head_dia_mm": 5.5,
        "cap_head_height_mm": 3.0,
        "flat_head_dia_mm": 6.72,
        "nut_across_flats_mm": 5.5,
        "nut_across_corners_mm": 6.1,
        "nut_thickness_mm": 2.4,
        "min_boss_wall_mm": 3.0,
    },
    "M4": {
        "thread_mm": 4.0,
        "clearance_close_mm": 4.3,
        "clearance_medium_mm": 4.5,
        "cap_head_dia_mm": 7.0,
        "cap_head_height_mm": 4.0,
        "flat_head_dia_mm": 8.96,
        "nut_across_flats_mm": 7.0,
        "nut_across_corners_mm": 7.7,
        "nut_thickness_mm": 3.2,
        "min_boss_wall_mm": 4.0,
    },
    "M5": {
        "thread_mm": 5.0,
        "clearance_close_mm": 5.3,
        "clearance_medium_mm": 5.5,
        "cap_head_dia_mm": 8.5,
        "cap_head_height_mm": 5.0,
        "flat_head_dia_mm": 11.2,
        "nut_across_flats_mm": 8.0,
        "nut_across_corners_mm": 8.8,
        "nut_thickness_mm": 4.7,
        "min_boss_wall_mm": 5.0,
    },
    "M6": {
        "thread_mm": 6.0,
        "clearance_close_mm": 6.4,
        "clearance_medium_mm": 6.6,
        "cap_head_dia_mm": 10.0,
        "cap_head_height_mm": 6.0,
        "flat_head_dia_mm": 13.44,
        "nut_across_flats_mm": 10.0,
        "nut_across_corners_mm": 11.1,
        "nut_thickness_mm": 5.2,
        "min_boss_wall_mm": 6.0,
    },
    "M8": {
        "thread_mm": 8.0,
        "clearance_close_mm": 8.4,
        "clearance_medium_mm": 9.0,
        "cap_head_dia_mm": 13.0,
        "cap_head_height_mm": 8.0,
        "flat_head_dia_mm": 17.92,
        "nut_across_flats_mm": 13.0,
        "nut_across_corners_mm": 14.4,
        "nut_thickness_mm": 6.8,
        "min_boss_wall_mm": 8.0,
    },
}

# Total extra clearance added to an opening for printed-part mating pairs (in mm).
FIT_CLEARANCES: Dict[str, Dict[str, Any]] = {
    "press": {"extra_mm": 0.10, "feel": "driven together once, holds by friction"},
    "snug": {"extra_mm": 0.20, "feel": "slides on by hand, no rattle"},
    "moving": {"extra_mm": 0.30, "feel": "swings or slides freely through travel (hinge floor)"},
    "free": {"extra_mm": 0.50, "feel": "drops in reliably across printers and materials"},
}

# Proven Bambu P2S hardware cavity dimensions (in mm).
HARDWARE_SPECS: Dict[str, Dict[str, Any]] = {
    "cherry_mx": {
        "cutout_x_mm": 14.10,
        "cutout_y_mm": 14.10,
        "snap_lip_mm": 1.50,
        "min_pin_depth_mm": 6.00,
        "dry_fit_cap_radial_gap_mm": 0.60,
        "notes": "Cherry MX / Gateron clicky mechanical switch pocket",
    },
    "magnet_6x3": {
        "shape": "round",
        "nominal_dia_mm": 6.0,
        "thickness_mm": 3.0,
        "press_dia_mm": 6.2,
        "embed_cover_mm": 0.6,
        "min_wall_mm": 1.2,
        "curved_surface_rule": "Measure depth from minimum outer chord across full vertical footprint (r_outer - sagitta), or use a raised flat seating boss.",
    },
    "magnet_8x3": {
        "shape": "round",
        "nominal_dia_mm": 8.0,
        "thickness_mm": 3.0,
        "press_dia_mm": 8.2,
        "embed_cover_mm": 0.6,
        "min_wall_mm": 1.2,
        "curved_surface_rule": "Measure depth from minimum outer chord across full vertical footprint (r_outer - sagitta), or use a raised flat seating boss.",
    },
    "magnet_10x2": {
        "shape": "round",
        "nominal_dia_mm": 10.0,
        "thickness_mm": 2.0,
        "press_dia_mm": 10.2,
        "embed_cover_mm": 0.6,
        "min_wall_mm": 1.2,
        "curved_surface_rule": "Measure depth from minimum outer chord across full vertical footprint (r_outer - sagitta), or use a raised flat seating boss.",
    },
    "magnet_10x5x2": {
        "shape": "bar",
        "length_mm": 10.0,
        "width_mm": 5.0,
        "thickness_mm": 2.0,
        "press_clearance_mm": 0.2,
        "embed_cover_mm": 0.6,
        "min_wall_mm": 1.2,
    },
    "mezuzah_scroll": {
        "min_height_mm": 122.0,
        "width_mm": 16.0,
        "depth_mm": 13.0,
        "arch_deg": 45.0,
        "rear_cover_clearance_mm": 0.20,
        "notes": "Standard 10-12cm parchment klaf with 45-deg vaulted top",
    },
    "keyhole_standard": {
        "head_dia_mm": 9.0,
        "shaft_dia_mm": 4.5,
        "depth_mm": 5.5,
        "slot_length_mm": 10.0,
        "min_surrounding_wall_mm": 3.5,
    },
    "windup_walking_small": {
        "collar_od_mm": 30.0,
        "collar_height_mm": 8.8,
        "dome_lower_od_mm": 27.5,
        "dome_upper_od_mm": 21.0,
        "height_mm": 36.5,
        "key_z_mm": 10.5,
        "key_knob_dia_mm": 9.5,
        "key_axis_when_face_neg_y": "-X",
        "max_shell_weight_g": 20.0,
        "max_shell_height_mm": 52.0,
        "recommended_profile": "simple-block",
        "notes": "Verified jarbins small white clockwork walker; key on character right (-X when face is -Y); shell <=20g and <=52mm tall.",
    },
}


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_json_dict(path: Path, default: Dict[str, Any]) -> Dict[str, Any]:
    if not path.is_file():
        return dict(default)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


def _save_json_dict(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def lookup_spec(category: str, key: Optional[str] = None) -> Dict[str, Any]:
    cat = category.strip().lower()
    tables: Dict[str, Dict[str, Any]] = {
        "fastener": ISO_FASTENERS,
        "fasteners": ISO_FASTENERS,
        "fit": FIT_CLEARANCES,
        "fits": FIT_CLEARANCES,
        "hardware": HARDWARE_SPECS,
    }
    if cat == "all":
        return {
            "fasteners": ISO_FASTENERS,
            "fits": FIT_CLEARANCES,
            "hardware": HARDWARE_SPECS,
        }
    if cat not in tables:
        raise ValueError(f"Unknown lookup category {category!r}; choose from fastener, fit, hardware, all")
    table = tables[cat]
    if key is None:
        return {"category": cat, "entries": table}
    lookup_key = key.strip().upper() if cat in ("fastener", "fasteners") else key.strip().lower()
    if lookup_key not in table:
        raise KeyError(f"No {cat} entry {key!r}; available: {', '.join(sorted(table.keys()))}")
    return {"category": cat, "key": lookup_key, "spec": table[lookup_key]}


def record_measurement(
    ledger_path: Path,
    name: str,
    value_mm: float,
    how: str,
    provisional: bool = False,
    printer: Optional[str] = None,
    material: Optional[str] = None,
    nozzle_mm: Optional[float] = None,
) -> Dict[str, Any]:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Measurement name must be non-empty")
    if not how.strip():
        raise ValueError("Measurement provenance (--how) must be non-empty")
    data = _load_json_dict(ledger_path, {"schema_version": "1.0", "measurements": {}})
    measurements = data.setdefault("measurements", {})
    entry: Dict[str, Any] = {
        "name": clean_name,
        "value_mm": round(float(value_mm), 4),
        "how": how.strip(),
        "provisional": bool(provisional),
        "updated_at": _now_iso(),
    }
    if printer:
        entry["printer"] = printer.strip()
    if material:
        entry["material"] = material.strip().lower()
    if nozzle_mm is not None:
        entry["nozzle_mm"] = round(float(nozzle_mm), 3)
    measurements[clean_name] = entry
    _save_json_dict(ledger_path, data)
    return entry


def get_measurement(ledger_path: Path, name: str) -> Dict[str, Any]:
    data = _load_json_dict(ledger_path, {"schema_version": "1.0", "measurements": {}})
    measurements = data.get("measurements") or {}
    clean_name = name.strip()
    if clean_name not in measurements:
        known = sorted(measurements.keys())
        hint = f"Known measurements: {', '.join(known)}" if known else "No measurements recorded yet."
        raise KeyError(f"Unknown measurement {clean_name!r} in {ledger_path}. Ask or measure it instead of guessing. {hint}")
    return dict(measurements[clean_name])


def list_measurements(ledger_path: Path) -> Dict[str, Any]:
    data = _load_json_dict(ledger_path, {"schema_version": "1.0", "measurements": {}})
    measurements = data.get("measurements") or {}
    return {
        "file": str(ledger_path),
        "count": len(measurements),
        "provisional_count": sum(1 for m in measurements.values() if m.get("provisional")),
        "measurements": measurements,
    }


def material_key(material: str) -> str:
    """Match spool labels to preset keys without dropping the material variant."""
    return "-".join(material.lower().split())


def _history_key(printer: str, material: str, nozzle_mm: float, start_mm: float) -> str:
    return f"{printer.strip().lower()}|{material_key(material)}|{round(float(nozzle_mm), 2):.2f}|{round(float(start_mm), 3):.3f}"


def _canonical_history_key(key: str) -> str:
    parts = key.split("|")
    if len(parts) != 4:
        return key
    parts[1] = material_key(parts[1])
    return "|".join(parts)


def fit_history(path: Path) -> Dict[str, Any]:
    """Read legacy labels and preset keys as one calibration, newest result first."""
    history = _load_json_dict(path, {"entries": {}})
    fits = {}
    for raw_key, entry in history["entries"].items():
        key = _canonical_history_key(raw_key)
        if key not in fits or entry.get("confirmed_at", "") >= fits[key].get("confirmed_at", ""):
            fits[key] = entry
    return fits


def confirm_measurement(
    ledger_path: Path,
    name: str,
    chosen_mm: float,
    printer: str = "P2S",
    material: str = "pla",
    nozzle_mm: float = 0.4,
    history_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Confirm a provisional fit measurement after a printed fit test and store empirical calibration."""
    existing = get_measurement(ledger_path, name)
    material = material_key(material)
    started_at = float(existing["value_mm"])
    chosen = round(float(chosen_mm), 4)
    prior_how = str(existing.get("how", "")).rstrip(", ")
    suffix = f"confirmed by printed fit test on {printer} in {material} ({nozzle_mm:g}mm nozzle)"
    new_how = f"{prior_how}; {suffix}" if prior_how else suffix

    updated = record_measurement(
        ledger_path=ledger_path,
        name=name,
        value_mm=chosen,
        how=new_how,
        provisional=False,
        printer=printer,
        material=material,
        nozzle_mm=nozzle_mm,
    )

    hpath = history_path or DEFAULT_HISTORY_PATH
    hist = _load_json_dict(hpath, {"schema_version": "1.0", "entries": {}})
    entries = hist.setdefault("entries", {})
    key = _history_key(printer, material, nozzle_mm, started_at)
    for old_key in list(entries):
        if old_key != key and _canonical_history_key(old_key) == key:
            del entries[old_key]
    entries[key] = {
        "printer": printer.strip(),
        "material": material,
        "nozzle_mm": round(float(nozzle_mm), 3),
        "start_mm": round(started_at, 4),
        "confirmed_mm": chosen,
        "measurement_name": name.strip(),
        "source_ledger": str(ledger_path.resolve()),
        "confirmed_at": _now_iso(),
    }
    _save_json_dict(hpath, hist)
    return {"measurement": updated, "history_key": key, "history_path": str(hpath)}


def suggest_clearance(
    start_mm: float,
    printer: str = "P2S",
    material: str = "pla",
    nozzle_mm: float = 0.4,
    history_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Look up whether an earlier fit test on this printer/material/nozzle empirically calibrated start_mm."""
    hpath = history_path or DEFAULT_HISTORY_PATH
    entry = fit_history(hpath).get(_history_key(printer, material, nozzle_mm, start_mm))
    if entry is None:
        return {
            "found": False,
            "start_mm": round(float(start_mm), 4),
            "suggested_mm": round(float(start_mm), 4),
            "reason": "No prior empirical fit test recorded for this printer/material/nozzle; using starting table value.",
        }
    return {
        "found": True,
        "start_mm": round(float(start_mm), 4),
        "suggested_mm": entry["confirmed_mm"],
        "from_measurement": entry.get("measurement_name"),
        "confirmed_at": entry.get("confirmed_at"),
        "reason": (
            f"Prior printed fit test on {entry['printer']} ({entry['material']}, {entry['nozzle_mm']}mm nozzle) "
            f"calibrated {start_mm:g}mm -> {entry['confirmed_mm']:g}mm."
        ),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measurement provenance ledger, ISO fastener/fit tables, and empirical tolerance history."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_lkp = sub.add_parser("lookup", help="Look up ISO fastener, printed fit clearance, or proven hardware specs.")
    p_lkp.add_argument("--category", choices=("fastener", "fit", "hardware", "all"), default="all")
    p_lkp.add_argument("--key", default=None, help="Optional entry name (e.g. M3, snug, cherry_mx, magnet_6x3).")

    p_rec = sub.add_parser("record", help="Record a measurement with provenance in measurements.json.")
    p_rec.add_argument("--file", required=True, help="Path to project measurements.json.")
    p_rec.add_argument("--name", required=True, help="Measurement identifier (e.g. peg_clearance).")
    p_rec.add_argument("--mm", type=float, required=True, help="Dimension in mm.")
    p_rec.add_argument("--how", required=True, help="How it was obtained (caliper reading, datasheet, fit table).")
    p_rec.add_argument("--provisional", action="store_true", help="Mark as untested/provisional until confirmed by print.")
    p_rec.add_argument("--printer", default=None)
    p_rec.add_argument("--material", default=None)
    p_rec.add_argument("--nozzle", type=float, default=None)

    p_get = sub.add_parser("get", help="Read a recorded measurement (fails loudly if missing).")
    p_get.add_argument("--file", required=True)
    p_get.add_argument("--name", required=True)

    p_lst = sub.add_parser("list", help="List all recorded measurements in a project ledger.")
    p_lst.add_argument("--file", required=True)

    p_cfm = sub.add_parser("confirm", help="Confirm a provisional measurement from a printed fit test.")
    p_cfm.add_argument("--file", required=True)
    p_cfm.add_argument("--name", required=True)
    p_cfm.add_argument("--chosen-mm", type=float, required=True)
    p_cfm.add_argument("--printer", default=DEFAULT_PRINTER, help="Printer the fit test ran on (default $PANDA_PRINTER or P2S).")
    p_cfm.add_argument("--material", default="pla")
    p_cfm.add_argument("--nozzle", type=float, default=0.4)
    p_cfm.add_argument("--history", default=None, help="Override empirical tolerance_history.json path.")

    p_sug = sub.add_parser("suggest", help="Suggest a calibrated clearance from prior printed fit tests.")
    p_sug.add_argument("--start-mm", type=float, required=True)
    p_sug.add_argument("--printer", default=DEFAULT_PRINTER, help="Printer to look up fit history for (default $PANDA_PRINTER or P2S).")
    p_sug.add_argument("--material", default="pla")
    p_sug.add_argument("--nozzle", type=float, default=0.4)
    p_sug.add_argument("--history", default=None, help="Override empirical tolerance_history.json path.")

    args = parser.parse_args(argv)
    try:
        if args.command == "lookup":
            print(json.dumps(lookup_spec(args.category, args.key), indent=2))
            return 0
        if args.command == "record":
            res = record_measurement(
                Path(args.file),
                args.name,
                args.mm,
                args.how,
                provisional=args.provisional,
                printer=args.printer,
                material=args.material,
                nozzle_mm=args.nozzle,
            )
            print(json.dumps(res, indent=2))
            return 0
        if args.command == "get":
            print(json.dumps(get_measurement(Path(args.file), args.name), indent=2))
            return 0
        if args.command == "list":
            print(json.dumps(list_measurements(Path(args.file)), indent=2))
            return 0
        if args.command == "confirm":
            res = confirm_measurement(
                Path(args.file),
                args.name,
                args.chosen_mm,
                printer=args.printer,
                material=args.material,
                nozzle_mm=args.nozzle,
                history_path=Path(args.history) if args.history else None,
            )
            print(json.dumps(res, indent=2))
            return 0
        if args.command == "suggest":
            res = suggest_clearance(
                args.start_mm,
                printer=args.printer,
                material=args.material,
                nozzle_mm=args.nozzle,
                history_path=Path(args.history) if args.history else None,
            )
            print(json.dumps(res, indent=2))
            return 0
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, indent=2))
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
