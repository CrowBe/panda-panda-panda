#!/usr/bin/env python3
"""Pure-stdlib 5-step labeled tolerance coupon STL generator (bore, slot, or peg)."""

from __future__ import annotations

import argparse
import json
import math
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


# Strictly 4-connected blocky 5x7 glyphs (zero diagonal corner pinches -> guaranteed 2-manifold STL).
_DIGIT_5X7: Dict[str, Tuple[int, ...]] = {
    "0": (0x1F, 0x11, 0x11, 0x11, 0x11, 0x11, 0x1F),
    "1": (0x0C, 0x04, 0x04, 0x04, 0x04, 0x04, 0x1F),
    "2": (0x1F, 0x01, 0x01, 0x1F, 0x10, 0x10, 0x1F),
    "3": (0x1F, 0x01, 0x01, 0x1F, 0x01, 0x01, 0x1F),
    "4": (0x11, 0x11, 0x11, 0x1F, 0x01, 0x01, 0x01),
    "5": (0x1F, 0x10, 0x10, 0x1F, 0x01, 0x01, 0x1F),
    "6": (0x1F, 0x10, 0x10, 0x1F, 0x11, 0x11, 0x1F),
    "7": (0x1F, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01),
    "8": (0x1F, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x1F),
    "9": (0x1F, 0x11, 0x11, 0x1F, 0x01, 0x01, 0x1F),
    ".": (0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C),
    " ": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00),
}


def compute_clearance_steps(start_clearance: float, step: float = 0.1, count: int = 5, floor: float = 0.1) -> List[float]:
    """Return `count` evenly spaced clearance values centered around start_clearance, clamped >= floor."""
    if count < 2:
        raise ValueError("count must be >= 2")
    if step <= 0:
        raise ValueError("step must be > 0")
    half = count // 2
    lo = max(floor, start_clearance - half * step)
    return [round(lo + i * step, 3) for i in range(count)]


