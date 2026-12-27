#!/usr/bin/env python3
"""Printer profiles (build volume, nozzles, presets, templates) shared by the Panda Panda Panda scripts."""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, NamedTuple, Optional, Sequence, Tuple


DEFAULT_PRINTER_KEY = "p2s"
PRINTER_ENV_VAR = "PANDA_PRINTER"
NOZZLE_ENV_VAR = "PANDA_NOZZLE"
DEFAULT_NOZZLE_MM = "0.4"
# Extra block inside a bundled template holding per-preset setting deltas. Never written into a .3mf.
PRESET_OVERRIDES_KEY = "_panda_preset_overrides"
FILAMENT_MAP_MODE_AUTO = "Auto For Flush"
FILAMENT_MAP_MODE_MANUAL = "Manual"


class Nozzle(NamedTuple):
    """One physical nozzle of a printer."""

    extruder: int  # 1-based id Bambu Studio uses in filament_map / filament_maps
    label: str  # "main", "auxiliary", "left", or "right"
    device_id: int  # extruder id the printer reports in each AMS unit's `info` bits
    x_range: Tuple[float, float]  # bed X span this nozzle can reach, in mm
    max_z: float  # printable height for this nozzle, in mm
    hotend_slots: int = 1  # hotends this nozzle can swap between (Vortek rack on the H2C); 1 = fixed hotend
    unprintable_materials: Tuple[str, ...] = ()  # filament types Bambu Studio refuses on this nozzle


class PrinterProfile(NamedTuple):
    key: str
    name: str  # Bambu Studio printer_model
    model_ids: Tuple[str, ...]  # model codes the printer announces on the LAN
    presets: FrozenSet[str]  # official 0.4 mm nozzle process presets
    default_presets: Mapping[str, str]  # pack mode -> preset
    bed_mm: Tuple[float, float, float]  # full plate X, Y and tallest Z
    nozzles: Tuple[Nozzle, ...]
    template_name: str  # file under data/
    template_filaments: int  # filament count of the bundled template; pack grows it to the slots a plate uses
    default_center: Tuple[float, float]  # default XY for a packed object
    prime_tower_defaults: Tuple[float, float, float]  # x, y, width fallback for the audit
    nozzle_mm: str = DEFAULT_NOZZLE_MM  # nozzle diameter the presets and template are for
    max_ams: int = 4  # four-slot AMS / AMS 2 Pro units the printer accepts
    max_ams_ht: int = 4  # single-slot AMS HT units the printer accepts
    bed_exclude_zones: Tuple[Tuple[float, float, float, float], ...] = ()  # (x_min, y_min, x_max, y_max) mm keepout zones
    enclosed: bool = True  # enclosed chamber (False on open-frame bed-slingers / P1P)
    camera_protocol: str = "rtsps"  # "rtsps" (port 322 H.264) or "tcp6000" (TLS JPEG framing)
    max_nozzle_temp_c: int = 300
    max_bed_temp_c: int = 110
    max_chamber_temp_c: int = 0  # 0 when no active chamber heater is installed

    @property
    def max_ams_filaments(self) -> int:
        """AMS slots the printer can feed: four per AMS / AMS 2 Pro plus one per AMS HT (A1 4, P2S 20, H2D/H2C 24)."""
        return 4 * self.max_ams + self.max_ams_ht

    @property
    def external_spool_slots(self) -> int:
        """External spool holders the printer supports (one per nozzle: 1 on single-nozzle, 2 on dual-nozzle)."""
        return len(self.nozzles)

    @property
    def max_filaments(self) -> int:
        """Total filament slots the printer can feed, including AMS units and external spool holders (A1 5, P2S 21, H2D/H2C 26)."""
        return min(self.max_ams_filaments + self.external_spool_slots, MAX_PROJECT_FILAMENTS)

    @property
    def is_multi_nozzle(self) -> bool:
        return len(self.nozzles) > 1

    @property
    def label(self) -> str:
        """Name with the nozzle size when it is not the stock 0.4 mm."""
        return self.name if self.nozzle_mm == DEFAULT_NOZZLE_MM else f"{self.name} ({self.nozzle_mm} mm nozzle)"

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
_H2C_PRESETS = frozenset(
    {
        "0.08mm High Quality @BBL H2C",
        "0.12mm High Quality @BBL H2C",
        "0.16mm High Quality @BBL H2C",
        "0.16mm Standard @BBL H2C",
        "0.20mm High Quality @BBL H2C",
        "0.20mm Standard @BBL H2C",
        "0.24mm Standard @BBL H2C",
    }
)

