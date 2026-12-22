"""Optional solid operations on single-material, closed, instance-local meshes."""

from __future__ import annotations

import math

import manifold3d as m3d
import numpy as np

from .hardware import scaled_with_preserved_hardware


def _solid(body):
    mesh = m3d.Mesh(np.asarray(body['vertices'], dtype=np.float32),
                    np.asarray(body['faces'], dtype=np.uint32))
    solid = m3d.Manifold(mesh)
    if solid.status() != m3d.Error.NoError or solid.is_empty() or solid.volume() <= 0:
        raise ValueError('Repair needs a closed, outward-facing solid; request a revised export')
    return solid


def _mesh(solid, body):
    if solid.is_empty() or len(solid.decompose()) != 1:
        raise ValueError('Repair left empty or disconnected geometry; revise the cut')
    data = solid.to_mesh()
    faces = data.tri_verts.tolist()
    return dict(body, vertices=data.vert_properties[:, :3].tolist(), faces=faces,
                tri_colors=[body['tri_colors'][0]] * len(faces))


def resize(body, scale, uncut, features):
    """Prove the supplied cutters reconstruct the imported part before scaling."""
    source, original = _solid(uncut), _solid(body)
    tools = []
    for feature in features:
        cutter = _solid(feature['cutter'])
        anchor = feature['anchor']
        bounds = cutter.translate(anchor).bounding_box()
        if any(abs(a-b) > 1e-4 for a, b in zip(bounds, sum(feature['bounds_mm'], []))):
            raise ValueError('Cutter and anchor must match the protected bounds')
        tools.append({'cutter': cutter, 'anchor': anchor})
    rebuilt, _ = scaled_with_preserved_hardware(source, 1, tools)
    if (source.volume() <= original.volume() or (original - rebuilt).volume() +
            (rebuilt - original).volume() > 1e-4):
        raise ValueError('Uncut body and cutters do not reconstruct this export; request a revision')
    result, _ = scaled_with_preserved_hardware(source, scale, tools)
    for tool in tools:
        point = [a * scale for a in tool['anchor']]
        before = (source ^ tool['cutter'].translate(tool['anchor'])).volume()
        after = (source.scale((scale,) * 3) ^ tool['cutter'].translate(point)).volume()
        if before <= 0 or abs(after - before) > 1e-4:
            raise ValueError('Resize clips a protected cavity; request a revised export')
    return _mesh(result, body)


def keyed_grid(body, grid, key_mm, gap_mm, protected):
    """Intersect with planar XY cells and complementary through-Z dovetails.

    Leave a gap on both seams and key flanks rather than suppressing collision
    checks between neighbors. Return pieces in the original assembly frame.
    """
    nx, ny = grid
    if any(type(n) is not int or n < 1 for n in grid) or not 2 <= nx * ny <= 64:
        raise ValueError('Use a grid with 2 to 64 positive integer cells')
    solid = _solid(body)
    x0, y0, z0, x1, y1, z1 = solid.bounding_box()
    dx, dy = (x1 - x0) / nx, (y1 - y0) / ny
    k, g = float(key_mm), float(gap_mm)
    if not (math.isfinite(k) and 0 < g < k / 2 and 8 * k < min(dx, dy)):
        raise ValueError('Use a positive joint gap below half the key depth and smaller keys')
    for region in protected:
        low, high = region['bounds_mm']
        for axis, start, step, count in ((0, x0, dx, nx), (1, y0, dy, ny)):
            if any(low[axis] - k - g <= start + step * i <= high[axis] + g
                   for i in range(1, count)):
                raise ValueError(f"Split or joint crosses protected {region['name']}; move the seam")

    def prism(section):
        return section.extrude(z1 - z0 + 2).translate((0, 0, z0 - 1))

    key = m3d.CrossSection([[(-k, -k), (0, -k), (k, -1.5*k),
                             (k, 1.5*k), (0, k), (-k, k)]])
    pieces = []
    for j in range(ny):
        for i in range(nx):
            x, y = x0 + dx*i, y0 + dy*j
            width, height = dx - g * (i < nx-1), dy - g * (j < ny-1)
            section = m3d.CrossSection.square((width, height)).translate((x, y))
            for angle, index, count, start, end in (
                    (0, i, nx, (x, y + dy/2), (x + dx, y + dy/2)),
                    (90, j, ny, (x + dx/2, y), (x + dx/2, y + dy))):
                tongue = key.rotate(angle)
                if index:
                    section -= tongue.offset(g).translate(start)
                if index < count-1:
                    joint = tongue.translate(end)
                    if (solid ^ prism(joint - section)).volume() <= 0:
                        raise ValueError('No material at the proposed key; request a revised split')
                    section += joint
            pieces.append(_mesh(solid ^ prism(section), body))
    return pieces