def _label_grid_for_text(label: str, cols: int, rows: int) -> List[List[bool]]:
    """Render a compact 5x7 text string centered inside a (rows x cols) boolean cell grid with >=1 cell margin."""
    grid = [[False for _ in range(cols)] for _ in range(rows)]
    chars = [c for c in label if c in _DIGIT_5X7]
    if not chars:
        return grid
    text_w = len(chars) * 6 - 1
    x_start = max(1, (cols - text_w) // 2)
    y_start = max(1, (rows - 7) // 2)
    cursor_x = x_start
    for ch in chars:
        glyph = _DIGIT_5X7[ch]
        for r_idx, bits in enumerate(glyph):
            gy = y_start + (6 - r_idx)  # +Y points upward in top plan view
            if not (1 <= gy < rows - 1):
                continue
            for c_idx in range(5):
                if bits & (1 << (4 - c_idx)):
                    gx = cursor_x + c_idx
                    if 1 <= gx < cols - 1:
                        grid[gy][gx] = True
        cursor_x += 6
    return grid


def _perimeter_ring_ccw(
    x0: float,
    x1: float,
    y0: float,
    y1: float,
    nx: int,
    ny: int,
) -> List[Tuple[float, float]]:
    """Return 2*(nx+ny) CCW points around rectangle [x0,x1] x [y0,y1], starting at (x0, y0) along +X."""
    pts: List[Tuple[float, float]] = []
    for i in range(nx):
        pts.append((x0 + (x1 - x0) * (i / nx), y0))
    for i in range(ny):
        pts.append((x1, y0 + (y1 - y0) * (i / ny)))
    for i in range(nx):
        pts.append((x1 - (x1 - x0) * (i / nx), y1))
    for i in range(ny):
        pts.append((x0, y1 - (y1 - y0) * (i / ny)))
    return pts


def _circle_ring_matching(
    outer: Sequence[Tuple[float, float]],
    cx: float,
    cy: float,
    radius: float,
) -> List[Tuple[float, float]]:
    """Project each outer perimeter vertex onto a circle of `radius` around (cx, cy), preserving exact 1-to-1 CCW order."""
    ring: List[Tuple[float, float]] = []
    for ox, oy in outer:
        dx = ox - cx
        dy = oy - cy
        d = math.hypot(dx, dy) or 1.0
        ring.append((cx + radius * dx / d, cy + radius * dy / d))
    return ring


def _rect_ring_matching(
    x0: float,
    x1: float,
    y0: float,
    y1: float,
    nx: int,
    ny: int,
) -> List[Tuple[float, float]]:
    return _perimeter_ring_ccw(x0, x1, y0, y1, nx, ny)


def _add_quad(
    tris: List[Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]],
    a: Tuple[float, float, float],
    b: Tuple[float, float, float],
    c: Tuple[float, float, float],
    d: Tuple[float, float, float],
) -> None:
    tris.append((a, b, c))
    tris.append((a, c, d))


def _write_binary_stl(
    out_path: Path,
    tris: Sequence[Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]],
    header_text: str = "Panda Panda Panda stepped fit-test coupon",
) -> None:
    hdr = header_text.encode("ascii", errors="ignore")[:80].ljust(80, b" ")
    chunks = [hdr, struct.pack("<I", len(tris))]
    for v0, v1, v2 in tris:
        ux, uy, uz = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
        vx, vy, vz = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        nlen = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        chunks.append(
            struct.pack(
                "<12fH",
                nx / nlen, ny / nlen, nz / nlen,
                v0[0], v0[1], v0[2],
                v1[0], v1[1], v1[2],
                v2[0], v2[1], v2[2],
                0,
            )
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(b"".join(chunks))


def generate_fit_test_stl(
    out_stl: Path,
    kind: str,
    nominal_mm: float,
    start_clearance: float = 0.2,
    step_mm: float = 0.1,
    count: int = 5,
    thickness_mm: float = 4.0,
    slot_depth_mm: Optional[float] = None,
    peg_height_mm: float = 8.0,
    manifest_out: Optional[Path] = None,
    nozzle_mm: float = 0.4,
) -> Dict[str, Any]:
    """Generate a single-solid, watertight 5-step labeled tolerance coupon binary STL."""
    kind = kind.strip().lower()
    if kind not in ("bore", "slot", "peg"):
        raise ValueError(f"Unsupported fit-test kind {kind!r}; choose from bore, slot, peg")
    if nominal_mm < 2.0:
        raise ValueError(f"nominal_mm must be >= 2.0mm (holes/pegs under 2mm do not print cleanly), got {nominal_mm}")
    if thickness_mm < 2.0:
        raise ValueError(f"thickness_mm must be >= 2.0mm, got {thickness_mm}")
    if peg_height_mm <= 0.0:
        raise ValueError(f"peg_height_mm must be > 0, got {peg_height_mm}")
    if slot_depth_mm is not None and slot_depth_mm <= 0.0:
        raise ValueError(f"slot_depth_mm must be > 0, got {slot_depth_mm}")
    if not math.isfinite(nozzle_mm) or nozzle_mm <= 0.0:
        raise ValueError(f"nozzle_mm must be positive and finite, got {nozzle_mm}")

    clearances = compute_clearance_steps(start_clearance, step=step_mm, count=count, floor=0.1)
    max_clr = max(clearances)
    if kind == "peg" and nominal_mm - max_clr < 2.0:
        raise ValueError(
            f"Smallest peg diameter ({nominal_mm - max_clr:.2f}mm = nominal {nominal_mm}mm - max clearance {max_clr}mm) "
            f"is below the 2.0mm printable floor; raise nominal_mm >= {2.0 + max_clr:.2f}mm or reduce clearances."
        )
    feature_span_x = nominal_mm + max_clr if kind in ("bore", "slot") else nominal_mm
    feature_span_y = (
        (slot_depth_mm if slot_depth_mm is not None else nominal_mm) + (max_clr if kind == "slot" else 0.0)
        if kind == "slot"
        else feature_span_x
    )

    # Use 2 decimal digits if step_mm is finer than 0.1mm so labels remain distinct.
    use_two_dec = abs((step_mm * 10.0) - round(step_mm * 10.0)) > 1e-4

    def _fmt_label(val: float) -> str:
        s = f"{val:.2f}" if use_two_dec else f"{val:.1f}"
        return s.lstrip("0") if val < 1.0 else s

    labels = [_fmt_label(c) for c in clearances]
    max_text_cols = max((len(lbl) * 6 - 1 for lbl in labels), default=11)
    nx = max(20, max_text_cols + 2)
    ny_lbl = 9
    # Keep raised-glyph stroke width above 2.5x nozzle_mm so every letter clears the min_wall floor across nozzles.
    glyph_cell_mm = max(1.05, round(nozzle_mm * 2.65, 2))
    tab_w = max(21.0, round(feature_span_x + 8.0, 2), round(nx * glyph_cell_mm, 2))
    label_d = round(ny_lbl * glyph_cell_mm, 2)
    feat_d = max(16.0, round(feature_span_y + 8.0, 2))
    total_d = label_d + feat_d

    ny_feat = 12
    relief_h = 0.8

    tris: List[Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]] = []
    steps_meta: List[Dict[str, Any]] = []

    for idx, clr in enumerate(clearances):
        x0 = idx * tab_w
        x1 = (idx + 1) * tab_w
        y_split = label_d
        y_front = total_d

        lbl_str = labels[idx]
        mask = _label_grid_for_text(lbl_str, nx, ny_lbl)
        dx = (x1 - x0) / nx
        dy_l = label_d / ny_lbl

        def z_top(ix: int, iy: int) -> float:
            return thickness_mm + relief_h if mask[iy][ix] else thickness_mm

        # 1. Label zone (y in [0, y_split]) - watertight grid top + flat grid bottom + exterior walls
        for iy in range(ny_lbl):
            ya = iy * dy_l
            yb = (iy + 1) * dy_l
            for ix in range(nx):
                xa = x0 + ix * dx
                xb = x0 + (ix + 1) * dx
                zt = z_top(ix, iy)
                # Top cell (+Z normal)
                _add_quad(tris, (xa, ya, zt), (xb, ya, zt), (xb, yb, zt), (xa, yb, zt))
                # Bottom cell (-Z normal)
                _add_quad(tris, (xa, ya, 0.0), (xa, yb, 0.0), (xb, yb, 0.0), (xb, ya, 0.0))

                # Internal raised-glyph side steps (strictly outward-facing CCW winding)
                if ix > 0 and z_top(ix - 1, iy) < zt:
                    zl = z_top(ix - 1, iy)
                    _add_quad(tris, (xa, ya, zl), (xa, ya, zt), (xa, yb, zt), (xa, yb, zl))
                if ix + 1 < nx and z_top(ix + 1, iy) < zt:
                    zr = z_top(ix + 1, iy)
                    _add_quad(tris, (xb, ya, zr), (xb, yb, zr), (xb, yb, zt), (xb, ya, zt))
                if iy > 0 and z_top(ix, iy - 1) < zt:
                    zb = z_top(ix, iy - 1)
                    _add_quad(tris, (xa, ya, zb), (xb, ya, zb), (xb, ya, zt), (xa, ya, zt))
                if iy + 1 < ny_lbl and z_top(ix, iy + 1) < zt:
                    zf = z_top(ix, iy + 1)
                    _add_quad(tris, (xa, yb, zf), (xa, yb, zt), (xb, yb, zt), (xb, yb, zf))

        # Label zone back exterior wall (y = 0, -Y normal)
        for ix in range(nx):
            xa = x0 + ix * dx
            xb = x0 + (ix + 1) * dx
            _add_quad(tris, (xa, 0.0, 0.0), (xb, 0.0, 0.0), (xb, 0.0, thickness_mm), (xa, 0.0, thickness_mm))
        # Label zone left exterior wall on first tab (x = 0, -X normal)
        if idx == 0:
            for iy in range(ny_lbl):
                ya = iy * dy_l
                yb = (iy + 1) * dy_l
                _add_quad(tris, (x0, ya, 0.0), (x0, ya, thickness_mm), (x0, yb, thickness_mm), (x0, yb, 0.0))
        # Label zone right exterior wall on last tab (x = total_w, +X normal)
        if idx == count - 1:
            for iy in range(ny_lbl):
                ya = iy * dy_l
                yb = (iy + 1) * dy_l
                _add_quad(tris, (x1, ya, 0.0), (x1, yb, 0.0), (x1, yb, thickness_mm), (x1, ya, thickness_mm))

        # 2. Feature zone (y in [y_split, y_front]) - exact analytical bore / slot / peg stitched cleanly at y = y_split
        outer = _perimeter_ring_ccw(x0, x1, y_split, y_front, nx, ny_feat)
        n_ring = len(outer)
        cx = 0.5 * (x0 + x1)
        cy = 0.5 * (y_split + y_front)

        if kind == "bore":
            dia = round(nominal_mm + clr, 4)
            inner = _circle_ring_matching(outer, cx, cy, dia * 0.5)
            actual_dim = {"bore_dia_mm": dia}
        elif kind == "slot":
            sw = round(nominal_mm + clr, 4)
            sd = round((slot_depth_mm if slot_depth_mm is not None else nominal_mm) + clr, 4)
            inner = _rect_ring_matching(cx - sw * 0.5, cx + sw * 0.5, cy - sd * 0.5, cy + sd * 0.5, nx, ny_feat)
            actual_dim = {"slot_x_mm": sw, "slot_y_mm": sd}
        else:  # peg
            dia = round(nominal_mm - clr, 4)
            inner = _circle_ring_matching(outer, cx, cy, dia * 0.5)
            actual_dim = {"peg_dia_mm": dia, "peg_height_mm": peg_height_mm}

        if kind in ("bore", "slot"):
            for k in range(n_ring):
                k2 = (k + 1) % n_ring
                ox0, oy0 = outer[k]
                ox1, oy1 = outer[k2]
                ix0, iy0 = inner[k]
                ix1, iy1 = inner[k2]
                # Top annular ring (+Z normal)
                _add_quad(tris, (ox0, oy0, thickness_mm), (ox1, oy1, thickness_mm), (ix1, iy1, thickness_mm), (ix0, iy0, thickness_mm))
                # Bottom annular ring (-Z normal)
                _add_quad(tris, (ox0, oy0, 0.0), (ix0, iy0, 0.0), (ix1, iy1, 0.0), (ox1, oy1, 0.0))
                # Inner cavity wall (pointing inward toward center)
                _add_quad(tris, (ix0, iy0, 0.0), (ix0, iy0, thickness_mm), (ix1, iy1, thickness_mm), (ix1, iy1, 0.0))
        else:
            # Peg: solid bottom cap + top shoulder around peg + vertical peg cylinder + top peg cap
            peg_top = thickness_mm + peg_height_mm
            for k in range(n_ring):
                k2 = (k + 1) % n_ring
                ox0, oy0 = outer[k]
                ox1, oy1 = outer[k2]
                ix0, iy0 = inner[k]
                ix1, iy1 = inner[k2]
                # Bottom cap (-Z normal)
                tris.append(((cx, cy, 0.0), (ox1, oy1, 0.0), (ox0, oy0, 0.0)))
                # Top shoulder around peg (+Z normal)
                _add_quad(tris, (ox0, oy0, thickness_mm), (ox1, oy1, thickness_mm), (ix1, iy1, thickness_mm), (ix0, iy0, thickness_mm))
                # Peg cylinder outer wall (pointing outward away from center)
                _add_quad(tris, (ix0, iy0, thickness_mm), (ix1, iy1, thickness_mm), (ix1, iy1, peg_top), (ix0, iy0, peg_top))
                # Peg top cap (+Z normal)
                tris.append(((cx, cy, peg_top), (ix0, iy0, peg_top), (ix1, iy1, peg_top)))

        # Feature zone exterior walls:
        # Back edge (indices 0..nx-1) is OPEN because it stitches directly to label zone at y = y_split.
        # Right edge (indices nx..nx+ny_feat-1): emit only on last tab
        if idx == count - 1:
            for k in range(nx, nx + ny_feat):
                ox0, oy0 = outer[k]
                ox1, oy1 = outer[(k + 1) % n_ring]
                _add_quad(tris, (ox0, oy0, 0.0), (ox1, oy1, 0.0), (ox1, oy1, thickness_mm), (ox0, oy0, thickness_mm))
        # Front edge (indices nx+ny_feat..2*nx+ny_feat-1): always exterior
        for k in range(nx + ny_feat, 2 * nx + ny_feat):
            ox0, oy0 = outer[k]
            ox1, oy1 = outer[(k + 1) % n_ring]
            _add_quad(tris, (ox0, oy0, 0.0), (ox1, oy1, 0.0), (ox1, oy1, thickness_mm), (ox0, oy0, thickness_mm))
        # Left edge (indices 2*nx+ny_feat..n_ring-1): emit only on first tab
        if idx == 0:
            for k in range(2 * nx + ny_feat, n_ring):
                ox0, oy0 = outer[k]
                ox1, oy1 = outer[(k + 1) % n_ring]
                _add_quad(tris, (ox0, oy0, 0.0), (ox1, oy1, 0.0), (ox1, oy1, thickness_mm), (ox0, oy0, thickness_mm))

        steps_meta.append({"step_index": idx + 1, "label": lbl_str, "clearance_mm": clr, **actual_dim})

    _write_binary_stl(out_stl, tris)

    manifest = {
        "schema_version": "1.0",
        "kind": kind,
        "nominal_mm": nominal_mm,
        "nozzle_mm": nozzle_mm,
        "start_clearance_mm": start_clearance,
        "step_mm": step_mm,
        "thickness_mm": thickness_mm,
        "size_mm": [round(tab_w * count, 2), round(total_d, 2), round(thickness_mm + (peg_height_mm if kind == "peg" else relief_h), 2)],
        "triangle_count": len(tris),
        "stl_path": str(out_stl.resolve()),
        "steps": steps_meta,
    }
    target_manifest = manifest_out or out_stl.with_suffix(".fit_test.json")
    target_manifest.parent.mkdir(parents=True, exist_ok=True)
    target_manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    manifest["manifest_path"] = str(target_manifest.resolve())
    return manifest


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a 5-step labeled tolerance coupon binary STL (pure stdlib).")
    parser.add_argument("--kind", choices=("bore", "slot", "peg"), required=True, help="Feature type to step.")
    parser.add_argument("--nominal-mm", type=float, required=True, help="Nominal mating object size in mm.")
    parser.add_argument("--start-clearance", type=float, default=0.2, help="Center clearance value in mm (default 0.2).")
    parser.add_argument("--step", type=float, default=0.1, help="Step increment in mm (default 0.1).")
    parser.add_argument("--count", type=int, default=5, help="Number of stepped tabs (default 5).")
    parser.add_argument("--thickness", type=float, default=4.0, help="Coupon base thickness in mm (default 4.0).")
    parser.add_argument("--slot-depth-mm", type=float, default=None, help="Optional Y depth for rectangular slot (defaults to nominal-mm).")
    parser.add_argument("--peg-height-mm", type=float, default=8.0, help="Peg height in mm for --kind peg (default 8.0).")
    parser.add_argument("--nozzle", type=float, default=0.4, help="Target nozzle diameter in mm for raised glyph wall scaling (default 0.4).")
    parser.add_argument("--output", required=True, help="Destination .stl path.")
    parser.add_argument("--manifest-out", default=None, help="Optional JSON manifest path.")

    args = parser.parse_args(argv)
    try:
        res = generate_fit_test_stl(
            out_stl=Path(args.output),
            kind=args.kind,
            nominal_mm=args.nominal_mm,
            start_clearance=args.start_clearance,
            step_mm=args.step,
            count=args.count,
            thickness_mm=args.thickness,
            slot_depth_mm=args.slot_depth_mm,
            peg_height_mm=args.peg_height_mm,
            manifest_out=Path(args.manifest_out) if args.manifest_out else None,
            nozzle_mm=args.nozzle,
        )
        print(json.dumps(res, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
