#!/usr/bin/env python3
"""Pure-stdlib maker hardware catalog, local drawer inventory, CAD pocket specs, and build suggester."""

from __future__ import annotations

import argparse
import copy
import datetime
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

if __package__:
    from .bambu_measurements import HARDWARE_SPECS
else:
    from bambu_measurements import HARDWARE_SPECS


VALID_STATUSES = ("on_hand", "ordered")


def _magnet_spec(key: str) -> Dict[str, float]:
    """Use the same diameter and cover as lookup, and the depth of cad_lib.magnet_pocket."""
    spec = HARDWARE_SPECS[key]
    return {
        "diameter_mm": spec["nominal_dia_mm"],
        "height_mm": spec["thickness_mm"],
        "pocket_diameter_mm": spec["press_dia_mm"],
        "pocket_depth_mm": round(spec["thickness_mm"] + 0.15, 3),
        "embed_cover_mm": spec["embed_cover_mm"],
        "min_wall_mm": spec["min_wall_mm"],
    }


# Dimensions in mm. Check supplier-specific parts against the actual hardware.
HARDWARE_CATALOG: Dict[str, Dict[str, Any]] = {
    "mx_switch_outemu_blue": {
        "id": "mx_switch_outemu_blue",
        "name": "Cherry / OUTEMU MX Mechanical Keyboard Switches",
        "category": "tactile",
        "typical_price_usd": 10.0,
        "typical_pack": "20-35 pcs",
        "install_method": "dry_snap_fit",
        "pause_at_layer": False,
        "glue_policy": "never_glue_switch_or_stem",
        "tags": ["clicker", "fidget", "button", "plaque", "keycap", "boop", "tactile"],
        "cad_spec": {
            "cutout_mm": [14.1, 14.1],
            "plate_thickness_mm": 1.5,
            "stem_cross_mm": [4.1, 1.35],
            "clearance_mm": 0.15,
            "min_under_clearance_mm": HARDWARE_SPECS["cherry_mx"]["min_pin_depth_mm"],
        },
        "ideas": [
            "Boop wall clicker plaques",
            "Custom character keycap fidgets",
            "Desk confirmation / good-luck clicker buttons",
        ],
    },
    "magnets_6x3": {
        "id": "magnets_6x3",
        "name": "6x3 mm Neodymium Disc Magnets (N52)",
        "category": "magnetic",
        "typical_price_usd": 8.0,
        "typical_pack": "60-100 pcs",
        "install_method": "pause_embed_or_press_fit",
        "pause_at_layer": True,
        "glue_policy": "optional_gel_ca_for_open_pockets",
        "tags": ["magnet", "fridge", "slider", "plaque", "tracker", "label", "storage"],
        "cad_spec": _magnet_spec("magnet_6x3"),
        "ideas": [
            "Fridge-mounted feeding tracker or chore slider",
            "Magnetic labels for storage bins",
        ],
    },
    "magnets_8x3": {
        "id": "magnets_8x3",
        "name": "8x3 mm Neodymium Disc Magnets (N52)",
        "category": "magnetic",
        "typical_price_usd": 9.0,
        "typical_pack": "50-80 pcs",
        "install_method": "pause_embed_or_press_fit",
        "pause_at_layer": True,
        "glue_policy": "optional_gel_ca_for_open_pockets",
        "tags": ["magnet", "fridge", "heavy", "mount", "plaque", "holder"],
        "cad_spec": _magnet_spec("magnet_8x3"),
        "ideas": [
            "Heavy-duty fridge plaques and tool holders",
            "Snap-together multi-piece display frames",
        ],
    },
    "nfc_ntag215_25mm": {
        "id": "nfc_ntag215_25mm",
        "name": "25 mm NTAG215 White NFC Coin Stickers",
        "category": "smart",
        "typical_price_usd": 10.0,
        "typical_pack": "30-50 pcs",
        "install_method": "pause_embed",
        "pause_at_layer": True,
        "glue_policy": "self_adhesive_inside_cavity",
        "tags": ["nfc", "smart", "amiibo", "phone", "tap", "base", "music", "wifi", "coaster", "tracker"],
        "cad_spec": {
            "diameter_mm": 25.0,
            "thickness_mm": 0.5,
            "pocket_diameter_mm": 26.0,
            "pocket_depth_mm": 0.8,
            "pause_cover_layers": 2,
        },
        "ideas": [
            "Tap-to-play character bases (theme music or amiibo)",
            "Tap-to-log pet feeding tracker shortcut",
            "Guest Wi-Fi tap coaster",
        ],
    },
    "bearings_608_2rs": {
        "id": "bearings_608_2rs",
        "name": "608-2RS Skateboard Ball Bearings (8x22x7 mm)",
        "category": "motion",
        "typical_price_usd": 7.0,
        "typical_pack": "20 pcs",
        "install_method": "press_fit",
        "pause_at_layer": False,
        "glue_policy": "dry_press_fit_no_glue_in_races",
        "tags": ["bearing", "spinner", "fidget", "turntable", "wheel", "car", "racer", "spin", "gyro"],
        "cad_spec": {
            "od_mm": 22.0,
            "id_mm": 8.0,
            "width_mm": 7.0,
            "press_fit_bore_mm": 22.15,
            "axle_pin_od_mm": 7.85,
        },
        "ideas": [
            "Custom multi-color fidget spinners",
            "Rotating trophy and figurine display turntables",
            "Fast free-rolling gravity ramp racers",
            "Spinning family chore or game prize wheel",
        ],
    },
    "led_lamp_kit_001_rgb": {
        "id": "led_lamp_kit_001_rgb",
        "name": "LED Lamp Kit 001 / 5V USB RGB Puck Light",
        "category": "lighting",
        "typical_price_usd": 17.0,
        "typical_pack": "1-3 pcs",
        "install_method": "drop_in_socket",
        "pause_at_layer": False,
        "glue_policy": "dry_removable_service_bay",
        "tags": ["led", "light", "lamp", "nightlight", "lightbox", "lithophane", "glow", "aura", "pedestal"],
        "cad_spec": {
            "measure_before_print": True,
            "puck_diameter_mm": 59.5,
            "puck_height_mm": 8.5,
            "socket_diameter_mm": 60.2,
            "usb_cord_notch_mm": [6.5, 6.5],
            "diffuser_face_mm": [1.2, 2.0],
        },
        "ideas": [
            "Backlit stained-glass pet or family HueForge nightlight",
            "Glowing RGB aura pedestal for collectible figures",
            "Color-changing kids bedroom lightbox",
        ],
    },
    "bobble_springs_35x25": {
        "id": "bobble_springs_35x25",
        "name": "Double-Sided Metal Bobblehead Wobble Springs (35x25 mm)",
        "category": "motion",
        "typical_price_usd": 9.0,
        "typical_pack": "10 pcs",
        "install_method": "socket_and_gel_ca",
        "pause_at_layer": False,
        "glue_policy": "gel_ca_on_flat_end_plates_only",
        "tags": ["bobblehead", "spring", "dog", "figurine", "toy", "wobble", "desk", "dashboard"],
        "cad_spec": {
            "height_mm": 34.8,
            "base_diameter_mm": 25.4,
            "socket_diameter_mm": 26.0,
            "socket_depth_mm": 2.5,
        },
        "ideas": [
            "Real steel-spring pet bobblehead desk buddy",
            "Collectible sports or game character bobbleheads",
        ],
    },
    "bobble_springs_15x11": {
        "id": "bobble_springs_15x11",
        "name": "Mini Metal Bobblehead Spiral Springs (15x11 mm)",
        "category": "motion",
        "typical_price_usd": 8.0,
        "typical_pack": "10 pcs",
        "install_method": "socket_and_gel_ca",
        "pause_at_layer": False,
        "glue_policy": "gel_ca_on_flat_end_plates_only",
        "tags": ["bobblehead", "spring", "mini", "figurine", "toy", "wobble"],
        "cad_spec": {
            "height_mm": 15.0,
            "base_diameter_mm": 11.0,
            "socket_diameter_mm": 11.5,
            "socket_depth_mm": 2.0,
        },
        "ideas": [
            "Compact mini bobblehead figurines",
            "Spring-mounted nodding toppers",
        ],
    },
    "pullback_motor_technic": {
        "id": "pullback_motor_technic",
        "name": "Technic-Footprint Pull-Back Car Motor Block + Cross-Axle",
        "category": "vehicles",
        "typical_price_usd": 13.0,
        "typical_pack": "4 pcs",
        "install_method": "snap_in_belly_bay",
        "pause_at_layer": False,
        "glue_policy": "dry_removable_for_shell_swaps",
        "tags": ["car", "kart", "racer", "truck", "vehicle", "pullback", "motor", "boys", "toy", "sonic"],
        "cad_spec": {
            "measure_before_print": True,
            "block_mm": [48.0, 24.0, 28.0],
            "stud_pitch_mm": 8.0,
            "axle_type": "technic_cross_4.8mm",
            "shell_bay_clearance_mm": 0.35,
        },
        "ideas": [
            "Swappable custom pull-back race car shells",
            "Pull-back Sonic off-road kart or monster truck",
            "Stunt ramp pull-back trucks",
        ],
    },
    "technic_rubber_wheels_62x20": {
        "id": "technic_rubber_wheels_62x20",
        "name": "62x20 mm Technic Rubber Tire & Rim Set",
        "category": "vehicles",
        "typical_price_usd": 14.0,
        "typical_pack": "8 pcs",
        "install_method": "cross_axle_press_fit",
        "pause_at_layer": False,
        "glue_policy": "dry_removable",
        "tags": ["wheel", "tire", "rubber", "car", "truck", "buggy", "monster", "kart", "vehicle"],
        "cad_spec": {
            "measure_before_print": True,
            "tire_od_mm": 62.0,
            "tire_width_mm": 20.0,
            "rim_od_mm": 43.2,
            "axle_type": "technic_cross_4.8mm",
        },
        "ideas": [
            "Chunky off-road monster trucks and buggies",
            "High-grip hardwood pull-back racers",
        ],
    },
    "windup_walking_small": {
        "id": "windup_walking_small",
        "name": "Small Wind-Up Clockwork Walking Toy Mechanisms",
        "category": "motion",
        "typical_price_usd": 15.0,
        "typical_pack": "12 pcs",
        "install_method": "snap_on_shell",
        "pause_at_layer": False,
        "glue_policy": "dry_snap_or_light_gel_ca_on_housing_only",
        "tags": ["windup", "walking", "clockwork", "robot", "dog", "toy", "waddle"],
        "cad_spec": {
            "measure_before_print": True,
            "collar_od_mm": 30.0,
            "collar_height_mm": 8.8,
            "dome_od_mm": [27.5, 21.0],
            "height_mm": 36.5,
            "key_z_mm": 10.5,
            "key_knob_dia_mm": 9.5,
            "key_side_when_facing_forward": "character_right_viewers_left",
            "key_axis_when_face_neg_y": "-X",
            "max_shell_weight_g": 20.0,
            "max_shell_height_mm": 52.0,
            "recommended_wall_loops": 2,
            "recommended_infill": "lightning_5pct",
            "recommended_profile": "simple-block",
            "note": (
                "Verified jarbins reference dimensions above; non-jarbins brands vary so measure with calipers before printing. "
                "Forward walking puts the side key on the character's right / viewer's left (-X when facing -Y). "
                "Keep shell <=20g and <=52mm tall with 2 wall loops, 5% lightning infill, internal friction ribs, "
                "and a flat stepped-ring top dome contact stop."
            ),
        },
        "ideas": [
            "Waddling wind-up pet or animal shells",
            "Walking mini robots and monsters",
        ],
    },
}

