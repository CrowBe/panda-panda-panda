#!/usr/bin/env python3
"""Register printers, inspect private evidence or preview a shareable workshop brief."""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import re
import subprocess
import sys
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
    unknown_ids = set(unknown)
    # Only a matching observation on this printer accounts for a remembered bay.
    observed = {(sp["id"], label) for sp in spools for label in sp["loaded_in_slots"]}
    other_bays = {entry.get("spool_id") for entry in (data.get("bay_state") or {}).values()}
    for machine, slots in data.get("printer_bays", {}).items():
        for label, entry in slots.items():
            if machine != printer_id or (entry.get("spool_id"), label) not in observed:
                other_bays.add(entry.get("spool_id"))
    for spool, raw in zip(spools, data["spools"]):
        if spool["status"] == "ordered" or spool["level"] == "empty":
            spool["location"] = spool["level"]
        elif spool["loaded_in_slots"]:
            spool["location"] = "loaded"
        else:
            spool["location"] = "unknown" if spool["id"] in unknown_ids else "shelf"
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
            uncertain = spool["id"] in other_bays or raw.get("last_seen_slots") or raw.get("last_seen_slot")
            spool["backup_location"] = "unknown" if uncertain else "shelf"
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
        if entry.get("material") and bambu_measurements.material_key(entry["material"]) != material:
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
    material = bambu_measurements.material_key(material) if material else None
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


# Only controlled vocabulary, never user labels, notes, paths or error messages.
_MATERIALS = {key: key.upper() for key in bambu_hms.MATERIAL_DRYING_PROFILES}
_MATERIALS.update({bambu_measurements.material_key(s["material"]): s["material"] for s in bambu_spools.SPOOL_CATALOG.values()})
_COLORS = {"#FFFDD0": "Cream", "#FFFFF0": "Ivory", "#F5F5DC": "Beige", "#FFA500": "Orange"}
_COLORS.update({s["hex"]: s["name"] for s in bambu_spools.SPOOL_CATALOG.values()})
_DIMENSIONS = ("clearance", "diameter", "width", "height", "depth", "thickness", "puck_diameter",
               "magnet_diameter", "magnet_thickness", "magnet_clearance", "peg_diameter", "bore_diameter")
_FIXES = {
    r"(?:added )?(?:[0-9]{1,2} ?mm )?(?:outer )?brim": "Added brim",
    r"cleaned (?:textured )?(?:pei )?plate": "Cleaned plate",
    r"dried filament": "Dried filament",
    r"increased clearance": "Increased clearance",
}


def _number(value: Any) -> Optional[float]:
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _date(value: Any) -> Optional[str]:
    if isinstance(value, str):
        try:
            return datetime.datetime.fromisoformat(value.removesuffix("Z")).date().isoformat()
        except ValueError:
            pass
    return None


def _age(date: Optional[str], today: str) -> str:
    if not date or date > today:
        return "unknown"
    return "today" if date == today else "stale"


def _palette(stock: dict, today: str) -> List[dict]:
    rows = []
    # Report each seated spool once, including slots absent from the ledger.
    for item in stock["loaded_slots"] + stock["spools"]:
        if item.get("loaded_in_slots"):
            remaining = (item["qty"] or 0) - len(item["loaded_in_slots"])
            if remaining <= 0:
                continue
            # The bay's weight and timestamp say nothing about unopened backups.
            item = dict(item, location=item["backup_location"], qty=remaining, remain_grams=None,
                        remain_source=None, remain_observed_at=None)
        loaded = "loaded_in_slots" not in item
        observed = _date(item.get("observed_at" if loaded else "remain_observed_at"))
        source = item["source"] if loaded else "inventory"
        if not loaded and item.get("remain_source") in ("manual", "estimated"):
            source = item["remain_source"]
        rows.append({
            "id": f"spool-{len(rows) + 1}", "location": "loaded" if loaded else item["location"],
            "material": _MATERIALS.get(bambu_measurements.material_key(str(item.get("material")))),
            "color": _COLORS.get(item["hex"]), "hex": item["hex"],
            "qty": 1 if loaded else item["qty"], "grams": item.get("remain_grams"),
            "source": source, "confidence": item["confidence"] if loaded else "confirm",
            "observed": observed, "age": _age(observed, today),
        })
    return rows


