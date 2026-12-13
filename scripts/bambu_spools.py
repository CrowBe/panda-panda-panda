#!/usr/bin/env python3
"""Pure-stdlib filament spool catalog, local shelf inventory, live AMS sync, and creative swap planner.

Bambu Studio and Bambu Handy only report spools currently seated in the AMS.
This tool keeps a local record of every spool you own (loaded, on the shelf,
ordered, or empty) in ~/.panda-panda-panda/spool_inventory.json so creative
ideation and printing workflows know your full color palette and compute
minimum-swap AMS plans.
"""

from __future__ import annotations

import argparse
import copy
import datetime
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple


VALID_STATUSES = ("on_hand", "ordered", "empty")
HEX_RE = re.compile(r"^#[0-9A-F]{6}$")
DEFAULT_SPOOL_WEIGHT_G = 1000.0
DEFAULT_LOW_GRAMS = 200.0
DEFAULT_CRITICAL_GRAMS = 100.0


# Official Bambu Lab filament catalog entries (code -> canonical metadata).
# Users can also store any third-party brand/color as a custom entry.
SPOOL_CATALOG: Dict[str, Dict[str, Any]] = {
    # PLA Basic
    "bambu_10100": {
        "id": "bambu_10100",
        "code": "10100",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Jade White",
        "hex": "#FFFFFF",
        "color_family": "white",
        "tags": ["white", "light", "neutral", "hueforge", "base"],
    },
    "bambu_10101": {
        "id": "bambu_10101",
        "code": "10101",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Black",
        "hex": "#000000",
        "color_family": "black",
        "tags": ["black", "dark", "neutral", "hueforge", "outline"],
    },
    "bambu_10102": {
        "id": "bambu_10102",
        "code": "10102",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Silver",
        "hex": "#A6A9AA",
        "color_family": "gray",
        "tags": ["silver", "gray", "metallic", "robot", "neutral"],
    },
    "bambu_10103": {
        "id": "bambu_10103",
        "code": "10103",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Gray",
        "hex": "#8E9089",
        "color_family": "gray",
        "tags": ["gray", "grey", "stone", "neutral"],
    },
    "bambu_10104": {
        "id": "bambu_10104",
        "code": "10104",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Blue Grey",
        "hex": "#5B6579",
        "color_family": "gray",
        "tags": ["slate", "gray", "blue", "cool"],
    },
    "bambu_10200": {
        "id": "bambu_10200",
        "code": "10200",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Red",
        "hex": "#C12E1F",
        "color_family": "red",
        "tags": ["red", "crimson", "bright", "primary"],
    },
    "bambu_10201": {
        "id": "bambu_10201",
        "code": "10201",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Magenta",
        "hex": "#EC008C",
        "color_family": "pink",
        "tags": ["magenta", "pink", "neon", "vibrant"],
    },
    "bambu_10203": {
        "id": "bambu_10203",
        "code": "10203",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Pink",
        "hex": "#F55A74",
        "color_family": "pink",
        "tags": ["pink", "pastel", "playful"],
    },
    "bambu_10204": {
        "id": "bambu_10204",
        "code": "10204",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Hot Pink",
        "hex": "#F5547C",
        "color_family": "pink",
        "tags": ["hot pink", "pink", "bright", "vibrant"],
    },
    "bambu_10205": {
        "id": "bambu_10205",
        "code": "10205",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Maroon Red",
        "hex": "#9D2235",
        "color_family": "red",
        "tags": ["maroon", "red", "dark"],
    },
    "bambu_10300": {
        "id": "bambu_10300",
        "code": "10300",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Orange",
        "hex": "#FF6A13",
        "color_family": "orange",
        "tags": ["orange", "bright", "warm"],
    },
    "bambu_10301": {
        "id": "bambu_10301",
        "code": "10301",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Pumpkin Orange",
        "hex": "#FF9016",
        "color_family": "orange",
        "tags": ["pumpkin", "orange", "carrot", "warm", "bright"],
    },
    "bambu_10400": {
        "id": "bambu_10400",
        "code": "10400",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Yellow",
        "hex": "#F4EE2A",
        "color_family": "yellow",
        "tags": ["yellow", "bright", "primary"],
    },
    "bambu_10401": {
        "id": "bambu_10401",
        "code": "10401",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Gold",
        "hex": "#E4BD68",
        "color_family": "yellow",
        "tags": ["gold", "yellow", "crown", "trophy", "bling"],
    },
    "bambu_10402": {
        "id": "bambu_10402",
        "code": "10402",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Sunflower Yellow",
        "hex": "#FEC600",
        "color_family": "yellow",
        "tags": ["sunflower", "yellow", "gold", "warm", "bright"],
    },
    "bambu_10500": {
        "id": "bambu_10500",
        "code": "10500",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Mistletoe Green",
        "hex": "#3F8E43",
        "color_family": "green",
        "tags": ["green", "forest", "nature", "plant"],
    },
    "bambu_10501": {
        "id": "bambu_10501",
        "code": "10501",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Bambu Green",
        "hex": "#00AE42",
        "color_family": "green",
        "tags": ["green", "bambu", "broccoli", "bright", "nature"],
    },
    "bambu_10502": {
        "id": "bambu_10502",
        "code": "10502",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Bright Green",
        "hex": "#BECF00",
        "color_family": "green",
        "tags": ["lime", "green", "bright", "neon"],
    },
    "bambu_10600": {
        "id": "bambu_10600",
        "code": "10600",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Cyan",
        "hex": "#0086D6",
        "color_family": "blue",
        "tags": ["cyan", "sky", "blue", "bright"],
    },
    "bambu_10601": {
        "id": "bambu_10601",
        "code": "10601",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Blue",
        "hex": "#0A2989",
        "color_family": "blue",
        "tags": ["blue", "cobalt", "navy", "primary"],
    },
    "bambu_10602": {
        "id": "bambu_10602",
        "code": "10602",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Turquoise",
        "hex": "#00B1B7",
        "color_family": "blue",
        "tags": ["turquoise", "teal", "cyan", "ocean"],
    },
    "bambu_10700": {
        "id": "bambu_10700",
        "code": "10700",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Purple",
        "hex": "#5E43B7",
        "color_family": "purple",
        "tags": ["purple", "violet", "royal"],
    },
    "bambu_10800": {
        "id": "bambu_10800",
        "code": "10800",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Brown",
        "hex": "#9D432C",
        "color_family": "brown",
        "tags": ["brown", "wood", "earth", "fur"],
    },
    "bambu_10801": {
        "id": "bambu_10801",
        "code": "10801",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Cocoa Brown",
        "hex": "#6F5034",
        "color_family": "brown",
        "tags": ["cocoa", "brown", "wood", "earth", "fur"],
    },
    "bambu_10202": {
        "id": "bambu_10202",
        "code": "10202",
        "brand": "Bambu Lab",
        "material": "PLA Basic",
        "name": "Beige",
        "hex": "#F7E6DE",
        "color_family": "beige",
        "tags": ["beige", "skin", "sand", "cream"],
    },
    # Popular PLA Matte
    "bambu_11100": {
        "id": "bambu_11100",
        "code": "11100",
        "brand": "Bambu Lab",
        "material": "PLA Matte",
        "name": "Ivory White",
        "hex": "#FFFFFF",
        "color_family": "white",
        "tags": ["white", "ivory", "matte", "neutral"],
    },
    "bambu_11101": {
        "id": "bambu_11101",
        "code": "11101",
        "brand": "Bambu Lab",
        "material": "PLA Matte",
        "name": "Charcoal",
        "hex": "#000000",
        "color_family": "black",
        "tags": ["charcoal", "black", "matte", "dark"],
    },
    "bambu_11200": {
        "id": "bambu_11200",
        "code": "11200",
        "brand": "Bambu Lab",
        "material": "PLA Matte",
        "name": "Scarlet Red",
        "hex": "#DE4343",
        "color_family": "red",
        "tags": ["scarlet", "red", "matte"],
    },
    "bambu_11300": {
        "id": "bambu_11300",
        "code": "11300",
        "brand": "Bambu Lab",
        "material": "PLA Matte",
        "name": "Mandarin Orange",
        "hex": "#F99963",
        "color_family": "orange",
        "tags": ["mandarin", "orange", "matte"],
    },
    "bambu_11400": {
        "id": "bambu_11400",
        "code": "11400",
        "brand": "Bambu Lab",
        "material": "PLA Matte",
        "name": "Lemon Yellow",
        "hex": "#F7D959",
        "color_family": "yellow",
        "tags": ["lemon", "yellow", "matte"],
    },
    "bambu_11500": {
        "id": "bambu_11500",
        "code": "11500",
        "brand": "Bambu Lab",
        "material": "PLA Matte",
        "name": "Grass Green",
        "hex": "#61C680",
        "color_family": "green",
        "tags": ["grass", "green", "matte", "nature"],
    },
    "bambu_11600": {
        "id": "bambu_11600",
        "code": "11600",
        "brand": "Bambu Lab",
        "material": "PLA Matte",
        "name": "Marine Blue",
        "hex": "#0078BF",
        "color_family": "blue",
        "tags": ["marine", "blue", "matte"],
    },
    "bambu_11800": {
        "id": "bambu_11800",
        "code": "11800",
        "brand": "Bambu Lab",
        "material": "PLA Matte",
        "name": "Latte Brown",
        "hex": "#D3B7A7",
        "color_family": "brown",
        "tags": ["latte", "brown", "matte", "tan"],
    },
    "bambu_11801": {
        "id": "bambu_11801",
        "code": "11801",
        "brand": "Bambu Lab",
        "material": "PLA Matte",
        "name": "Dark Brown",
        "hex": "#7D6556",
        "color_family": "brown",
        "tags": ["dark brown", "brown", "matte"],
    },
    # Popular PETG HF
    "bambu_33100": {
        "id": "bambu_33100",
        "code": "33100",
        "brand": "Bambu Lab",
        "material": "PETG HF",
        "name": "White",
        "hex": "#FFFFFF",
        "color_family": "white",
        "tags": ["white", "petg", "functional"],
    },
    "bambu_33101": {
        "id": "bambu_33101",
        "code": "33101",
        "brand": "Bambu Lab",
        "material": "PETG HF",
        "name": "Black",
        "hex": "#000000",
        "color_family": "black",
        "tags": ["black", "petg", "functional"],
    },
}


