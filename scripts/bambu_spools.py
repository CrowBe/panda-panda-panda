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
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple


VALID_STATUSES = ("on_hand", "ordered", "empty")
HEX_RE = re.compile(r"^#[0-9A-F]{6}$")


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


def _enrich_spool(raw: Dict[str, Any], today: Optional[datetime.date] = None) -> Dict[str, Any]:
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
    return out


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


def _match_slot_to_spool(slot: Dict[str, Any], spools: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Find best matching spool record for a live AMS slot (compatible material + exact or close hex)."""
    s_hex = slot["hex"]
    candidates: List[Tuple[float, int, Dict[str, Any]]] = []
    for sp in spools:
        if sp.get("status") == "ordered":
            continue
        sp_hex = sp.get("hex")
        if not sp_hex:
            continue
        sp_mat = str(sp.get("material") or "PLA")
        if not _materials_compatible(slot["material"], sp_mat):
            continue
        dist = _rgb_dist(s_hex, sp_hex)
        if dist <= 18.0:
            # Prefer exact hex, then exact sub-material match, then on_hand over empty
            pref = (0 if sp.get("status", "on_hand") == "on_hand" else 1) * 10
            if sp_mat.strip().lower() != slot["material"].strip().lower():
                pref += 1
            candidates.append((dist, pref, sp))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1], item[2]["id"]))
    return candidates[0][2]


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
) -> List[Dict[str, Any]]:
    """Attach loaded_in_slots[] to enriched spools and return enriched live slot summaries."""
    by_id = {sp["id"]: sp for sp in enriched_spools}
    for sp in enriched_spools:
        sp["loaded_in_slots"] = []
    live_out: List[Dict[str, Any]] = []
    for slot in live_slots:
        matched = _match_slot_to_spool(slot, enriched_spools)
        slot_view = copy.deepcopy(slot)
        if matched is not None:
            by_id[matched["id"]]["loaded_in_slots"].append(slot["label"])
            slot_view["spool_id"] = matched["id"]
            slot_view["name"] = matched["name"]
            slot_view["brand"] = matched.get("brand")
        else:
            cat = _match_slot_to_catalog(slot)
            slot_view["spool_id"] = None
            slot_view["name"] = cat["name"] if cat else f"{slot['material']} ({slot['hex']})"
            slot_view["brand"] = cat["brand"] if cat else None
        live_out.append(slot_view)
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
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, exists = load_inventory(inv_path)
    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    enriched = [_enrich_spool(sp, today=today) for sp in data["spools"]]
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host)
    live_slots, unassigned_slots, _ = _extract_ams_bays(ams_status)
    loaded_views = _annotate_loaded_slots(enriched, live_slots)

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

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "exists": exists,
        "updated": data.get("updated"),
        "counts": {
            "total": len(enriched),
            "on_hand": len(on_hand),
            "loaded": len(loaded_spools),
            "on_shelf": len(shelf_spools),
            "ordered": len(ordered),
            "empty": len(empty),
            "delivery_due": len(due_ids),
            "unassigned_ams_slots": len(unassigned_slots),
        },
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


def cmd_palette(args: argparse.Namespace) -> Dict[str, Any]:
    if args.slots < 1:
        raise SpoolError("--slots must be >= 1.")
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, exists = load_inventory(inv_path)
    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    enriched = [_enrich_spool(sp, today=today) for sp in data["spools"]]
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host)
    live_slots, unassigned_slots, _ = _extract_ams_bays(ams_status)
    loaded_views = _annotate_loaded_slots(enriched, live_slots)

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
            }
            for sp in shelf_spools
        ],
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
    p_add.add_argument("--status", choices=list(VALID_STATUSES), default=None, help="on_hand, ordered, or empty.")
    p_add.add_argument("--arrives", default=None, help="Expected delivery date YYYY-MM-DD (sets status=ordered unless on_hand).")
    p_add.add_argument("--notes", default=None, help="Optional personal notes.")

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