def _brief(reading: dict, args: argparse.Namespace) -> dict:
    selected = reading["target"]
    profile = selected["profile"]
    target = {k: profile[k] for k in ("key", "name", "bed_mm", "bed_exclude_zones", "enclosed")}
    nozzle = bambu_printers.normalize_nozzle(selected["nozzle_mm"]) if selected["nozzle_mm"] else None
    target["requested_nozzle_mm"] = nozzle
    if len(profile["nozzles"]) > 1:
        target["all_nozzle_reach_mm"] = profile["all_nozzle_reach_mm"]
        target["excluded_materials"] = {n["label"]: n["unprintable_materials"] for n in profile["nozzles"]}
    material = _MATERIALS.get(reading["material"])
    today = reading["generated_at"][:10]
    questions = []
    rules = ["Check the oriented footprint including brims, spacing and keepouts. This is not print approval."]
    result = {
        "schema_version": 1, "generated_at": reading["generated_at"], "project": args.project,
        "target": target, "material": material, "guidance": rules, "questions": questions,
        "notice": "Review before sharing. Shared copies cannot be recalled. Omitted facts are unknown.",
    }
    if not target["requested_nozzle_mm"]:
        questions.append("Which nozzle diameter is installed?")
    if reading["reconciliation_required"]:
        questions.append("Printer status unavailable or model mismatch. Can you verify the target and refresh?")
    if args.project == "assembly":
        questions.append("What are the mating dimensions, desired fit and travel at each joint?")
        rules.extend([
            "List each part and quantity, including duplicates. Dimension both sides of each joint from one datum.",
            "Orient each piece for printing and include tabs in its footprint. Key mating parts to prevent reversal.",
            "Keep hardware pockets at actual size when scaling. Check assembled collisions, motion and tool access.",
            "Test uncertain clearances on a stepped coupon. Plan insert pauses and dry-fit in order before gluing.",
        ])
    elif args.project == "relief":
        rules.append("For HueForge, preview the layer blends at 0.08 mm with 100% aligned rectilinear infill.")
    else:
        questions.append("What envelope must the part fit and which interfaces need caliper measurements?")

    if "filament" in args.include:
        stock = reading["spools"]
        result["filament"] = _palette(stock, today)
        if not stock["exists"]:
            questions.append("No spool ledger. What is on the shelf?")
        if reading["status"]["source"] == "not_requested" or stock["unassigned_slots"]:
            questions.append("Which spools are actually loaded? Confirm any unassigned slots.")
        rules.append("Prefer confirmed loaded colors. Flag shelf swaps; exclude ordered, empty or zero-gram spools. "
                     "Recheck stale or unknown amounts before relying on them.")
    if "hardware" in args.include:
        stock = reading["hardware"]
        updated = _date(stock["updated"])
        if not stock["exists"]:
            questions.append("No hardware ledger. Which parts are on hand?")
        result["hardware"] = []
        for i, part in enumerate(stock["parts"], 1):
            catalog = bambu_hardware.HARDWARE_CATALOG.get(bambu_hardware.resolve_catalog_id(part["id"]), {})
            result["hardware"].append({
                "id": f"part-{i}", "name": catalog.get("name", "Custom part"), "status": part["status"],
                "qty": _number(part["qty"]), "inventory_updated": updated, "age": _age(updated, today),
            })
            if catalog.get("category") == "magnetic":
                questions.append(f"If using part-{i}, what are the measured magnet diameter and thickness in mm?")
        rules.append("Ordered parts are unavailable until received. Catalog sizes are nominal; verify with calipers.")
    if args.measurements:
        result["measurements"] = [
            {"name": name, "value_mm": _number(m["value_mm"]), "provisional": bool(m.get("provisional")),
             "updated": _date(m.get("updated_at"))}
            for name, m in reading["measurements"]["measurements"].items() if name in _DIMENSIONS and m["applicable"]
        ]
    if "history" in args.include:
        result["fits"] = [
            {"name": fit["measurement_name"], "confirmed_mm": _number(fit["confirmed_mm"]),
             "confirmed": _date(fit.get("confirmed_at"))}
            for fit in reading["fits"]["entries"] if material and fit.get("measurement_name") in _DIMENSIONS
        ]
        fixes = set()
        for entry in reading["print_log"]["entries"]:
            variants = (bambu_measurements.material_key(str(m)) for m in entry.get("materials") or [])
            if not material or reading["material"] not in variants:
                continue
            if entry.get("nozzle_mm") and str(entry["nozzle_mm"]) != nozzle:
                continue
            for action in str(entry.get("fix_applied")).lower().split(" and "):
                fixes.update(label for pattern, label in _FIXES.items() if re.fullmatch(pattern, action))
        result["fixes"] = sorted(fixes)
        if fixes:
            rules.append("Logged fixes are past actions, not proof that they worked for this design.")
    return result


