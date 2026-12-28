#!/usr/bin/env python3
"""Bambu Studio .3mf packager, single-pass paint_color remapper, and pre-slice plate auditor."""

from __future__ import annotations

import argparse
import ast
import colorsys
import html
import json
import math
import os
import re
import struct
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bambu_cad_preview  # noqa: E402
import bambu_printers  # noqa: E402


OFFICIAL_P2S_PRESETS = bambu_printers.PRINTERS["p2s"].presets
SLOT_TO_PAINT_CODE = bambu_printers.SLOT_TO_PAINT_CODE
# Per-filament settings in a bundled template: each filament owns one equal-sized block (one value per nozzle variant).
# Growing a plate past the template's filament count appends copies of filament 1's block. The list is what
# tools/build_printer_template.py lays out per filament; it checks the list every time it regenerates a template.
PER_FILAMENT_KEYS: FrozenSet[str] = frozenset(
    {
        "activate_air_filtration", "additional_cooling_fan_speed", "additional_fan_full_speed_layer",
        "chamber_temperatures", "circle_compensation_speed", "close_additional_fan_first_x_layers",
        "close_fan_the_first_x_layers", "close_optional_fan_first_x_layers", "complete_print_exhaust_fan_speed",
        "cool_plate_temp", "cool_plate_temp_initial_layer", "cooling_perimeter_transition_distance",
        "cooling_slowdown_logic", "counter_coef_1", "counter_coef_2", "counter_coef_3", "counter_limit_max",
        "counter_limit_min", "default_filament_colour", "diameter_limit", "different_settings_to_system",
        "during_print_exhaust_fan_speed", "effect_plate_temp", "effect_plate_temp_initial_layer",
        "enable_overhang_bridge_fan", "enable_pressure_advance", "eng_plate_temp", "eng_plate_temp_initial_layer",
        "fan_cooling_layer_time", "fan_max_speed", "fan_min_speed", "filament_adaptive_volumetric_speed",
        "filament_adhesiveness_category", "filament_bridge_speed", "filament_change_length",
        "filament_change_length_nc", "filament_cooling_before_tower", "filament_cost", "filament_density",
        "filament_deretraction_speed", "filament_dev_ams_drying_ams_limitations",
        "filament_dev_ams_drying_heat_distortion_temperature", "filament_dev_ams_drying_temperature",
        "filament_dev_ams_drying_time", "filament_dev_chamber_drying_bed_temperature",
        "filament_dev_chamber_drying_time", "filament_dev_drying_cooling_temperature",
        "filament_dev_drying_softening_temperature", "filament_diameter", "filament_diameter_map",
        "filament_enable_overhang_speed", "filament_end_gcode", "filament_extruder_compatibility",
        "filament_extruder_variant", "filament_flow_ratio", "filament_flush_temp", "filament_flush_temp_fast",
        "filament_flush_volumetric_speed", "filament_idle_travel_cooling_enabled", "filament_ids",
        "filament_is_support", "filament_long_retractions_when_cut", "filament_map",
        "filament_max_volumetric_speed", "filament_metal_stickiness", "filament_minimal_purge_on_wipe_tower",
        "filament_overhang_1_4_speed", "filament_overhang_2_4_speed", "filament_overhang_3_4_speed",
        "filament_overhang_4_4_speed", "filament_overhang_totally_speed", "filament_pre_cooling_temperature",
        "filament_pre_cooling_temperature_nc", "filament_pre_heating_enabled", "filament_preheat_temperature_delta",
        "filament_prime_tower_speed_factor_curve", "filament_prime_volume", "filament_prime_volume_nc",
        "filament_printable", "filament_ramming_travel_time", "filament_ramming_travel_time_nc",
        "filament_ramming_volumetric_speed", "filament_ramming_volumetric_speed_nc", "filament_retract_before_wipe",
        "filament_retract_length_nc", "filament_retract_length_toolchange", "filament_retract_restart_extra",
        "filament_retract_restart_extra_toolchange", "filament_retract_when_changing_layer",
        "filament_retraction_distances_when_cut", "filament_retraction_length",
        "filament_retraction_minimum_travel", "filament_retraction_speed", "filament_scarf_gap",
        "filament_scarf_height", "filament_scarf_length", "filament_scarf_seam_type", "filament_settings_id",
        "filament_shrink", "filament_soluble", "filament_start_gcode",
        "filament_tower_interface_pre_extrusion_dist", "filament_tower_interface_pre_extrusion_length",
        "filament_tower_interface_print_temp", "filament_tower_interface_purge_volume",
        "filament_tower_ironing_area", "filament_type", "filament_velocity_adaptation_factor", "filament_vendor",
        "filament_volume_map", "filament_wipe", "filament_wipe_distance", "filament_z_hop", "filament_z_hop_types",
        "fins_extrude_safe_temp", "first_x_layer_fan_speed", "first_x_layer_optional_fan_speed",
        "first_x_layer_part_fan_speed", "flush_volumes_vector", "full_fan_speed_layer", "hole_coef_1",
        "hole_coef_2", "hole_coef_3", "hole_limit_max", "hole_limit_min", "hot_plate_temp",
        "hot_plate_temp_initial_layer", "impact_strength_z", "inherits_group", "ironing_fan_speed",
        "long_retractions_when_ec", "min_temperature_when_ec", "no_slow_down_for_cooling_on_outwalls",
        "nozzle_temperature", "nozzle_temperature_initial_layer", "nozzle_temperature_range_high",
        "nozzle_temperature_range_low", "optional_cooling_fan_speed", "optional_fan_full_speed_layer",
        "overhang_fan_speed", "overhang_fan_threshold", "overhang_threshold_participating_cooling",
        "override_process_overhang_speed", "pre_start_fan_time", "pressure_advance", "reduce_fan_stop_start_freq",
        "required_nozzle_HRC", "retraction_distances_when_ec", "slow_down_for_layer_cooling",
        "slow_down_layer_time", "slow_down_min_speed", "supertack_plate_temp", "supertack_plate_temp_initial_layer",
        "temperature_vitrification", "textured_plate_temp", "textured_plate_temp_initial_layer",
        "volumetric_speed_coefficients"
    }
)
# Keys that also carry two non-filament entries (Bambu Studio stores process and printer entries first).
PER_FILAMENT_EXTRA_ENTRIES = {"different_settings_to_system": 2, "inherits_group": 2}
# Default colors for filament slots the template does not define (slots 5+ on the P2S, 9+ on the H2 printers).
EXTRA_SLOT_COLORS = (
    "#28A55A", "#F08228", "#8C46C8", "#282828", "#E05A9B", "#3CB4C8", "#9B6E3C", "#A0A0A0",
    "#6E8C28", "#C83C3C", "#3C5AC8", "#E6C850", "#50A08C", "#B48CDC", "#F0A078", "#5A5A78",
    "#C8DC64", "#8C2850", "#78B4F0", "#D2B48C", "#2850A0", "#F05050", "#64C864", "#B4B4DC",
)
PAINT_CODE_TO_SLOT = {code: slot for slot, code in SLOT_TO_PAINT_CODE.items()}
PAINT_ATTR_RE = re.compile(r'paint_color="([^"]+)"')
BED_MIN_XY = 0.0
BED_MAX_XY = 256.0
DEFAULT_MIN_GAP_MM = 6.0
MIN_DARK_TO_LIGHT_FLUSH = 0.75
DEFAULT_TEMPLATE_PATH = bambu_printers.template_path(bambu_printers.PRINTERS["p2s"])
AUTO_PRIME_TOWER_BRIM_MM = 3.0
MAX_AUTO_FLUSH_MM3 = 900
DEFAULT_NOZZLE_VOLUME_MM3 = 130.0

# Verified Bambu Studio 2.9.2.62 filament presets (temperatures in C, density in g/cm^3, MVS in mm^3/s, cooling in %).
MATERIAL_PRESETS: Dict[str, Dict[str, Any]] = {
    "pla": {
        "filament_type": "PLA",
        "settings_prefix": "Bambu PLA Basic",
        "nozzle_temperature": "220",
        "nozzle_temperature_initial_layer": "220",
        "bed_temp": "55",
        "bed_temp_initial": "55",
        "filament_density": "1.26",
        "filament_max_volumetric_speed": "21",
        "filament_flow_ratio": "0.98",
        "filament_cost": "15.99",
        "fan_min_speed": "100",
        "fan_max_speed": "100",
        "aux_fan_speed": "70",
        "overhang_fan_speed": "100",
        "close_fan_the_first_x_layers": "1",
        "abrasive": False,
        "needs_enclosure": False,
    },
    "pla-matte": {
        "filament_type": "PLA",
        "settings_prefix": "Bambu PLA Matte",
        "nozzle_temperature": "220",
        "nozzle_temperature_initial_layer": "220",
        "bed_temp": "55",
        "bed_temp_initial": "55",
        "filament_density": "1.32",
        "filament_max_volumetric_speed": "22",
        "filament_flow_ratio": "0.98",
        "filament_cost": "15.99",
        "fan_min_speed": "100",
        "fan_max_speed": "100",
        "aux_fan_speed": "70",
        "overhang_fan_speed": "100",
        "close_fan_the_first_x_layers": "1",
        "abrasive": False,
        "needs_enclosure": False,
    },
    "pla-silk": {
        "filament_type": "PLA",
        "settings_prefix": "Bambu PLA Silk",
        "nozzle_temperature": "230",
        "nozzle_temperature_initial_layer": "230",
        "bed_temp": "55",
        "bed_temp_initial": "55",
        "filament_density": "1.32",
        "filament_max_volumetric_speed": "12",
        "filament_flow_ratio": "0.98",
        "filament_cost": "21.99",
        "fan_min_speed": "100",
        "fan_max_speed": "100",
        "aux_fan_speed": "70",
        "overhang_fan_speed": "100",
        "close_fan_the_first_x_layers": "1",
        "abrasive": False,
        "needs_enclosure": False,
    },
    "pla-cf": {
        "filament_type": "PLA-CF",
        "settings_prefix": "Bambu PLA-CF",
        "nozzle_temperature": "230",
        "nozzle_temperature_initial_layer": "230",
        "bed_temp": "55",
        "bed_temp_initial": "55",
        "filament_density": "1.22",
        "filament_max_volumetric_speed": "15",
        "filament_flow_ratio": "0.98",
        "filament_cost": "31.99",
        "fan_min_speed": "100",
        "fan_max_speed": "100",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "100",
        "close_fan_the_first_x_layers": "1",
        "abrasive": True,
        "needs_enclosure": False,
    },
    "petg-hf": {
        "filament_type": "PETG",
        "settings_prefix": "Bambu PETG HF",
        "nozzle_temperature": "245",
        "nozzle_temperature_initial_layer": "230",
        "bed_temp": "70",
        "bed_temp_initial": "70",
        "filament_density": "1.28",
        "filament_max_volumetric_speed": "21",
        "filament_flow_ratio": "0.95",
        "filament_cost": "15.99",
        "fan_min_speed": "20",
        "fan_max_speed": "40",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "100",
        "close_fan_the_first_x_layers": "3",
        "abrasive": False,
        "needs_enclosure": False,
    },
    "petg": {
        "filament_type": "PETG",
        "settings_prefix": "Bambu PETG Basic",
        "nozzle_temperature": "255",
        "nozzle_temperature_initial_layer": "245",
        "bed_temp": "70",
        "bed_temp_initial": "70",
        "filament_density": "1.25",
        "filament_max_volumetric_speed": "15",
        "filament_flow_ratio": "0.95",
        "filament_cost": "13.99",
        "fan_min_speed": "20",
        "fan_max_speed": "40",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "50",
        "close_fan_the_first_x_layers": "3",
        "abrasive": False,
        "needs_enclosure": False,
    },
    "petg-cf": {
        "filament_type": "PETG-CF",
        "settings_prefix": "Bambu PETG-CF",
        "nozzle_temperature": "255",
        "nozzle_temperature_initial_layer": "255",
        "bed_temp": "70",
        "bed_temp_initial": "70",
        "filament_density": "1.25",
        "filament_max_volumetric_speed": "11.5",
        "filament_flow_ratio": "0.95",
        "filament_cost": "31.99",
        "fan_min_speed": "5",
        "fan_max_speed": "40",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "100",
        "close_fan_the_first_x_layers": "3",
        "abrasive": True,
        "needs_enclosure": False,
    },
    "abs": {
        "filament_type": "ABS",
        "settings_prefix": "Bambu ABS",
        "nozzle_temperature": "270",
        "nozzle_temperature_initial_layer": "260",
        "bed_temp": "90",
        "bed_temp_initial": "90",
        "filament_density": "1.04",
        "filament_max_volumetric_speed": "16",
        "filament_flow_ratio": "0.95",
        "filament_cost": "15.99",
        "fan_min_speed": "10",
        "fan_max_speed": "60",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "80",
        "close_fan_the_first_x_layers": "3",
        "abrasive": False,
        "needs_enclosure": True,
    },
    "asa": {
        "filament_type": "ASA",
        "settings_prefix": "Bambu ASA",
        "nozzle_temperature": "270",
        "nozzle_temperature_initial_layer": "270",
        "bed_temp": "100",
        "bed_temp_initial": "100",
        "filament_density": "1.05",
        "filament_max_volumetric_speed": "18",
        "filament_flow_ratio": "0.95",
        "filament_cost": "26.99",
        "fan_min_speed": "25",
        "fan_max_speed": "35",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "80",
        "close_fan_the_first_x_layers": "3",
        "abrasive": False,
        "needs_enclosure": True,
    },
    "tpu": {
        "filament_type": "TPU",
        "settings_prefix": "Bambu TPU 95A HF",
        "nozzle_temperature": "230",
        "nozzle_temperature_initial_layer": "230",
        "bed_temp": "35",
        "bed_temp_initial": "35",
        "filament_density": "1.22",
        "filament_max_volumetric_speed": "12",
        "filament_flow_ratio": "1",
        "filament_cost": "38.99",
        "fan_min_speed": "100",
        "fan_max_speed": "100",
        "aux_fan_speed": "70",
        "overhang_fan_speed": "100",
        "close_fan_the_first_x_layers": "1",
        "abrasive": False,
        "needs_enclosure": False,
    },
    "tpu-ams": {
        "filament_type": "TPU-AMS",
        "settings_prefix": "Bambu TPU for AMS",
        "nozzle_temperature": "230",
        "nozzle_temperature_initial_layer": "230",
        "bed_temp": "35",
        "bed_temp_initial": "35",
        "filament_density": "1.26",
        "filament_max_volumetric_speed": "18",
        "filament_flow_ratio": "0.97",
        "filament_cost": "34.99",
        "fan_min_speed": "20",
        "fan_max_speed": "40",
        "aux_fan_speed": "70",
        "overhang_fan_speed": "100",
        "close_fan_the_first_x_layers": "1",
        "abrasive": False,
        "needs_enclosure": False,
    },
    "pc": {
        "filament_type": "PC",
        "settings_prefix": "Bambu PC",
        "nozzle_temperature": "280",
        "nozzle_temperature_initial_layer": "270",
        "bed_temp": "110",
        "bed_temp_initial": "110",
        "filament_density": "1.185",
        "filament_max_volumetric_speed": "18",
        "filament_flow_ratio": "0.94",
        "filament_cost": "36.99",
        "fan_min_speed": "10",
        "fan_max_speed": "40",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "60",
        "close_fan_the_first_x_layers": "3",
        "abrasive": False,
        "needs_enclosure": True,
    },
    "pp": {
        "filament_type": "PP",
        "settings_prefix": "Generic PP",
        "nozzle_temperature": "230",
        "nozzle_temperature_initial_layer": "230",
        "bed_temp": "85",
        "bed_temp_initial": "85",
        "filament_density": "0.90",
        "filament_max_volumetric_speed": "12",
        "filament_flow_ratio": "0.98",
        "filament_cost": "45.00",
        "fan_min_speed": "20",
        "fan_max_speed": "40",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "50",
        "close_fan_the_first_x_layers": "3",
        "abrasive": False,
        "needs_enclosure": True,
    },
    "pa-cf": {
        "filament_type": "PA-CF",
        "settings_prefix": "Bambu PA6-CF",
        "nozzle_temperature": "275",
        "nozzle_temperature_initial_layer": "275",
        "bed_temp": "100",
        "bed_temp_initial": "100",
        "filament_density": "1.09",
        "filament_max_volumetric_speed": "8",
        "filament_flow_ratio": "0.96",
        "filament_cost": "79.99",
        "fan_min_speed": "10",
        "fan_max_speed": "30",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "40",
        "close_fan_the_first_x_layers": "3",
        "abrasive": True,
        "needs_enclosure": True,
    },
    "paht-cf": {
        "filament_type": "PA-CF",
        "settings_prefix": "Bambu PAHT-CF",
        "nozzle_temperature": "290",
        "nozzle_temperature_initial_layer": "290",
        "bed_temp": "100",
        "bed_temp_initial": "100",
        "filament_density": "1.06",
        "filament_max_volumetric_speed": "8",
        "filament_flow_ratio": "0.96",
        "filament_cost": "91.99",
        "fan_min_speed": "10",
        "fan_max_speed": "30",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "40",
        "close_fan_the_first_x_layers": "3",
        "abrasive": True,
        "needs_enclosure": True,
    },
    "ppa-cf": {
        "filament_type": "PPA-CF",
        "settings_prefix": "Bambu PPA-CF",
        "nozzle_temperature": "290",
        "nozzle_temperature_initial_layer": "290",
        "bed_temp": "100",
        "bed_temp_initial": "100",
        "filament_density": "1.17",
        "filament_max_volumetric_speed": "8",
        "filament_flow_ratio": "0.96",
        "filament_cost": "195.99",
        "fan_min_speed": "10",
        "fan_max_speed": "30",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "40",
        "close_fan_the_first_x_layers": "3",
        "abrasive": True,
        "needs_enclosure": True,
    },
    "pps-cf": {
        "filament_type": "PPS-CF",
        "settings_prefix": "Bambu PPS-CF",
        "nozzle_temperature": "320",
        "nozzle_temperature_initial_layer": "320",
        "bed_temp": "110",
        "bed_temp_initial": "110",
        "filament_density": "1.28",
        "filament_max_volumetric_speed": "6",
        "filament_flow_ratio": "0.96",
        "filament_cost": "129.99",
        "fan_min_speed": "10",
        "fan_max_speed": "30",
        "aux_fan_speed": "0",
        "overhang_fan_speed": "40",
        "close_fan_the_first_x_layers": "3",
        "abrasive": True,
        "needs_enclosure": True,
    },
    "support-pla": {
        "filament_type": "PLA",
        "settings_prefix": "Bambu Support For PLA",
        "nozzle_temperature": "220",
        "nozzle_temperature_initial_layer": "220",
        "bed_temp": "55",
        "bed_temp_initial": "55",
        "filament_density": "1.30",
        "filament_max_volumetric_speed": "12",
        "filament_flow_ratio": "1",
        "filament_cost": "39.98",
        "fan_min_speed": "100",
        "fan_max_speed": "100",
        "aux_fan_speed": "70",
        "overhang_fan_speed": "100",
        "close_fan_the_first_x_layers": "1",
        "abrasive": False,
        "needs_enclosure": False,
    },
}