CATALOG_ALIASES: Dict[str, str] = {
    "cherry_mx": "mx_switch_outemu_blue",
    "mx_switch": "mx_switch_outemu_blue",
    "clicker": "mx_switch_outemu_blue",
    "magnet_6x3": "magnets_6x3",
    "magnet_8x3": "magnets_8x3",
    "nfc": "nfc_ntag215_25mm",
    "ntag215": "nfc_ntag215_25mm",
    "608": "bearings_608_2rs",
    "bearing_608": "bearings_608_2rs",
    "led_001": "led_lamp_kit_001_rgb",
    "led_puck": "led_lamp_kit_001_rgb",
    "bobble_springs_hngson_35x25": "bobble_springs_35x25",
    "bobble_spring": "bobble_springs_35x25",
    "pullback": "pullback_motor_technic",
    "pullback_motor": "pullback_motor_technic",
    "wheels_62x20": "technic_rubber_wheels_62x20",
    "windup": "windup_walking_small",
}

STARTER_BUNDLE_IDS = (
    "mx_switch_outemu_blue",
    "magnets_6x3",
    "nfc_ntag215_25mm",
    "bearings_608_2rs",
    "led_lamp_kit_001_rgb",
)


class HardwareError(ValueError):
    """Domain validation error rendered as clean JSON on stdout/stderr."""