class SpoolError(ValueError):
    """Domain validation error rendered as clean JSON."""


def default_inventory_path() -> Path:
    ppp_home = Path(os.environ.get("PPP_HOME") or (Path.home() / ".panda-panda-panda"))
    return ppp_home / "spool_inventory.json"


def _today_iso() -> str:
    return datetime.date.today().isoformat()


def _validate_iso_date(value: str) -> str:
    cleaned = value.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        raise SpoolError(f"Invalid ISO date {value!r}; expected YYYY-MM-DD.")
    try:
        return datetime.date.fromisoformat(cleaned).isoformat()
    except ValueError as exc:
        raise SpoolError(f"Invalid ISO date {value!r}; expected YYYY-MM-DD.") from exc


def normalize_hex(raw: str) -> str:
    """Normalize '#rrggbb', 'rrggbb', or 8-char RGBA '#rrggbbaa' to uppercase '#RRGGBB'."""
    s = str(raw or "").strip().lstrip("#").upper()
    if len(s) == 8 and re.fullmatch(r"[0-9A-F]{8}", s):
        s = s[:6]
    if not re.fullmatch(r"[0-9A-F]{6}", s):
        raise SpoolError(f"Invalid hex color {raw!r}; expected #RRGGBB.")
    return f"#{s}"


def _hex_to_rgb(hx: str) -> Tuple[int, int, int]:
    norm = normalize_hex(hx)
    return (int(norm[1:3], 16), int(norm[3:5], 16), int(norm[5:7], 16))


def _rgb_dist(h1: str, h2: str) -> float:
    r1, g1, b1 = _hex_to_rgb(h1)
    r2, g2, b2 = _hex_to_rgb(h2)
    return math.sqrt((r1 - r2) ** 2 + (g1 - g2) ** 2 + (b1 - b2) ** 2)


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")
    return s or "custom_spool"


def _base_material(mat: str) -> str:
    s = str(mat or "").strip().upper()
    for kind in ("PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC"):
        if kind in s:
            return kind
    return s or "PLA"


def _materials_compatible(mat_a: str, mat_b: str) -> bool:
    """Never merge two distinct known sub-materials (e.g. PLA Basic vs PLA Matte)."""
    a = re.sub(r"\s+", " ", str(mat_a or "").strip().lower())
    b = re.sub(r"\s+", " ", str(mat_b or "").strip().lower())
    if not a or not b or a == b:
        return True
    ba = _base_material(a)
    bb = _base_material(b)
    if ba != bb:
        return False
    # Allow matching only when at least one side is generic (just the base family like "pla")
    return a == ba.lower() or b == bb.lower()


def resolve_catalog_entry(query: str) -> Optional[Dict[str, Any]]:
    """Resolve an official Bambu catalog entry by catalog ID, 5-digit code, or exact unique name."""
    raw = query.strip()
    if not raw:
        return None
    low = raw.lower()
    if low in SPOOL_CATALOG:
        return copy.deepcopy(SPOOL_CATALOG[low])
    digits = low.removeprefix("bambu_")
    if f"bambu_{digits}" in SPOOL_CATALOG:
        return copy.deepcopy(SPOOL_CATALOG[f"bambu_{digits}"])
    for entry in SPOOL_CATALOG.values():
        if entry["code"].lower() == low:
            return copy.deepcopy(entry)
    # Match exact name (prefer PLA Basic if multiple materials share a simple name like "White")
    exact_name = [e for e in SPOOL_CATALOG.values() if e["name"].lower() == low]
    if len(exact_name) == 1:
        return copy.deepcopy(exact_name[0])
    if len(exact_name) > 1:
        pla_basic = [e for e in exact_name if e["material"] == "PLA Basic"]
        if len(pla_basic) == 1:
            return copy.deepcopy(pla_basic[0])
    return None