MATERIAL_CLI_CHOICES = tuple(MATERIAL_PRESETS.keys())


class AutoArrangeError(ValueError):
    """Raised when objects cannot fit onto a single plate (oversized part or multi-plate overflow)."""

    def __init__(
        self,
        message: str,
        *,
        oversized_objects: Optional[List[Dict[str, Any]]] = None,
        multi_plate_split: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        super().__init__(message)
        self.oversized_objects = list(oversized_objects or [])
        self.multi_plate_split = list(multi_plate_split or [])


def _normalize_material_preset_key(raw: Any) -> Optional[str]:
    text = str(raw or "").strip().lower().replace("_", "-")
    text = re.sub(r"\s+", "-", text)
    if not text:
        return None
    if text in MATERIAL_PRESETS:
        return text
    if "support" in text and "pla" in text:
        return "support-pla"
    if text.startswith("pla-matte"):
        return "pla-matte"
    if text.startswith("pla-silk"):
        return "pla-silk"
    if text.startswith("pla-cf"):
        return "pla-cf"
    if text.startswith("petg-hf"):
        return "petg-hf"
    if text.startswith("petg-cf"):
        return "petg-cf"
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
    if text.startswith("abs"):
        return "abs"
    if text.startswith("asa"):
        return "asa"
    if text.startswith("pc"):
        return "pc"
    if text == "pp" or text.startswith("pp-"):
        return "pp"
    if text.startswith("pla"):
        return "pla"
    return None


def _is_abrasive_material(raw: Any) -> bool:
    key = _normalize_material_preset_key(raw)
    if key and MATERIAL_PRESETS[key].get("abrasive"):
        return True
    upper = str(raw or "").strip().upper()
    return any(tok in upper for tok in ("-CF", "-GF", "GLOW", "CARBON", "GLASS"))


def _needs_enclosure_material(raw: Any) -> bool:
    key = _normalize_material_preset_key(raw)
    if key and MATERIAL_PRESETS[key].get("needs_enclosure"):
        return True
    upper = str(raw or "").strip().upper()
    return upper in ("ABS", "ASA", "PC", "PP", "PA", "PA-CF", "PAHT-CF", "PPA-CF", "PPS-CF")


def _set_per_filament_slot_value(proj: Dict[str, Any], key: str, slot_idx: int, n_fil: int, value: str) -> None:
    """Update one 0-based filament slot across a per-filament array using its dynamic per-key stride."""
    arr = proj.get(key)
    if not isinstance(arr, list) or n_fil <= 0 or len(arr) < n_fil or len(arr) % n_fil != 0:
        return
    stride = len(arr) // n_fil
    start = slot_idx * stride
    for sub in range(stride):
        arr[start + sub] = value


def _set_per_filament_slot_max_volumetric_speed(
    proj: Dict[str, Any], slot_idx: int, n_fil: int, value: str, *, keep_existing: bool = False
) -> None:
    """Update one slot's filament_max_volumetric_speed without raising diameter- or nozzle-specific template limits.

    When `keep_existing` is True (PLA matching the template baseline), positive template values are preserved
    verbatim (keeping 0.2 mm, Bowden, and High Flow variant limits intact). Otherwise each variant is capped at
    `min(existing, value)` so smaller nozzles never inherit 0.4 mm flow rates.
    """
    arr = proj.get("filament_max_volumetric_speed")
    if not isinstance(arr, list) or n_fil <= 0 or len(arr) < n_fil or len(arr) % n_fil != 0:
        return
    try:
        target = float(value)
    except (TypeError, ValueError):
        target = 0.0
    stride = len(arr) // n_fil
    start = slot_idx * stride
    for sub in range(stride):
        idx = start + sub
        try:
            cur_val = float(arr[idx])
        except (TypeError, ValueError):
            cur_val = 0.0
        if cur_val > 0.0 and (keep_existing or (target > 0.0 and cur_val <= target)):
            continue
        arr[idx] = value


def _apply_material_presets(
    proj: Dict[str, Any],
    profile: bambu_printers.PrinterProfile,
    material: str,
    *,
    slot_materials: Optional[Mapping[int, str]] = None,
    explicit_overrides: Optional[Mapping[str, Any]] = None,
    filaments_used: Optional[Sequence[int]] = None,
) -> List[str]:
    """Apply verified material preset parameters per slot using each key's actual template stride.

    Enforces 0.2 mm abrasive blocking and emits open-frame enclosure advisories.
    """
    notes: List[str] = []
    overrides = set(explicit_overrides or ())
    colors = proj.get("filament_colour")
    n_fil = len(colors) if isinstance(colors, list) and colors else profile.template_filaments
    default_key = _normalize_material_preset_key(material) or "pla"
    per_slot: Dict[int, str] = {}
    for k, v in (slot_materials or {}).items():
        mk = _normalize_material_preset_key(v)
        if mk:
            per_slot[int(k)] = mk

    should_mutate = default_key != "pla" or bool(per_slot)
    applied_labels: List[str] = []
    if should_mutate and n_fil > 0:
        bed_keys_normal = ("textured_plate_temp", "cool_plate_temp", "eng_plate_temp", "hot_plate_temp")
        bed_keys_init = (
            "textured_plate_temp_initial_layer",
            "cool_plate_temp_initial_layer",
            "eng_plate_temp_initial_layer",
            "hot_plate_temp_initial_layer",
        )
        for slot_idx in range(n_fil):
            slot_num = slot_idx + 1
            mkey = per_slot.get(slot_num, default_key)
            spec = MATERIAL_PRESETS[mkey]
            was_pla_slot = _project_filament_type(proj, slot_num).upper() == "PLA"
            if "filament_type" not in overrides:
                _set_per_filament_slot_value(proj, "filament_type", slot_idx, n_fil, spec["filament_type"])
            if "nozzle_temperature" not in overrides:
                _set_per_filament_slot_value(proj, "nozzle_temperature", slot_idx, n_fil, spec["nozzle_temperature"])
            if "nozzle_temperature_initial_layer" not in overrides:
                _set_per_filament_slot_value(
                    proj, "nozzle_temperature_initial_layer", slot_idx, n_fil, spec["nozzle_temperature_initial_layer"]
                )
            for bk in bed_keys_normal:
                if bk not in overrides:
                    _set_per_filament_slot_value(proj, bk, slot_idx, n_fil, spec["bed_temp"])
            for bk in bed_keys_init:
                if bk not in overrides:
                    _set_per_filament_slot_value(proj, bk, slot_idx, n_fil, spec["bed_temp_initial"])
            if "filament_density" not in overrides:
                _set_per_filament_slot_value(proj, "filament_density", slot_idx, n_fil, spec["filament_density"])
            if "filament_max_volumetric_speed" not in overrides:
                _set_per_filament_slot_max_volumetric_speed(
                    proj,
                    slot_idx,
                    n_fil,
                    spec["filament_max_volumetric_speed"],
                    keep_existing=(mkey == "pla" and was_pla_slot),
                )
            if "filament_flow_ratio" not in overrides:
                _set_per_filament_slot_value(proj, "filament_flow_ratio", slot_idx, n_fil, spec["filament_flow_ratio"])
            if "filament_cost" not in overrides:
                _set_per_filament_slot_value(proj, "filament_cost", slot_idx, n_fil, spec["filament_cost"])
            if "fan_min_speed" not in overrides:
                _set_per_filament_slot_value(proj, "fan_min_speed", slot_idx, n_fil, spec["fan_min_speed"])
            if "fan_max_speed" not in overrides:
                _set_per_filament_slot_value(proj, "fan_max_speed", slot_idx, n_fil, spec["fan_max_speed"])
            if "additional_cooling_fan_speed" not in overrides:
                _set_per_filament_slot_value(proj, "additional_cooling_fan_speed", slot_idx, n_fil, spec["aux_fan_speed"])
            if "optional_cooling_fan_speed" not in overrides:
                _set_per_filament_slot_value(proj, "optional_cooling_fan_speed", slot_idx, n_fil, spec["aux_fan_speed"])
            if "overhang_fan_speed" not in overrides:
                _set_per_filament_slot_value(proj, "overhang_fan_speed", slot_idx, n_fil, spec["overhang_fan_speed"])
            if "close_fan_the_first_x_layers" not in overrides:
                _set_per_filament_slot_value(
                    proj, "close_fan_the_first_x_layers", slot_idx, n_fil, spec["close_fan_the_first_x_layers"]
                )
            if "filament_settings_id" not in overrides:
                fsids = proj.get("filament_settings_id")
                if isinstance(fsids, list) and len(fsids) >= n_fil and len(fsids) % n_fil == 0:
                    stride = len(fsids) // n_fil
                    for sub in range(stride):
                        cur = str(fsids[slot_idx * stride + sub] or "")
                        if " @BBL " in cur:
                            suffix = cur.split(" @BBL ", 1)[1]
                            fsids[slot_idx * stride + sub] = f"{spec['settings_prefix']} @BBL {suffix}"
                        else:
                            fsids[slot_idx * stride + sub] = spec["settings_prefix"]
            if filaments_used is None or slot_num in filaments_used:
                applied_labels.append(f"slot {slot_num}={spec['settings_prefix']} ({spec['nozzle_temperature']}C/{spec['bed_temp']}C)")
        if applied_labels:
            notes.append("material presets applied: " + ", ".join(applied_labels))

    # Enforce 0.2 mm abrasive gate and open-frame enclosure advisory across used slots.
    check_slots = sorted(filaments_used) if filaments_used else list(range(1, n_fil + 1))
    abrasive_hits: List[str] = []
    enclosure_hits: List[str] = []
    for slot_num in check_slots:
        mkey = per_slot.get(slot_num, default_key)
        proj_ft = _project_filament_type(proj, slot_num)
        if _is_abrasive_material(mkey) or _is_abrasive_material(proj_ft):
            abrasive_hits.append(f"slot {slot_num} ({(proj_ft or mkey).upper()})")
        if _needs_enclosure_material(mkey) or _needs_enclosure_material(proj_ft):
            enclosure_hits.append(f"slot {slot_num} ({(proj_ft or mkey).upper()})")

    if profile.nozzle_mm == "0.2" and abrasive_hits:
        raise ValueError(
            f"Abrasive fiber/filled filament {', '.join(abrasive_hits)} cannot be printed on a 0.2 mm nozzle "
            f"({profile.label}, high clog risk); switch to a 0.4 mm+ hardened nozzle."
        )
    if not profile.enclosed and enclosure_hits:
        notes.append(
            f"WARNING: {', '.join(enclosure_hits)} requires an enclosed chamber, but {profile.name} is open-frame "
            "(high warp/delamination risk and fumes; use an enclosed printer like P1S/P2S/X1C/H2S/H2D/H2C or draft shield)."
        )
    return notes
NPY_DTYPE_MAP = {
    "f4": "f",
    "f8": "d",
    "i1": "b",
    "u1": "B",
    "i2": "h",
    "u2": "H",
    "i4": "i",
    "u4": "I",
    "i8": "q",
    "u8": "Q",
}


def remap_paint_colors_xml(xml_text: str, mapping: Mapping[str, str]) -> str:
    """Remap all paint_color attributes in a single regex pass to avoid chained swap collisions."""
    if not mapping:
        return xml_text

    def _replace(match: re.Match) -> str:
        code = match.group(1)
        return f'paint_color="{mapping.get(code, code)}"'

    return PAINT_ATTR_RE.sub(_replace, xml_text)


def parse_slot_remap(spec: str) -> Dict[str, str]:
    """Parse slot remap spec like '1:3,2:4,3:2,4:1' or '4:0C,8:1C,0C:8,1C:4' into paint_color code map.

    Slots past 4 (more AMS units, AMS HT) work the same way ('1:5,5:1', '3:18'). Because '8' is also the
    paint_color code of slot 2, write slot 8 with an 's' prefix on every token: 's1:s8,s8:s1'.
    """
    pairs: List[Tuple[str, str]] = []
    for pair in spec.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if ":" not in pair:
            raise ValueError(f"Invalid remap entry {pair!r}; expected 'src:dst'")
        src_raw, dst_raw = (p.strip() for p in pair.split(":", 1))
        pairs.append((src_raw, dst_raw))

    # Disambiguate '4' (both slot index 4 and slot-1 paint_color code "4"):
    # if any token is an explicit paint_color hex code ("8", "0C", "1C"), treat all tokens as paint_color codes.
    all_tokens = {tok for pair in pairs for tok in pair}
    explicit_slots = bool(all_tokens) and all(re.fullmatch(r"[sS]\d+", tok) for tok in all_tokens)
    if explicit_slots:
        pairs = [(src[1:], dst[1:]) for src, dst in pairs]
    # Bare decimal tokens are slot numbers, except '8' (also slot 2's paint code): codes past "8" all carry a 'C'.
    use_slot_numbers = explicit_slots or (
        bool(all_tokens) and all(tok.isdigit() for tok in all_tokens) and "8" not in all_tokens
    )

    result: Dict[str, str] = {}
    for src_raw, dst_raw in pairs:
        if use_slot_numbers:
            if int(src_raw) not in SLOT_TO_PAINT_CODE or int(dst_raw) not in SLOT_TO_PAINT_CODE:
                raise ValueError(f"Invalid remap entry {src_raw}:{dst_raw}; filament slots run 1-{max(SLOT_TO_PAINT_CODE)}")
            src_code = SLOT_TO_PAINT_CODE[int(src_raw)]
            dst_code = SLOT_TO_PAINT_CODE[int(dst_raw)]
        else:
            src_code = src_raw
            dst_code = dst_raw
        result[src_code] = dst_code
    return result


def remap_3mf_paint_colors(src_3mf: Path, dst_3mf: Path, mapping: Mapping[str, str]) -> Dict[str, Any]:
    """Copy a .3mf archive while remapping paint_color attributes atomically (safe for in-place paths)."""
    files_modified = 0
    replacements = 0
    dst_3mf.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".remap_", suffix=".3mf.tmp", dir=str(dst_3mf.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with zipfile.ZipFile(src_3mf, "r") as zin, zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                raw = zin.read(info.filename)
                if info.filename.endswith(".model"):
                    text = raw.decode("utf-8")
                    updated = remap_paint_colors_xml(text, mapping)
                    if updated != text:
                        files_modified += 1
                        replacements += len(PAINT_ATTR_RE.findall(text))
                    zout.writestr(info, updated.encode("utf-8"))
                else:
                    zout.writestr(info, raw)
        os.replace(str(tmp_path), str(dst_3mf))
    except Exception:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    return {
        "source": str(src_3mf),
        "output": str(dst_3mf),
        "files_modified": files_modified,
        "paint_attrs_scanned": replacements,
        "mapping": dict(mapping),
    }


def _parse_stl_mesh(path: Path) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]]]:
    """Parse binary or ASCII STL into deduplicated (vertices, faces) using Python stdlib only."""
    raw = path.read_bytes()
    vert_index: Dict[Tuple[float, float, float], int] = {}
    verts: List[Tuple[float, float, float]] = []
    faces: List[Tuple[int, int, int]] = []

    def add_v(x: float, y: float, z: float) -> int:
        key = (round(x, 6), round(y, 6), round(z, 6))
        idx = vert_index.get(key)
        if idx is None:
            idx = len(verts)
            vert_index[key] = idx
            verts.append(key)
        return idx

    is_binary = False
    if len(raw) >= 84:
        tri_count = struct.unpack("<I", raw[80:84])[0]
        if 84 + tri_count * 50 == len(raw):
            is_binary = True

    if is_binary:
        tri_count = struct.unpack("<I", raw[80:84])[0]
        offset = 84
        for _ in range(tri_count):
            vals = struct.unpack_from("<12fH", raw, offset)
            offset += 50
            i0 = add_v(vals[3], vals[4], vals[5])
            i1 = add_v(vals[6], vals[7], vals[8])
            i2 = add_v(vals[9], vals[10], vals[11])
            faces.append((i0, i1, i2))
    else:
        text = raw.decode("utf-8", errors="replace")
        tri: List[int] = []
        for line in text.splitlines():
            parts = line.strip().split()
            if len(parts) == 4 and parts[0].lower() == "vertex":
                tri.append(add_v(float(parts[1]), float(parts[2]), float(parts[3])))
                if len(tri) == 3:
                    faces.append((tri[0], tri[1], tri[2]))
                    tri = []
    return verts, faces


def _read_npy_bytes(raw: bytes) -> Tuple[Tuple[int, ...], List[Any]]:
    """Decode a 1D or 2D .npy binary buffer using Python stdlib only."""
    if len(raw) < 10 or raw[:6] != b"\x93NUMPY":
        raise ValueError("Invalid NPY header magic")
    major = raw[6]
    if major == 1:
        header_len = struct.unpack("<H", raw[8:10])[0]
        data_offset = 10 + header_len
        header_bytes = raw[10:data_offset]
    elif major in (2, 3):
        header_len = struct.unpack("<I", raw[8:12])[0]
        data_offset = 12 + header_len
        header_bytes = raw[12:data_offset]
    else:
        raise ValueError(f"Unsupported NPY format version {major}")
    meta = ast.literal_eval(header_bytes.decode("latin1").strip())
    descr = str(meta["descr"])
    fortran_order = bool(meta.get("fortran_order", False))
    shape = tuple(int(d) for d in meta["shape"])

    endian = "<"
    if descr[0] in ("<", ">", "="):
        endian = descr[0]
        type_key = descr[1:]
    elif descr[0] == "|":
        type_key = descr[1:]
    else:
        type_key = descr
    if type_key not in NPY_DTYPE_MAP:
        raise ValueError(f"Unsupported NPY dtype {descr!r}")
    fmt_char = NPY_DTYPE_MAP[type_key]
    total = 1
    for dim in shape:
        total *= dim
    flat = list(struct.unpack_from(f"{endian}{total}{fmt_char}", raw, data_offset))
    if len(shape) == 1:
        return shape, flat
    if len(shape) == 2:
        rows, cols = shape
        if fortran_order:
            return shape, [tuple(flat[r + c * rows] for c in range(cols)) for r in range(rows)]
        return shape, [tuple(flat[r * cols : (r + 1) * cols]) for r in range(rows)]
    raise ValueError(f"Expected 1D or 2D NPY array, got shape {shape}")


def _parse_npz_mesh(path: Path) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]], Optional[List[int]]]:
    """Load vertices, faces, and optional 0-based tri_colors from .npz using Python stdlib only."""
    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        if "vertices.npy" not in names or "faces.npy" not in names:
            raise ValueError(f"{path.name} must contain vertices.npy and faces.npy")
        _, v_rows = _read_npy_bytes(zf.read("vertices.npy"))
        _, f_rows = _read_npy_bytes(zf.read("faces.npy"))
        verts = [(float(v[0]), float(v[1]), float(v[2])) for v in v_rows]
        faces = [(int(f[0]), int(f[1]), int(f[2])) for f in f_rows]
        tri_colors: Optional[List[int]] = None
        if "tri_colors.npy" in names:
            _, c_vals = _read_npy_bytes(zf.read("tri_colors.npy"))
            tri_colors = [int(c) for c in c_vals]
    return verts, faces, tri_colors


