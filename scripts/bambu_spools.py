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
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bambu_preflight  # noqa: E402
import bambu_printers  # noqa: E402


VALID_STATUSES = ("on_hand", "ordered", "empty")
HEX_RE = re.compile(r"^#[0-9A-F]{6}$")
SLOT_LABEL_RE = re.compile(r"^(?:[A-Z][1-9]\d*|HT-[A-Z]|EXT(?:-[LR])?)$")
DEFAULT_SPOOL_WEIGHT_G = 1000.0
DEFAULT_LOW_GRAMS = 200.0
DEFAULT_CRITICAL_GRAMS = 100.0
WORKHORSE_COLOR_FAMILIES = frozenset({"white", "black", "blue"})
WORKHORSE_REORDER_GRAMS = 250.0
ACCENT_REORDER_GRAMS = 150.0
BULK_TOPUP_MAX_GRAMS = 350.0
BULK_BUNDLE_TARGET_ROLLS = 4
CORE_WORKHORSE_CATALOG_IDS = ("bambu_10101", "bambu_10100", "bambu_10601")
SUSPECT_LOW_DROPOUT_THRESHOLD = 2
ACTIVE_TRAY_STATES = {10, 11, 26, 27}
AMS_HT_FIRST_ID = 128
AMS_TYPE_NAMES = {1: "ams", 2: "ams_lite", 3: "ams_2_pro", 4: "ams_ht"}
AMS_HT_TYPE = 4
AMS_HT_EXIST_BIT_BASE = 16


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
    # PLA Glow (verified against Bambu Studio filaments_color_codes.json)
    "bambu_15200": {
        "id": "bambu_15200",
        "code": "15200",
        "brand": "Bambu Lab",
        "material": "PLA Glow",
        "name": "Glow Pink",
        "hex": "#F17B8F",
        "color_family": "pink",
        "tags": ["glow", "pink", "luminous", "abrasive"],
        "traits": ["glow", "abrasive"],
    },
    "bambu_15300": {
        "id": "bambu_15300",
        "code": "15300",
        "brand": "Bambu Lab",
        "material": "PLA Glow",
        "name": "Glow Orange",
        "hex": "#FF9D5B",
        "color_family": "orange",
        "tags": ["glow", "orange", "luminous", "abrasive"],
        "traits": ["glow", "abrasive"],
    },
    "bambu_15400": {
        "id": "bambu_15400",
        "code": "15400",
        "brand": "Bambu Lab",
        "material": "PLA Glow",
        "name": "Glow Yellow",
        "hex": "#F8FF80",
        "color_family": "yellow",
        "tags": ["glow", "yellow", "luminous", "abrasive"],
        "traits": ["glow", "abrasive"],
    },
    "bambu_15500": {
        "id": "bambu_15500",
        "code": "15500",
        "brand": "Bambu Lab",
        "material": "PLA Glow",
        "name": "Glow Green",
        "hex": "#A1FFAC",
        "color_family": "green",
        "tags": ["glow", "green", "luminous", "abrasive"],
        "traits": ["glow", "abrasive"],
    },
    "bambu_15600": {
        "id": "bambu_15600",
        "code": "15600",
        "brand": "Bambu Lab",
        "material": "PLA Glow",
        "name": "Glow Blue",
        "hex": "#7AC0E9",
        "color_family": "blue",
        "tags": ["glow", "blue", "luminous", "abrasive"],
        "traits": ["glow", "abrasive"],
    },
    # PLA Translucent (verified against Bambu Studio filaments_color_codes.json)
    "bambu_13210": {
        "id": "bambu_13210",
        "code": "13210",
        "brand": "Bambu Lab",
        "material": "PLA Translucent",
        "name": "Translucent Red",
        "hex": "#B50011",
        "color_family": "red",
        "tags": ["translucent", "red", "lamp", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_13211": {
        "id": "bambu_13211",
        "code": "13211",
        "brand": "Bambu Lab",
        "material": "PLA Translucent",
        "name": "Cherry Pink",
        "hex": "#F5B6CD",
        "color_family": "pink",
        "tags": ["translucent", "cherry", "pink", "lamp", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_13301": {
        "id": "bambu_13301",
        "code": "13301",
        "brand": "Bambu Lab",
        "material": "PLA Translucent",
        "name": "Translucent Orange",
        "hex": "#F74E02",
        "color_family": "orange",
        "tags": ["translucent", "orange", "lamp", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_13410": {
        "id": "bambu_13410",
        "code": "13410",
        "brand": "Bambu Lab",
        "material": "PLA Translucent",
        "name": "Mellow Yellow",
        "hex": "#F5DBAB",
        "color_family": "yellow",
        "tags": ["translucent", "mellow", "yellow", "lamp", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_13510": {
        "id": "bambu_13510",
        "code": "13510",
        "brand": "Bambu Lab",
        "material": "PLA Translucent",
        "name": "Light Jade",
        "hex": "#96D8AF",
        "color_family": "green",
        "tags": ["translucent", "jade", "green", "lamp", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_13610": {
        "id": "bambu_13610",
        "code": "13610",
        "brand": "Bambu Lab",
        "material": "PLA Translucent",
        "name": "Ice Blue",
        "hex": "#B8CDE9",
        "color_family": "blue",
        "tags": ["translucent", "ice", "blue", "lamp", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_13611": {
        "id": "bambu_13611",
        "code": "13611",
        "brand": "Bambu Lab",
        "material": "PLA Translucent",
        "name": "Translucent Blue",
        "hex": "#0047BB",
        "color_family": "blue",
        "tags": ["translucent", "blue", "lamp", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_13612": {
        "id": "bambu_13612",
        "code": "13612",
        "brand": "Bambu Lab",
        "material": "PLA Translucent",
        "name": "Translucent Teal",
        "hex": "#009FA1",
        "color_family": "teal",
        "tags": ["translucent", "teal", "cyan", "lamp", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_13710": {
        "id": "bambu_13710",
        "code": "13710",
        "brand": "Bambu Lab",
        "material": "PLA Translucent",
        "name": "Translucent Purple",
        "hex": "#8344B0",
        "color_family": "purple",
        "tags": ["translucent", "purple", "lamp", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_13711": {
        "id": "bambu_13711",
        "code": "13711",
        "brand": "Bambu Lab",
        "material": "PLA Translucent",
        "name": "Lavender",
        "hex": "#B8ACD6",
        "color_family": "purple",
        "tags": ["translucent", "lavender", "purple", "lamp", "diffuser"],
        "traits": ["translucent"],
    },
    # PLA Silk (verified against Bambu Studio filaments_color_codes.json)
    "bambu_13104": {
        "id": "bambu_13104",
        "code": "13104",
        "brand": "Bambu Lab",
        "material": "PLA Silk",
        "name": "Silk Silver",
        "hex": "#EAECEB",
        "color_family": "gray",
        "tags": ["silk", "silver", "metallic", "shiny"],
        "traits": ["silk"],
    },
    "bambu_13105": {
        "id": "bambu_13105",
        "code": "13105",
        "brand": "Bambu Lab",
        "material": "PLA Silk",
        "name": "Silk White",
        "hex": "#FFFFFF",
        "color_family": "white",
        "tags": ["silk", "white", "shiny"],
        "traits": ["silk"],
    },
    "bambu_13202": {
        "id": "bambu_13202",
        "code": "13202",
        "brand": "Bambu Lab",
        "material": "PLA Silk",
        "name": "Silk Pink",
        "hex": "#EEB1C1",
        "color_family": "pink",
        "tags": ["silk", "pink", "shiny"],
        "traits": ["silk"],
    },
    "bambu_13300": {
        "id": "bambu_13300",
        "code": "13300",
        "brand": "Bambu Lab",
        "material": "PLA Silk",
        "name": "Silk Copper",
        "hex": "#5E4B3C",
        "color_family": "brown",
        "tags": ["silk", "copper", "metallic", "shiny"],
        "traits": ["silk"],
    },
    "bambu_13401": {
        "id": "bambu_13401",
        "code": "13401",
        "brand": "Bambu Lab",
        "material": "PLA Silk",
        "name": "Silk Gold",
        "hex": "#E5B03D",
        "color_family": "yellow",
        "tags": ["silk", "gold", "metallic", "shiny"],
        "traits": ["silk"],
    },
    "bambu_13502": {
        "id": "bambu_13502",
        "code": "13502",
        "brand": "Bambu Lab",
        "material": "PLA Silk",
        "name": "Silk Green",
        "hex": "#4CE4A0",
        "color_family": "green",
        "tags": ["silk", "green", "shiny"],
        "traits": ["silk"],
    },
    "bambu_13601": {
        "id": "bambu_13601",
        "code": "13601",
        "brand": "Bambu Lab",
        "material": "PLA Silk",
        "name": "Silk Blue",
        "hex": "#147BD1",
        "color_family": "blue",
        "tags": ["silk", "blue", "shiny"],
        "traits": ["silk"],
    },
    "bambu_13701": {
        "id": "bambu_13701",
        "code": "13701",
        "brand": "Bambu Lab",
        "material": "PLA Silk",
        "name": "Silk Purple",
        "hex": "#854CE4",
        "color_family": "purple",
        "tags": ["silk", "purple", "shiny"],
        "traits": ["silk"],
    },
    # PLA Silk+ (verified against Bambu Studio filaments_color_codes.json)
    "bambu_13109": {
        "id": "bambu_13109",
        "code": "13109",
        "brand": "Bambu Lab",
        "material": "PLA Silk+",
        "name": "Silk+ Silver",
        "hex": "#C8C8C8",
        "color_family": "gray",
        "tags": ["silk", "silk+", "silver", "metallic"],
        "traits": ["silk"],
    },
    "bambu_13205": {
        "id": "bambu_13205",
        "code": "13205",
        "brand": "Bambu Lab",
        "material": "PLA Silk+",
        "name": "Silk+ Candy Red",
        "hex": "#D02727",
        "color_family": "red",
        "tags": ["silk", "silk+", "candy", "red"],
        "traits": ["silk"],
    },
    "bambu_13405": {
        "id": "bambu_13405",
        "code": "13405",
        "brand": "Bambu Lab",
        "material": "PLA Silk+",
        "name": "Silk+ Gold",
        "hex": "#F4A925",
        "color_family": "yellow",
        "tags": ["silk", "silk+", "gold", "metallic"],
        "traits": ["silk"],
    },
    "bambu_13604": {
        "id": "bambu_13604",
        "code": "13604",
        "brand": "Bambu Lab",
        "material": "PLA Silk+",
        "name": "Silk+ Blue",
        "hex": "#008BDA",
        "color_family": "blue",
        "tags": ["silk", "silk+", "blue"],
        "traits": ["silk"],
    },
    # Engineering & specialty Bambu filaments (verified against Bambu Studio 2.9.2.62 filaments_color_codes.json)
    "bambu_14100": {
        "id": "bambu_14100",
        "code": "14100",
        "brand": "Bambu Lab",
        "material": "PLA-CF",
        "name": "PLA-CF Black",
        "hex": "#000000",
        "color_family": "black",
        "tags": ["pla-cf", "cf", "carbon", "black", "abrasive"],
        "traits": ["abrasive", "matte"],
    },
    "bambu_14101": {
        "id": "bambu_14101",
        "code": "14101",
        "brand": "Bambu Lab",
        "material": "PLA-CF",
        "name": "PLA-CF Lava Gray",
        "hex": "#4D5054",
        "color_family": "gray",
        "tags": ["pla-cf", "cf", "carbon", "gray", "abrasive"],
        "traits": ["abrasive", "matte"],
    },
    "bambu_14601": {
        "id": "bambu_14601",
        "code": "14601",
        "brand": "Bambu Lab",
        "material": "PLA-CF",
        "name": "PLA-CF Royal Blue",
        "hex": "#2842AD",
        "color_family": "blue",
        "tags": ["pla-cf", "cf", "carbon", "blue", "abrasive"],
        "traits": ["abrasive", "matte"],
    },
    "bambu_32101": {
        "id": "bambu_32101",
        "code": "32101",
        "brand": "Bambu Lab",
        "material": "PETG Translucent",
        "name": "PETG Translucent Clear",
        "hex": "#E8EEF2",
        "color_family": "white",
        "tags": ["petg", "translucent", "clear", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_32300": {
        "id": "bambu_32300",
        "code": "32300",
        "brand": "Bambu Lab",
        "material": "PETG Translucent",
        "name": "PETG Translucent Orange",
        "hex": "#FF911A",
        "color_family": "orange",
        "tags": ["petg", "translucent", "orange", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_32600": {
        "id": "bambu_32600",
        "code": "32600",
        "brand": "Bambu Lab",
        "material": "PETG Translucent",
        "name": "PETG Translucent Light Blue",
        "hex": "#61B0FF",
        "color_family": "blue",
        "tags": ["petg", "translucent", "blue", "diffuser"],
        "traits": ["translucent"],
    },
    "bambu_31100": {
        "id": "bambu_31100",
        "code": "31100",
        "brand": "Bambu Lab",
        "material": "PETG-CF",
        "name": "PETG-CF Black",
        "hex": "#000000",
        "color_family": "black",
        "tags": ["petg-cf", "cf", "carbon", "black", "abrasive"],
        "traits": ["abrasive"],
    },
    "bambu_31101": {
        "id": "bambu_31101",
        "code": "31101",
        "brand": "Bambu Lab",
        "material": "PETG-CF",
        "name": "PETG-CF Titan Gray",
        "hex": "#565656",
        "color_family": "gray",
        "tags": ["petg-cf", "cf", "carbon", "gray", "abrasive"],
        "traits": ["abrasive"],
    },
    "bambu_40100": {
        "id": "bambu_40100",
        "code": "40100",
        "brand": "Bambu Lab",
        "material": "ABS",
        "name": "ABS White",
        "hex": "#FFFFFF",
        "color_family": "white",
        "tags": ["abs", "white", "engineering", "enclosed"],
        "traits": ["enclosed"],
    },
    "bambu_40101": {
        "id": "bambu_40101",
        "code": "40101",
        "brand": "Bambu Lab",
        "material": "ABS",
        "name": "ABS Black",
        "hex": "#000000",
        "color_family": "black",
        "tags": ["abs", "black", "engineering", "enclosed"],
        "traits": ["enclosed"],
    },
    "bambu_40600": {
        "id": "bambu_40600",
        "code": "40600",
        "brand": "Bambu Lab",
        "material": "ABS",
        "name": "ABS Blue",
        "hex": "#0A2CA5",
        "color_family": "blue",
        "tags": ["abs", "blue", "engineering", "enclosed"],
        "traits": ["enclosed"],
    },
    "bambu_45101": {
        "id": "bambu_45101",
        "code": "45101",
        "brand": "Bambu Lab",
        "material": "ASA",
        "name": "ASA Black",
        "hex": "#000000",
        "color_family": "black",
        "tags": ["asa", "black", "outdoor", "uv", "enclosed"],
        "traits": ["enclosed"],
    },
    "bambu_45102": {
        "id": "bambu_45102",
        "code": "45102",
        "brand": "Bambu Lab",
        "material": "ASA",
        "name": "ASA Gray",
        "hex": "#8A949E",
        "color_family": "gray",
        "tags": ["asa", "gray", "outdoor", "uv", "enclosed"],
        "traits": ["enclosed"],
    },
    "bambu_45600": {
        "id": "bambu_45600",
        "code": "45600",
        "brand": "Bambu Lab",
        "material": "ASA",
        "name": "ASA Blue",
        "hex": "#2140B4",
        "color_family": "blue",
        "tags": ["asa", "blue", "outdoor", "uv", "enclosed"],
        "traits": ["enclosed"],
    },
    "bambu_51100": {
        "id": "bambu_51100",
        "code": "51100",
        "brand": "Bambu Lab",
        "material": "TPU 95A HF",
        "name": "TPU 95A HF Black",
        "hex": "#101820",
        "color_family": "black",
        "tags": ["tpu", "flexible", "black"],
        "traits": ["flexible"],
    },
    "bambu_51600": {
        "id": "bambu_51600",
        "code": "51600",
        "brand": "Bambu Lab",
        "material": "TPU 95A HF",
        "name": "TPU 95A HF Blue",
        "hex": "#0072CE",
        "color_family": "blue",
        "tags": ["tpu", "flexible", "blue"],
        "traits": ["flexible"],
    },
    "bambu_53101": {
        "id": "bambu_53101",
        "code": "53101",
        "brand": "Bambu Lab",
        "material": "TPU for AMS",
        "name": "TPU for AMS Black",
        "hex": "#000000",
        "color_family": "black",
        "tags": ["tpu", "tpu-ams", "flexible", "ams", "black"],
        "traits": ["flexible"],
    },
    "bambu_53600": {
        "id": "bambu_53600",
        "code": "53600",
        "brand": "Bambu Lab",
        "material": "TPU for AMS",
        "name": "TPU for AMS Blue",
        "hex": "#5898DD",
        "color_family": "blue",
        "tags": ["tpu", "tpu-ams", "flexible", "ams", "blue"],
        "traits": ["flexible"],
    },
    "bambu_65104": {
        "id": "bambu_65104",
        "code": "65104",
        "brand": "Bambu Lab",
        "material": "Support For PLA",
        "name": "Support For PLA White",
        "hex": "#FFFFFF",
        "color_family": "white",
        "tags": ["support", "pla", "interface", "white"],
        "traits": ["support"],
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
        if "rfid_uuids" in entry and entry["rfid_uuids"] is not None:
            if not isinstance(entry["rfid_uuids"], list) or not all(isinstance(v, str) and v.strip() for v in entry["rfid_uuids"]):
                raise SpoolError(f"Invalid rfid_uuids for spool {sid!r}; expected list of non-empty strings.")
        if "rfid_dropout_count" in entry and entry["rfid_dropout_count"] is not None:
            dc = entry["rfid_dropout_count"]
            if isinstance(dc, bool) or not isinstance(dc, int) or dc < 0:
                raise SpoolError(f"Invalid rfid_dropout_count {dc!r} for spool {sid!r}; expected non-negative integer.")
        if "suspect_low" in entry and entry["suspect_low"] is not None:
            if not isinstance(entry["suspect_low"], bool):
                raise SpoolError(f"Invalid suspect_low for spool {sid!r}; expected boolean.")

    def normalize_bays(bays: Any) -> Dict[str, Dict[str, Any]]:
        if not isinstance(bays, dict):
            raise SpoolError(f"Spool inventory {path} bay state must be a JSON object.")
        norm_bays: Dict[str, Dict[str, Any]] = {}
        for raw_label, entry in bays.items():
            if not isinstance(raw_label, str) or not isinstance(entry, dict):
                raise SpoolError(f"Invalid bay_state entry {raw_label!r} in {path}.")
            norm_bays[_normalize_slot_label(raw_label)] = entry
        return norm_bays

    if data.get("bay_state") is not None:
        data["bay_state"] = normalize_bays(data["bay_state"])
    if "printer_bays" in data:
        if not isinstance(data["printer_bays"], dict):
            raise SpoolError(f"Spool inventory {path} 'printer_bays' must be a JSON object.")
        for printer_id, bays in data["printer_bays"].items():
            data["printer_bays"][printer_id] = normalize_bays(bays)
    if "logged_jobs" in data and data["logged_jobs"] is not None:
        if not isinstance(data["logged_jobs"], list) or not all(isinstance(v, str) for v in data["logged_jobs"]):
            raise SpoolError(f"Spool inventory {path} 'logged_jobs' field must be a list of strings.")
    if "logged_job_slots" in data and data["logged_job_slots"] is not None:
        ljs = data["logged_job_slots"]
        if not isinstance(ljs, dict):
            raise SpoolError(f"Spool inventory {path} 'logged_job_slots' field must be a JSON object.")
        for jk, slist in ljs.items():
            if not isinstance(jk, str) or not isinstance(slist, list) or not all(isinstance(x, int) and not isinstance(x, bool) and x >= 1 for x in slist):
                raise SpoolError(f"Invalid logged_job_slots entry for {jk!r} in {path}.")
    return data, True


def _bay_state(data: Dict[str, Any], printer_id: Optional[str], *, create: bool = False) -> Dict[str, Any]:
    """Legacy commands without an ID use only the original, unbound bay map."""
    if printer_id is None:
        return data.setdefault("bay_state", {}) if create else data.get("bay_state") or {}
    if not printer_id.strip():
        raise SpoolError("--printer-id must be a non-empty local printer ID.")
    if create:
        return data.setdefault("printer_bays", {}).setdefault(printer_id, {})
    return data.get("printer_bays", {}).get(printer_id, {})


def unknown_location_ids(data: Dict[str, Any], spools: List[Dict[str, Any]]) -> List[str]:
    """A remembered bay isn't proof of a current load, or of shelf availability."""
    maps = [data.get("bay_state") or {}, *data.get("printer_bays", {}).values()]
    remembered = {entry.get("spool_id") for bays in maps for entry in bays.values()}
    return [sp["id"] for sp in spools if sp["status"] == "on_hand" and not sp["loaded_in_slots"]
            and (sp["id"] in remembered or sp.get("last_seen_slots") or sp.get("last_seen_slot"))]


def _clean_rfid_id(raw: Any) -> Optional[str]:
    text = str(raw or "").strip().upper()
    if not text or all(ch == "0" for ch in text):
        return None
    return text


def _normalize_slot_label(raw: Any) -> str:
    text = str(raw or "").strip().upper()
    if text.isdigit() and int(text) >= 1:
        return _slot_label_for_index(int(text))
    if not SLOT_LABEL_RE.fullmatch(text):
        raise SpoolError(f"Invalid AMS slot label {raw!r}; expected e.g. A1, A4, B1, HT-A, Ext, Ext-L, or Ext-R.")
    return text


def _slot_index_for_label(label: str) -> int:
    norm = _normalize_slot_label(label)
    if norm == "EXT":
        return 200
    if norm == "EXT-L":
        return 201
    if norm == "EXT-R":
        return 202
    if norm.startswith("HT-"):
        return 100 + (ord(norm[3]) - ord("A"))
    unit_idx = ord(norm[0]) - ord("A")
    bay_num = int(norm[1:])
    return unit_idx * 4 + bay_num


def _hex_color_family(hx: Optional[str]) -> Optional[str]:
    if not hx:
        return None
    best_dist = 999.0
    best_fam: Optional[str] = None
    for cat in SPOOL_CATALOG.values():
        d = _rgb_dist(hx, cat["hex"])
        if d < best_dist:
            best_dist = d
            best_fam = cat["color_family"]
    return best_fam if best_dist <= 65.0 else None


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


def _infer_traits(
    material: str,
    catalog_entry: Optional[Dict[str, Any]] = None,
    explicit_traits: Optional[Sequence[str]] = None,
) -> List[str]:
    """Derive canonical material traits (glow, abrasive, translucent, silk) deterministically."""
    out: List[str] = []

    def _add(t: str) -> None:
        tok = t.strip().lower()
        if tok and tok not in out:
            out.append(tok)

    for t in explicit_traits or ():
        _add(str(t))
    if catalog_entry:
        for t in catalog_entry.get("traits") or ():
            _add(str(t))
    mat_low = str(material or "").lower()
    if "glow" in mat_low:
        _add("glow")
        _add("abrasive")
    if "translucent" in mat_low:
        _add("translucent")
    if "silk" in mat_low:
        _add("silk")
    if re.search(r"\b(?:cf|gf)\b|carbon|glass[\s-]*fiber", mat_low):
        _add("abrasive")
    return out


def _material_notes_for_items(items: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Build informational nozzle/AMS handling notes for abrasive specialty spools."""
    abrasive_names: List[str] = []
    for item in items:
        traits = item.get("traits") or _infer_traits(str(item.get("material") or ""))
        if "abrasive" in traits:
            lbl = str(item.get("name") or item.get("spool_id") or item.get("id") or item.get("material") or "abrasive spool")
            if lbl not in abrasive_names:
                abrasive_names.append(lbl)
    if not abrasive_names:
        return []
    return [{
        "code": "abrasive_filament_handling",
        "severity": "info",
        "spools": abrasive_names,
        "message": (
            f"Abrasive specialty filament selected ({', '.join(abrasive_names)}): "
            "use a hardened steel nozzle and keep AMS swap count low to reduce PTFE/feeder wear."
        ),
    }]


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
    out["traits"] = _infer_traits(out["material"], cat, out.get("traits"))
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
    out["rfid_dropout_count"] = int(out.get("rfid_dropout_count") or 0)
    out["suspect_low"] = bool(out.get("suspect_low", False))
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


def _load_ams_status(
    path: Optional[str],
    live: bool = False,
    host: Optional[str] = None,
    printer: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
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
        if printer:
            cmd.extend(["--printer", printer])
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
    """Return (present_assigned_slots, unassigned_slots, all_bay_labels) from a preflight status snapshot."""
    if not ams_status:
        return [], [], []
    assigned: List[Dict[str, Any]] = []
    unassigned: List[Dict[str, Any]] = []
    all_bays: List[str] = []
    for idx, raw in enumerate(ams_status.get("ams_slots") or [], start=1):
        if not isinstance(raw, dict):
            continue
        slot_num = int(raw.get("slot") or idx)
        label = str(raw.get("label") or _slot_label_for_index(slot_num)).upper()
        if label not in all_bays:
            all_bays.append(label)
        if not raw.get("present"):
            continue
        raw_hex = str(raw.get("hex") or "").strip()
        raw_sub = str(raw.get("sub_brand") or "").strip()
        raw_type = str(raw.get("type") or "").strip()
        rfid_tag_uid = _clean_rfid_id(raw.get("rfid_tag_uid") or raw.get("tag_uid"))
        rfid_uuid = _clean_rfid_id(raw.get("rfid_uuid") or raw.get("tray_uuid"))
        tray_id_name = str(raw.get("tray_id_name") or "").strip() or None
        needs_manual = bool(raw.get("needs_manual_assignment", False))
        # Seated spools needing manual assignment (or lacking both material and color) stay unassigned
        if needs_manual or not raw_hex or (not raw_sub and not raw_type):
            unassigned.append({
                "slot": slot_num,
                "label": label,
                "present": True,
                "state": raw.get("state"),
                "needs_manual_assignment": True,
                "rfid_verified": False,
                "rfid_tag_uid": rfid_tag_uid,
                "rfid_uuid": rfid_uuid,
                "tray_id_name": tray_id_name,
                "slot_assignment_source": "unassigned",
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
                "state": raw.get("state"),
                "needs_manual_assignment": True,
                "rfid_verified": False,
                "rfid_tag_uid": rfid_tag_uid,
                "rfid_uuid": rfid_uuid,
                "tray_id_name": tray_id_name,
                "slot_assignment_source": "unassigned",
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
        # Only override rfid_verified when raw MQTT tag_uid/tray_uuid strings are explicitly present (e.g. "0000...");
        # preserve preflight's explicit rfid_verified decision when normalized rfid_tag_uid/rfid_uuid are None.
        raw_tag_supplied = "tag_uid" in raw and raw.get("tag_uid") is not None
        raw_uuid_supplied = "tray_uuid" in raw and raw.get("tray_uuid") is not None
        if raw_tag_supplied:
            if not rfid_tag_uid:
                rfid_uuid = None
                tray_id_name = None
            rfid_verified = bool(raw.get("rfid_verified", False) and rfid_tag_uid)
        elif raw_uuid_supplied:
            rfid_verified = bool(raw.get("rfid_verified", False) and (rfid_uuid or tray_id_name))
        else:
            rfid_verified = bool(raw.get("rfid_verified", False))
        src = str(raw.get("slot_assignment_source") or ("rfid" if rfid_verified else "manual"))
        if not rfid_verified and src == "rfid":
            src = "manual"
        assigned.append({
            "slot": slot_num,
            "label": label,
            "hex": hx,
            "material": mat,
            "type": raw_type or _base_material(mat),
            "state": raw.get("state"),
            "remain_grams": remain,
            "remain_unknown": bool(raw.get("remain_unknown", remain is None)),
            "rfid_verified": rfid_verified,
            "rfid_tag_uid": rfid_tag_uid,
            "rfid_uuid": rfid_uuid,
            "tray_id_name": tray_id_name,
            "slot_assignment_source": src,
            "needs_manual_assignment": False,
            "nozzle": raw.get("nozzle"),
        })
    return assigned, unassigned, all_bays


def _find_matching_spools_for_slot(
    slot: Dict[str, Any],
    spools: Sequence[Dict[str, Any]],
    include_empty: bool = True,
) -> List[Dict[str, Any]]:
    """Return all compatible matching spools for a slot (exact RFID UUID first, then hex+sub-material)."""
    s_uuid = _clean_rfid_id(slot.get("rfid_uuid")) if slot.get("rfid_verified", True) else None
    if s_uuid:
        uuid_hits = [
            sp for sp in spools
            if sp.get("status", "on_hand") != "ordered"
            and (include_empty or sp.get("status", "on_hand") != "empty")
            and s_uuid in {str(u).upper() for u in (sp.get("rfid_uuids") or [])}
        ]
        if uuid_hits:
            uuid_hits.sort(key=lambda sp: (0 if sp.get("status", "on_hand") == "on_hand" else 1, sp["id"]))
            return uuid_hits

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
    """Find best matching spool record for a live AMS slot (RFID UUID or compatible material + close hex)."""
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


def _resolve_ams_state(
    enriched_spools: List[Dict[str, Any]],
    bay_state: Optional[Dict[str, Dict[str, Any]]],
    ams_status: Optional[Dict[str, Any]],
    low_grams: float = DEFAULT_LOW_GRAMS,
    critical_grams: float = DEFAULT_CRITICAL_GRAMS,
    allow_manual_match: bool = True,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str], List[Dict[str, Any]]]:
    """Resolve live AMS bays with RFID -> pinned override -> bay-memory recovery -> manual matching.

    Returns (loaded_views, remaining_unassigned_slots, all_reported_bays, bay_diagnostics).
    """
    assigned_slots, raw_unassigned, all_bays = _extract_ams_bays(ams_status)
    by_id = {sp["id"]: sp for sp in enriched_spools}
    bays_map = bay_state or {}
    for sp in enriched_spools:
        sp["loaded_in_slots"] = []
        sp.pop("loaded_slot_remains", None)

    loaded_out: List[Dict[str, Any]] = []
    remaining_unassigned: List[Dict[str, Any]] = []
    diagnostics: List[Dict[str, Any]] = []
    touched_ids: List[str] = []

    def _attach_spool(rec: Dict[str, Any], label: str, remain_g: Optional[float], from_rfid: bool) -> None:
        rec["loaded_in_slots"].append(label)
        rec.setdefault("loaded_slot_remains", []).append(remain_g)
        if from_rfid and remain_g is not None:
            rec["remain_source"] = "rfid"
        if rec["id"] not in touched_ids:
            touched_ids.append(rec["id"])

    combined = sorted(assigned_slots + raw_unassigned, key=lambda item: (item["slot"], item["label"]))
    for bay in combined:
        label = bay["label"]
        bstate = bays_map.get(label) or {}
        pin_sid = bstate.get("spool_id") if bstate.get("pinned") else None
        pin_sp = by_id.get(pin_sid) if pin_sid else None
        mem_sid = bstate.get("spool_id")
        mem_sp = by_id.get(mem_sid) if mem_sid else None
        is_unassigned = bool(bay.get("needs_manual_assignment"))
        is_rfid = (not is_unassigned) and bool(bay.get("rfid_verified"))

        # 1. Verified RFID tag always wins (and flags if it superseded an old pin)
        if is_rfid:
            s_uuid = _clean_rfid_id(bay.get("rfid_uuid"))
            matched = _match_slot_to_spool(bay, enriched_spools)
            matched_by_uuid = bool(
                s_uuid
                and matched is not None
                and s_uuid in {str(u).upper() for u in (matched.get("rfid_uuids") or [])}
            )
            slot_view = copy.deepcopy(bay)
            slot_view["resolution_source"] = "rfid"
            slot_view["matched_by_uuid"] = matched_by_uuid
            if pin_sp is not None and (matched is None or matched["id"] != pin_sp["id"]):
                diagnostics.append({
                    "slot": label,
                    "code": "pin_superseded_by_rfid",
                    "pinned_spool_id": pin_sp["id"],
                    "rfid_spool_id": matched["id"] if matched else None,
                    "rfid_hex": bay["hex"],
                    "message": f"Bay {label} pin ({pin_sp['id']}) was superseded by verified RFID spool {matched['id'] if matched else bay['hex']}.",
                })
            if matched is not None:
                _attach_spool(by_id[matched["id"]], label, bay["remain_grams"], from_rfid=True)
                slot_view["spool_id"] = matched["id"]
                slot_view["name"] = matched["name"]
                slot_view["brand"] = matched.get("brand")
                slot_view["traits"] = list(matched.get("traits") or _infer_traits(slot_view.get("material", "")))
            else:
                cat = _match_slot_to_catalog(bay)
                slot_view["spool_id"] = None
                slot_view["name"] = cat["name"] if cat else f"{bay['material']} ({bay['hex']})"
                slot_view["brand"] = cat["brand"] if cat else None
                slot_view["traits"] = _infer_traits(slot_view.get("material", ""), cat)
            loaded_out.append(slot_view)
            continue

        # 2. Explicit user pin overrides unverified manual or dropped/unassigned bays
        if pin_sp is not None:
            reported_hex = bay.get("hex") if not is_unassigned else bay.get("reported_hex")
            reported_mat = bay.get("material") if not is_unassigned else bay.get("reported_material")
            norm_rep_hex = None
            if reported_hex:
                try:
                    norm_rep_hex = normalize_hex(reported_hex)
                except SpoolError:
                    norm_rep_hex = None
            color_mismatch = bool(norm_rep_hex and _rgb_dist(norm_rep_hex, pin_sp["hex"]) > 18.0)
            slot_view = {
                "slot": bay["slot"],
                "label": label,
                "hex": pin_sp["hex"],
                "material": pin_sp["material"],
                "type": _base_material(pin_sp["material"]),
                "state": bay.get("state"),
                "remain_grams": None,
                "remain_unknown": True,
                "rfid_verified": False,
                "rfid_tag_uid": None,
                "rfid_uuid": None,
                "tray_id_name": None,
                "slot_assignment_source": "pinned",
                "resolution_source": "pinned",
                "pinned": True,
                "pin_note": bstate.get("pin_note"),
                "needs_manual_assignment": is_unassigned,
                "reported_hex": norm_rep_hex or reported_hex,
                "reported_material": reported_mat,
                "ams_color_mismatch": color_mismatch,
                "nozzle": bay.get("nozzle"),
                "spool_id": pin_sp["id"],
                "name": pin_sp["name"],
                "brand": pin_sp.get("brand"),
                "traits": list(pin_sp.get("traits") or _infer_traits(pin_sp.get("material", ""))),
            }
            _attach_spool(pin_sp, label, None, from_rfid=False)
            loaded_out.append(slot_view)
            reported_desc = "unassigned" if is_unassigned else f"manual {slot_view['reported_hex'] or 'unknown'}"
            diagnostics.append({
                "slot": label,
                "code": "pinned_slot_override",
                "spool_id": pin_sp["id"],
                "reported_hex": slot_view["reported_hex"],
                "ams_color_mismatch": color_mismatch,
                "message": f"Bay {label} pinned to {pin_sp['id']} ({pin_sp['name']}); printer reports {reported_desc} without RFID.",
            })
            continue

        # 3. Unassigned bay (dropped off rollers / RFID read failed) -> recover from bay memory if known
        if is_unassigned:
            if mem_sp is not None:
                slot_view = {
                    "slot": bay["slot"],
                    "label": label,
                    "hex": mem_sp["hex"],
                    "material": mem_sp["material"],
                    "type": _base_material(mem_sp["material"]),
                    "state": bay.get("state"),
                    "remain_grams": None,
                    "remain_unknown": True,
                    "rfid_verified": False,
                    "rfid_tag_uid": None,
                    "rfid_uuid": None,
                    "tray_id_name": None,
                    "slot_assignment_source": "unassigned",
                    "resolution_source": "bay_memory",
                    "recovered_from_bay_memory": True,
                    "needs_manual_assignment": True,
                    "reported_hex": bay.get("reported_hex"),
                    "reported_material": bay.get("reported_material"),
                    "nozzle": bay.get("nozzle"),
                    "spool_id": mem_sp["id"],
                    "name": mem_sp["name"],
                    "brand": mem_sp.get("brand"),
                    "traits": list(mem_sp.get("traits") or _infer_traits(mem_sp.get("material", ""))),
                }
                _attach_spool(mem_sp, label, None, from_rfid=False)
                loaded_out.append(slot_view)
                diagnostics.append({
                    "slot": label,
                    "code": "rfid_dropout_recovered",
                    "spool_id": mem_sp["id"],
                    "rfid_dropout_count": int(mem_sp.get("rfid_dropout_count") or 0),
                    "suspect_low": bool(mem_sp.get("suspect_low", False)),
                    "message": (
                        f"Bay {label} lost RFID/assignment; recovered last known spool {mem_sp['id']} "
                        f"({mem_sp['name']}) from bay memory. Check if the spool bounced off the rollers or is nearly empty."
                    ),
                })
            else:
                remaining_unassigned.append(bay)
            continue

        # 4. Unverified manual bay (e.g. RFID died -> manual profile, or touchscreen color picked manually)
        mem_matches_bay = (
            mem_sp is not None
            and _materials_compatible(bay["material"], mem_sp["material"])
            and _rgb_dist(bay["hex"], mem_sp["hex"]) <= 18.0
        )
        # A manual color match alone cannot locate a spool on a particular machine.
        matched = mem_sp if mem_matches_bay else None
        if matched is None and allow_manual_match:
            matched = _match_slot_to_spool(bay, enriched_spools)
        slot_view = copy.deepcopy(bay)
        if matched is not None:
            _attach_spool(by_id[matched["id"]], label, bay["remain_grams"], from_rfid=False)
            slot_view["spool_id"] = matched["id"]
            slot_view["name"] = matched["name"]
            slot_view["brand"] = matched.get("brand")
            slot_view["traits"] = list(matched.get("traits") or _infer_traits(slot_view.get("material", "")))
            had_prior_rfid = bool(mem_matches_bay and bstate.get("rfid_uuid"))
            slot_view["resolution_source"] = "bay_memory" if mem_matches_bay else "manual_matched"
            diagnostics.append({
                "slot": label,
                "code": "rfid_lost_manual_fallback" if had_prior_rfid else "rfid_unverified",
                "spool_id": matched["id"],
                "rfid_dropout_count": int(matched.get("rfid_dropout_count") or 0),
                "suspect_low": bool(matched.get("suspect_low", False)),
                "message": (
                    f"Bay {label} ({matched['id']} {matched['name']}) is not reading RFID (remain unknown); "
                    + ("previously had RFID tag - spool may have bounced off rollers or be nearly empty."
                       if had_prior_rfid else "using manual bay assignment.")
                ),
            })
        else:
            cat = _match_slot_to_catalog(bay)
            slot_view["spool_id"] = None
            slot_view["name"] = cat["name"] if cat else f"{bay['material']} ({bay['hex']})"
            slot_view["brand"] = cat["brand"] if cat else None
            slot_view["traits"] = _infer_traits(slot_view.get("material", ""), cat)
            slot_view["resolution_source"] = "unverified_manual"
            diagnostics.append({
                "slot": label,
                "code": "unverified_manual_bay",
                "reported_hex": bay["hex"],
                "reported_material": bay["material"],
                "catalog_guess": cat["id"] if cat else None,
                "message": (
                    f"Bay {label} reports unverified manual color {bay['hex']} ({bay['material']}). "
                    f"Run 'pin-slot --slot {label} --id <spool_id>' if the touchscreen color is wrong, "
                    f"or 'sync-ams --trust-manual' / 'add' if this is genuinely a new spool."
                ),
            })
        loaded_out.append(slot_view)

    for sid in touched_ids:
        _apply_level_metrics(by_id[sid], low_grams=low_grams, critical_grams=critical_grams)
    return loaded_out, remaining_unassigned, all_bays, diagnostics


def _annotate_loaded_slots(
    enriched_spools: List[Dict[str, Any]],
    live_slots: List[Dict[str, Any]],
    low_grams: float = DEFAULT_LOW_GRAMS,
    critical_grams: float = DEFAULT_CRITICAL_GRAMS,
) -> List[Dict[str, Any]]:
    """Backward-compatible wrapper around _resolve_ams_state for plain slot lists."""
    pseudo = {"ams_slots": [{**s, "present": True} for s in live_slots]}
    loaded_out, _, _, _ = _resolve_ams_state(
        enriched_spools,
        bay_state={},
        ams_status=pseudo,
        low_grams=low_grams,
        critical_grams=critical_grams,
    )
    return loaded_out


def cmd_catalog(args: argparse.Namespace) -> Dict[str, Any]:
    items = []
    for v in SPOOL_CATALOG.values():
        it = copy.deepcopy(v)
        it["traits"] = _infer_traits(it["material"], it, it.get("traits"))
        items.append(it)
    if args.material:
        want = args.material.strip().lower()
        items = [it for it in items if want in it["material"].lower()]
    if args.search:
        q = args.search.strip().lower()
        items = [
            it for it in items
            if q in it["name"].lower()
            or q in it["code"].lower()
            or q in it["material"].lower()
            or q in it["color_family"].lower()
            or any(q in t.lower() for t in it["tags"])
            or any(q in tr.lower() for tr in it["traits"])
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
    printer_id = getattr(args, "printer_id", None)
    bays = _bay_state(data, printer_id)
    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    enriched = [_enrich_spool(sp, today=today, low_grams=low_g, critical_grams=crit_g) for sp in data["spools"]]
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host, printer=getattr(args, "printer", None))
    loaded_views, unassigned_slots, _, bay_diagnostics = _resolve_ams_state(
        enriched,
        bay_state=bays,
        allow_manual_match=printer_id is None,
        ams_status=ams_status,
        low_grams=low_g,
        critical_grams=crit_g,
    )

    if args.status != "all":
        filtered = [sp for sp in enriched if sp["status"] == args.status]
    else:
        filtered = enriched

    on_hand = [sp for sp in enriched if sp["status"] == "on_hand"]
    loaded_spools = [sp for sp in on_hand if sp["loaded_in_slots"]]
    unknown_locations = unknown_location_ids(data, on_hand) if printer_id else []
    shelf_spools = [sp for sp in on_hand if not sp["loaded_in_slots"] and sp["id"] not in unknown_locations]
    ordered = [sp for sp in enriched if sp["status"] == "ordered"]
    empty = [sp for sp in enriched if sp["status"] == "empty"]
    due_ids = [sp["id"] for sp in ordered if sp["delivery_due"]]
    low_ids = [sp["id"] for sp in enriched if sp["is_low"]]
    suspect_low_ids = [sp["id"] for sp in on_hand if sp.get("suspect_low") and not sp["is_low"]]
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
            "suspect_low": len(suspect_low_ids),
            "critical": len(critical_ids),
            "unknown_remain": len(unknown_ids),
            "delivery_due": len(due_ids),
            "unassigned_ams_slots": len(unassigned_slots),
        },
        "low_spool_ids": low_ids,
        "suspect_low_spool_ids": suspect_low_ids,
        "delivery_due_ids": due_ids,
        "bay_state": bays,
        "unknown_location_ids": unknown_locations,
        "bay_diagnostics": bay_diagnostics,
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
    if getattr(args, "suspect_low", False) and getattr(args, "clear_suspect_low", False):
        raise SpoolError("Pass only one of --suspect-low or --clear-suspect-low.")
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
            if float(args.remain_grams) > DEFAULT_LOW_GRAMS and not getattr(args, "suspect_low", False):
                existing["suspect_low"] = False
        if args.spool_weight_g is not None:
            existing["spool_weight_g"] = round(float(args.spool_weight_g), 1)
        if args.notes:
            existing["notes"] = args.notes.strip()
        if getattr(args, "suspect_low", False):
            existing["suspect_low"] = True
        elif getattr(args, "clear_suspect_low", False):
            existing["suspect_low"] = False
            existing["rfid_dropout_count"] = 0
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
        for bay_state in [data.get("bay_state") or {}, *data.get("printer_bays", {}).values()]:
            stale_bays = [lbl for lbl, ent in bay_state.items() if ent.get("spool_id") == removed_id]
            for lbl in stale_bays:
                del bay_state[lbl]
        save_inventory(inv_path, data)

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "removed_id": removed_id,
    }


def cmd_pin_slot(args: argparse.Namespace) -> Dict[str, Any]:
    """Pin an AMS bay to a specific owned spool when RFID fails or touchscreen color is wrong."""
    inv_path = Path(args.file) if args.file else default_inventory_path()
    label = _normalize_slot_label(args.slot)
    if bool(args.clear) == bool(args.id):
        raise SpoolError("Specify either --id <spool_id> OR --clear.")
    today_iso = _today_iso()

    with _inventory_lock(inv_path):
        data, exists = load_inventory(inv_path)
        if not exists:
            raise SpoolError(f"Spool inventory not found at {inv_path}.")
        bay_state = _bay_state(data, getattr(args, "printer_id", None), create=True)

        if args.clear:
            prev = bay_state.get(label)
            if isinstance(prev, dict):
                prev["pinned"] = False
                prev.pop("pin_note", None)
                prev.pop("pinned_date", None)
                if not prev.get("rfid_uuid") and not prev.get("spool_id"):
                    del bay_state[label]
            save_inventory(inv_path, data)
            return {
                "verdict": "OK",
                "action": "cleared",
                "slot": label,
                "inventory_path": str(inv_path),
            }

        target = _find_spool(data["spools"], args.id)
        if target is None:
            raise SpoolError(f"Spool {args.id!r} not found in {inv_path}. Add it first with 'add'.")
        if target.get("status") == "ordered":
            raise SpoolError(f"Spool {target['id']!r} is still ordered; mark it arrived before pinning to {label}.")
        if target.get("status") == "empty" or int(target.get("qty", 1)) == 0:
            target["status"] = "on_hand"
            if int(target.get("qty", 0)) == 0:
                target["qty"] = 1

        entry = dict(bay_state.get(label) or {})
        entry["spool_id"] = target["id"]
        entry["pinned"] = True
        entry["pinned_date"] = today_iso
        if args.notes:
            entry["pin_note"] = args.notes.strip()
        elif "pin_note" not in entry:
            entry.pop("pin_note", None)
        bay_state[label] = entry
        save_inventory(inv_path, data)

    return {
        "verdict": "OK",
        "action": "pinned",
        "slot": label,
        "spool_id": target["id"],
        "spool_name": target.get("name"),
        "hex": target.get("hex"),
        "pin_note": entry.get("pin_note"),
        "inventory_path": str(inv_path),
    }


def _record_rfid_uuid(sp: Dict[str, Any], rfid_uuid: Optional[str]) -> bool:
    """Append rfid_uuid to sp['rfid_uuids'] if non-empty. Returns True if this is a brand-new UUID for sp."""
    clean = _clean_rfid_id(rfid_uuid)
    if not clean:
        return False
    existing = [str(u).upper() for u in (sp.get("rfid_uuids") or []) if _clean_rfid_id(u)]
    is_new = clean not in existing
    if is_new:
        existing.append(clean)
    sp["rfid_uuids"] = existing
    return is_new


def cmd_sync_ams(args: argparse.Namespace) -> Dict[str, Any]:
    inv_path = Path(args.file) if args.file else default_inventory_path()
    if not args.ams_status and not args.live:
        raise SpoolError("Pass --ams-status <status.json> or --live to sync from your printer.")
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host, printer=getattr(args, "printer", None))
    assigned_slots, raw_unassigned, all_reported_bays = _extract_ams_bays(ams_status)
    trust_manual = bool(getattr(args, "trust_manual", False))
    today_iso = _today_iso()

    added_ids: List[str] = []
    updated_ids: List[str] = []
    skipped_unverified_manual: List[Dict[str, Any]] = []
    dropout_events: List[Dict[str, Any]] = []

    with _inventory_lock(inv_path):
        data, _ = load_inventory(inv_path)
        spools = data["spools"]
        printer_id = getattr(args, "printer_id", None)
        bay_state = _bay_state(data, printer_id, create=True)
        by_id = {sp["id"]: sp for sp in spools}

        # Scoped sync records locations in printer_bays, never in the legacy tags.
        if not printer_id:
            for sp in spools:
                sp.pop("last_seen_slots", None)
                sp.pop("last_seen_slot", None)

        seated_labels = set()

        def _tag_last_seen(sp_rec: Dict[str, Any], label: str) -> None:
            if not printer_id:
                slots_seen = sp_rec.setdefault("last_seen_slots", [])
                if label not in slots_seen:
                    slots_seen.append(label)
                sp_rec["last_seen_date"] = today_iso
            if sp_rec["id"] not in updated_ids and sp_rec["id"] not in added_ids:
                updated_ids.append(sp_rec["id"])

        def _register_dropout(sp_rec: Dict[str, Any], bstate: Dict[str, Any], label: str, new_state: str) -> None:
            if bstate.get("last_state") == "rfid":
                bstate["rfid_dropout_count"] = int(bstate.get("rfid_dropout_count") or 0) + 1
                sp_rec["rfid_dropout_count"] = int(sp_rec.get("rfid_dropout_count") or 0) + 1
                if sp_rec["rfid_dropout_count"] >= SUSPECT_LOW_DROPOUT_THRESHOLD:
                    rg = sp_rec.get("remain_grams")
                    if rg is None or float(rg) <= DEFAULT_LOW_GRAMS:
                        sp_rec["suspect_low"] = True
                dropout_events.append({
                    "slot": label,
                    "spool_id": sp_rec["id"],
                    "kind": new_state,
                    "rfid_dropout_count": sp_rec["rfid_dropout_count"],
                    "suspect_low": bool(sp_rec.get("suspect_low", False)),
                })
            bstate["last_state"] = new_state
            bstate["last_seen_date"] = today_iso

        # 1. Process seated slots that report color + material
        for slot in assigned_slots:
            label = slot["label"]
            seated_labels.add(label)
            bstate = dict(bay_state.get(label) or {})
            pin_sid = bstate.get("spool_id") if bstate.get("pinned") else None
            pin_sp = by_id.get(pin_sid) if pin_sid else None

            if slot["rfid_verified"]:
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
                            "brand": "Bambu Lab",
                            "material": slot["material"],
                            "name": cat["name"] if cat else f"{slot['material']} {slot['hex']}",
                            "hex": slot["hex"],
                            "qty": 1,
                            "status": "on_hand",
                        }
                    spools.append(new_sp)
                    by_id[new_sp["id"]] = new_sp
                    added_ids.append(new_sp["id"])
                    matched = new_sp
                else:
                    if matched.get("status") != "on_hand":
                        matched["status"] = "on_hand"
                    if matched.get("qty", 1) == 0:
                        matched["qty"] = 1

                is_new_uuid = _record_rfid_uuid(matched, slot.get("rfid_uuid"))
                if slot["remain_grams"] is not None:
                    matched["remain_grams"] = slot["remain_grams"]
                    matched["remain_source"] = "rfid"
                    # A fresh physical RFID spool with healthy weight clears old dropout alerts
                    if is_new_uuid and float(slot["remain_grams"]) > DEFAULT_LOW_GRAMS:
                        matched["suspect_low"] = False
                        matched["rfid_dropout_count"] = 0
                _tag_last_seen(matched, label)

                # Clear stale pin if a different verified RFID spool is physically seated
                if pin_sp is not None and pin_sp["id"] != matched["id"]:
                    bstate["pinned"] = False
                    bstate.pop("pin_note", None)
                    bstate.pop("pinned_date", None)
                bstate["spool_id"] = matched["id"]
                bstate["last_state"] = "rfid"
                bstate["last_seen_date"] = today_iso
                bstate["last_verified_date"] = today_iso
                if slot.get("rfid_uuid"):
                    bstate["rfid_uuid"] = slot["rfid_uuid"]
                if slot.get("rfid_tag_uid"):
                    bstate["rfid_tag_uid"] = slot["rfid_tag_uid"]
                if slot.get("tray_id_name"):
                    bstate["tray_id_name"] = slot["tray_id_name"]
                if slot["remain_grams"] is not None:
                    bstate["last_rfid_remain_grams"] = slot["remain_grams"]
                bay_state[label] = bstate
                continue

            # Unverified manual slot: honor explicit user pin first
            if pin_sp is not None:
                _tag_last_seen(pin_sp, label)
                bstate["last_state"] = "pinned"
                bstate["last_seen_date"] = today_iso
                bay_state[label] = bstate
                continue

            # Unverified manual slot: match owned spool (preferring bay memory if color+material agree)
            mem_sp = by_id.get(bstate.get("spool_id")) if bstate.get("spool_id") else None
            mem_matches = (
                mem_sp is not None
                and _materials_compatible(slot["material"], mem_sp.get("material", "PLA"))
                and _rgb_dist(slot["hex"], mem_sp["hex"]) <= 18.0
            )
            matched = mem_sp if mem_matches else None
            if matched is None and (not printer_id or trust_manual):
                matched = _match_slot_to_spool(slot, spools)
            if matched is not None:
                if matched.get("status") != "on_hand":
                    matched["status"] = "on_hand"
                if matched.get("qty", 1) == 0:
                    matched["qty"] = 1
                _tag_last_seen(matched, label)
                if bstate.get("spool_id") == matched["id"] and bstate.get("last_state") == "rfid":
                    _register_dropout(matched, bstate, label, "dropped_manual")
                else:
                    bstate["spool_id"] = matched["id"]
                    bstate["last_state"] = "manual"
                    bstate["last_seen_date"] = today_iso
                bay_state[label] = bstate
            elif trust_manual:
                cat = _match_slot_to_catalog(slot)
                if cat and not any(sp["id"] == cat["id"] for sp in spools):
                    new_sp = {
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
                        "brand": "Unknown",
                        "material": slot["material"],
                        "name": cat["name"] if cat else f"{slot['material']} {slot['hex']}",
                        "hex": slot["hex"],
                        "qty": 1,
                        "status": "on_hand",
                    }
                spools.append(new_sp)
                by_id[new_sp["id"]] = new_sp
                added_ids.append(new_sp["id"])
                _tag_last_seen(new_sp, label)
                bstate["spool_id"] = new_sp["id"]
                bstate["last_state"] = "manual"
                bstate["last_seen_date"] = today_iso
                bay_state[label] = bstate
            else:
                if not bstate.get("pinned") and label in bay_state:
                    del bay_state[label]
                skipped_unverified_manual.append({
                    "slot": slot["slot"],
                    "label": label,
                    "hex": slot["hex"],
                    "material": slot["material"],
                    "reason": "unverified_manual_not_in_inventory",
                })

        # 2. Process unassigned seated slots (e.g. spool dropped off rollers mid-print)
        for u_slot in raw_unassigned:
            label = u_slot["label"]
            seated_labels.add(label)
            bstate = dict(bay_state.get(label) or {})
            mem_sp = by_id.get(bstate.get("spool_id")) if bstate.get("spool_id") else None
            if mem_sp is not None:
                _tag_last_seen(mem_sp, label)
                if bstate.get("pinned"):
                    bstate["last_state"] = "pinned"
                    bstate["last_seen_date"] = today_iso
                else:
                    _register_dropout(mem_sp, bstate, label, "dropped_blank")
                bay_state[label] = bstate

        # 3. Physically empty bays (present=False) clear unpinned bay memory so stale spools never carry over
        for label in all_reported_bays:
            if label not in seated_labels and label in bay_state:
                if not bay_state[label].get("pinned"):
                    del bay_state[label]

        if not bay_state and not printer_id:
            data.pop("bay_state", None)
        save_inventory(inv_path, data)
        enriched = [_enrich_spool(sp) for sp in data["spools"]]
        loaded_views, remaining_unassigned, _, bay_diagnostics = _resolve_ams_state(
            enriched,
            bay_state=bay_state,
            allow_manual_match=printer_id is None,
            ams_status=ams_status,
        )

    synced_count = sum(1 for lv in loaded_views if lv.get("spool_id") is not None)
    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "synced_slots": synced_count,
        "skipped_unassigned_slots": len(remaining_unassigned),
        "skipped_unverified_manual_slots": len(skipped_unverified_manual),
        "added_ids": added_ids,
        "updated_ids": updated_ids,
        "dropout_events": dropout_events,
        "bay_diagnostics": bay_diagnostics,
        "loaded_slots": loaded_views,
        "unassigned_slots": remaining_unassigned,
        "skipped_manual_slots": skipped_unverified_manual,
    }


def _filament_group_key(sp: Dict[str, Any]) -> Tuple[str, str]:
    code = str(sp.get("code") or "").strip().lower()
    mat = re.sub(r"\s+", " ", str(sp.get("material") or "").strip().lower())
    if code:
        return (f"code:{code}", mat)
    return (f"id:{sp['id'].lower()}", mat)


def cmd_low(args: argparse.Namespace) -> Dict[str, Any]:
    """Report critical, low, suspect-low (roller/RFID dropouts), and unknown spools plus a deduplicated reorder list."""
    low_g, crit_g = _validate_thresholds(args.low_grams, args.critical_grams)
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, exists = load_inventory(inv_path)
    printer_id = getattr(args, "printer_id", None)
    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    enriched = [_enrich_spool(sp, today=today, low_grams=low_g, critical_grams=crit_g) for sp in data["spools"]]
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host, printer=getattr(args, "printer", None))
    loaded_views, unassigned_slots, _, bay_diagnostics = _resolve_ams_state(
        enriched,
        bay_state=_bay_state(data, printer_id),
        allow_manual_match=printer_id is None,
        ams_status=ams_status,
        low_grams=low_g,
        critical_grams=crit_g,
    )
    live_healthy_rfid_ids = {
        lv["spool_id"]
        for lv in loaded_views
        if lv.get("spool_id")
        and lv.get("rfid_verified")
        and lv.get("remain_grams") is not None
        and float(lv["remain_grams"]) > low_g
    }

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
            "rfid_dropout_count": int(sp.get("rfid_dropout_count") or 0),
            "suspect_low": bool(sp.get("suspect_low", False)),
        }

    def _is_active_suspect_low(sp: Dict[str, Any]) -> bool:
        if sp["status"] != "on_hand" or sp["is_low"] or not sp.get("suspect_low"):
            return False
        if sp["id"] in live_healthy_rfid_ids:
            return False
        if sp.get("remain_source") == "manual" and sp.get("remain_grams") is not None and float(sp["remain_grams"]) > low_g:
            return False
        return True

    critical_list = sorted(
        [sp for sp in enriched if sp["level"] in ("critical", "empty")],
        key=lambda sp: (sp["total_remain_grams"] if sp["total_remain_grams"] is not None else -1.0, sp["id"]),
    )
    low_list = sorted(
        [sp for sp in enriched if sp["level"] == "low"],
        key=lambda sp: (sp["total_remain_grams"] if sp["total_remain_grams"] is not None else 999999.0, sp["id"]),
    )
    suspect_low_ids = {sp["id"] for sp in enriched if _is_active_suspect_low(sp)}
    suspect_low_list = sorted(
        [sp for sp in enriched if sp["id"] in suspect_low_ids],
        key=lambda sp: (-int(sp.get("rfid_dropout_count") or 0), sp["id"]),
    )
    healthy_list = sorted(
        [sp for sp in enriched if sp["level"] == "ok" and sp["id"] not in suspect_low_ids],
        key=lambda sp: (sp["total_remain_grams"] if sp["total_remain_grams"] is not None else 999999.0, sp["id"]),
    )
    unknown_list = [sp for sp in enriched if sp["level"] == "unknown" and sp["id"] not in suspect_low_ids]

    reorder_list: List[Dict[str, Any]] = []
    already_ordered_low_ids: List[str] = []
    replenished_low_ids: List[str] = []
    seen_group_keys = set()

    for sp in critical_list + low_list + suspect_low_list:
        gkey = _filament_group_key(sp)
        if gkey in seen_group_keys:
            continue
        seen_group_keys.add(gkey)
        members = groups[gkey]
        has_ordered = any(m["status"] == "ordered" for m in members)
        flagged_members = [m for m in members if m["is_low"] or m["id"] in suspect_low_ids]
        on_hand_members = [m for m in members if m["status"] == "on_hand"]
        # For suspect-low spools, stale saved RFID weights on the bouncing spool do NOT count as confirmed stock;
        # only confirmed shelf backups ((qty - 1) * spool_weight_g) and non-suspect-low records count.
        known_total = 0.0
        for m in members:
            if m["status"] == "ordered":
                continue
            if m["id"] in suspect_low_ids:
                sw = float(m.get("spool_weight_g") or DEFAULT_SPOOL_WEIGHT_G)
                known_total += max(0, int(m["qty"]) - 1) * sw
            elif m["total_remain_grams"] is not None:
                known_total += float(m["total_remain_grams"])
        known_total = round(known_total, 1)

        has_unflagged_unknown_on_hand = any(
            m["total_remain_grams"] is None and m["id"] not in suspect_low_ids for m in on_hand_members
        )
        has_backup_spool = any(
            m["id"] in suspect_low_ids and int(m["qty"]) > 1 for m in on_hand_members
        )

        if known_total > low_g or has_unflagged_unknown_on_hand or has_backup_spool:
            replenished_low_ids.extend(m["id"] for m in flagged_members)
            continue
        if has_ordered:
            already_ordered_low_ids.extend(m["id"] for m in flagged_members)
            continue

        entry = brief(sp)
        entry["qty"] = sum(int(m["qty"]) for m in members if m["status"] != "ordered")
        if any(m["is_low"] for m in members):
            entry["total_remain_grams"] = known_total
            entry["level"] = "empty" if known_total <= 0.0 else ("critical" if known_total <= crit_g else "low")
        else:
            entry["total_remain_grams"] = None
            entry["level"] = "suspect_low"
            entry["reason"] = "repeated_rfid_dropouts"
        if len(flagged_members) > 1:
            entry["grouped_spool_ids"] = [m["id"] for m in flagged_members]
        reorder_list.append(entry)

    alerts = _build_alerts(enriched, reorder_list, bay_diagnostics)
    reorder_recommendations = _build_reorder_recommendations(groups, suspect_low_ids)
    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "exists": exists,
        "thresholds": {"low_grams": low_g, "critical_grams": crit_g},
        "counts": {
            "critical_or_empty": len(critical_list),
            "low": len(low_list),
            "suspect_low": len(suspect_low_list),
            "ok": len(healthy_list),
            "unknown": len(unknown_list),
            "reorder_needed": len(reorder_list),
            "recommended_reorders": len(reorder_recommendations["required_reorders"]),
            "alerts": len(alerts),
            "unassigned_ams_slots": len(unassigned_slots),
        },
        "critical_spools": [brief(sp) for sp in critical_list],
        "low_spools": [brief(sp) for sp in low_list],
        "suspect_low_spools": [brief(sp) for sp in suspect_low_list],
        "unknown_spools": [brief(sp) for sp in unknown_list],
        "healthy_spools": [brief(sp) for sp in healthy_list],
        "reorder_list": reorder_list,
        "reorder_recommendations": reorder_recommendations,
        "alerts": alerts,
        "already_ordered_low_ids": already_ordered_low_ids,
        "replenished_low_ids": replenished_low_ids,
        "bay_diagnostics": bay_diagnostics,
        "unassigned_slots": unassigned_slots,
    }


def _build_reorder_recommendations(
    groups: Mapping[Tuple[str, str], List[Dict[str, Any]]],
    suspect_low_ids: set[str],
) -> Dict[str, Any]:
    """Compute role-aware reorder recommendations (workhorse 250g vs accent 150g) and 4-roll bulk bundle."""
    required_reorders: List[Dict[str, Any]] = []
    topup_candidates: List[Dict[str, Any]] = []
    verify_first: List[Dict[str, Any]] = []
    covered_catalog_ids: set[str] = set()
    covered_group_keys: set[Tuple[str, str]] = set()
    included_catalog_ids: set[str] = set()

    for gkey, members in sorted(groups.items(), key=lambda kv: kv[0]):
        on_hand_members = [m for m in members if m["status"] == "on_hand"]
        non_ordered_members = [m for m in members if m["status"] != "ordered"]
        has_ordered = any(m["status"] == "ordered" for m in members)
        rep = on_hand_members[0] if on_hand_members else members[0]

        cat_id = rep.get("catalog_id") or (f"bambu_{rep['code']}" if rep.get("code") else None)
        if has_ordered:
            covered_group_keys.add(gkey)
            if cat_id:
                covered_catalog_ids.add(cat_id)
            continue

        total_qty = sum(int(m["qty"]) for m in non_ordered_members)
        has_suspect_low = any(m["id"] in suspect_low_ids for m in on_hand_members)

        known_total = 0.0
        for m in non_ordered_members:
            if m["id"] in suspect_low_ids:
                sw = float(m.get("spool_weight_g") or DEFAULT_SPOOL_WEIGHT_G)
                known_total += max(0, int(m["qty"]) - 1) * sw
            elif m["total_remain_grams"] is not None:
                known_total += float(m["total_remain_grams"])
        known_total = round(known_total, 1)

        has_unflagged_unknown_on_hand = any(
            m["total_remain_grams"] is None and m["id"] not in suspect_low_ids for m in on_hand_members
        )
        has_backup_spool = any(
            m["id"] in suspect_low_ids and int(m["qty"]) > 1 for m in on_hand_members
        )

        role = "workhorse" if str(rep.get("color_family") or "").lower() in WORKHORSE_COLOR_FAMILIES else "accent"
        role_threshold = WORKHORSE_REORDER_GRAMS if role == "workhorse" else ACCENT_REORDER_GRAMS

        base_item = {
            "id": rep["id"],
            "code": rep.get("code"),
            "catalog_id": cat_id,
            "name": rep["name"],
            "hex": rep["hex"],
            "material": rep["material"],
            "color_family": rep.get("color_family"),
            "role": role,
            "recommended_reorder_grams": role_threshold,
            "qty": total_qty,
            "loaded_in_slots": sorted({s for m in members for s in (m.get("loaded_in_slots") or [])}),
            "total_remain_grams": None if (has_suspect_low and known_total == 0.0) or (has_unflagged_unknown_on_hand and known_total == 0.0) else known_total,
            "suspect_low": has_suspect_low,
            "traits": list(rep.get("traits") or []),
        }
        if len(non_ordered_members) > 1:
            base_item["grouped_spool_ids"] = [m["id"] for m in non_ordered_members]

        if has_backup_spool:
            covered_group_keys.add(gkey)
            if cat_id:
                covered_catalog_ids.add(cat_id)
            continue

        if has_suspect_low and not has_unflagged_unknown_on_hand and known_total <= role_threshold:
            item = dict(base_item, priority="required", reason="suspect_low_rfid_dropouts")
            required_reorders.append(item)
            if cat_id:
                included_catalog_ids.add(cat_id)
            continue

        if not on_hand_members:
            item = dict(base_item, priority="required", reason="empty", total_remain_grams=0.0)
            required_reorders.append(item)
            if cat_id:
                included_catalog_ids.add(cat_id)
            continue

        if has_unflagged_unknown_on_hand and known_total <= role_threshold:
            verify_reason = "unknown_remaining_weight" if known_total == 0.0 else "low_known_with_unknown_backup"
            verify_first.append(
                dict(
                    base_item,
                    action="weigh_or_eyeball",
                    reason=verify_reason,
                )
            )
            if cat_id:
                covered_catalog_ids.add(cat_id)
            continue

        if not has_unflagged_unknown_on_hand and known_total <= role_threshold:
            reason = "below_workhorse_threshold" if role == "workhorse" else "below_accent_threshold"
            item = dict(base_item, priority="required", reason=reason)
            required_reorders.append(item)
            if cat_id:
                included_catalog_ids.add(cat_id)
            continue

        if cat_id and (total_qty > 1 or known_total > BULK_TOPUP_MAX_GRAMS or has_unflagged_unknown_on_hand):
            covered_catalog_ids.add(cat_id)

        if not has_unflagged_unknown_on_hand and total_qty <= 1 and known_total <= BULK_TOPUP_MAX_GRAMS:
            topup_candidates.append(
                dict(base_item, priority="topup", reason="low_single_roll_under_350g")
            )

    required_reorders.sort(
        key=lambda x: (
            0 if x["reason"] == "empty" else (1 if x["reason"] == "suspect_low_rfid_dropouts" else 2),
            x["total_remain_grams"] if x["total_remain_grams"] is not None else -1.0,
            x["id"],
        )
    )
    topup_candidates.sort(
        key=lambda x: (x["total_remain_grams"] if x["total_remain_grams"] is not None else 999999.0, x["id"])
    )
    verify_first.sort(key=lambda x: x["id"])

    # Preserve ALL required reorders (never truncate > 4). Only top up to 4 rolls when at least 1 reorder is required.
    bulk_bundle: List[Dict[str, Any]] = list(required_reorders)
    if required_reorders and len(bulk_bundle) < BULK_BUNDLE_TARGET_ROLLS:
        for cand in topup_candidates:
            if len(bulk_bundle) >= BULK_BUNDLE_TARGET_ROLLS:
                break
            bulk_bundle.append(cand)
            if cand.get("catalog_id"):
                included_catalog_ids.add(cand["catalog_id"])
    if required_reorders and len(bulk_bundle) < BULK_BUNDLE_TARGET_ROLLS:
        for core_id in CORE_WORKHORSE_CATALOG_IDS:
            if len(bulk_bundle) >= BULK_BUNDLE_TARGET_ROLLS:
                break
            if core_id in covered_catalog_ids or core_id in included_catalog_ids:
                continue
            cat = SPOOL_CATALOG.get(core_id)
            if not cat:
                continue
            bulk_bundle.append({
                "id": cat["id"],
                "code": cat["code"],
                "catalog_id": cat["id"],
                "name": cat["name"],
                "hex": cat["hex"],
                "material": cat["material"],
                "color_family": cat["color_family"],
                "role": "workhorse",
                "recommended_reorder_grams": WORKHORSE_REORDER_GRAMS,
                "qty": 0,
                "loaded_in_slots": [],
                "total_remain_grams": 0.0,
                "suspect_low": False,
                "traits": list(cat.get("traits") or []),
                "priority": "bundle_filler",
                "reason": "missing_core_workhorse_for_4_roll_discount",
            })
            included_catalog_ids.add(core_id)

    return {
        "role_thresholds": {
            "workhorse_grams": WORKHORSE_REORDER_GRAMS,
            "accent_grams": ACCENT_REORDER_GRAMS,
            "bulk_topup_max_grams": BULK_TOPUP_MAX_GRAMS,
            "bulk_bundle_target_rolls": BULK_BUNDLE_TARGET_ROLLS,
        },
        "required_reorders": required_reorders,
        "bulk_bundle_suggestions": bulk_bundle,
        "bulk_bundle_roll_count": len(bulk_bundle),
        "verify_first": verify_first,
    }


def cmd_recommend_reorder(args: argparse.Namespace) -> Dict[str, Any]:
    """Role-aware reorder recommendations (workhorse 250g vs accent 150g) and 4-roll bulk bundle."""
    low_res = cmd_low(args)
    recs = low_res["reorder_recommendations"]
    return {
        "verdict": "OK",
        "inventory_path": low_res["inventory_path"],
        "exists": low_res["exists"],
        "role_thresholds": recs["role_thresholds"],
        "required_reorders": recs["required_reorders"],
        "bulk_bundle_suggestions": recs["bulk_bundle_suggestions"],
        "bulk_bundle_roll_count": recs["bulk_bundle_roll_count"],
        "verify_first": recs["verify_first"],
        "already_ordered_low_ids": low_res["already_ordered_low_ids"],
        "replenished_low_ids": low_res["replenished_low_ids"],
    }


def _extract_3mf_slot_usage_with_meta(
    sliced_3mf: Path,
    plate_index: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], str, List[str]]:
    """Extract per-slot filament grams (reconciled against plate G-code), hex, and material."""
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

    try:
        plate_elem, resolved_plate = bambu_preflight._select_plate_from_xml(root, plate_index=plate_index)
    except ValueError as exc:
        raise SpoolError(str(exc)) from exc

    # Preserve color & material for ALL declared slots (including 0.0g records) BEFORE filtering
    # so any slot promoted from 0.0g by G-code reconciliation retains its exact hex & material.
    meta_info: Dict[int, Dict[str, Any]] = {}
    meta_grams: Dict[int, float] = {}
    for elem in plate_elem.findall("filament"):
        raw_id = elem.attrib.get("id", "").strip()
        if not raw_id.isdigit():
            continue
        slot_id = int(raw_id)
        if slot_id <= 0:
            continue
        try:
            used_g = float(elem.attrib.get("used_g", "0") or 0.0)
        except ValueError:
            used_g = 0.0
        if not math.isfinite(used_g) or used_g < 0.0:
            used_g = 0.0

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

        if slot_id not in meta_info:
            meta_info[slot_id] = {"hex": norm_col, "material": mat}
        else:
            if not meta_info[slot_id].get("hex") and norm_col:
                meta_info[slot_id]["hex"] = norm_col
            if meta_info[slot_id].get("material") == "PLA" and mat != "PLA":
                meta_info[slot_id]["material"] = mat

        if used_g > 0.0:
            meta_grams[slot_id] = round(meta_grams.get(slot_id, 0.0) + used_g, 2)

    gcode_res = bambu_preflight.extract_gcode_grams_from_3mf(sliced_3mf, plate_index=resolved_plate)
    reconciled = bambu_preflight.reconcile_slot_grams(meta_grams, gcode_res, plate_index=resolved_plate)

    out: List[Dict[str, Any]] = []
    for slot_id in sorted(reconciled.grams):
        grams = round(float(reconciled.grams[slot_id]), 2)
        if grams <= 0.0:
            continue
        info = meta_info.get(slot_id)
        if info is None:
            norm_col = None
            if 1 <= slot_id <= len(proj_colors):
                try:
                    norm_col = normalize_hex(proj_colors[slot_id - 1])
                except SpoolError:
                    norm_col = None
            mat = proj_types[slot_id - 1].strip() if 1 <= slot_id <= len(proj_types) and proj_types[slot_id - 1] else "PLA"
            info = {"hex": norm_col, "material": mat or "PLA"}
        out.append({
            "slot": slot_id,
            "used_g": grams,
            "hex": info["hex"],
            "material": info["material"],
            "gram_source": reconciled.source,
        })

    if not out:
        raise SpoolError(f"No positive filament usage found in Metadata/slice_info.config of {sliced_3mf.name}.")
    return out, reconciled.source, list(reconciled.warnings)


def _extract_3mf_slot_usage(sliced_3mf: Path, plate_index: Optional[int] = None) -> List[Dict[str, Any]]:
    """Extract per-slot filament grams, color hex, and material from a sliced .gcode.3mf."""
    usages, _, _ = _extract_3mf_slot_usage_with_meta(sliced_3mf, plate_index=plate_index)
    return usages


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
    job_key = (getattr(args, "job_key", None) or "").strip() or None
    inv_path = Path(args.file) if args.file else default_inventory_path()
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host, printer=getattr(args, "printer", None))
    today_iso = _today_iso()

    deducted: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    low_after_ids: List[str] = []

    with _inventory_lock(inv_path):
        data, exists = load_inventory(inv_path)
        if not exists:
            raise SpoolError(f"Spool inventory not found at {inv_path}.")
        if job_key and job_key in set(data.get("logged_jobs") or []):
            return {
                "verdict": "OK",
                "inventory_path": str(inv_path),
                "dry_run": bool(args.dry_run),
                "already_logged": True,
                "job_key": job_key,
                "deducted": [],
                "skipped": [],
                "low_spool_ids": [],
            }
        working = copy.deepcopy(data) if args.dry_run else data
        spools = working["spools"]
        printer_id = getattr(args, "printer_id", None)
        bay_state = _bay_state(working, printer_id)
        logged_job_slots = dict(working.get("logged_job_slots") or {})
        prev_done_slots = set(logged_job_slots.get(job_key) or []) if job_key else set()
        already_logged_slots: List[int] = []

        # Resolve live AMS bays (honoring pinned bay overrides and bay memory)
        resolved_by_slot_num: Dict[int, Dict[str, Any]] = {}
        if ams_status is not None:
            tmp_enriched = [_enrich_spool(sp, low_grams=low_g, critical_grams=crit_g) for sp in spools]
            resolved_views, _, _, _ = _resolve_ams_state(
                tmp_enriched,
                bay_state=bay_state,
                allow_manual_match=printer_id is None,
                ams_status=ams_status,
                low_grams=low_g,
                critical_grams=crit_g,
            )
            resolved_by_slot_num = {int(lv["slot"]): lv for lv in resolved_views}

        only_manual_slots = bool(getattr(args, "only_manual_slots", False))
        plate_idx = getattr(args, "plate", None)
        gram_source: Optional[str] = None
        reconcile_warnings: List[str] = []

        if args.id:
            target = _find_spool(spools, args.id)
            if target is None:
                raise SpoolError(f"Spool {args.id!r} not found in {inv_path}.")
            if only_manual_slots and target.get("remain_source") == "rfid":
                skipped.append({
                    "spool_id": target["id"],
                    "used_g": round(float(args.grams), 2),
                    "reason": "rfid_tracked_spool",
                })
            else:
                rec = _deduct_grams_in_place(target, float(args.grams), bool(args.assume_full), today_iso)
                enr = _enrich_spool(target, low_grams=low_g, critical_grams=crit_g)
                rec["level"] = enr["level"]
                deducted.append(rec)
                if enr["is_low"]:
                    low_after_ids.append(target["id"])
        else:
            slot_usages, gram_source, reconcile_warnings = _extract_3mf_slot_usage_with_meta(
                Path(args.from_3mf).expanduser().resolve(),
                plate_index=plate_idx,
            )
            for su in slot_usages:
                slot_num = su["slot"]
                if job_key and slot_num in prev_done_slots:
                    already_logged_slots.append(slot_num)
                    continue
                live_slot = resolved_by_slot_num.get(slot_num)
                if only_manual_slots and live_slot is not None and bool(live_slot.get("rfid_verified")):
                    skipped.append({
                        "slot": slot_num,
                        "spool_id": live_slot.get("spool_id"),
                        "used_g": su["used_g"],
                        "reason": "rfid_tracked_slot",
                    })
                    continue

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
                    # 2. If AMS status is provided, verify the resolved bay's color & material match the archive
                    query_slot: Optional[Dict[str, Any]] = None
                    if live_slot is not None:
                        is_pinned = live_slot.get("resolution_source") == "pinned"
                        if su["hex"] is None:
                            color_ok = True
                        elif _rgb_dist(su["hex"], live_slot["hex"]) <= 18.0:
                            color_ok = True
                        elif is_pinned:
                            # Pinned overrides allow same color family (e.g. slicer #FF6A13 Orange -> pinned Pumpkin Orange #FF9016)
                            su_fam = _hex_color_family(su["hex"])
                            pin_fam = _hex_color_family(live_slot["hex"])
                            color_ok = bool(su_fam and pin_fam and su_fam == pin_fam)
                        else:
                            color_ok = False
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
                        # Only bypass ambiguity checks when bay identity comes from strong evidence
                        # (explicit pin, saved bay memory, or exact physical RFID UUID match).
                        strong_identity = (
                            live_slot.get("resolution_source") in ("pinned", "bay_memory")
                            or bool(live_slot.get("matched_by_uuid"))
                        )
                        if strong_identity and live_slot.get("spool_id"):
                            matched = _find_spool(spools, live_slot["spool_id"])
                        else:
                            query_slot = live_slot
                    elif su["hex"]:
                        query_slot = {"hex": su["hex"], "material": su["material"]}

                    if matched is None:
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

                if only_manual_slots and matched.get("remain_source") == "rfid":
                    skipped.append({
                        "slot": slot_num,
                        "spool_id": matched["id"],
                        "used_g": su["used_g"],
                        "reason": "rfid_tracked_spool",
                    })
                    continue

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

        retryable_skipped = [
            s for s in skipped if s.get("reason") not in ("rfid_tracked_slot", "rfid_tracked_spool")
        ]
        if not args.dry_run and deducted:
            if job_key:
                if not retryable_skipped:
                    logged = list(working.get("logged_jobs") or [])
                    if job_key not in logged:
                        logged.append(job_key)
                    working["logged_jobs"] = logged
                    logged_job_slots.pop(job_key, None)
                else:
                    done_now = sorted(prev_done_slots | {int(r["slot"]) for r in deducted if r.get("slot") is not None})
                    if done_now:
                        logged_job_slots[job_key] = done_now
                if logged_job_slots:
                    working["logged_job_slots"] = logged_job_slots
                else:
                    working.pop("logged_job_slots", None)
            save_inventory(inv_path, working)

    result_out: Dict[str, Any] = {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "dry_run": bool(args.dry_run),
        "already_logged": False,
        "already_logged_slots": already_logged_slots,
        "job_key": job_key,
        "deducted": deducted,
        "skipped": skipped,
        "low_spool_ids": low_after_ids,
    }
    if gram_source is not None:
        result_out["gram_source"] = gram_source
    if reconcile_warnings:
        result_out["warnings"] = reconcile_warnings
    return result_out


def _resolve_bambu_cli_path(cli_override: Optional[str] = None) -> Path:
    candidates: List[Path] = []
    if cli_override:
        candidates.append(Path(cli_override).expanduser())
    env_path = os.environ.get("BAMBU_CLI_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path).expanduser())
    candidates.extend([
        Path.home() / "printing-press" / "library" / "bambu" / "bambu",
        Path("/usr/local/bin/bambu"),
        Path("/opt/homebrew/bin/bambu"),
    ])
    for cand in candidates:
        if cand.is_file() and os.access(str(cand), os.X_OK):
            return cand
    raise SpoolError(
        "bambu CLI not found for history reconciliation. Pass --bambu-cli <path> or --snapshots-json <file>."
    )


def _run_bambu_sql(cli_path: Path, query: str) -> List[Dict[str, Any]]:
    proc = subprocess.run(
        [str(cli_path), "sql", "--agent", "--query", query],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise SpoolError(f"bambu sql failed: {(proc.stderr or proc.stdout).strip()}")
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise SpoolError(f"Could not parse bambu sql JSON output: {exc}") from exc
    return list((payload.get("results") or {}).get("rows") or [])


def _load_history_from_bambu_sql(cli_path: Path, load_jobs: bool = False) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    id_rows = _run_bambu_sql(cli_path, "SELECT id FROM bambu_snapshots ORDER BY id ASC")
    ids = [int(r["id"]) for r in id_rows if r.get("id") is not None]
    snapshots: List[Dict[str, Any]] = []
    batch_size = 3
    idx = 0
    while idx < len(ids):
        chunk = ids[idx:idx + batch_size]
        in_clause = ",".join(str(x) for x in chunk)
        try:
            rows = _run_bambu_sql(
                cli_path,
                f"SELECT id, observed_at, state, data FROM bambu_snapshots WHERE id IN ({in_clause}) ORDER BY id ASC",
            )
            snapshots.extend(rows)
            idx += len(chunk)
        except SpoolError:
            if batch_size > 1:
                batch_size = 1
            else:
                raise
    jobs: List[Dict[str, Any]] = []
    if load_jobs:
        jobs = _run_bambu_sql(
            cli_path,
            "SELECT job_key, name, file, started_at, finished_at, outcome, weight_grams FROM bambu_jobs ORDER BY sort_started_at ASC",
        )
    return snapshots, jobs


def _parse_snapshot_trays(snap: Dict[str, Any]) -> Tuple[str, str, List[Dict[str, Any]]]:
    """Normalize one historical snapshot (raw bambu_snapshots row or pre-normalized ams_slots) into bay records."""
    observed_at = str(snap.get("observed_at") or "")
    raw_data = snap.get("data")
    if isinstance(raw_data, str):
        try:
            parsed_data = json.loads(raw_data)
        except json.JSONDecodeError:
            parsed_data = {}
    elif isinstance(raw_data, dict):
        parsed_data = raw_data
    else:
        parsed_data = snap

    job_name = str(
        parsed_data.get("subtask_name")
        or parsed_data.get("job_name")
        or (parsed_data.get("job") or {}).get("name")
        or snap.get("job_name")
        or ""
    ).strip()

    # Pre-normalized format (ams_slots list)
    if isinstance(parsed_data.get("ams_slots"), list):
        trays_out: List[Dict[str, Any]] = []
        for idx, slot in enumerate(parsed_data["ams_slots"], start=1):
            if not isinstance(slot, dict):
                continue
            slot_num = int(slot.get("slot") or idx)
            label = str(slot.get("label") or _slot_label_for_index(slot_num)).upper()
            present = bool(slot.get("present", False))
            state = int(slot.get("state") or 0)
            raw_hex = str(slot.get("hex") or "").strip()
            sub = str(slot.get("sub_brand") or "").strip()
            ttype = str(slot.get("type") or "").strip()
            mat = sub or ttype
            rfid_tag_uid = _clean_rfid_id(slot.get("rfid_tag_uid") or slot.get("tag_uid"))
            rfid_uuid = _clean_rfid_id(slot.get("rfid_uuid") or slot.get("tray_uuid"))
            tray_id_name = str(slot.get("tray_id_name") or "").strip() or None
            raw_tag_supplied = "tag_uid" in slot and slot.get("tag_uid") is not None
            raw_uuid_supplied = "tray_uuid" in slot and slot.get("tray_uuid") is not None
            if raw_tag_supplied:
                if not rfid_tag_uid:
                    rfid_uuid = None
                    tray_id_name = None
                rfid_verified = bool(present and mat and rfid_tag_uid)
            elif raw_uuid_supplied:
                rfid_verified = bool(present and mat and (rfid_uuid or tray_id_name))
            else:
                rfid_verified = bool(slot.get("rfid_verified", False))
            norm_hex = None
            if raw_hex:
                stripped_hex = raw_hex.lstrip("#").upper()
                if not (len(stripped_hex) == 8 and stripped_hex[6:] == "00"):
                    try:
                        norm_hex = normalize_hex(raw_hex)
                    except SpoolError:
                        norm_hex = None
            remain_g = None
            if not slot.get("remain_unknown") and slot.get("remain_grams") is not None:
                try:
                    rv = float(slot["remain_grams"])
                    if math.isfinite(rv) and rv >= 0:
                        remain_g = round(rv, 1)
                except (TypeError, ValueError):
                    remain_g = None
            if not present and state not in (9, 25):
                mode = "empty"
            elif (
                bool(slot.get("needs_manual_assignment"))
                or slot.get("slot_assignment_source") == "unassigned"
                or not mat
                or not norm_hex
                or state in (9, 25)
            ):
                mode = "dropped_blank"
            elif rfid_verified:
                mode = "rfid"
            else:
                mode = "manual"
            trays_out.append({
                "label": label,
                "slot": slot_num,
                "mode": mode,
                "hex": norm_hex,
                "material": mat or None,
                "remain_grams": remain_g,
                "rfid_uuid": rfid_uuid,
                "rfid_tag_uid": rfid_tag_uid,
                "tray_id_name": tray_id_name,
                "state": state,
            })
        return observed_at, job_name, trays_out

    # Raw MQTT format (raw.ams.ams[*].tray), reusing preflight's regular + AMS HT unit rules
    raw_mqtt = parsed_data.get("raw") if isinstance(parsed_data.get("raw"), dict) else parsed_data
    ams_root = raw_mqtt.get("ams") if isinstance(raw_mqtt.get("ams"), dict) else {}
    if isinstance(ams_root.get("ams"), dict):
        ams_root = ams_root["ams"]
    units = ams_root.get("ams") if isinstance(ams_root.get("ams"), list) else []
    exist_mask: Optional[int] = None
    raw_exist = str(ams_root.get("tray_exist_bits") or "").strip()
    if raw_exist:
        try:
            exist_mask = int(raw_exist, 16)
        except ValueError:
            exist_mask = None

    decoded_units: List[Tuple[int, bool, str, Dict[str, Any]]] = []
    for u_pos, unit in enumerate(units):
        if not isinstance(unit, dict):
            continue
        try:
            ams_id = int(unit.get("id", u_pos))
        except (TypeError, ValueError):
            ams_id = u_pos
        type_code = 0
        raw_info = str(unit.get("info") or "").strip()
        if raw_info:
            try:
                type_code = int(raw_info, 16) & 0xF
            except ValueError:
                type_code = 0
        if type_code not in AMS_TYPE_NAMES:
            type_code = AMS_HT_TYPE if ams_id >= AMS_HT_FIRST_ID else 0
        is_ht = type_code == AMS_HT_TYPE
        ams_type = AMS_TYPE_NAMES.get(type_code, "ams")
        decoded_units.append((ams_id, is_ht, ams_type, unit))

    regular_units = sorted((u for u in decoded_units if not u[1]), key=lambda u: u[0])
    ht_units = sorted((u for u in decoded_units if u[1]), key=lambda u: u[0])
    ht_first_slot = 4 * (max((u[0] for u in regular_units), default=-1) + 1) + 1

    trays_out = []
    for ams_id, is_ht, ams_type, unit in regular_units + ht_units:
        ht_index = max(ams_id - AMS_HT_FIRST_ID, 0) if is_ht else 0
        unit_label = f"HT-{chr(ord('A') + max(ht_index, 0))}" if is_ht else chr(ord("A") + max(ams_id, 0))
        for t_idx, tray in enumerate(unit.get("tray") or []):
            if not isinstance(tray, dict):
                continue
            try:
                tray_id = int(tray.get("id", t_idx))
            except (TypeError, ValueError):
                tray_id = t_idx
            if is_ht:
                slot_num = ht_first_slot + ht_index + tray_id
                bit_index = AMS_HT_EXIST_BIT_BASE + ht_index + tray_id
                label = unit_label
            else:
                slot_num = ams_id * 4 + tray_id + 1
                bit_index = ams_id * 4 + tray_id
                label = f"{unit_label}{tray_id + 1}"
            bit = 1 << bit_index if tray_id >= 0 else 0
            try:
                state = int(tray.get("state") or 0)
            except (TypeError, ValueError):
                state = 0
            tray_type = str(tray.get("tray_type") or "").strip()
            sub_brand = str(tray.get("tray_sub_brands") or "").strip()
            mat = sub_brand or tray_type
            raw_hex = str(tray.get("tray_color") or "").strip()
            norm_hex = None
            if raw_hex:
                stripped_hex = raw_hex.lstrip("#").upper()
                if not (len(stripped_hex) == 8 and stripped_hex[6:] == "00"):
                    try:
                        norm_hex = normalize_hex(raw_hex)
                    except SpoolError:
                        norm_hex = None
            raw_tag_supplied = "tag_uid" in tray and tray.get("tag_uid") is not None
            rfid_tag_uid = _clean_rfid_id(tray.get("tag_uid"))
            rfid_uuid = _clean_rfid_id(tray.get("tray_uuid"))
            tray_id_name = str(tray.get("tray_id_name") or "").strip() or None
            present = bool(exist_mask & bit) if exist_mask is not None else (state in ACTIVE_TRAY_STATES or bool(tray_type))
            remain_raw = tray.get("remain")
            remain_g = None
            if remain_raw is not None:
                try:
                    rp = int(remain_raw)
                    if rp >= 0:
                        raw_wt = tray.get("tray_weight")
                        has_raw_wt = "tray_weight" in tray and raw_wt not in (None, "")
                        wt = float(raw_wt) if has_raw_wt else DEFAULT_SPOOL_WEIGHT_G
                        if wt > 0:
                            remain_g = round(wt * float(rp) / 100.0, 1)
                except (TypeError, ValueError):
                    remain_g = None
            if raw_tag_supplied:
                if not rfid_tag_uid:
                    rfid_uuid = None
                    tray_id_name = None
                has_rfid = bool(present and mat and norm_hex and rfid_tag_uid)
            else:
                has_rfid = bool(present and mat and norm_hex and (rfid_uuid or tray_id_name))
            tray_ready = (state in ACTIVE_TRAY_STATES) or (ams_type == "ams_lite" and bool(present and mat and norm_hex))
            if state in (9, 25) or (present and (not mat or not norm_hex or not tray_ready)):
                mode = "dropped_blank"
            elif not present:
                mode = "empty"
            elif has_rfid:
                mode = "rfid"
            else:
                mode = "manual"
            trays_out.append({
                "label": label,
                "slot": slot_num,
                "mode": mode,
                "hex": norm_hex,
                "material": mat or None,
                "remain_grams": remain_g,
                "rfid_uuid": rfid_uuid,
                "rfid_tag_uid": rfid_tag_uid,
                "tray_id_name": tray_id_name,
                "state": state,
            })

    # External spools (vir_slot on dual-nozzle, vt_tray on single-nozzle) follow AMS and AMS HT slots.
    next_ext_slot = max([t["slot"] for t in trays_out] + [ht_first_slot - 1 + len(ht_units)]) + 1
    for spool in bambu_preflight._external_spools(raw_mqtt):
        vid = spool["_vir_id"]
        is_dual_ext = spool.get("_source") == "vir_slot"
        label = ("EXT-L" if vid == 254 else "EXT-R") if is_dual_ext else "EXT"
        try:
            state = int(spool.get("state") or 0)
        except (TypeError, ValueError):
            state = 0
        tray_type = str(spool.get("tray_type") or "").strip()
        sub_brand = str(spool.get("tray_sub_brands") or "").strip()
        mat = sub_brand or tray_type
        raw_hex = str(spool.get("tray_color") or "").strip()
        norm_hex = None
        if raw_hex:
            stripped_hex = raw_hex.lstrip("#").upper()
            if not (len(stripped_hex) == 8 and stripped_hex[6:] == "00"):
                try:
                    norm_hex = normalize_hex(raw_hex)
                except SpoolError:
                    norm_hex = None
        present = bool(tray_type)
        rfid_tag_uid = _clean_rfid_id(spool.get("tag_uid"))
        remain_g = None
        remain_raw = spool.get("remain")
        raw_wt = spool.get("tray_weight")
        has_raw_wt = "tray_weight" in spool and raw_wt not in (None, "")
        if remain_raw is not None and has_raw_wt:
            try:
                rp = int(remain_raw)
                wt = float(raw_wt)
                if rp >= 0 and wt > 0:
                    remain_g = round(wt * float(rp) / 100.0, 1)
            except (TypeError, ValueError):
                remain_g = None
        ready = bool(present and tray_type and norm_hex and state not in (9, 25))
        if not present and state not in (9, 25):
            mode = "empty"
        elif not ready:
            mode = "dropped_blank"
        elif rfid_tag_uid:
            mode = "rfid"
        else:
            mode = "manual"
        trays_out.append({
            "label": label,
            "slot": next_ext_slot,
            "mode": mode,
            "hex": norm_hex,
            "material": mat or None,
            "remain_grams": remain_g,
            "rfid_uuid": None,
            "rfid_tag_uid": rfid_tag_uid if ready else None,
            "tray_id_name": None,
            "state": state,
        })
        next_ext_slot += 1
    return observed_at, job_name, trays_out


def _norm_job_token(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _match_3mf_for_job(
    jtok: str,
    indexed_3mfs: Sequence[Tuple[str, float, Path]],
) -> Tuple[Optional[Path], Optional[str]]:
    """Match a normalized job name to a sliced .gcode.3mf, preferring exact matches and rejecting ambiguous loose ties."""
    if not jtok:
        return None, None
    # Tier 1: Exact normalized stem match
    exact = [(mtime, path) for tok, mtime, path in indexed_3mfs if tok == jtok]
    if exact:
        exact.sort(key=lambda item: item[0], reverse=True)
        return exact[0][1], "exact"

    # Tier 2: Archive stem is contained inside Bambu's extended job name (prefer prefix, then longest stem)
    sub = [
        (1 if jtok.startswith(tok) else 0, len(tok), mtime, tok, path)
        for tok, mtime, path in indexed_3mfs
        if len(tok) >= 4 and tok in jtok
    ]
    if sub:
        sub.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        top_prefix, top_len = sub[0][0], sub[0][1]
        distinct_top_stems = {item[3] for item in sub if item[0] == top_prefix and item[1] == top_len}
        if len(distinct_top_stems) > 1:
            return None, "ambiguous_3mf_match"
        return sub[0][4], "prefix" if top_prefix else "substring"

    # Tier 3: Job name is shorter than archive stem -> only accept if a single distinct stem matches cleanly
    sup = [(len(tok), mtime, tok, path) for tok, mtime, path in indexed_3mfs if len(jtok) >= 4 and jtok in tok]
    if sup:
        distinct_stems = {item[2] for item in sup}
        if len(distinct_stems) > 1:
            return None, "ambiguous_3mf_match"
        sup.sort(key=lambda item: item[1], reverse=True)
        return sup[0][3], "superset"
    return None, None


def cmd_reconcile_history(args: argparse.Namespace) -> Dict[str, Any]:
    """Walk historical Bambu AMS snapshots to recover RFID UUIDs, detect roller/RFID dropouts, and flag suspect-low spools."""
    low_g, crit_g = _validate_thresholds(args.low_grams, args.critical_grams)
    inv_path = Path(args.file) if args.file else default_inventory_path()
    scan_dir = Path(args.scan_3mf_dir).expanduser().resolve() if args.scan_3mf_dir else None
    if scan_dir is not None and not scan_dir.is_dir():
        raise SpoolError(f"--scan-3mf-dir directory not found: {scan_dir}")

    if args.snapshots_json:
        sp_path = Path(args.snapshots_json).expanduser().resolve()
        if not sp_path.is_file():
            raise SpoolError(f"Snapshots JSON file not found: {sp_path}")
        try:
            raw_payload = json.loads(sp_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise SpoolError(f"Invalid JSON in {sp_path}: {exc}") from exc
        if isinstance(raw_payload, list):
            snapshots, jobs = raw_payload, []
        elif isinstance(raw_payload, dict):
            snapshots = list(raw_payload.get("snapshots") or [])
            jobs = list(raw_payload.get("jobs") or [])
        else:
            raise SpoolError(f"Snapshots JSON {sp_path} must be a list or object with 'snapshots'.")
    else:
        cli_path = _resolve_bambu_cli_path(args.bambu_cli)
        snapshots, jobs = _load_history_from_bambu_sql(cli_path, load_jobs=scan_dir is not None)

    today_iso = _today_iso()
    with _inventory_lock(inv_path):
        data, exists = load_inventory(inv_path)
        if not exists:
            raise SpoolError(f"Spool inventory not found at {inv_path}. Run 'add' or 'sync-ams' first.")
        working = copy.deepcopy(data) if args.dry_run else data
        spools = working["spools"]
        printer_id = getattr(args, "printer_id", None)
        bay_state = _bay_state(working, printer_id, create=True)
        by_id = {sp["id"]: sp for sp in spools}

        # Track dropouts and replacements per physical spool key (RFID UUID or bay-scoped fallback)
        # so two same-color spools seated in different bays never erase each other's dropout history.
        bay_tracker: Dict[str, Dict[str, Any]] = {}
        bay_last_rfid_phys: Dict[str, Dict[str, Any]] = {}
        phys_dropouts: Dict[str, int] = {}
        phys_last_mode: Dict[str, str] = {}
        phys_spool_id: Dict[str, str] = {}
        retired_phys_keys: set[str] = set()
        spool_min_rfid: Dict[str, float] = {}
        spool_last_rfid: Dict[str, float] = {}
        dropout_incidents: List[Dict[str, Any]] = []
        discovered_uuids: Dict[str, List[str]] = {}
        job_slot_labels: Dict[str, Dict[int, set[str]]] = {}
        all_slot_labels: Dict[int, set[str]] = {}

        for snap in snapshots:
            observed_at, job_name, trays = _parse_snapshot_trays(snap)
            snap_jtok = _norm_job_token(job_name)
            for tr in trays:
                if tr.get("slot") is not None and tr.get("label"):
                    s_idx = int(tr["slot"])
                    s_lbl = str(tr["label"]).upper()
                    all_slot_labels.setdefault(s_idx, set()).add(s_lbl)
                    if snap_jtok:
                        job_slot_labels.setdefault(snap_jtok, {}).setdefault(s_idx, set()).add(s_lbl)
            snap_present_uuids = {tr["rfid_uuid"] for tr in trays if tr.get("mode") == "rfid" and tr.get("rfid_uuid")}
            for tr in trays:
                label = tr["label"]
                mode = tr["mode"]
                prev = bay_tracker.get(label) or {}

                if mode == "rfid":
                    query = {
                        "hex": tr["hex"],
                        "material": tr["material"] or "PLA",
                        "rfid_uuid": tr["rfid_uuid"],
                    }
                    matched = _match_slot_to_spool(query, spools)
                    if matched is not None:
                        sid = matched["id"]
                        phys_key = f"uuid:{tr['rfid_uuid']}" if tr["rfid_uuid"] else f"bay:{label}:{sid}"
                        if tr["rfid_uuid"]:
                            _record_rfid_uuid(matched, tr["rfid_uuid"])
                            discovered_uuids.setdefault(sid, [])
                            if tr["rfid_uuid"] not in discovered_uuids[sid]:
                                discovered_uuids[sid].append(tr["rfid_uuid"])
                        # A physical RFID spool moved to this bay is no longer pending replacement in an old bay.
                        if tr["rfid_uuid"]:
                            for other_lbl in list(bay_last_rfid_phys):
                                if other_lbl != label and bay_last_rfid_phys[other_lbl].get("phys_key") == phys_key:
                                    del bay_last_rfid_phys[other_lbl]
                        # Retire the previous physical spool ONLY when replaced in the SAME bay (including across
                        # an intermediate empty-bay snapshot) by a DIFFERENT healthy physical spool of the same
                        # record, provided no other occupied bay still tracks the old physical spool.
                        prior_bay_rfid = bay_last_rfid_phys.get(label) or {}
                        prev_phys = prior_bay_rfid.get("phys_key")
                        prev_uuid = prior_bay_rfid.get("rfid_uuid")
                        other_bay_tracks_prev = bool(
                            prev_phys
                            and any(
                                other_lbl != label
                                and trk.get("phys_key") == prev_phys
                                and trk.get("mode") in ("rfid", "dropped_blank", "dropped_manual")
                                for other_lbl, trk in bay_tracker.items()
                            )
                        )
                        if (
                            prior_bay_rfid.get("spool_id") == sid
                            and prev_phys
                            and prev_phys != phys_key
                            and tr["rfid_uuid"]
                            and tr["remain_grams"] is not None
                            and tr["remain_grams"] > low_g
                            and (not prev_uuid or prev_uuid not in snap_present_uuids)
                            and not other_bay_tracks_prev
                        ):
                            retired_phys_keys.add(prev_phys)
                        bay_last_rfid_phys[label] = {
                            "spool_id": sid,
                            "phys_key": phys_key,
                            "rfid_uuid": tr["rfid_uuid"],
                        }
                        retired_phys_keys.discard(phys_key)
                        phys_spool_id[phys_key] = sid
                        phys_last_mode[phys_key] = "rfid"
                        if tr["remain_grams"] is not None:
                            spool_last_rfid[sid] = tr["remain_grams"]
                            if sid not in spool_min_rfid or tr["remain_grams"] < spool_min_rfid[sid]:
                                spool_min_rfid[sid] = tr["remain_grams"]
                        bay_tracker[label] = {
                            "mode": "rfid",
                            "spool_id": sid,
                            "phys_key": phys_key,
                            "rfid_uuid": tr["rfid_uuid"],
                            "rfid_tag_uid": tr["rfid_tag_uid"],
                            "tray_id_name": tr["tray_id_name"],
                            "last_remain_grams": tr["remain_grams"],
                            "observed_at": observed_at,
                        }
                    else:
                        bay_tracker[label] = {"mode": "rfid_untracked", "observed_at": observed_at}
                elif mode == "dropped_blank":
                    if prev.get("mode") == "rfid" and prev.get("spool_id"):
                        sid = prev["spool_id"]
                        phys_key = prev.get("phys_key") or f"bay:{label}:{sid}"
                        phys_spool_id[phys_key] = sid
                        phys_dropouts[phys_key] = phys_dropouts.get(phys_key, 0) + 1
                        phys_last_mode[phys_key] = "dropped_blank"
                        dropout_incidents.append({
                            "observed_at": observed_at,
                            "slot": label,
                            "spool_id": sid,
                            "kind": "roller_dropout",
                            "job": job_name or None,
                            "prev_remain_grams": prev.get("last_remain_grams"),
                        })
                        bay_tracker[label] = {**prev, "mode": "dropped_blank", "observed_at": observed_at}
                elif mode == "manual":
                    prev_sid = prev.get("spool_id")
                    prev_sp = by_id.get(prev_sid) if prev_sid else None
                    same_spool_manual = (
                        prev_sp is not None
                        and tr["hex"] is not None
                        and _rgb_dist(tr["hex"], prev_sp["hex"]) <= 18.0
                        and _materials_compatible(tr["material"] or "PLA", prev_sp.get("material", "PLA"))
                    )
                    if same_spool_manual and prev.get("mode") == "rfid":
                        phys_key = prev.get("phys_key") or f"bay:{label}:{prev_sid}"
                        phys_spool_id[phys_key] = prev_sid
                        phys_dropouts[phys_key] = phys_dropouts.get(phys_key, 0) + 1
                        phys_last_mode[phys_key] = "dropped_manual"
                        dropout_incidents.append({
                            "observed_at": observed_at,
                            "slot": label,
                            "spool_id": prev_sid,
                            "kind": "rfid_lost_manual",
                            "job": job_name or None,
                            "prev_remain_grams": prev.get("last_remain_grams"),
                        })
                        bay_tracker[label] = {**prev, "mode": "dropped_manual", "observed_at": observed_at}
                    elif same_spool_manual and prev.get("mode") in ("dropped_blank", "dropped_manual"):
                        phys_key = prev.get("phys_key") or f"bay:{label}:{prev_sid}"
                        phys_last_mode[phys_key] = "dropped_manual"
                        bay_tracker[label] = {**prev, "mode": "dropped_manual", "observed_at": observed_at}
                    else:
                        bay_tracker[label] = {"mode": "manual_swapped", "observed_at": observed_at}
                elif mode == "empty":
                    bay_tracker[label] = {"mode": "empty", "observed_at": observed_at}

        # Aggregate active (non-retired) physical spools back to inventory records
        active_phys_by_spool: Dict[str, List[str]] = {}
        retired_by_spool: Dict[str, List[str]] = {}
        for pkey, sid in phys_spool_id.items():
            if pkey in retired_phys_keys:
                retired_by_spool.setdefault(sid, []).append(pkey)
            else:
                active_phys_by_spool.setdefault(sid, []).append(pkey)

        spool_dropouts: Dict[str, int] = {}
        flagged_suspect_low: List[str] = []
        for sid, pkeys in sorted(active_phys_by_spool.items()):
            sp = by_id.get(sid)
            if sp is None:
                continue
            max_active_drops = max((phys_dropouts.get(pk, 0) for pk in pkeys), default=0)
            has_bouncing_active = any(
                phys_dropouts.get(pk, 0) >= SUSPECT_LOW_DROPOUT_THRESHOLD
                and phys_last_mode.get(pk) in ("dropped_blank", "dropped_manual")
                for pk in pkeys
            )
            if max_active_drops > 0:
                spool_dropouts[sid] = max_active_drops
                sp["rfid_dropout_count"] = max(int(sp.get("rfid_dropout_count") or 0), max_active_drops)
            elif retired_by_spool.get(sid):
                # Every previously bouncing spool for this record was physically replaced by a fresh healthy spool
                sp["suspect_low"] = False
                sp["rfid_dropout_count"] = 0

            saved_rg = sp.get("remain_grams")
            saved_is_manual_healthy = (
                sp.get("remain_source") == "manual" and saved_rg is not None and float(saved_rg) > low_g
            )
            if has_bouncing_active and not saved_is_manual_healthy:
                sp["suspect_low"] = True
                flagged_suspect_low.append(sid)

        # Update non-pinned bay_state entries; clear stale memory when final snapshot shows bay empty or swapped
        for label, trk in bay_tracker.items():
            existing_bs = dict(bay_state.get(label) or {})
            if existing_bs.get("pinned"):
                continue
            if trk.get("spool_id"):
                existing_bs["spool_id"] = trk["spool_id"]
                existing_bs["last_state"] = trk["mode"]
                if trk.get("rfid_uuid"):
                    existing_bs["rfid_uuid"] = trk["rfid_uuid"]
                if trk.get("rfid_tag_uid"):
                    existing_bs["rfid_tag_uid"] = trk["rfid_tag_uid"]
                if trk.get("tray_id_name"):
                    existing_bs["tray_id_name"] = trk["tray_id_name"]
                if trk.get("last_remain_grams") is not None:
                    existing_bs["last_rfid_remain_grams"] = trk["last_remain_grams"]
                pk = trk.get("phys_key")
                pk_drops = phys_dropouts.get(pk, 0) if pk else 0
                if pk_drops > 0:
                    existing_bs["rfid_dropout_count"] = max(int(existing_bs.get("rfid_dropout_count") or 0), pk_drops)
                bay_state[label] = existing_bs
            elif label in bay_state:
                del bay_state[label]

        # Optional 3MF job reconciliation
        matched_jobs: List[Dict[str, Any]] = []
        printed_grams_by_spool: Dict[str, float] = {}
        applied_usage: List[Dict[str, Any]] = []
        skipped_usage: List[Dict[str, Any]] = []
        if scan_dir is not None:
            indexed_3mfs: List[Tuple[str, float, Path]] = []
            for p in scan_dir.rglob("*.gcode.3mf"):
                stem = p.name[:-len(".gcode.3mf")]
                tok = _norm_job_token(stem)
                if tok:
                    indexed_3mfs.append((tok, p.stat().st_mtime, p))
            logged_set = set(working.get("logged_jobs") or [])
            logged_job_slots = dict(working.get("logged_job_slots") or {})

            for job in jobs:
                jkey = str(job.get("job_key") or job.get("name") or "").strip()
                jname = str(job.get("name") or "").strip()
                jtok = _norm_job_token(jname)
                if not jtok:
                    continue
                best_3mf, match_kind = _match_3mf_for_job(jtok, indexed_3mfs)
                if best_3mf is None:
                    if match_kind == "ambiguous_3mf_match":
                        skipped_usage.append({"job_key": jkey, "name": jname, "reason": "ambiguous_3mf_match"})
                    continue
                try:
                    slot_usages = _extract_3mf_slot_usage(best_3mf)
                except SpoolError:
                    continue
                already_logged = jkey in logged_set
                prev_done_slots = set(logged_job_slots.get(jkey) or [])
                job_slots_out: List[Dict[str, Any]] = []
                job_had_failure = False
                job_applied_slots: set[int] = set()

                has_nonstandard_bays = any(k.startswith(("HT-", "EXT")) for k in bay_state)
                nonstandard_snapshot_slots = {
                    s_idx
                    for s_idx, lbls in all_slot_labels.items()
                    if any(lbl.startswith(("HT-", "EXT")) for lbl in lbls)
                }
                claimed_labels_by_other_slot: Dict[str, set[int]] = {}
                for s_idx, lbls in all_slot_labels.items():
                    for lbl in lbls:
                        claimed_labels_by_other_slot.setdefault(lbl, set()).add(s_idx)

                for su in slot_usages:
                    slot_num = su["slot"]
                    slot_lbl: Optional[str] = None
                    slot_label_ambiguous = False
                    job_lbls = job_slot_labels.get(jtok, {}).get(slot_num)
                    if job_lbls:
                        if len(job_lbls) == 1:
                            slot_lbl = next(iter(job_lbls))
                        else:
                            slot_label_ambiguous = True
                    elif slot_num in all_slot_labels:
                        seen_lbls = all_slot_labels[slot_num]
                        if len(seen_lbls) == 1:
                            slot_lbl = next(iter(seen_lbls))
                        else:
                            slot_label_ambiguous = True
                    else:
                        candidate_lbl = _slot_label_for_index(slot_num)
                        claimed_elsewhere = bool(claimed_labels_by_other_slot.get(candidate_lbl, set()) - {slot_num})
                        blocked_by_earlier_nonstandard = any(ns <= slot_num for ns in nonstandard_snapshot_slots)
                        if (
                            not claimed_elsewhere
                            and not blocked_by_earlier_nonstandard
                            and (slot_num <= 4 or not has_nonstandard_bays)
                        ):
                            slot_lbl = candidate_lbl

                    bs = bay_state.get(slot_lbl) or {} if slot_lbl is not None else {}
                    matched_sp: Optional[Dict[str, Any]] = None
                    if bs.get("pinned") and bs.get("spool_id") in by_id:
                        pin_sp = by_id[bs["spool_id"]]
                        su_fam = _hex_color_family(su["hex"])
                        pin_fam = _hex_color_family(pin_sp["hex"])
                        mat_ok = _materials_compatible(su["material"], pin_sp.get("material", "PLA"))
                        color_ok = (
                            su["hex"] is None
                            or _rgb_dist(su["hex"], pin_sp["hex"]) <= 18.0
                            or (su_fam and pin_fam and su_fam == pin_fam)
                        )
                        if mat_ok and color_ok:
                            matched_sp = pin_sp
                    if matched_sp is None and not slot_label_ambiguous and su["hex"]:
                        c_sp = _find_matching_spools_for_slot({"hex": su["hex"], "material": su["material"]}, spools, include_empty=True)
                        if len(c_sp) == 1:
                            matched_sp = c_sp[0]
                    sid = matched_sp["id"] if matched_sp else None
                    if sid:
                        printed_grams_by_spool[sid] = round(printed_grams_by_spool.get(sid, 0.0) + float(su["used_g"]), 2)
                        if args.apply_usage and not already_logged and slot_num not in prev_done_slots:
                            try:
                                rec = _deduct_grams_in_place(matched_sp, float(su["used_g"]), bool(args.assume_full), today_iso)
                                rec["job_key"] = jkey
                                rec["slot"] = slot_num
                                if slot_lbl is not None:
                                    rec["slot_label"] = slot_lbl
                                applied_usage.append(rec)
                                job_applied_slots.add(slot_num)
                            except SpoolError as exc:
                                job_had_failure = True
                                skipped_usage.append({"job_key": jkey, "slot": slot_num, "spool_id": sid, "reason": str(exc)})
                    elif args.apply_usage and not already_logged and slot_num not in prev_done_slots:
                        job_had_failure = True
                        skip_reason = "ambiguous_slot_layout" if slot_label_ambiguous else "no_unambiguous_spool_match"
                        skipped_usage.append({"job_key": jkey, "slot": slot_num, "hex": su["hex"], "reason": skip_reason})
                    job_slots_out.append({
                        "slot": slot_num,
                        "slot_label": slot_lbl,
                        "used_g": su["used_g"],
                        "hex": su["hex"],
                        "spool_id": sid,
                    })

                if args.apply_usage and not already_logged:
                    done_slots = prev_done_slots | job_applied_slots
                    all_slots = {su["slot"] for su in slot_usages}
                    if not job_had_failure and done_slots >= all_slots and all_slots:
                        logged_set.add(jkey)
                        working["logged_jobs"] = sorted(logged_set)
                        logged_job_slots.pop(jkey, None)
                    elif job_applied_slots:
                        logged_job_slots[jkey] = sorted(done_slots)
                    if logged_job_slots:
                        working["logged_job_slots"] = logged_job_slots
                    else:
                        working.pop("logged_job_slots", None)

                matched_jobs.append({
                    "job_key": jkey,
                    "name": jname,
                    "matched_3mf": str(best_3mf),
                    "match_kind": match_kind,
                    "already_logged": already_logged,
                    "slots": job_slots_out,
                })

        if not args.dry_run:
            if not bay_state and not printer_id:
                working.pop("bay_state", None)
            save_inventory(inv_path, working)

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "dry_run": bool(args.dry_run),
        "snapshots_scanned": len(snapshots),
        "discovered_rfid_uuids": discovered_uuids,
        "dropout_counts_by_spool": spool_dropouts,
        "min_rfid_remain_grams_by_spool": spool_min_rfid,
        "last_rfid_remain_grams_by_spool": spool_last_rfid,
        "flagged_suspect_low_ids": flagged_suspect_low,
        "dropout_incidents": dropout_incidents,
        "matched_jobs": matched_jobs,
        "estimated_printed_grams_by_spool": printed_grams_by_spool,
        "applied_usage": applied_usage,
        "skipped_usage": skipped_usage,
    }


def _build_alerts(
    enriched: Sequence[Dict[str, Any]],
    reorder_list: Sequence[Dict[str, Any]],
    bay_diagnostics: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Build severity-ordered actionable alerts for reorders, RFID dropouts, bay mismatches, and due deliveries."""
    alerts: List[Dict[str, Any]] = []
    severity_rank = {"critical": 0, "warning": 1, "info": 2}

    for item in reorder_list:
        lvl = item.get("level")
        code_tag = f" (Bambu {item['code']})" if item.get("code") else ""
        slots = item.get("loaded_in_slots") or []
        slot_str = f" in {'/'.join(slots)}" if slots else " (shelf)"
        drop_n = int(item.get("rfid_dropout_count") or 0)
        drop_note = f", {drop_n} RFID/roller dropouts" if drop_n > 0 else ""
        if lvl in ("empty", "critical"):
            sev = "critical"
            code = "reorder_critical"
            rem = item.get("total_remain_grams")
            rem_txt = "empty (0g)" if (rem is not None and rem <= 0) else f"~{rem}g left"
            msg = f"Order more {item['name']} {item['material']}{code_tag}: {rem_txt}{slot_str}{drop_note}."
        elif lvl == "suspect_low":
            sev = "warning"
            code = "reorder_suspect_low"
            msg = (
                f"Check & order {item['name']} {item['material']}{code_tag}{slot_str}: "
                f"RFID/roller dropped out {drop_n}x (typical when a spool gets nearly empty)."
            )
        else:
            sev = "warning"
            code = "reorder_low"
            msg = f"Running low on {item['name']} {item['material']}{code_tag}: ~{item.get('total_remain_grams')}g left{slot_str}."
        alerts.append({
            "severity": sev,
            "code": code,
            "spool_id": item["id"],
            "bambu_code": item.get("code"),
            "slot": slots[0] if slots else None,
            "action": "order_more",
            "message": msg,
        })

    for diag in bay_diagnostics:
        dcode = diag.get("code")
        if dcode == "unverified_manual_bay":
            alerts.append({
                "severity": "warning",
                "code": "unverified_manual_bay",
                "spool_id": None,
                "slot": diag.get("slot"),
                "action": "pin_or_add",
                "message": diag["message"],
            })
        elif dcode == "pinned_slot_override" and diag.get("ams_color_mismatch"):
            alerts.append({
                "severity": "info",
                "code": "ams_color_mismatch",
                "spool_id": diag.get("spool_id"),
                "slot": diag.get("slot"),
                "action": "verify_touchscreen",
                "message": diag["message"],
            })
        elif dcode == "rfid_dropout_recovered":
            alerts.append({
                "severity": "warning",
                "code": "rfid_dropout",
                "spool_id": diag.get("spool_id"),
                "slot": diag.get("slot"),
                "action": "reseat_or_weigh",
                "message": diag["message"],
            })
        elif dcode == "pin_superseded_by_rfid":
            alerts.append({
                "severity": "info",
                "code": "pin_superseded_by_rfid",
                "spool_id": diag.get("rfid_spool_id"),
                "slot": diag.get("slot"),
                "action": "sync_ams",
                "message": diag["message"],
            })

    for sp in enriched:
        if sp.get("status") == "ordered" and sp.get("delivery_due"):
            alerts.append({
                "severity": "info",
                "code": "delivery_due",
                "spool_id": sp["id"],
                "bambu_code": sp.get("code"),
                "slot": None,
                "action": "mark_arrived",
                "message": f"Ordered spool {sp['name']} ({sp['id']}) was due {sp.get('arrives')}; run 'mark-arrived' once delivered.",
            })

    alerts.sort(key=lambda a: (severity_rank.get(a["severity"], 9), a["code"], str(a.get("spool_id") or ""), str(a.get("slot") or "")))
    return alerts


def _send_macos_notification(title: str, body: str) -> bool:
    if sys.platform != "darwin":
        return False
    safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
    safe_body = body.replace("\\", "\\\\").replace('"', '\\"')
    proc = subprocess.run(
        ["osascript", "-e", f'display notification "{safe_body}" with title "{safe_title}"'],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def cmd_alerts(args: argparse.Namespace) -> Dict[str, Any]:
    """Emit actionable reorder, RFID dropout, bay-mismatch, and delivery-due alerts (with optional macOS notification)."""
    low_res = cmd_low(args)
    alerts = list(low_res.get("alerts") or [])
    counts_by_sev = {
        "critical": sum(1 for a in alerts if a["severity"] == "critical"),
        "warning": sum(1 for a in alerts if a["severity"] == "warning"),
        "info": sum(1 for a in alerts if a["severity"] == "info"),
    }
    reorder_shopping_list = [
        {
            "id": item["id"],
            "code": item.get("code"),
            "name": item["name"],
            "material": item["material"],
            "level": item["level"],
            "remain_grams": item.get("total_remain_grams"),
            "rfid_dropout_count": item.get("rfid_dropout_count", 0),
        }
        for item in low_res["reorder_list"]
    ]
    notified = False
    if getattr(args, "notify", False) and alerts:
        top = alerts[0]
        extra = f" (+{len(alerts) - 1} more)" if len(alerts) > 1 else ""
        notified = _send_macos_notification("Panda Panda Panda - Spool Alert", f"{top['message']}{extra}")
    return {
        "verdict": "OK",
        "inventory_path": low_res["inventory_path"],
        "has_alerts": bool(alerts),
        "alert_count": len(alerts),
        "counts_by_severity": counts_by_sev,
        "notified": notified,
        "alerts": alerts,
        "reorder_shopping_list": reorder_shopping_list,
        "reorder_recommendations": low_res["reorder_recommendations"],
    }


def _resolve_ams_slot_limit(
    explicit_slots: Optional[int],
    reported_bays: Sequence[str],
    ams_status: Optional[Mapping[str, Any]] = None,
) -> int:
    """Resolve effective AMS bay capacity from explicit --slots or actual reported live AMS bays (excluding external)."""
    if explicit_slots is not None:
        if explicit_slots < 1:
            raise SpoolError("--slots must be >= 1.")
        return int(explicit_slots)
    if ams_status:
        ams_only = [
            s for s in (ams_status.get("ams_slots") or [])
            if isinstance(s, dict) and str(s.get("ams_type") or "").lower() != "external"
        ]
        if ams_only:
            return len(ams_only)
    if reported_bays:
        return len(reported_bays)
    return 4


def cmd_palette(args: argparse.Namespace) -> Dict[str, Any]:
    if args.slots is not None and args.slots < 1:
        raise SpoolError("--slots must be >= 1.")
    low_g, crit_g = _validate_thresholds(args.low_grams, args.critical_grams)
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, exists = load_inventory(inv_path)
    printer_id = getattr(args, "printer_id", None)
    today = datetime.date.fromisoformat(_validate_iso_date(args.today)) if args.today else datetime.date.today()
    enriched = [_enrich_spool(sp, today=today, low_grams=low_g, critical_grams=crit_g) for sp in data["spools"]]
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host, printer=getattr(args, "printer", None))
    loaded_views, unassigned_slots, reported_bays, bay_diagnostics = _resolve_ams_state(
        enriched,
        bay_state=_bay_state(data, printer_id),
        allow_manual_match=printer_id is None,
        ams_status=ams_status,
        low_grams=low_g,
        critical_grams=crit_g,
    )
    ams_reported_bays = [lbl for lbl in reported_bays if not lbl.upper().startswith("EXT")]
    effective_slots = _resolve_ams_slot_limit(args.slots, ams_reported_bays, ams_status)

    on_hand = [sp for sp in enriched if sp["status"] == "on_hand"]
    unknown_locations = unknown_location_ids(data, on_hand) if printer_id else []
    shelf_spools = [sp for sp in on_hand if not sp["loaded_in_slots"] and sp["id"] not in unknown_locations]
    ordered_spools = [sp for sp in enriched if sp["status"] == "ordered"]

    # Combined unique owned colors (loaded first, then shelf); skip unverified unknown manual bays
    all_colors: List[Dict[str, Any]] = []
    seen_ids = set()
    for slot in loaded_views:
        if slot.get("resolution_source") == "unverified_manual":
            continue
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
            "traits": list(slot.get("traits") or _infer_traits(slot.get("material", ""))),
            "remain_grams": slot["remain_grams"],
            "resolution_source": slot.get("resolution_source"),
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
            "traits": list(sp.get("traits") or []),
            "remain_grams": sp.get("remain_grams"),
        })

    material_notes = _material_notes_for_items(all_colors)

    return {
        "verdict": "OK",
        "inventory_path": str(inv_path),
        "exists": exists,
        "ams_slot_limit": effective_slots,
        "unknown_location_ids": unknown_locations,
        "loaded_slots": loaded_views,
        "unassigned_slots": unassigned_slots,
        "bay_diagnostics": bay_diagnostics,
        "material_notes": material_notes,
        "shelf_spools": [
            {
                "id": sp["id"],
                "code": sp.get("code"),
                "name": sp["name"],
                "hex": sp["hex"],
                "material": sp["material"],
                "traits": list(sp.get("traits") or []),
                "qty": sp["qty"],
                "remain_grams": sp.get("remain_grams"),
                "total_remain_grams": sp.get("total_remain_grams"),
                "level": sp["level"],
                "suspect_low": bool(sp.get("suspect_low", False)),
            }
            for sp in shelf_spools
        ],
        "low_spool_ids": [sp["id"] for sp in enriched if sp["is_low"]],
        "suspect_low_spool_ids": [sp["id"] for sp in on_hand if sp.get("suspect_low") and not sp["is_low"]],
        "ordered_spools": [
            {
                "id": sp["id"],
                "code": sp.get("code"),
                "name": sp["name"],
                "hex": sp["hex"],
                "material": sp["material"],
                "traits": list(sp.get("traits") or []),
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
        # Also allow matching a verified loaded slot even if inventory file has not been synced yet
        for lv in loaded_views:
            if lv.get("resolution_source") == "unverified_manual":
                continue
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
    if args.slots is not None and args.slots < 1:
        raise SpoolError("--slots must be >= 1.")
    inv_path = Path(args.file) if args.file else default_inventory_path()
    data, _ = load_inventory(inv_path)
    printer_id = getattr(args, "printer_id", None)
    enriched = [_enrich_spool(sp) for sp in data["spools"]]
    ams_status = _load_ams_status(args.ams_status, live=bool(args.live), host=args.host, printer=getattr(args, "printer", None))
    loaded_views, unassigned_slots, reported_bays, bay_diagnostics = _resolve_ams_state(
        enriched,
        bay_state=_bay_state(data, printer_id),
        allow_manual_match=printer_id is None,
        ams_status=ams_status,
    )
    unknown_locations = unknown_location_ids(data, enriched) if printer_id else []
    on_hand = [sp for sp in enriched if sp["status"] == "on_hand" and sp["id"] not in unknown_locations]
    # Also include unmatched RFID-verified live AMS slots so plan-swaps works even before the first sync-ams
    for lv in loaded_views:
        if lv.get("spool_id") is None and lv.get("rfid_verified"):
            cat = _match_slot_to_catalog(lv)
            on_hand.append({
                "id": f"loaded_{lv['label'].lower()}",
                "code": cat["code"] if cat else None,
                "name": lv["name"],
                "hex": lv["hex"],
                "material": lv["material"],
                "color_family": cat["color_family"] if cat else "custom",
                "tags": list(cat["tags"]) if cat else [],
                "traits": list(lv.get("traits") or _infer_traits(lv.get("material", ""), cat)),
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

    # Auto-sizing uses non-external AMS bays when --slots is omitted; explicit --slots retains all reported bays (including Ext/Ext-L/Ext-R).
    ams_reported_bays = [lbl for lbl in reported_bays if not lbl.upper().startswith("EXT")]
    slot_limit = _resolve_ams_slot_limit(args.slots, ams_reported_bays, ams_status)
    fits_ams = len(resolved) + len(missing) <= slot_limit

    # Build eligible bay list from actual reported bays (without inventing sparse intermediate bays when auto-sized)
    slot_table: Dict[str, Dict[str, Any]] = {lv["label"]: lv for lv in loaded_views}
    unassigned_table: Dict[str, Dict[str, Any]] = {u["label"]: u for u in unassigned_slots}
    occupied_labels = set(slot_table.keys()) | set(unassigned_table.keys())

    source_bays = reported_bays if args.slots is not None else ams_reported_bays
    ordered_bays: List[str] = []
    for lbl in source_bays:
        if lbl not in ordered_bays and len(ordered_bays) < slot_limit:
            ordered_bays.append(lbl)
    if not ordered_bays or (args.slots is not None and len(ordered_bays) < slot_limit):
        for i in range(1, slot_limit + 1):
            lbl = _slot_label_for_index(i)
            if lbl not in ordered_bays and len(ordered_bays) < slot_limit:
                ordered_bays.append(lbl)
    allowed_bays = set(ordered_bays)

    # Build nozzle-compatibility map for dual-nozzle printers (H2D, H2D Pro, H2C) from actual reported bay bindings.
    printer_profile: Optional[bambu_printers.PrinterProfile] = None
    if getattr(args, "printer", None):
        printer_profile = bambu_printers.get_printer(args.printer)
    elif ams_status:
        printer_profile = bambu_printers.printer_from_model((ams_status.get("printer") or {}).get("model"))

    bay_nozzle_map: Dict[str, bambu_printers.NozzleSpec] = {}
    if printer_profile is not None and printer_profile.is_multi_nozzle and ams_status:
        by_ext = {n.extruder: n for n in printer_profile.nozzles}
        by_lbl = {n.label.lower(): n for n in printer_profile.nozzles}
        for s in ams_status.get("ams_slots") or []:
            lbl = str(s.get("label") or "").strip()
            if not lbl:
                continue
            nz = by_ext.get(s.get("extruder")) or by_lbl.get(str(s.get("nozzle") or "").strip().lower())
            if nz is not None:
                bay_nozzle_map[lbl] = nz

    def _bay_compatible(lbl: str, sp: Mapping[str, Any]) -> bool:
        nz = bay_nozzle_map.get(lbl)
        if nz is None:
            return True
        mat = str(sp.get("material") or "")
        return not bambu_printers.unprintable_on(nz, mat)

    def _bay_is_vortek(lbl: str) -> bool:
        nz = bay_nozzle_map.get(lbl)
        return bool(nz is not None and nz.hotend_slots > 1)

    keep_slots: List[Dict[str, Any]] = []
    kept_labels = set()
    need_loading: List[Dict[str, Any]] = []
    nozzle_warnings: List[str] = []

    for sp in resolved:
        loaded_in = [lbl for lbl in sp.get("loaded_in_slots", []) if lbl in allowed_bays and lbl not in kept_labels]
        compat_loaded = [lbl for lbl in loaded_in if _bay_compatible(lbl, sp)]
        if compat_loaded:
            # Prefer a Vortek bay (H2C right nozzle) when the spool is already loaded in multiple compatible bays
            compat_loaded.sort(key=lambda lbl: (0 if _bay_is_vortek(lbl) else 1, ordered_bays.index(lbl)))
            lbl = compat_loaded[0]
            kept_labels.add(lbl)
            entry = {
                "slot": lbl,
                "spool_id": sp["id"],
                "name": sp["name"],
                "hex": sp["hex"],
                "traits": list(sp.get("traits") or []),
            }
            if lbl in bay_nozzle_map:
                entry["nozzle"] = bay_nozzle_map[lbl].label
            keep_slots.append(entry)
        else:
            if loaded_in:
                bad_lbl = loaded_in[0]
                bad_nz = bay_nozzle_map.get(bad_lbl)
                nozzle_warnings.append(
                    f"Spool {sp['name']!r} ({sp.get('material')}) is currently in {bad_lbl} "
                    f"({bad_nz.label if bad_nz else 'incompatible'} nozzle), which cannot print {sp.get('material')} on "
                    f"{printer_profile.name if printer_profile else 'this printer'}; moving to a compatible nozzle bay."
                )
            need_loading.append(sp)

    # Prefer empty bays first (and Vortek right-nozzle bays on H2C) while enforcing dual-nozzle printability
    empty_labels = [lbl for lbl in ordered_bays if lbl not in kept_labels and lbl not in occupied_labels]
    occupied_unused_labels = [lbl for lbl in ordered_bays if lbl not in kept_labels and lbl in occupied_labels]
    empty_labels.sort(key=lambda lbl: (0 if _bay_is_vortek(lbl) else 1, ordered_bays.index(lbl)))
    occupied_unused_labels.sort(key=lambda lbl: (0 if _bay_is_vortek(lbl) else 1, ordered_bays.index(lbl)))
    available_labels = empty_labels + occupied_unused_labels

    swaps: List[Dict[str, Any]] = []
    overflow: List[Dict[str, Any]] = []
    # Track spool object behind each assigned bay so we can relocate a flexible kept/swapped spool if a
    # nozzle-constrained material needs its bay (bipartite augmenting-path step, preserving minimum swaps).
    spool_by_id: Dict[str, Dict[str, Any]] = {sp["id"]: sp for sp in resolved}

    def _make_swap_entry(lbl: str, sp: Mapping[str, Any]) -> Dict[str, Any]:
        prev = slot_table.get(lbl)
        unassigned_prev = unassigned_table.get(lbl)
        if prev is not None:
            unload_desc: Optional[str] = f"{prev['name']} ({prev['hex']})"
        elif unassigned_prev is not None:
            unload_desc = "Unassigned seated spool (needs_manual_assignment)"
        else:
            unload_desc = None
        entry = {
            "slot": lbl,
            "unload": unload_desc,
            "load_spool_id": sp["id"],
            "load": f"{sp['name']} ({sp['hex']})",
            "hex": sp["hex"],
            "traits": list(sp.get("traits") or []),
        }
        if lbl in bay_nozzle_map:
            entry["nozzle"] = bay_nozzle_map[lbl].label
        return entry

    def _find_relocation_bay(for_sp: Mapping[str, Any]) -> Optional[Tuple[str, str]]:
        """Find a currently kept or swapped bay `src_lbl` compatible with `for_sp` whose occupant can move to a free bay."""
        # Prefer moving a swapped spool first, then a kept spool (minimizes extra physical swaps).
        assigned_bays: List[Tuple[str, str, Dict[str, Any]]] = []
        for item in swaps:
            sp_occ = spool_by_id.get(item["load_spool_id"])
            if sp_occ is not None:
                assigned_bays.append(("swap", item["slot"], sp_occ))
        for item in keep_slots:
            sp_occ = spool_by_id.get(item["spool_id"])
            if sp_occ is not None:
                assigned_bays.append(("keep", item["slot"], sp_occ))

        for _kind, src_lbl, occ_sp in assigned_bays:
            if not _bay_compatible(src_lbl, for_sp):
                continue
            dest_candidates = [d for d in available_labels if _bay_compatible(d, occ_sp)]
            if dest_candidates:
                return src_lbl, dest_candidates[0]
        return None

    # Assign nozzle-constrained materials first so they aren't crowded out of their required nozzle's bays.
    need_loading.sort(
        key=lambda sp: (
            sum(1 for lbl in available_labels if _bay_compatible(lbl, sp)),
            sp["id"],
        )
    )
    for sp in need_loading:
        compat_avail = [lbl for lbl in available_labels if _bay_compatible(lbl, sp)]
        if compat_avail:
            lbl = compat_avail[0]
            available_labels.remove(lbl)
            swaps.append(_make_swap_entry(lbl, sp))
            continue

        reloc = _find_relocation_bay(sp)
        if reloc is not None:
            src_lbl, dest_lbl = reloc
            available_labels.remove(dest_lbl)
            # Relocate occupant from src_lbl -> dest_lbl
            moved_from_keep = next((k for k in keep_slots if k["slot"] == src_lbl), None)
            if moved_from_keep is not None:
                keep_slots.remove(moved_from_keep)
                kept_labels.discard(src_lbl)
                occ_sp = spool_by_id[moved_from_keep["spool_id"]]
                swaps.append(_make_swap_entry(dest_lbl, occ_sp))
                nozzle_warnings.append(
                    f"Relocating {occ_sp['name']!r} from {src_lbl} to {dest_lbl} to free a compatible "
                    f"{bay_nozzle_map[src_lbl].label if src_lbl in bay_nozzle_map else ''} nozzle bay for {sp['name']!r}."
                )
            else:
                moved_swap = next(s for s in swaps if s["slot"] == src_lbl)
                swaps.remove(moved_swap)
                occ_sp = spool_by_id[moved_swap["load_spool_id"]]
                swaps.append(_make_swap_entry(dest_lbl, occ_sp))
            swaps.append(_make_swap_entry(src_lbl, sp))
        else:
            overflow_item: Dict[str, Any] = {"spool_id": sp["id"], "name": sp["name"], "hex": sp["hex"]}
            if available_labels and bay_nozzle_map:
                overflow_item["reason"] = "no_compatible_nozzle_bay"
                nozzle_warnings.append(
                    f"No compatible nozzle bay available for {sp['name']!r} ({sp.get('material')}) on "
                    f"{printer_profile.name if printer_profile else 'target printer'}."
                )
            overflow.append(overflow_item)

    fits_ams_slots = fits_ams and not overflow
    can_print = len(missing) == 0 and fits_ams_slots
    return {
        "verdict": "OK",
        "ams_slot_limit": slot_limit,
        "unknown_location_ids": unknown_locations,
        "fits_ams_slots": fits_ams_slots,
        "can_print_with_owned_spools": can_print,
        "ready_without_swaps": can_print and len(swaps) == 0,
        "swap_count": len(swaps),
        "keep_slots": keep_slots,
        "swaps": swaps,
        "material_notes": _material_notes_for_items(resolved),
        "nozzle_warnings": nozzle_warnings,
        "unassigned_slots": unassigned_slots,
        "bay_diagnostics": bay_diagnostics,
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
    p_add.add_argument("--suspect-low", action="store_true", help="Flag spool as suspect-low (e.g. bouncing/nearly empty without RFID).")
    p_add.add_argument("--clear-suspect-low", action="store_true", help="Clear suspect-low flag and reset RFID dropout counter.")

    p_low = sub.add_parser("low", help="Show critical, low, suspect-low, and unknown-weight spools plus a reorder list.")
    p_low.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_low.add_argument("--ams-status", default=None, help="Saved bambu_preflight.py status JSON for live RFID grams.")
    p_low.add_argument("--live", action="store_true", help="Query bambu_preflight.py status live for RFID grams.")
    p_low.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")
    p_low.add_argument("--low-grams", type=float, default=DEFAULT_LOW_GRAMS, help="Low-spool warning threshold in grams (default 200).")
    p_low.add_argument("--critical-grams", type=float, default=DEFAULT_CRITICAL_GRAMS, help="Critical-spool threshold in grams (default 100).")
    p_low.add_argument("--today", default=None, help="Override today's date (YYYY-MM-DD).")

    p_rr = sub.add_parser("recommend-reorder", help="Role-aware reorder guidance (workhorse 250g vs accent 150g) and 4-roll bulk bundle suggestions.")
    p_rr.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_rr.add_argument("--ams-status", default=None, help="Saved bambu_preflight.py status JSON for live RFID grams.")
    p_rr.add_argument("--live", action="store_true", help="Query bambu_preflight.py status live for RFID grams.")
    p_rr.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")
    p_rr.add_argument("--low-grams", type=float, default=DEFAULT_LOW_GRAMS, help="Legacy low-spool warning threshold in grams (default 200).")
    p_rr.add_argument("--critical-grams", type=float, default=DEFAULT_CRITICAL_GRAMS, help="Legacy critical-spool threshold in grams (default 100).")
    p_rr.add_argument("--today", default=None, help="Override today's date (YYYY-MM-DD).")

    p_alerts = sub.add_parser("alerts", help="Emit severity-ordered reorder, RFID dropout, bay-mismatch, and delivery-due alerts.")
    p_alerts.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_alerts.add_argument("--ams-status", default=None, help="Saved bambu_preflight.py status JSON for live bay & RFID checks.")
    p_alerts.add_argument("--live", action="store_true", help="Query bambu_preflight.py status live.")
    p_alerts.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")
    p_alerts.add_argument("--low-grams", type=float, default=DEFAULT_LOW_GRAMS, help="Low-spool warning threshold in grams (default 200).")
    p_alerts.add_argument("--critical-grams", type=float, default=DEFAULT_CRITICAL_GRAMS, help="Critical-spool threshold in grams (default 100).")
    p_alerts.add_argument("--today", default=None, help="Override today's date (YYYY-MM-DD).")
    p_alerts.add_argument("--notify", action="store_true", help="Send a macOS Notification Center alert when active alerts exist.")

    p_use = sub.add_parser("log-usage", help="Deduct filament grams manually or from a sliced .gcode.3mf.")
    p_use.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_use.add_argument("--id", default=None, help="Spool ID, Bambu code, or name for manual deduction.")
    p_use.add_argument("--grams", type=float, default=None, help="Grams used (required with --id).")
    p_use.add_argument("--from-3mf", default=None, help="Sliced .gcode.3mf archive with Metadata/slice_info.config.")
    p_use.add_argument("--plate", type=int, default=None, help="Explicit 1-based plate index for multi-plate .gcode.3mf archives.")
    p_use.add_argument("--slot-map", default=None, help="Explicit comma-separated slot-to-spool map (e.g. '1:bambu_10200,2:bambu_10501').")
    p_use.add_argument("--job-key", default=None, help="Optional idempotent job key so re-running never double-deducts.")
    p_use.add_argument("--only-manual-slots", action="store_true", help="Skip RFID-tracked slots/spools so automated post-finish logging never double-deducts RFID stock.")
    p_use.add_argument("--ams-status", default=None, help="Optional bambu_preflight.py status JSON to map slot IDs cleanly.")
    p_use.add_argument("--live", action="store_true", help="Query live AMS status to map slot IDs.")
    p_use.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")
    p_use.add_argument("--assume-full", action="store_true", help="If remain_grams is unknown, start from qty * spool_weight_g before deducting.")
    p_use.add_argument("--dry-run", action="store_true", help="Preview deductions without saving inventory.")
    p_use.add_argument("--low-grams", type=float, default=DEFAULT_LOW_GRAMS, help="Low-spool threshold in grams (default 200).")
    p_use.add_argument("--critical-grams", type=float, default=DEFAULT_CRITICAL_GRAMS, help="Critical-spool threshold in grams (default 100).")

    p_pin = sub.add_parser("pin-slot", help="Pin an AMS bay to its true physical spool when RFID fails or touchscreen color is wrong.")
    p_pin.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_pin.add_argument("--slot", required=True, help="AMS bay label (e.g. A3, A4, B1, or 1-based slot number).")
    p_pin.add_argument("--id", default=None, help="Owned spool ID, Bambu code, or name physically loaded in this bay.")
    p_pin.add_argument("--notes", default=None, help="Optional note explaining why this bay is pinned.")
    p_pin.add_argument("--clear", action="store_true", help="Remove the pin from this AMS bay.")

    p_rec = sub.add_parser("reconcile-history", help="Scan Bambu AMS snapshot history for RFID UUIDs, roller dropouts, and suspect-low spools.")
    p_rec.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_rec.add_argument("--snapshots-json", default=None, help="Offline JSON file of historical snapshots (instead of querying bambu sql).")
    p_rec.add_argument("--bambu-cli", default=None, help="Optional path to bambu CLI executable.")
    p_rec.add_argument("--scan-3mf-dir", default=None, help="Optional directory of sliced .gcode.3mf files to correlate against bambu_jobs.")
    p_rec.add_argument("--apply-usage", action="store_true", help="Deduct matched unlogged .3mf job usage (idempotent via logged_jobs).")
    p_rec.add_argument("--assume-full", action="store_true", help="When --apply-usage deducts from unknown remain_grams, start from full spool weight.")
    p_rec.add_argument("--dry-run", action="store_true", help="Report findings without modifying spool_inventory.json.")
    p_rec.add_argument("--low-grams", type=float, default=DEFAULT_LOW_GRAMS, help="Low-spool threshold in grams (default 200).")
    p_rec.add_argument("--critical-grams", type=float, default=DEFAULT_CRITICAL_GRAMS, help="Critical-spool threshold in grams (default 100).")

    p_arr = sub.add_parser("mark-arrived", help="Mark ordered spool(s) as on_hand once delivered.")
    p_arr.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_arr.add_argument("--id", default=None, help="Spool ID or code to mark on_hand.")
    p_arr.add_argument("--all-due", action="store_true", help="Mark all spools with arrives <= today as on_hand.")
    p_arr.add_argument("--today", default=None, help="Override today's date (YYYY-MM-DD).")

    p_rm = sub.add_parser("remove", help="Remove a spool record from your local shelf inventory.")
    p_rm.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_rm.add_argument("--id", required=True, help="Spool ID, code, or name to remove.")

    p_sync = sub.add_parser("sync-ams", help="Record/update loaded AMS spools into local inventory with bay memory & phantom-spool guard.")
    p_sync.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_sync.add_argument("--ams-status", default=None, help="Path to saved bambu_preflight.py status JSON.")
    p_sync.add_argument("--live", action="store_true", help="Query bambu_preflight.py status live.")
    p_sync.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")
    p_sync.add_argument("--printer", default=None, help="Optional printer profile key when using --live (e.g. a1, x1c, p1s).")
    p_sync.add_argument("--trust-manual", action="store_true", help="Allow auto-adding unverified manual bays not already in inventory.")

    p_pal = sub.add_parser("palette", help="Creative ideation palette: loaded AMS slots + on-shelf swap colors.")
    p_pal.add_argument("--file", default=None, help="Custom spool_inventory.json path.")
    p_pal.add_argument("--ams-status", default=None, help="Path to saved bambu_preflight.py status JSON.")
    p_pal.add_argument("--live", action="store_true", help="Query bambu_preflight.py status live.")
    p_pal.add_argument("--host", default=None, help="Optional printer LAN IP when using --live.")
    p_pal.add_argument("--printer", default=None, help="Optional printer profile key when using --live.")
    p_pal.add_argument("--slots", type=int, default=None, help="AMS slot capacity override (default: auto-detected from live AMS, or 4 offline).")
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
    p_plan.add_argument("--printer", default=None, help="Optional printer profile key when using --live.")
    p_plan.add_argument("--slots", type=int, default=None, help="AMS slot capacity override (default: auto-detected from live AMS, or 4 offline).")

    for command in (p_inv, p_low, p_rr, p_alerts, p_use, p_pin, p_rec, p_sync, p_pal, p_plan):
        command.add_argument("--printer-id", help="Scope bay memory to the local ID from bambu_context.py register.")

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "catalog": cmd_catalog,
        "inventory": cmd_inventory,
        "add": cmd_add,
        "low": cmd_low,
        "recommend-reorder": cmd_recommend_reorder,
        "alerts": cmd_alerts,
        "log-usage": cmd_log_usage,
        "pin-slot": cmd_pin_slot,
        "reconcile-history": cmd_reconcile_history,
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