_X1C_PRESETS = frozenset(
    {
        "0.08mm Extra Fine @BBL X1C",
        "0.08mm High Quality @BBL X1C",
        "0.12mm Fine @BBL X1C",
        "0.12mm High Quality @BBL X1C",
        "0.16mm High Quality @BBL X1C",
        "0.16mm Optimal @BBL X1C",
        "0.20mm Standard @BBL X1C",
        "0.20mm Strength @BBL X1C",
        "0.24mm Draft @BBL X1C",
        "0.28mm Extra Draft @BBL X1C",
    }
)
_P1P_PRESETS = frozenset(
    {
        "0.08mm Extra Fine @BBL P1P",
        "0.08mm High Quality @BBL P1P",
        "0.12mm Fine @BBL P1P",
        "0.12mm High Quality @BBL P1P",
        "0.16mm High Quality @BBL P1P",
        "0.16mm Optimal @BBL P1P",
        "0.20mm Standard @BBL P1P",
        "0.20mm Strength @BBL P1P",
        "0.24mm Draft @BBL P1P",
        "0.28mm Extra Draft @BBL P1P",
    }
)
_A1M_PRESETS = frozenset(
    {
        "0.08mm Extra Fine @BBL A1M",
        "0.08mm High Quality @BBL A1M",
        "0.12mm Fine @BBL A1M",
        "0.12mm High Quality @BBL A1M",
        "0.16mm High Quality @BBL A1M",
        "0.16mm Optimal @BBL A1M",
        "0.20mm Standard @BBL A1M",
        "0.20mm Strength @BBL A1M",
        "0.24mm Draft @BBL A1M",
        "0.28mm Extra Draft @BBL A1M",
    }
)
_H2S_PRESETS = frozenset(
    {
        "0.08mm High Quality @BBL H2S",
        "0.12mm High Quality @BBL H2S",
        "0.16mm High Quality @BBL H2S",
        "0.16mm Standard @BBL H2S",
        "0.20mm High Quality @BBL H2S",
        "0.20mm Standard @BBL H2S",
        "0.24mm Standard @BBL H2S",
    }
)
_H2DP_PRESETS = frozenset(
    {
        "0.08mm Extra Fine @BBL H2DP",
        "0.12mm Fine @BBL H2DP",
        "0.16mm Balanced Quality @BBL H2DP",
        "0.16mm Standard @BBL H2DP",
        "0.20mm Balanced Strength @BBL H2DP",
        "0.20mm Standard @BBL H2DP",
        "0.24mm Standard @BBL H2DP",
    }
)
_X2D_PRESETS = frozenset(
    {
        "0.08mm High Quality @BBL X2D",
        "0.12mm High Quality @BBL X2D",
        "0.16mm High Quality @BBL X2D",
        "0.16mm Standard @BBL X2D",
        "0.20mm High Quality @BBL X2D",
        "0.20mm Standard @BBL X2D",
        "0.24mm Standard @BBL X2D",
    }
)

