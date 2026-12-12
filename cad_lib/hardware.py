"""Proven Bambu P2S hardware pocket cutters: magnets, wall keyholes, and Cherry MX clicker switches."""

from __future__ import annotations

from typing import Any, Dict, Tuple

import manifold3d as m3d


def magnet_pocket(
    spec: str = "6x3",
    method: str = "press",
    clearance_mm: float = 0.20,
    embed_cover_mm: float = 0.60,
    segments: int = 48,
) -> Tuple[m3d.Manifold, Dict[str, Any]]:
    """Build a magnet pocket cutter (round 'DxT' like '6x3' or bar 'LxWxT' like '10x5x2').

    Mouth sits on Z=0 extending into +Z:
    - method='press': open pocket from Z=0 (+clearance_mm on diameter/sides, +0.15mm depth)
    - method='embed': closed internal cavity starting at Z=embed_cover_mm (0.6mm = 3 layers at 0.2mm),
      returning recommended pause_z_mm in metadata so Bambu Studio pauses to drop the magnet in.
    """
    parts = [float(x) for x in spec.strip().lower().split("x")]
    if len(parts) == 2:
        shape = "round"
        dia, thick = parts
        w = dia + clearance_mm
        l = dia + clearance_mm
    elif len(parts) == 3:
        shape = "bar"
        length, width, thick = parts
        l = length + clearance_mm
        w = width + clearance_mm
        dia = 0.0
    else:
        raise ValueError(f"Invalid magnet spec {spec!r}; use 'DxT' (e.g. '6x3') or 'LxWxT' (e.g. '10x5x2')")

    method = method.strip().lower()
    if method not in ("press", "embed"):
        raise ValueError(f"Unsupported magnet method {method!r}; expected press or embed")

    cav_h = thick + 0.15
    eps = 0.05
    if method == "press":
        z0 = -eps
        h = cav_h + eps
        pause_z = None
    else:
        z0 = embed_cover_mm
        h = cav_h
        pause_z = round(embed_cover_mm + cav_h, 3)

    if shape == "round":
        cutter = m3d.Manifold.cylinder(h, w * 0.5, w * 0.5, segments).translate((0.0, 0.0, z0))
    else:
        cutter = m3d.Manifold.cube((l, w, h), center=False).translate((-l * 0.5, -w * 0.5, z0))

    meta: Dict[str, Any] = {
        "spec": spec,
        "shape": shape,
        "method": method,
        "cavity_height_mm": round(cav_h, 3),
        "min_surrounding_wall_mm": 1.2,
    }
    if pause_z is not None:
        meta["pause_z_mm"] = pause_z
        meta["embed_cover_mm"] = embed_cover_mm
    return cutter, meta


def keyhole_hanger(
    head_dia: float = 9.0,
    shaft_dia: float = 4.5,
    depth: float = 5.5,
    slot_length: float = 10.0,
    neck_depth: float = 2.4,
    segments: int = 36,
) -> m3d.Manifold:
    """Rear wall-mount keyhole slot cutter opening at Z=0 into +Z (slot slides upward along +Y).

    Bottom entry bore at (0, 0) accepts the screw head; upper narrow channel at Y in [0, slot_length]
    retains the head inside the wider internal undercut at Z in [neck_depth, depth].
    """
    if head_dia <= shaft_dia + 1.0:
        raise ValueError("head_dia must exceed shaft_dia by at least 1.0mm")
    if depth <= neck_depth + 1.5:
        raise ValueError("depth must exceed neck_depth + 1.5mm for screw head retention")

    eps = 0.05
    # Entry hole for screw head
    entry = m3d.Manifold.cylinder(depth + eps, head_dia * 0.5, head_dia * 0.5, segments).translate((0.0, 0.0, -eps))
    # Narrow front shaft slot from y=0 to y=slot_length
    shaft_box = m3d.Manifold.cube((shaft_dia, slot_length, depth + eps), center=False).translate(
        (-shaft_dia * 0.5, 0.0, -eps)
    )
    shaft_top = m3d.Manifold.cylinder(depth + eps, shaft_dia * 0.5, shaft_dia * 0.5, segments).translate(
        (0.0, slot_length, -eps)
    )
    # Wider internal undercut behind neck_depth for the screw head
    undercut_h = depth - neck_depth
    head_box = m3d.Manifold.cube((head_dia, slot_length, undercut_h), center=False).translate(
        (-head_dia * 0.5, 0.0, neck_depth)
    )
    head_top = m3d.Manifold.cylinder(undercut_h, head_dia * 0.5, head_dia * 0.5, segments).translate(
        (0.0, slot_length, neck_depth)
    )
    return entry + shaft_box + shaft_top + head_box + head_top


def mx_switch_cutout(
    total_depth: float = 9.0,
    cutout_xy: float = 14.10,
    snap_lip_mm: float = 1.50,
    under_clearance_xy: float = 16.0,
) -> m3d.Manifold:
    """Proven Cherry MX / Gateron clicker switch cutout opening from top face at Z=total_depth down to Z=0.

    Top `snap_lip_mm` (1.50mm) holds the exact 14.10 x 14.10mm switch clip square; underneath expands
    to `under_clearance_xy` (16.0 x 16.0mm) with >= 6.0mm clear depth for the center stem and pins.
    """
    if total_depth < snap_lip_mm + 6.0:
        raise ValueError(f"total_depth ({total_depth}mm) must be >= snap_lip_mm + 6.0mm ({snap_lip_mm + 6.0}mm)")
    eps = 0.05
    top_sq = m3d.Manifold.cube((cutout_xy, cutout_xy, snap_lip_mm + 2 * eps), center=False).translate(
        (-cutout_xy * 0.5, -cutout_xy * 0.5, total_depth - snap_lip_mm - eps)
    )
    under_h = total_depth - snap_lip_mm + eps
    under_cav = m3d.Manifold.cube((under_clearance_xy, under_clearance_xy, under_h), center=False).translate(
        (-under_clearance_xy * 0.5, -under_clearance_xy * 0.5, -eps)
    )
    return top_sq + under_cav