def _mesh_to_xml_object(
    obj_id: int,
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    uid: str,
    tri_colors: Optional[Sequence[int]] = None,
) -> str:
    v_lines = [f'     <vertex x="{v[0]:.6f}" y="{v[1]:.6f}" z="{v[2]:.6f}"/>' for v in verts]
    if tri_colors is None:
        t_lines = [f'     <triangle v1="{f[0]}" v2="{f[1]}" v3="{f[2]}"/>' for f in faces]
    else:
        if len(tri_colors) != len(faces):
            raise ValueError(f"tri_colors length ({len(tri_colors)}) does not match faces length ({len(faces)})")
        t_lines = []
        for f, c in zip(faces, tri_colors):
            slot = int(c) + 1
            if slot not in SLOT_TO_PAINT_CODE:
                raise ValueError(f"Invalid 0-based tri_colors index {c!r}; expected 0..{max(SLOT_TO_PAINT_CODE) - 1}")
            t_lines.append(f'     <triangle v1="{f[0]}" v2="{f[1]}" v3="{f[2]}" paint_color="{SLOT_TO_PAINT_CODE[slot]}"/>')
    return (
        f'  <object id="{obj_id}" p:UUID="{uid}" type="model">\n'
        f'   <mesh>\n'
        f'    <vertices>\n' + "\n".join(v_lines) + "\n"
        f'    </vertices>\n'
        f'    <triangles>\n' + "\n".join(t_lines) + "\n"
        f'    </triangles>\n'
        f'   </mesh>\n'
        f'  </object>'
    )


def _apply_affine_3x4(verts: Sequence[Tuple[float, float, float]], transform_str: str) -> List[Tuple[float, float, float]]:
    vals = [float(x) for x in transform_str.split()]
    if len(vals) != 12:
        raise ValueError(f"Expected 12-float 3MF transform matrix, got {len(vals)}")
    m00, m01, m02, m10, m11, m12, m20, m21, m22, tx, ty, tz = vals
    out: List[Tuple[float, float, float]] = []
    for x, y, z in verts:
        out.append(
            (
                x * m00 + y * m10 + z * m20 + tx,
                x * m01 + y * m11 + z * m21 + ty,
                x * m02 + y * m12 + z * m22 + tz,
            )
        )
    return out