def default_inventory_path() -> Path:
    ppp_home = Path(os.environ.get("PPP_HOME") or (Path.home() / ".panda-panda-panda"))
    return ppp_home / "hardware_inventory.json"


def resolve_catalog_id(part_id: str) -> Optional[str]:
    key = part_id.strip().lower()
    return key if key in HARDWARE_CATALOG else CATALOG_ALIASES.get(key)


def _find_part(parts: List[Dict[str, Any]], query: str) -> Optional[Dict[str, Any]]:
    """Prefer an exact drawer ID. Aliases must identify a single record."""
    query = query.strip()
    for part in parts:
        if part["id"] == query:
            return part
    cat_id = resolve_catalog_id(query)
    if not cat_id:
        return None
    matches = [part for part in parts if resolve_catalog_id(part["id"]) == cat_id]
    if len(matches) > 1:
        raise HardwareError(f"Multiple entries match {query!r}. Specify the exact inventory ID.")
    return matches[0] if matches else None


def _today_iso() -> str:
    return datetime.date.today().isoformat()


def _validate_iso_date(value: str) -> str:
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
            raise ValueError
        parsed = datetime.date.fromisoformat(value.strip())
    except ValueError as exc:
        raise HardwareError(f"Invalid ISO date {value!r}; expected YYYY-MM-DD.") from exc
    return parsed.isoformat()