def _markdown(data: dict) -> str:
    target = data["target"]
    bed = " × ".join(f"{n:g}" for n in target["bed_mm"])
    lines = [f"# Panda workshop · {data['project']} · {data['generated_at']}", "", data["notice"], "",
             f"**{target['name']}** ({target['key']}) · bed {bed} mm · {'enclosed' if target['enclosed'] else 'open'}",
             f"Requested nozzle (mm): {target['requested_nozzle_mm'] or 'unknown'} · Material: {data['material'] or 'unknown'}",
             f"Keepouts (mm): {target['bed_exclude_zones'] or 'none'}"]
    if "all_nozzle_reach_mm" in target:
        lines.extend([f"Shared reach (mm): {target['all_nozzle_reach_mm']}",
                      f"Excluded materials by nozzle: {target['excluded_materials']}"])
    for section in ("filament", "hardware", "measurements", "fits", "fixes", "questions", "guidance"):
        if section not in data:
            continue
        lines.extend(["", f"## {section.title()}"])
        for row in data[section] or ["None reported"]:
            if isinstance(row, dict):
                row = " · ".join(f"{k.replace('_', ' ')}: {v if v is not None else 'unknown'}" for k, v in row.items())
            lines.append(f"- {row}")
    return "\n".join(lines) + "\n"


def _snapshot_from_args(args: argparse.Namespace) -> dict:
    return snapshot(target=args.target, material=args.material, measurements=args.measurements,
                    live=args.live, host=args.host, status_file=args.status_file)


def _review(args: argparse.Namespace) -> int:
    while True:
        try:
            reading = _snapshot_from_args(args)
            if not reading["target"]:
                print("Register a printer and choose it with --target or select.", file=sys.stderr)
                return 2
            data = _brief(reading, args)
            md = _markdown(data)
            raw = json.dumps(data, indent=2, allow_nan=False) + "\n"
        except (OSError, ValueError, KeyError, AttributeError, TypeError, OverflowError):
            # Inventory and CLI errors can contain paths, device IDs and arbitrary nested text.
            print("Cannot read workshop. Check the alias and inputs locally with inspect.", file=sys.stderr)
            return 2
        preview = raw if args.json else md
        if args.save:
            print(preview, file=sys.stderr)
            print("Save both files, copy to stdout, refresh or cancel? [save/copy/refresh/cancel] ",
                  end="", file=sys.stderr, flush=True)
            try:
                action = input().strip().lower()
            except EOFError:
                return 0
            if action == "refresh":
                continue
            if action == "save":
                try:
                    args.save.mkdir(mode=0o700)
                    (args.save / "brief.md").write_text(md, encoding="utf-8")
                    (args.save / "brief.json").write_text(raw, encoding="utf-8")
                except OSError:
                    print("Save failed. Choose a new directory under a writable folder.", file=sys.stderr)
                    return 2
                print("Saved brief.md and brief.json.", file=sys.stderr)
                return 0
            if action != "copy":
                return 0
        print(preview, end="")
        return 0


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
    brief = sub.add_parser("brief", help="Preview selected facts for a chat. Offline unless --live is given.")
    for reader in (inspect, brief):
        reader.add_argument("--target", help="Registered alias for this read only.")
        reader.add_argument("--material", help="Material for matching fit history and print outcomes.")
        reader.add_argument("--measurements", type=Path, help="Include project measurements from this JSON file.")
        source = reader.add_mutually_exclusive_group()
        source.add_argument("--live", action="store_true", help="Request printer status now.")
        source.add_argument("--status-file", type=Path, help="Read saved raw or normalized printer status offline.")
        reader.add_argument("--host", help="Printer host for --live.")
    brief.add_argument("--project", choices=("part", "assembly", "relief"), default="part")
    brief.add_argument("--include", nargs="+", choices=("filament", "hardware", "history"), default=[])
    brief.add_argument("--json", action="store_true", help="Preview JSON instead of Markdown.")
    brief.add_argument("--save", type=Path, metavar="NEW_DIR", help="Review before saving Markdown and JSON together.")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "brief":
        return _review(args)
    try:
        if args.command == "inspect":
            result = _snapshot_from_args(args)
        else:
            result = _save_preference(args)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"verdict": "ERROR", "error": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
