"""Exporters bridging manifold3d solids directly into Bambu Studio .stl, .npz, and plate manifests."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import manifold3d as m3d
import numpy as np
import trimesh

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import bambu_printers  # noqa: E402


def manifold_to_trimesh(solid: m3d.Manifold) -> trimesh.Trimesh:
    mesh = solid.to_mesh()
    verts = np.asarray(mesh.vert_properties[:, :3], dtype=np.float64)
    faces = np.asarray(mesh.tri_verts, dtype=np.int64)
    return trimesh.Trimesh(vertices=verts, faces=faces, process=False)


def manifold_to_stl(solid: m3d.Manifold, out_stl: Path) -> Path:
    """Export a manifold3d solid to a binary STL seated cleanly."""
    out_stl.parent.mkdir(parents=True, exist_ok=True)
    tm = manifold_to_trimesh(solid)
    tm.export(str(out_stl), file_type="stl")
    return out_stl


def manifold_to_npz(
    solid: m3d.Manifold,
    out_npz: Path,
    tri_colors: Optional[Sequence[int]] = None,
) -> Path:
    """Export a manifold3d solid to vertices.npy / faces.npy / optional 0-based tri_colors.npy."""
    out_npz.parent.mkdir(parents=True, exist_ok=True)
    mesh = solid.to_mesh()
    verts = np.asarray(mesh.vert_properties[:, :3], dtype=np.float32)
    faces = np.asarray(mesh.tri_verts, dtype=np.int32)
    payload: Dict[str, Any] = {"vertices": verts, "faces": faces}
    if tri_colors is not None:
        payload["tri_colors"] = np.asarray(tri_colors, dtype=np.int32)
    np.savez(str(out_npz), **payload)
    return out_npz


def export_multicolor_manifest(
    parts: Sequence[Tuple[str, m3d.Manifold, int]],
    out_dir: Path,
    object_name: str = "Part",
    preset: Optional[str] = None,
    mode: str = "functional",
    pause_z: Optional[Sequence[float]] = None,
    xy_center: Optional[Tuple[float, float]] = None,
    printer: Optional[str] = None,
) -> Path:
    """Export multiple colored manifold3d bodies as STLs plus a ready-to-pack plate_manifest.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    profile = bambu_printers.get_printer(printer) if printer else None
    resolved_preset = preset
    if resolved_preset is None:
        if profile is not None:
            resolved_preset = profile.default_presets.get(mode) or next(
                (p for p in sorted(profile.presets) if p.startswith("0.20mm Standard ")),
                sorted(profile.presets)[0],
            )
        else:
            resolved_preset = "0.20mm Standard @BBL P2S"
    resolved_center = xy_center if xy_center is not None else (profile.default_center if profile is not None else (128.0, 128.0))

    part_entries: List[Dict[str, Any]] = []
    for name, solid, extruder in parts:
        stl_path = out_dir / f"{name}.stl"
        manifold_to_stl(solid, stl_path)
        part_entries.append({"name": name, "source": stl_path.name, "extruder": int(extruder)})

    manifest: Dict[str, Any] = {
        "preset": resolved_preset,
        "mode": mode,
        "flush_multiplier": "0.85",
        "objects": [
            {
                "name": object_name,
                "extruder": int(parts[0][2]) if parts else 1,
                "transform": f"1 0 0 0 1 0 0 0 1 {resolved_center[0]:.1f} {resolved_center[1]:.1f} 0.0",
                "parts": part_entries,
            }
        ],
    }
    if profile is not None:
        manifest["printer"] = profile.key
    if pause_z:
        manifest["pause_z"] = [round(float(z), 3) for z in pause_z]

    manifest_path = out_dir / "plate_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path