@contextmanager
def _inventory_lock(path: Path) -> Iterator[None]:
    """Serialize read-modify-replace cycles across concurrent CLI processes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + ".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def load_inventory(path: Path) -> Tuple[Dict[str, Any], bool]:
    if not path.exists():
        return {"updated": _today_iso(), "spools": []}, False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SpoolError(f"Invalid JSON in spool inventory {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise SpoolError(f"Spool inventory {path} must be a JSON object.")
    spools = data.setdefault("spools", [])
    if not isinstance(spools, list):
        raise SpoolError(f"Spool inventory {path} 'spools' field must be a list.")
    seen_ids = set()
    for entry in spools:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"].strip():
            raise SpoolError("Each spool record requires a non-empty string 'id'.")
        sid = entry["id"].strip()
        entry["id"] = sid
        if sid in seen_ids:
            raise SpoolError(f"Duplicate spool inventory ID {sid!r}.")
        seen_ids.add(sid)
        if entry.get("status") is not None and entry["status"] not in VALID_STATUSES:
            raise SpoolError(f"Invalid status {entry.get('status')!r} for spool {sid!r}.")
        if "hex" in entry and entry["hex"] is not None:
            entry["hex"] = normalize_hex(str(entry["hex"]))
        if "qty" in entry and entry["qty"] is not None:
            q = entry["qty"]
            if isinstance(q, bool) or not isinstance(q, int) or q < 0:
                raise SpoolError(f"Invalid qty {q!r} for spool {sid!r}; expected non-negative integer.")
        if "remain_grams" in entry and entry["remain_grams"] is not None:
            rg = entry["remain_grams"]
            if isinstance(rg, bool) or not isinstance(rg, (int, float)) or not math.isfinite(float(rg)) or float(rg) < 0:
                raise SpoolError(f"Invalid remain_grams {rg!r} for spool {sid!r}.")
        if "spool_weight_g" in entry and entry["spool_weight_g"] is not None:
            sw = entry["spool_weight_g"]
            if isinstance(sw, bool) or not isinstance(sw, (int, float)) or not math.isfinite(float(sw)) or float(sw) <= 0:
                raise SpoolError(f"Invalid spool_weight_g {sw!r} for spool {sid!r}.")
        for field in ("name", "brand", "material", "code", "notes"):
            if field in entry and entry[field] is not None and not isinstance(entry[field], str):
                raise SpoolError(f"Invalid {field} for spool {sid!r}; expected string.")
        if "tags" in entry and entry["tags"] is not None:
            if not isinstance(entry["tags"], list) or not all(isinstance(v, str) for v in entry["tags"]):
                raise SpoolError(f"Invalid tags for spool {sid!r}; expected list of strings.")
    return data, True


def save_inventory(path: Path, data: Dict[str, Any]) -> None:
    data["updated"] = _today_iso()
    payload = json.dumps(data, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".spool_inventory_", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def _validate_thresholds(low_grams: float, critical_grams: float) -> Tuple[float, float]:
    if not math.isfinite(low_grams) or low_grams < 0:
        raise SpoolError(f"--low-grams must be a finite number >= 0, got {low_grams!r}.")
    if not math.isfinite(critical_grams) or critical_grams < 0:
        raise SpoolError(f"--critical-grams must be a finite number >= 0, got {critical_grams!r}.")
    if critical_grams > low_grams:
        raise SpoolError(f"--critical-grams ({critical_grams}) must be <= --low-grams ({low_grams}).")
    return float(low_grams), float(critical_grams)


def _apply_level_metrics(
    out: Dict[str, Any],
    low_grams: float = DEFAULT_LOW_GRAMS,
    critical_grams: float = DEFAULT_CRITICAL_GRAMS,
) -> Dict[str, Any]:
    """Compute total_remain_grams, remain_pct, level, and is_low consistently."""
    sw = float(out.get("spool_weight_g") or DEFAULT_SPOOL_WEIGHT_G)
    out["spool_weight_g"] = round(sw, 1)
    eff_status = out["status"]
    qty = int(out.get("qty", 1))
    rg = out.get("remain_grams")

    if eff_status == "ordered":
        out["total_remain_grams"] = None
        out["remain_pct"] = None
        out["level"] = "ordered"
        out["is_low"] = False
        return out

    if eff_status == "empty" or qty <= 0:
        out["remain_grams"] = 0.0
        out["total_remain_grams"] = 0.0
        out["remain_pct"] = 0.0
        out["level"] = "empty"
        out["is_low"] = True
        return out

    loaded_remains = out.get("loaded_slot_remains")
    # Use live multi-bay readings when at least one bay reports grams (or when multiple loaded bays include unknown readings);
    # for a single loaded bay with remain_unknown=True ([None]), fall through to preserve saved manual/estimated remain_grams.
    if isinstance(loaded_remains, list) and loaded_remains and not (len(loaded_remains) == 1 and loaded_remains[0] is None):
        n_loaded = len(loaded_remains)
        if any(v is None for v in loaded_remains):
            out["total_remain_grams"] = None
            out["remain_pct"] = None
            out["level"] = "unknown"
            out["is_low"] = False
            return out
        known_loaded = [max(0.0, float(v)) for v in loaded_remains]
        shelf_backups = max(0, qty - n_loaded)
        rg_f = min(known_loaded)
        out["remain_grams"] = round(rg_f, 1)
        total = round(sum(known_loaded) + shelf_backups * sw, 1)
        out["total_remain_grams"] = total
        out["remain_pct"] = round(min(100.0, max(0.0, (rg_f / sw) * 100.0)), 1)
    else:
        if rg is None:
            out["total_remain_grams"] = None
            out["remain_pct"] = None
            out["level"] = "unknown"
            out["is_low"] = False
            return out
        rg_f = max(0.0, float(rg))
        out["remain_grams"] = round(rg_f, 1)
        total = round(rg_f + max(0, qty - 1) * sw, 1)
        out["total_remain_grams"] = total
        out["remain_pct"] = round(min(100.0, max(0.0, (rg_f / sw) * 100.0)), 1)

    if total <= 0.0:
        out["level"] = "empty"
        out["is_low"] = True
    elif total <= critical_grams:
        out["level"] = "critical"
        out["is_low"] = True
    elif total <= low_grams:
        out["level"] = "low"
        out["is_low"] = True
    else:
        out["level"] = "ok"
        out["is_low"] = False
    return out


def _enrich_spool(
    raw: Dict[str, Any],
    today: Optional[datetime.date] = None,
    low_grams: float = DEFAULT_LOW_GRAMS,
    critical_grams: float = DEFAULT_CRITICAL_GRAMS,
) -> Dict[str, Any]:
    today_date = today or datetime.date.today()
    out = copy.deepcopy(raw)
    cat = resolve_catalog_entry(str(raw.get("code") or raw["id"]))
    if cat:
        out.setdefault("catalog_id", cat["id"])
        out.setdefault("code", cat["code"])
        out.setdefault("brand", cat["brand"])
        out.setdefault("material", cat["material"])
        out.setdefault("name", cat["name"])
        out.setdefault("hex", cat["hex"])
        out.setdefault("color_family", cat["color_family"])
        if not out.get("tags"):
            out["tags"] = list(cat["tags"])
    else:
        out.setdefault("catalog_id", None)
        out.setdefault("brand", "Generic")
        out.setdefault("material", "PLA")
        out.setdefault("name", raw["id"])
        out.setdefault("color_family", "custom")
        out.setdefault("tags", [])

    if not out.get("hex"):
        raise SpoolError(f"Spool {raw['id']!r} is missing a valid #RRGGBB hex color.")
    out["hex"] = normalize_hex(out["hex"])
    out.setdefault("qty", 1)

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
    return _apply_level_metrics(out, low_grams=low_grams, critical_grams=critical_grams)


def _find_spool(spools: List[Dict[str, Any]], query: str) -> Optional[Dict[str, Any]]:
    q = query.strip()
    if not q:
        return None
    low = q.lower()
    slug = _slugify(q)
    # 1. Exact ID or normalized slug ID
    for sp in spools:
        if sp["id"] == q or sp["id"].lower() == low or sp["id"].lower() == slug:
            return sp
    # 2. Exact Bambu code or catalog ID
    cat = resolve_catalog_entry(q)
    if cat:
        matches = [
            sp for sp in spools
            if sp["id"].lower() == cat["id"]
            or str(sp.get("code") or "").lower() == cat["code"].lower()
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise SpoolError(f"Multiple spool records match {query!r}. Specify the exact spool ID.")
    # 3. Exact name match
    by_name = [sp for sp in spools if str(sp.get("name") or "").strip().lower() == low]
    if len(by_name) == 1:
        return by_name[0]
    if len(by_name) > 1:
        raise SpoolError(f"Multiple spool records match name {query!r}. Specify the exact spool ID.")
    # 4. Exact hex match if query looks like a hex color
    if re.fullmatch(r"#?[0-9A-Fa-f]{6}", q):
        hx = normalize_hex(q)
        by_hex = [sp for sp in spools if sp.get("hex") and normalize_hex(sp["hex"]) == hx]
        if len(by_hex) == 1:
            return by_hex[0]
        if len(by_hex) > 1:
            raise SpoolError(f"Multiple spool records match hex {hx}. Specify the exact spool ID.")
    return None


def _load_ams_status(path: Optional[str], live: bool = False, host: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if path:
        p = Path(path).expanduser().resolve()
        if not p.is_file():
            raise SpoolError(f"AMS status JSON not found: {p}")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise SpoolError(f"Invalid JSON in AMS status file {p}: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("ams_slots"), list):
            raise SpoolError(f"AMS status file {p} must contain an 'ams_slots' list.")
        return data
    if live:
        preflight = Path(__file__).resolve().parent / "bambu_preflight.py"
        if not preflight.is_file():
            raise SpoolError(f"Cannot run live AMS sync; missing {preflight}")
        cmd = [sys.executable, str(preflight), "status"]
        if host:
            cmd.extend(["--host", host])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SpoolError(f"Live bambu_preflight status failed: {proc.stderr.strip() or proc.stdout.strip()}")
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise SpoolError(f"Could not parse bambu_preflight status output: {exc}") from exc
    return None


def _extract_ams_bays(
    ams_status: Optional[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    """Return (verified_slots, unassigned_slots, all_bay_labels) from a preflight status snapshot."""
    if not ams_status:
        return [], [], []
    verified: List[Dict[str, Any]] = []
    unassigned: List[Dict[str, Any]] = []
    all_bays: List[str] = []
    for idx, raw in enumerate(ams_status.get("ams_slots") or [], start=1):
        if not isinstance(raw, dict):
            continue
        slot_num = int(raw.get("slot") or idx)
        label = str(raw.get("label") or _slot_label_for_index(slot_num))
        if label not in all_bays:
            all_bays.append(label)
        if not raw.get("present"):
            continue
        raw_hex = str(raw.get("hex") or "").strip()
        raw_sub = str(raw.get("sub_brand") or "").strip()
        raw_type = str(raw.get("type") or "").strip()
        needs_manual = bool(raw.get("needs_manual_assignment", False))
        # Seated spools needing manual assignment (or lacking both material and color) stay unverified
        if needs_manual or not raw_hex or (not raw_sub and not raw_type):
            unassigned.append({
                "slot": slot_num,
                "label": label,
                "present": True,
                "needs_manual_assignment": True,
                "reported_hex": raw_hex or None,
                "reported_material": raw_sub or raw_type or None,
                "nozzle": raw.get("nozzle"),
            })
            continue
        try:
            hx = normalize_hex(raw_hex)
        except SpoolError:
            unassigned.append({
                "slot": slot_num,
                "label": label,
                "present": True,
                "needs_manual_assignment": True,
                "reported_hex": raw_hex,
                "reported_material": raw_sub or raw_type or None,
                "nozzle": raw.get("nozzle"),
            })
            continue
        mat = raw_sub or raw_type
        remain = None
        if not raw.get("remain_unknown") and raw.get("remain_grams") is not None:
            try:
                rv = float(raw["remain_grams"])
                if math.isfinite(rv) and rv >= 0:
                    remain = round(rv, 1)
            except (TypeError, ValueError):
                remain = None
        verified.append({
            "slot": slot_num,
            "label": label,
            "hex": hx,
            "material": mat,
            "type": raw_type or _base_material(mat),
            "remain_grams": remain,
            "remain_unknown": bool(raw.get("remain_unknown", remain is None)),
            "rfid_verified": bool(raw.get("rfid_verified", False)),
            "needs_manual_assignment": False,
            "nozzle": raw.get("nozzle"),
        })
    return verified, unassigned, all_bays


def _find_matching_spools_for_slot(
    slot: Dict[str, Any],
    spools: Sequence[Dict[str, Any]],
    include_empty: bool = True,
) -> List[Dict[str, Any]]:
    """Return all compatible matching spools for a slot (exact hex+sub-material tier preferred when unambiguous)."""
    s_hex = slot["hex"]
    s_mat = str(slot.get("material") or "PLA")
    exact_tier: List[Tuple[float, int, Dict[str, Any]]] = []
    close_tier: List[Tuple[float, int, Dict[str, Any]]] = []
    for sp in spools:
        st = sp.get("status", "on_hand")
        if st == "ordered":
            continue
        if not include_empty and st == "empty":
            continue
        sp_hex = sp.get("hex")
        if not sp_hex:
            continue
        sp_mat = str(sp.get("material") or "PLA")
        if not _materials_compatible(s_mat, sp_mat):
            continue
        dist = _rgb_dist(s_hex, sp_hex)
        if dist <= 18.0:
            pref = (0 if st == "on_hand" else 1) * 10
            exact_mat = sp_mat.strip().lower() == s_mat.strip().lower()
            if not exact_mat:
                pref += 1
            if dist == 0.0 and exact_mat:
                exact_tier.append((dist, pref, sp))
            close_tier.append((dist, pref, sp))
    chosen = exact_tier if exact_tier else close_tier
    chosen.sort(key=lambda item: (item[0], item[1], item[2]["id"]))
    return [item[2] for item in chosen]


def _match_slot_to_spool(slot: Dict[str, Any], spools: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Find best matching spool record for a live AMS slot (compatible material + exact or close hex)."""
    matches = _find_matching_spools_for_slot(slot, spools, include_empty=True)
    return matches[0] if matches else None


