"""Proven Bambu P2S hardware pocket cutters: magnets, wall keyholes, Cherry MX switches, curved inlays, and wind-up walkers."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import manifold3d as m3d

RadiusSpec = Union[float, int, Tuple[float, float], Sequence[Tuple[float, float]]]


def _parse_radius_knots(radius_spec: RadiusSpec, half_span: float) -> List[Tuple[float, float]]:
    """Normalize a constant, 2-value linear taper, or piecewise-linear [(z_rel, r), ...] profile into sorted knots.

    Rejects unrestricted callables so inner ridges or bevel steps can never be missed between sample heights.
    """
    if callable(radius_spec):
        raise ValueError(
            "Callable radius profiles cannot be certified analytically for hidden ridges; pass a float, "
            "(r_bottom, r_top) taper tuple, or explicit sorted [(z_rel, radius_mm), ...] knot list."
        )
    if isinstance(radius_spec, (int, float)) and not isinstance(radius_spec, bool):
        val = float(radius_spec)
        if not math.isfinite(val) or val <= 0.0:
            raise ValueError(f"Radius must be finite and > 0, got {radius_spec!r}")
        return [(-half_span, val), (half_span, val)]

    if isinstance(radius_spec, (tuple, list)) and len(radius_spec) == 2 and all(
        isinstance(x, (int, float)) and not isinstance(x, bool) for x in radius_spec
    ):
        r_bot, r_top = float(radius_spec[0]), float(radius_spec[1])
        if not (math.isfinite(r_bot) and math.isfinite(r_top)) or r_bot <= 0.0 or r_top <= 0.0:
            raise ValueError(f"Linear radius taper values must be finite and > 0, got {radius_spec!r}")
        return [(-half_span, r_bot), (half_span, r_top)]

    if isinstance(radius_spec, (tuple, list)) and len(radius_spec) >= 2 and all(
        isinstance(item, (tuple, list)) and len(item) == 2 for item in radius_spec
    ):
        knots: List[Tuple[float, float]] = []
        for z_raw, r_raw in radius_spec:
            zf, rf = float(z_raw), float(r_raw)
            if not (math.isfinite(zf) and math.isfinite(rf)) or rf <= 0.0:
                raise ValueError(f"Invalid radius knot ({z_raw!r}, {r_raw!r}); z must be finite and r > 0.")
            if knots and zf <= knots[-1][0]:
                raise ValueError("Piecewise-linear radius knots must have strictly increasing z_rel values.")
            knots.append((zf, rf))
        if knots[0][0] > -half_span + 1e-6 or knots[-1][0] < half_span - 1e-6:
            raise ValueError(
                f"Piecewise-linear radius knots [{knots[0][0]:.3f}, {knots[-1][0]:.3f}] must cover full "
                f"footprint [{-half_span:.3f}, {half_span:.3f}]."
            )
        # Clip knot list strictly to [-half_span, +half_span] using exact linear interpolation at endpoints
        def _interp(z_target: float) -> float:
            for (za, ra), (zb, rb) in zip(knots, knots[1:]):
                if za - 1e-9 <= z_target <= zb + 1e-9:
                    t = 0.0 if abs(zb - za) < 1e-12 else (z_target - za) / (zb - za)
                    return ra + (rb - ra) * t
            return knots[-1][1]

        clipped: List[Tuple[float, float]] = [(-half_span, _interp(-half_span))]
        for zf, rf in knots:
            if -half_span + 1e-9 < zf < half_span - 1e-9:
                clipped.append((zf, rf))
        clipped.append((half_span, _interp(half_span)))
        return clipped

    raise ValueError(
        f"Unsupported radius profile {radius_spec!r}; pass a float, (r_bottom, r_top) tuple, "
        "or sorted [(z_rel, radius_mm), ...] piecewise-linear knots."
    )


def _exact_chord_bounds_circular(
    knots: Sequence[Tuple[float, float]],
    pocket_r: float,
) -> Tuple[float, float, float]:
    """Compute exact (r_outer_min_chord, r_outer_max, max_sagitta) over piecewise-linear knots for a circular pocket.

    On each linear segment r(z) = a*z + b, f(z) = r(z)^2 - (pocket_r^2 - z^2) = (a^2 + 1)*z^2 + 2*a*b*z + (b^2 - pocket_r^2)
    is strictly convex in z, so its exact minimum on [za, zb] occurs at za, zb, or z* = -a*b / (a^2 + 1).
    """
    min_chord2 = math.inf
    max_r = -math.inf
    max_sag = 0.0
    for (za, ra), (zb, rb) in zip(knots, knots[1:]):
        max_r = max(max_r, ra, rb)
        dz = zb - za
        a = 0.0 if abs(dz) < 1e-12 else (rb - ra) / dz
        b = ra - a * za
        candidates = [za, zb]
        z_star = -(a * b) / (a * a + 1.0)
        if za < z_star < zb:
            candidates.append(z_star)
        if za < 0.0 < zb:
            candidates.append(0.0)
        # Exact stationary point(s) of sagitta s(z) = r(z) - sqrt(r(z)^2 - (pocket_r^2 - z^2)):
        # (a^2 + 1) * z^2 + 2*a*b*z + a^2 * pocket_r^2 = 0
        qa = a * a + 1.0
        qb = 2.0 * a * b
        qc = a * a * pocket_r * pocket_r
        disc = qb * qb - 4.0 * qa * qc
        if disc >= 0.0:
            sq = math.sqrt(disc)
            for z_sag in ((-qb + sq) / (2.0 * qa), (-qb - sq) / (2.0 * qa)):
                if za < z_sag < zb:
                    candidates.append(z_sag)
        for zc in candidates:
            rc = a * zc + b
            hc2 = max(0.0, pocket_r * pocket_r - zc * zc)
            hc = math.sqrt(hc2)
            if rc <= hc + 0.5:
                raise ValueError(
                    f"Magnet pocket diameter {2.0 * pocket_r:.2f}mm is too wide for cylinder outer radius "
                    f"{rc:.2f}mm at z_rel={zc:.2f}mm."
                )
            chord2 = rc * rc - hc2
            if chord2 < min_chord2:
                min_chord2 = chord2
            sag = rc - math.sqrt(chord2)
            if sag > max_sag:
                max_sag = sag
    return math.sqrt(min_chord2), max_r, max_sag


def _exact_chord_bounds_rect(
    knots: Sequence[Tuple[float, float]],
    half_w: float,
    with_bezel: bool,
) -> Tuple[float, float, float]:
    """Compute exact (y_chord_min, r_outer_min, r_outer_max) over piecewise-linear knots for a rectangular pocket."""
    min_r = min(r for _, r in knots)
    max_r = max(r for _, r in knots)
    if min_r > half_w + 0.5:
        y_chord_min = math.sqrt(min_r * min_r - half_w * half_w)
    elif not with_bezel:
        raise ValueError(
            f"Flat inlay pocket width {2.0 * half_w:.2f}mm exceeds safe cylinder width for min outer radius "
            f"{min_r:.2f}mm. Narrow the tile or set with_bezel=True."
        )
    else:
        y_chord_min = 0.0
    return y_chord_min, min_r, max_r


def _rounded_rect_cs(width: float, height: float, corner_radius: float, seg: int = 8) -> m3d.CrossSection:
    r = max(0.0, min(float(corner_radius), width * 0.48, height * 0.48))
    if r < 1e-4:
        hw, hh = width * 0.5, height * 0.5
        return m3d.CrossSection([[(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]])
    pts = []
    corners = (
        (width * 0.5 - r, height * 0.5 - r, 0.0, math.pi * 0.5),
        (-width * 0.5 + r, height * 0.5 - r, math.pi * 0.5, math.pi),
        (-width * 0.5 + r, -height * 0.5 + r, math.pi, math.pi * 1.5),
        (width * 0.5 - r, -height * 0.5 + r, math.pi * 1.5, math.pi * 2.0),
    )
    for cx, cy, a0, a1 in corners:
        for i in range(seg + 1):
            a = a0 + (a1 - a0) * (i / seg)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return m3d.CrossSection([pts])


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


def radial_magnet_pocket(
    spec: str = "6x3",
    outer_radius_mm: RadiusSpec = 25.0,
    inner_radius_mm: Optional[RadiusSpec] = None,
    clearance_mm: float = 0.20,
    extra_depth_mm: float = 0.20,
    min_inner_wall_mm: float = 1.2,
    add_flat_boss: bool = False,
    boss_seat_radius_mm: Optional[float] = None,
    boss_wall_mm: float = 1.6,
    azimuth_deg: float = 0.0,
    segments: int = 36,
) -> Tuple[m3d.Manifold, Optional[m3d.Manifold], Dict[str, Any]]:
    """Build a radial magnet pocket cutter (and optional flat seating boss) for curved or beveled cylindrical walls.

    Centered at Z=0 on the Z-axis cylinder, opening outward along -Y when azimuth_deg=0 (positive azimuth rotates CCW
    around +Z, placing -38 deg on viewer-left and +38 deg on viewer-right when facing -Y).

    Evaluates worst-case outer chord sagitta and inner cavity envelope across the entire vertical footprint
    z_rel in [-pocket_r, +pocket_r]. When add_flat_boss=True, union boss_solid onto the host BEFORE subtracting cutter:
        host = (host + boss) - cutter
    """
    parts = [float(x) for x in spec.strip().lower().split("x")]
    if len(parts) != 2:
        raise ValueError(f"radial_magnet_pocket expects a round 'DxT' spec (e.g. '6x3'), got {spec!r}")
    dia, thick = parts
    if dia <= 0.0 or thick <= 0.0:
        raise ValueError(f"Magnet diameter and thickness must be > 0, got {spec!r}")
    if clearance_mm < 0.0 or extra_depth_mm < 0.0 or min_inner_wall_mm < 0.0:
        raise ValueError("clearance_mm, extra_depth_mm, and min_inner_wall_mm must be >= 0")

    pocket_dia = dia + clearance_mm
    pocket_r = pocket_dia * 0.5
    pocket_depth = thick + extra_depth_mm

    # Exact analytic bounds over piecewise-linear knots across z_rel in [-pocket_r, +pocket_r]
    outer_knots = _parse_radius_knots(outer_radius_mm, pocket_r)
    r_outer_min_chord, r_outer_max, sagitta_mm = _exact_chord_bounds_circular(outer_knots, pocket_r)
    if inner_radius_mm is not None:
        inner_knots = _parse_radius_knots(inner_radius_mm, pocket_r)
        r_inner_max: Optional[float] = max(r for _, r in inner_knots)
    else:
        r_inner_max = None

    boss_solid: Optional[m3d.Manifold] = None
    if add_flat_boss:
        min_safe_seat = (
            (r_inner_max + min_inner_wall_mm + pocket_depth)
            if r_inner_max is not None
            else (r_outer_max + 0.5)
        )
        r_seat = float(boss_seat_radius_mm) if boss_seat_radius_mm is not None else max(r_outer_max + 0.5, min_safe_seat)
        if not math.isfinite(r_seat) or r_seat < r_outer_min_chord - 1e-6:
            raise ValueError(
                f"boss_seat_radius_mm ({r_seat:.2f}mm) must be >= min outer chord radius ({r_outer_min_chord:.2f}mm)."
            )
        r_bottom = r_seat - pocket_depth
        if r_inner_max is not None and (r_bottom - r_inner_max) < (min_inner_wall_mm - 1e-9):
            raise ValueError(
                f"Radial magnet boss bottom ({r_bottom:.2f}mm) leaves only {r_bottom - r_inner_max:.2f}mm "
                f"above inner cavity ({r_inner_max:.2f}mm); need >= {min_inner_wall_mm:.2f}mm. "
                "Increase boss_seat_radius_mm."
            )
        boss_r = pocket_r + max(0.8, float(boss_wall_mm))
        # Boss anchor MUST sit strictly inside existing host wall material (never detached outside outer_radius)
        # and outside any internal cavity so unioning (host + boss) forms one attached manifold without cavity intrusion.
        attach_margin = 0.4
        r_anchor_max = r_outer_min_chord - attach_margin
        r_anchor_min = (r_inner_max + attach_margin) if r_inner_max is not None else 1.0
        if r_anchor_max < r_anchor_min - 1e-9:
            raise ValueError(
                f"Host wall between inner cavity ({r_inner_max:.2f}mm) and min outer chord ({r_outer_min_chord:.2f}mm) "
                f"is only {r_outer_min_chord - r_inner_max:.2f}mm thick; need >= {2.0 * attach_margin:.2f}mm to attach a raised boss safely."
            )
        r_anchor = max(r_anchor_min, min(r_anchor_max, r_bottom - 1.0))
        boss_len = r_seat - r_anchor
        # Self-supporting 45-degree underside teardrop boss via convex hull of horizontal boss cylinder + lower anchor slice
        front_cyl = m3d.Manifold.cylinder(boss_len, boss_r, boss_r, segments).translate((0.0, 0.0, r_anchor)).rotate((90.0, 0.0, 0.0))
        lower_drop = max(1.0, r_seat - r_outer_min_chord + 1.0)
        anchor_disc = (
            m3d.Manifold.cylinder(min(1.5, boss_len), boss_r * 0.85, boss_r * 0.85, segments)
            .translate((0.0, 0.0, r_anchor))
            .rotate((90.0, 0.0, 0.0))
            .translate((0.0, 0.0, -lower_drop))
        )
        boss_solid = m3d.Manifold.batch_hull([front_cyl, anchor_disc])
        cutter_end = r_seat + 2.0
    else:
        r_seat = r_outer_min_chord
        r_bottom = r_outer_min_chord - pocket_depth
        if r_bottom <= 0.5:
            raise ValueError(
                f"Radial magnet pocket bottom ({r_bottom:.2f}mm) reaches cylinder axis; pass add_flat_boss=True."
            )
        if r_inner_max is not None and (r_bottom - r_inner_max) < (min_inner_wall_mm - 1e-9):
            raise ValueError(
                f"Flush radial magnet pocket bottom ({r_bottom:.2f}mm) leaves only {r_bottom - r_inner_max:.2f}mm "
                f"above inner radius ({r_inner_max:.2f}mm); need >= {min_inner_wall_mm:.2f}mm. "
                "Use add_flat_boss=True or thicken the outer wall."
            )
        cutter_end = r_outer_max + 2.0

    # Cylinder from z=r_bottom to z=cutter_end; rotate(+90 around X) maps +Z -> -Y
    cutter = (
        m3d.Manifold.cylinder(cutter_end - r_bottom, pocket_r, pocket_r, segments)
        .translate((0.0, 0.0, r_bottom))
        .rotate((90.0, 0.0, 0.0))
    )

    if abs(azimuth_deg) > 1e-9:
        cutter = cutter.rotate((0.0, 0.0, float(azimuth_deg)))
        if boss_solid is not None:
            boss_solid = boss_solid.rotate((0.0, 0.0, float(azimuth_deg)))

    remaining_wall = round(r_bottom - r_inner_max, 3) if r_inner_max is not None else None
    meta: Dict[str, Any] = {
        "spec": spec,
        "pocket_diameter_mm": round(pocket_dia, 3),
        "pocket_depth_mm": round(pocket_depth, 3),
        "r_bottom_mm": round(r_bottom, 3),
        "r_outer_min_chord_mm": round(r_outer_min_chord, 3),
        "r_outer_max_mm": round(r_outer_max, 3),
        "r_inner_max_mm": round(r_inner_max, 3) if r_inner_max is not None else None,
        "remaining_inner_wall_mm": remaining_wall,
        "sagitta_mm": round(sagitta_mm, 3),
        "add_flat_boss": bool(add_flat_boss),
        "boss_seat_radius_mm": round(r_seat, 3) if add_flat_boss else None,
        "azimuth_deg": float(azimuth_deg),
        "boolean_order": "(host + boss) - cutter" if add_flat_boss else "host - cutter",
    }
    return cutter, boss_solid, meta


def flat_inlay_pocket_on_cylinder(
    width_mm: float,
    height_mm: float,
    tile_thickness_mm: float,
    outer_radius_mm: RadiusSpec,
    corner_radius_mm: float = 2.5,
    clearance_xy_mm: float = 0.30,
    depth_margin_mm: float = 0.20,
    inner_radius_mm: Optional[RadiusSpec] = None,
    min_inner_wall_mm: float = 1.2,
    with_bezel: bool = False,
    bezel_wall_mm: float = 2.0,
    bezel_seat_y_mm: Optional[float] = None,
    azimuth_deg: float = 0.0,
) -> Tuple[m3d.Manifold, Optional[m3d.Manifold], Dict[str, Any]]:
    """Build a flat-tile recess cutter (and optional self-supporting surround bezel) on a curved or tapered body.

    Centered at Z=0 opening along -Y (when azimuth_deg=0). Evaluates worst-case outer chord depth and inner cavity
    envelope across the full vertical tile height z_rel in [-pocket_h/2, +pocket_h/2]. When with_bezel=True, union
    bezel_solid onto the host BEFORE subtracting pocket_cutter:
        host = (host + bezel) - pocket_cutter
    """
    if width_mm <= 0.0 or height_mm <= 0.0 or tile_thickness_mm <= 0.0:
        raise ValueError("width_mm, height_mm, and tile_thickness_mm must be > 0")
    if clearance_xy_mm < 0.0 or depth_margin_mm < 0.0 or min_inner_wall_mm < 0.0:
        raise ValueError("clearance_xy_mm, depth_margin_mm, and min_inner_wall_mm must be >= 0")

    pocket_w = float(width_mm) + 2.0 * float(clearance_xy_mm)
    pocket_h = float(height_mm) + 2.0 * float(clearance_xy_mm)
    half_w = pocket_w * 0.5
    half_h = pocket_h * 0.5
    pocket_depth = float(tile_thickness_mm) + float(depth_margin_mm)

    outer_knots = _parse_radius_knots(outer_radius_mm, half_h)
    y_chord_min, r_outer_min, r_outer_max = _exact_chord_bounds_rect(outer_knots, half_w, with_bezel=with_bezel)
    if inner_radius_mm is not None:
        inner_knots = _parse_radius_knots(inner_radius_mm, half_h)
        r_inner_max: Optional[float] = max(r for _, r in inner_knots)
    else:
        r_inner_max = None

    bezel_solid: Optional[m3d.Manifold] = None
    if with_bezel:
        min_safe_seat = (
            (r_inner_max + min_inner_wall_mm + pocket_depth)
            if r_inner_max is not None
            else (r_outer_max + 0.5)
        )
        y_seat = float(bezel_seat_y_mm) if bezel_seat_y_mm is not None else max(r_outer_max + 0.5, min_safe_seat)
        if not math.isfinite(y_seat) or y_seat <= 0.0:
            raise ValueError(f"bezel_seat_y_mm must be finite and > 0, got {bezel_seat_y_mm!r}")
        y_back = y_seat - pocket_depth
        if r_inner_max is not None and (y_back - r_inner_max) < (min_inner_wall_mm - 1e-9):
            raise ValueError(
                f"Bezel pocket back ({y_back:.2f}mm) leaves only {y_back - r_inner_max:.2f}mm above inner cavity "
                f"({r_inner_max:.2f}mm); need >= {min_inner_wall_mm:.2f}mm. Increase bezel_seat_y_mm."
            )
        bw = pocket_w + 2.0 * float(bezel_wall_mm)
        bh = pocket_h + 2.0 * float(bezel_wall_mm)
        br = corner_radius_mm + float(bezel_wall_mm)
        # Bezel anchor MUST penetrate inside existing host outer wall while staying outside any internal cavity.
        attach_margin = 0.4
        host_attach_surface = y_chord_min if y_chord_min > 0.0 else r_outer_min
        y_anchor_max = host_attach_surface - attach_margin
        y_anchor_min = (r_inner_max + attach_margin) if r_inner_max is not None else 1.0
        if y_anchor_max < y_anchor_min - 1e-9:
            raise ValueError(
                f"Host wall between inner cavity ({r_inner_max:.2f}mm) and bezel attachment surface "
                f"({host_attach_surface:.2f}mm) is only {host_attach_surface - r_inner_max:.2f}mm; "
                f"need >= {2.0 * attach_margin:.2f}mm to attach a bezel safely without detaching or breaching."
            )
        y_anchor = max(y_anchor_min, min(y_anchor_max, y_back - 1.0))
        bezel_len = y_seat - y_anchor
        front_cs = _rounded_rect_cs(bw, bh, br, seg=8)
        front_box = m3d.Manifold.extrude(front_cs, bezel_len).translate((0.0, 0.0, y_anchor)).rotate((90.0, 0.0, 0.0))
        lower_drop = max(1.0, y_seat - max(y_chord_min, y_anchor) + 1.0)
        anchor_slab = (
            m3d.Manifold.extrude(_rounded_rect_cs(bw * 0.92, bh * 0.92, br * 0.9, seg=8), min(1.5, bezel_len))
            .translate((0.0, 0.0, y_anchor))
            .rotate((90.0, 0.0, 0.0))
            .translate((0.0, 0.0, -lower_drop))
        )
        bezel_solid = m3d.Manifold.batch_hull([front_box, anchor_slab])
        cutter_end = y_seat + 2.0
    else:
        y_seat = y_chord_min
        y_back = y_chord_min - pocket_depth
        if y_back <= 0.5:
            raise ValueError(
                f"Flush flat inlay pocket back ({y_back:.2f}mm) reaches cylinder center; narrow the tile or pass with_bezel=True."
            )
        if r_inner_max is not None and (y_back - r_inner_max) < (min_inner_wall_mm - 1e-9):
            raise ValueError(
                f"Flush flat inlay pocket back ({y_back:.2f}mm) leaves only {y_back - r_inner_max:.2f}mm "
                f"above inner cavity ({r_inner_max:.2f}mm); need >= {min_inner_wall_mm:.2f}mm. "
                "Narrow the tile or set with_bezel=True."
            )
        cutter_end = r_outer_max + 2.0

    pocket_cs = _rounded_rect_cs(pocket_w, pocket_h, corner_radius_mm + clearance_xy_mm, seg=8)
    pocket_cutter = (
        m3d.Manifold.extrude(pocket_cs, cutter_end - y_back)
        .translate((0.0, 0.0, y_back))
        .rotate((90.0, 0.0, 0.0))
    )

    if abs(azimuth_deg) > 1e-9:
        pocket_cutter = pocket_cutter.rotate((0.0, 0.0, float(azimuth_deg)))
        if bezel_solid is not None:
            bezel_solid = bezel_solid.rotate((0.0, 0.0, float(azimuth_deg)))

    remaining_wall = round(y_back - r_inner_max, 3) if r_inner_max is not None else None
    meta: Dict[str, Any] = {
        "pocket_width_mm": round(pocket_w, 3),
        "pocket_height_mm": round(pocket_h, 3),
        "pocket_depth_mm": round(pocket_depth, 3),
        "y_back_mm": round(y_back, 3),
        "y_chord_min_mm": round(y_chord_min, 3),
        "r_outer_max_mm": round(r_outer_max, 3),
        "r_inner_max_mm": round(r_inner_max, 3) if r_inner_max is not None else None,
        "remaining_inner_wall_mm": remaining_wall,
        "with_bezel": bool(with_bezel),
        "bezel_seat_y_mm": round(y_seat, 3) if with_bezel else None,
        "azimuth_deg": float(azimuth_deg),
        "boolean_order": "(host + bezel) - pocket_cutter" if with_bezel else "host - pocket_cutter",
    }
    return pocket_cutter, bezel_solid, meta


_FACE_TO_KEY_AXIS: Dict[str, Tuple[str, float]] = {
    "-Y": ("-X", 180.0),
    "+Y": ("+X", 0.0),
    "+X": ("-Y", -90.0),
    "-X": ("+Y", 90.0),
}


def windup_walker_cavity(
    collar_od_mm: float = 30.0,
    collar_height_mm: float = 8.8,
    dome_lower_od_mm: float = 27.5,
    dome_upper_od_mm: float = 21.0,
    dome_height_mm: float = 36.5,
    key_z_mm: float = 10.5,
    key_knob_dia_mm: float = 9.5,
    face_dir: str = "-Y",
    radial_clearance_mm: float = 0.25,
    rib_count: int = 6,
    rib_interference_mm: float = 0.15,
    rib_width_mm: float = 1.6,
    lead_in_chamfer_mm: float = 1.0,
    top_pad_clearance_mm: float = 0.25,
    key_slot_width_mm: float = 11.6,
    keyway_outer_radius_mm: float = 30.0,
    roof_mode: str = "stepped_ring",
    segments: int = 48,
) -> Tuple[m3d.Manifold, Dict[str, Any]]:
    """Build a calibrated clockwork wind-up walker cavity cutter with forward-walking keyway, friction ribs, and dome stop.

    Verifies the forward-walking right-hand rule (key on character's right / viewer's left: face='-Y' -> key='-X').
    Subtracts inward-projecting crush/friction ribs from the cavity cutter BEFORE unioning the through-wall arched
    keyway slot so ribs grip the tapered dome snugly without ever obstructing the wind-up key.
    """
    face_norm = face_dir.strip().upper()
    if face_norm not in _FACE_TO_KEY_AXIS:
        raise ValueError(f"Unsupported face_dir {face_dir!r}; choose from {sorted(_FACE_TO_KEY_AXIS)}")
    roof_norm = roof_mode.strip().lower()
    if roof_norm not in ("stepped_ring", "bridged_flat"):
        raise ValueError(f"Unsupported roof_mode {roof_mode!r}; expected 'stepped_ring' or 'bridged_flat'")
    if collar_od_mm <= 0 or dome_lower_od_mm <= 0 or dome_upper_od_mm <= 0 or dome_height_mm <= collar_height_mm + 2.0:
        raise ValueError("Invalid walker dome dimensions; dome_height_mm must exceed collar_height_mm + 2.0mm")
    if radial_clearance_mm < 0 or rib_interference_mm < 0 or rib_count < 0:
        raise ValueError("radial_clearance_mm, rib_interference_mm, and rib_count must be >= 0")
    if key_slot_width_mm < key_knob_dia_mm + 1.0:
        raise ValueError(
            f"key_slot_width_mm ({key_slot_width_mm:.2f}mm) must be >= key_knob_dia_mm + 1.0mm ({key_knob_dia_mm + 1.0:.2f}mm)"
        )

    key_axis, key_rot_deg = _FACE_TO_KEY_AXIS[face_norm]
    r_col = collar_od_mm * 0.5 + radial_clearance_mm
    r_dome_low = dome_lower_od_mm * 0.5 + radial_clearance_mm
    r_dome_high = dome_upper_od_mm * 0.5 + radial_clearance_mm
    top_contact_z = dome_height_mm + top_pad_clearance_mm
    z_trans = collar_height_mm + 1.0

    # 2D revolved cavity profile (radius, height); Manifold.revolve revolves around +Z
    pts = [
        (0.0, -0.5),
        (r_col + lead_in_chamfer_mm, -0.5),
        (r_col + lead_in_chamfer_mm, 0.0),
        (r_col, max(0.2, lead_in_chamfer_mm)),
        (r_col, collar_height_mm),
        (r_dome_low, z_trans),
        (r_dome_high, top_contact_z),
    ]
    if roof_norm == "stepped_ring":
        ring_width = min(2.5, max(1.2, r_dome_high * 0.25))
        r_ring_inner = max(2.0, r_dome_high - ring_width)
        apex_z = top_contact_z + r_ring_inner
        pts.extend([(r_ring_inner, top_contact_z), (0.0, apex_z)])
    else:
        apex_z = top_contact_z
        pts.append((0.0, top_contact_z))

    cavity = m3d.Manifold.revolve(m3d.CrossSection([pts]), segments)

    # Subtract inward-projecting vertical friction ribs from the cavity cutter so they remain solid inside the shell.
    # Rib total radial projection from the cleared cavity wall = radial_clearance_mm + rib_interference_mm.
    rib_proj = radial_clearance_mm + rib_interference_mm
    if rib_count > 0 and rib_proj > 0.05:
        z_rib_bot = z_trans + 1.0
        z_rib_top = top_contact_z - 1.0
        if z_rib_top > z_rib_bot + 2.0:
            # Interpolate tapered dome cavity wall radius at z_rib_bot and z_rib_top
            def _r_wall(z_val: float) -> float:
                u = (z_val - z_trans) / (top_contact_z - z_trans)
                return r_dome_low + (r_dome_high - r_dome_low) * u

            r_bot_wall = _r_wall(z_rib_bot)
            r_top_wall = _r_wall(z_rib_top)
            rib_chamfer = min(2.0, (z_rib_top - z_rib_bot) * 0.25)
            r_chamfer_wall = _r_wall(z_rib_bot + rib_chamfer)
            # 2D rib cross-section in XZ (extruded along Y by rib_width_mm): inner face sits parallel to dome at r_wall - rib_proj
            rib_xz = [
                (r_bot_wall + 1.0, z_rib_bot),
                (r_top_wall + 1.0, z_rib_top),
                (r_top_wall - rib_proj, z_rib_top),
                (r_chamfer_wall - rib_proj, z_rib_bot + rib_chamfer),
                (r_bot_wall, z_rib_bot),
            ]
            # Extrude along +Z by rib_width_mm, center, then rotate(+90 around X) so profile (x, z_prof) -> (x, y_width, z_prof)
            rib_proto = (
                m3d.Manifold.extrude(m3d.CrossSection([rib_xz]), rib_width_mm)
                .translate((0.0, 0.0, -rib_width_mm * 0.5))
                .rotate((90.0, 0.0, 0.0))
            )
            ribs = None
            for k in range(rib_count):
                ang = (360.0 * k) / rib_count
                rk = rib_proto.rotate((0.0, 0.0, ang))
                ribs = rk if ribs is None else (ribs + rk)
            if ribs is not None:
                cavity = cavity - ribs

    # Union the through-wall arched keyway AFTER subtracting ribs so ribs can never block the wind-up key
    arch_r = key_slot_width_mm * 0.5
    arch_center_z = max(key_z_mm + key_knob_dia_mm * 0.5, key_z_mm + arch_r * 0.4)
    key_len = max(float(keyway_outer_radius_mm), r_col + 6.0)
    key_rect = m3d.Manifold.cube((key_len, key_slot_width_mm, arch_center_z + 0.5), center=False).translate(
        (0.0, -arch_r, -0.5)
    )
    key_arch = (
        m3d.Manifold.cylinder(key_len, arch_r, arch_r, 24)
        .rotate((0.0, 90.0, 0.0))
        .translate((0.0, 0.0, arch_center_z))
    )
    keyway = (key_rect + key_arch).rotate((0.0, 0.0, key_rot_deg))
    cavity = cavity + keyway

    meta: Dict[str, Any] = {
        "face_dir": face_norm,
        "key_axis": key_axis,
        "key_rot_deg": key_rot_deg,
        "collar_bore_dia_mm": round(2.0 * r_col, 3),
        "top_contact_z_mm": round(top_contact_z, 3),
        "apex_z_mm": round(apex_z, 3),
        "rib_count": int(rib_count),
        "rib_projection_mm": round(rib_proj, 3),
        "rib_interference_mm": round(rib_interference_mm, 3),
        "roof_mode": roof_norm,
        "requires_bridge_coupon_check": roof_norm == "bridged_flat",
        "recommended_max_shell_weight_g": 20.0,
        "recommended_max_shell_height_mm": 52.0,
    }
    return cavity, meta


def scaled_with_preserved_hardware(
    uncut_body: m3d.Manifold,
    scale_xyz: Union[float, Sequence[float]],
    hardware_features: Sequence[Dict[str, Any]],
) -> Tuple[m3d.Manifold, List[float]]:
    """Scale an UNCUT source body while keeping physical hardware cavities at exact 1:1 dimensions.

    `uncut_body` must be the solid body BEFORE any hardware cavities are subtracted (subtracting an unscaled
    cutter from an already-cut scaled body cannot shrink an enlarged cavity).

    Each item in `hardware_features` is a dict:
      - `cutter`: unscaled `manifold3d.Manifold` hardware cutter (e.g. from `magnet_pocket()`, `keyhole_hanger()`).
      - `anchor`: `(x, y, z)` position in the uncut body frame (default `(0, 0, 0)`). Its coordinates are scaled
        by `(sx, sy, sz)` so the cavity stays proportionally located in the scaled body.
      - `z_align` (optional): `'anchor'` (default, places cutter at `az * sz`), `'bottom'` (aligns cutter Z=0 to
        scaled body `z_min`), or `'top'` (aligns cutter top to scaled body `z_max`).
      - `meta` (optional): metadata dict (e.g. from `magnet_pocket(method='embed')` with `'pause_z_mm'`) or
        explicit `'pause_z_mm'` float in the cutter's local Z frame.

    Returns `(final_manifold, updated_pause_heights_mm)` with sorted, deduplicated pause heights recomputed for
    the actual scaled Z placement (handling non-uniform Z scaling accurately).
    """
    if uncut_body.is_empty():
        raise ValueError("uncut_body cannot be empty.")

    if isinstance(scale_xyz, (int, float)) and not isinstance(scale_xyz, bool):
        sx = sy = sz = float(scale_xyz)
    elif isinstance(scale_xyz, (tuple, list)) and len(scale_xyz) == 3:
        sx, sy, sz = (float(scale_xyz[0]), float(scale_xyz[1]), float(scale_xyz[2]))
    else:
        raise ValueError(f"scale_xyz must be a positive float or (sx, sy, sz) 3-tuple, got {scale_xyz!r}")

    if not all(math.isfinite(s) and s > 0.0 for s in (sx, sy, sz)):
        raise ValueError(f"scale_xyz factors must be finite and > 0, got {(sx, sy, sz)!r}")

    scaled_body = uncut_body.scale((sx, sy, sz))
    body_bb = scaled_body.bounding_box()
    body_z_min, body_z_max = float(body_bb[2]), float(body_bb[5])

    positioned_cutters: List[m3d.Manifold] = []
    pause_heights: List[float] = []

    for idx, feat in enumerate(hardware_features):
        if not isinstance(feat, dict) or not isinstance(feat.get("cutter"), m3d.Manifold):
            raise ValueError(f"hardware_features[{idx}] must be a dict containing a 'cutter' Manifold.")
        cutter = feat["cutter"]
        if cutter.is_empty():
            raise ValueError(f"hardware_features[{idx}]['cutter'] cannot be empty.")

        raw_anchor = feat.get("anchor", (0.0, 0.0, 0.0))
        if not isinstance(raw_anchor, (tuple, list)) or len(raw_anchor) != 3:
            raise ValueError(f"hardware_features[{idx}]['anchor'] must be a 3-tuple (x, y, z), got {raw_anchor!r}")
        ax, ay, az = float(raw_anchor[0]), float(raw_anchor[1]), float(raw_anchor[2])
        if not all(math.isfinite(v) for v in (ax, ay, az)):
            raise ValueError(f"hardware_features[{idx}]['anchor'] coordinates must be finite.")

        px = ax * sx
        py = ay * sy
        z_align = str(feat.get("z_align", "anchor")).strip().lower()
        cbb = cutter.bounding_box()
        if z_align == "anchor":
            pz = az * sz
        elif z_align == "bottom":
            pz = body_z_min
        elif z_align == "top":
            pz = body_z_max - float(cbb[5])
        else:
            raise ValueError(f"Unsupported z_align={z_align!r}; expected 'anchor', 'bottom', or 'top'.")

        positioned_cutters.append(cutter.translate((px, py, pz)))

        local_pause = feat.get("pause_z_mm")
        if local_pause is None and isinstance(feat.get("meta"), dict):
            local_pause = feat["meta"].get("pause_z_mm")
        if local_pause is not None:
            pause_val = float(local_pause)
            if not math.isfinite(pause_val):
                raise ValueError(f"hardware_features[{idx}] has non-finite pause_z_mm={local_pause!r}")
            pause_heights.append(round(pz + pause_val, 3))

    if positioned_cutters:
        combined = m3d.Manifold.batch_boolean(positioned_cutters, m3d.OpType.Add)
        result = scaled_body - combined
    else:
        result = scaled_body

    return result, sorted(set(pause_heights))