# Front-left filament cutter exclusion corner shared by X1/P1 series (bed_exclude_area in Bambu Studio).
_X1_P1_CUTTER_EXCLUDE: Tuple[Tuple[float, float, float, float], ...] = ((0.0, 0.0, 18.0, 28.0),)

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
        template_filaments=4,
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
        template_filaments=4,
        max_ams=1,  # one AMS lite; the A1 takes no AMS 2 Pro or AMS HT
        max_ams_ht=0,
        default_center=(128.0, 128.0),
        prime_tower_defaults=(15.0, 206.362, 35.0),
        enclosed=False,
        camera_protocol="tcp6000",
        max_bed_temp_c=80,
    ),
    # Compact bed-slinger (180 mm cube) with an AMS lite (4 slots + 1 external).
    "a1_mini": PrinterProfile(
        key="a1_mini",
        name="Bambu Lab A1 mini",
        model_ids=("N1",),
        presets=_A1M_PRESETS,
        default_presets={
            "hueforge": "0.08mm High Quality @BBL A1M",
            "art": "0.24mm Draft @BBL A1M",
            "functional": "0.24mm Draft @BBL A1M",
        },
        bed_mm=(180.0, 180.0, 180.0),
        nozzles=(Nozzle(extruder=1, label="main", device_id=0, x_range=(0.0, 180.0), max_z=180.0),),
        template_name="bambu_a1_mini_project_settings_template.json",
        template_filaments=4,
        max_ams=1,
        max_ams_ht=0,
        default_center=(90.0, 90.0),
        prime_tower_defaults=(15.0, 130.0, 35.0),
        enclosed=False,
        camera_protocol="tcp6000",
        max_bed_temp_c=80,
    ),
    # Classic CoreXY workhorses with 256 x 256 x 250 mm build volume and front-left filament cutter exclusion corner.
    "x1c": PrinterProfile(
        key="x1c",
        name="Bambu Lab X1 Carbon",
        model_ids=("BL-P001",),
        presets=_X1C_PRESETS,
        default_presets={
            "hueforge": "0.08mm High Quality @BBL X1C",
            "art": "0.24mm Draft @BBL X1C",
            "functional": "0.24mm Draft @BBL X1C",
        },
        bed_mm=(256.0, 256.0, 250.0),
        nozzles=(Nozzle(extruder=1, label="main", device_id=0, x_range=(0.0, 256.0), max_z=250.0),),
        template_name="bambu_x1c_project_settings_template.json",
        template_filaments=4,
        default_center=(128.0, 128.0),
        prime_tower_defaults=(164.864, 206.362, 35.0),
        bed_exclude_zones=_X1_P1_CUTTER_EXCLUDE,
    ),
    "x1e": PrinterProfile(
        key="x1e",
        name="Bambu Lab X1E",
        model_ids=("C13",),
        presets=_X1C_PRESETS,
        default_presets={
            "hueforge": "0.08mm High Quality @BBL X1C",
            "art": "0.24mm Draft @BBL X1C",
            "functional": "0.24mm Draft @BBL X1C",
        },
        bed_mm=(256.0, 256.0, 250.0),
        nozzles=(Nozzle(extruder=1, label="main", device_id=0, x_range=(0.0, 256.0), max_z=250.0),),
        template_name="bambu_x1e_project_settings_template.json",
        template_filaments=4,
        default_center=(128.0, 128.0),
        prime_tower_defaults=(164.864, 206.362, 35.0),
        bed_exclude_zones=_X1_P1_CUTTER_EXCLUDE,
        max_nozzle_temp_c=320,
        max_chamber_temp_c=60,
    ),
    "p1s": PrinterProfile(
        key="p1s",
        name="Bambu Lab P1S",
        model_ids=("C12",),
        presets=_X1C_PRESETS,
        default_presets={
            "hueforge": "0.08mm High Quality @BBL X1C",
            "art": "0.24mm Draft @BBL X1C",
            "functional": "0.24mm Draft @BBL X1C",
        },
        bed_mm=(256.0, 256.0, 250.0),
        nozzles=(Nozzle(extruder=1, label="main", device_id=0, x_range=(0.0, 256.0), max_z=250.0),),
        template_name="bambu_p1s_project_settings_template.json",
        template_filaments=4,
        default_center=(128.0, 128.0),
        prime_tower_defaults=(164.864, 206.362, 35.0),
        bed_exclude_zones=_X1_P1_CUTTER_EXCLUDE,
        camera_protocol="tcp6000",
        max_bed_temp_c=100,
    ),
    "p1p": PrinterProfile(
        key="p1p",
        name="Bambu Lab P1P",
        model_ids=("C11",),
        presets=_P1P_PRESETS,
        default_presets={
            "hueforge": "0.08mm High Quality @BBL P1P",
            "art": "0.24mm Draft @BBL P1P",
            "functional": "0.24mm Draft @BBL P1P",
        },
        bed_mm=(256.0, 256.0, 250.0),
        nozzles=(Nozzle(extruder=1, label="main", device_id=0, x_range=(0.0, 256.0), max_z=250.0),),
        template_name="bambu_p1p_project_settings_template.json",
        template_filaments=4,
        default_center=(128.0, 128.0),
        prime_tower_defaults=(164.864, 206.362, 35.0),
        bed_exclude_zones=_X1_P1_CUTTER_EXCLUDE,
        enclosed=False,
        camera_protocol="tcp6000",
        max_bed_temp_c=100,
    ),
    # Large-format single-nozzle H-series (340 x 320 x 340 mm, 350 C hotend, 65 C chamber).
    "h2s": PrinterProfile(
        key="h2s",
        name="Bambu Lab H2S",
        model_ids=("O1S",),
        presets=_H2S_PRESETS,
        default_presets={
            "hueforge": "0.08mm High Quality @BBL H2S",
            "art": "0.24mm Standard @BBL H2S",
            "functional": "0.24mm Standard @BBL H2S",
        },
        bed_mm=(340.0, 320.0, 340.0),
        nozzles=(Nozzle(extruder=1, label="main", device_id=0, x_range=(0.0, 340.0), max_z=340.0),),
        template_name="bambu_h2s_project_settings_template.json",
        template_filaments=4,
        default_center=(170.0, 160.0),
        prime_tower_defaults=(218.96, 249.128, 35.0),
        max_nozzle_temp_c=350,
        max_bed_temp_c=120,
        max_chamber_temp_c=65,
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
        template_filaments=8,
        max_ams_ht=8,
        default_center=(105.0, 160.0),
        prime_tower_defaults=(225.4, 249.128, 60.0),
        max_nozzle_temp_c=350,
        max_bed_temp_c=120,
        max_chamber_temp_c=65,
    ),
    "h2d_pro": PrinterProfile(
        key="h2d_pro",
        name="Bambu Lab H2D Pro",
        model_ids=("O1E",),
        presets=_H2DP_PRESETS,
        default_presets={
            "hueforge": "0.08mm Extra Fine @BBL H2DP",
            "art": "0.24mm Standard @BBL H2DP",
            "functional": "0.24mm Standard @BBL H2DP",
        },
        bed_mm=(350.0, 320.0, 325.0),
        nozzles=(
            Nozzle(extruder=1, label="left", device_id=1, x_range=(0.0, 325.0), max_z=320.0),
            Nozzle(extruder=2, label="right", device_id=0, x_range=(25.0, 350.0), max_z=325.0),
        ),
        template_name="bambu_h2d_pro_project_settings_template.json",
        template_filaments=8,
        max_ams_ht=8,
        default_center=(105.0, 160.0),
        prime_tower_defaults=(225.4, 249.128, 60.0),
        max_nozzle_temp_c=350,
        max_bed_temp_c=120,
        max_chamber_temp_c=65,
    ),
    # H2D chassis with the Vortek hotend changer on the right nozzle (up to 6 induction hotends in a rack). The
    # rack costs 20 mm of plate, so the right nozzle reaches X 25-330. The left nozzle is a fixed hotend as on
    # the H2D. Values from Bambu Studio's "Bambu Lab H2C 0.4 nozzle" machine preset (extruder_printable_area,
    # extruder_printable_height, extruder_max_nozzle_count, unprintable_filament_types).
    "h2c": PrinterProfile(
        key="h2c",
        name="Bambu Lab H2C",
        model_ids=("O1C2",),
        presets=_H2C_PRESETS,
        default_presets={
            "hueforge": "0.08mm High Quality @BBL H2C",
            "art": "0.24mm Standard @BBL H2C",
            "functional": "0.24mm Standard @BBL H2C",
        },
        bed_mm=(330.0, 320.0, 325.0),
        nozzles=(
            Nozzle(
                extruder=1, label="left", device_id=1, x_range=(0.0, 325.0), max_z=320.0,
                unprintable_materials=("TPU",),
            ),
            Nozzle(
                extruder=2, label="right", device_id=0, x_range=(25.0, 330.0), max_z=325.0,
                hotend_slots=6, unprintable_materials=("PPS-CF", "PPA-CF"),
            ),
        ),
        template_name="bambu_h2c_project_settings_template.json",
        template_filaments=8,
        max_ams_ht=8,
        default_center=(99.0, 160.0),
        prime_tower_defaults=(212.52, 249.128, 60.0),
        max_nozzle_temp_c=350,
        max_bed_temp_c=120,
        max_chamber_temp_c=65,
    ),
    # Dual nozzle: the main (Direct Drive) nozzle covers the full 256 mm width up to 260 mm tall (Bambu's
    # published spec; Studio's preset lists 261 mm), while the auxiliary (Bowden) nozzle reaches X 20.5-256 mm
    # and tops out at 256 mm (extruder_printable_area / extruder_printable_height in Bambu Studio).
    "x2d": PrinterProfile(
        key="x2d",
        name="Bambu Lab X2D",
        model_ids=("N6",),
        presets=_X2D_PRESETS,
        default_presets={
            "hueforge": "0.08mm High Quality @BBL X2D",
            "art": "0.24mm Standard @BBL X2D",
            "functional": "0.24mm Standard @BBL X2D",
        },
        bed_mm=(256.0, 256.0, 260.0),
        nozzles=(
            Nozzle(extruder=1, label="main", device_id=1, x_range=(0.0, 256.0), max_z=260.0),
            Nozzle(extruder=2, label="auxiliary", device_id=0, x_range=(20.5, 256.0), max_z=256.0),
        ),
        template_name="bambu_x2d_project_settings_template.json",
        template_filaments=8,
        max_ams_ht=8,
        default_center=(76.8, 128.0),
        prime_tower_defaults=(164.864, 183.0, 60.0),
        max_nozzle_temp_c=300,
        max_bed_temp_c=120,
        max_chamber_temp_c=65,
    ),
}