def _extract_object_bboxes_from_3mf(zf: zipfile.ZipFile) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Compute world-space XY/Z bounding boxes recursively across nested 3MF components."""
    root_xml = ET.fromstring(zf.read("3D/3dmodel.model").decode("utf-8"))
    ns_core = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
    ns_prod = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}"
    archive_names = set(zf.namelist())

    model_objects: Dict[Tuple[str, str], ET.Element] = {}
    mesh_cache: Dict[Tuple[str, str], Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]]]] = {}

    def _load_model(model_path: str) -> None:
        key_prefix = model_path.lstrip("/")
        if key_prefix not in archive_names:
            return
        tree = ET.fromstring(zf.read(key_prefix).decode("utf-8"))
        for obj in tree.findall(f".//{ns_core}object"):
            oid = obj.attrib.get("id", "")
            model_objects[(key_prefix, oid)] = obj
            mesh_el = obj.find(f"{ns_core}mesh")
            if mesh_el is not None:
                pts = [
                    (float(v.attrib["x"]), float(v.attrib["y"]), float(v.attrib["z"]))
                    for v in mesh_el.findall(f".//{ns_core}vertex")
                ]
                tris = [
                    (int(t.attrib["v1"]), int(t.attrib["v2"]), int(t.attrib["v3"]))
                    for t in mesh_el.findall(f".//{ns_core}triangle")
                ]
                if pts:
                    mesh_cache[(key_prefix, oid)] = (pts, tris)

    for name in sorted(archive_names):
        if name.endswith(".model"):
            _load_model(name)

    unresolved: List[str] = []

    def _collect_object_mesh(
        model_path: str,
        oid: str,
        visited: FrozenSet[Tuple[str, str]],
    ) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]]]:
        norm_path = model_path.lstrip("/")
        key = (norm_path, oid)
        if key in visited:
            unresolved.append(f"Cyclic 3MF component reference at {norm_path}#{oid}")
            return [], []
        obj_el = model_objects.get(key)
        if obj_el is None:
            unresolved.append(f"Unresolved 3MF component reference {norm_path}#{oid}")
            return [], []

        pts: List[Tuple[float, float, float]] = []
        faces: List[Tuple[int, int, int]] = []
        direct = mesh_cache.get(key)
        if direct:
            d_pts, d_tris = direct
            off = len(pts)
            pts.extend(d_pts)
            faces.extend((a + off, b + off, c + off) for a, b, c in d_tris)

        next_visited = visited | {key}
        comps_el = obj_el.find(f"{ns_core}components")
        if comps_el is not None:
            for comp in comps_el.findall(f"{ns_core}component"):
                c_path = comp.attrib.get(f"{ns_prod}path") or comp.attrib.get("path") or norm_path
                c_id = comp.attrib.get("objectid", "")
                c_tf = comp.attrib.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0")
                sub_pts, sub_faces = _collect_object_mesh(c_path, c_id, next_visited)
                if sub_pts:
                    off = len(pts)
                    pts.extend(_apply_affine_3x4(sub_pts, c_tf))
                    faces.extend((a + off, b + off, c + off) for a, b, c in sub_faces)
        return pts, faces

    bboxes: List[Dict[str, Any]] = []
    for item in root_xml.findall(f".//{ns_core}build/{ns_core}item"):
        oid = item.attrib.get("objectid", "")
        item_tf = item.attrib.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0")
        pts, faces = _collect_object_mesh("3D/3dmodel.model", oid, frozenset())
        if not pts:
            unresolved.append(f"Build item objectid={oid} resolved to zero vertices")
            continue
        world = _apply_affine_3x4(pts, item_tf)
        xs = [p[0] for p in world]
        ys = [p[1] for p in world]
        zs = [p[2] for p in world]
        bboxes.append(
            {
                "object_id": oid,
                "x_min": round(min(xs), 2),
                "x_max": round(max(xs), 2),
                "y_min": round(min(ys), 2),
                "y_max": round(max(ys), 2),
                "z_min": round(min(zs), 2),
                "z_max": round(max(zs), 2),
                "_world_verts": world,
                "_faces": faces,
            }
        )
    return bboxes, unresolved


def _support_slots(proj: Mapping[str, Any], objects: Sequence[Mapping[str, Any]]) -> set[int]:
    """Explicit support and interface slots, including per-object overrides. Zero follows the model."""
    slots = set()
    for metadata in objects or [{}]:
        enabled = metadata.get("enable_support", proj.get("enable_support"))
        raft = metadata.get("raft_layers", proj.get("raft_layers"))
        if str(enabled).strip().lower() not in ("1", "true") and _first_float(raft, 0) <= 0:
            continue
        for key in ("support_filament", "support_interface_filament"):
            value = str(metadata.get(key, proj.get(key, 0))).strip()
            if not value.isdecimal():
                raise ValueError(f"Invalid {key}={value!r}; use 0 (automatic) or a filament slot number.")
            slot = int(value)
            if slot:
                slots.add(slot)
    return slots


def _object_metadata(obj: ET.Element) -> Dict[str, str]:
    return {m.attrib["key"]: m.get("value", "") for m in obj.findall("metadata") if "key" in m.attrib}


def max_filaments_per_layer(
    bands: Sequence[Tuple[float, float, FrozenSet[int]]], support_slots: Optional[set[int]] = None
) -> int:
    """Most filaments printing at any one height, from (z_min, z_max, filaments) per part.

    Bambu Studio sizes the prime tower by the filament changes of its busiest layer, so a HueForge stack (one
    color band above the next) needs a far smaller tower than the same colors printed side by side.
    """
    # Until sliced, allow for support material alongside the busiest model layer.
    if support_slots:
        bands = [(lo, hi, slots | support_slots) for lo, hi, slots in bands]
    heights = sorted({z for lo, hi, _ in bands for z in (lo, hi)})
    best = 0
    for lo_z, hi_z in zip(heights, heights[1:]):
        mid = (lo_z + hi_z) / 2.0
        best = max(best, len(set().union(*[f for lo, hi, f in bands if lo <= mid <= hi])))
    if not bands:
        return 0
    return best or len(set().union(*[f for _, _, f in bands]))


def _part_layer_bands(zf: zipfile.ZipFile, ms_root: Optional[ET.Element]) -> List[Tuple[float, float, FrozenSet[int]]]:
    """(z_min, z_max, filaments) for every part on the plate, walking root meshes and nested components."""
    archive_names = set(zf.namelist())
    if ms_root is None or "3D/3dmodel.model" not in archive_names:
        return []
    ns_core = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
    ns_prod = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}"
    extruders: Dict[str, Dict[str, int]] = {}
    for obj in ms_root.findall("object"):
        meta = {m.attrib.get("key"): m.attrib.get("value") for m in obj.findall("metadata")}
        default = int(meta.get("extruder") or 1)
        parts = {}
        for part in obj.findall("part"):
            pmeta = {m.attrib.get("key"): m.attrib.get("value") for m in part.findall("metadata")}
            parts[part.attrib.get("id", "")] = int(pmeta.get("extruder") or default)
        extruders[obj.attrib.get("id", "")] = {**parts, "": default}

    model_objects: Dict[Tuple[str, str], ET.Element] = {}
    meshes: Dict[Tuple[str, str], Tuple[List[Tuple[float, float, float]], FrozenSet[int]]] = {}
    root_xml: Optional[ET.Element] = None
    for name in sorted(archive_names):
        if not name.endswith(".model"):
            continue
        tree = ET.fromstring(zf.read(name))
        if name == "3D/3dmodel.model":
            root_xml = tree
        for obj in tree.findall(f".//{ns_core}object"):
            cur_id = obj.attrib.get("id", "")
            model_objects[(name, cur_id)] = obj
            mesh = obj.find(f"{ns_core}mesh")
            if mesh is None:
                continue
            pts = [(float(v.attrib["x"]), float(v.attrib["y"]), float(v.attrib["z"])) for v in mesh.iter(f"{ns_core}vertex")]
            if not pts:
                continue
            painted = frozenset(
                PAINT_CODE_TO_SLOT[t.attrib["paint_color"]]
                for t in mesh.iter(f"{ns_core}triangle")
                if t.attrib.get("paint_color") in PAINT_CODE_TO_SLOT
            )
            meshes[(name, cur_id)] = (pts, painted)

    if root_xml is None:
        return []

    def _collect_parts(
        model_path: str,
        cur_id: str,
        visited: FrozenSet[Tuple[str, str]],
    ) -> List[Tuple[List[Tuple[float, float, float]], FrozenSet[int], str]]:
        norm_path = model_path.lstrip("/")
        key = (norm_path, cur_id)
        if key in visited:
            return []
        obj_el = model_objects.get(key)
        if obj_el is None:
            return []
        collected: List[Tuple[List[Tuple[float, float, float]], FrozenSet[int], str]] = []
        direct = meshes.get(key)
        if direct is not None:
            collected.append((direct[0], direct[1], cur_id))
        next_visited = visited | {key}
        comps_el = obj_el.find(f"{ns_core}components")
        if comps_el is not None:
            for comp in comps_el.findall(f"{ns_core}component"):
                c_path = comp.attrib.get(f"{ns_prod}path") or comp.attrib.get("path") or norm_path
                c_id = comp.attrib.get("objectid", "")
                c_tf = comp.attrib.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0")
                for sub_pts, sub_painted, sub_id in _collect_parts(c_path, c_id, next_visited):
                    collected.append((_apply_affine_3x4(sub_pts, c_tf), sub_painted, sub_id))
        return collected

    bands: List[Tuple[float, float, FrozenSet[int]]] = []
    for item in root_xml.findall(f".//{ns_core}build/{ns_core}item"):
        oid = item.attrib.get("objectid", "")
        item_tf = item.attrib.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0")
        for pts, painted, pid in _collect_parts("3D/3dmodel.model", oid, frozenset()):
            if not pts:
                continue
            world = _apply_affine_3x4(pts, item_tf)
            zs = [p[2] for p in world]
            slots = painted or frozenset({extruders.get(oid, {}).get(pid, extruders.get(oid, {}).get("", 1))})
            bands.append((min(zs), max(zs), slots))
    return bands


def prime_tower_side_mm(filaments: int, layer_height: float) -> float:
    """Estimated side of Bambu Studio 2.9's square prime tower, brim included.

    The tower holds every filament change of a layer, so it grows with the filament count and with thinner
    layers. Fitted to towers measured in CLI slices (P2S and H2C, 2-24 filaments, 0.08-0.24mm layers); it
    errs large, e.g. 12 filaments at 0.24mm: 61-64mm measured, 66mm estimated.
    """
    lh = layer_height if layer_height > 0 else 0.2
    return round(19.0 * math.sqrt(max(filaments, 1)) * (0.24 / lh) ** (1.0 / 3.0), 1)


def _first_float(val: Any, default: float) -> float:
    if isinstance(val, list) and val:
        val = val[0]
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _extract_prime_tower_bbox(
    proj: Mapping[str, Any], printer: Optional[bambu_printers.PrinterProfile] = None, filaments: int = 0
) -> Optional[Dict[str, float]]:
    """Compute the XY footprint (including brim and rib) of an enabled Bambu Studio Prime Tower.

    With the plate's filament count the footprint also covers the tower Bambu Studio grows for many filaments.
    """
    tower_x, tower_y, tower_w = (printer or bambu_printers.PRINTERS["p2s"]).prime_tower_defaults
    if str(proj.get("enable_prime_tower", "1")).strip() != "1":
        return None

    tx = _first_float(proj.get("wipe_tower_x"), tower_x)
    ty = _first_float(proj.get("wipe_tower_y"), tower_y)
    width = max(10.0, _first_float(proj.get("prime_tower_width"), tower_w))
    brim = _first_float(proj.get("prime_tower_brim_width"), AUTO_PRIME_TOWER_BRIM_MM)
    if brim < 0.0:  # -1 asks Bambu Studio to size the brim itself
        brim = AUTO_PRIME_TOWER_BRIM_MM
    rib = _first_float(proj.get("prime_tower_rib_width"), 8.0) if str(proj.get("prime_tower_rib_wall", "0")) == "1" else 0.0
    depth = max(width, 35.0)
    x_span, y_span = width + brim, depth + rib + brim
    if filaments > 1:
        side = prime_tower_side_mm(filaments, _first_float(proj.get("layer_height"), 0.2))
        x_span, y_span = max(x_span, side), max(y_span, side)
    return {
        "x_min": round(tx - brim, 2),
        "x_max": round(tx + x_span, 2),
        "y_min": round(ty - brim, 2),
        "y_max": round(ty + y_span, 2),
    }


def _overlaps_exclude_zone(box: Mapping[str, float], zone: Tuple[float, float, float, float]) -> bool:
    zx0, zy0, zx1, zy1 = zone
    return box["x_min"] < zx1 - 1e-6 and box["x_max"] > zx0 + 1e-6 and box["y_min"] < zy1 - 1e-6 and box["y_max"] > zy0 + 1e-6


def _fit_prime_tower(
    proj: Dict[str, Any], printer: bambu_printers.PrinterProfile, filaments: int, nozzles: Sequence[int] = ()
) -> Optional[str]:
    """Keep the prime tower inside the printable area and outside bed exclusion zones."""
    box = _extract_prime_tower_bbox(proj, printer, filaments)
    if box is None:
        return None
    base_box = _extract_prime_tower_bbox(proj, printer)
    bed_x, bed_y, _ = printer.bed_mm
    reach = bambu_printers.reach(printer, nozzles)
    x_min, x_max = reach["x_min"], reach["x_max"]
    margin = 2.0
    overhangs_low = box["x_min"] < x_min or box["y_min"] < BED_MIN_XY
    overhangs_high = box["x_max"] > x_max - margin or box["y_max"] > bed_y - margin
    hits_exclude = any(_overlaps_exclude_zone(box, z) for z in printer.bed_exclude_zones)
    x_limit = x_max if printer.is_multi_nozzle else bed_x + 1.0
    if box == base_box and not overhangs_low and not hits_exclude and box["x_max"] <= x_limit and box["y_max"] <= bed_y + 1.0:
        return None  # the tower does not grow past the template footprint and fits on the plate
    if not overhangs_low and not overhangs_high and not hits_exclude:
        return None

    tower_x, tower_y, _ = printer.prime_tower_defaults
    tx = _first_float(proj.get("wipe_tower_x"), tower_x)
    ty = _first_float(proj.get("wipe_tower_y"), tower_y)
    brim = _first_float(proj.get("prime_tower_brim_width"), AUTO_PRIME_TOWER_BRIM_MM)
    if brim < 0.0:
        brim = AUTO_PRIME_TOWER_BRIM_MM
    x_plus = box["x_max"] - tx
    y_plus = box["y_max"] - ty
    footprint_w = brim + x_plus
    footprint_h = brim + y_plus
    if footprint_w > x_max - x_min or footprint_h > bed_y:
        raise ValueError(
            f"Prime tower footprint ({footprint_w:.1f}x{footprint_h:.1f}mm) for {filaments} filaments on one layer "
            f"exceeds the {printer.bed_label} plate's nozzle reach (X {x_min:g}-{x_max:g}mm)."
        )
    min_tx = x_min + brim
    max_tx = x_max - margin - x_plus
    if max_tx < min_tx:
        max_tx = x_max - x_plus
    min_ty = BED_MIN_XY + brim
    max_ty = bed_y - margin - y_plus
    if max_ty < min_ty:
        max_ty = bed_y - y_plus
    new_x = min(max(tx, min_tx), max_tx)
    new_y = min(max(ty, min_ty), max_ty)
    for zx0, zy0, zx1, zy1 in printer.bed_exclude_zones:
        cand = {
            "x_min": new_x - brim,
            "x_max": new_x + x_plus,
            "y_min": new_y - brim,
            "y_max": new_y + y_plus,
        }
        if _overlaps_exclude_zone(cand, (zx0, zy0, zx1, zy1)):
            pushed_x = min(max(zx1 + brim + 1.0, min_tx), max_tx)
            pushed_y = min(max(zy1 + brim + 1.0, min_ty), max_ty)
            if abs(pushed_x - new_x) <= abs(pushed_y - new_y) and pushed_x - brim >= zx1:
                new_x = pushed_x
            else:
                new_y = pushed_y
    if abs(new_x - tx) < 1e-6 and abs(new_y - ty) < 1e-6:
        return None
    proj["wipe_tower_x"] = (
        [f"{new_x:.3f}"] if (proj.get("wipe_tower_x") is None or isinstance(proj.get("wipe_tower_x"), list)) else f"{new_x:.3f}"
    )
    proj["wipe_tower_y"] = (
        [f"{new_y:.3f}"] if (proj.get("wipe_tower_y") is None or isinstance(proj.get("wipe_tower_y"), list)) else f"{new_y:.3f}"
    )
    side = prime_tower_side_mm(filaments, _first_float(proj.get("layer_height"), 0.2))
    return f"prime tower for {filaments} filaments on one layer (~{side:g}mm) moved to X {new_x:.1f}, Y {new_y:.1f} to stay on the plate"


def _hex_to_unit_rgb(hex_color: str) -> Tuple[float, float, float]:
    text = str(hex_color or "").strip().lstrip("#")
    if len(text) < 6:
        raise ValueError(f"Invalid filament color {hex_color!r}; expected #RRGGBB")
    return tuple(int(text[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def estimate_flush_volume(src_hex: str, dst_hex: str, nozzle_volume_mm3: float) -> int:
    """Purge volume in mm3 for swapping src -> dst color on one nozzle.

    Port of Bambu Studio's color-distance formula (FlushVolCalculator in libslic3r/FlushVolCalc.cpp): a
    hue/saturation distance and a luminance step, combined and offset by the nozzle's melt-zone volume.
    It reproduces the flush table in Bambu's own dual-nozzle sample project. Bambu Studio may refine these
    with measured data for some printers; its "Auto-Calc" button in the flushing volumes dialog applies that.
    """
    src_r, src_g, src_b = _hex_to_unit_rgb(src_hex)
    dst_r, dst_g, dst_b = _hex_to_unit_rgb(dst_hex)
    src_h, src_s, src_v = colorsys.rgb_to_hsv(src_r, src_g, src_b)
    dst_h, dst_s, dst_v = colorsys.rgb_to_hsv(dst_r, dst_g, dst_b)
    dx = math.cos(2 * math.pi * src_h) * src_s * src_v - math.cos(2 * math.pi * dst_h) * dst_s * dst_v
    dy = math.sin(2 * math.pi * src_h) * src_s * src_v - math.sin(2 * math.pi * dst_h) * dst_s * dst_v
    hs_dist = min(1.2, math.hypot(dx, dy))

    src_lumi = src_r * 0.3 + src_g * 0.59 + src_b * 0.11
    dst_lumi = dst_r * 0.3 + dst_g * 0.59 + dst_b * 0.11
    if dst_lumi >= src_lumi:  # going lighter shows contamination most
        lumi_flush = (dst_lumi - src_lumi) ** 0.7 * 560.0
    else:
        lumi_flush = (src_lumi - dst_lumi) * 80.0
        hs_dist = min(0.67 * dst_v + 0.33 * src_v, hs_dist)
    hs_flush = 230.0 * hs_dist
    volume = float(int(max(math.sqrt(hs_flush**2 + lumi_flush**2 + hs_flush * lumi_flush), 60.0)))
    # FlushVolCalc.cpp v02.09.02.62 applies the 30% adjustment only with
    # m_flush_dataset != 0. This offline RGB estimator has no dataset.
    return min(int(volume + nozzle_volume_mm3), MAX_AUTO_FLUSH_MM3)


def build_flush_matrix(colors: Sequence[str], nozzle_volumes_mm3: Sequence[float]) -> List[str]:
    """Bambu Studio `flush_volumes_matrix`: for each nozzle, a row per source color and a column per target."""
    matrix: List[str] = []
    for nozzle_volume in nozzle_volumes_mm3:
        for src_idx, src in enumerate(colors):
            for dst_idx, dst in enumerate(colors):
                matrix.append("0" if src_idx == dst_idx else str(estimate_flush_volume(src, dst, nozzle_volume)))
    return matrix


def project_nozzle_volumes(proj: Mapping[str, Any], printer: bambu_printers.PrinterProfile) -> List[float]:
    """Melt-zone volume of each nozzle's standard hotend, read from the project's printer settings."""
    volumes = proj.get("nozzle_volume") or []
    owners = [str(v) for v in (proj.get("printer_extruder_id") or [])]
    result: List[float] = []
    for nozzle in printer.nozzles:
        try:
            result.append(float(volumes[owners.index(str(nozzle.extruder))]))
        except (ValueError, IndexError, TypeError):
            result.append(DEFAULT_NOZZLE_VOLUME_MM3)
    return result


def _sync_filament_colors_from_ams(
    proj: Dict[str, Any], ams_status: Mapping[str, Any], printer: bambu_printers.PrinterProfile
) -> List[int]:
    """Copy live AMS/external spool colors into the project and rebuild its flush table to match. Returns synced slots."""
    colors = list(proj.get("filament_colour") or [])
    synced: List[int] = []
    for slot in ams_status.get("ams_slots") or []:
        number = int(slot.get("slot") or 0)
        hex_color = str(slot.get("hex") or "")
        if (
            not 1 <= number <= len(colors)
            or not slot.get("present")
            or slot.get("needs_manual_assignment")
            or str(slot.get("slot_assignment_source") or "").lower() == "unassigned"
            or not re.fullmatch(r"#[0-9A-Fa-f]{6}", hex_color)
        ):
            continue
        colors[number - 1] = hex_color.upper()
        synced.append(number)
    if synced:
        proj["filament_colour"] = colors
        proj["flush_volumes_matrix"] = build_flush_matrix(colors, project_nozzle_volumes(proj, printer))
    return sorted(synced)


def _flush_multiplier_value(raw: Any) -> float:
    """Lowest flush multiplier in a project (multi-nozzle printers store one value per nozzle)."""
    values = raw if isinstance(raw, list) else [raw]
    try:
        return min(float(v) for v in values) if values else 0.0
    except (TypeError, ValueError):
        return 0.0


def _read_plate_filament_map(
    ms_root: Optional[ET.Element], proj: Mapping[str, Any]
) -> Tuple[str, List[int]]:
    """Return (filament_map_mode, per-filament extruder ids); plate metadata wins over project settings."""
    mode = str(proj.get("filament_map_mode") or bambu_printers.FILAMENT_MAP_MODE_AUTO)
    raw_map: Any = proj.get("filament_map") or []
    if ms_root is not None:
        plate = ms_root.find("plate")
        if plate is not None:
            meta = {m.attrib.get("key"): m.attrib.get("value", "") for m in plate.findall("metadata")}
            if meta.get("filament_map_mode"):
                mode = str(meta["filament_map_mode"])
            if meta.get("filament_maps"):
                raw_map = str(meta["filament_maps"]).split()
    values: List[int] = []
    for item in raw_map if isinstance(raw_map, list) else [raw_map]:
        try:
            values.append(int(str(item).strip()))
        except ValueError:
            values.append(0)
    return mode, values


def audit_3mf(
    path: Path,
    allow_low_flush_blocks: bool = False,
    min_gap_mm: float = DEFAULT_MIN_GAP_MM,
    printer: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate .3mf presets, parent extruder metadata, flush floor, HueForge infill, nozzle reach, and bed clearance."""
    errors: List[str] = []
    warnings: List[str] = []

    if not path.is_file():
        return {"verdict": "BLOCKED", "errors": [f"File not found: {path}"], "warnings": []}

    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        if "Metadata/project_settings.config" not in names:
            errors.append("Missing Metadata/project_settings.config")
            proj: Dict[str, Any] = {}
        else:
            proj = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))

        if "Metadata/model_settings.config" not in names:
            errors.append("Missing Metadata/model_settings.config")
            ms_root: Optional[ET.Element] = None
        else:
            ms_root = ET.fromstring(zf.read("Metadata/model_settings.config").decode("utf-8"))

        # 0. Which printer is this plate for? An explicit override wins, then the project itself.
        project_model = str(proj.get("printer_model") or "").strip()
        if printer:
            profile = bambu_printers.get_printer(printer)
            detected = bambu_printers.printer_from_project(proj)
            if detected is not None and detected.key != profile.key:
                errors.append(
                    f"Plate was packed for {detected.name} (printer_model={project_model!r}) but audited as {profile.name}; "
                    f"repack with --printer {profile.key}."
                )
            elif detected is not None:
                profile = detected  # same printer: keep the nozzle size the plate was packed for
        else:
            detected = bambu_printers.printer_from_project(proj)
            if detected is None and project_model:
                errors.append(
                    f"printer_model={project_model!r} is not a supported printer ({sorted(bambu_printers.PRINTERS)})."
                )
            profile = detected or bambu_printers.PRINTERS[bambu_printers.DEFAULT_PRINTER_KEY]
        tag = profile.key.upper()
        try:
            plate_nozzle = bambu_printers.validate_project_nozzles(proj)
        except ValueError as exc:
            errors.append(str(exc))
            plate_nozzle = None
        if plate_nozzle is not None and plate_nozzle != profile.nozzle_mm:
            errors.append(
                f"Plate is set up for a {plate_nozzle} mm nozzle, which has no bundled {profile.name} profile "
                f"(bundled: {', '.join(bambu_printers.nozzle_sizes(profile))} mm)."
            )
        if profile.nozzle_mm != bambu_printers.DEFAULT_NOZZLE_MM:
            tag = f"{tag} {profile.nozzle_mm} mm nozzle"

        # 1. Preset ID validation
        preset_id = str(proj.get("print_settings_id") or "")
        inherits = str(proj.get("inherits") or "")
        if preset_id not in profile.presets:
            errors.append(
                f"print_settings_id={preset_id!r} is not an official installed {tag} preset ({sorted(profile.presets)})"
            )
        if inherits not in profile.presets:
            errors.append(f"inherits={inherits!r} is not an official installed {tag} preset")

        # 2. HueForge 100% infill pattern rule
        density = str(proj.get("sparse_infill_density") or "").strip()
        pattern = str(proj.get("sparse_infill_pattern") or "").strip().lower()
        if density == "100%" and pattern == "rectilinear":
            errors.append(
                "sparse_infill_pattern='rectilinear' is rejected by Bambu Studio at 100% density; use 'alignedrectilinear'."
            )

        # 3. Parent <object> extruder metadata + multi-color detection
        extruders_used = set()
        object_settings = []
        if ms_root is not None:
            for obj in ms_root.findall("object"):
                oid = obj.attrib.get("id", "?")
                obj_meta = _object_metadata(obj)
                object_settings.append(obj_meta)
                if "extruder" not in obj_meta or not str(obj_meta["extruder"]).strip():
                    errors.append(
                        f"Object id={oid} ({obj_meta.get('name', 'unnamed')}) is missing parent <metadata key='extruder'/>; "
                        "single-part objects silently revert to Extruder 1 without it."
                    )
                else:
                    extruders_used.add(str(obj_meta["extruder"]))
                for part in obj.findall("part"):
                    for pm in part.findall("metadata"):
                        if pm.attrib.get("key") == "extruder" and pm.attrib.get("value"):
                            extruders_used.add(str(pm.attrib["value"]))

        has_paint_color = False
        painted_slots = set()
        for fname in names:
            if fname.endswith(".model"):
                model_text = zf.read(fname).decode("utf-8", errors="ignore")
                if 'paint_color="' in model_text:
                    has_paint_color = True
                    for code in set(PAINT_ATTR_RE.findall(model_text)):
                        if code in PAINT_CODE_TO_SLOT:
                            painted_slots.add(PAINT_CODE_TO_SLOT[code])

        # 3b. Filament slot bounds + multi-nozzle mapping: every used slot must exist in the project palette.
        try:
            support_slots = _support_slots(proj, object_settings)
        except ValueError as exc:
            errors.append(str(exc))
            support_slots = set()
        filaments_used = sorted({int(e) for e in extruders_used if str(e).isdigit()} | painted_slots | support_slots)
        is_multicolor = has_paint_color or len(filaments_used) > 1
        proj_colors = proj.get("filament_colour") if isinstance(proj.get("filament_colour"), list) else []
        if proj_colors:
            out_of_palette = [s for s in filaments_used if s < 1 or s > len(proj_colors)]
            if out_of_palette:
                errors.append(
                    f"Plate references filament slot(s) {out_of_palette} outside project filament_colour count ({len(proj_colors)})."
                )
            flush_matrix = proj.get("flush_volumes_matrix")
            expected_matrix = len(profile.nozzles) * len(proj_colors) * len(proj_colors)
            if isinstance(flush_matrix, list) and flush_matrix and len(flush_matrix) != expected_matrix:
                errors.append(
                    f"flush_volumes_matrix has {len(flush_matrix)} entries; expected {expected_matrix} "
                    f"({len(profile.nozzles)} nozzle(s) x {len(proj_colors)}^2 filaments)."
                )
        over_printer_limit = [s for s in filaments_used if s > profile.max_filaments]
        if over_printer_limit:
            errors.append(
                f"Plate uses filament slot(s) {over_printer_limit} past {profile.name} limit ({profile.max_filaments} slots)."
            )
        filament_map_mode, filament_map = _read_plate_filament_map(ms_root, proj)
        nozzles_used: List[int] = []
        nozzles_pinned = False
        if profile.is_multi_nozzle:
            valid_extruders = {n.extruder for n in profile.nozzles}
            by_extruder = {n.extruder: n for n in profile.nozzles}
            proj_types = proj.get("filament_type") if isinstance(proj.get("filament_type"), list) else []
            if filament_map_mode == bambu_printers.FILAMENT_MAP_MODE_MANUAL:
                nozzles_pinned = True
                for slot in filaments_used:
                    if slot > len(filament_map) or filament_map[slot - 1] not in valid_extruders:
                        got = filament_map[slot - 1] if slot <= len(filament_map) else None
                        errors.append(
                            f"Filament {slot} has no valid nozzle in filament_maps (got {got!r}); "
                            f"{profile.name} nozzles are {sorted(valid_extruders)}."
                        )
                        nozzles_pinned = False
                    else:
                        ext_id = filament_map[slot - 1]
                        nozzles_used.append(ext_id)
                        if proj_types:
                            ftype = _project_filament_type(proj, slot)
                            nozzle_obj = by_extruder.get(ext_id)
                            if nozzle_obj is not None and bambu_printers.unprintable_on(nozzle_obj, ftype):
                                errors.append(
                                    f"{profile.name} cannot print filament {slot} ({ftype.upper()}) on the {nozzle_obj.label} nozzle."
                                )
                nozzles_used = sorted(set(nozzles_used))
            elif is_multicolor:
                warnings.append(
                    f"filament_map_mode={filament_map_mode!r} lets Bambu Studio choose which {profile.name} nozzle prints each "
                    "filament. If that differs from where the spools are loaded the Send dialog cannot map them; "
                    "repack with --ams-status or --filament-nozzles to pin each filament to its nozzle."
                )

        # 4. Dark-to-light flush multiplier floor
        flush_val = _flush_multiplier_value(proj.get("flush_multiplier", "1.0"))
        if is_multicolor and flush_val < MIN_DARK_TO_LIGHT_FLUSH and not allow_low_flush_blocks:
            errors.append(
                f"flush_multiplier={flush_val} is below {MIN_DARK_TO_LIGHT_FLUSH} on a multi-color plate "
                "(risks dark-to-light bleed on detail areas). Raise to >=0.75 or pass --allow-low-flush-blocks."
            )

        # 4b. Arachne + >=0.20mm Flow::spacing() crash advisory & coarse multi-color detail warning
        try:
            layer_h_val = float(proj.get("layer_height") or 0.0)
        except (TypeError, ValueError):
            layer_h_val = 0.0
        wall_gen = str(proj.get("wall_generator") or "classic").strip().lower()
        if wall_gen == "arachne" and layer_h_val >= 0.20:
            warnings.append(
                f"wall_generator='arachne' with layer_height={layer_h_val}mm can trigger Bambu Studio CLI "
                "Flow::spacing() negative-spacing failures on curved inlaid lettering; prefer 'classic' at >=0.20mm or <=0.16mm with 'arachne'."
            )
        if is_multicolor and layer_h_val >= 0.24:
            warnings.append(
                f"Multi-color plate uses coarse layer_height={layer_h_val}mm; upward-facing curved faces/eyes/beaks "
                "will show concentric bullseye stair-stepping. Use <=0.16mm (or 0.08mm HueForge) for detailed art."
            )

        # 4c. Material safety gates: abrasive filaments on 0.2mm nozzle (blocker) and high-warp on open-frame (warning)
        for slot in filaments_used:
            ftype = _project_filament_type(proj, slot)
            if not ftype:
                continue
            if profile.nozzle_mm == "0.2" and _is_abrasive_material(ftype):
                errors.append(
                    f"Filament slot {slot} ({ftype}) is abrasive and blocked on a 0.2 mm nozzle ({profile.label}); "
                    "use a >=0.4 mm hardened nozzle."
                )
            if not profile.enclosed and _needs_enclosure_material(ftype):
                warnings.append(
                    f"Filament slot {slot} ({ftype}) is a high-warp/chamber material on open-frame {profile.name}; "
                    "warping or layer splitting is likely without an enclosure."
                )

        # 5. Bed bounds + pairwise XY collision + Prime Tower reserve check
        if "3D/3dmodel.model" in names:
            bboxes, unresolved_refs = _extract_object_bboxes_from_3mf(zf)
            errors.extend(unresolved_refs)
        else:
            bboxes = []
            errors.append("Missing 3D/3dmodel.model")

        bed_x, bed_y, bed_z = profile.bed_mm
        pinned_reach = bambu_printers.reach(profile, nozzles_used) if (nozzles_pinned and nozzles_used) else None
        shared_reach = bambu_printers.reach(profile)
        for b in bboxes:
            span = f"X=[{b['x_min']}..{b['x_max']}], Y=[{b['y_min']}..{b['y_max']}]"
            if b["x_min"] < BED_MIN_XY or b["x_max"] > bed_x or b["y_min"] < BED_MIN_XY or b["y_max"] > bed_y:
                errors.append(f"Object id={b['object_id']} exceeds {profile.bed_label} bed bounds: {span}")
                continue
            if b["z_max"] > bed_z:
                errors.append(f"Object id={b['object_id']} is {b['z_max']}mm tall; {profile.name} prints up to {bed_z:g}mm.")
                continue
            for zx0, zy0, zx1, zy1 in profile.bed_exclude_zones:
                if _overlaps_exclude_zone(b, (zx0, zy0, zx1, zy1)):
                    world_verts = b.get("_world_verts") or []
                    mesh_faces = b.get("_faces") or []
                    if not mesh_faces or bambu_cad_preview.mesh_overlaps_xy_zone(
                        world_verts, mesh_faces, (zx0, zy0, zx1, zy1)
                    ):
                        errors.append(
                            f"Object id={b['object_id']} overlaps {profile.name} bed exclusion zone "
                            f"(X=[{zx0:g}..{zx1:g}], Y=[{zy0:g}..{zy1:g}] filament cutter keepout): {span}"
                        )
            if not profile.is_multi_nozzle:
                continue
            if pinned_reach is not None:
                labels = "+".join(n.label for n in profile.nozzles if n.extruder in nozzles_used)
                if b["x_min"] < pinned_reach["x_min"] or b["x_max"] > pinned_reach["x_max"]:
                    if b["x_max"] - b["x_min"] > pinned_reach["x_max"] - pinned_reach["x_min"]:
                        fix = "it is wider than that reach"
                    elif b["x_min"] < pinned_reach["x_min"]:
                        fix = f"move it at least {pinned_reach['x_min'] - b['x_min']:.1f}mm in +X"
                    else:
                        fix = f"move it at least {b['x_max'] - pinned_reach['x_max']:.1f}mm in -X"
                    errors.append(
                        f"Object id={b['object_id']} is outside the area the {labels} nozzle(s) can reach "
                        f"(X {pinned_reach['x_min']:g}-{pinned_reach['x_max']:g}mm): {span}; {fix}."
                    )
                elif b["z_max"] > pinned_reach["z_max"]:
                    errors.append(
                        f"Object id={b['object_id']} is {b['z_max']}mm tall; the {labels} nozzle(s) print up to "
                        f"{pinned_reach['z_max']:g}mm."
                    )
            elif (
                b["x_min"] < shared_reach["x_min"] or b["x_max"] > shared_reach["x_max"] or b["z_max"] > shared_reach["z_max"]
            ):
                warnings.append(
                    f"Object id={b['object_id']} leaves the volume every {profile.name} nozzle can reach "
                    f"(X {shared_reach['x_min']:g}-{shared_reach['x_max']:g}mm, Z {shared_reach['z_max']:g}mm); "
                    f"only one nozzle can print it: {span}, Z={b['z_max']}"
                )
        for i in range(len(bboxes)):
            for j in range(i + 1, len(bboxes)):
                a, b = bboxes[i], bboxes[j]
                ox = min(a["x_max"], b["x_max"]) - max(a["x_min"], b["x_min"])
                oy = min(a["y_max"], b["y_max"]) - max(a["y_min"], b["y_min"])
                if ox > -min_gap_mm and oy > -min_gap_mm:
                    errors.append(
                        f"XY clearance violation between object id={a['object_id']} and id={b['object_id']} "
                        f"(overlap_x={ox:.1f}mm, overlap_y={oy:.1f}mm, min_gap={min_gap_mm}mm)"
                    )

        # Errors use the tower footprint the audit always used; the larger tower Bambu Studio grows for several
        # filaments on one layer comes from an estimate that errs large, so reaching into it only warns.
        prime_tower_bbox = _extract_prime_tower_bbox(proj, profile)
        tower_filaments = max_filaments_per_layer(_part_layer_bands(zf, ms_root), support_slots) if is_multicolor else 0
        grown_tower = _extract_prime_tower_bbox(proj, profile, tower_filaments) if tower_filaments > 1 else None
        if grown_tower == prime_tower_bbox:
            grown_tower = None
        if profile.is_multi_nozzle and is_multicolor:
            reach = pinned_reach or shared_reach
            for box, label in ((prime_tower_bbox, "Prime tower (+brim)"), (grown_tower, "Prime tower estimate")):
                if box and (box["x_min"] < reach["x_min"] or box["x_max"] > reach["x_max"]):
                    report = errors if pinned_reach and box is prime_tower_bbox else warnings
                    report.append(
                        f"{label} X=[{box['x_min']}..{box['x_max']}] is outside nozzle reach "
                        f"(X {reach['x_min']:g}-{reach['x_max']:g}mm); move the tower or check nozzle assignments."
                    )
                    break
        # Official H2D/H2C templates park wipe_tower_y at 249.128, which lands at 320.13 under the 3mm auto-brim
        # estimate; allow a 1mm upper-edge brim tolerance while always blocking negative coordinates or real overhang.
        if prime_tower_bbox is not None and (
            prime_tower_bbox["x_min"] < BED_MIN_XY
            or prime_tower_bbox["y_min"] < BED_MIN_XY
            or prime_tower_bbox["x_max"] > bed_x + 1.0
            or prime_tower_bbox["y_max"] > bed_y + 1.0
        ):
            errors.append(
                f"Prime tower (+brim) X=[{prime_tower_bbox['x_min']}..{prime_tower_bbox['x_max']}], "
                f"Y=[{prime_tower_bbox['y_min']}..{prime_tower_bbox['y_max']}] extends outside the {profile.bed_label} plate."
            )
        if prime_tower_bbox is not None:
            for zx0, zy0, zx1, zy1 in profile.bed_exclude_zones:
                if _overlaps_exclude_zone(prime_tower_bbox, (zx0, zy0, zx1, zy1)):
                    errors.append(
                        f"Prime tower (+brim) X=[{prime_tower_bbox['x_min']}..{prime_tower_bbox['x_max']}], "
                        f"Y=[{prime_tower_bbox['y_min']}..{prime_tower_bbox['y_max']}] overlaps {profile.name} "
                        f"bed exclusion zone X=[{zx0:g}..{zx1:g}], Y=[{zy0:g}..{zy1:g}]."
                    )
        if grown_tower is not None:
            side = prime_tower_side_mm(tower_filaments, layer_h_val)
            if (
                grown_tower["x_min"] < BED_MIN_XY
                or grown_tower["y_min"] < BED_MIN_XY
                or grown_tower["x_max"] > bed_x
                or grown_tower["y_max"] > bed_y
            ):
                warnings.append(
                    f"Prime tower for {tower_filaments} filaments on one layer (~{side:g}mm) may run off the "
                    f"{profile.bed_label} plate (X=[{grown_tower['x_min']}..{grown_tower['x_max']}], "
                    f"Y=[{grown_tower['y_min']}..{grown_tower['y_max']}]); repack (pack moves it) or set wipe_tower_x/y."
                )
        for zone, report in ((prime_tower_bbox, errors), (grown_tower, warnings)):
            if zone is None:
                continue
            for b in bboxes:
                ox = min(b["x_max"], zone["x_max"]) - max(b["x_min"], zone["x_min"])
                oy = min(b["y_max"], zone["y_max"]) - max(b["y_min"], zone["y_min"])
                if ox > -min_gap_mm and oy > -min_gap_mm:
                    if report is warnings and prime_tower_bbox is not None and any(
                        f"id={b['object_id']} collides" in e for e in errors
                    ):
                        continue
                    report.append(
                        f"Object id={b['object_id']} {'collides with or encroaches on' if report is errors else 'may reach into'} "
                        f"Prime Tower (+brim) zone X=[{zone['x_min']}..{zone['x_max']}], Y=[{zone['y_min']}..{zone['y_max']}] "
                        f"(min_gap={min_gap_mm}mm)"
                        + ("" if report is errors else f"; that zone is the estimated tower for {tower_filaments} filaments on one layer")
                    )

    return {
        "verdict": "PROCEED" if not errors else "BLOCKED",
        "path": str(path),
        "printer": profile.key,
        "nozzle_mm": profile.nozzle_mm,
        "preset": preset_id,
        "filaments_used": filaments_used,
        "filament_map_mode": filament_map_mode if profile.is_multi_nozzle else None,
        "nozzles_used": [n.label for n in profile.nozzles if n.extruder in nozzles_used],
        "is_multicolor": is_multicolor,
        "has_paint_color": has_paint_color,
        "flush_multiplier": flush_val,
        "min_gap_mm": min_gap_mm,
        "prime_tower_bbox": prime_tower_bbox,
        "prime_tower_estimate": {"filaments_per_layer": tower_filaments, "bbox": grown_tower} if grown_tower else None,
        "objects": [{k: v for k, v in b.items() if not k.startswith("_")} for b in bboxes],
        "errors": errors,
        "warnings": warnings,
    }


