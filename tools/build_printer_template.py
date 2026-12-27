#!/usr/bin/env python3
"""Regenerate a bundled project_settings template from Bambu Studio's official system profiles.

Maintainer tool (not installed by install.sh, not needed at runtime). It resolves the
`inherits` / `include` chains of the official machine, process, and filament presets that ship in
a Bambu Studio source checkout and lays them out the way Bambu Studio writes
`Metadata/project_settings.config` for an unsliced project:

    FullPrintConfig defaults  <-  process preset  <-  printer preset  <-  N x filament preset

Keys that no preset defines keep their Bambu Studio defaults, which are taken from the existing
P2S template (it carries every key Bambu Studio 2.9 writes). Filament colors extend the P2S template's
four, and the per-nozzle flush table is computed for them with `bambu_3mf_pack.build_flush_matrix`.

Usage:
    git clone --depth 1 --branch v02.09.02.62 https://github.com/bambulab/BambuStudio
    python3 tools/build_printer_template.py --studio-src BambuStudio --printer h2d \
        --output data/bambu_h2d_project_settings_template.json
    python3 tools/build_printer_template.py --studio-src BambuStudio --printer h2c \
        --output data/bambu_h2c_project_settings_template.json
    for n in 0.2 0.6 0.8; do python3 tools/build_printer_template.py --studio-src BambuStudio --printer h2c \
        --nozzle $n --output data/bambu_h2c_${n}_project_settings_template.json; done

An installed macOS Bambu Studio works too: `--studio-src /Applications/BambuStudio.app/Contents`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import bambu_3mf_pack  # noqa: E402
import bambu_printers  # noqa: E402

PRESET_OVERRIDES_KEY = bambu_printers.PRESET_OVERRIDES_KEY

# Preset bookkeeping fields that never appear as settings in project_settings.config.
META_KEYS = frozenset(
    {
        "type", "name", "from", "setting_id", "instantiation", "description", "include", "inherits",
        "filament_id", "renamed_from", "compatible_printers", "compatible_printers_condition",
        "compatible_prints", "compatible_prints_condition",
    }
)
# Filament settings that Bambu Studio leaves at their defaults for the bundled PLA preset; they are
# stored once per filament. Source: s_Preset_filament_options in src/libslic3r/Preset.cpp.
PER_FILAMENT_DEFAULT_KEYS = (
    "close_optional_fan_first_x_layers", "enable_overhang_bridge_fan", "enable_pressure_advance",
    "filament_retract_length_toolchange", "filament_retract_restart_extra_toolchange",
    "first_x_layer_optional_fan_speed", "first_x_layer_part_fan_speed", "ironing_fan_speed",
    "min_temperature_when_ec", "optional_cooling_fan_speed", "optional_fan_full_speed_layer",
    "overhang_threshold_participating_cooling", "pre_start_fan_time", "pressure_advance",
)
# Filament settings whose value count differs per filament; Bambu Studio records each filament's count in
# `filament_dev_value_count` so it can split the joined arrays again (filament_dev_options in PrintConfig.cpp).
FILAMENT_DEV_KEYS = (
    "filament_dev_ams_drying_ams_limitations", "filament_dev_ams_drying_temperature", "filament_dev_ams_drying_time",
    "filament_dev_ams_drying_heat_distortion_temperature", "filament_dev_chamber_drying_bed_temperature",
    "filament_dev_chamber_drying_time", "filament_dev_drying_softening_temperature",
    "filament_dev_drying_cooling_temperature",
)
POINT_KEYS = ("best_object_pos", "default_wipe_tower_pos")
# Default colors for filament slots past the P2S template's four (green, orange, purple, black).
EXTRA_FILAMENT_COLORS = ("#28A55A", "#F08228", "#8C46C8", "#282828")
PIPELINE_TUNED_KEYS = ("sparse_infill_density", "sparse_infill_pattern", "support_on_build_plate_only")


class Profiles:
    def __init__(self, studio_src: Path) -> None:
        root = studio_src / "resources" / "profiles" / "BBL"
        if not root.is_dir():
            raise FileNotFoundError(f"{root} not found; pass a Bambu Studio source checkout via --studio-src")
        self.index: Dict[tuple, Dict[str, Any]] = {}
        for kind in ("machine", "process", "filament"):
            for path in sorted((root / kind).rglob("*.json")):
                data = json.loads(path.read_text(encoding="utf-8"))
                self.index[(kind, data.get("name", path.stem))] = data

    def resolve(self, kind: str, name: str) -> Dict[str, Any]:
        """Flatten a preset: parent first, then `include` fragments (machine G-code), then own keys."""
        if (kind, name) not in self.index:
            raise KeyError(f"{kind} preset {name!r} not found in the Bambu Studio checkout")
        data = self.index[(kind, name)]
        out: Dict[str, Any] = {}
        if data.get("inherits"):
            out.update(self.resolve(kind, data["inherits"]))
        for fragment in data.get("include") or []:
            out.update(self.resolve(kind, fragment))
        out.update({k: v for k, v in data.items() if k not in META_KEYS})
        return out

    def raw(self, kind: str, name: str) -> Dict[str, Any]:
        return self.index[(kind, name)]


def _shape_like(reference: Any, value: Any, key: str) -> Any:
    """Match the scalar/list shape Bambu Studio serializes for this key."""
    if isinstance(reference, str) and isinstance(value, list):
        value = value[0] if value else ""
    elif isinstance(reference, list) and not isinstance(value, list):
        value = [value]
    if key in POINT_KEYS and isinstance(value, str):
        value = value.lower().replace("x", ",")
    if key == "extruder_offset":
        value = [str(v).lower() for v in value]
    return value


def build(
    studio_src: Path, printer_key: str, reference_template: Path, nozzle: str = "0.4", n_fil: Optional[int] = None
) -> Dict[str, Any]:
    printer = bambu_printers.get_printer(printer_key, nozzle)
    spec = template_spec(printer_key, printer.nozzle_mm)
    profiles = Profiles(studio_src)
    reference = json.loads(reference_template.read_text(encoding="utf-8"))
    reference.pop(PRESET_OVERRIDES_KEY, None)

    machine = profiles.resolve("machine", spec["machine"])
    process = profiles.resolve("process", spec["base_process"])
    filament = profiles.resolve("filament", spec["filament"])
    n_fil = n_fil or printer.template_filaments
    n_ext = len(machine["nozzle_diameter"])
    n_fil_variants = len(filament.get("filament_extruder_variant") or [""])

    out: Dict[str, Any] = {}
    for key, ref_val in reference.items():
        if key in filament:  # filament presets are applied last, one copy of every array per filament
            val = filament[key]
            if isinstance(val, list):
                out[key] = list(val) * n_fil
            else:
                out[key] = [val] * n_fil if isinstance(ref_val, list) else val
        elif key in machine:
            out[key] = _shape_like(ref_val, machine[key], key)
        elif key in process:
            out[key] = _shape_like(ref_val, process[key], key)
        else:
            out[key] = ref_val

    for key in PER_FILAMENT_DEFAULT_KEYS:
        if key in reference and key not in filament and reference[key]:
            out[key] = [reference[key][0]] * n_fil

    colors = (list(reference["filament_colour"]) + list(EXTRA_FILAMENT_COLORS) + list(bambu_3mf_pack.EXTRA_SLOT_COLORS))[:n_fil]
    if len(colors) != n_fil:
        raise ValueError(f"need {n_fil} default filament colors, have {len(colors)}")
    nozzle_volumes = bambu_3mf_pack.project_nozzle_volumes(out, printer)

    bed_x = printer.bed_mm[0]
    tower_pos = [float(p) for p in str(out["default_wipe_tower_pos"]).split(",")]
    base_process_name = spec["base_process"]
    project_values: Dict[str, Any] = (
        {
            "name": "project_settings",
            "from": "project",
            "print_settings_id": base_process_name,
            "inherits": base_process_name,
            "printer_settings_id": spec["machine"],
            "filament_settings_id": [spec["filament"]] * n_fil,
            "filament_ids": [profiles_filament_id(profiles, spec["filament"])] * n_fil,
            "filament_self_index": [str(i + 1) for i in range(n_fil) for _ in range(n_fil_variants)],
            "filament_colour": colors,
            "default_filament_colour": [""] * n_fil,
            "flush_volumes_matrix": bambu_3mf_pack.build_flush_matrix(colors, nozzle_volumes),
            "flush_volumes_vector": ["140"] * (2 * n_fil),
            "flush_multiplier": ["0.80"] * n_ext,
            "flush_multiplier_fast": [reference["flush_multiplier_fast"][0]] * n_ext,
            "filament_map": ["1"] * n_fil,
            "filament_map_mode": "Auto For Flush",
            "filament_volume_map": ["0"] * n_fil,
            "filament_diameter_map": [machine["nozzle_diameter"][0]] * n_fil,
            "different_settings_to_system": [""] * (n_fil + 2),
            "inherits_group": [""] * (n_fil + 2),
            "print_compatible_printers": list(profiles.raw("process", base_process_name).get("compatible_printers") or [spec["machine"]]),
            "nozzle_volume_type": list(machine.get("default_nozzle_volume_type") or ["Standard"] * n_ext),
            "extruder_nozzle_count": ["1"] * n_ext,
            "extruder_nozzle_diameter": list(machine["nozzle_diameter"]),
            "extruder_nozzle_volume_type": list(machine.get("default_nozzle_volume_type") or ["Standard"] * n_ext),
            # "<slots>#<units>" per nozzle. Assume one four-slot AMS per nozzle (the template's 8 filaments) so
            # automatic nozzle grouping has room; `pack --ams-status` replaces it with the real layout.
            "extruder_ams_count": ["1#0|4#1"] * n_ext,
            "curr_bed_type": spec["bed_type"],
            "wipe_tower_x": [spec.get("wipe_tower_x") or f"{tower_pos[0] * bed_x:.3f}"],
            "wipe_tower_y": [spec["wipe_tower_y"]],
            "enable_prime_tower": "1",
            "timelapse_type": "0",
        }
    )
    project_values["filament_dev_value_count"] = [
        f"{key}:{','.join([str(len(filament[key]))] * n_fil)}"
        for key in sorted(FILAMENT_DEV_KEYS)
        if isinstance(filament.get(key), list) and key in out
    ]
    if n_ext > 1:
        # Global slot id of each installed hotend. Bambu Studio 2.9 finds no usable nozzle on a dual-nozzle
        # plate when this list is empty ("No valid nozzle found. Please check nozzle count.").
        project_values["extruder_nozzle_slot"] = bambu_printers.extruder_nozzle_slots(
            machine.get("extruder_max_nozzle_count") or ["1"] * n_ext
        )
    if n_ext == 1:
        # Single-nozzle printers serialize these like the P2S template: a scalar flush multiplier and no
        # per-nozzle AMS layout.
        project_values["flush_multiplier"] = "0.80"
        project_values["extruder_ams_count"] = list(reference["extruder_ams_count"])
    # Pipeline tuning the P2S template already carries, so every printer slices with the same defaults.
    project_values.update({key: reference[key] for key in PIPELINE_TUNED_KEYS})
    out.update(project_values)
    project_keys = frozenset(project_values)

    # Per-preset deltas so a packed plate matches the system preset it names, not just its layer height.
    overrides: Dict[str, Dict[str, Any]] = {}
    for preset in sorted(printer.presets):
        if preset == base_process_name:
            continue
        resolved = profiles.resolve("process", preset)
        delta = {}
        for key in sorted(set(resolved) | set(process)):
            if key not in reference or key in project_keys or key in machine or key in filament:
                continue
            new_val = _shape_like(reference[key], resolved.get(key, reference[key]), key)
            if new_val != out[key]:
                delta[key] = new_val
        overrides[preset] = delta
    out[PRESET_OVERRIDES_KEY] = overrides
    return out


def profiles_filament_id(profiles: Profiles, name: str) -> str:
    data = profiles.raw("filament", name)
    while "filament_id" not in data and data.get("inherits"):
        data = profiles.raw("filament", data["inherits"])
    return str(data.get("filament_id", ""))


TEMPLATE_SPECS: Dict[str, Dict[str, str]] = {
    # The A1 and A1 mini official default_wipe_tower_pos is 0x1 (back-left corner), which would put the tower
    # on the plate edge; keep it inside the plate instead.
    "a1": {
        "machine": "Bambu Lab A1 0.4 nozzle",
        "base_process": "0.20mm Standard @BBL A1",
        "filament": "Bambu PLA Basic @BBL A1",
        "bed_type": "Textured PEI Plate",
        "wipe_tower_x": "15.000",
        "wipe_tower_y": "206.362",
    },
    "a1_mini": {
        "machine": "Bambu Lab A1 mini 0.4 nozzle",
        "base_process": "0.20mm Standard @BBL A1M",
        "filament": "Bambu PLA Basic @BBL A1M",
        "bed_type": "Textured PEI Plate",
        "wipe_tower_x": "15.000",
        "wipe_tower_y": "130.000",
    },
    "x1c": {
        "machine": "Bambu Lab X1 Carbon 0.4 nozzle",
        "base_process": "0.20mm Standard @BBL X1C",
        "filament": "Bambu PLA Basic @BBL X1C",
        "bed_type": "Textured PEI Plate",
        "wipe_tower_y": "206.362",
    },
    "x1e": {
        "machine": "Bambu Lab X1E 0.4 nozzle",
        "base_process": "0.20mm Standard @BBL X1C",
        "filament": "Bambu PLA Basic @BBL X1C",
        "bed_type": "Textured PEI Plate",
        "wipe_tower_y": "206.362",
    },
    "p1s": {
        "machine": "Bambu Lab P1S 0.4 nozzle",
        "base_process": "0.20mm Standard @BBL X1C",
        "filament": "Bambu PLA Basic @BBL P1S 0.4 nozzle",
        "bed_type": "Textured PEI Plate",
        "wipe_tower_y": "206.362",
    },
    "p1p": {
        "machine": "Bambu Lab P1P 0.4 nozzle",
        "base_process": "0.20mm Standard @BBL P1P",
        "filament": "Bambu PLA Basic @BBL P1P",
        "bed_type": "Textured PEI Plate",
        "wipe_tower_y": "206.362",
    },
    "h2s": {
        "machine": "Bambu Lab H2S 0.4 nozzle",
        "base_process": "0.20mm Standard @BBL H2S",
        "filament": "Bambu PLA Basic @BBL H2S",
        "bed_type": "Textured PEI Plate",
        "wipe_tower_y": "249.128",
    },
    "h2d": {
        "machine": "Bambu Lab H2D 0.4 nozzle",
        "base_process": "0.20mm Standard @BBL H2D",
        "filament": "Bambu PLA Basic @BBL H2D",
        "bed_type": "Textured PEI Plate",
        "wipe_tower_y": "249.128",
    },
    "h2d_pro": {
        "machine": "Bambu Lab H2D Pro 0.4 nozzle",
        "base_process": "0.20mm Standard @BBL H2DP",
        "filament": "Bambu PLA Basic @BBL H2DP",
        "bed_type": "Textured PEI Plate",
        "wipe_tower_y": "249.128",
    },
    "h2c": {
        "machine": "Bambu Lab H2C 0.4 nozzle",
        "base_process": "0.20mm Standard @BBL H2C",
        "filament": "Bambu PLA Basic @BBL H2C",
        "bed_type": "Textured PEI Plate",
        "wipe_tower_y": "249.128",
    },
    # Six of seven X2D 0.4 mm presets set prime_tower_width=60 (plus 8 mm rib and 3 mm auto-brim = 71 mm),
    # so park wipe_tower_y at 183 mm to stay cleanly inside the 256 mm plate depth.
    "x2d": {
        "machine": "Bambu Lab X2D 0.4 nozzle",
        "base_process": "0.20mm Standard @BBL X2D",
        "filament": "Bambu PLA Basic @BBL X2D 0.4 nozzle",
        "bed_type": "Textured PEI Plate",
        "wipe_tower_y": "183.000",
    },
}


def check_filament_layout(studio_src: Path, printer_key: str, reference_template: Path, nozzle: str, built: Dict[str, Any]) -> None:
    """Fail when the keys that grow per filament differ from bambu_3mf_pack.PER_FILAMENT_KEYS.

    `pack` grows templates to the AMS slots a plate uses by copying filament 1's block of every key in that list.
    Building once more with one extra filament shows which keys Bambu Studio lays out per filament.
    """
    count = len(built["filament_colour"])
    bigger = build(studio_src, printer_key, reference_template, nozzle, n_fil=count + 1)
    special = {"filament_colour", "filament_self_index", "filament_dev_value_count", "flush_volumes_matrix"}
    grows = {
        k for k, v in built.items()
        if isinstance(v, list) and len(bigger.get(k) or []) != len(v) and k not in special
    }
    missing, stale = grows - bambu_3mf_pack.PER_FILAMENT_KEYS, bambu_3mf_pack.PER_FILAMENT_KEYS - grows
    if missing or stale:
        raise SystemExit(
            "Per-filament keys changed; update PER_FILAMENT_KEYS in scripts/bambu_3mf_pack.py.\n"
            f"  new per-filament keys: {sorted(missing)}\n  no longer per filament: {sorted(stale)}"
        )


def template_spec(printer_key: str, nozzle: str) -> Dict[str, str]:
    """Official presets a template is built from. Other nozzle sizes use Bambu Studio's "<name> <size> nozzle" presets."""
    spec = dict(TEMPLATE_SPECS[printer_key])
    if nozzle != bambu_printers.DEFAULT_NOZZLE_MM:
        suffix = f" {nozzle} nozzle"
        spec["machine"] = spec["machine"].replace(" 0.4 nozzle", suffix)
        if spec["filament"].endswith(" 0.4 nozzle"):
            spec["filament"] = spec["filament"].removesuffix(" 0.4 nozzle") + suffix
        else:
            spec["filament"] += suffix
        spec["base_process"] = NOZZLE_BASE_PROCESS[(printer_key, nozzle)]
    return spec


