"""Composable parametric FDM CAD primitives built on manifold3d (optional requirements-cad.txt stack)."""

from __future__ import annotations

from .exporters import export_multicolor_manifest, manifold_to_npz, manifold_to_stl
from .fasteners import counterbore, fastener_hole, horizontal_hole, nut_pocket
from .hardware import (
    flat_inlay_pocket_on_cylinder,
    keyhole_hanger,
    magnet_pocket,
    mx_switch_cutout,
    radial_magnet_pocket,
    scaled_with_preserved_hardware,
    windup_walker_cavity,
)
from .mechanisms import corbel, snap_arm, stand_tilted
from .modular import gridfinity_baseplate, gridfinity_bin, multiboard_snap, multiboard_tile_mount
from .text_and_color import apply_color_region, grille_cutout, render_text_solid

__all__ = [
    "counterbore",
    "nut_pocket",
    "horizontal_hole",
    "fastener_hole",
    "magnet_pocket",
    "radial_magnet_pocket",
    "flat_inlay_pocket_on_cylinder",
    "windup_walker_cavity",
    "keyhole_hanger",
    "mx_switch_cutout",
    "scaled_with_preserved_hardware",
    "snap_arm",
    "corbel",
    "stand_tilted",
    "gridfinity_baseplate",
    "gridfinity_bin",
    "multiboard_snap",
    "multiboard_tile_mount",
    "render_text_solid",
    "apply_color_region",
    "grille_cutout",
    "manifold_to_stl",
    "manifold_to_npz",
    "export_multicolor_manifest",
]
