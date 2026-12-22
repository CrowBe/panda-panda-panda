"""Byte-only imports; never load caller-supplied filenames or linked resources.

Use import_reference(data, suffix, mm_per_unit=...) for a single planar
outline (SVG polygon or closed ASCII DXF LWPOLYLINE), triangular OBJ, or STL.
The confirmed scale applies to the raw coordinate numbers, not page sizes;
SVG retains its numeric Y direction. STEP and 3MF carry their own units.
Only a 'profile' can be inserted directly into an extrude. To use a STEP
base keep the original bytes under a logical *.step name in the project.
"""

from __future__ import annotations

import io
import json
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from shapely.geometry import Polygon

import bambu_import as intake


def _svg(raw):
    if b'<!' in raw or b'\0' in raw or b'<?' in raw.removeprefix(b'<?xml '):
        raise ValueError('unsupported SVG declarations')
    try:
        root = ET.fromstring(raw.decode('utf-8'))
    except ET.ParseError as exc:
        raise ValueError('invalid SVG') from exc
    ns = '{http://www.w3.org/2000/svg}' if root.tag.startswith('{') else ''
    if (root.tag != ns + 'svg' or set(root.attrib) - {'width', 'height', 'viewBox'}
            or len(root) != 1 or root[0].tag != ns + 'polygon' or len(root[0])
            or set(root[0].attrib) != {'points'}):
        raise ValueError('expected one SVG polygon without styling, transforms or links')
    coords = re.split(r'[\s,]+', root[0].get('points').strip())
    if len(coords) % 2:
        raise ValueError('expected SVG coordinate pairs')
    return list(zip(coords[::2], coords[1::2]))


def _dxf(raw):
    lines = raw.decode('ascii').strip().splitlines()
    if len(lines) % 2:
        raise ValueError('incomplete DXF group')
    groups = [(int(code), value.strip()) for code, value in zip(lines[::2], lines[1::2])]
    if (groups[:3] != [(0, 'SECTION'), (2, 'ENTITIES'), (0, 'LWPOLYLINE')]
            or groups[-2:] != [(0, 'ENDSEC'), (0, 'EOF')]):
        raise ValueError('expected a single DXF ENTITIES section with one LWPOLYLINE')
    coords, count, closed = [], None, False
    for code, value in groups[3:-2]:
        if code == 90:
            count = int(value)
        elif code == 70:
            closed = int(value) == 1
        elif code == (10 if len(coords) % 2 == 0 else 20):
            coords.append(value)
        elif code not in (5, 8, 100, 330):
            raise ValueError('unsupported DXF entity or coordinate')
    if not closed or count is None or len(coords) != count * 2:
        raise ValueError('expected a complete closed DXF outline')
    return list(zip(coords[::2], coords[1::2]))


def _obj(raw, scale):
    vertices, faces = [], []
    for line in io.BytesIO(raw):
        fields = line.partition(b'#')[0].split()
        if not fields:
            continue
        if fields[0] == b'v' and len(fields) == 4:
            vertices.append(intake._finite([float(x) * scale for x in fields[1:]]))
        elif fields[0] == b'f' and len(fields) == 4:
            face = [int(n) - 1 for n in fields[1:]]
            if len(set(face)) != 3 or not 0 <= min(face) <= max(face) < len(vertices):
                raise ValueError('invalid OBJ triangle indices')
            faces.append(face)
        else:
            raise ValueError('expected triangular OBJ vertices/faces only, without external resources')
        if len(vertices) > intake.MAX_VERTICES or len(faces) > intake.MAX_TRIANGLES:
            raise ValueError('OBJ exceeds mesh limit')
    if not faces:
        raise ValueError('no OBJ triangles')
    return dict(vertices=vertices, faces=faces, tri_colors=[None] * len(faces))