def _match_slot_to_catalog(slot: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    s_hex = slot["hex"]
    best: Optional[Tuple[float, int, Dict[str, Any]]] = None
    for cat in SPOOL_CATALOG.values():
        if not _materials_compatible(slot["material"], cat["material"]):
            continue
        dist = _rgb_dist(s_hex, cat["hex"])
        if dist <= 12.0:
            mat_rank = 0 if cat["material"].lower() == slot["material"].lower() else (1 if cat["material"] == "PLA Basic" else 2)
            cand = (dist, mat_rank, cat)
            if best is None or (cand[0], cand[1]) < (best[0], best[1]):
                best = cand
    return copy.deepcopy(best[2]) if best else None


def _annotate_loaded_slots(
    enriched_spools: List[Dict[str, Any]],
    live_slots: List[Dict[str, Any]],
    low_grams: float = DEFAULT_LOW_GRAMS,
    critical_grams: float = DEFAULT_CRITICAL_GRAMS,
) -> List[Dict[str, Any]]:
    """Attach loaded_in_slots[] (and summed multi-bay live RFID remain_grams) to enriched spools."""
    by_id = {sp["id"]: sp for sp in enriched_spools}
    for sp in enriched_spools:
        sp["loaded_in_slots"] = []
        sp.pop("loaded_slot_remains", None)
    live_out: List[Dict[str, Any]] = []
    touched_ids: List[str] = []
    for slot in live_slots:
        matched = _match_slot_to_spool(slot, enriched_spools)
        slot_view = copy.deepcopy(slot)
        if matched is not None:
            rec = by_id[matched["id"]]
            rec["loaded_in_slots"].append(slot["label"])
            remains_list = rec.setdefault("loaded_slot_remains", [])
            remains_list.append(slot["remain_grams"])
            if slot["remain_grams"] is not None:
                rec["remain_source"] = "rfid"
            if matched["id"] not in touched_ids:
                touched_ids.append(matched["id"])
            slot_view["spool_id"] = matched["id"]
            slot_view["name"] = matched["name"]
            slot_view["brand"] = matched.get("brand")
        else:
            cat = _match_slot_to_catalog(slot)
            slot_view["spool_id"] = None
            slot_view["name"] = cat["name"] if cat else f"{slot['material']} ({slot['hex']})"
            slot_view["brand"] = cat["brand"] if cat else None
        live_out.append(slot_view)
    for sid in touched_ids:
        _apply_level_metrics(by_id[sid], low_grams=low_grams, critical_grams=critical_grams)
    return live_out


def cmd_catalog(args: argparse.Namespace) -> Dict[str, Any]:
    items = [copy.deepcopy(v) for v in SPOOL_CATALOG.values()]
    if args.material:
        want = args.material.strip().lower()
        items = [it for it in items if want in it["material"].lower()]
    if args.search:
        q = args.search.strip().lower()
        items = [
            it for it in items
            if q in it["name"].lower()
            or q in it["code"].lower()
            or q in it["color_family"].lower()
            or any(q in t.lower() for t in it["tags"])
        ]
    items.sort(key=lambda x: (x["material"], x["code"]))
    return {
        "verdict": "OK",
        "count": len(items),
        "materials": sorted({v["material"] for v in SPOOL_CATALOG.values()}),
        "catalog": items,
    }


def cmd_inventory(args: argparse.Namespace) -> Dict[str, Any]:
    low_g, crit_g = _validate_thresholds(args.low_grams, args.critical_grams)
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, exists = load_inventory(inv_path)
    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    enriched = [_enrich_spool(sp, today=today, low_grams=low_g, critical_grams=crit_g) for sp in data["spools"]]
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host)
    live_slots, unassigned_slots, _ = _extract_ams_bays(ams_status)
    loaded_views = _annotate_loaded_slots(enriched, live_slots, low_grams=low_g, critical_grams=crit_g)

    if args.status != "all":
        filtered = [sp for sp in enriched if sp["status"] == args.status]
    else:
        filtered = enriched

    on_hand = [sp for sp in enriched if sp["status"] == "on_hand"]
    loaded_spools = [sp for sp in on_hand if sp["loaded_in_slots"]]
    shelf_spools = [sp for sp in on_hand if not sp["loaded_in_slots"]]
    ordered = [sp for sp in enriched if sp["status"] == "ordered"]
    empty = [sp for sp in enriched if sp["status"] == "empty"]
    due_ids = [sp["id"] for sp in ordered if sp["delivery_due"]]
    low_ids = [sp["id"] for sp in enriched if sp["is_low"]]
    critical_ids = [sp["id"] for sp in enriched if sp["level"] in ("critical", "empty")]
    unknown_ids = [sp["id"] for sp in on_hand if sp["level"] == "unknown"]

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "exists": exists,
        "updated": data.get("updated"),
        "thresholds": {"low_grams": low_g, "critical_grams": crit_g},
        "counts": {
            "total": len(enriched),
            "on_hand": len(on_hand),
            "loaded": len(loaded_spools),
            "on_shelf": len(shelf_spools),
            "ordered": len(ordered),
            "empty": len(empty),
            "low": len(low_ids),
            "critical": len(critical_ids),
            "unknown_remain": len(unknown_ids),
            "delivery_due": len(due_ids),
            "unassigned_ams_slots": len(unassigned_slots),
        },
        "low_spool_ids": low_ids,
        "delivery_due_ids": due_ids,
        "loaded_slots": loaded_views,
        "unassigned_slots": unassigned_slots,
        "spools": filtered,
    }


def cmd_add(args: argparse.Namespace) -> Dict[str, Any]:
    inv_path = Path(args.file) if args.file else default_inventory_path()
    raw_key = (args.id or args.code or "").strip()
    if not raw_key:
        raise SpoolError("Provide --id or --code (e.g. --code 10501 or --id custom_olive).")
    if args.status and args.status not in VALID_STATUSES:
        raise SpoolError(f"Invalid --status {args.status!r}; expected one of {', '.join(VALID_STATUSES)}.")
    if args.qty is not None and args.qty < 0:
        raise SpoolError("--qty must be >= 0.")
    if args.remain_grams is not None and (not math.isfinite(args.remain_grams) or args.remain_grams < 0):
        raise SpoolError("--remain-grams must be a finite number >= 0.")
    if args.spool_weight_g is not None and (not math.isfinite(args.spool_weight_g) or args.spool_weight_g <= 0):
        raise SpoolError("--spool-weight-g must be a finite number > 0.")
    if args.status == "on_hand" and args.qty == 0:
        raise SpoolError("on_hand spools must have --qty >= 1.")
    arrives_iso = _validate_iso_date(args.arrives) if args.arrives else None
    hex_val = normalize_hex(args.hex) if args.hex else None

    cat = resolve_catalog_entry(args.code or raw_key)
    if args.id:
        normalized_id = cat["id"] if (cat and args.id.strip().lower() in (cat["id"], cat["code"].lower())) else _slugify(args.id)
    else:
        normalized_id = cat["id"] if cat else _slugify(raw_key)

    with _inventory_lock(inv_path):
        data, _ = load_inventory(inv_path)
        spools = data["spools"]
        existing = _find_spool(spools, normalized_id)
        if existing is None:
            existing = _find_spool(spools, args.id or args.code or "")
        created = existing is None

        if existing is None:
            if any(sp["id"].lower() == normalized_id.lower() for sp in spools):
                raise SpoolError(f"Duplicate spool inventory ID {normalized_id!r}.")
            if not cat and not hex_val:
                raise SpoolError(f"Custom spool {normalized_id!r} requires --hex #RRGGBB (or pass a known Bambu --code).")
            existing = {"id": normalized_id}
            if cat:
                existing["code"] = cat["code"]
                existing["brand"] = cat["brand"]
                existing["material"] = cat["material"]
                existing["name"] = cat["name"]
                existing["hex"] = cat["hex"]
            existing["qty"] = args.qty if args.qty is not None else 1
            spools.append(existing)
        else:
            if args.qty is not None:
                existing["qty"] = args.qty

        if args.code:
            existing["code"] = args.code.strip()
        if args.name:
            existing["name"] = args.name.strip()
        if hex_val:
            existing["hex"] = hex_val
        if args.material:
            existing["material"] = args.material.strip()
        if args.brand:
            existing["brand"] = args.brand.strip()
        if args.remain_grams is not None:
            existing["remain_grams"] = round(float(args.remain_grams), 1)
            existing["remain_source"] = "manual"
        if args.spool_weight_g is not None:
            existing["spool_weight_g"] = round(float(args.spool_weight_g), 1)
        if args.notes:
            existing["notes"] = args.notes.strip()
        if arrives_iso:
            existing["arrives"] = arrives_iso
        if args.status:
            existing["status"] = args.status
            if args.status == "on_hand":
                existing.pop("arrives", None)
                if existing.get("qty", 1) == 0:
                    existing["qty"] = 1
            elif args.status == "empty":
                existing["remain_grams"] = 0.0
                existing.pop("arrives", None)
        elif args.qty == 0:
            existing["status"] = "empty"
            existing["remain_grams"] = 0.0
            existing.pop("arrives", None)
        elif arrives_iso and existing.get("status") != "on_hand":
            existing["status"] = "ordered"
        elif "status" not in existing:
            existing["status"] = "on_hand"

        enriched = _enrich_spool(existing)
        save_inventory(inv_path, data)

    return {
        "verdict": "OK",
        "action": "added" if created else "updated",
        "inventory_path": str(inv_path),
        "spool": enriched,
    }


def cmd_mark_arrived(args: argparse.Namespace) -> Dict[str, Any]:
    inv_path = Path(args.file) if args.file else default_inventory_path()
    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    if not args.id and not args.all_due:
        raise SpoolError("Specify --id <spool_id> or --all-due.")

    with _inventory_lock(inv_path):
        data, exists = load_inventory(inv_path)
        if not exists:
            raise SpoolError(f"Spool inventory not found at {inv_path}.")
        spools = data["spools"]
        updated_ids: List[str] = []

        if args.all_due:
            for sp in spools:
                if _enrich_spool(sp, today=today)["delivery_due"]:
                    sp["status"] = "on_hand"
                    sp["arrived_on"] = today.isoformat()
                    sp.pop("arrives", None)
                    updated_ids.append(sp["id"])
        else:
            target = _find_spool(spools, args.id)
            if target is None:
                raise SpoolError(f"Spool {args.id!r} not found in {inv_path}.")
            target["status"] = "on_hand"
            target["arrived_on"] = today.isoformat()
            target.pop("arrives", None)
            updated_ids.append(target["id"])

        save_inventory(inv_path, data)

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "marked_on_hand": updated_ids,
        "count": len(updated_ids),
    }


