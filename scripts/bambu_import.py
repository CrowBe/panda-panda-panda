#!/usr/bin/env python3
"""Review STL/3MF snapshots and keep immutable local mesh candidates, never print jobs."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import io
import json
import math
import os
from pathlib import Path
import posixpath
import re
import struct
import tempfile
from typing import Optional
import xml.etree.ElementTree as ET
import zipfile
import zlib

import bambu_3mf_pack as pack
import bambu_cad_preview as cad


MM = {"micron": 0.001, "millimeter": 1, "centimeter": 10, "inch": 25.4, "foot": 304.8, "meter": 1000}
IDENTITY = (1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)
MAX_INPUT_BYTES = 64 * 1024 * 1024
MAX_EXPANDED_BYTES = 128 * 1024 * 1024
MAX_TRIANGLES = 500_000
MAX_VERTICES = 750_000
MAX_DEPTH = 32
MAX_NODES = 10_000
MODEL_REL = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"
CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
MATERIAL_NS = "http://schemas.microsoft.com/3dmanufacturing/material/2015/02"


def _json(data) -> bytes:
    return json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _finite(values):
    if not all(math.isfinite(x) for x in values):
        raise ValueError("geometry must be finite")
    return values


def _determinant(matrix):
    a, b, c, d, e, f, g, h, i = matrix[:9]
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)


def _transform(element, scale):
    if "transform" not in element.attrib:
        return IDENTITY
    values = _finite([float(v) for v in element.get("transform").split()])
    if len(values) != 12:
        raise ValueError("expected a 12-number transform")
    determinant = _determinant(values)
    if not math.isfinite(determinant) or not determinant:
        raise ValueError("invalid or singular transform")
    return _finite(tuple(values[:9] + [x * scale for x in values[9:]]))


def _unit(unit):
    if unit not in MM:
        raise ValueError("confirm a supported unit; STL has no scale (use --stl-unit)")
    return MM[unit]


def _stl_triangles(raw):
    if len(raw) >= 84 and len(raw) == 84 + 50 * struct.unpack_from("<I", raw, 80)[0]:
        for record in struct.iter_unpack("<12fH", memoryview(raw)[84:]):
            if record[-1]:
                raise ValueError("unsupported binary STL attribute or color; export as color 3MF")
            yield record[3:6], record[6:9], record[9:12]
        return

    lines = (line.strip().lower().split() for line in io.BytesIO(raw) if line.strip())
    if next(lines, [])[:1] != [b"solid"]:
        raise ValueError("invalid STL header or binary triangle count")
    for line in lines:
        if line[0] == b"endsolid" and not next(lines, None):
            return
        if line[:2] != [b"facet", b"normal"] or next(lines, []) != [b"outer", b"loop"]:
            raise ValueError("expected a single ASCII STL solid with complete facets")
        points = []
        for _ in range(3):
            v = next(lines, [])
            if len(v) != 4 or v[0] != b"vertex":
                raise ValueError("invalid STL vertex")
            points.append(tuple(map(float, v[1:])))
        if next(lines, []) != [b"endloop"] or next(lines, []) != [b"endfacet"]:
            raise ValueError("incomplete STL facet")
        yield points
    raise ValueError("incomplete STL solid")


def _stl(raw, scale):
    indices, faces = {}, []
    for triangle in _stl_triangles(raw):
        face = []
        for point in triangle:
            vertex = _finite(tuple(x * scale for x in point))
            face.append(indices.setdefault(vertex, len(indices)))
        faces.append(face)
        if len(indices) > MAX_VERTICES or len(faces) > MAX_TRIANGLES:
            raise ValueError("mesh exceeds work limit")
    if not faces:
        raise ValueError("empty STL")
    return {"vertices": list(indices), "faces": faces, "tri_colors": [None] * len(faces)}


def _path(target, base=""):
    # Do not extract members or treat a URL as a filesystem path. Reject aliases
    # rather than guessing which of two spellings a downstream reader would open.
    if not target or re.search(r"[\\:%?#\x00-\x1f]", target):
        raise ValueError("unsafe or external package path")
    name = target[1:] if target.startswith("/") else posixpath.join(base, target)
    if any(part in ("", ".", "..") for part in name.split("/")):
        raise ValueError("unsafe package path")
    return name


def _xml(archive, name):
    if name not in archive.namelist():
        raise ValueError(f"missing package member {name}")
    raw = archive.read(name)
    if b"<!DOCTYPE" in raw or b"\x00" in raw:
        raise ValueError("unsupported XML declaration")
    namespaces = {}
    parser = ET.iterparse(io.BytesIO(raw), events=("start-ns", "start"))
    for index, (event, value) in enumerate(parser):
        # Bound the tree before a large number of small tags becomes a full DOM.
        if index >= MAX_TRIANGLES + MAX_VERTICES + 10 * MAX_NODES:
            raise ValueError("archive XML exceeds work limit")
        if event == "start-ns":
            prefix, uri = value
            namespaces[prefix] = uri
        elif value.tag == CORE + "model":
            for prefix in value.get("requiredextensions", "").split():
                if namespaces.get(prefix) not in (MATERIAL_NS, cad.PROD_NS[1:-1]):
                    raise ValueError("unsupported required 3MF extension")
    return parser.root


def _relationships(archive):
    entries = archive.infolist()
    if len(entries) > 2048 or sum(e.file_size for e in entries) > MAX_EXPANDED_BYTES:
        raise ValueError("archive exceeds expansion limit")
    seen, targets = set(), {}
    for entry in entries:
        name = entry.orig_filename
        if name.startswith("/") or name.casefold() in seen or entry.flag_bits & 1 or len(name) > 1024:
            raise ValueError("unsafe, encrypted or duplicate archive member")
        seen.add(name.casefold())
        _path(name.removesuffix("/"))
        if not name.endswith(".rels"):
            continue
        folder, filename = posixpath.split(name)
        base, rels = posixpath.split(folder)
        if rels != "_rels":
            raise ValueError("invalid relationships path")
        source = posixpath.join(base, filename[:-5])
        ids = set()
        targets[source] = []
        for rel in _xml(archive, name):
            if rel.get("TargetMode", "Internal") != "Internal" or rel.get("Id") in ids:
                raise ValueError("external or ambiguous relationship")
            ids.add(rel.get("Id"))
            target = _path(rel.get("Target"), base)
            if rel.get("Type") == MODEL_REL:
                targets[source].append(target)
    if len(targets.get("", [])) != 1:
        raise ValueError("expected exactly one root model relationship")
    return targets


def _one(element, tag):
    matches = element.findall(CORE + tag)
    if len(matches) != 1:
        raise ValueError(f"expected exactly one {tag}")
    return matches[0]


def _index(value, size):
    if value is None or not value.isdecimal() or int(value) >= size:
        raise ValueError("missing or invalid mesh/property index")
    return int(value)


def _slot_label(values, index, count):
    # As in the packer, a setting can be shared or have a block of nozzle variants per slot.
    if not isinstance(values, list) or not values:
        return ""
    if len(values) == 1:
        index = 0
    elif len(values) % count == 0:
        index *= len(values) // count
    if index >= len(values) or values[index] is None:
        return ""
    value = values[index]
    if not isinstance(value, str) or len(value) > 1024:
        raise ValueError("invalid Bambu filament label")
    return value.strip()


def _bambu_metadata(archive):
    # Only appearance and labels cross this boundary; no presets, paths or commands.
    filaments, labels = [], {}
    if "Metadata/project_settings.config" in archive.namelist():
        settings = json.loads(archive.read("Metadata/project_settings.config"))
        if not isinstance(settings, dict):
            raise ValueError("invalid Bambu project metadata")
        colors = settings.get("filament_colour", [])
        if not isinstance(colors, list) or len(colors) > MAX_NODES:
            raise ValueError("invalid Bambu palette")
        presets = {spec["settings_prefix"]: spec["filament_type"] for spec in pack.MATERIAL_PRESETS.values()}
        for index, color in enumerate(colors):
            material = _slot_label(settings.get("filament_type"), index, len(colors))
            profile = _slot_label(settings.get("filament_settings_id"), index, len(colors))
            # A known label can refine PLA to PLA Matte, but not override an explicit PETG type.
            prefix = profile.partition(" @BBL ")[0]
            if prefix in presets and (not material or material.upper() == presets[prefix]):
                material = prefix.partition(" ")[2]
            filaments.append((color, material or None))
    if "Metadata/model_settings.config" in archive.namelist():
        for obj in _xml(archive, "Metadata/model_settings.config").findall("object"):
            for node in [obj, *obj.findall("part")]:
                key = (obj.get("id"), None if node is obj else node.get("id"))
                if key in labels or node.get("subtype", "normal_part") != "normal_part":
                    raise ValueError("ambiguous or unsupported Bambu part")
                labels[key] = {}
                for meta in node.findall("metadata"):
                    field = meta.get("key")
                    if field in ("extruder", "name"):
                        if field in labels[key] or len(meta.attrib["value"]) > 1024:
                            raise ValueError("ambiguous Bambu metadata")
                        labels[key][field] = meta.attrib["value"]
    return filaments, labels


class _Package:
    """Resolve a bounded build graph; a build item owns all its aligned bodies."""

    def __init__(self, archive):
        self.archive = archive
        self.targets = _relationships(archive)
        self.root = self.targets[""][0]
        self.filaments, self.labels = _bambu_metadata(archive)
        self.models = {}
        self.palette = {}
        self.vertices = self.triangles = self.nodes = 0

    def model(self, path):
        if path not in self.models:
            root = _xml(self.archive, path)
            unit = root.get("unit", "millimeter")
            _unit(unit)
            if root.tag != CORE + "model":
                raise ValueError("invalid 3MF model")
            resources = {}
            for node in _one(root, "resources"):
                oid = node.attrib["id"]
                if not re.fullmatch(r"[1-9][0-9]{0,9}", oid) or oid in resources:
                    raise ValueError("duplicate or invalid resource ID")
                if node.tag not in (CORE + "object", CORE + "basematerials", f"{{{MATERIAL_NS}}}colorgroup"):
                    raise ValueError("unsupported 3MF property or resource")
                if len(node.get("name", "")) > 1024:
                    raise ValueError("3MF object name exceeds limit")
                resources[oid] = node
            self.models[path] = unit, resources, root
        return self.models[path]

    def color(self, resources, obj, triangle, extruder):
        pid = triangle.get("pid", obj.get("pid"))
        paint = triangle.get("paint_color")
        material = None
        if pid is not None:
            if paint is not None or extruder is not None:
                raise ValueError("ambiguous Bambu paint and 3MF property")
            group = resources.get(pid)
            if group is None:
                raise ValueError("missing property resource")
            p1 = triangle.get("p1", obj.get("pindex") if pid == obj.get("pid") else None)
            if triangle.get("p2", p1) != p1 or triangle.get("p3", p1) != p1:
                raise ValueError("gradient or mixed triangle; export flat face colors")
            entry = group[_index(p1, len(group))]
            if group.tag == CORE + "basematerials":
                color, material = entry.attrib["displaycolor"], entry.attrib["name"]
            elif group.tag == f"{{{MATERIAL_NS}}}colorgroup":
                color = entry.attrib["color"]
            else:
                raise ValueError("unsupported property group")
        else:
            if any(k in triangle.attrib for k in ("p1", "p2", "p3")) or "pindex" in obj.attrib:
                raise ValueError("missing property ID")
            if paint is not None:
                if paint not in cad.PAINT_CODE_TO_SLOT:
                    raise ValueError("unsupported paint code; export flat face colors")
                slot = cad.PAINT_CODE_TO_SLOT[paint]
            elif extruder is not None:
                slot = int(extruder)
            else:
                return None
            if not 1 <= slot <= len(self.filaments):
                raise ValueError("missing Bambu palette entry")
            color, material = self.filaments[slot - 1]
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9A-F]{6}(?:FF)?", color.upper()):
            raise ValueError("invalid or translucent color; export opaque colors")
        return self.palette.setdefault((color[:7].upper(), material), len(self.palette))

    def mesh(self, resources, obj, mesh, scale, transform, extruder):
        vertices, triangles = _one(mesh, "vertices"), _one(mesh, "triangles")
        self.vertices += len(vertices)
        self.triangles += len(triangles)
        if not len(vertices) or not len(triangles) or self.vertices > MAX_VERTICES or self.triangles > MAX_TRIANGLES:
            raise ValueError("empty mesh or mesh work limit exceeded")
        if any(v.tag != CORE + "vertex" for v in vertices) or any(t.tag != CORE + "triangle" for t in triangles):
            raise ValueError("unsupported mesh elements")
        points = [_finite(tuple(float(v.attrib[k]) * scale for k in "xyz")) for v in vertices]
        faces, colors = [], []
        # A baked mirror reverses winding; retain the original outward orientation.
        keys = ("v1", "v3", "v2") if _determinant(transform) < 0 else ("v1", "v2", "v3")
        for tri in triangles:
            faces.append([_index(tri.get(k), len(vertices)) for k in keys])
            colors.append(self.color(resources, obj, tri, extruder))
        if None in colors and any(c is not None for c in colors):
            raise ValueError("mixed painted and unresolved faces; supply the base color")
        return {"vertices": cad._apply_transform(points, transform), "faces": faces, "tri_colors": colors}

    def bodies(self, path, oid, root_id, transform=IDENTITY, ancestors=()):
        self.nodes += 1
        if self.nodes > MAX_NODES or len(ancestors) >= MAX_DEPTH:
            raise ValueError("component graph exceeds work or depth limit")
        key = (path, oid)
        if key in ancestors:
            raise ValueError("cyclic component graph")
        unit, resources, _ = self.model(path)
        obj = resources.get(oid)
        if obj is None or obj.tag != CORE + "object" or obj.get("type", "model") != "model":
            raise ValueError(f"missing or unsupported object {path}#{oid}")
        meshes = obj.findall(CORE + "mesh")
        components = obj.findall(CORE + "components")
        if len(meshes) + len(components) != 1:
            raise ValueError("ambiguous object; expected a mesh or components")
        if meshes:
            label = self.labels.get((root_id, oid), {})
            extruder = label.get("extruder", self.labels.get((root_id, None), {}).get("extruder"))
            data = self.mesh(resources, obj, meshes[0], MM[unit], transform, extruder)
            yield {"source": f"{path}#{oid}", "name": label.get("name") or obj.get("name") or f"body_{oid}",
                   "transform": list(transform), "unit": unit, **data}
            return
        if not len(components[0]) or "pid" in obj.attrib:
            raise ValueError("empty components or unsupported component property")
        for child in components[0]:
            if child.tag != CORE + "component" or ("path" in child.attrib and cad.PROD_NS + "path" in child.attrib):
                raise ValueError("ambiguous component reference")
            target = path
            ref = child.get(cad.PROD_NS + "path", child.get("path"))
            if ref is not None:
                target = _path(ref, posixpath.dirname(path))
                if target not in self.targets.get(path, []):
                    raise ValueError("missing component model relationship")
            combined = _finite(cad._compose_transforms(_transform(child, MM[unit]), transform))
            yield from self.bodies(target, child.attrib["objectid"], root_id, combined, ancestors + (key,))

    def instances(self):
        unit, resources, root = self.model(self.root)
        items = _one(root, "build")
        if not len(items):
            raise ValueError("missing build items")
        for item in items:
            oid = item.attrib["objectid"]
            if (item.tag != CORE + "item" or item.get("printable", "true") not in ("true", "1")
                    or "path" in item.attrib or cad.PROD_NS + "path" in item.attrib):
                raise ValueError("unsupported build item; resolve before importing")
            bodies = list(self.bodies(self.root, oid, oid))
            name = self.labels.get((oid, None), {}).get("name") or resources[oid].get("name") or f"object_{oid}"
            yield f"{self.root}#{oid}", name, _transform(item, MM[unit]), bodies


def _summarize(items, assets):
    instances, copies = [], Counter()
    for build_index, (source, name, transform, bodies) in enumerate(items):
        part_id = "part-" + _digest(source.encode())[:16]
        copies[part_id] += 1
        corners = []
        for index, body in enumerate(bodies):
            mesh = {k: body.pop(k) for k in ("vertices", "faces", "tri_colors")}
            placed = cad._apply_transform(mesh["vertices"], transform)
            for point in placed:
                _finite(point)
            corners.extend(cad._mesh_bbox(placed))
            data = _json(mesh)
            digest = _digest(data)
            assets[digest + ".json"] = data
            body.update(id=f"{part_id}-body-{index}", mesh_sha256=digest, triangles=len(mesh["faces"]),
                        colors=sorted(set(mesh["tri_colors"])))
        lo, hi = cad._mesh_bbox(corners)
        instances.append({
            "id": f"{part_id}-{copies[part_id]}", "part_id": part_id, "source": source,
            "name": name, "build_index": build_index, "transform": list(transform), "bodies": bodies,
            "bounds_mm": [list(lo), list(hi)], "dimensions_mm": _finite([b-a for a, b in zip(lo, hi)]),
        })
    return instances


def _read_geometry(raw, path, stl_unit, assets):
    if path.suffix.lower() == ".stl":
        scale = _unit(stl_unit)
        body = {"name": path.stem, "source": "stl", "unit": stl_unit,
                "transform": list(IDENTITY), **_stl(raw, scale)}
        instances = _summarize([("stl", path.stem, IDENTITY, [body])], assets)
        return instances, [], {"unit": stl_unit, "mm_per_unit": scale, "source": "maker"}
    if stl_unit is not None:
        raise ValueError("--stl-unit cannot override 3MF units")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            package = _Package(archive)
            instances = _summarize(package.instances(), assets)
            unit, _, root = package.model(package.root)
            palette = [{"color": color, "material": material} for color, material in package.palette]
            scale = {"unit": unit, "mm_per_unit": MM[unit],
                     "source": "declared" if "unit" in root.attrib else "3mf-default"}
            return instances, palette, scale
    except (zipfile.BadZipFile, ET.ParseError, zlib.error, LookupError, NotImplementedError,
            RecursionError, OverflowError, EOFError) as exc:
        raise ValueError(f"invalid or unsupported 3MF: {exc}") from exc


def _check_expectations(expected):
    if not isinstance(expected, dict) or set(expected) != {"parts", "inserts"}:
        raise ValueError("confirm both parts and inserts (use an empty list for no inserts)")
    parts = expected["parts"]
    if not isinstance(parts, dict) or not parts or not isinstance(expected["inserts"], list):
        raise ValueError("expected part counts by name and an insert list")
    for name, count in parts.items():
        if not isinstance(name, str) or not name.strip() or type(count) is not int or count < 1:
            raise ValueError("expected named parts with positive counts")
    for op in expected["inserts"]:
        if (not isinstance(op, dict) or not isinstance(op.get("part"), str) or op["part"] not in parts
                or not isinstance(op.get("name"), str) or not op["name"].strip()
                or type(op.get("count")) is not int or op["count"] < 1):
            raise ValueError("each insert needs its part, name and positive count")
        if "pause_mm" in op:
            z = op["pause_mm"]
            if type(z) not in (float, int) or z <= 0 or not math.isfinite(z):
                raise ValueError("expected a positive pause height in mm")


def _diff(parent, instances, palette):
    before = {x["id"]: x for x in parent["instances"]}
    after = {x["id"]: x for x in instances}
    return {"added": sorted(after.keys() - before.keys()), "removed": sorted(before.keys() - after.keys()),
            "changed": sorted(k for k in before.keys() & after.keys() if before[k] != after[k]),
            "palette_changed": parent["palette"] != palette}


def _store(home):
    return Path(home or os.environ.get("PPP_HOME") or Path.home() / ".panda-panda-panda") / "candidates"


def _review(path, stl_unit, expectations, parent_id, home):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in (".stl", ".3mf"):
        raise ValueError("expected a downloaded STL or 3MF file")
    parent = load_candidate(parent_id, home=home) if parent_id is not None else None
    if expectations is None and parent:
        expectations = parent["expectations"]
    if expectations is not None:
        _check_expectations(expectations)
    with path.open("rb") as stream:
        raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError("input exceeds size limit")
    digest = _digest(raw)
    assets = {digest + suffix: raw}
    instances, palette, scale = _read_geometry(raw, path, stl_unit, assets)
    if (parent and not parent.get("preparation_id") and parent["source"]["sha256"] == digest and parent["scale"] == scale
            and parent["expectations"] == expectations):
        return parent, {}
    counts = Counter(i["name"] for i in instances)
    required = Counter(expectations["parts"]) if expectations else None
    completeness = "unverified" if required is None else "matched" if required == counts else "mismatch"
    losses = ["Mesh snapshot only: no feature history or confirmed assembly poses.",
              "No machine settings, G-code or insert pauses imported. Rebuild locally."]
    if any(None in b["colors"] for i in instances for b in i["bodies"]):
        losses.append("Missing color intent on uncolored bodies; confirm before assigning filament.")
    if not expectations:
        losses.append("Confirm intended part names, counts and insert operations independently of this file.")
    manifest = {
        "schema_version": 1, "parent_id": parent_id,
        "source": {"name": path.name, "format": suffix[1:], "sha256": digest},
        "scale": scale, "instances": instances, "palette": palette, "losses": losses,
        "counts": dict(counts), "expectations": expectations, "completeness": completeness,
        "missing": dict(required - counts) if required else {},
        "unexpected": dict(counts - required) if required else {},
        "diff": _diff(parent, instances, palette) if parent else None,
    }
    manifest["candidate_id"] = _digest(_json(manifest))
    return manifest, assets


def inspect_model(path, *, stl_unit=None, expectations=None, parent_id=None, home=None) -> dict:
    """Preview the exact candidate and losses without persisting anything."""
    return _review(path, stl_unit, expectations, parent_id, home)[0]


def import_model(path, *, stl_unit=None, expectations=None, parent_id=None, home=None,
                 reviewed_id: Optional[str] = None) -> dict:
    """Save a new candidate, never overwriting an earlier download or granting approval."""
    manifest, assets = _review(path, stl_unit, expectations, parent_id, home)
    candidate_id = manifest["candidate_id"]
    if reviewed_id is not None and candidate_id != reviewed_id:
        raise ValueError("candidate changed since review; inspect again")
    return _save_candidate(manifest, assets, home)


def _save_candidate(manifest, assets, home):
    candidate_id = manifest["candidate_id"]
    store = _store(home)
    store.mkdir(parents=True, exist_ok=True)
    target = store / candidate_id
    if target.exists():
        return load_candidate(candidate_id, home=home)
    with tempfile.TemporaryDirectory(dir=store) as temp:
        for name, data in assets.items():
            (Path(temp) / name).write_bytes(data)
        (Path(temp) / "manifest.json").write_bytes(_json(manifest))
        Path(temp).rename(target)
    return manifest


def load_candidate(candidate_id: str, *, home=None) -> dict:
    """Read the manifest and check its identity and the exact original bytes."""
    if not re.fullmatch(r"[0-9a-f]{64}", candidate_id):
        raise ValueError("invalid candidate ID")
    directory = _store(home) / candidate_id
    manifest = json.loads((directory / "manifest.json").read_bytes())
    if (not isinstance(manifest, dict) or manifest.pop("candidate_id", None) != candidate_id
            or _digest(_json(manifest)) != candidate_id):
        raise ValueError("candidate manifest digest mismatch")
    if manifest["schema_version"] != 1:
        raise ValueError("unsupported candidate version")
    source = manifest["source"]
    if cad.sha256_file(directory / (source["sha256"] + "." + source["format"])) != source["sha256"]:
        raise ValueError("original source digest mismatch")
    return {**manifest, "candidate_id": candidate_id}


def load_scene(candidate_id: str, *, home=None) -> dict:
    """Return a mutable copy of the candidate with verified meshes in instances[].bodies[].

    Vertices are aligned instance-local mm (body transform already applied); the
    instance transform is the separate 3MF row-vector build placement. Faces index
    vertices; tri_colors index the candidate palette, never physical slots. None
    denotes absent color, not filament one. Check completeness before preparation.
    """
    scene = load_candidate(candidate_id, home=home)
    for instance in scene["instances"]:
        for body in instance["bodies"]:
            digest = body["mesh_sha256"]
            data = (_store(home) / candidate_id / (digest + ".json")).read_bytes()
            if _digest(data) != digest:
                raise ValueError("normalized mesh digest mismatch")
            body.update(json.loads(data))
    return scene


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for action in ("inspect", "import"):
        command = commands.add_parser(action)
        command.add_argument("path", type=Path)
        command.add_argument("--stl-unit", choices=MM)
        command.add_argument("--expectations", type=Path, help='Confirmed JSON: {"parts":{"dial":2},"inserts":[]}')
        command.add_argument("--parent-id", help="Compare with this candidate and inherit confirmed expectations.")
        if action == "import":
            command.add_argument("--reviewed-id", required=True, help="candidate_id from inspect")
    commands.add_parser("show").add_argument("candidate_id")
    args = vars(parser.parse_args(argv))
    action = args.pop("command")
    try:
        if args.get("expectations"):
            args["expectations"] = json.loads(args["expectations"].read_bytes())
        result = {"inspect": inspect_model, "import": import_model, "show": load_candidate}[action](**args)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"verdict": "BLOCKED", "error": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