class NozzleVariant(NamedTuple):
    """Presets and template for a non-0.4 mm nozzle. A None default means that pack mode cannot run on it."""

    presets: FrozenSet[str]
    default_presets: Mapping[str, Optional[str]]
    template_name: str


# Official process presets for non-0.4 mm nozzle sizes (Bambu Studio names them "... 0.6 nozzle").
# HueForge needs 0.08 mm layers, below the 0.6 mm (0.12) and 0.8 mm (0.16) nozzles' minimum layer height.
NOZZLE_VARIANTS: Dict[str, Dict[str, NozzleVariant]] = {
    "h2c": {
        "0.2": NozzleVariant(
            presets=frozenset(
                {
                    "0.08mm High Quality @BBL H2C 0.2 nozzle",
                    "0.10mm Standard @BBL H2C 0.2 nozzle",
                    "0.12mm Balanced Quality @BBL H2C 0.2 nozzle",
                }
            ),
            default_presets={
                "hueforge": "0.08mm High Quality @BBL H2C 0.2 nozzle",
                "art": "0.10mm Standard @BBL H2C 0.2 nozzle",
                "functional": "0.12mm Balanced Quality @BBL H2C 0.2 nozzle",
            },
            template_name="bambu_h2c_0.2_project_settings_template.json",
        ),
        "0.6": NozzleVariant(
            presets=frozenset(
                {
                    "0.18mm Balanced Quality @BBL H2C 0.6 nozzle",
                    "0.24mm Balanced Quality @BBL H2C 0.6 nozzle",
                    "0.24mm Balanced Strength @BBL H2C 0.6 nozzle",
                    "0.30mm Standard @BBL H2C 0.6 nozzle",
                }
            ),
            default_presets={
                "hueforge": None,
                "art": "0.24mm Balanced Quality @BBL H2C 0.6 nozzle",
                "functional": "0.30mm Standard @BBL H2C 0.6 nozzle",
            },
            template_name="bambu_h2c_0.6_project_settings_template.json",
        ),
        "0.8": NozzleVariant(
            presets=frozenset(
                {
                    "0.24mm Balanced Quality @BBL H2C 0.8 nozzle",
                    "0.32mm Balanced Quality @BBL H2C 0.8 nozzle",
                    "0.32mm Balanced Strength @BBL H2C 0.8 nozzle",
                    "0.40mm Standard @BBL H2C 0.8 nozzle",
                }
            ),
            default_presets={
                "hueforge": None,
                "art": "0.32mm Balanced Quality @BBL H2C 0.8 nozzle",
                "functional": "0.40mm Standard @BBL H2C 0.8 nozzle",
            },
            template_name="bambu_h2c_0.8_project_settings_template.json",
        ),
    },
    "x2d": {
        "0.2": NozzleVariant(
            presets=frozenset(
                {
                    "0.08mm High Quality @BBL X2D 0.2 nozzle",
                    "0.10mm Standard @BBL X2D 0.2 nozzle",
                    "0.12mm Balanced Quality @BBL X2D 0.2 nozzle",
                }
            ),
            default_presets={
                "hueforge": "0.08mm High Quality @BBL X2D 0.2 nozzle",
                "art": "0.10mm Standard @BBL X2D 0.2 nozzle",
                "functional": "0.12mm Balanced Quality @BBL X2D 0.2 nozzle",
            },
            template_name="bambu_x2d_0.2_project_settings_template.json",
        ),
        "0.6": NozzleVariant(
            presets=frozenset(
                {
                    "0.18mm Balanced Quality @BBL X2D 0.6 nozzle",
                    "0.24mm Balanced Quality @BBL X2D 0.6 nozzle",
                    "0.30mm Standard @BBL X2D 0.6 nozzle",
                }
            ),
            default_presets={
                "hueforge": None,
                "art": "0.24mm Balanced Quality @BBL X2D 0.6 nozzle",
                "functional": "0.30mm Standard @BBL X2D 0.6 nozzle",
            },
            template_name="bambu_x2d_0.6_project_settings_template.json",
        ),
        "0.8": NozzleVariant(
            presets=frozenset(
                {
                    "0.24mm Balanced Quality @BBL X2D 0.8 nozzle",
                    "0.32mm Balanced Quality @BBL X2D 0.8 nozzle",
                    "0.40mm Standard @BBL X2D 0.8 nozzle",
                }
            ),
            default_presets={
                "hueforge": None,
                "art": "0.32mm Balanced Quality @BBL X2D 0.8 nozzle",
                "functional": "0.40mm Standard @BBL X2D 0.8 nozzle",
            },
            template_name="bambu_x2d_0.8_project_settings_template.json",
        ),
    },
}