def load_inventory(path: Path) -> Tuple[Dict[str, Any], bool]:
    if not path.exists():
        return {
            "updated": _today_iso(),
            "parts": [],
        }, False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HardwareError(f"Invalid JSON in hardware inventory {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise HardwareError(f"Hardware inventory {path} must be a JSON object.")
    parts = data.setdefault("parts", [])
    if not isinstance(parts, list):
        raise HardwareError(f"Hardware inventory {path} 'parts' field must be a list.")
    ids = set()
    for entry in parts:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"].strip():
            raise HardwareError("Each inventory part needs a non-empty string ID.")
        part_id = entry["id"].strip()
        entry["id"] = part_id
        if part_id in ids:
            raise HardwareError(f"Duplicate inventory ID {part_id!r}.")
        ids.add(part_id)
        if entry.get("status") is not None and entry["status"] not in VALID_STATUSES:
            raise HardwareError(f"Invalid status for {part_id!r}.")
        if not isinstance(entry.get("cad_spec", {}), dict):
            raise HardwareError(f"Invalid cad_spec for {part_id!r}. Expected an object.")
        for field in ("name", "category"):
            if field in entry and not isinstance(entry[field], str):
                raise HardwareError(f"Invalid {field} for {part_id!r}. Expected text.")
        for field in ("ideas", "tags"):
            values = entry.get(field, [])
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise HardwareError(f"Invalid {field} for {part_id!r}. Expected a list of strings.")
    return data, True


@contextmanager
def _inventory_lock(path: Path) -> Iterator[None]:
    """Serialize the full read-modify-replace cycle across local CLI processes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # os.replace changes the inventory inode. Keep a stable sidecar, even after
    # closing the handle (which releases the lock), so waiters share one lock.
    with path.with_name(path.name + ".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save_inventory(path: Path, data: Dict[str, Any]) -> None:
    data["updated"] = _today_iso()
    payload = json.dumps(data, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".hardware_inventory_", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def _enrich_part(raw: Dict[str, Any], today: Optional[datetime.date] = None) -> Dict[str, Any]:
    part_id = raw["id"]
    today_date = today or datetime.date.today()
    cat_id = resolve_catalog_id(part_id)
    cat = HARDWARE_CATALOG.get(cat_id) if cat_id else None

    out = copy.deepcopy(raw)
    if cat:
        out.setdefault("catalog_id", cat_id)
        out.setdefault("name", cat["name"])
        out.setdefault("category", cat["category"])
        out.setdefault("install_method", cat["install_method"])
        out.setdefault("pause_at_layer", cat["pause_at_layer"])
        out.setdefault("glue_policy", cat["glue_policy"])
        merged_spec = copy.deepcopy(cat["cad_spec"])
        if isinstance(raw.get("cad_spec"), dict):
            merged_spec.update(raw["cad_spec"])
        out["cad_spec"] = merged_spec
        if not out.get("ideas"):
            out["ideas"] = list(cat["ideas"])
        if not out.get("tags"):
            out["tags"] = list(cat["tags"])
    else:
        out.setdefault("catalog_id", None)
        out.setdefault("name", part_id)
        out.setdefault("category", "custom")
        out.setdefault("cad_spec", {})
        out.setdefault("ideas", [])
        out.setdefault("tags", [])

    raw_status = out.get("status")
    arrives = out.get("arrives")
    if raw_status in VALID_STATUSES:
        eff_status = raw_status
    elif arrives:
        eff_status = "ordered"
    else:
        eff_status = "on_hand"
    out["status"] = eff_status

    delivery_due = False
    if eff_status == "ordered" and isinstance(arrives, str) and arrives.strip():
        try:
            delivery_due = datetime.date.fromisoformat(arrives.strip()) <= today_date
        except ValueError:
            delivery_due = False
    out["delivery_due"] = delivery_due
    return out


def _tokenize(text: str) -> List[str]:
    return [tok for tok in re.findall(r"[a-z0-9]+", text.lower()) if len(tok) >= 2]


def cmd_catalog(args: argparse.Namespace) -> Dict[str, Any]:
    items = [copy.deepcopy(v) for v in HARDWARE_CATALOG.values()]
    if args.category:
        want = args.category.strip().lower()
        items = [it for it in items if it.get("category", "").lower() == want]
    items.sort(key=lambda x: (x.get("category", ""), x["id"]))
    return {
        "verdict": "OK",
        "count": len(items),
        "categories": sorted({v["category"] for v in HARDWARE_CATALOG.values()}),
        "catalog": items,
    }


def cmd_inventory(args: argparse.Namespace) -> Dict[str, Any]:
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, exists = load_inventory(inv_path)
    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    enriched = [_enrich_part(p, today=today) for p in data["parts"]]

    status_filter = args.status
    if status_filter != "all":
        filtered = [p for p in enriched if p["status"] == status_filter]
    else:
        filtered = enriched

    on_hand_count = sum(1 for p in enriched if p["status"] == "on_hand")
    ordered_count = sum(1 for p in enriched if p["status"] == "ordered")
    due_ids = [p["id"] for p in enriched if p["delivery_due"]]

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "exists": exists,
        "updated": data.get("updated"),
        "counts": {
            "total": len(enriched),
            "on_hand": on_hand_count,
            "ordered": ordered_count,
            "delivery_due": len(due_ids),
        },
        "delivery_due_ids": due_ids,
        "parts": filtered,
    }


def cmd_add(args: argparse.Namespace) -> Dict[str, Any]:
    part_id = args.id.strip()
    if not part_id:
        raise HardwareError("--id must be non-empty.")
    if args.qty is not None and args.qty < 1:
        raise HardwareError("--qty must be >= 1.")

    cad_spec_override: Optional[Dict[str, Any]] = None
    if args.cad_spec:
        try:
            parsed = json.loads(args.cad_spec)
        except json.JSONDecodeError as exc:
            raise HardwareError(f"--cad-spec must be valid JSON object: {exc}") from exc
        if not isinstance(parsed, dict):
            raise HardwareError("--cad-spec must decode to a JSON object.")
        cad_spec_override = parsed

    arrives = _validate_iso_date(args.arrives) if args.arrives else None
    cat_id = resolve_catalog_id(part_id)
    cat = HARDWARE_CATALOG.get(cat_id) if cat_id else None

    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, _ = load_inventory(inv_path)
    parts: List[Dict[str, Any]] = data["parts"]

    record = _find_part(parts, part_id)
    if record is not None:
        action = "updated"
    else:
        if not cat and not (args.name or "").strip():
            raise HardwareError(
                f"Part {part_id!r} is not in the built-in catalog; pass --name to add a custom hardware item."
            )
        record = {"id": part_id}
        # Store only user overrides so future catalog corrections still apply.
        parts.append(record)
        action = "added"

    if args.name and args.name.strip():
        record["name"] = args.name.strip()
    if args.qty is not None:
        record["qty"] = args.qty
    was_on_hand = _enrich_part(record)["status"] == "on_hand"
    if args.status:
        record["status"] = args.status
    elif action == "added" or arrives:
        record["status"] = "ordered" if arrives else "on_hand"
    if was_on_hand and record.get("status") == "ordered":
        record.pop("arrived_on", None)
        record.pop("arrives", None)
    if arrives is not None:
        record["arrives"] = arrives
    if args.asin:
        record["asin"] = args.asin.strip()
    if args.note:
        record["note"] = args.note.strip()
    if cad_spec_override is not None:
        base_spec = dict(record.get("cad_spec") or {})
        base_spec.update(cad_spec_override)
        record["cad_spec"] = base_spec
    if args.idea:
        ideas = list(record.get("ideas") or (cat["ideas"] if cat else []))
        for idea in args.idea:
            cleaned = idea.strip()
            if cleaned and cleaned not in ideas:
                ideas.append(cleaned)
        record["ideas"] = ideas

    save_inventory(inv_path, data)
    return {
        "verdict": "OK",
        "action": action,
        "inventory_path": str(inv_path),
        "part": _enrich_part(record),
    }


def cmd_mark_arrived(args: argparse.Namespace) -> Dict[str, Any]:
    if (args.id is not None) == args.all_due:
        raise HardwareError("Pass either --id <part_id> or --all-due.")

    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, exists = load_inventory(inv_path)
    if not exists:
        raise HardwareError(f"Hardware inventory not found at {inv_path}.")

    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    if args.all_due:
        targets = [p for p in data["parts"] if _enrich_part(p, today=today)["delivery_due"]]
    else:
        part = _find_part(data["parts"], args.id)
        if part is None:
            raise HardwareError(f"Part {args.id!r} not found in {inv_path}.")
        targets = [part] if _enrich_part(part)["status"] == "ordered" else []

    updated_ids = []
    for entry in targets:
        entry["status"] = "on_hand"
        entry["arrived_on"] = today.isoformat()
        updated_ids.append(entry["id"])
    if updated_ids:
        save_inventory(inv_path, data)

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "marked_on_hand": updated_ids,
        "count": len(updated_ids),
    }


def cmd_remove(args: argparse.Namespace) -> Dict[str, Any]:
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, exists = load_inventory(inv_path)
    if not exists:
        raise HardwareError(f"Hardware inventory not found at {inv_path}.")

    target = _find_part(data["parts"], args.id)
    if target is None:
        raise HardwareError(f"Part {args.id!r} not found in {inv_path}.")
    data["parts"].remove(target)
    save_inventory(inv_path, data)
    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "removed_id": target["id"],
    }


def resolve_hardware_spec(query: str, inventory_path: Optional[Path] = None) -> Dict[str, Any]:
    """Resolve a hardware part spec inventory-first (honoring $PPP_HOME overrides) with catalog fallback."""
    q = query.strip()
    if not q:
        raise HardwareError("--id must be non-empty.")

    inv_path = Path(inventory_path) if inventory_path else default_inventory_path()
    data, _ = load_inventory(inv_path)
    cat_id = resolve_catalog_id(q)

    matched_raw = _find_part(data["parts"], q)
    if matched_raw is not None:
        enriched = _enrich_part(matched_raw)
        return {
            "verdict": "OK",
            "source": "inventory",
            "id": enriched["id"],
            "catalog_id": enriched["catalog_id"],
            "name": enriched["name"],
            "status": enriched["status"],
            "install_method": enriched.get("install_method"),
            "pause_at_layer": enriched.get("pause_at_layer", False),
            "glue_policy": enriched.get("glue_policy"),
            "cad_spec": enriched["cad_spec"],
        }

    if cat_id and cat_id in HARDWARE_CATALOG:
        cat = copy.deepcopy(HARDWARE_CATALOG[cat_id])
        return {
            "verdict": "OK",
            "source": "catalog",
            "id": cat["id"],
            "catalog_id": cat["id"],
            "name": cat["name"],
            "status": "not_in_inventory",
            "install_method": cat["install_method"],
            "pause_at_layer": cat["pause_at_layer"],
            "glue_policy": cat["glue_policy"],
            "cad_spec": cat["cad_spec"],
        }

    raise HardwareError(
        f"Unknown hardware part {q!r}. Known catalog IDs: {', '.join(sorted(HARDWARE_CATALOG))}."
    )


def cmd_cad_spec(args: argparse.Namespace) -> Dict[str, Any]:
    return resolve_hardware_spec(args.id, inventory_path=Path(args.file) if args.file else None)


def cmd_suggest(args: argparse.Namespace) -> Dict[str, Any]:
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, exists = load_inventory(inv_path)
    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    enriched = [_enrich_part(p, today=today) for p in data["parts"]]

    pool = enriched if args.include_ordered else [p for p in enriched if p["status"] == "on_hand"]
    tokens = _tokenize(args.topic or "")

    suggestions: List[Dict[str, Any]] = []
    for part in pool:
        haystack = " ".join(
            [
                part["id"],
                part.get("name", ""),
                part.get("category", ""),
                " ".join(part.get("tags") or []),
                " ".join(part.get("ideas") or []),
            ]
        ).lower()
        hay_tokens = set(_tokenize(haystack))
        score = 0
        matched_tokens: List[str] = []
        if tokens:
            for tok in tokens:
                if tok in hay_tokens or (len(tok) > 3 and tok.endswith("s") and tok[:-1] in hay_tokens):
                    score += 3
                    matched_tokens.append(tok)
                elif len(tok) >= 3 and any(ht.startswith(tok) for ht in hay_tokens):
                    score += 2
                    matched_tokens.append(tok)
            if score == 0:
                continue
        else:
            score = 1

        suggestions.append(
            {
                "id": part["id"],
                "name": part["name"],
                "status": part["status"],
                "ready_now": part["status"] == "on_hand",
                "delivery_due": part["delivery_due"],
                "score": score,
                "matched_tokens": matched_tokens,
                "pause_at_layer": part.get("pause_at_layer", False),
                "glue_policy": part.get("glue_policy"),
                "cad_spec": part["cad_spec"],
                "ideas": part.get("ideas") or [],
            }
        )

    suggestions.sort(key=lambda s: (-s["score"], not s["ready_now"], s["id"]))

    result: Dict[str, Any] = {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "inventory_exists": exists,
        "topic": args.topic or "",
        "include_ordered": bool(args.include_ordered),
        "count": len(suggestions),
        "suggestions": suggestions,
    }
    if not enriched:
        result["recommended_starter_kit"] = [
            {
                "id": cid,
                "name": HARDWARE_CATALOG[cid]["name"],
                "typical_price_usd": HARDWARE_CATALOG[cid]["typical_price_usd"],
                "ideas": HARDWARE_CATALOG[cid]["ideas"],
            }
            for cid in STARTER_BUNDLE_IDS
        ]
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bambu_hardware.py",
        description="Maker hardware catalog, local drawer inventory, CAD pocket tolerances, and build suggester.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_cat = sub.add_parser("catalog", help="List built-in maker hardware add-ons and CAD pocket specs.")
    p_cat.add_argument("--category", help="Filter by category (tactile, magnetic, smart, motion, lighting, vehicles).")
    p_cat.set_defaults(func=cmd_catalog)

    p_inv = sub.add_parser("inventory", help="Show local hardware drawer inventory enriched with CAD specs.")
    p_inv.add_argument("--file", help="Path to hardware_inventory.json (defaults to $PPP_HOME/hardware_inventory.json).")
    p_inv.add_argument("--status", choices=("all", "on_hand", "ordered"), default="all", help="Filter by status.")
    p_inv.add_argument("--today", help="Override today's date (YYYY-MM-DD) for delivery_due evaluation.")
    p_inv.set_defaults(func=cmd_inventory)

    p_add = sub.add_parser("add", help="Add or update a hardware item in the local drawer.")
    p_add.add_argument("--file", help="Path to hardware_inventory.json.")
    p_add.add_argument("--id", required=True, help="Catalog ID or custom part ID.")
    p_add.add_argument("--name", help="Human-readable part name (optional for catalog IDs).")
    p_add.add_argument("--qty", type=int, help="Quantity owned or ordered (>= 1).")
    p_add.add_argument("--status", choices=VALID_STATUSES, help="Status (on_hand or ordered).")
    p_add.add_argument("--arrives", help="Expected delivery date (YYYY-MM-DD).")
    p_add.add_argument("--asin", help="Optional supplier SKU / ASIN.")
    p_add.add_argument("--note", help="Optional note.")
    p_add.add_argument("--cad-spec", help="JSON object of millimeter pocket/socket overrides.")
    p_add.add_argument("--idea", action="append", help="Build idea (repeatable).")
    p_add.set_defaults(func=cmd_add)

    p_arr = sub.add_parser("mark-arrived", help="Promote ordered hardware items to on_hand.")
    p_arr.add_argument("--file", help="Path to hardware_inventory.json.")
    p_arr.add_argument("--id", help="Specific part ID to mark on_hand.")
    p_arr.add_argument("--all-due", action="store_true", help="Mark every ordered item with arrives <= today as on_hand.")
    p_arr.add_argument("--today", help="Override today's date (YYYY-MM-DD).")
    p_arr.set_defaults(func=cmd_mark_arrived)

    p_rm = sub.add_parser("remove", help="Remove a hardware item from the local drawer.")
    p_rm.add_argument("--file", help="Path to hardware_inventory.json.")
    p_rm.add_argument("--id", required=True, help="Part ID to remove.")
    p_rm.set_defaults(func=cmd_remove)

    p_spec = sub.add_parser("cad-spec", help="Return merged millimeter CAD pocket/clearance specs for a part.")
    p_spec.add_argument("--file", help="Path to hardware_inventory.json.")
    p_spec.add_argument("--id", required=True, help="Part ID or catalog alias (e.g. magnets_6x3, 608, nfc).")
    p_spec.set_defaults(func=cmd_cad_spec)

    p_sug = sub.add_parser("suggest", help="Suggest interactive builds from parts in your local hardware drawer.")
    p_sug.add_argument("--file", help="Path to hardware_inventory.json.")
    p_sug.add_argument("--topic", help="Optional design theme or keyword (e.g. 'car', 'dog', 'nightlight', 'fidget').")
    p_sug.add_argument("--include-ordered", action="store_true", help="Include ordered (not yet arrived) hardware.")
    p_sug.add_argument("--today", help="Override today's date (YYYY-MM-DD).")
    p_sug.set_defaults(func=cmd_suggest)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command in {"add", "mark-arrived", "remove"}:
            path = Path(args.file) if args.file else default_inventory_path()
            with _inventory_lock(path):
                result = args.func(args)
        else:
            result = args.func(args)
    except (HardwareError, OSError, UnicodeError) as exc:
        print(json.dumps({"verdict": "ERROR", "error": str(exc)}, indent=2))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
