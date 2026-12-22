#!/usr/bin/env python3
"""Register local printers and inspect private workshop evidence without syncing it."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import bambu_hardware
import bambu_hms
import bambu_log
import bambu_measurements
import bambu_preflight
import bambu_printers
import bambu_spools


def _home() -> Path:
    return Path(os.environ.get("PPP_HOME") or Path.home() / ".panda-panda-panda")


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _registry() -> Dict[str, Any]:
    path = _home() / "workshop.json"
    if not path.exists():
        return {"printers": [], "selected": None}
    registry = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(registry, dict) or not isinstance(registry.get("printers"), list):
        raise ValueError("Invalid workshop registry")
    return registry


def _by_alias(registry: Dict[str, Any], alias: str) -> Dict[str, Any]:
    for printer in registry["printers"]:
        if printer["alias"].casefold() == alias.strip().casefold():
            return printer
    raise ValueError(f"No registered printer with alias {alias!r}")


def _save_preference(args: argparse.Namespace) -> Dict[str, Any]:
    path = _home() / "workshop.json"
    with bambu_hardware._inventory_lock(path):
        registry = _registry()
        alias = args.alias.strip()
        if args.command == "register":
            if not alias or any(p["alias"].casefold() == alias.casefold() for p in registry["printers"]):
                raise ValueError("Choose a non-empty, unused printer alias.")
            profile = bambu_printers.get_printer(args.printer, args.nozzle)
            printer = {
                "printer_id": uuid.uuid4().hex, "alias": alias, "printer": profile.key,
                "nozzle_mm": profile.nozzle_mm if args.nozzle else None, "registered_at": _now(),
            }
            registry["printers"].append(printer)
        else:
            printer = _by_alias(registry, alias)
            registry["selected"] = printer["printer_id"]
        bambu_hardware.save_inventory(path, registry)
    return {"verdict": "OK", "printer": printer}


def _target(registry: Dict[str, Any], alias: Optional[str]) -> Optional[Dict[str, Any]]:
    if alias is not None:
        printer = _by_alias(registry, alias)
    elif registry.get("selected"):
        printer = next((p for p in registry["printers"] if p["printer_id"] == registry["selected"]), None)
        if not printer:
            raise ValueError("Selected printer no longer registered. Select a printer by alias.")
    else:
        return None
    profile = bambu_printers.get_printer(printer["printer"], printer["nozzle_mm"])
    capabilities = bambu_printers.describe(profile)
    # The bundled template diameter isn't an observation of the installed nozzle.
    capabilities.pop("nozzle_mm")
    return {**printer, "source": "registration", "profile": capabilities, "profile_source": "catalog"}


def _status(live: bool, host: Optional[str], status_file: Optional[Path]) -> Dict[str, Any]:
    if live and status_file is not None:
        raise ValueError("Choose --live or --status-file, not both.")
    if host and not live:
        raise ValueError("--host requires --live.")
    if not live and status_file is None:
        return {"source": "not_requested", "observed_at": None, "observed_printer": None}
    source = "live" if live else "file"
    try:
        if live:
            status = bambu_preflight.fetch_status(host_override=host)
            observed_at = _now()
        else:
            raw = json.loads(Path(status_file).read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("Expected a printer status object.")
            observed_at = raw.get("observed_at") or raw.get("captured_at")
            status = raw if "ams_slots" in raw else bambu_preflight.normalize_printer_status(raw)
        # A saved profile may have been set by a flag or an environment variable.
        observed = bambu_printers.printer_from_model((status.get("printer") or {}).get("model"))
        return {**status, "source": source, "observed_at": observed_at,
                "observed_printer": observed.key if observed else None}
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        return {"source": source, "observed_at": None, "observed_printer": None, "error": str(exc)}


def _filament(printer_id: Optional[str], status: Dict[str, Any]) -> Dict[str, Any]:
    data, exists = bambu_spools.load_inventory(bambu_spools.default_inventory_path())
    bays = data.get("printer_bays", {}).get(printer_id, {})
    spools = [bambu_spools._enrich_spool(sp) for sp in data["spools"]]
    loaded, unassigned, _, diagnostics = bambu_spools._resolve_ams_state(
        spools, bays, status, allow_manual_match=False,
    )
    unknown = bambu_spools.unknown_location_ids(data, spools)
    for spool, raw in zip(spools, data["spools"]):
        if spool["status"] == "ordered" or spool["level"] == "empty":
            spool["location"] = spool["level"]
        elif spool["loaded_in_slots"]:
            spool["location"] = "loaded"
        else:
            spool["location"] = "unknown" if spool["id"] in unknown else "shelf"
        spool["sources"] = {
            field: "inventory" if field in raw else "catalog" if spool["catalog_id"] else "unknown"
            for field in ("material", "hex", "name")
        }
        if spool["sources"]["material"] == "unknown":
            spool["material"] = None
        spool["qty"] = raw.get("qty")
        spool.setdefault("remain_grams", None)
        spool.setdefault("remain_source", None)
        spool["remain_observed_at"] = None
        if spool["loaded_in_slots"]:
            # Do not pass a saved inventory estimate off as a current bay reading.
            if None in spool["loaded_slot_remains"]:
                spool["remain_grams"] = spool["total_remain_grams"] = spool["remain_pct"] = None
                spool["remain_source"] = None
                spool["level"] = "unknown"
            else:
                spool["remain_observed_at"] = status.get("observed_at")
        elif spool["remain_source"] == "estimated":
            spool["remain_observed_at"] = raw.get("last_usage_date")
    for slot in loaded:
        slot["observed_at"] = status.get("observed_at")
        slot["source"] = status["source"]
        memory = bays.get(slot["label"], {})
        if slot["resolution_source"] in ("pinned", "bay_memory"):
            slot["assigned_at"] = memory.get("pinned_date" if memory.get("pinned") else "last_verified_date")
        slot["confidence"] = "verified" if slot["rfid_verified"] else "confirm"
    return {
        "source": "spool_inventory", "exists": exists, "updated": data.get("updated") if exists else None,
        "spools": spools, "loaded_slots": loaded, "unassigned_slots": unassigned,
        "unknown_location_ids": unknown, "bay_state": bays, "bay_diagnostics": diagnostics,
    }


def _hardware() -> Dict[str, Any]:
    data, exists = bambu_hardware.load_inventory(bambu_hardware.default_inventory_path())
    parts = []
    for raw in data["parts"]:
        part = bambu_hardware._enrich_part(raw)
        part.setdefault("qty", None)
        part["cad_sources"] = {
            key: "inventory_override" if key in raw.get("cad_spec", {}) else "catalog"
            for key in part["cad_spec"]
        }
        parts.append(part)
    return {
        "source": "hardware_inventory", "exists": exists, "updated": data.get("updated") if exists else None,
        "parts": parts,
    }


def _dimensions(path: Optional[Path], printer: Optional[str], material: Optional[str],
                nozzle: Optional[str]) -> Dict[str, Any]:
    def applies(entry: Dict[str, Any]) -> bool:
        if entry.get("printer"):
            profile = bambu_printers.printer_from_model(entry["printer"])
            if not profile or profile.key != printer:
                return False
        if entry.get("material") and entry["material"].strip().lower() != material:
            return False
        return entry.get("nozzle_mm") is None or bambu_printers.normalize_nozzle(entry["nozzle_mm"]) == nozzle

    measurements = bambu_measurements.list_measurements(path) if path else {"measurements": {}}
    measurements["exists"] = path.is_file() if path else None
    for entry in measurements["measurements"].values():
        entry["applicable"] = applies(entry)
    history = _home() / "data" / "tolerance_history.json"
    records = bambu_measurements._load_json_dict(history, {"entries": {}})
    fits = [entry for entry in records["entries"].values()
            if entry.get("printer") and entry.get("material") and entry.get("nozzle_mm") and applies(entry)]
    return {
        "measurements": measurements,
        "fits": {"source": "tolerance_history", "exists": history.is_file(), "entries": fits},
    }


def snapshot(*, target: Optional[str] = None, material: Optional[str] = None,
             measurements: Optional[Path] = None, live: bool = False, host: Optional[str] = None,
             status_file: Optional[Path] = None) -> Dict[str, Any]:
    """Read private evidence only. Never return this object directly to a chat."""
    registry = _registry()
    selected = _target(registry, target)
    printer = selected["printer"] if selected else None
    nozzle = selected["nozzle_mm"] if selected else None
    material = material.strip().lower() if material else None
    status = _status(live, host, status_file)
    reconcile = bool(printer and status["source"] != "not_requested" and status["observed_printer"] != printer)
    spools = _filament(selected["printer_id"] if selected else None, {} if reconcile else status)
    log = bambu_log.query_log(bambu_log.default_log_path(), printer=printer, material=material)
    drying = []
    for slot in spools["loaded_slots"]:
        if bambu_hms._normalize_material_key(slot["material"]) not in bambu_hms.MATERIAL_DRYING_PROFILES:
            continue
        unit = next((u for u in status.get("ams_units", []) if slot["slot"] in u.get("slots", [])), {})
        plan = bambu_hms.plan_drying(slot["material"], unit.get("type", "external"), status["observed_printer"])
        drying.append({"slot": slot["label"], **plan})
    return {
        "private": True, "generated_at": _now(), "printers": registry["printers"], "target": selected,
        "material": material, "status": status, "reconciliation_required": reconcile,
        "spools": spools, "hardware": _hardware(), "tools": bambu_preflight.run_doctor(),
        "print_log": log, "drying": drying, **_dimensions(measurements, printer, material, nozzle),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    register = sub.add_parser("register", help="Register a local alias and print preferences; no device discovery.")
    register.add_argument("--alias", required=True)
    register.add_argument("--printer", required=True, help=", ".join(sorted(bambu_printers.PRINTERS)))
    register.add_argument("--nozzle", help="Requested nozzle diameter in mm.")
    select = sub.add_parser("select", help="Save the preferred printer alias.")
    select.add_argument("--alias", required=True)
    inspect = sub.add_parser("inspect", help="Read private workshop data. Offline unless --live is given.")
    inspect.add_argument("--target", help="Registered alias for this read only.")
    inspect.add_argument("--material", help="Material for matching fit history and print outcomes.")
    inspect.add_argument("--measurements", type=Path, help="Project measurements.json.")
    source = inspect.add_mutually_exclusive_group()
    source.add_argument("--live", action="store_true", help="Request printer status now.")
    source.add_argument("--status-file", type=Path, help="Read saved raw or normalized printer status offline.")
    inspect.add_argument("--host", help="Printer host for --live.")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "inspect":
            result = snapshot(target=args.target, material=args.material, measurements=args.measurements,
                              live=args.live, host=args.host, status_file=args.status_file)
        else:
            result = _save_preference(args)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"verdict": "ERROR", "error": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