_ALIASES = {profile.name.lower(): key for key, profile in PRINTERS.items()}
_ALIASES.update({model.lower(): key for key, profile in PRINTERS.items() for model in profile.model_ids})
_ALIASES.update(
    {
        "x1 carbon": "x1c",
        "x1-carbon": "x1c",
        "a1mini": "a1_mini",
        "a1-mini": "a1_mini",
        "a1 mini": "a1_mini",
        "a1m": "a1_mini",
        "h2dpro": "h2d_pro",
        "h2d-pro": "h2d_pro",
        "h2d pro": "h2d_pro",
        "h2dp": "h2d_pro",
    }
)

# Anchored "<machine> <diameter> nozzle" suffix used by Bambu Studio printer_settings_id strings.
_NOZZLE_SUFFIX_RE = re.compile(r"^(.+?)\s+\d+(?:\.\d+)?\s+nozzle$")

# Bambu Studio caps a project at 32 physical filaments (MAX_PHYSICAL_FILAMENT_COUNT in libslic3r/Model.hpp).
MAX_PROJECT_FILAMENTS = 32


def paint_code(slot: int) -> str:
    """Bambu Studio's paint_color code for a whole triangle painted with this filament (TriangleSelector::serialize).

    Slots 1-2 fit the 2-bit state ("4", "8"). From slot 3 the state is a "C" nibble followed by (slot - 3) in nibbles,
    a run of "F" for every 15: slot 3 -> "0C", 16 -> "DC", 17 -> "EC", 18 -> "0FC". The string is written last nibble first.
    """
    if slot < 1:
        raise ValueError(f"Filament slot {slot} is below 1")
    if slot < 3:
        return "4" if slot == 1 else "8"
    rest = slot - 3
    return f"{rest % 15:X}" + "F" * (rest // 15) + "C"


SLOT_TO_PAINT_CODE: Dict[int, str] = {slot: paint_code(slot) for slot in range(1, MAX_PROJECT_FILAMENTS + 1)}


def normalize_nozzle(value: Any) -> str:
    """'0.6', 0.6, '0.60', '0.6mm' -> '0.6'. Rejects non-finite, non-positive, and boolean values without lossy rounding."""
    if isinstance(value, bool):
        raise ValueError(f"Nozzle diameter {value!r} is not a number like 0.4")
    text = str(value).strip().lower().removesuffix("mm").strip()
    if not text:
        raise ValueError(f"Nozzle diameter {value!r} is not a number like 0.4")
    try:
        dec = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"Nozzle diameter {value!r} is not a number like 0.4") from None
    if not dec.is_finite() or dec <= 0:
        raise ValueError(f"Nozzle diameter {value!r} must be a positive finite number like 0.4")
    norm = format(dec.normalize(), "f")
    if "." not in norm:
        norm += ".0"
    return norm