# Bambu Studio's default_print_profile for each extra nozzle size.
NOZZLE_BASE_PROCESS: Dict[tuple, str] = {
    ("h2c", "0.2"): "0.10mm Standard @BBL H2C 0.2 nozzle",
    ("h2c", "0.6"): "0.30mm Standard @BBL H2C 0.6 nozzle",
    ("h2c", "0.8"): "0.40mm Standard @BBL H2C 0.8 nozzle",
    ("x2d", "0.2"): "0.10mm Standard @BBL X2D 0.2 nozzle",
    ("x2d", "0.6"): "0.30mm Standard @BBL X2D 0.6 nozzle",
    ("x2d", "0.8"): "0.40mm Standard @BBL X2D 0.8 nozzle",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--studio-src", required=True, help="Path to a Bambu Studio source checkout.")
    parser.add_argument("--printer", required=True, choices=sorted(TEMPLATE_SPECS))
    parser.add_argument("--nozzle", default=bambu_printers.DEFAULT_NOZZLE_MM, help="Nozzle diameter in mm (default 0.4).")
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--reference-template",
        default=str(REPO_ROOT / "data" / "bambu_p2s_project_settings_template.json"),
        help="Existing template that supplies the full key set and Bambu Studio default values.",
    )
    args = parser.parse_args()
    result = build(Path(args.studio_src), args.printer, Path(args.reference_template), args.nozzle)
    check_filament_layout(Path(args.studio_src), args.printer, Path(args.reference_template), args.nozzle, result)
    Path(args.output).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": args.output, "keys": len(result), "presets": sorted(result[PRESET_OVERRIDES_KEY])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
