#!/usr/bin/env python3
"""Printer profiles (build volume, nozzles, presets, templates) shared by the Panda Panda Panda scripts."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, NamedTuple, Optional, Sequence, Tuple


DEFAULT_PRINTER_KEY = "p2s"
PRINTER_ENV_VAR = "PANDA_PRINTER"
# Extra block inside a bundled template holding per-preset setting deltas. Never written into a .3mf.
PRESET_OVERRIDES_KEY = "_panda_preset_overrides"
FILAMENT_MAP_MODE_AUTO = "Auto For Flush"
FILAMENT_MAP_MODE_MANUAL = "Manual"


class Nozzle(NamedTuple):
    """One physical nozzle of a printer."""

    extruder: int  # 1-based id Bambu Studio uses in filament_map / filament_maps
    label: str  # "main", "left", or "right"
    device_id: int  # extruder id the printer reports in each AMS unit's `info` bits
    x_range: Tuple[float, float]  # bed X span this nozzle can reach, in mm
    max_z: float  # printable height for this nozzle, in mm


class PrinterProfile(NamedTuple):
    key: str
    name: str  # Bambu Studio printer_model
    model_ids: Tuple[str, ...]  # model codes the printer announces on the LAN
    presets: FrozenSet[str]  # official 0.4 mm nozzle process presets
    default_presets: Mapping[str, str]  # pack mode -> preset
    bed_mm: Tuple[float, float, float]  # full plate X, Y and tallest Z
    nozzles: Tuple[Nozzle, ...]
    template_name: str  # file under data/
    max_filaments: int  # filament count of the bundled template
    default_center: Tuple[float, float]  # default XY for a packed object
    prime_tower_defaults: Tuple[float, float, float]  # x, y, width fallback for the audit

    @property
    def is_multi_nozzle(self) -> bool:
        return len(self.nozzles) > 1

    @property
    def bed_label(self) -> str:
        return f"{self.bed_mm[0]:g}x{self.bed_mm[1]:g}"


_P2S_PRESETS = frozenset(
    {
        "0.08mm High Quality @BBL P2S",
        "0.12mm High Quality @BBL P2S",
        "0.16mm High Quality @BBL P2S",
        "0.20mm Standard @BBL P2S",
        "0.24mm Standard @BBL P2S",
        "0.28mm Extra Draft @BBL P2S",
    }
)
_A1_PRESETS = frozenset(
    {
        "0.08mm Extra Fine @BBL A1",
        "0.08mm High Quality @BBL A1",
        "0.12mm Fine @BBL A1",
        "0.12mm High Quality @BBL A1",
        "0.16mm High Quality @BBL A1",
        "0.16mm Optimal @BBL A1",
        "0.20mm Standard @BBL A1",
        "0.20mm Strength @BBL A1",
        "0.24mm Draft @BBL A1",
        "0.28mm Extra Draft @BBL A1",
    }
)
_H2D_PRESETS = frozenset(
    {
        "0.08mm Extra Fine @BBL H2D",
        "0.12mm Fine @BBL H2D",
        "0.16mm Balanced Quality @BBL H2D",
        "0.16mm Standard @BBL H2D",
        "0.20mm Balanced Strength @BBL H2D",
        "0.20mm Standard @BBL H2D",
        "0.24mm Standard @BBL H2D",
    }
)

PRINTERS: Dict[str, PrinterProfile] = {
    "p2s": PrinterProfile(
        key="p2s",
        name="Bambu Lab P2S",
        model_ids=("N7",),
        presets=_P2S_PRESETS,
        default_presets={
            "hueforge": "0.08mm High Quality @BBL P2S",
            "art": "0.24mm Standard @BBL P2S",
            "functional": "0.24mm Standard @BBL P2S",
        },
        bed_mm=(256.0, 256.0, 256.0),
        nozzles=(Nozzle(extruder=1, label="main", device_id=0, x_range=(0.0, 256.0), max_z=256.0),),
        template_name="bambu_p2s_project_settings_template.json",
        max_filaments=4,
        default_center=(128.0, 128.0),
        prime_tower_defaults=(164.864, 206.362, 35.0),
    ),
    # Bed-slinger with an AMS lite (4 slots, no chamber). Same 256 mm cube as the P2S.
    "a1": PrinterProfile(
        key="a1",
        name="Bambu Lab A1",
        model_ids=("N2S",),
        presets=_A1_PRESETS,
        default_presets={
            "hueforge": "0.08mm High Quality @BBL A1",
            "art": "0.24mm Draft @BBL A1",
            "functional": "0.24mm Draft @BBL A1",
        },
        bed_mm=(256.0, 256.0, 256.0),
        nozzles=(Nozzle(extruder=1, label="main", device_id=0, x_range=(0.0, 256.0), max_z=256.0),),
        template_name="bambu_a1_project_settings_template.json",
        max_filaments=4,
        default_center=(128.0, 128.0),
        prime_tower_defaults=(15.0, 206.362, 35.0),
    ),
    # Dual nozzle: each nozzle misses a 25 mm strip on the far side of the 350 mm plate, and the left
    # nozzle tops out 5 mm lower (extruder_printable_area / extruder_printable_height in Bambu Studio).
    "h2d": PrinterProfile(
        key="h2d",
        name="Bambu Lab H2D",
        model_ids=("O1D",),
        presets=_H2D_PRESETS,
        default_presets={
            "hueforge": "0.08mm Extra Fine @BBL H2D",
            "art": "0.24mm Standard @BBL H2D",
            "functional": "0.24mm Standard @BBL H2D",
        },
        bed_mm=(350.0, 320.0, 325.0),
        nozzles=(
            Nozzle(extruder=1, label="left", device_id=1, x_range=(0.0, 325.0), max_z=320.0),
            Nozzle(extruder=2, label="right", device_id=0, x_range=(25.0, 350.0), max_z=325.0),
        ),
        template_name="bambu_h2d_project_settings_template.json",
        max_filaments=8,
        default_center=(105.0, 160.0),
        prime_tower_defaults=(225.4, 249.128, 60.0),
    ),
}

_ALIASES = {profile.name.lower(): key for key, profile in PRINTERS.items()}
_ALIASES.update({model.lower(): key for key, profile in PRINTERS.items() for model in profile.model_ids})

# Words after a supported model name that make it a different machine.
_OTHER_MACHINE_SUFFIXES = ("pro", "mini")

# Bambu Studio paint_color codes for filament slots 1-16.
SLOT_TO_PAINT_CODE: Dict[int, str] = {1: "4", 2: "8"}
SLOT_TO_PAINT_CODE.update({slot: f"{slot - 3:X}C" for slot in range(3, 17)})


def get_printer(name: str) -> PrinterProfile:
    """Look up a printer profile by key ('h2d'), Bambu Studio model name, or LAN model code ('O1D')."""
    text = str(name or "").strip().lower()
    key = text if text in PRINTERS else _ALIASES.get(text)
    if key is None:
        raise ValueError(f"Unsupported printer {name!r}; expected one of {sorted(PRINTERS)}")
    return PRINTERS[key]


def resolve_printer(explicit: Optional[str] = None, fallback: Optional[str] = None) -> PrinterProfile:
    """Pick the printer from an explicit flag, then a manifest value, then $PANDA_PRINTER, then P2S."""
    for candidate in (explicit, fallback, os.environ.get(PRINTER_ENV_VAR)):
        if candidate and str(candidate).strip():
            return get_printer(str(candidate))
    return PRINTERS[DEFAULT_PRINTER_KEY]


def translate_preset(preset: str, printer: PrinterProfile) -> Optional[str]:
    """Map another supported printer's process preset onto this printer (same layer height), or None."""
    if preset in printer.presets:
        return preset
    if not any(preset in other.presets for other in PRINTERS.values()):
        return None
    height = preset.split("mm", 1)[0]
    quality = preset.split(" @BBL", 1)[0]
    candidates = sorted(p for p in printer.presets if p.split("mm", 1)[0] == height)
    for candidate in candidates:
        if candidate.split(" @BBL", 1)[0] == quality:
            return candidate
    standard = [c for c in candidates if " Standard " in c]
    return (standard or candidates or [None])[0]