def cmd_remove(args: argparse.Namespace) -> Dict[str, Any]:
    inv_path = Path(args.file) if args.file else default_inventory_path()
    with _inventory_lock(inv_path):
        data, exists = load_inventory(inv_path)
        if not exists:
            raise SpoolError(f"Spool inventory not found at {inv_path}.")
        spools = data["spools"]
        target = _find_spool(spools, args.id)
        if target is None:
            raise SpoolError(f"Spool {args.id!r} not found in {inv_path}.")
        removed_id = target["id"]
        data["spools"] = [sp for sp in spools if sp["id"] != removed_id]
        save_inventory(inv_path, data)

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "removed_id": removed_id,
    }


def cmd_sync_ams(args: argparse.Namespace) -> Dict[str, Any]:
    inv_path = Path(args.file) if args.file else default_inventory_path()
    if not args.ams_status and not args.live:
        raise SpoolError("Pass --ams-status <status.json> or --live to sync from your printer.")
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host)
    live_slots, unassigned_slots, _ = _extract_ams_bays(ams_status)
    today_iso = _today_iso()

    added_ids: List[str] = []
    updated_ids: List[str] = []

    with _inventory_lock(inv_path):
        data, _ = load_inventory(inv_path)
        spools = data["spools"]
        # Clear previous live slot tags before applying the current snapshot
        for sp in spools:
            sp.pop("last_seen_slots", None)
            sp.pop("last_seen_slot", None)

        for slot in live_slots:
            matched = _match_slot_to_spool(slot, spools)
            if matched is None:
                cat = _match_slot_to_catalog(slot)
                if cat and not any(sp["id"] == cat["id"] for sp in spools):
                    new_sp: Dict[str, Any] = {
                        "id": cat["id"],
                        "code": cat["code"],
                        "brand": cat["brand"],
                        "material": cat["material"],
                        "name": cat["name"],
                        "hex": slot["hex"],
                        "qty": 1,
                        "status": "on_hand",
                    }
                else:
                    base_slug = f"ams_{_slugify(slot['material'])}_{slot['hex'].lstrip('#').lower()}"
                    cand_id = base_slug
                    suffix = 2
                    while any(sp["id"] == cand_id for sp in spools):
                        cand_id = f"{base_slug}_{suffix}"
                        suffix += 1
                    new_sp = {
                        "id": cand_id,
                        "brand": "Bambu Lab" if slot["rfid_verified"] else "Unknown",
                        "material": slot["material"],
                        "name": cat["name"] if cat else f"{slot['material']} {slot['hex']}",
                        "hex": slot["hex"],
                        "qty": 1,
                        "status": "on_hand",
                    }
                new_sp["last_seen_slots"] = [slot["label"]]
                new_sp["last_seen_date"] = today_iso
                if slot["remain_grams"] is not None:
                    new_sp["remain_grams"] = slot["remain_grams"]
                    new_sp["remain_source"] = "rfid"
                spools.append(new_sp)
                added_ids.append(new_sp["id"])
            else:
                if matched.get("status") != "on_hand":
                    matched["status"] = "on_hand"
                if matched.get("qty", 1) == 0:
                    matched["qty"] = 1
                slots_seen = list(matched.get("last_seen_slots") or [])
                if slot["label"] not in slots_seen:
                    slots_seen.append(slot["label"])
                matched["last_seen_slots"] = slots_seen
                matched["last_seen_date"] = today_iso
                if slot["remain_grams"] is not None:
                    matched["remain_grams"] = slot["remain_grams"]
                    matched["remain_source"] = "rfid"
                if matched["id"] not in updated_ids:
                    updated_ids.append(matched["id"])

        save_inventory(inv_path, data)
        enriched = [_enrich_spool(sp) for sp in data["spools"]]
        loaded_views = _annotate_loaded_slots(enriched, live_slots)

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "synced_slots": len(live_slots),
        "skipped_unassigned_slots": len(unassigned_slots),
        "added_ids": added_ids,
        "updated_ids": updated_ids,
        "loaded_slots": loaded_views,
        "unassigned_slots": unassigned_slots,
    }


def _filament_group_key(sp: Dict[str, Any]) -> Tuple[str, str]:
    code = str(sp.get("code") or "").strip().lower()
    mat = re.sub(r"\s+", " ", str(sp.get("material") or "").strip().lower())
    if code:
        return (f"code:{code}", mat)
    return (f"id:{sp['id'].lower()}", mat)


def cmd_low(args: argparse.Namespace) -> Dict[str, Any]:
    """Report low, critical, empty, and unknown-weight spools plus a deduplicated reorder list."""
    low_g, crit_g = _validate_thresholds(args.low_grams, args.critical_grams)
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, exists = load_inventory(inv_path)
    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    enriched = [_enrich_spool(sp, today=today, low_grams=low_g, critical_grams=crit_g) for sp in data["spools"]]
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host)
    live_slots, unassigned_slots, _ = _extract_ams_bays(ams_status)
    _annotate_loaded_slots(enriched, live_slots, low_grams=low_g, critical_grams=crit_g)

    # Group all inventory records by filament key so replenished stock & duplicates are evaluated together
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for sp in enriched:
        groups.setdefault(_filament_group_key(sp), []).append(sp)

    def brief(sp: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": sp["id"],
            "code": sp.get("code"),
            "name": sp["name"],
            "hex": sp["hex"],
            "material": sp["material"],
            "qty": sp["qty"],
            "loaded_in_slots": sp["loaded_in_slots"],
            "remain_grams": sp.get("remain_grams"),
            "total_remain_grams": sp.get("total_remain_grams"),
            "remain_pct": sp.get("remain_pct"),
            "remain_source": sp.get("remain_source"),
            "level": sp["level"],
        }

    critical_list = sorted(
        [sp for sp in enriched if sp["level"] in ("critical", "empty")],
        key=lambda sp: (sp["total_remain_grams"] if sp["total_remain_grams"] is not None else -1.0, sp["id"]),
    )
    low_list = sorted(
        [sp for sp in enriched if sp["level"] == "low"],
        key=lambda sp: (sp["total_remain_grams"] if sp["total_remain_grams"] is not None else 999999.0, sp["id"]),
    )
    healthy_list = sorted(
        [sp for sp in enriched if sp["level"] == "ok"],
        key=lambda sp: (sp["total_remain_grams"] if sp["total_remain_grams"] is not None else 999999.0, sp["id"]),
    )
    unknown_list = [sp for sp in enriched if sp["level"] == "unknown"]

    reorder_list: List[Dict[str, Any]] = []
    already_ordered_low_ids: List[str] = []
    replenished_low_ids: List[str] = []
    seen_group_keys = set()

    for sp in critical_list + low_list:
        gkey = _filament_group_key(sp)
        if gkey in seen_group_keys:
            continue
        seen_group_keys.add(gkey)
        members = groups[gkey]
        has_ordered = any(m["status"] == "ordered" for m in members)
        low_members = [m for m in members if m["is_low"]]
        on_hand_members = [m for m in members if m["status"] == "on_hand"]
        # Sum known stock across all non-ordered records for this filament
        known_total = round(
            sum(float(m["total_remain_grams"]) for m in members if m["status"] != "ordered" and m["total_remain_grams"] is not None),
            1,
        )
        has_unknown_on_hand = any(m["total_remain_grams"] is None for m in on_hand_members)

        if known_total > low_g or has_unknown_on_hand:
            replenished_low_ids.extend(m["id"] for m in low_members)
            continue
        if has_ordered:
            already_ordered_low_ids.extend(m["id"] for m in low_members)
            continue

        entry = brief(sp)
        entry["total_remain_grams"] = known_total
        entry["qty"] = sum(int(m["qty"]) for m in members if m["status"] != "ordered")
        entry["level"] = "empty" if known_total <= 0.0 else ("critical" if known_total <= crit_g else "low")
        if len(low_members) > 1:
            entry["grouped_spool_ids"] = [m["id"] for m in low_members]
        reorder_list.append(entry)

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "exists": exists,
        "thresholds": {"low_grams": low_g, "critical_grams": crit_g},
        "counts": {
            "critical_or_empty": len(critical_list),
            "low": len(low_list),
            "ok": len(healthy_list),
            "unknown": len(unknown_list),
            "reorder_needed": len(reorder_list),
            "unassigned_ams_slots": len(unassigned_slots),
        },
        "critical_spools": [brief(sp) for sp in critical_list],
        "low_spools": [brief(sp) for sp in low_list],
        "unknown_spools": [brief(sp) for sp in unknown_list],
        "healthy_spools": [brief(sp) for sp in healthy_list],
        "reorder_list": reorder_list,
        "already_ordered_low_ids": already_ordered_low_ids,
        "replenished_low_ids": replenished_low_ids,
        "unassigned_slots": unassigned_slots,
    }