def nozzle_sizes(printer: PrinterProfile) -> List[str]:
    """Nozzle diameters with bundled presets and a template for this printer."""
    return sorted({DEFAULT_NOZZLE_MM, *NOZZLE_VARIANTS.get(printer.key, {})}, key=float)


def with_nozzle(printer: PrinterProfile, nozzle: Any) -> PrinterProfile:
    """This printer's profile for another nozzle diameter (its presets, pack defaults and template)."""
    size = normalize_nozzle(nozzle)
    base = PRINTERS[printer.key]
    if size == DEFAULT_NOZZLE_MM:
        return base
    variant = NOZZLE_VARIANTS.get(printer.key, {}).get(size)
    if variant is None:
        raise ValueError(f"No {size} mm nozzle profile for {base.name}; bundled sizes: {', '.join(nozzle_sizes(base))} mm")
    return base._replace(
        nozzle_mm=size,
        presets=variant.presets,
        default_presets=variant.default_presets,
        template_name=variant.template_name,
    )


def get_printer(name: str, nozzle: Any = None) -> PrinterProfile:
    """Look up a printer profile by key ('h2d', 'h2c'), Bambu Studio model name, or LAN model code ('O1D', 'O1C2')."""
    text = str(name or "").strip().lower()
    key = text if text in PRINTERS else _ALIASES.get(text)
    if key is None:
        raise ValueError(f"Unsupported printer {name!r}; expected one of {sorted(PRINTERS)}")
    return with_nozzle(PRINTERS[key], nozzle) if nozzle not in (None, "") else PRINTERS[key]