def printer_from_model(model: Any) -> Optional[PrinterProfile]:
    """Match a model string reported by the printer or stored in a project (None when unknown)."""
    text = str(model or "").strip().lower()
    if not text:
        return None
    if text in PRINTERS:
        return PRINTERS[text]
    if text in _ALIASES:
        return PRINTERS[_ALIASES[text]]
    for alias in sorted(_ALIASES, key=len, reverse=True):
        # "Bambu Lab H2D 0.4 nozzle" is an H2D; "Bambu Lab H2D Pro" and "Bambu Lab A1 mini" are different machines.
        if text.startswith(alias + " ") and not text[len(alias) :].strip().startswith(_OTHER_MACHINE_SUFFIXES):
            return PRINTERS[_ALIASES[alias]]
    return None


def printer_from_project(proj: Mapping[str, Any]) -> Optional[PrinterProfile]:
    """Identify the printer a project_settings.config was built for."""
    return printer_from_model(proj.get("printer_model")) or printer_from_model(proj.get("printer_settings_id"))


def template_path(printer: PrinterProfile) -> Path:
    return Path(__file__).resolve().parent.parent / "data" / printer.template_name


def nozzle_for(printer: PrinterProfile, ref: Any) -> Nozzle:
    """Resolve a nozzle from its label ('left', 'R'), or its Bambu Studio extruder id (1, '2')."""
    text = str(ref).strip().lower()
    for nozzle in printer.nozzles:
        if text in (nozzle.label, nozzle.label[:1], str(nozzle.extruder)):
            return nozzle
    choices = ", ".join(f"{n.label} ({n.extruder})" for n in printer.nozzles)
    raise ValueError(f"Unknown nozzle {ref!r} for {printer.name}; expected one of: {choices}")


