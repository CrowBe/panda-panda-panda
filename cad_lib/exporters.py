"""Exporters bridging manifold3d solids directly into Bambu Studio .stl, .npz, and plate manifests."""

from __future__ import annotations

import io
import json
import sys
import xml.etree.ElementTree as ET
import zipfile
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
    return mesh_to_trimesh(solid.to_mesh())


def mesh_to_trimesh(mesh: m3d.Mesh) -> trimesh.Trimesh:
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


def export_model(scene, fmt: str) -> bytes:
    """Export assembled geometry, never constraints, print placement or toolpaths.

    STL flattens names and colors into one unitless triangle soup (mm). Core
    3MF stores one mesh and display color per instance, not filament slots.
    STEP requires all-solid geometry and carries no editable feature history.
    """
    if not scene.bodies:
        raise ValueError('nothing to export')
    fmt = fmt.lower().removeprefix('.')
    if fmt == 'stl':
        return trimesh.util.concatenate([b.mesh for b in scene.bodies.values()]).export(file_type='stl')
    output = io.BytesIO()
    if fmt == 'step':
        import build123d as cad

        solids = [b.solid for b in scene.bodies.values()]
        if any(s is None for s in solids):
            raise ValueError('STEP requires solids; cannot export mesh-only parts')
        cad.export_step(cad.Compound(children=solids), output)
        return output.getvalue()
    if fmt != '3mf':
        raise ValueError('expected step, stl or 3mf')

    model = ET.Element('model', xmlns='http://schemas.microsoft.com/3dmanufacturing/core/2015/02', unit='millimeter')
    resources = ET.SubElement(model, 'resources')
    materials = ET.SubElement(resources, 'basematerials', id='1')
    build = ET.SubElement(model, 'build')
    for index, (name, body) in enumerate(scene.bodies.items()):
        oid = str(index + 2)
        ET.SubElement(materials, 'base', name=body.color, displaycolor=body.color)
        obj = ET.SubElement(resources, 'object', id=oid, name=name, type='model', pid='1', pindex=str(index))
        mesh = ET.SubElement(obj, 'mesh')
        vertices = ET.SubElement(mesh, 'vertices')
        for x, y, z in body.mesh.vertices:
            ET.SubElement(vertices, 'vertex', x=str(x), y=str(y), z=str(z))
        triangles = ET.SubElement(mesh, 'triangles')
        for a, b, c in body.mesh.faces:
            ET.SubElement(triangles, 'triangle', v1=str(a), v2=str(b), v3=str(c))
        ET.SubElement(build, 'item', objectid=oid)
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as package:
        package.writestr('[Content_Types].xml', '''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
            <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
            <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>''')
        package.writestr('_rels/.rels', '''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
            <Relationship Id="rel0" Target="/3D/model.model" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
            </Relationships>''')
        package.writestr('3D/model.model', ET.tostring(model, encoding='utf-8', xml_declaration=True))
    return output.getvalue()