def _extract_3mf_slot_usage(sliced_3mf: Path) -> List[Dict[str, Any]]:
    """Extract per-slot filament grams, color hex, and material from a sliced .gcode.3mf."""
    if not sliced_3mf.is_file():
        raise SpoolError(f"Sliced .3mf not found: {sliced_3mf}")
    try:
        with zipfile.ZipFile(sliced_3mf, "r") as zf:
            names = set(zf.namelist())
            if "Metadata/slice_info.config" not in names:
                raise SpoolError(f"{sliced_3mf.name} is missing Metadata/slice_info.config (must be a sliced .gcode.3mf).")
            xml_text = zf.read("Metadata/slice_info.config").decode("utf-8", errors="replace")
            proj_colors: List[str] = []
            proj_types: List[str] = []
            if "Metadata/project_settings.config" in names:
                try:
                    ps = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8", errors="replace"))
                    proj_colors = [str(c) for c in (ps.get("filament_colour") or [])]
                    proj_types = [str(t) for t in (ps.get("filament_type") or [])]
                except Exception:
                    pass
    except zipfile.BadZipFile as exc:
        raise SpoolError(f"{sliced_3mf.name} is not a valid .3mf archive.") from exc

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise SpoolError(f"Invalid Metadata/slice_info.config XML in {sliced_3mf.name}: {exc}") from exc

    by_slot: Dict[int, Dict[str, Any]] = {}
    for elem in root.iter("filament"):
        raw_id = elem.attrib.get("id", "").strip()
        if not raw_id.isdigit():
            continue
        slot_id = int(raw_id)
        try:
            used_g = float(elem.attrib.get("used_g", "0") or 0.0)
        except ValueError:
            used_g = 0.0
        if not math.isfinite(used_g) or used_g <= 0.0:
            continue
        raw_col = elem.attrib.get("color", "").strip()
        if not raw_col and 1 <= slot_id <= len(proj_colors):
            raw_col = proj_colors[slot_id - 1]
        norm_col: Optional[str] = None
        if raw_col:
            try:
                norm_col = normalize_hex(raw_col)
            except SpoolError:
                norm_col = None
        mat = elem.attrib.get("type", "").strip()
        if not mat and 1 <= slot_id <= len(proj_types):
            mat = proj_types[slot_id - 1]
        mat = mat or "PLA"
        if slot_id in by_slot:
            by_slot[slot_id]["used_g"] = round(by_slot[slot_id]["used_g"] + used_g, 2)
        else:
            by_slot[slot_id] = {"slot": slot_id, "used_g": round(used_g, 2), "hex": norm_col, "material": mat}
    if not by_slot:
        raise SpoolError(f"No positive filament usage found in Metadata/slice_info.config of {sliced_3mf.name}.")
    return [by_slot[k] for k in sorted(by_slot)]


def _deduct_grams_in_place(
    sp: Dict[str, Any],
    grams: float,
    assume_full: bool,
    today_iso: str,
) -> Dict[str, Any]:
    """Deduct grams from an inventory spool record (rolling over backup spools when qty > 1)."""
    sw = float(sp.get("spool_weight_g") or DEFAULT_SPOOL_WEIGHT_G)
    qty = int(sp.get("qty", 1))
    status = sp.get("status") or ("ordered" if sp.get("arrives") else "on_hand")
    if status == "ordered":
        raise SpoolError(f"Spool {sp['id']!r} is still ordered; mark it arrived before logging usage.")

    prev_remain = sp.get("remain_grams")
    if status == "empty" or qty <= 0:
        prev_total = 0.0
    elif prev_remain is None:
        if not assume_full:
            raise SpoolError(
                f"Spool {sp['id']!r} has unknown remain_grams; set --remain-grams first or pass --assume-full."
            )
        prev_total = round(qty * sw, 1)
    else:
        prev_total = round(float(prev_remain) + max(0, qty - 1) * sw, 1)

    new_total = max(0.0, round(prev_total - grams, 1))
    if new_total <= 0.0:
        sp["qty"] = 0
        sp["remain_grams"] = 0.0
        sp["status"] = "empty"
    else:
        full_backups = int(new_total // sw)
        rem = round(new_total - full_backups * sw, 1)
        if rem == 0.0 and full_backups >= 1:
            sp["qty"] = full_backups
            sp["remain_grams"] = round(sw, 1)
        else:
            sp["qty"] = full_backups + 1
            sp["remain_grams"] = rem
        sp["status"] = "on_hand"
    sp["remain_source"] = "estimated"
    sp["last_usage_date"] = today_iso
    return {
        "spool_id": sp["id"],
        "deducted_grams": round(grams, 2),
        "before_total_grams": prev_total,
        "after_total_grams": new_total,
        "qty": sp["qty"],
        "remain_grams": sp["remain_grams"],
        "status": sp["status"],
    }


def _parse_slot_map(raw: Optional[str]) -> Dict[int, str]:
    """Parse '1:bambu_10200,2:bambu_10501' into {1: 'bambu_10200', 2: 'bambu_10501'}."""
    out: Dict[int, str] = {}
    if not raw:
        return out
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        if ":" not in item:
            raise SpoolError(f"Invalid --slot-map entry {item!r}; expected <slot_number>:<spool_id>.")
        k_s, v_s = item.split(":", 1)
        k_s = k_s.strip()
        v_s = v_s.strip()
        if not k_s.isdigit() or int(k_s) < 1 or not v_s:
            raise SpoolError(f"Invalid --slot-map entry {item!r}; expected <slot_number>:<spool_id>.")
        out[int(k_s)] = v_s
    return out


def cmd_log_usage(args: argparse.Namespace) -> Dict[str, Any]:
    """Deduct filament usage manually (--id + --grams) or directly from a sliced .gcode.3mf."""
    low_g, crit_g = _validate_thresholds(args.low_grams, args.critical_grams)
    if bool(args.from_3mf) == bool(args.id):
        raise SpoolError("Specify either (--id <spool> --grams <g>) OR (--from-3mf <sliced.gcode.3mf>).")
    if args.id:
        if args.grams is None or not math.isfinite(args.grams) or args.grams <= 0:
            raise SpoolError("--grams must be a finite number > 0 when using --id.")

    slot_map = _parse_slot_map(args.slot_map)
    inv_path = Path(args.file) if args.file else default_inventory_path()
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host)
    live_slots, _, _ = _extract_ams_bays(ams_status)
    live_by_slot_num = {s["slot"]: s for s in live_slots}
    today_iso = _today_iso()

    deducted: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    low_after_ids: List[str] = []

    with _inventory_lock(inv_path):
        data, exists = load_inventory(inv_path)
        if not exists:
            raise SpoolError(f"Spool inventory not found at {inv_path}.")
        working = copy.deepcopy(data) if args.dry_run else data
        spools = working["spools"]

        if args.id:
            target = _find_spool(spools, args.id)
            if target is None:
                raise SpoolError(f"Spool {args.id!r} not found in {inv_path}.")
            rec = _deduct_grams_in_place(target, float(args.grams), bool(args.assume_full), today_iso)
            enr = _enrich_spool(target, low_grams=low_g, critical_grams=crit_g)
            rec["level"] = enr["level"]
            deducted.append(rec)
            if enr["is_low"]:
                low_after_ids.append(target["id"])
        else:
            slot_usages = _extract_3mf_slot_usage(Path(args.from_3mf).expanduser().resolve())
            for su in slot_usages:
                slot_num = su["slot"]
                matched: Optional[Dict[str, Any]] = None

                # 1. Explicit caller slot mapping always wins
                if slot_num in slot_map:
                    matched = _find_spool(spools, slot_map[slot_num])
                    if matched is None:
                        skipped.append({
                            "slot": slot_num,
                            "used_g": su["used_g"],
                            "hex": su["hex"],
                            "reason": f"slot_map target {slot_map[slot_num]!r} not found in inventory",
                        })
                        continue
                else:
                    # 2. If AMS status is provided, verify the loaded bay's color & material match the archive
                    live_slot = live_by_slot_num.get(slot_num)
                    query_slot: Optional[Dict[str, Any]] = None
                    if live_slot is not None:
                        color_ok = (su["hex"] is None) or (_rgb_dist(su["hex"], live_slot["hex"]) <= 18.0)
                        mat_ok = _materials_compatible(su["material"], live_slot["material"])
                        if not color_ok or not mat_ok:
                            skipped.append({
                                "slot": slot_num,
                                "used_g": su["used_g"],
                                "archive_hex": su["hex"],
                                "archive_material": su["material"],
                                "ams_label": live_slot["label"],
                                "ams_hex": live_slot["hex"],
                                "ams_material": live_slot["material"],
                                "reason": "ams_slot_mismatch: archive filament conflicts with currently loaded bay; pass --slot-map",
                            })
                            continue
                        query_slot = live_slot
                    elif su["hex"]:
                        query_slot = {"hex": su["hex"], "material": su["material"]}

                    if query_slot is None:
                        skipped.append({
                            "slot": slot_num,
                            "used_g": su["used_g"],
                            "hex": su["hex"],
                            "reason": "no_matching_inventory_spool",
                        })
                        continue

                    candidates = _find_matching_spools_for_slot(query_slot, spools, include_empty=False)
                    if not candidates:
                        skipped.append({
                            "slot": slot_num,
                            "used_g": su["used_g"],
                            "hex": su["hex"],
                            "reason": "no_matching_inventory_spool",
                        })
                        continue
                    if len(candidates) > 1:
                        skipped.append({
                            "slot": slot_num,
                            "used_g": su["used_g"],
                            "hex": su["hex"],
                            "candidates": [c["id"] for c in candidates],
                            "reason": "ambiguous_spool_match: multiple spools match archive color/material; pass --slot-map or --ams-status",
                        })
                        continue
                    matched = candidates[0]

                try:
                    rec = _deduct_grams_in_place(matched, float(su["used_g"]), bool(args.assume_full), today_iso)
                    enr = _enrich_spool(matched, low_grams=low_g, critical_grams=crit_g)
                    rec["slot"] = slot_num
                    rec["level"] = enr["level"]
                    deducted.append(rec)
                    if enr["is_low"] and matched["id"] not in low_after_ids:
                        low_after_ids.append(matched["id"])
                except SpoolError as exc:
                    skipped.append({
                        "slot": slot_num,
                        "spool_id": matched["id"],
                        "used_g": su["used_g"],
                        "reason": str(exc),
                    })

        if not args.dry_run and deducted:
            save_inventory(inv_path, working)

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "dry_run": bool(args.dry_run),
        "deducted": deducted,
        "skipped": skipped,
        "low_spool_ids": low_after_ids,
    }