def _slot_limit_breakdown(printer: bambu_printers.PrinterProfile) -> str:
    if printer.key == "a1" and printer.max_ams_ht == 0:
        return f"{printer.max_ams} AMS lite x 4 + {printer.external_spool_slots} external = {printer.max_filaments} slots"
    return (
        f"{printer.max_ams} AMS 2 Pro x 4 + {printer.max_ams_ht} AMS HT + "
        f"{printer.external_spool_slots} external = {printer.max_filaments} slots"
    )


def grow_filaments(
    proj: Dict[str, Any],
    printer: bambu_printers.PrinterProfile,
    target: int,
    *,
    rebuild_flush_matrix: bool = True,
) -> List[int]:
    """Extend a project to `target` filaments (new slots copy filament 1's settings). Returns the slots added.

    Templates ship with one or two AMS units' worth of filaments; setups with more AMS units or external spools
    get as many filament rows as the plate uses, up to the printer's total slot count.
    """
    if target > printer.max_filaments:
        raise ValueError(
            f"Filament slot {target} is past what {printer.name} can feed: {_slot_limit_breakdown(printer)}."
        )
    colors = list(proj.get("filament_colour") or [])
    current = len(colors)
    if target <= current:
        return []
    if current == 0:
        raise ValueError("Template has no filament_colour list to grow from")
    extra = target - current
    for key in PER_FILAMENT_KEYS:
        value = proj.get(key)
        if not isinstance(value, list):
            continue
        if len(value) == 1:
            continue  # one shared value: Bambu Studio applies it to every filament
        fixed = PER_FILAMENT_EXTRA_ENTRIES.get(key, 0)
        span = len(value) - fixed
        if span <= 0 or span % current:
            raise ValueError(f"Template key {key!r} has {len(value)} entries; expected a multiple of {current} filaments")
        block = span // current
        first = value[fixed : fixed + block] if fixed else value[:block]
        proj[key] = value + first * extra
    palette = [c for c in EXTRA_SLOT_COLORS if c.upper() not in {x.upper() for x in colors}] or list(EXTRA_SLOT_COLORS)
    proj["filament_colour"] = colors + [palette[i % len(palette)] for i in range(extra)]
    index = list(proj.get("filament_self_index") or [])
    if index and len(index) % current == 0:
        variants = len(index) // current
        proj["filament_self_index"] = [str(i + 1) for i in range(target) for _ in range(variants)]
    counts = []
    for entry in proj.get("filament_dev_value_count") or []:
        key, _, values = str(entry).partition(":")
        parts = values.split(",") if values else []
        counts.append(f"{key}:{','.join(parts + parts[:1] * extra)}" if parts else entry)
    if counts:
        proj["filament_dev_value_count"] = counts
    if rebuild_flush_matrix:
        proj["flush_volumes_matrix"] = build_flush_matrix(proj["filament_colour"], project_nozzle_volumes(proj, printer))
    return list(range(current + 1, target + 1))


def _layer_limits(proj: Mapping[str, Any]) -> Tuple[float, float]:
    """(min, max) layer height the project's nozzle can print, from Bambu Studio's min/max_layer_height."""
    def first(key: str, default: float) -> float:
        value = proj.get(key)
        if isinstance(value, list):
            value = value[0] if value else None
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    return first("min_layer_height", 0.0), first("max_layer_height", 99.0)


def _check_layer_height(proj: Mapping[str, Any], profile: bambu_printers.PrinterProfile) -> None:
    low, high = _layer_limits(proj)
    for key in ("layer_height", "initial_layer_print_height"):
        try:
            value = float(proj.get(key) or 0.0)
        except (TypeError, ValueError):
            continue
        if value and not low - 1e-9 <= value <= high + 1e-9:
            raise ValueError(
                f"{key}={value:g}mm is outside what a {profile.nozzle_mm} mm nozzle prints ({low:g}-{high:g}mm) on {profile.label}."
            )


def parse_hotends(spec: Any) -> List[str]:
    """'3' -> 3 x Standard; '2+1hf' or '2std+1hf' -> Standard, Standard, High Flow (Bambu Studio's flow names)."""
    text = str(spec).strip().lower().replace(" ", "")
    flows: List[str] = []
    for part in [p for p in text.split("+") if p]:
        match = re.fullmatch(r"(\d+)(std|standard|hf|highflow)?", part)
        if not match:
            raise ValueError(f"Cannot read hotends {spec!r}; use a count (3) or counts by flow type (2+1hf).")
        flow = "High Flow" if match.group(2) in ("hf", "highflow") else "Standard"
        flows += [flow] * int(match.group(1))
    if not flows:
        raise ValueError(f"Cannot read hotends {spec!r}; use a count (3) or counts by flow type (2+1hf).")
    return flows


def _apply_hotend_rack(proj: Dict[str, Any], profile: bambu_printers.PrinterProfile, hotends: Any) -> Dict[str, Any]:
    """Declare the installed hotends of a hotend-changing nozzle (H2C Vortek) in Bambu Studio's per-slot keys."""
    racks = [n for n in profile.nozzles if n.hotend_slots > 1]
    if hotends is None or str(hotends).strip() == "":
        return {}
    if not racks:
        raise ValueError(f"hotends only applies to printers with a hotend changer; {profile.name} has fixed hotends.")
    rack = racks[0]
    rack_flows = parse_hotends(hotends)
    count = len(rack_flows)
    if not 1 <= count <= rack.hotend_slots:
        raise ValueError(f"{profile.name} {rack.label} nozzle holds 1-{rack.hotend_slots} hotends, not {count}.")
    diameter = bambu_printers.validate_project_nozzles(proj) or profile.nozzle_mm
    template_flows = list(proj.get("extruder_nozzle_volume_type") or ["Standard"] * len(profile.nozzles))
    flows_by_nozzle: List[List[str]] = []
    for i, n in enumerate(profile.nozzles):
        own = template_flows[i] if i < len(template_flows) else "Standard"
        flows_by_nozzle.append(rack_flows if n is rack else [own])
    counts = [len(f) for f in flows_by_nozzle]
    starts = [int(s) for s in bambu_printers.extruder_nozzle_slots([n.hotend_slots for n in profile.nozzles])]
    proj["extruder_nozzle_count"] = [str(c) for c in counts]
    proj["extruder_nozzle_slot"] = [str(start + k) for start, c in zip(starts, counts) for k in range(c)]
    proj["extruder_nozzle_diameter"] = [diameter] * sum(counts)
    proj["extruder_nozzle_volume_type"] = [flow for flows in flows_by_nozzle for flow in flows]
    # An extruder with both flow types is "Hybrid" (NozzleVolumeType nvtHybrid in Bambu Studio).
    proj["nozzle_volume_type"] = [flows[0] if len(set(flows)) == 1 else "Hybrid" for flows in flows_by_nozzle]
    report: Dict[str, Any] = {n.label: c for n, c in zip(profile.nozzles, counts)}
    if "High Flow" in rack_flows:
        report[f"{rack.label}_flow"] = {"Standard": rack_flows.count("Standard"), "High Flow": rack_flows.count("High Flow")}
    return report


def _project_filament_type(proj: Mapping[str, Any], slot: int) -> str:
    """Return the project's declared filament_type for 1-based `slot`, handling multi-variant templates."""
    types = proj.get("filament_type")
    if not isinstance(types, list) or not types:
        return ""
    if len(types) == 1:
        return str(types[0] or "").strip()
    colors = proj.get("filament_colour")
    count = len(colors) if isinstance(colors, list) and colors else len(types)
    if count > 0 and len(types) % count == 0:
        block = len(types) // count
        idx = (slot - 1) * block
        if 0 <= idx < len(types):
            return str(types[idx] or "").strip()
    if 1 <= slot <= len(types):
        return str(types[slot - 1] or "").strip()
    return ""


def _base_material_token(raw: Any) -> str:
    text = str(raw or "").strip().upper()
    if not text:
        return ""
    return re.split(r"[\s-]+", text, maxsplit=1)[0]


def _check_nozzle_materials(
    profile: bambu_printers.PrinterProfile,
    nozzle_map: Mapping[int, int],
    filaments_used: Sequence[int],
    ams_status: Optional[Mapping[str, Any]],
    material: str,
    proj: Optional[Mapping[str, Any]] = None,
) -> List[str]:
    """Refuse filament types Bambu Studio will not slice on the nozzle they are pinned to (e.g. TPU on the H2C left).

    Checks both live AMS status / --material and the final project filament_type per slot, and returns advisory
    notes when live material differs from the bundled template's filament_type.
    """
    by_extruder = {n.extruder: n for n in profile.nozzles}
    loaded = {
        int(s["slot"]): str(s.get("type") or "")
        for s in (ams_status or {}).get("ams_slots") or []
        if s.get("slot") is not None
    }
    problems: List[str] = []
    notes: List[str] = []
    for slot in sorted(filaments_used):
        nozzle = by_extruder.get(nozzle_map.get(slot, 0))
        if nozzle is None:
            continue
        live_kind = loaded.get(slot) or material
        proj_kind = _project_filament_type(proj, slot) if proj is not None else ""
        candidates = []
        for kind in (live_kind, proj_kind):
            if kind and kind.upper() not in {c.upper() for c in candidates}:
                candidates.append(kind)
        for kind in candidates:
            if bambu_printers.unprintable_on(nozzle, kind):
                problems.append(f"filament {slot} ({kind.upper()}) on the {nozzle.label} nozzle")
                break
        if (
            proj is not None
            and proj_kind
            and live_kind
            and _base_material_token(live_kind) != _base_material_token(proj_kind)
        ):
            notes.append(
                f"filament {slot} is {live_kind.upper()} while the packed project uses {proj_kind.upper()} template "
                "settings (supply a matching --template-3mf/--template-json or select the matching filament preset in Bambu Studio)"
            )
    if problems:
        allowed = "; ".join(
            f"{n.label} cannot print {', '.join(n.unprintable_materials)}" for n in profile.nozzles if n.unprintable_materials
        )
        raise ValueError(
            f"{profile.name} cannot print " + ", ".join(problems) + f" ({allowed}). "
            "Load the spool on an AMS that feeds the other nozzle, or pin that filament to it."
        )
    return notes


def _load_project_settings(
    template_3mf: Optional[Path],
    template_json: Optional[Path],
    printer: Optional[bambu_printers.PrinterProfile] = None,
) -> Dict[str, Any]:
    if template_3mf is not None:
        with zipfile.ZipFile(template_3mf, "r") as zf:
            return json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))
    profile = printer or bambu_printers.PRINTERS[bambu_printers.DEFAULT_PRINTER_KEY]
    cfg_path = template_json or bambu_printers.template_path(profile)
    if not cfg_path.is_file():
        raise FileNotFoundError(
            f"{profile.key.upper()} project settings template not found at {cfg_path}. Pass --template-3mf or --template-json."
        )
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def _resolve_pack_printer(
    explicit: Optional[str],
    manifest: Mapping[str, Any],
    template_3mf: Optional[Path],
    template_json: Optional[Path],
    nozzle: Any = None,
) -> Tuple[bambu_printers.PrinterProfile, Dict[str, Any]]:
    """Choose the printer (flag > manifest > custom template > $PANDA_PRINTER > P2S) and load its template.

    The nozzle size follows the same order (--nozzle > manifest "nozzle" > custom template > $PANDA_NOZZLE > 0.4 mm).
    """
    requested = explicit if (explicit is not None and str(explicit).strip()) else manifest.get("printer")
    requested_nozzle = nozzle if (nozzle not in (None, "") and str(nozzle).strip()) else manifest.get("nozzle")
    if requested_nozzle in (None, "") or not str(requested_nozzle).strip():
        requested_nozzle = None
    custom_template = template_3mf is not None or template_json is not None
    if not custom_template:
        profile = bambu_printers.resolve_printer(explicit, manifest.get("printer"), requested_nozzle)
        proj = _load_project_settings(None, None, profile)
        bambu_printers.validate_project_nozzles(proj)
        return profile, proj

    proj = _load_project_settings(template_3mf, template_json)
    template_nozzle = bambu_printers.validate_project_nozzles(proj)
    raw_model = str(proj.get("printer_model") or "").strip()
    template_printer = bambu_printers.printer_from_project(proj)
    if requested:
        base = bambu_printers.get_printer(str(requested))
        if template_printer is not None and template_printer.key != base.key:
            raise ValueError(
                f"Template is a {template_printer.name} project but the plate targets {base.name}; "
                f"pass a {base.name} template or --printer {template_printer.key}."
            )
        if template_printer is None and raw_model:
            raise ValueError(
                f"Template declares unsupported printer_model={raw_model!r} while the plate targets {base.name}."
            )
    else:
        if template_printer is not None:
            base = bambu_printers.PRINTERS[template_printer.key]
        elif raw_model:
            raise ValueError(
                f"Template declares unsupported printer_model={raw_model!r} ({sorted(bambu_printers.PRINTERS)})."
            )
        else:
            env_printer = os.environ.get(bambu_printers.PRINTER_ENV_VAR)
            base = bambu_printers.get_printer(env_printer) if (env_printer and env_printer.strip()) else bambu_printers.PRINTERS[bambu_printers.DEFAULT_PRINTER_KEY]

    if requested_nozzle is not None:
        profile = bambu_printers.with_nozzle(base, requested_nozzle)
        if template_nozzle is not None and template_nozzle != profile.nozzle_mm:
            raise ValueError(
                f"Template is set up for a {template_nozzle} mm nozzle but the plate targets {profile.nozzle_mm} mm; "
                f"pass a {profile.nozzle_mm} mm template or --nozzle {template_nozzle}."
            )
    elif template_nozzle is not None:
        profile = bambu_printers.with_nozzle(base, template_nozzle)
    else:
        env_nozzle = os.environ.get(bambu_printers.NOZZLE_ENV_VAR)
        profile = bambu_printers.with_nozzle(base, env_nozzle) if (env_nozzle and env_nozzle.strip()) else base
    return profile, proj


