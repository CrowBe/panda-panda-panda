"""Native JSON design and edit boundary. See examples/organizer.json.

Graph.model_json_schema() and EDITS.json_schema() describe the wire formats.
Names are stable dictionary keys; a feature id is local to its part. Quantities
come from instances. Editing a definition changes all copies. A scalar is mm
or a dimension name. Derived dimensions equal ref + offset. Constraints compare
resolved values; protected measurements cannot be changed by a proposal.

Profiles lie in XY, centred except for absolute polygon coordinates. Extrude
toward +Z; revolve a (radius, z) polygon about Z. Rotate intrinsic XYZ degrees,
then translate. Mirror adds a reflected copy across the named part plane;
repeat includes the first occurrence. Assembly poses are absolute, not print
placements. Joint origins/axes use the parent's frame, limits in mm or degrees.

Call build(graph, assets, edits=[...]) on an authorized draft, never a path.
Save scene.design, assets=scene.assets(), generator=GENERATOR via ProjectStore
with the expected base. Read preview.json for an archived/read-only revision.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import version
import json
import math
import operator
from typing import Annotated, Literal, Union

import build123d as cad
import manifold3d as m3d
from nanocct.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from nanocct.BRepFilletAPI import BRepFilletAPI_MakeFillet
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from shapely.geometry import Polygon
import trimesh

from . import fastener_hole, gridfinity_bin, magnet_pocket, mx_switch_cutout, render_text_solid
from .exporters import manifold_to_trimesh
from .exchange import import_reference

GENERATOR = 'panda@1+' + '+'.join(version(k) for k in ('build123d', 'nanocct', 'manifold3d', 'trimesh'))
Name = Annotated[str, Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$')]
Color = Annotated[str, Field(pattern=r'^#[0-9a-fA-F]{6}$')]
Number = Annotated[float, Field(ge=-10000, le=10000, allow_inf_nan=False)]
Scalar = Union[Number, Name]
Vector = Annotated[list[Scalar], Field(min_length=3, max_length=3)]
XYZ = Annotated[list[Number], Field(min_length=3, max_length=3)]


class Record(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Derived(Record):
    ref: Name
    offset: Number = 0


class Constraint(Record):
    left: Scalar
    op: Literal['<=', '>=', '==']
    right: Scalar


class Rect(Record):
    type: Literal['rect']
    width: Scalar
    depth: Scalar
    radius: Scalar = 0


class Circle(Record):
    type: Literal['circle']
    diameter: Scalar


class Outline(Record):
    type: Literal['polygon']
    points: list[Annotated[list[Scalar], Field(min_length=2, max_length=2)]] = Field(min_length=3, max_length=512)


class Repeat(Record):
    count: int = Field(ge=2, le=32)
    step: Vector


class Pose(Record):
    at: Vector = [0, 0, 0]
    rotate: XYZ = [0, 0, 0]


class Tool(Pose):
    id: Name
    mode: Literal['add', 'cut'] = 'add'
    repeat: Repeat | None = None
    mirror: Literal['XY', 'XZ', 'YZ'] | None = None


class Extrude(Tool):
    op: Literal['extrude']
    profile: Union[Rect, Circle, Outline] = Field(discriminator='type')
    height: Scalar


class Revolve(Tool):
    op: Literal['revolve']
    profile: Outline


class Fillet(Record):
    id: Name
    op: Literal['fillet']
    radius: Scalar


class Step(Record):
    id: Name
    op: Literal['step']
    asset: Annotated[str, Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}\.step$')]


class Gridfinity(Tool):
    op: Literal['gridfinity']
    units: list[Annotated[int, Field(ge=1, le=16)]] = Field(min_length=3, max_length=3)


class Fastener(Tool):
    op: Literal['fastener']
    mode: Literal['cut'] = 'cut'
    size: Name
    depth: Scalar
    kind: Literal['clearance', 'counterbore', 'countersink', 'nut', 'insert'] = 'clearance'


class Switch(Tool):
    op: Literal['switch']
    mode: Literal['cut'] = 'cut'
    depth: Scalar


class Magnet(Tool):
    op: Literal['magnet']
    mode: Literal['cut'] = 'cut'
    diameter: Scalar
    thickness: Scalar
    clearance: Scalar = 0.2


class Text(Tool):
    op: Literal['text']
    text: str = Field(min_length=1, max_length=24)
    height: Scalar
    depth: Scalar


Feature = Annotated[Union[Extrude, Revolve, Fillet, Step, Gridfinity, Fastener, Switch, Magnet, Text],
                    Field(discriminator='op')]


class Part(Record):
    kernel: Literal['build123d', 'manifold3d']
    features: list[Feature] = Field(min_length=1, max_length=64)
    color: Color


class Instance(Pose):
    part: Name


class Joint(Record):
    parent: Name
    child: Name
    kind: Literal['fixed', 'slider', 'hinge']
    origin: XYZ = [0, 0, 0]
    axis: XYZ = [0, 0, 1]
    limits: list[Number] = Field(default=[0, 0], min_length=2, max_length=2)


class Graph(Record):
    schema_version: Literal[1]
    unit: Literal['mm']
    dimensions: dict[Name, Union[Number, Derived]] = Field(default={}, max_length=256)
    protected: list[Name] = Field(default=[], max_length=256)
    constraints: list[Constraint] = Field(default=[], max_length=256)
    parts: dict[Name, Part] = Field(max_length=64)
    instances: dict[Name, Instance] = Field(max_length=128)
    joints: dict[Name, Joint] = Field(default={}, max_length=128)


class SetDimension(Record):
    op: Literal['set_dimension']
    name: Name
    value: Number


class AddDimension(Record):
    op: Literal['add_dimension']
    name: Name
    value: Union[Number, Derived]


class AddPart(Record):
    op: Literal['add_part']
    name: Name
    part: Part


class AddInstance(Record):
    op: Literal['add_instance']
    name: Name
    instance: Instance


class AddJoint(Record):
    op: Literal['add_joint']
    name: Name
    joint: Joint


class AddFeature(Record):
    op: Literal['add_feature']
    part: Name
    feature: Feature


class SetColor(Record):
    op: Literal['set_color']
    part: Name
    color: Color


class MoveInstance(Pose):
    op: Literal['move_instance']
    name: Name


Edit = Annotated[Union[SetDimension, AddDimension, AddPart, AddInstance, AddJoint, AddFeature,
                       SetColor, MoveInstance], Field(discriminator='op')]
EDITS = TypeAdapter(Annotated[list[Edit], Field(max_length=64)])


def _apply(graph, edits):
    for edit in EDITS.validate_python(edits):
        if isinstance(edit, SetDimension):
            if edit.name in graph.protected or isinstance(graph.dimensions[edit.name], Derived):
                raise ValueError(f'{edit.name} is protected or derived')
            graph.dimensions[edit.name] = edit.value
        elif isinstance(edit, AddFeature):
            graph.parts[edit.part].features.append(edit.feature)
        elif isinstance(edit, SetColor):
            graph.parts[edit.part].color = edit.color
        elif isinstance(edit, MoveInstance):
            instance = graph.instances[edit.name]
            instance.at, instance.rotate = edit.at, edit.rotate
        else:
            if isinstance(edit, AddDimension):
                field, value = 'dimensions', edit.value
            elif isinstance(edit, AddPart):
                field, value = 'parts', edit.part
            elif isinstance(edit, AddJoint):
                field, value = 'joints', edit.joint
            else:
                field, value = 'instances', edit.instance
            target = getattr(graph, field)
            if edit.name in target:
                raise ValueError(f'duplicate name: {edit.name}')
            setattr(graph, field, {**target, edit.name: value})
    return Graph.model_validate(graph.model_dump(exclude_unset=True))


def _dimensions(graph):
    resolved = {}
    visiting = set()

    def resolve(name):
        if name in visiting:
            raise ValueError(f'cyclic dimension: {name}')
        if name not in resolved:
            visiting.add(name)
            spec = graph.dimensions[name]
            if isinstance(spec, Derived):
                spec = resolve(spec.ref) + spec.offset
            if abs(spec) > 10000:
                raise ValueError(f'dimension out of range: {name}')
            resolved[name] = spec
            visiting.remove(name)
        return resolved[name]

    for key in graph.dimensions:
        resolve(key)
    for key in graph.protected:
        if not isinstance(graph.dimensions[key], float):
            raise ValueError('protect the measured input, not a derived dimension')
    return resolved


def _positive(number):
    if number < 0.001:
        raise ValueError('expected at least 0.001 mm')
    return number


def _tool(f, mm, solid):
    if isinstance(f, (Extrude, Revolve)):
        profile = f.profile
        if isinstance(profile, Circle):
            radius = _positive(mm(profile.diameter)) / 2
            sketch = cad.Circle(radius) if solid else m3d.CrossSection.circle(radius, 96)
        elif isinstance(profile, Rect):
            w, d = _positive(mm(profile.width)), _positive(mm(profile.depth))
            r = mm(profile.radius)
            if not 0 <= r < min(w, d) / 2:
                raise ValueError('corner radius must be less than half the shortest side')
            if solid:
                sketch = cad.RectangleRounded(w, d, r) if r else cad.Rectangle(w, d)
            else:
                sketch = m3d.CrossSection.square((w - 2*r, d - 2*r), center=True)
                if r:
                    sketch = sketch.offset(r, circular_segments=64)
        else:
            points = [tuple(map(mm, p)) for p in profile.points]
            polygon = Polygon(points)
            if not polygon.is_valid or polygon.area < 1e-6 or len(set(points)) != len(points):
                raise ValueError('expected a simple polygon without duplicate points')
            if isinstance(f, Revolve) and polygon.bounds[0] < 0:
                raise ValueError('revolve radii cannot be negative')
            if not polygon.exterior.is_ccw:
                points.reverse()
            sketch = cad.Polygon(*points, align=None) if solid else m3d.CrossSection([points])
        if isinstance(f, Revolve):
            return cad.revolve(cad.Plane.XZ * sketch) if solid else sketch.revolve(96)
        height = _positive(mm(f.height))
        return cad.extrude(sketch, height) if solid else sketch.extrude(height)
    if solid:
        raise ValueError(f'{f.op} requires manifold3d')
    if isinstance(f, Gridfinity):
        return gridfinity_bin(*f.units)
    if isinstance(f, Fastener):
        return fastener_hole(f.size, _positive(mm(f.depth)), f.kind)
    if isinstance(f, Switch):
        return mx_switch_cutout(_positive(mm(f.depth)))
    if isinstance(f, Magnet):
        diameter, thickness = _positive(mm(f.diameter)), _positive(mm(f.thickness))
        clearance = mm(f.clearance)
        _positive(diameter + clearance)
        return magnet_pocket(f'{diameter}x{thickness}', clearance_mm=clearance)[0]
    if isinstance(f, Text):
        if mm(f.height) > 24:
            raise ValueError('text height exceeds 24 mm')
        return render_text_solid(f.text, mm(f.height), _positive(mm(f.depth)))
    raise ValueError(f'unsupported operation: {f.op}')


def _transform(at, rotate):
    matrix = trimesh.transformations.euler_matrix(*np.radians(rotate), axes='rxyz')
    matrix[:3, 3] = at
    return matrix


def _copies(tool, f, mm, solid):
    pos = np.array(list(map(mm, f.at)))
    step = np.array(list(map(mm, f.repeat.step))) if f.repeat else np.zeros(3)
    for i in range(f.repeat.count if f.repeat else 1):
        xyz = tuple(pos + i * step)
        if solid:
            copy = tool.moved(cad.Location(xyz, tuple(f.rotate)))
        else:
            copy = tool.transform(_transform(xyz, f.rotate)[:3])
        yield copy
        if f.mirror:
            plane = {'XY': cad.Plane.XY, 'XZ': cad.Plane.XZ, 'YZ': cad.Plane.YZ}[f.mirror]
            yield copy.mirror(plane if solid else tuple(plane.z_dir))


def _result(op, owners):
    # Preserve feature selection on old faces trimmed by a later cut or fillet.
    if not op.IsDone():
        raise ValueError('solid operation failed')
    for face, owner in list(owners.items()):
        for result in op.Modified(face.wrapped):
            owners[cad.Face(result)] = owner
    return cad.Compound.cast(op.Shape())


def _make_part(part, mm, sources, assets):
    solid = part.kernel == 'build123d'
    shape = None
    owners = {}
    seen = set()
    for f in part.features:
        if f.id in seen:
            raise ValueError(f'duplicate feature: {f.id}')
        seen.add(f.id)
        if isinstance(f, Step):
            if not solid or shape is not None:
                raise ValueError('STEP must be the initial build123d base')
            sources[f.asset] = assets[f.asset]
            shape = import_reference(sources[f.asset], 'step')['solid']
        elif isinstance(f, Fillet):
            if not solid or shape is None:
                raise ValueError('fillet requires a build123d base')
            op = BRepFilletAPI_MakeFillet(shape.wrapped)
            radius = _positive(mm(f.radius))
            for edge in shape.edges():
                op.Add(radius, edge.wrapped)
            op.Build()
            shape = _result(op, owners)
        else:
            cut = f.mode == 'cut'
            if cut and shape is None:
                raise ValueError('cut requires a base')
            tool = _tool(f, mm, solid)
            if not solid:
                tool = tool.as_original()
                owners[tool.original_id()] = f.id
            for copy in _copies(tool, f, mm, solid):
                if cut:
                    before = shape.volume if solid else shape.volume()
                if shape is None:
                    shape = copy
                elif solid:
                    op = (BRepAlgoAPI_Cut if cut else BRepAlgoAPI_Fuse)(shape.wrapped, copy.wrapped)
                    shape = _result(op, owners)
                else:
                    shape = shape - copy if cut else shape + copy
                if cut and (shape.volume if solid else shape.volume()) >= before:
                    raise ValueError(f'{f.id}: cut removed no material')
        if solid:
            if not shape.is_valid or not shape.solids():
                raise ValueError(f'{f.id}: invalid or empty solid')
            owners = {face: owners.get(face, f.id) for face in shape.faces()}
        elif shape.is_empty() or shape.status() != m3d.Error.NoError:
            raise ValueError(f'{f.id}: invalid or empty mesh')
    labels = []
    if solid:
        shape.mesh(0.02)
        vertices, faces = [], []
        for face in shape.faces():
            points, triangles = face.tessellate(0.02)
            start = len(vertices)
            vertices.extend(tuple(v) for v in points)
            faces.extend((a + start, b + start, c + start) for a, b, c in triangles)
            labels.extend([owners[face]] * len(triangles))
        mesh = trimesh.Trimesh(vertices, faces, process=False)
        mesh.merge_vertices()
    else:
        mesh = manifold_to_trimesh(shape)
        runs = shape.to_mesh()
        for source, count in zip(runs.run_original_id, np.diff(runs.run_index) // 3):
            labels.extend([owners[source]] * int(count))
    if not mesh.is_volume or len(labels) != len(mesh.faces):
        raise ValueError('part did not produce a closed, oriented mesh')
    return shape if solid else None, mesh, labels


@dataclass
class Body:
    part: str
    color: str
    mesh: trimesh.Trimesh
    triangle_features: list[str]
    solid: cad.Shape | None


@dataclass
class Scene:
    design: dict
    dimensions: dict[str, float]
    bodies: dict[str, Body]
    sources: dict[str, bytes]

    def preview(self):
        """World coordinates; triangle_features[i] identifies faces[i]."""
        return dict(dimensions=self.dimensions, instances=[
            dict(id=name, part=b.part, color=b.color, vertices=b.mesh.vertices.tolist(),
                 faces=b.mesh.faces.tolist(), triangle_features=b.triangle_features,
                 bounds_mm=b.mesh.bounds.tolist(), dimensions_mm=b.mesh.extents.tolist())
            for name, b in self.bodies.items()])

    def assets(self):
        preview = json.dumps(self.preview(), allow_nan=False, separators=(',', ':')).encode()
        return {**self.sources, 'preview.json': preview}


def build(design: dict, assets: dict[str, bytes] | None = None, *, edits: list[dict] | None = None) -> Scene:
    """Apply a bounded batch atomically. Returns a new scene or raises ValueError."""
    try:
        graph = Graph.model_validate(design)
        if edits is not None:
            graph = _apply(graph, edits)
        dims = _dimensions(graph)

        def mm(value):
            return dims[value] if isinstance(value, str) else value

        for c in graph.constraints:
            check = {'<=': operator.le, '>=': operator.ge, '==': operator.eq}[c.op]
            if not check(mm(c.left), mm(c.right)):
                raise ValueError(f'constraint failed: {c.left} {c.op} {c.right}')
        for j in graph.joints.values():
            if (j.parent == j.child or j.parent not in graph.instances or j.child not in graph.instances
                    or not math.isclose(math.hypot(*j.axis), 1, abs_tol=1e-6)
                    or not j.limits[0] <= 0 <= j.limits[1]
                    or (j.kind == 'fixed') != (j.limits[0] == j.limits[1])):
                raise ValueError('invalid joint endpoints, unit axis or travel limits')
        work = sum((f.repeat.count if isinstance(f, Tool) and f.repeat else 1)
                   * (2 if isinstance(f, Tool) and f.mirror else 1)
                   for part in graph.parts.values() for f in part.features)
        if work > 256:
            raise ValueError('expanded feature count exceeds 256')
        sources, bodies = {}, {}
        parts = {name: _make_part(p, mm, sources, assets or {}) for name, p in graph.parts.items()}
        triangles = 0
        for name, instance in sorted(graph.instances.items()):
            solid, local, labels = parts[instance.part]
            triangles += len(local.faces)
            if triangles > 500000:
                raise ValueError('assembly exceeds 500000 triangles')
            at = tuple(map(mm, instance.at))
            mesh = local.copy().apply_transform(_transform(at, instance.rotate))
            color = graph.parts[instance.part].color.upper()
            if solid is not None:
                solid = solid.moved(cad.Location(at, tuple(instance.rotate)))
                solid.label, solid.color = name, cad.Color(color)
            bodies[name] = Body(instance.part, color, mesh, labels, solid)
        return Scene(graph.model_dump(mode='json', exclude_unset=True), dims, bodies, sources)
    except KeyError as exc:
        raise ValueError(f'unknown reference: {exc}') from exc
    except (RuntimeError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError(f'cannot construct design: {exc}') from exc