def resolve_printer(
    explicit: Optional[str] = None, fallback: Optional[str] = None, nozzle: Any = None
) -> PrinterProfile:
    """Pick the printer from an explicit flag, then a manifest value, then $PANDA_PRINTER, then P2S.

    The nozzle comes from `nozzle` (flag or manifest), then $PANDA_NOZZLE, then 0.4 mm.
    """
    profile = PRINTERS[DEFAULT_PRINTER_KEY]
    for candidate in (explicit, fallback, os.environ.get(PRINTER_ENV_VAR)):
        if candidate and str(candidate).strip():
            profile = get_printer(str(candidate))
            break
    for size in (nozzle, os.environ.get(NOZZLE_ENV_VAR)):
        if size not in (None, "") and str(size).strip():
            return with_nozzle(profile, size)
    return profile


def all_presets() -> FrozenSet[str]:
    """Every official preset of every supported printer and nozzle size."""
    names = set()
    for profile in PRINTERS.values():
        names |= profile.presets
    for variants in NOZZLE_VARIANTS.values():
        for variant in variants.values():
            names |= variant.presets
    return frozenset(names)


def translate_preset(preset: str, printer: PrinterProfile) -> Optional[str]:
    """Map another supported printer's process preset onto this printer (same layer height), or None."""
    if preset in printer.presets:
        return preset
    if preset not in all_presets():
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
    match = _NOZZLE_SUFFIX_RE.match(text)
    if match:
        base = match.group(1).strip()
        if base in PRINTERS:
            return PRINTERS[base]
        if base in _ALIASES:
            return PRINTERS[_ALIASES[base]]
    return None


def _raw_diameter_values(raw: Any) -> List[Any]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return list(raw)
    return [raw]


def validate_project_nozzles(proj: Mapping[str, Any]) -> Optional[str]:
    """Validate and return the single nozzle diameter a project declares, or None if undeclared.

    Checks every element of `nozzle_diameter` and `extruder_nozzle_diameter` so malformed or mixed
    nozzle sizes (e.g. ['0.4', '0.8']) are rejected rather than silently reading only index 0.
    """
    found: List[str] = []
    for key in ("nozzle_diameter", "extruder_nozzle_diameter"):
        raw = proj.get(key)
        if raw is None or raw == "" or raw == []:
            continue
        for item in _raw_diameter_values(raw):
            if item in (None, ""):
                raise ValueError(f"{key} contains an empty nozzle diameter entry: {raw!r}")
            found.append(normalize_nozzle(item))
    if found:
        unique = sorted(set(found), key=float)
        if len(unique) > 1:
            raise ValueError(
                f"Mixed nozzle diameters {unique} are not supported in one plate; all nozzles and hotends must use one size."
            )
        return unique[0]
    match = re.search(r"(\d+(?:\.\d+)?) nozzle", str(proj.get("printer_settings_id") or ""))
    if match:
        return normalize_nozzle(match.group(1))
    return None


def project_nozzle(proj: Mapping[str, Any]) -> Optional[str]:
    """Nozzle diameter a project_settings.config was built for ('0.6'), or None when undeclared or invalid."""
    try:
        return validate_project_nozzles(proj)
    except ValueError:
        return None