def _ams_counts_from_status(status: Mapping[str, Any], printer: bambu_printers.PrinterProfile) -> Optional[List[str]]:
    """Build Bambu Studio's per-nozzle `extruder_ams_count` ("1#<single-slot units>|4#<four-slot units>")."""
    units = status.get("ams_units")
    if not isinstance(units, list) or not units:
        return None
    counts = {n.extruder: {1: 0, 4: 0} for n in printer.nozzles}
    for unit in units:
        extruder = unit.get("extruder")
        if extruder in counts:
            counts[extruder][1 if int(unit.get("slot_count") or 4) == 1 else 4] += 1
    return [f"1#{counts[n.extruder][1]}|4#{counts[n.extruder][4]}" for n in printer.nozzles]


def _resolve_filament_nozzles(
    printer: bambu_printers.PrinterProfile,
    manifest: Mapping[str, Any],
    filament_nozzles: Any,
    ams_status: Optional[Mapping[str, Any]],
) -> Tuple[Dict[int, int], str]:
    """Return ({slot: extruder id}, source) from the flag, the manifest, or live AMS status, in that order."""
    for source, spec in (("--filament-nozzles", filament_nozzles), ("manifest filament_nozzles", manifest.get("filament_nozzles"))):
        mapping = bambu_printers.parse_filament_nozzles(spec, printer)
        if mapping:
            return mapping, source
    if ams_status is not None:
        mapping = bambu_printers.filament_nozzles_from_status(ams_status, printer)
        return mapping, "live AMS status"
    return {}, ""


def _compute_pause_layers(pause_z_mm: Sequence[float], initial_layer_h: float, layer_h: float) -> List[Dict[str, Any]]:
    """Map requested pause Z heights (mm) to 1-based Bambu Studio layer numbers."""
    layers: List[Dict[str, Any]] = []
    init_h = max(initial_layer_h, 0.04)
    lh = max(layer_h, 0.04)
    for z_val in sorted(set(float(z) for z in pause_z_mm)):
        if z_val <= 0.0:
            raise ValueError(f"pause_z height must be > 0mm, got {z_val}")
        if z_val <= init_h:
            layer_num = 1
        else:
            layer_num = 1 + int(round((z_val - init_h) / lh))
        layers.append({"z_mm": round(z_val, 3), "layer": max(1, layer_num)})
    return layers


def _parse_affine_3x4(transform_str: str) -> Tuple[List[float], float, float, float]:
    """Parse a 3MF 12-float 3x4 affine string into (9-float linear 3x3, tx, ty, tz)."""
    vals = [float(x) for x in str(transform_str or "1 0 0 0 1 0 0 0 1 0 0 0").split()]
    if len(vals) != 12:
        raise ValueError(f"Expected 12 floats in 3MF transform, got {len(vals)}: {transform_str!r}")
    return vals[:9], vals[9], vals[10], vals[11]


def _replace_affine_xy(transform_str: str, tx: float, ty: float) -> str:
    """Replace ONLY the X and Y translation tokens of a 12-token 3MF transform, preserving rotation/scale/Z verbatim."""
    tokens = str(transform_str or "1 0 0 0 1 0 0 0 1 0 0 0").split()
    if len(tokens) != 12:
        raise ValueError(f"Expected 12 floats in 3MF transform, got {len(tokens)}: {transform_str!r}")
    out = list(tokens)
    out[9] = f"{round(float(tx), 3):.3f}"
    out[10] = f"{round(float(ty), 3):.3f}"
    return " ".join(out)


_STALE_SLICE_MEMBER_RE = re.compile(
    r"^Metadata/(?:"
    r"slice_info\.config"
    r"|plate_\d+\.(?:gcode(?:\.md5)?|png|json)"
    r"|plate_no_light_\d+\.png"
    r"|top_\d+\.png"
    r"|pick_\d+\.png"
    r")$",
    re.IGNORECASE,
)


def _rotated_xy_bounds(
    verts: Sequence[Tuple[float, float, float]],
    mat9: Sequence[float],
) -> Tuple[float, float, float, float]:
    """Return (x_min, x_max, y_min, y_max) after applying ONLY the 3x3 rotation/scale (zero XY translation)."""
    m00, m01, m02, m10, m11, m12, _m20, _m21, _m22 = mat9
    xs = [x * m00 + y * m10 + z * _m20 for x, y, z in verts]
    ys = [x * m01 + y * m11 + z * _m21 for x, y, z in verts]
    return min(xs), max(xs), min(ys), max(ys)


def _rects_overlap(
    a: Tuple[float, float, float, float],
    b: Tuple[float, float, float, float],
    gap: float = 0.0,
) -> bool:
    """True when axis-aligned rectangles `a` and `b` overlap or come closer than `gap` mm on both axes."""
    ox = min(a[2], b[2]) - max(a[0], b[0])
    oy = min(a[3], b[3]) - max(a[1], b[1])
    return ox > -gap + 1e-6 and oy > -gap + 1e-6


def _place_single_item(
    w: float,
    h: float,
    domain: Tuple[float, float, float, float],
    obstacles: Sequence[Tuple[float, float, float, float]],
    placed: Sequence[Tuple[float, float, float, float]],
    min_gap_mm: float,
) -> Optional[Tuple[float, float]]:
    """Find the lowest-Y then lowest-X valid bottom-left corner `(px, py)` for a `w x h` box."""
    dx0, dy0, dx1, dy1 = domain
    if w > (dx1 - dx0) + 1e-6 or h > (dy1 - dy0) + 1e-6:
        return None

    cand_xs = {round(dx0, 4)}
    cand_ys = {round(dy0, 4)}
    for ox0, oy0, ox1, oy1 in obstacles:
        cand_xs.add(round(ox1, 4))
        cand_xs.add(round(ox0 - w, 4))
        cand_ys.add(round(oy1, 4))
        cand_ys.add(round(oy0 - h, 4))
    for px0, py0, px1, py1 in placed:
        cand_xs.add(round(px1 + min_gap_mm, 4))
        cand_xs.add(round(px0 - min_gap_mm - w, 4))
        cand_ys.add(round(py1 + min_gap_mm, 4))
        cand_ys.add(round(py0 - min_gap_mm - h, 4))

    xs = sorted(x for x in cand_xs if dx0 - 1e-6 <= x <= dx1 - w + 1e-6)
    ys = sorted(y for y in cand_ys if dy0 - 1e-6 <= y <= dy1 - h + 1e-6)

    for py in ys:
        y_clamped = max(dy0, min(py, dy1 - h))
        for px in xs:
            x_clamped = max(dx0, min(px, dx1 - w))
            box = (x_clamped, y_clamped, x_clamped + w, y_clamped + h)
            if any(_rects_overlap(box, obs, gap=0.0) for obs in obstacles):
                continue
            if any(_rects_overlap(box, other, gap=min_gap_mm) for other in placed):
                continue
            return round(x_clamped, 3), round(y_clamped, 3)
    return None


def auto_arrange_boxes(
    items: Sequence[Mapping[str, Any]],
    *,
    domain: Tuple[float, float, float, float],
    obstacles: Sequence[Tuple[float, float, float, float]],
    min_gap_mm: float = DEFAULT_MIN_GAP_MM,
) -> Dict[str, Any]:
    """Deterministically pack 2D item footprints into `domain` avoiding `obstacles` with >= `min_gap_mm` clearance.

    Each item must provide `index`, `name`, `rot_x_min`, `rot_x_max`, `rot_y_min`, `rot_y_max`.
    Distinguishes individually oversized items (cannot fit even alone) from genuine multi-plate overflow.
    Returns placements indexed by original `index`.
    """
    if min_gap_mm < 0.0:
        raise ValueError(f"min_gap_mm must be >= 0, got {min_gap_mm}")

    oversized: List[Dict[str, Any]] = []
    sized_items: List[Dict[str, Any]] = []
    for it in items:
        w = float(it["rot_x_max"]) - float(it["rot_x_min"])
        h = float(it["rot_y_max"]) - float(it["rot_y_min"])
        rec = {**dict(it), "width": w, "height": h}
        solo_pos = _place_single_item(w, h, domain, obstacles, (), min_gap_mm)
        if solo_pos is None:
            oversized.append(
                {
                    "index": rec["index"],
                    "name": rec["name"],
                    "width_mm": round(w, 2),
                    "height_mm": round(h, 2),
                    "reason": (
                        f"Object {rec['name']!r} ({w:.1f}x{h:.1f}mm) cannot fit alone within buildable domain "
                        f"X=[{domain[0]:.1f}..{domain[2]:.1f}], Y=[{domain[1]:.1f}..{domain[3]:.1f}] "
                        "after reserving prime tower and bed exclusion zones."
                    ),
                }
            )
        sized_items.append(rec)

    if oversized:
        raise AutoArrangeError(
            "One or more objects exceed the available buildable area on a single plate: "
            + "; ".join(o["reason"] for o in oversized),
            oversized_objects=oversized,
        )

    # Sort largest footprints first for compact placement, while preserving original object indices in output.
    order = sorted(
        sized_items,
        key=lambda r: (-max(r["width"], r["height"]), -(r["width"] * r["height"]), int(r["index"])),
    )

    plates: List[List[Dict[str, Any]]] = []
    remaining = list(order)
    while remaining:
        placed_rects: List[Tuple[float, float, float, float]] = []
        plate_items: List[Dict[str, Any]] = []
        next_remaining: List[Dict[str, Any]] = []
        for rec in remaining:
            pos = _place_single_item(rec["width"], rec["height"], domain, obstacles, placed_rects, min_gap_mm)
            if pos is None:
                next_remaining.append(rec)
                continue
            px, py = pos
            placed_rects.append((px, py, px + rec["width"], py + rec["height"]))
            tx = round(px - float(rec["rot_x_min"]), 3)
            ty = round(py - float(rec["rot_y_min"]), 3)
            plate_items.append(
                {
                    "index": rec["index"],
                    "name": rec["name"],
                    "tx": tx,
                    "ty": ty,
                    "x_min": round(px, 2),
                    "x_max": round(px + rec["width"], 2),
                    "y_min": round(py, 2),
                    "y_max": round(py + rec["height"], 2),
                }
            )
        if not plate_items:
            # Defensive guard against infinite loops (unreachable since solo fit was checked above).
            raise AutoArrangeError("Auto-arrangement could not place remaining objects.", oversized_objects=next_remaining)
        plates.append(plate_items)
        remaining = next_remaining

    if len(plates) > 1:
        split_plan = [
            {
                "plate": p_idx + 1,
                "object_count": len(p_items),
                "objects": [item["name"] for item in sorted(p_items, key=lambda x: int(x["index"]))],
            }
            for p_idx, p_items in enumerate(plates)
        ]
        raise AutoArrangeError(
            f"Plate overflow: {len(items)} objects require {len(plates)} plates with min_gap={min_gap_mm:g}mm "
            "after reserving prime tower and bed exclusion zones. Split objects across plates using multi_plate_split.",
            multi_plate_split=split_plan,
        )

    ordered_placements = sorted(plates[0], key=lambda x: int(x["index"]))
    return {
        "placements": ordered_placements,
        "by_index": {int(p["index"]): p for p in ordered_placements},
        "domain": [round(v, 2) for v in domain],
        "obstacle_count": len(obstacles),
    }


def _build_layout_domain_and_obstacles(
    profile: bambu_printers.PrinterProfile,
    proj: Mapping[str, Any],
    *,
    is_multicolor: bool,
    busiest_layer: int,
    nozzles_used: Sequence[int],
    nozzles_pinned: bool,
    min_gap_mm: float,
) -> Tuple[Tuple[float, float, float, float], List[Tuple[float, float, float, float]]]:
    """Compute the buildable XY domain and reserved obstacle boxes (grown prime tower + cutter keepouts)."""
    bed_x, bed_y, _ = profile.bed_mm
    brim_type = str(proj.get("brim_type") or "no_brim").strip().lower()
    brim_mm = _first_float(proj.get("brim_width"), 0.0) if brim_type != "no_brim" else 0.0
    brim_mm = max(0.0, brim_mm)
    margin = max(2.0, brim_mm)

    if profile.is_multi_nozzle:
        if nozzles_pinned and nozzles_used:
            reach_box = bambu_printers.reach(profile, nozzles_used)
        else:
            reach_box = bambu_printers.reach(profile)
        dom_x0 = max(margin, float(reach_box["x_min"]))
        dom_x1 = min(bed_x - margin, float(reach_box["x_max"]))
    else:
        dom_x0 = margin
        dom_x1 = bed_x - margin
    domain = (dom_x0, margin, dom_x1, bed_y - margin)

    obstacles: List[Tuple[float, float, float, float]] = []
    for zx0, zy0, zx1, zy1 in profile.bed_exclude_zones:
        obstacles.append((zx0 - brim_mm, zy0 - brim_mm, zx1 + brim_mm, zy1 + brim_mm))

    if is_multicolor:
        base_tower = _extract_prime_tower_bbox(proj, profile)
        grown_tower = _extract_prime_tower_bbox(proj, profile, max(busiest_layer, 2))
        tower = grown_tower or base_tower
        if tower is not None:
            tx0 = min(tower["x_min"], base_tower["x_min"]) if base_tower else tower["x_min"]
            ty0 = min(tower["y_min"], base_tower["y_min"]) if base_tower else tower["y_min"]
            tx1 = max(tower["x_max"], base_tower["x_max"]) if base_tower else tower["x_max"]
            ty1 = max(tower["y_max"], base_tower["y_max"]) if base_tower else tower["y_max"]
            pad = max(min_gap_mm, brim_mm)
            obstacles.append((tx0 - pad, ty0 - pad, tx1 + pad, ty1 + pad))

    return domain, obstacles