def cmd_palette(args: argparse.Namespace) -> Dict[str, Any]:
    if args.slots < 1:
        raise SpoolError("--slots must be >= 1.")
    low_g, crit_g = _validate_thresholds(args.low_grams, args.critical_grams)
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, exists = load_inventory(inv_path)
    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    enriched = [_enrich_spool(sp, today=today, low_grams=low_g, critical_grams=crit_g) for sp in data["spools"]]
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host)
    live_slots, unassigned_slots, _ = _extract_ams_bays(ams_status)
    loaded_views = _annotate_loaded_slots(enriched, live_slots, low_grams=low_g, critical_grams=crit_g)

    on_hand = [sp for sp in enriched if sp["status"] == "on_hand"]
    shelf_spools = [sp for sp in on_hand if not sp["loaded_in_slots"]]
    ordered_spools = [sp for sp in enriched if sp["status"] == "ordered"]

    # Combined unique owned colors (loaded first, then shelf)
    all_colors: List[Dict[str, Any]] = []
    seen_ids = set()
    for slot in loaded_views:
        sid = slot.get("spool_id")
        if sid:
            seen_ids.add(sid)
        all_colors.append({
            "source": "loaded",
            "slot": slot["label"],
            "spool_id": sid,
            "name": slot["name"],
            "hex": slot["hex"],
            "material": slot["material"],
            "remain_grams": slot["remain_grams"],
        })
    for sp in shelf_spools:
        if sp["id"] in seen_ids:
            continue
        all_colors.append({
            "source": "shelf",
            "slot": None,
            "spool_id": sp["id"],
            "name": sp["name"],
            "hex": sp["hex"],
            "material": sp["material"],
            "remain_grams": sp.get("remain_grams"),
        })

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "exists": exists,
        "ams_slot_limit": args.slots,
        "loaded_slots": loaded_views,
        "unassigned_slots": unassigned_slots,
        "shelf_spools": [
            {
                "id": sp["id"],
                "code": sp.get("code"),
                "name": sp["name"],
                "hex": sp["hex"],
                "material": sp["material"],
                "qty": sp["qty"],
                "remain_grams": sp.get("remain_grams"),
                "total_remain_grams": sp.get("total_remain_grams"),
                "level": sp["level"],
            }
            for sp in shelf_spools
        ],
        "low_spool_ids": [sp["id"] for sp in enriched if sp["is_low"]],
        "ordered_spools": [
            {
                "id": sp["id"],
                "code": sp.get("code"),
                "name": sp["name"],
                "hex": sp["hex"],
                "material": sp["material"],
                "arrives": sp.get("arrives"),
                "delivery_due": sp["delivery_due"],
            }
            for sp in ordered_spools
        ] if args.include_ordered else [],
        "all_on_hand_colors": all_colors,
        "counts": {
            "loaded": len(loaded_views),
            "unassigned_ams_slots": len(unassigned_slots),
            "shelf": len(shelf_spools),
            "ordered": len(ordered_spools),
            "total_on_hand_colors": len(all_colors),
        },
    }