def printer_from_project(proj: Mapping[str, Any]) -> Optional[PrinterProfile]:
    """Identify the printer (and nozzle size, when bundled) a project_settings.config was built for."""
    base = printer_from_model(proj.get("printer_model")) or printer_from_model(proj.get("printer_settings_id"))
    size = project_nozzle(proj)
    if base is None or size is None:
        return base
    try:
        return with_nozzle(base, size)
    except ValueError:
        return base  # an unbundled nozzle size: callers compare project_nozzle() with profile.nozzle_mm


def template_path(printer: PrinterProfile) -> Path:
    return Path(__file__).resolve().parent.parent / "data" / printer.template_name


def nozzle_for(printer: PrinterProfile, ref: Any) -> Nozzle:
    """Resolve a nozzle from its label ('left', 'R', 'main', 'aux'), or its Bambu Studio extruder id (1, '2')."""
    text = str(ref).strip().lower()
    for nozzle in printer.nozzles:
        aliases = (nozzle.label, nozzle.label[:1], str(nozzle.extruder))
        if nozzle.label == "auxiliary":
            aliases += ("aux",)
        if text in aliases:
            return nozzle
    choices = ", ".join(f"{n.label} ({n.extruder})" for n in printer.nozzles)
    raise ValueError(f"Unknown nozzle {ref!r} for {printer.name}; expected one of: {choices}")


def extruder_nozzle_slots(max_counts: Sequence[Any]) -> List[str]:
    """First global slot id of each extruder: Bambu Studio numbers hotend slots across extruders (H2C: 0 | 1-6)."""
    starts, base = [], 0
    for count in max_counts:
        starts.append(str(base))
        base += max(1, int(count or 1))
    return starts


def unprintable_on(nozzle: Nozzle, material: Any) -> bool:
    """True when Bambu Studio refuses this filament type on this nozzle ('TPU' also covers 'TPU-AMS' and 'TPU for AMS')."""
    text = str(material or "").strip().upper()
    return bool(text) and any(
        text == m or text.startswith(m + "-") or text.startswith(m + " ")
        for m in nozzle.unprintable_materials
    )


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
        "nozzle_mm": printer.nozzle_mm,
        "nozzle_sizes_mm": nozzle_sizes(printer),
        "model_ids": list(printer.model_ids),
        "bed_mm": list(printer.bed_mm),
        "nozzles": [
            {
                "extruder": n.extruder,
                "label": n.label,
                "x_range_mm": list(n.x_range),
                "max_z_mm": n.max_z,
                "hotend_slots": n.hotend_slots,
                "unprintable_materials": list(n.unprintable_materials),
            }
            for n in printer.nozzles
        ],
        "all_nozzle_reach_mm": reach(printer),
        "presets": sorted(printer.presets),
        "default_presets": dict(printer.default_presets),
        "max_filaments": printer.max_filaments,
        "max_ams_filaments": printer.max_ams_filaments,
        "external_spool_slots": printer.external_spool_slots,
        "max_ams_units": {"ams_2_pro": printer.max_ams, "ams_ht": printer.max_ams_ht},
        "template_filaments": printer.template_filaments,
        "default_center": list(printer.default_center),
        "bed_exclude_zones": [list(z) for z in printer.bed_exclude_zones],
        "enclosed": printer.enclosed,
        "camera_protocol": printer.camera_protocol,
        "max_temps_c": {
            "nozzle": printer.max_nozzle_temp_c,
            "bed": printer.max_bed_temp_c,
            "chamber": printer.max_chamber_temp_c,
        },
        "template": str(template_path(printer)),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Show the printer profiles the Panda Panda Panda scripts support.")
    parser.add_argument("--printer", default=None, help=f"Printer key (default: all). One of {sorted(PRINTERS)}.")
    parser.add_argument("--nozzle", default=None, help="Nozzle diameter in mm (default 0.4). Needs --printer.")
    args = parser.parse_args(argv)
    try:
        if args.nozzle and not args.printer:
            raise ValueError("--nozzle needs --printer")
        profiles = [get_printer(args.printer, args.nozzle)] if args.printer else [PRINTERS[k] for k in sorted(PRINTERS)]
    except ValueError as exc:
        print(json.dumps({"verdict": "BLOCKED", "error": str(exc)}, indent=2))
        return 2
    print(json.dumps({"default": resolve_printer().key, "printers": [describe(p) for p in profiles]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