def auto_layout_3mf(
    src_3mf: Path,
    dst_3mf: Path,
    *,
    min_gap_mm: float = DEFAULT_MIN_GAP_MM,
    printer: Optional[str] = None,
) -> Dict[str, Any]:
    """Auto-arrange objects in an existing .3mf, mutating ONLY XY translations and auditing before atomic replace."""
    if not src_3mf.is_file():
        raise FileNotFoundError(f"Source .3mf not found: {src_3mf}")

    with zipfile.ZipFile(src_3mf, "r") as zin:
        names = set(zin.namelist())
        if "3D/3dmodel.model" not in names or "Metadata/project_settings.config" not in names:
            raise ValueError(f"Archive {src_3mf.name} is missing 3D/3dmodel.model or Metadata/project_settings.config")
        proj = json.loads(zin.read("Metadata/project_settings.config").decode("utf-8"))
        profile = bambu_printers.get_printer(printer) if printer else bambu_printers.printer_from_project(proj)
        if profile is None:
            raise ValueError("Unable to identify target Bambu printer from .3mf; pass --printer.")
        declared_nozzle = bambu_printers.project_nozzle(proj)
        if declared_nozzle is not None:
            profile = bambu_printers.with_nozzle(profile, declared_nozzle)

        ms_root: Optional[ET.Element] = None
        if "Metadata/model_settings.config" in names:
            ms_root = ET.fromstring(zin.read("Metadata/model_settings.config"))

        ns_core = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
        ns_prod = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}"
        root_xml_bytes = zin.read("3D/3dmodel.model")
        root_tree = ET.fromstring(root_xml_bytes)

        # Collect per-object local vertices before item transform, preserving all nested component transforms.
        model_objects: Dict[Tuple[str, str], ET.Element] = {}
        meshes: Dict[Tuple[str, str], List[Tuple[float, float, float]]] = {}
        for fname in sorted(names):
            if not fname.endswith(".model"):
                continue
            tree = root_tree if fname == "3D/3dmodel.model" else ET.fromstring(zin.read(fname))
            for obj in tree.findall(f".//{ns_core}object"):
                cid = obj.attrib.get("id", "")
                model_objects[(fname, cid)] = obj
                mesh = obj.find(f"{ns_core}mesh")
                if mesh is not None:
                    pts = [(float(v.attrib["x"]), float(v.attrib["y"]), float(v.attrib["z"])) for v in mesh.iter(f"{ns_core}vertex")]
                    if pts:
                        meshes[(fname, cid)] = pts

        def _collect_local_verts(mpath: str, cid: str, visited: FrozenSet[Tuple[str, str]]) -> List[Tuple[float, float, float]]:
            norm = mpath.lstrip("/")
            key = (norm, cid)
            if key in visited:
                return []
            el = model_objects.get(key)
            if el is None:
                return []
            out: List[Tuple[float, float, float]] = list(meshes.get(key) or ())
            nxt = visited | {key}
            comps = el.find(f"{ns_core}components")
            if comps is not None:
                for comp in comps.findall(f"{ns_core}component"):
                    cp = comp.attrib.get(f"{ns_prod}path") or comp.attrib.get("path") or norm
                    coid = comp.attrib.get("objectid", "")
                    ctf = comp.attrib.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0")
                    sub_v = _collect_local_verts(cp, coid, nxt)
                    if sub_v:
                        out.extend(_apply_affine_3x4(sub_v, ctf))
            return out

        build_items = root_tree.findall(f".//{ns_core}build/{ns_core}item")
        if not build_items:
            raise ValueError(f"No build items found in {src_3mf.name}")

        # Determine multi-color state, busiest layer, and pinned nozzles for domain/tower reservation.
        bands = _part_layer_bands(zin, ms_root)
        all_slots = set().union(*(s for _, _, s in bands)) if bands else {1}
        object_settings = [_object_metadata(obj) for obj in ms_root.findall("object")] if ms_root is not None else []
        support_slots = _support_slots(proj, object_settings)
        all_slots.update(support_slots)
        is_multicolor = len(all_slots) > 1
        busiest = max_filaments_per_layer(bands, support_slots) if is_multicolor else 0
        fmap_mode, fmap = _read_plate_filament_map(ms_root, proj)
        nozzles_pinned = profile.is_multi_nozzle and fmap_mode == bambu_printers.FILAMENT_MAP_MODE_MANUAL
        nozzles_used: List[int] = []
        if nozzles_pinned:
            nozzles_used = sorted({fmap[slot - 1] for slot in all_slots if 1 <= slot <= len(fmap)})

        # Keep existing grown tower inside plate if needed (only update project_settings if tower moves).
        proj_copy = json.loads(json.dumps(proj))
        if is_multicolor:
            _fit_prime_tower(proj_copy, profile, busiest, nozzles_used)

        domain, obstacles = _build_layout_domain_and_obstacles(
            profile,
            proj_copy,
            is_multicolor=is_multicolor,
            busiest_layer=busiest,
            nozzles_used=nozzles_used,
            nozzles_pinned=nozzles_pinned,
            min_gap_mm=min_gap_mm,
        )

        arrange_items: List[Dict[str, Any]] = []
        original_tfs: List[str] = []
        for idx, item in enumerate(build_items):
            oid = item.attrib.get("objectid", str(idx))
            tf_str = item.attrib.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0")
            mat9, _tx, _ty, _tz = _parse_affine_3x4(tf_str)
            original_tfs.append(tf_str)
            local_verts = _collect_local_verts("3D/3dmodel.model", oid, frozenset())
            if not local_verts:
                raise ValueError(f"Build item objectid={oid} has no mesh vertices")
            rx0, rx1, ry0, ry1 = _rotated_xy_bounds(local_verts, mat9)
            arrange_items.append(
                {
                    "index": idx,
                    "name": f"object_{oid}",
                    "object_id": oid,
                    "rot_x_min": rx0,
                    "rot_x_max": rx1,
                    "rot_y_min": ry0,
                    "rot_y_max": ry1,
                }
            )

        arranged = auto_arrange_boxes(arrange_items, domain=domain, obstacles=obstacles, min_gap_mm=min_gap_mm)

        # Rewrite ONLY the X and Y translation tokens on each <item ...> in 3D/3dmodel.model in original order.
        root_text = root_xml_bytes.decode("utf-8")
        item_tag_re = re.compile(r"<item\b[^>]*>")
        tf_attr_re = re.compile(r'\btransform="[^"]*"')
        item_counter = [0]

        def _rewrite_item(match: re.Match) -> str:
            idx = item_counter[0]
            item_counter[0] += 1
            tag = match.group(0)
            if idx >= len(original_tfs):
                return tag
            pl = arranged["by_index"][idx]
            new_tf = _replace_affine_xy(original_tfs[idx], pl["tx"], pl["ty"])
            if tf_attr_re.search(tag):
                return tf_attr_re.sub(f'transform="{new_tf}"', tag, count=1)
            if tag.endswith("/>"):
                return f'{tag[:-2]} transform="{new_tf}"/>'
            return f'{tag[:-1]} transform="{new_tf}">'

        new_root_text = item_tag_re.sub(_rewrite_item, root_text)
        if item_counter[0] != len(original_tfs):
            raise RuntimeError(f"Expected {len(original_tfs)} <item> tags in 3D/3dmodel.model, rewrote {item_counter[0]}")

        dst_3mf.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".auto_layout_", suffix=".3mf", dir=str(dst_3mf.parent))
        os.close(fd)
        tmp_path = Path(tmp_name)
        stripped_slice_files: List[str] = []
        try:
            with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for info in zin.infolist():
                    if _STALE_SLICE_MEMBER_RE.match(info.filename):
                        stripped_slice_files.append(info.filename)
                        continue
                    if info.filename == "3D/3dmodel.model":
                        zout.writestr(info.filename, new_root_text.encode("utf-8"))
                    elif info.filename == "Metadata/project_settings.config" and proj_copy != proj:
                        zout.writestr(info.filename, json.dumps(proj_copy, indent=2).encode("utf-8"))
                    else:
                        zout.writestr(info, zin.read(info.filename))
        except Exception:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise

    # Close source zip before auditing and atomically replacing dst_3mf (safe for in-place dst_3mf == src_3mf on Windows too).
    try:
        audit = audit_3mf(tmp_path, min_gap_mm=min_gap_mm, printer=profile.key)
        if audit["verdict"] != "PROCEED":
            raise AutoArrangeError(
                f"Auto-arranged archive failed post-layout audit: {'; '.join(audit['errors'])}"
            )
        os.replace(str(tmp_path), str(dst_3mf))
    except Exception:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise

    return {
        "verdict": "PROCEED",
        "input": str(src_3mf),
        "output": str(dst_3mf),
        "printer": profile.key,
        "min_gap_mm": min_gap_mm,
        "object_count": len(arranged["placements"]),
        "placements": arranged["placements"],
        "stripped_stale_slice_files": stripped_slice_files,
        "audit_verdict": audit["verdict"],
        "audit_warnings": audit["warnings"],
    }