def nozzle_for_device_id(printer: PrinterProfile, device_id: Any) -> Optional[Nozzle]:
    for nozzle in printer.nozzles:
        if str(nozzle.device_id) == str(device_id):
            return nozzle
    return None


def reach(printer: PrinterProfile, extruders: Optional[Sequence[int]] = None) -> Dict[str, float]:
    """Build volume every listed nozzle can reach (all nozzles when none are listed)."""
    wanted = set(int(e) for e in extruders) if extruders else None
    nozzles = [n for n in printer.nozzles if wanted is None or n.extruder in wanted] or list(printer.nozzles)
    return {
        "x_min": max(n.x_range[0] for n in nozzles),
        "x_max": min(n.x_range[1] for n in nozzles),
        "y_min": 0.0,
        "y_max": printer.bed_mm[1],
        "z_max": min(n.max_z for n in nozzles),
    }


def parse_filament_nozzles(spec: Any, printer: PrinterProfile) -> Dict[int, int]:
    """Parse a filament-slot -> nozzle assignment into {slot: extruder id}.

    Accepts 'R,R,L,L' (slot order), '1:right,2:right,5:left', a list, or a {slot: nozzle} mapping.
    """
    if spec is None or spec == "" or spec == [] or spec == {}:
        return {}
    pairs: List[Tuple[Any, Any]]
    if isinstance(spec, Mapping):
        pairs = list(spec.items())
    else:
        items = [s.strip() for s in spec.split(",")] if isinstance(spec, str) else list(spec)
        items = [item for item in items if str(item).strip()]
        if all(":" in str(item) for item in items):
            pairs = [tuple(str(item).split(":", 1)) for item in items]  # type: ignore[misc]
        elif any(":" in str(item) for item in items):
            raise ValueError(f"Mixed filament nozzle syntax in {spec!r}; use either 'R,R,L' or '1:R,2:R,3:L'")
        else:
            pairs = [(idx + 1, item) for idx, item in enumerate(items)]
    result: Dict[int, int] = {}
    for slot_raw, nozzle_raw in pairs:
        slot = int(str(slot_raw).strip())
        if not 1 <= slot <= printer.max_filaments:
            raise ValueError(f"Filament slot {slot} is outside 1-{printer.max_filaments} for {printer.name}")
        result[slot] = nozzle_for(printer, nozzle_raw).extruder
    return result


def filament_nozzles_from_status(status: Mapping[str, Any], printer: PrinterProfile) -> Dict[int, int]:
    """Read {slot: extruder id} from normalized `bambu_preflight.py status` output."""
    result: Dict[int, int] = {}
    for slot in status.get("ams_slots") or []:
        extruder = slot.get("extruder")
        number = slot.get("slot")
        if extruder is None or number is None:
            continue
        if any(n.extruder == int(extruder) for n in printer.nozzles) and 1 <= int(number) <= printer.max_filaments:
            result[int(number)] = int(extruder)
    return result


def describe(printer: PrinterProfile) -> Dict[str, Any]:
    return {
        "key": printer.key,
        "name": printer.name,
        "model_ids": list(printer.model_ids),
        "bed_mm": list(printer.bed_mm),
        "nozzles": [
            {"extruder": n.extruder, "label": n.label, "x_range_mm": list(n.x_range), "max_z_mm": n.max_z}
            for n in printer.nozzles
        ],
        "all_nozzle_reach_mm": reach(printer),
        "presets": sorted(printer.presets),
        "default_presets": dict(printer.default_presets),
        "max_filaments": printer.max_filaments,
        "default_center": list(printer.default_center),
        "template": str(template_path(printer)),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Show the printer profiles the Panda Panda Panda scripts support.")
    parser.add_argument("--printer", default=None, help=f"Printer key (default: all). One of {sorted(PRINTERS)}.")
    args = parser.parse_args(argv)
    try:
        keys = [get_printer(args.printer).key] if args.printer else sorted(PRINTERS)
    except ValueError as exc:
        print(json.dumps({"verdict": "BLOCKED", "error": str(exc)}, indent=2))
        return 2
    print(json.dumps({"default": resolve_printer().key, "printers": [describe(PRINTERS[k]) for k in keys]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