def _step(raw):
    import build123d as cad
    from nanocct.IFSelect import IFSelect_ReturnStatus
    from nanocct.STEPControl import STEPControl_Reader

    # The geometry-only reader operates on an in-memory stream, not the
    # assembly reader that can load external files relative to a source path.
    if (not raw.lstrip().startswith(b'ISO-10303-21;') or b'\0' in raw
            or re.search(rb'EXTERNAL_SOURCE|DOCUMENT_FILE|EXTERNALLY_DEFINED|\bREFERENCE\s*;', raw, re.I)):
        raise ValueError('expected a self-contained STEP file')
    reader = STEPControl_Reader()
    if (reader.ReadStream('model.step', io.BytesIO(raw)) != IFSelect_ReturnStatus.IFSelect_RetDone
            or reader.TransferRoots() != reader.NbRootsForTransfer() or not reader.NbShapes()):
        raise ValueError('could not read all STEP roots')
    shape = cad.Compound.cast(reader.OneShape())
    if not shape.is_valid or not shape.solids() or sum(len(s.faces()) for s in shape.solids()) != len(shape.faces()):
        raise ValueError('expected valid STEP solids')
    return dict(kind='solid', solid=shape, limitations=['No feature history, appearance or assembly constraints'])


def import_reference(raw: bytes, fmt: str, *, mm_per_unit: float | None = None) -> dict:
    """Return kind, geometry in mm and fidelity limits. Mesh instances use world coordinates."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= intake.MAX_INPUT_BYTES:
        raise ValueError('expected non-empty model bytes within the import size limit')
    fmt = fmt.lower().removeprefix('.')
    if fmt in ('step', 'stp', '3mf'):
        if mm_per_unit is not None:
            raise ValueError('cannot override declared units')
        if fmt != '3mf':
            return _step(raw)
        assets = {}
        items, palette, _ = intake._read_geometry(raw, Path('model.3mf'), None, assets)
        instances = []
        for item in items:
            vertices, faces, colors = [], [], []
            for body in item['bodies']:
                data = json.loads(assets[body['mesh_sha256'] + '.json'])
                offset = len(vertices)
                vertices.extend(intake.cad._apply_transform(data['vertices'], item['transform']))
                faces.extend([[i + offset for i in face] for face in data['faces']])
                colors.extend(data['tri_colors'])
            instances.append(dict(id=item['id'], name=item['name'], vertices=vertices,
                                  faces=faces, tri_colors=colors, bounds_mm=item['bounds_mm']))
    elif fmt in ('obj', 'stl', 'svg', 'dxf'):
        if type(mm_per_unit) not in (float, int) or not 0 < mm_per_unit <= 10000:
            raise ValueError('confirm physical scale in mm per unit')
        if fmt in ('svg', 'dxf'):
            if len(raw) > 128 * 1024:
                raise ValueError('outline exceeds size limit')
            pairs = _svg(raw) if fmt == 'svg' else _dxf(raw)
            points = [[float(n) * mm_per_unit for n in p] for p in pairs]
            if points and points[-1] == points[0]:
                points.pop()
            if (not 3 <= len(points) <= 512 or any(not math.isfinite(n) or abs(n) > 10000 for p in points for n in p)
                    or len(set(map(tuple, points))) != len(points) or not Polygon(points).is_valid):
                raise ValueError('expected a bounded simple planar outline')
            return dict(kind='profile', profile=dict(type='polygon', points=points),
                        limitations=['Raw XY coordinate scale only; no styles or constraints'])
        mesh = (_obj if fmt == 'obj' else intake._stl)(raw, mm_per_unit)
        bounds = [list(p) for p in intake.cad._mesh_bbox(mesh['vertices'])]
        instances = [dict(id='mesh', name='mesh', bounds_mm=bounds, **mesh)]
        palette = []
    else:
        raise ValueError('unsupported reference format')
    return dict(kind='mesh', instances=instances, palette=palette,
                limitations=['Triangle snapshot only; no sketches, solids, joints or printer settings'])