def pack_from_manifest(
    manifest_path: Path,
    out_path: Path,
    template_3mf: Optional[Path] = None,
    template_json: Optional[Path] = None,
    mode: Optional[str] = None,
    material: Optional[str] = None,
    auto_brim: bool = True,
    pause_z: Optional[Sequence[float]] = None,
    printer: Optional[str] = None,
    filament_nozzles: Any = None,
    ams_status: Optional[Mapping[str, Any]] = None,
    hotends: Any = None,
    nozzle: Any = None,
    auto_arrange: bool = False,
    min_gap_mm: float = DEFAULT_MIN_GAP_MM,
) -> Dict[str, Any]:
    """Build a complete Bambu Studio .3mf archive from a JSON plate manifest."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base_dir = manifest_path.parent
    profile, proj = _resolve_pack_printer(printer, manifest, template_3mf, template_json, nozzle)
    preset_overrides = proj.pop(bambu_printers.PRESET_OVERRIDES_KEY, None) or {}
    if ams_status is not None:
        if "ams_slots" not in ams_status:
            import bambu_preflight

            ams_status = bambu_preflight.normalize_printer_status(dict(ams_status), printer=profile.key)
        status_printer = bambu_printers.printer_from_model((ams_status.get("printer") or {}).get("model"))
        if status_printer is not None and status_printer.key != profile.key:
            raise ValueError(
                f"AMS status comes from a {status_printer.name} but the plate targets {profile.name}; "
                f"pass --printer {status_printer.key}."
            )

    resolved_mode = str(mode or manifest.get("mode") or "art").strip().lower()
    if resolved_mode not in ("art", "functional", "hueforge"):
        raise ValueError(f"Unsupported pack mode {resolved_mode!r}; expected art, functional, or hueforge")
    resolved_material = str(material or manifest.get("material") or "pla").strip().lower()

    default_preset = profile.default_presets.get(resolved_mode)
    if default_preset is None and not manifest.get("preset"):
        raise ValueError(
            f"{resolved_mode} mode needs 0.08mm layers, below what a {profile.nozzle_mm} mm nozzle can print "
            f"({profile.label}); use a 0.2 or 0.4 mm nozzle (--nozzle 0.4)."
        )
    preset = str(manifest.get("preset") or default_preset)
    preset_note: Optional[str] = None
    if preset not in profile.presets:
        # A manifest written for another supported printer still packs: use this printer's preset at that layer height.
        translated = bambu_printers.translate_preset(preset, profile)
        if translated is None:
            raise ValueError(
                f"Unsupported preset {preset!r} for {profile.name}; expected one of {sorted(profile.presets)}"
            )
        preset_note = f"preset {preset!r} is not a {profile.name} preset; using {translated!r}"
        preset = translated
    # Bundled templates carry the settings that differ between a printer's official presets.
    for key, val in (preset_overrides.get(preset) or {}).items():
        proj[key] = val
    layer_height = str(manifest.get("layer_height") or preset.split("mm", 1)[0])
    proj["print_settings_id"] = preset
    proj["inherits"] = preset
    proj["layer_height"] = layer_height
    proj["initial_layer_print_height"] = "0.16" if resolved_mode == "hueforge" else layer_height
    flush_multiplier = str(manifest.get("flush_multiplier", "0.80"))
    # Multi-nozzle projects store one flush multiplier per nozzle.
    proj["flush_multiplier"] = (
        [flush_multiplier] * len(profile.nozzles) if profile.is_multi_nozzle else flush_multiplier
    )
    proj["enable_prime_tower"] = "1"
    proj["timelapse_type"] = "0"

    mode_notes: List[str] = [preset_note] if preset_note else []
    if resolved_mode == "functional":
        proj["sparse_infill_pattern"] = "gyroid"
        proj["sparse_infill_density"] = "10%"
        proj["wall_loops"] = "3"
        mode_notes.append("functional mode: gyroid 10% infill, 3 wall loops")
    elif resolved_mode == "hueforge":
        if _layer_limits(proj)[0] > 0.08:
            raise ValueError(
                f"hueforge mode needs 0.08mm layers; a {profile.nozzle_mm} mm nozzle prints {_layer_limits(proj)[0]:g}mm "
                "and up. Use a 0.2 or 0.4 mm nozzle."
            )
        proj["layer_height"] = "0.08"
        # 0.16mm first layer, capped at what the nozzle can lay down (0.2 mm nozzle: 0.14mm).
        proj["initial_layer_print_height"] = f"{min(0.16, _layer_limits(proj)[1]):g}"
        proj["sparse_infill_density"] = "100%"
        proj["sparse_infill_pattern"] = "alignedrectilinear"
        proj["enable_support"] = "0"
        mode_notes.append(
            f"hueforge mode: 0.08mm layers, {proj['initial_layer_print_height']}mm first layer, "
            "100% alignedrectilinear, zero supports"
        )

    explicit_overrides = dict(manifest.get("project_overrides") or {})
    deferred_override_keys = set(PER_FILAMENT_KEYS) | {
        "filament_colour",
        "flush_volumes_matrix",
        "filament_self_index",
        "filament_dev_value_count",
    }
    for key, val in explicit_overrides.items():
        if key in deferred_override_keys:
            continue
        proj[key] = val if isinstance(val, (list, dict)) else str(val)
    post_override_nozzle = bambu_printers.validate_project_nozzles(proj)
    if post_override_nozzle is not None and post_override_nozzle != profile.nozzle_mm:
        raise ValueError(
            f"project_overrides sets nozzle diameter {post_override_nozzle} mm, which does not match "
            f"target {profile.label}; pass --nozzle {post_override_nozzle} or remove the override."
        )
    _check_layer_height(proj, profile)

    objects_spec = manifest.get("objects") or []
    if not objects_spec:
        raise ValueError("Plate manifest must define at least one entry in 'objects'")

    obj_model_files: Dict[str, str] = {}
    root_objects_xml: List[str] = []
    build_items_data: List[Dict[str, Any]] = []
    model_settings_objs: List[str] = []
    plate_instances_xml: List[str] = []
    rels_3d: List[str] = []
    brim_triggers: List[Dict[str, Any]] = []

    support_slots = _support_slots(proj, [spec.get("metadata") or {} for spec in objects_spec])
    filaments_used = support_slots.copy()
    layer_bands: List[Tuple[float, float, FrozenSet[int]]] = []
    default_transform = f"1 0 0 0 1 0 0 0 1 {profile.default_center[0]} {profile.default_center[1]} 0.0"

    next_part_id = 1
    next_root_id = 100
    for idx, spec in enumerate(objects_spec):
        obj_file_idx = idx + 1
        obj_rel_path = f"/3D/Objects/object_{obj_file_idx}.model"
        rels_3d.append(
            f' <Relationship Target="{obj_rel_path}" Id="rel-{obj_file_idx}" '
            f'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        )
        comp_xml: List[str] = []
        ms_parts_xml: List[str] = []
        sub_objs_xml: List[str] = []
        total_faces = 0
        merged_verts: List[Tuple[float, float, float]] = []
        merged_faces: List[Tuple[int, int, int]] = []
        parts = spec.get("parts") or []
        if not parts:
            raise ValueError(f"Object {spec.get('name', idx)!r} has no parts")

        part_bands: List[Tuple[List[Tuple[float, float, float]], FrozenSet[int]]] = []
        for part in parts:
            part_id = next_part_id
            next_part_id += 1
            p_uuid, c_uuid = str(uuid.uuid4()), str(uuid.uuid4())
            src_path = Path(part["source"])
            if not src_path.is_absolute():
                src_path = (base_dir / src_path).resolve()
            ext = int(part.get("extruder", 1))
            filaments_used.add(ext)
            suffix = src_path.suffix.lower()

            if suffix == ".stl":
                verts, faces = _parse_stl_mesh(src_path)
                sub_objs_xml.append(_mesh_to_xml_object(part_id, verts, faces, p_uuid))
                fc = len(faces)
            elif suffix == ".npz":
                verts, faces, tri_colors = _parse_npz_mesh(src_path)
                filaments_used.update(int(c) + 1 for c in tri_colors or [])
                sub_objs_xml.append(_mesh_to_xml_object(part_id, verts, faces, p_uuid, tri_colors=tri_colors))
                fc = len(faces)
            else:
                raise ValueError(f"Unsupported part mesh format {src_path.name}; use .stl or .npz")

            part_slots = frozenset(int(c) + 1 for c in tri_colors) if suffix == ".npz" and tri_colors else frozenset({ext})
            part_bands.append((verts, part_slots))
            v_off = len(merged_verts)
            merged_verts.extend(verts)
            merged_faces.extend((a + v_off, b + v_off, c + v_off) for a, b, c in faces)

            total_faces += fc
            comp_xml.append(
                f'    <component p:path="{obj_rel_path}" objectid="{part_id}" p:UUID="{c_uuid}" '
                f'transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
            )
            part_name_esc = html.escape(str(part.get("name", spec["name"])), quote=True)
            ms_parts_xml.append(
                f'    <part id="{part_id}" subtype="normal_part" uuid="{c_uuid}">\n'
                f'      <metadata key="name" value="{part_name_esc}"/>\n'
                f'      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n'
                f'      <metadata key="extruder" value="{ext}"/>\n'
                f'      <mesh_stat face_count="{fc}" edges_fixed="0" degenerate_facets="0" '
                f'facets_removed="0" facets_reversed="0" backwards_edges="0"/>\n'
                f'    </part>'
            )

        item_tf_str = str(spec.get("transform", default_transform))
        for part_verts, part_slots in part_bands:
            zs = [v[2] for v in _apply_affine_3x4(part_verts, item_tf_str)]
            if zs:
                layer_bands.append((min(zs), max(zs), part_slots))
        if auto_brim and merged_verts and merged_faces:
            world_verts = _apply_affine_3x4(merged_verts, item_tf_str)
            for finding in bambu_cad_preview.check_mesh_brim_triggers(
                world_verts, merged_faces, material=resolved_material, object_name=str(spec["name"])
            ):
                brim_triggers.append(finding.to_dict())

        obj_model_files[f"3D/Objects/object_{obj_file_idx}.model"] = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<model unit="millimeter" xml:lang="en-US" '
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
            'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
            'requiredextensions="p">\n'
            ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
            ' <resources>\n' + "\n".join(sub_objs_xml) + "\n"
            ' </resources>\n'
            '</model>\n'
        )

        root_id = next_root_id
        next_root_id += 1
        root_uuid, item_uuid = str(uuid.uuid4()), str(uuid.uuid4())
        obj_ext = int(spec.get("extruder", parts[0].get("extruder", 1)))
        filaments_used.add(obj_ext)
        extra_meta = "".join(
            f'    <metadata key="{html.escape(str(k), quote=True)}" value="{html.escape(str(v), quote=True)}"/>\n'
            for k, v in (spec.get("metadata") or {}).items()
        )
        root_objects_xml.append(
            f'  <object id="{root_id}" p:UUID="{root_uuid}" type="model">\n'
            f'   <components>\n' + "\n".join(comp_xml) + "\n"
            f'   </components>\n'
            f'  </object>'
        )
        build_items_data.append(
            {
                "index": idx,
                "name": str(spec["name"]),
                "root_id": root_id,
                "item_uuid": item_uuid,
                "transform": item_tf_str,
                "verts": merged_verts,
            }
        )
        obj_name_esc = html.escape(str(spec["name"]), quote=True)
        model_settings_objs.append(
            f'  <object id="{root_id}">\n'
            f'    <metadata key="name" value="{obj_name_esc}"/>\n'
            f'    <metadata key="extruder" value="{obj_ext}"/>\n'
            f'    <metadata face_count="{total_faces}"/>\n'
            f'{extra_meta}' + "\n".join(ms_parts_xml) + "\n"
            f'  </object>'
        )
        plate_instances_xml.append(
            f'    <model_instance>\n'
            f'      <metadata key="object_id" value="{root_id}"/>\n'
            f'      <metadata key="instance_id" value="0"/>\n'
            f'      <metadata key="identify_id" value="{100 + idx}"/>\n'
            f'    </model_instance>'
        )

    # More AMS units / external spools than the template has filaments for: grow using original template dimensions first.
    bad = sorted(f for f in filaments_used if f < 1)
    if bad:
        raise ValueError(f"Plate uses invalid filament slot(s) {bad}; slots start at 1.")
    explicit_colors = explicit_overrides.get("filament_colour")
    explicit_matrix = explicit_overrides.get("flush_volumes_matrix")
    wanted = max(filaments_used, default=0)
    if isinstance(explicit_colors, list):
        wanted = max(wanted, len(explicit_colors))
    grown = grow_filaments(proj, profile, wanted, rebuild_flush_matrix=(explicit_matrix is None))
    if grown:
        mode_notes.append(f"template grown to {wanted} filaments for slots {grown[0]}-{grown[-1]}")
    filament_count = len(proj.get("filament_colour") or []) or profile.template_filaments
    if explicit_colors is not None:
        if not isinstance(explicit_colors, list) or len(explicit_colors) != filament_count:
            raise ValueError(
                f"project_overrides['filament_colour'] must be a list of {filament_count} colors "
                f"(got {len(explicit_colors) if isinstance(explicit_colors, list) else type(explicit_colors).__name__})."
            )
        proj["filament_colour"] = list(explicit_colors)
        if explicit_matrix is None:
            proj["flush_volumes_matrix"] = build_flush_matrix(proj["filament_colour"], project_nozzle_volumes(proj, profile))
    if explicit_matrix is not None:
        expected_matrix_len = len(profile.nozzles) * filament_count * filament_count
        if not isinstance(explicit_matrix, list) or len(explicit_matrix) != expected_matrix_len:
            raise ValueError(
                f"project_overrides['flush_volumes_matrix'] has "
                f"{len(explicit_matrix) if isinstance(explicit_matrix, list) else type(explicit_matrix).__name__} entries; "
                f"expected {expected_matrix_len} ({len(profile.nozzles)} nozzle(s) x {filament_count}^2 filaments)."
            )
        proj["flush_volumes_matrix"] = list(explicit_matrix)
    for key, val in explicit_overrides.items():
        if key not in deferred_override_keys or key in ("filament_colour", "flush_volumes_matrix"):
            continue
        if key in PER_FILAMENT_KEYS and isinstance(val, list):
            fixed = PER_FILAMENT_EXTRA_ENTRIES.get(key, 0)
            span = len(val) - fixed
            if len(val) != 1 and (span <= 0 or span % filament_count != 0):
                raise ValueError(
                    f"project_overrides[{key!r}] has {len(val)} entries; expected 1 or "
                    f"{f'{fixed} + ' if fixed else ''}a positive multiple of {filament_count} filaments."
                )
        proj[key] = list(val) if isinstance(val, list) else (val if isinstance(val, dict) else str(val))

    # Apply verified material presets (using per-key template strides) and enforce 0.2mm abrasive / enclosure gates.
    raw_slot_mats = manifest.get("slot_materials")
    slot_materials: Dict[int, str] = {}
    if isinstance(raw_slot_mats, Mapping):
        for sk, sv in raw_slot_mats.items():
            try:
                slot_materials[int(sk)] = str(sv)
            except (TypeError, ValueError):
                continue
    mat_preset_notes = _apply_material_presets(
        proj,
        profile,
        resolved_material,
        slot_materials=slot_materials or None,
        explicit_overrides=explicit_overrides,
        filaments_used=sorted(filaments_used),
    )
    mode_notes.extend(mat_preset_notes)

    # Multi-nozzle printers: pin each filament to the nozzle its spool feeds, or leave it to Bambu Studio.
    filament_map_mode = bambu_printers.FILAMENT_MAP_MODE_AUTO
    filament_map = [1] * filament_count
    nozzle_report: Dict[str, str] = {}
    colors_synced: List[int] = []
    if profile.is_multi_nozzle:
        nozzle_map, nozzle_source = _resolve_filament_nozzles(profile, manifest, filament_nozzles, ams_status)
        if nozzle_map or ams_status is not None:
            missing = sorted(f for f in filaments_used if f not in nozzle_map)
            if missing:
                raise ValueError(
                    f"No nozzle known for filament slot(s) {missing} (from {nozzle_source}). "
                    "Load those AMS slots or list every used slot in --filament-nozzles, e.g. '1:right,2:right,5:left'."
                )
            material_notes = _check_nozzle_materials(
                profile, nozzle_map, filaments_used, ams_status, resolved_material, proj=proj
            )
            mode_notes.extend(material_notes)
            spare = nozzle_map[min(filaments_used)]
            filament_map = [nozzle_map.get(slot, spare) for slot in range(1, filament_count + 1)]
            filament_map_mode = bambu_printers.FILAMENT_MAP_MODE_MANUAL
            labels = {n.extruder: n.label for n in profile.nozzles}
            nozzle_report = {str(slot): labels[nozzle_map[slot]] for slot in sorted(filaments_used)}
            mode_notes.append(
                f"{profile.name} nozzles pinned from {nozzle_source}: "
                + ", ".join(f"filament {slot} -> {label}" for slot, label in nozzle_report.items())
            )
        else:
            mode_notes.append(
                f"{profile.name} nozzle assignment left to Bambu Studio ({filament_map_mode}); pass --ams-status or "
                "--filament-nozzles so each filament is sliced for the nozzle its spool is loaded on"
            )
        proj["filament_map"] = [str(v) for v in filament_map]
        proj["filament_map_mode"] = filament_map_mode
        ams_counts = _ams_counts_from_status(ams_status, profile) if ams_status is not None else None
        if ams_counts:
            proj["extruder_ams_count"] = ams_counts
    # Sync live spool colors and flush matrix on all printers (single- and multi-nozzle) unless overridden.
    if ams_status is not None and not {"filament_colour", "flush_volumes_matrix"} & set(explicit_overrides):
        colors_synced = _sync_filament_colors_from_ams(proj, ams_status, profile)
        if colors_synced:
            mode_notes.append(
                "filament colors and flush volumes set from live AMS slots " + ", ".join(str(c) for c in colors_synced)
            )
    hotend_report = _apply_hotend_rack(proj, profile, hotends if hotends is not None else manifest.get("hotends"))
    if hotend_report:
        mode_notes.append(
            f"{profile.name} hotend rack: "
            + ", ".join(f"{label} nozzle {count}" for label, count in hotend_report.items() if not label.endswith("_flow"))
            + "".join(f" ({v['Standard']} Standard + {v['High Flow']} High Flow)" for k, v in hotend_report.items() if k.endswith("_flow"))
        )
    if not profile.is_multi_nozzle and (filament_nozzles or manifest.get("filament_nozzles")):
        raise ValueError(f"filament_nozzles only applies to multi-nozzle printers; {profile.name} has one nozzle.")

    # Many filaments make Bambu Studio's prime tower grow; keep it on the plate unless the manifest placed it.
    busiest_layer = max_filaments_per_layer(layer_bands, support_slots)
    nozzles_pinned_now = profile.is_multi_nozzle and filament_map_mode == bambu_printers.FILAMENT_MAP_MODE_MANUAL
    nozzles_used_now = sorted({filament_map[slot - 1] for slot in filaments_used}) if nozzles_pinned_now else []
    if len(filaments_used) > 1 and not {"wipe_tower_x", "wipe_tower_y"} & set(explicit_overrides):
        tower_note = _fit_prime_tower(proj, profile, busiest_layer, nozzles_used_now)
        if tower_note:
            mode_notes.append(tower_note)

    # Geometry-driven auto-brim escalation unless caller explicitly set brim overrides
    auto_brim_applied = False
    if auto_brim and brim_triggers and "brim_type" not in explicit_overrides and "brim_width" not in explicit_overrides:
        proj["brim_type"] = "outer_only"
        proj["brim_width"] = "5"
        auto_brim_applied = True
        rules = sorted({t["rule"] for t in brim_triggers})
        mode_notes.append(f"auto-brim enabled (outer_only, 5mm) triggered by: {', '.join(rules)}")

    # Optional deterministic 2D auto-arrangement (mutates ONLY XY translation, reserving grown prime tower & cutter zones).
    layout_placements: Optional[List[Dict[str, Any]]] = None
    if auto_arrange or bool(manifest.get("auto_arrange")):
        domain, obstacles = _build_layout_domain_and_obstacles(
            profile,
            proj,
            is_multicolor=len(filaments_used) > 1,
            busiest_layer=busiest_layer,
            nozzles_used=nozzles_used_now,
            nozzles_pinned=nozzles_pinned_now,
            min_gap_mm=min_gap_mm,
        )
        arrange_inputs: List[Dict[str, Any]] = []
        parsed_item_tfs: List[Tuple[List[float], float, float, float]] = []
        for entry in build_items_data:
            mat9, tx, ty, tz = _parse_affine_3x4(entry["transform"])
            parsed_item_tfs.append((mat9, tx, ty, tz))
            if not entry["verts"]:
                raise ValueError(f"Object {entry['name']!r} has no mesh vertices for auto-arrangement.")
            rx0, rx1, ry0, ry1 = _rotated_xy_bounds(entry["verts"], mat9)
            arrange_inputs.append(
                {
                    "index": entry["index"],
                    "name": entry["name"],
                    "rot_x_min": rx0,
                    "rot_x_max": rx1,
                    "rot_y_min": ry0,
                    "rot_y_max": ry1,
                }
            )
        arranged = auto_arrange_boxes(arrange_inputs, domain=domain, obstacles=obstacles, min_gap_mm=min_gap_mm)
        layout_placements = arranged["placements"]
        for entry in build_items_data:
            pl = arranged["by_index"][entry["index"]]
            entry["transform"] = _replace_affine_xy(entry["transform"], pl["tx"], pl["ty"])
        mode_notes.append(f"auto-arranged {len(layout_placements)} object(s) with min_gap={min_gap_mm:g}mm")

    build_items_xml = [
        f'  <item objectid="{entry["root_id"]}" p:UUID="{entry["item_uuid"]}" '
        f'transform="{html.escape(entry["transform"], quote=True)}" printable="1"/>'
        for entry in build_items_data
    ]

    # Embedded hardware pause-layer G-code metadata (M400 U1 pauses Bambu printers cleanly)
    raw_pauses = list(manifest.get("pause_z") or []) + list(pause_z or [])
    pause_layers: List[Dict[str, Any]] = []
    custom_gcode_xml: Optional[str] = None
    if raw_pauses:
        pause_layers = _compute_pause_layers(
            raw_pauses,
            initial_layer_h=float(proj.get("initial_layer_print_height") or proj.get("layer_height") or 0.2),
            layer_h=float(proj.get("layer_height") or 0.2),
        )
        layer_entries = "\n".join(
            f'    <layer top_z="{pl["z_mm"]:.3f}" type="2" extruder="1" color="" extra="M400 U1"/>'
            for pl in pause_layers
        )
        custom_gcode_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<custom_gcodes_per_layer>\n'
            '  <plate>\n'
            '    <plate_info id="1"/>\n'
            f'{layer_entries}\n'
            '    <mode value="SingleAsMulti"/>\n'
            '  </plate>\n'
            '</custom_gcodes_per_layer>\n'
        )
        mode_notes.append(
            "embedded pause layers: " + ", ".join(f"L{pl['layer']} (Z={pl['z_mm']}mm)" for pl in pause_layers)
        )

    plate_name = html.escape(str(manifest.get("plate_name") or out_path.stem), quote=True)
    root_3dmodel_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
        'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
        'requiredextensions="p">\n'
        ' <metadata name="Application">BambuStudio-02.09.02.62</metadata>\n'
        ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
        f' <metadata name="Title">{plate_name}</metadata>\n'
        ' <resources>\n' + "\n".join(root_objects_xml) + "\n"
        ' </resources>\n'
        f' <build p:UUID="{uuid.uuid4()}">\n' + "\n".join(build_items_xml) + "\n"
        ' </build>\n'
        '</model>\n'
    )
    model_settings_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<config>\n' + "\n".join(model_settings_objs) + "\n"
        '  <plate>\n'
        '    <metadata key="plater_id" value="1"/>\n'
        f'    <metadata key="plater_name" value="{plate_name}"/>\n'
        '    <metadata key="locked" value="false"/>\n'
        f'    <metadata key="filament_map_mode" value="{filament_map_mode}"/>\n'
        f'    <metadata key="filament_maps" value="{" ".join(str(v) for v in filament_map)}"/>\n'
        f'    <metadata key="filament_volume_maps" value="{" ".join(["0"] * filament_count)}"/>\n'
        + "\n".join(plate_instances_xml) + "\n"
        '  </plate>\n'
        '  <assemble>\n'
        '  </assemble>\n'
        '</config>\n'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
        ' <Default Extension="png" ContentType="image/png"/>\n'
        ' <Default Extension="gcode" ContentType="text/x.gcode"/>\n'
        '</Types>\n'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
        '</Relationships>\n'
    )
    model_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        + "\n".join(rels_3d) + "\n"
        '</Relationships>\n'
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        zout.writestr("[Content_Types].xml", content_types)
        zout.writestr("_rels/.rels", root_rels)
        zout.writestr("3D/3dmodel.model", root_3dmodel_xml)
        zout.writestr("3D/_rels/3dmodel.model.rels", model_rels)
        for rel_file, xml in obj_model_files.items():
            zout.writestr(rel_file, xml)
        zout.writestr("Metadata/model_settings.config", model_settings_xml)
        zout.writestr("Metadata/project_settings.config", json.dumps(proj, indent=2))
        if custom_gcode_xml is not None:
            zout.writestr("Metadata/custom_gcode_per_layer.xml", custom_gcode_xml)

    return {
        "verdict": "PROCEED",
        "output": str(out_path),
        "printer": profile.key,
        "nozzle_mm": profile.nozzle_mm,
        "preset": preset,
        "filaments_used": sorted(filaments_used),
        "filament_map_mode": filament_map_mode if profile.is_multi_nozzle else None,
        "filament_nozzles": nozzle_report,
        "hotends": hotend_report,
        "filament_colors_synced": colors_synced,
        "mode": resolved_mode,
        "material": resolved_material,
        "auto_arranged": layout_placements is not None,
        "layout_placements": layout_placements,
        "auto_brim_applied": auto_brim_applied,
        "brim_triggers": brim_triggers,
        "pause_layers": pause_layers,
        "notes": mode_notes,
        "object_count": len(objects_spec),
        "bytes": out_path.stat().st_size,
    }


def _load_ams_status(path: Optional[str]) -> Optional[Dict[str, Any]]:
    """Read saved printer status; raw `bambu printer status --json` output is normalized on the fly."""
    if not path:
        return None
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return payload


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Bambu Studio .3mf packager, paint remapper, and plate auditor.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_remap = sub.add_parser("remap-paint", help="Remap paint_color attributes in a .3mf in a single collision-free pass.")
    p_remap.add_argument("--input", required=True, help="Source .3mf path.")
    p_remap.add_argument("--output", required=True, help="Destination .3mf path.")
    p_remap.add_argument("--map", required=True, help="Slot or paint_color map, e.g. '1:3,2:4,3:2,4:1'.")

    printer_keys = sorted(bambu_printers.PRINTERS)
    p_audit = sub.add_parser("audit", help="Validate .3mf presets, extruder tags, flush floor, nozzle reach, and bed clearance.")
    p_audit.add_argument("--printer", choices=printer_keys, default=None, help="Printer the plate must target (default: read from the .3mf).")
    p_audit.add_argument("--input", required=True, help="Path to .3mf archive to audit.")
    p_audit.add_argument("--allow-low-flush-blocks", action="store_true", help="Allow flush_multiplier < 0.75 for solid block plates.")
    p_audit.add_argument("--min-gap-mm", type=float, default=DEFAULT_MIN_GAP_MM, help="Minimum XY clearance between objects in mm (default 6.0).")

    p_pack = sub.add_parser("pack", help="Pack STL/NPZ parts from a JSON plate manifest into a Bambu Studio .3mf.")
    p_pack.add_argument("--manifest", required=True, help="Path to JSON plate manifest.")
    p_pack.add_argument("--output", required=True, help="Output .3mf path.")
    p_pack.add_argument("--template-3mf", default=None, help="Optional reference .3mf to source project_settings.config.")
    p_pack.add_argument("--template-json", default=None, help="Optional JSON template overriding the bundled printer template.")
    p_pack.add_argument("--printer", choices=printer_keys, default=None, help="Target printer (default: manifest 'printer', then $PANDA_PRINTER, then p2s).")
    p_pack.add_argument(
        "--nozzle",
        default=None,
        help="Nozzle diameter in mm (default: manifest 'nozzle', then $PANDA_NOZZLE, then 0.4). The H2C and X2D also "
        "have 0.2, 0.6 and 0.8 mm profiles; hueforge mode needs 0.2 or 0.4.",
    )
    p_pack.add_argument(
        "--hotends",
        default=None,
        help="H2C: Vortek hotends of the plate's nozzle size on the right nozzle, as a count (3) or by flow type "
        "(2+1hf = two Standard, one High Flow). Each right-nozzle filament can get its own hotend, so swaps between "
        "them need almost no purge. Default 1 (every swap purges, as on an H2D).",
    )
    p_pack.add_argument("--filament-nozzles", default=None, help="Dual-nozzle printers: nozzle per filament slot, e.g. 'R,R,L,L' or '1:right,5:left'.")
    p_pack.add_argument("--ams-status", default=None, help="Saved `bambu_preflight.py status` JSON; syncs loaded spool colors and flush volumes on all printers, and pins each filament to its nozzle on dual-nozzle printers.")
    p_pack.add_argument("--mode", choices=("art", "functional", "hueforge"), default=None, help="Preset optimization mode (default art or manifest mode).")
    p_pack.add_argument(
        "--material",
        choices=MATERIAL_CLI_CHOICES,
        default=None,
        help="Filament material preset (updates temperatures/density/MVS/flow using per-key strides, warp auto-brim, and safety checks).",
    )
    p_pack.add_argument("--auto-arrange", action="store_true", help="Auto-arrange objects in XY avoiding prime tower and bed exclusion zones.")
    p_pack.add_argument("--min-gap-mm", type=float, default=DEFAULT_MIN_GAP_MM, help="Minimum XY clearance between auto-arranged objects (default 6.0mm).")
    p_pack.add_argument("--no-auto-brim", action="store_true", help="Disable automatic 5mm outer brim on warp_risk/stability findings.")
    p_pack.add_argument("--pause-z", action="append", type=float, default=[], help="Insert Bambu M400 U1 pause at Z height in mm (repeatable, for embedded magnets/nuts).")

    p_layout = sub.add_parser("auto-layout", help="Auto-arrange an existing .3mf in XY (preserving order, rotation, Z, paint, and pause metadata).")
    p_layout.add_argument("--input", required=True, help="Source .3mf path.")
    p_layout.add_argument("--output", required=True, help="Destination .3mf path (audited before atomic replace).")
    p_layout.add_argument("--printer", choices=printer_keys, default=None, help="Target printer override (default: read from .3mf).")
    p_layout.add_argument("--min-gap-mm", type=float, default=DEFAULT_MIN_GAP_MM, help="Minimum XY clearance in mm (default 6.0).")

    args = parser.parse_args(argv)
    try:
        if args.command == "remap-paint":
            mapping = parse_slot_remap(args.map)
            res = remap_3mf_paint_colors(Path(args.input), Path(args.output), mapping)
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "audit":
            res = audit_3mf(
                Path(args.input),
                allow_low_flush_blocks=args.allow_low_flush_blocks,
                min_gap_mm=args.min_gap_mm,
                printer=args.printer,
            )
            print(json.dumps(res, indent=2))
            return 0 if res["verdict"] == "PROCEED" else 2

        if args.command == "auto-layout":
            res = auto_layout_3mf(
                Path(args.input),
                Path(args.output),
                min_gap_mm=args.min_gap_mm,
                printer=args.printer,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "pack":
            res = pack_from_manifest(
                Path(args.manifest),
                Path(args.output),
                template_3mf=Path(args.template_3mf) if args.template_3mf else None,
                template_json=Path(args.template_json) if args.template_json else None,
                mode=args.mode,
                material=args.material,
                auto_brim=not args.no_auto_brim,
                pause_z=args.pause_z,
                printer=args.printer,
                filament_nozzles=args.filament_nozzles,
                ams_status=_load_ams_status(args.ams_status),
                hotends=args.hotends,
                nozzle=args.nozzle,
                auto_arrange=args.auto_arrange,
                min_gap_mm=args.min_gap_mm,
            )
            print(json.dumps(res, indent=2))
            return 0
    except AutoArrangeError as exc:
        payload: Dict[str, Any] = {"verdict": "BLOCKED", "error": str(exc)}
        if exc.oversized_objects:
            payload["oversized_objects"] = exc.oversized_objects
        if exc.multi_plate_split:
            payload["multi_plate_split"] = exc.multi_plate_split
        print(json.dumps(payload, indent=2))
        return 2
    except Exception as exc:
        print(json.dumps({"verdict": "BLOCKED", "error": str(exc)}, indent=2))
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