def _resolve_requested_color(
    token: str,
    on_hand: Sequence[Dict[str, Any]],
    loaded_views: Sequence[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Resolve a user color token (ID, Bambu code, name, color family, or #RRGGBB) against owned/loaded spools."""
    q = token.strip()
    if not q:
        return None
    low = q.lower()

    # 1. Exact ID or code on hand
    for sp in on_hand:
        if sp["id"].lower() == low or str(sp.get("code") or "").lower() == low:
            return sp
    # 2. Catalog lookup -> match inventory
    cat = resolve_catalog_entry(q)
    if cat:
        for sp in on_hand:
            if sp["id"] == cat["id"] or str(sp.get("code") or "") == cat["code"]:
                return sp
    # 3. Exact or substring name match (prefer loaded spools if multiple share a family like "green")
    exact_name = [sp for sp in on_hand if sp["name"].lower() == low]
    if exact_name:
        exact_name.sort(key=lambda sp: (0 if sp.get("loaded_in_slots") else 1, sp["id"]))
        return exact_name[0]
    # 4. Exact hex match
    if re.fullmatch(r"#?[0-9A-Fa-f]{6}", q):
        hx = normalize_hex(q)
        by_hex = [sp for sp in on_hand if _rgb_dist(sp["hex"], hx) <= 18.0]
        if by_hex:
            by_hex.sort(key=lambda sp: (_rgb_dist(sp["hex"], hx), 0 if sp.get("loaded_in_slots") else 1))
            return by_hex[0]
        # Also allow matching a loaded slot even if inventory file has not been synced yet
        for lv in loaded_views:
            if _rgb_dist(lv["hex"], hx) <= 18.0:
                return {
                    "id": lv.get("spool_id") or f"loaded_{lv['label'].lower()}",
                    "name": lv["name"],
                    "hex": lv["hex"],
                    "material": lv["material"],
                    "loaded_in_slots": [lv["label"]],
                }
        return None
    # 5. Color family or name token match (e.g. "green" -> "Bambu Green", "orange" -> "Pumpkin Orange")
    family_hits = [
        sp for sp in on_hand
        if sp.get("color_family", "").lower() == low
        or low in sp["name"].lower()
        or low in [t.lower() for t in sp.get("tags", [])]
    ]
    if family_hits:
        family_hits.sort(
            key=lambda sp: (
                0 if sp.get("loaded_in_slots") else 1,
                0 if sp.get("color_family", "").lower() == low else 1,
                sp["id"],
            )
        )
        return family_hits[0]
    return None


def _slot_label_for_index(idx_1based: int) -> str:
    unit = chr(ord("A") + (idx_1based - 1) // 4)
    bay = ((idx_1based - 1) % 4) + 1
    return f"{unit}{bay}"


def cmd_plan_swaps(args: argparse.Namespace) -> Dict[str, Any]:
    if args.slots < 1:
        raise SpoolError("--slots must be >= 1.")
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, _ = load_inventory(inv_path)
    enriched = [_enrich_spool(sp) for sp in data["spools"]]
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host)
    live_slots, unassigned_slots, reported_bays = _extract_ams_bays(ams_status)
    loaded_views = _annotate_loaded_slots(enriched, live_slots)
    on_hand = [sp for sp in enriched if sp["status"] == "on_hand"]
    # Also include unmatched verified live AMS slots so plan-swaps works even before the first sync-ams
    for lv in loaded_views:
        if lv.get("spool_id") is None:
            cat = _match_slot_to_catalog(lv)
            on_hand.append({
                "id": f"loaded_{lv['label'].lower()}",
                "code": cat["code"] if cat else None,
                "name": lv["name"],
                "hex": lv["hex"],
                "material": lv["material"],
                "color_family": cat["color_family"] if cat else "custom",
                "tags": list(cat["tags"]) if cat else [],
                "status": "on_hand",
                "loaded_in_slots": [lv["label"]],
            })

    raw_tokens = [tok.strip() for tok in args.colors.split(",") if tok.strip()]
    if not raw_tokens:
        raise SpoolError("Provide at least one color in --colors (comma-separated).")

    resolved: List[Dict[str, Any]] = []
    seen_ids = set()
    missing: List[str] = []
    for tok in raw_tokens:
        hit = _resolve_requested_color(tok, on_hand, loaded_views)
        if hit is None:
            missing.append(tok)
        elif hit["id"] not in seen_ids:
            seen_ids.add(hit["id"])
            resolved.append(hit)

    slot_limit = args.slots
    fits_ams = len(resolved) + len(missing) <= slot_limit

    # Build full bay table from live AMS (including empty and unassigned bays) plus synthetic bays up to slot_limit
    slot_table: Dict[str, Dict[str, Any]] = {lv["label"]: lv for lv in loaded_views}
    unassigned_table: Dict[str, Dict[str, Any]] = {u["label"]: u for u in unassigned_slots}
    occupied_labels = set(slot_table.keys()) | set(unassigned_table.keys())

    ordered_bays: List[str] = []
    for lbl in reported_bays:
        if lbl not in ordered_bays and len(ordered_bays) < slot_limit:
            ordered_bays.append(lbl)
    for i in range(1, slot_limit + 1):
        lbl = _slot_label_for_index(i)
        if lbl not in ordered_bays and len(ordered_bays) < slot_limit:
            ordered_bays.append(lbl)

    keep_slots: List[Dict[str, Any]] = []
    kept_labels = set()
    need_loading: List[Dict[str, Any]] = []

    for sp in resolved:
        loaded_in = [lbl for lbl in sp.get("loaded_in_slots", []) if lbl not in kept_labels]
        if loaded_in:
            lbl = loaded_in[0]
            kept_labels.add(lbl)
            keep_slots.append({
                "slot": lbl,
                "spool_id": sp["id"],
                "name": sp["name"],
                "hex": sp["hex"],
            })
        else:
            need_loading.append(sp)

    # Prefer empty bays first so we never unload a seated spool when an empty bay is available
    empty_labels = [lbl for lbl in ordered_bays if lbl not in kept_labels and lbl not in occupied_labels]
    occupied_unused_labels = [lbl for lbl in ordered_bays if lbl not in kept_labels and lbl in occupied_labels]
    available_labels = empty_labels + occupied_unused_labels

    swaps: List[Dict[str, Any]] = []
    overflow: List[Dict[str, Any]] = []
    for sp in need_loading:
        if available_labels:
            lbl = available_labels.pop(0)
            prev = slot_table.get(lbl)
            unassigned_prev = unassigned_table.get(lbl)
            if prev is not None:
                unload_desc: Optional[str] = f"{prev['name']} ({prev['hex']})"
            elif unassigned_prev is not None:
                unload_desc = "Unassigned seated spool (needs_manual_assignment)"
            else:
                unload_desc = None
            swaps.append({
                "slot": lbl,
                "unload": unload_desc,
                "load_spool_id": sp["id"],
                "load": f"{sp['name']} ({sp['hex']})",
                "hex": sp["hex"],
            })
        else:
            overflow.append({"spool_id": sp["id"], "name": sp["name"], "hex": sp["hex"]})

    return {
        "verdict": "OK",
        "ams_slot_limit": slot_limit,
        "fits_ams_slots": fits_ams and not overflow,
        "can_print_with_owned_spools": len(missing) == 0 and fits_ams and not overflow,
        "ready_without_swaps": len(missing) == 0 and len(swaps) == 0 and not overflow,
        "swap_count": len(swaps),
        "keep_slots": keep_slots,
        "swaps": swaps,
        "unassigned_slots": unassigned_slots,
        "missing_colors": missing,
        "overflow_colors": overflow,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Local filament spool shelf inventory, live AMS sync, and swap planner.")
    sub = p.add_subparsers(dest="command", required=True)

    p_cat = sub.add_parser("catalog", help="Browse built-in official Bambu filament codes and hex colors.")
    p_cat.add_argument("--material", default=None, help="Filter by material (e.g. 'PLA Basic', 'PLA Matte', 'PETG').")
    p_cat.add_argument("--search", default=None, help="Search by color name, code, or tag.")

    p_inv = sub.add_parser("inventory", help="List all owned spools, optionally annotated with live AMS slots.")
    p_inv.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_inv.add_argument("--status", choices=["all", "on_hand", "ordered", "empty"], default="all")
    p_inv.add_argument("--ams-status", default=None, help="Saved bambu_preflight.py status JSON to tag loaded slots.")
    p_inv.add_argument("--live", action="store_true", help="Run bambu_preflight.py status live to tag loaded slots.")
    p_inv.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")
    p_inv.add_argument("--today", default=None, help="Override today's date (YYYY-MM-DD) for delivery_due checks.")
    p_inv.add_argument("--low-grams", type=float, default=DEFAULT_LOW_GRAMS, help="Low-spool warning threshold in grams (default 200).")
    p_inv.add_argument("--critical-grams", type=float, default=DEFAULT_CRITICAL_GRAMS, help="Critical-spool threshold in grams (default 100).")

    p_add = sub.add_parser("add", help="Add or update a spool in your local shelf inventory.")
    p_add.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_add.add_argument("--id", default=None, help="Spool ID or Bambu 5-digit code (e.g. 10501 or bambu_10501).")
    p_add.add_argument("--code", default=None, help="Official Bambu 5-digit color code (e.g. 10501).")
    p_add.add_argument("--name", default=None, help="Display color name (auto-filled for known Bambu codes).")
    p_add.add_argument("--hex", default=None, help="Color hex #RRGGBB (auto-filled for known Bambu codes).")
    p_add.add_argument("--material", default=None, help="Material (e.g. 'PLA Basic', 'PLA Matte', 'PETG HF').")
    p_add.add_argument("--brand", default=None, help="Brand name (default 'Bambu Lab' for catalog codes).")
    p_add.add_argument("--qty", type=int, default=None, help="Number of spools owned (default 1).")
    p_add.add_argument("--remain-grams", type=float, default=None, help="Estimated remaining grams on active spool.")
    p_add.add_argument("--spool-weight-g", type=float, default=None, help="Full net weight per spool in grams (default 1000).")
    p_add.add_argument("--status", choices=list(VALID_STATUSES), default=None, help="on_hand, ordered, or empty.")
    p_add.add_argument("--arrives", default=None, help="Expected delivery date YYYY-MM-DD (sets status=ordered unless on_hand).")
    p_add.add_argument("--notes", default=None, help="Optional personal notes.")

    p_low = sub.add_parser("low", help="Show critical, low, empty, and unknown-weight spools plus a reorder list.")
    p_low.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_low.add_argument("--ams-status", default=None, help="Saved bambu_preflight.py status JSON for live RFID grams.")
    p_low.add_argument("--live", action="store_true", help="Query bambu_preflight.py status live for RFID grams.")
    p_low.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")
    p_low.add_argument("--low-grams", type=float, default=DEFAULT_LOW_GRAMS, help="Low-spool warning threshold in grams (default 200).")
    p_low.add_argument("--critical-grams", type=float, default=DEFAULT_CRITICAL_GRAMS, help="Critical-spool threshold in grams (default 100).")
    p_low.add_argument("--today", default=None, help="Override today's date (YYYY-MM-DD).")

    p_use = sub.add_parser("log-usage", help="Deduct filament grams manually or from a sliced .gcode.3mf.")
    p_use.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_use.add_argument("--id", default=None, help="Spool ID, Bambu code, or name for manual deduction.")
    p_use.add_argument("--grams", type=float, default=None, help="Grams used (required with --id).")
    p_use.add_argument("--from-3mf", default=None, help="Sliced .gcode.3mf archive with Metadata/slice_info.config.")
    p_use.add_argument("--slot-map", default=None, help="Explicit comma-separated slot-to-spool map (e.g. '1:bambu_10200,2:bambu_10501').")
    p_use.add_argument("--ams-status", default=None, help="Optional bambu_preflight.py status JSON to map slot IDs cleanly.")
    p_use.add_argument("--live", action="store_true", help="Query live AMS status to map slot IDs.")
    p_use.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")
    p_use.add_argument("--assume-full", action="store_true", help="If remain_grams is unknown, start from qty * spool_weight_g before deducting.")
    p_use.add_argument("--dry-run", action="store_true", help="Preview deductions without saving inventory.")
    p_use.add_argument("--low-grams", type=float, default=DEFAULT_LOW_GRAMS, help="Low-spool threshold in grams (default 200).")
    p_use.add_argument("--critical-grams", type=float, default=DEFAULT_CRITICAL_GRAMS, help="Critical-spool threshold in grams (default 100).")

    p_arr = sub.add_parser("mark-arrived", help="Mark ordered spool(s) as on_hand once delivered.")
    p_arr.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_arr.add_argument("--id", default=None, help="Spool ID or code to mark on_hand.")
    p_arr.add_argument("--all-due", action="store_true", help="Mark all spools with arrives <= today as on_hand.")
    p_arr.add_argument("--today", default=None, help="Override today's date (YYYY-MM-DD).")

    p_rm = sub.add_parser("remove", help="Remove a spool record from your local shelf inventory.")
    p_rm.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_rm.add_argument("--id", required=True, help="Spool ID, code, or name to remove.")

    p_sync = sub.add_parser("sync-ams", help="Record/update all currently loaded AMS spools into local inventory.")
    p_sync.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_sync.add_argument("--ams-status", default=None, help="Path to saved bambu_preflight.py status JSON.")
    p_sync.add_argument("--live", action="store_true", help="Query bambu_preflight.py status live.")
    p_sync.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")

    p_pal = sub.add_parser("palette", help="Creative ideation palette: loaded AMS slots + on-shelf swap colors.")
    p_pal.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_pal.add_argument("--ams-status", default=None, help="Path to saved bambu_preflight.py status JSON.")
    p_pal.add_argument("--live", action="store_true", help="Query bambu_preflight.py status live.")
    p_pal.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")
    p_pal.add_argument("--slots", type=int, default=4, help="AMS slot capacity (4 for P2S, 8 for dual-AMS H2D).")
    p_pal.add_argument("--include-ordered", action="store_true", help="Include pending ordered spools separately.")
    p_pal.add_argument("--today", default=None, help="Override today's date (YYYY-MM-DD).")
    p_pal.add_argument("--low-grams", type=float, default=DEFAULT_LOW_GRAMS, help="Low-spool threshold in grams (default 200).")
    p_pal.add_argument("--critical-grams", type=float, default=DEFAULT_CRITICAL_GRAMS, help="Critical-spool threshold in grams (default 100).")

    p_plan = sub.add_parser("plan-swaps", help="Compute minimum AMS swaps for a desired concept color list.")
    p_plan.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_plan.add_argument("--colors", required=True, help="Comma-separated colors (names, Bambu codes, IDs, or #RRGGBB).")
    p_plan.add_argument("--ams-status", default=None, help="Path to saved bambu_preflight.py status JSON.")
    p_plan.add_argument("--live", action="store_true", help="Query bambu_preflight.py status live.")
    p_plan.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")
    p_plan.add_argument("--slots", type=int, default=4, help="AMS slot capacity (4 for P2S, 8 for H2D).")

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "catalog": cmd_catalog,
        "inventory": cmd_inventory,
        "add": cmd_add,
        "low": cmd_low,
        "log-usage": cmd_log_usage,
        "mark-arrived": cmd_mark_arrived,
        "remove": cmd_remove,
        "sync-ams": cmd_sync_ams,
        "palette": cmd_palette,
        "plan-swaps": cmd_plan_swaps,
    }
    try:
        res = handlers[args.command](args)
        print(json.dumps(res, indent=2))
        return 0
    except SpoolError as exc:
        print(json.dumps({"verdict": "ERROR", "error": str(exc)}, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
