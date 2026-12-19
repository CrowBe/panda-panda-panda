"""Modular organizer primitives (Gridfinity 42 mm / 7 mm Z and Multiboard 25 mm grid) built purely on manifold3d."""

from __future__ import annotations

import math
from typing import List, Sequence, Tuple

import manifold3d as m3d

GRIDFINITY_PITCH_MM = 42.0
GRIDFINITY_Z_UNIT_MM = 7.0
GRIDFINITY_CLEARANCE_MM = 0.50  # 0.25 mm per side -> 41.5 mm nominal 1u bin footprint
GRIDFINITY_OUTER_RADIUS_MM = 4.0
GRIDFINITY_BIN_RADIUS_MM = 3.75
GRIDFINITY_MAGNET_OFFSET_MM = 13.0  # +/- 13 mm from cell center (26 mm center-to-center)

MULTIBOARD_PITCH_MM = 25.0
MULTIBOARD_SNAP_FLATS_MM = 13.45  # Standard Multiboard octagonal snap across-flats nominal bore


def _rounded_rect_pts(width: float, height: float, radius: float, seg: int = 8) -> List[Tuple[float, float]]:
    r = max(0.0, min(float(radius), width * 0.48, height * 0.48))
    hw, hh = width * 0.5, height * 0.5
    if r < 1e-4:
        return [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    pts: List[Tuple[float, float]] = []
    corners = (
        (hw - r, hh - r, 0.0, math.pi * 0.5),
        (-hw + r, hh - r, math.pi * 0.5, math.pi),
        (-hw + r, -hh + r, math.pi, math.pi * 1.5),
        (hw - r, -hh + r, math.pi * 1.5, math.pi * 2.0),
    )
    for cx, cy, a0, a1 in corners:
        for i in range(seg + 1):
            a = a0 + (a1 - a0) * (i / seg)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _rounded_rect_slab(width: float, height: float, radius: float, z0: float, thickness: float = 0.04, seg: int = 8) -> m3d.Manifold:
    cs = m3d.CrossSection([_rounded_rect_pts(width, height, radius, seg=seg)])
    return m3d.Manifold.extrude(cs, thickness).translate((0.0, 0.0, z0))


def _loft_rounded_rect_profile(levels: Sequence[Tuple[float, float, float, float]], seg: int = 8) -> m3d.Manifold:
    """Build a watertight stepped/chamfered prism from sorted `(z, width, depth, corner_radius)` levels."""
    if len(levels) < 2:
        raise ValueError("Need at least two Z levels to loft a profile.")
    eps = 0.02
    solids: List[m3d.Manifold] = []
    for (z0, w0, d0, r0), (z1, w1, d1, r1) in zip(levels, levels[1:]):
        if z1 <= z0 + 1e-6:
            continue
        if abs(w1 - w0) < 1e-5 and abs(d1 - d0) < 1e-5 and abs(r1 - r0) < 1e-5:
            cs = m3d.CrossSection([_rounded_rect_pts(w0, d0, r0, seg=seg)])
            solids.append(m3d.Manifold.extrude(cs, z1 - z0).translate((0.0, 0.0, z0)))
        else:
            s0 = _rounded_rect_slab(w0, d0, r0, z0, thickness=min(eps, (z1 - z0) * 0.25), seg=seg)
            t1 = min(eps, (z1 - z0) * 0.25)
            s1 = _rounded_rect_slab(w1, d1, r1, z1 - t1, thickness=t1, seg=seg)
            solids.append(m3d.Manifold.batch_hull([s0, s1]))
    return m3d.Manifold.batch_boolean(solids, m3d.OpType.Add)


def _regular_polygon_pts(sides: int, across_flats: float, angle_offset_deg: float = 0.0) -> List[Tuple[float, float]]:
    if sides < 3 or across_flats <= 0.0:
        raise ValueError("Polygon requires sides >= 3 and across_flats > 0.")
    # Circumradius R = (across_flats / 2) / cos(pi / sides)
    circum_r = (across_flats * 0.5) / math.cos(math.pi / sides)
    base_ang = math.radians(angle_offset_deg) + math.pi / sides
    return [
        (circum_r * math.cos(base_ang + 2.0 * math.pi * k / sides), circum_r * math.sin(base_ang + 2.0 * math.pi * k / sides))
        for k in range(sides)
    ]


def gridfinity_baseplate(
    units_x: int,
    units_y: int,
    *,
    pitch: float = GRIDFINITY_PITCH_MM,
    magnet_holes: bool = False,
    magnet_d: float = 6.2,
    magnet_h: float = 2.2,
) -> m3d.Manifold:
    """Build a watertight Gridfinity baseplate (`units_x x units_y` on 42 mm pitch) with 45-deg stepped sockets.

    When `magnet_holes=True`, adds a solid bottom floor with 4 press-fit 6x2 magnet pockets per cell at +/-13 mm.
    """
    if units_x < 1 or units_y < 1:
        raise ValueError(f"Gridfinity baseplate requires units_x >= 1 and units_y >= 1, got ({units_x}, {units_y})")
    if pitch < 20.0:
        raise ValueError(f"Gridfinity pitch must be >= 20mm, got {pitch}")

    total_w = units_x * pitch
    total_d = units_y * pitch
    socket_h = 4.65
    floor_h = (magnet_h + 1.0) if magnet_holes else 0.0
    total_h = floor_h + socket_h

    outer_cs = m3d.CrossSection([_rounded_rect_pts(total_w, total_d, GRIDFINITY_OUTER_RADIUS_MM)])
    plate = m3d.Manifold.extrude(outer_cs, total_h)

    # Socket cavity matches the Gridfinity 45-deg stepped lip profile (bottom 36.1 -> 37.5 -> top 41.8 mm on 42 mm pitch).
    delta = pitch - GRIDFINITY_PITCH_MM
    cut_levels = [
        (floor_h - 0.10, 36.1 + delta, 36.1 + delta, 1.0),
        (floor_h + 0.70, 37.5 + delta, 37.5 + delta, 1.7),
        (floor_h + 2.50, 37.5 + delta, 37.5 + delta, 1.7),
        (floor_h + socket_h + 0.15, 42.1 + delta, 42.1 + delta, 4.0),
    ]
    cell_cutter = _loft_rounded_rect_profile(cut_levels)

    cutters: List[m3d.Manifold] = []
    mag_off = min(GRIDFINITY_MAGNET_OFFSET_MM, (pitch - magnet_d - 4.0) * 0.5)
    mag_cyl = m3d.Manifold.cylinder(magnet_h + 0.10, magnet_d * 0.5, magnet_d * 0.5, 32) if magnet_holes else None

    for ix in range(units_x):
        cx = (ix - (units_x - 1) * 0.5) * pitch
        for iy in range(units_y):
            cy = (iy - (units_y - 1) * 0.5) * pitch
            cutters.append(cell_cutter.translate((cx, cy, 0.0)))
            if mag_cyl is not None:
                for sx in (-1.0, 1.0):
                    for sy in (-1.0, 1.0):
                        cutters.append(
                            mag_cyl.translate((cx + sx * mag_off, cy + sy * mag_off, floor_h - magnet_h))
                        )

    combined_cutters = m3d.Manifold.batch_boolean(cutters, m3d.OpType.Add)
    return plate - combined_cutters


def gridfinity_bin(
    units_x: int,
    units_y: int,
    units_z: int,
    *,
    wall: float = 1.2,
    floor: float = 1.2,
    stackable_lip: bool = True,
    magnet_holes: bool = False,
    pitch: float = GRIDFINITY_PITCH_MM,
    z_unit: float = GRIDFINITY_Z_UNIT_MM,
    magnet_d: float = 6.2,
    magnet_h: float = 2.2,
) -> m3d.Manifold:
    """Build a watertight Gridfinity bin (`units_x x units_y x units_z`) on the 42 mm / 7 mm Z spec.

    Outer XY footprint is `units * 42 - 0.5 mm` (0.25 mm clearance per side inside `gridfinity_baseplate`).
    Height is `units_z * 7 mm` plus an optional 4.4 mm stackable lip.
    """
    if units_x < 1 or units_y < 1 or units_z < 2:
        raise ValueError(
            f"Gridfinity bin requires units_x >= 1, units_y >= 1, units_z >= 2, got ({units_x}, {units_y}, {units_z})"
        )
    if wall < 0.8 or floor < 0.8:
        raise ValueError(f"Gridfinity bin wall and floor must be >= 0.8mm, got wall={wall}, floor={floor}")

    outer_w = units_x * pitch - GRIDFINITY_CLEARANCE_MM
    outer_d = units_y * pitch - GRIDFINITY_CLEARANCE_MM
    foot_h = 4.75
    body_h = units_z * z_unit
    if body_h <= foot_h + floor + 1.0:
        raise ValueError(f"Bin height {body_h:.1f}mm is too shallow for foot ({foot_h}mm) + floor ({floor}mm).")

    # Build one 45-deg stepped base foot per grid cell (35.6 -> 37.2 -> 41.5 mm on 42 mm pitch).
    delta = pitch - GRIDFINITY_PITCH_MM
    foot_levels = [
        (0.0, 35.6 + delta, 35.6 + delta, 0.8),
        (0.8, 37.2 + delta, 37.2 + delta, 1.6),
        (2.6, 37.2 + delta, 37.2 + delta, 1.6),
        (foot_h + 0.05, 41.5 + delta, 41.5 + delta, GRIDFINITY_BIN_RADIUS_MM),
    ]
    foot_proto = _loft_rounded_rect_profile(foot_levels)
    solids: List[m3d.Manifold] = []
    for ix in range(units_x):
        cx = (ix - (units_x - 1) * 0.5) * pitch
        for iy in range(units_y):
            cy = (iy - (units_y - 1) * 0.5) * pitch
            solids.append(foot_proto.translate((cx, cy, 0.0)))

    # Upper bin body from foot_h to body_h (+ optional 4.4 mm stackable lip rim).
    lip_h = 4.4 if stackable_lip else 0.0
    total_h = body_h + lip_h
    body_cs = m3d.CrossSection([_rounded_rect_pts(outer_w, outer_d, GRIDFINITY_BIN_RADIUS_MM)])
    solids.append(m3d.Manifold.extrude(body_cs, total_h - foot_h).translate((0.0, 0.0, foot_h)))
    bin_solid = m3d.Manifold.batch_boolean(solids, m3d.OpType.Add)

    # Hollow interior cavity starting at z = foot_h + floor.
    inner_w = outer_w - 2.0 * wall
    inner_d = outer_d - 2.0 * wall
    if inner_w <= 2.0 or inner_d <= 2.0:
        raise ValueError(f"Wall thickness {wall}mm leaves no interior cavity in {outer_w:.1f}x{outer_d:.1f}mm bin.")
    inner_r = max(0.6, GRIDFINITY_BIN_RADIUS_MM - wall)
    cav_z0 = foot_h + floor
    if stackable_lip:
        # Stepped inner lip profile matching the Gridfinity base foot so another bin nests cleanly on top.
        lip_step = min(1.9, wall + 0.7)
        cav_levels = [
            (cav_z0, inner_w, inner_d, inner_r),
            (body_h, inner_w, inner_d, inner_r),
            (body_h + 1.8, inner_w, inner_d, inner_r),
            (total_h + 0.10, outer_w - 2.0 * max(0.8, wall - 0.2), outer_d - 2.0 * max(0.8, wall - 0.2), max(0.8, GRIDFINITY_BIN_RADIUS_MM - 0.8)),
        ]
        # Inset a crisp 45-deg ledge just below the top lip if wall allows.
        if inner_w > 2.0 * lip_step + 4.0 and inner_d > 2.0 * lip_step + 4.0:
            cav_levels = [
                (cav_z0, inner_w, inner_d, inner_r),
                (body_h - 0.2, inner_w, inner_d, inner_r),
                (body_h + 0.8, inner_w - 2.0 * 0.8, inner_d - 2.0 * 0.8, max(0.5, inner_r - 0.8)),
                (body_h + 2.4, inner_w - 2.0 * 0.8, inner_d - 2.0 * 0.8, max(0.5, inner_r - 0.8)),
                (total_h + 0.10, outer_w - 1.6, outer_d - 1.6, max(0.8, GRIDFINITY_BIN_RADIUS_MM - 0.8)),
            ]
        cavity = _loft_rounded_rect_profile(cav_levels)
    else:
        cav_cs = m3d.CrossSection([_rounded_rect_pts(inner_w, inner_d, inner_r)])
        cavity = m3d.Manifold.extrude(cav_cs, total_h - cav_z0 + 0.10).translate((0.0, 0.0, cav_z0))

    cutters: List[m3d.Manifold] = [cavity]
    if magnet_holes:
        mag_off = min(GRIDFINITY_MAGNET_OFFSET_MM, (pitch - magnet_d - 4.0) * 0.5)
        mag_cyl = m3d.Manifold.cylinder(magnet_h + 0.05, magnet_d * 0.5, magnet_d * 0.5, 32)
        for ix in range(units_x):
            cx = (ix - (units_x - 1) * 0.5) * pitch
            for iy in range(units_y):
                cy = (iy - (units_y - 1) * 0.5) * pitch
                for sx in (-1.0, 1.0):
                    for sy in (-1.0, 1.0):
                        cutters.append(mag_cyl.translate((cx + sx * mag_off, cy + sy * mag_off, -0.05)))

    combined_cutters = m3d.Manifold.batch_boolean(cutters, m3d.OpType.Add)
    return bin_solid - combined_cutters


def multiboard_snap(
    clearance: float = 0.15,
    *,
    height: float = 6.4,
    flush: bool = True,
) -> m3d.Manifold:
    """Build a watertight Multiboard octagonal press-fit snap plug (25 mm grid spec, Z=0 base)."""
    if clearance < 0.0 or clearance > 1.0:
        raise ValueError(f"Multiboard snap clearance must be in [0.0, 1.0] mm, got {clearance}")
    if height < 3.0:
        raise ValueError(f"Multiboard snap height must be >= 3.0mm, got {height}")

    body_flats = MULTIBOARD_SNAP_FLATS_MM - 2.0 * clearance
    tip_flats = max(body_flats - 1.4, 6.0)
    chamfer_h = 0.8
    flange_h = 1.2 if flush else 0.0
    flange_flats = MULTIBOARD_SNAP_FLATS_MM + 2.2

    parts: List[m3d.Manifold] = []
    if flush:
        flange_cs = m3d.CrossSection([_regular_polygon_pts(8, flange_flats)])
        parts.append(m3d.Manifold.extrude(flange_cs, flange_h))

    body_cs = m3d.CrossSection([_regular_polygon_pts(8, body_flats)])
    parts.append(m3d.Manifold.extrude(body_cs, height - chamfer_h).translate((0.0, 0.0, 0.0)))

    # 45-deg lead-in chamfer at the insertion tip
    tip_base = m3d.Manifold.extrude(body_cs, 0.04).translate((0.0, 0.0, height - chamfer_h - 0.02))
    tip_top_cs = m3d.CrossSection([_regular_polygon_pts(8, tip_flats)])
    tip_top = m3d.Manifold.extrude(tip_top_cs, 0.04).translate((0.0, 0.0, height - 0.04))
    parts.append(m3d.Manifold.batch_hull([tip_base, tip_top]))

    return m3d.Manifold.batch_boolean(parts, m3d.OpType.Add)


def multiboard_tile_mount(
    cols: int = 1,
    rows: int = 1,
    *,
    pitch: float = MULTIBOARD_PITCH_MM,
    plate_thickness: float = 3.0,
    clearance: float = 0.15,
    snap_height: float = 6.4,
) -> m3d.Manifold:
    """Build a watertight Multiboard mounting plate with `cols x rows` octagonal snaps on exact 25 mm pitch."""
    if cols < 1 or rows < 1:
        raise ValueError(f"Multiboard mount requires cols >= 1 and rows >= 1, got ({cols}, {rows})")
    if plate_thickness < 1.5:
        raise ValueError(f"Multiboard mount plate_thickness must be >= 1.5mm, got {plate_thickness}")

    plate_w = cols * pitch
    plate_d = rows * pitch
    plate_cs = m3d.CrossSection([_rounded_rect_pts(plate_w, plate_d, 3.0)])
    solids: List[m3d.Manifold] = [m3d.Manifold.extrude(plate_cs, plate_thickness)]

    snap_proto = multiboard_snap(clearance=clearance, height=snap_height, flush=False)
    for ix in range(cols):
        cx = (ix - (cols - 1) * 0.5) * pitch
        for iy in range(rows):
            cy = (iy - (rows - 1) * 0.5) * pitch
            # Overlap by 0.1 mm into plate top for crisp non-coplanar boolean union
            solids.append(snap_proto.translate((cx, cy, plate_thickness - 0.10)))

    return m3d.Manifold.batch_boolean(solids, m3d.OpType.Add)
