#!/usr/bin/env python3
"""Preview corrections, then accept a reviewed, local plate set. Never slice or send.

    bambu_prepare.py preview CANDIDATE settings.json [--workshop snapshot.json]
    bambu_prepare.py accept CANDIDATE PREVIEW
    bambu_prepare.py show CHILD

Example settings for uncolored STL (confirm units and parts during import):
    {"printer":"a1_mini","nozzle_mm":0.4,"material":"PLA","color":"#FF6600"}
Optional brim_mm and supports apply to all plates. Supply poses by instance ID
({"translate":[x,y,z],"rotate_deg":[x,y,z]} in local mm, extrinsic XYZ) for
assemblies. changes is keyed by the same IDs. A change may specify rotate_deg
for printing, grid:[3,2] with key_mm and joint_gap_mm, or a uniform scale.
protected entries have name and bounds_mm:[low,high] in local coordinates;
to resize, include uncut_id and each cutter_id and anchor (candidate meshes).
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import importlib
import json
import math
from pathlib import Path
import re
import struct
import sys
import tempfile
import zipfile

import bambu_3mf_pack as pack
import bambu_cad_preview as cad
import bambu_import as importer
import bambu_printers as printers
import bambu_spools as spools


def _repairs():
    # install.sh copies cad_lib next to scripts, not into site-packages.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        return importlib.import_module('cad_lib.repairs')
    except ImportError as exc:
        raise ValueError('Keyed splits and cavity resize require requirements-cad.txt') from exc
    finally:
        sys.path.pop(0)


def _vector(values):
    if len(values) != 3 or any(type(x) not in (int, float) or not math.isfinite(x) for x in values):
        raise ValueError('Expected three finite coordinates')
    return values


def _npz(path, vertices, faces, colors=None):
    """Write the packer's mesh subset of NPY v1 without a NumPy dependency."""
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, values, dtype, fmt in (('vertices', vertices, '<f8', 'd'),
                                         ('faces', faces, '<i4', 'i'),
                                         ('tri_colors', colors, '<i4', 'i')):
            if values is None:
                continue
            shape = (len(values),) if name == 'tri_colors' else (len(values), 3)
            meta = repr({'descr': dtype, 'fortran_order': False, 'shape': shape}).encode('ascii')
            header = meta + b' ' * (-(11 + len(meta)) % 64) + b'\n'
            flat = values if len(shape) == 1 else [v for row in values for v in row]
            archive.writestr(name + '.npy', b'\x93NUMPY\x01\x00' + struct.pack('<H', len(header)) +
                             header + struct.pack(f'<{len(flat)}{fmt}', *flat))


def _slot_plan(scene, profile, settings, workshop):
    status = workshop.get('status', {})
    target = workshop.get('target') or {}
    if (workshop.get('reconciliation_required') or target.get('printer', profile.key) != profile.key
            or (target.get('nozzle_mm') and str(target['nozzle_mm']) != profile.nozzle_mm)
            or (status.get('source') in ('live', 'file') and status.get('observed_printer') != profile.key)):
        raise ValueError('Reconcile the workshop printer and nozzle with the target before packing')
    stock = workshop.get('spools', {})
    loaded = stock.get('loaded_slots', [])
    shelf = [s for s in stock.get('spools', []) if s.get('location') == 'shelf']
    routing = printers.filament_nozzles_from_status(status, profile)
    requested = printers.parse_filament_nozzles(settings.get('filament_nozzles'), profile)
    palette = scene['palette']
    uncolored = [b for i in scene['instances'] for b in i['bodies'] if None in b['colors']]
    if uncolored:
        for body in uncolored:
            body['tri_colors'] = [len(palette)] * len(body['faces'])
        palette.append({'color': settings.get('color'), 'material': None})
    rows, occupied = [], set()
    for index, entry in enumerate(palette):
        color = str(entry['color']).upper()
        if not re.fullmatch('#[0-9A-F]{6}', color):
            raise ValueError('Confirm missing color intent as #RRGGBB before assigning filaments')
        raw = entry['material'] or settings.get('material')
        material = pack._normalize_material_preset_key(raw)
        if not material or (pack._is_abrasive_material(raw) and not pack._is_abrasive_material(material)):
            raise ValueError(f'Confirm a supported material for {color}: {raw}')
        entry.update(color=color, material=raw)

        def matches(item):
            return (item.get('hex') == color and item.get('material') and
                    spools._materials_compatible(raw, item['material']) and
                    pack._normalize_material_preset_key(item['material']) == material)

        hit = next((s for s in loaded if matches(s) and s['slot'] not in occupied and s.get('remain_grams') != 0
                    and s.get('resolution_source') != 'unverified_manual'), None)
        slot = hit['slot'] if hit else None
        filament = index + 1
        extruder = routing.get(slot, requested.get(filament))
        if not profile.is_multi_nozzle:
            extruder = profile.nozzles[0].extruder
        if not extruder or requested.get(filament, extruder) != extruder:
            raise ValueError(f'Confirm filament_nozzles for filament {filament} against the actual slot')
        nozzle = printers.nozzle_for(profile, extruder)
        if printers.unprintable_on(nozzle, material) or (profile.nozzle_mm == '0.2' and pack._is_abrasive_material(raw)):
            raise ValueError(f'{raw} incompatible with {nozzle.label} {profile.nozzle_mm} mm nozzle')
        occupied.add(slot)
        rows.append({'palette_index': index, 'filament': filament, 'slot': slot, 'color': color,
                     'material': material, 'nozzle': nozzle.label, 'extruder': extruder,
                     'action': 'verify' if hit else 'swap' if any(map(matches, shelf)) else 'source',
                     'observed_at': hit.get('observed_at') if hit else None})
    return rows


def _single_body(candidate_id, home):
    scene = importer.load_scene(candidate_id, home=home)
    if len(scene['instances']) != 1 or len(scene['instances'][0]['bodies']) != 1:
        raise ValueError('Supply one uncut solid and one solid per cutter')
    return scene['instances'][0]['bodies'][0]


def _correct(instance, change, inserts, workshop, home):
    bodies = instance['bodies']
    protected = change.get('protected', [])
    for region in protected:
        low, high = map(_vector, region['bounds_mm'])
        if not region.get('name') or any(a >= b for a, b in zip(low, high)):
            raise ValueError('Invalid protected bounds')
        if 'measurement' in region:
            measurement = workshop.get('measurements', {}).get('measurements', {}).get(region['measurement'])
            if not measurement or not measurement.get('applicable') or measurement.get('provisional'):
                raise ValueError(f"Confirm measurement for protected {region['name']}")
            axis = ('x', 'y', 'z').index(region['axis'])
            actual = high[axis] - low[axis]
            required = measurement['value_mm'] + float(region.get('clearance_mm', 0))
            region.update(available_mm=actual, required_mm=required)
            if actual < required:
                raise ValueError(f"Protected {region['name']} at {low}: {actual:g} mm available, need {required:g} mm")
    if 'scale' not in change and 'grid' not in change:
        return [bodies]
    if 'scale' in change and 'grid' in change:
        raise ValueError('Preview resize and split separately')
    if 'scale' in change:
        scale = float(change['scale'])
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError('Scale must be positive and finite')
        if not protected and not inserts:
            for body in bodies:
                body['vertices'] = [[scale * x for x in v] for v in body['vertices']]
            return [bodies]
        if (not protected or not change.get('uncut_id') or
                any(not r.get('cutter_id') or 'anchor' not in r for r in protected)):
            raise ValueError('Request a revised export: need verified uncut body, matching cutters and anchors')
        if inserts:
            raise ValueError('Request a revised export with updated insert operations after resizing')
    if len(bodies) != 1 or len(set(bodies[0]['tri_colors'])) != 1:
        raise ValueError('Export single-material solids before keyed cuts or cavity repair')
    if 'scale' in change:
        features = [dict(r, cutter=_single_body(r['cutter_id'], home)) for r in protected]
        result = _repairs().resize(bodies[0], scale, _single_body(change['uncut_id'], home), features)
        for region in protected:
            anchor = region['anchor']
            region['bounds_mm'] = [[v + (scale - 1)*a for v, a in zip(point, anchor)]
                                   for point in region['bounds_mm']]
            region['anchor'] = [a * scale for a in anchor]
        return [[result]]
    pieces = _repairs().keyed_grid(bodies[0], change['grid'], change.get('key_mm', 1),
                                    change.get('joint_gap_mm', 0.2), protected)
    return [[piece] for piece in pieces]


def _piece(instance, bodies, iid, change, root, report):
    # Keep local coordinates unchanged so print rotations never move an assembly joint.
    verts, faces, parts = [], [], []
    for n, body in enumerate(bodies):
        colors = body['tri_colors']
        source = f'{iid}-{n}.npz'
        _npz(root / source, body['vertices'], body['faces'], colors if len(set(colors)) > 1 else None)
        parts.append({'name': body['name'], 'source': '../' + source, 'extruder': colors[0] + 1})
        offset = len(verts)
        faces.extend([[i + offset for i in f] for f in body['faces']])
        verts.extend(body['vertices'])
    basis = [(1, 0, 0), (0, 1, 0), (0, 0, 1)]
    if 'rotate_deg' in change:
        rows = cad._transform_verts_pose(basis, (0, 0, 0), _vector(change['rotate_deg']), (0, 0, 0))
        matrix = [x for row in rows for x in row]
    else:
        matrix = instance['transform'][:9]
    placed = cad._apply_transform(verts, matrix + [0, 0, 0])
    low, high = cad._mesh_bbox(placed)
    dims = [b-a for a, b in zip(low, high)]
    tf = matrix + [0, 0, -low[2]]
    with tempfile.TemporaryDirectory(dir=root) as temp:
        path = Path(temp) / f'{iid}.npz'
        _npz(path, verts, faces)
        best = cad.score_orientations(path, printer=report['printer'])['recommended']
        _npz(path, cad._apply_transform(verts, tf), faces)
        checks = cad.inspect_cad(path, render_png=False, **report['cad_options'])
    rules = {f['rule'] for f in checks['findings']}
    grid = [max(1, math.ceil(d/b)) for d, b in zip(dims[:2], checks['bed_mm'])]
    report['parts'].append({'id': iid, 'name': instance['name'], 'dimensions_mm': dims,
                            'orientation': best, 'suggested_grid': grid, 'findings': checks['findings'],
                            'suggested_brim_mm': 5 if rules & {'stability', 'warp_risk'} else 0,
                            'suggested_supports': bool(rules & {'overhang', 'hole_ceiling', 'floating'}),
                            'protected': change.get('protected', [])})
    return {'name': iid, 'parts': parts, 'extruder': parts[0]['extruder'],
            'transform': ' '.join(map(str, tf))}


def _pieces(scene, report, workshop, root, home):
    changes = report['settings'].get('changes', {})
    ids = {i['id'] for i in scene['instances']}
    if changes.keys() - ids:
        raise ValueError('Unknown instance in corrections; recheck candidate IDs')
    expected = scene['expectations']['inserts']
    recipients = [0] * len(expected)
    specs, items, inserts = {}, [], {}
    assembly_targets = {}
    for instance in scene['instances']:
        iid = instance['id']
        source_id = instance.get('source_instance_id', iid)
        change = deepcopy(changes.get(iid, {}))
        if instance.get('protected'):
            if 'protected' in change and change['protected'] != instance['protected']:
                raise ValueError('Revise the original candidate to change protected interfaces')
            change['protected'] = instance['protected']
        operations = {n: op for n, op in enumerate(expected) if op['part'] == instance['name']
                      and op.get('instance_id', source_id) == source_id}
        if source_id != iid:
            names = {r['name'] for r in instance['protected']}
            operations = {n: op for n, op in operations.items() if op['name'] in names}
        if scene['counts'][instance['name']] > 1 and any('instance_id' not in op for op in operations.values()):
            raise ValueError('Identify the repeated insert recipient with instance_id')
        # A build transform can include scale. Replacing it with a rotation or
        # stripping it for assembly would change the part, not just its pose.
        matrix = instance['transform']
        rows = [matrix[i:i+3] for i in (0, 3, 6)]
        if importer._determinant(matrix) < 0 or any(
                abs(cad._vdot(a, b) - int(i == j)) > 1e-5
                for i, a in enumerate(rows) for j, b in enumerate(rows)):
            raise ValueError('Bake non-rigid or mirrored build transforms in the source before preparation')
        groups = _correct(instance, change, operations, workshop, home)
        protected = change.get('protected', [])
        assigned = [0] * len(protected)
        for index, bodies in enumerate(groups):
            piece_id = iid if len(groups) == 1 else f'{iid}-piece-{index+1}'
            # Instructions may name the original, a previously split input, or a final piece.
            for target in {source_id, iid, piece_id}:
                assembly_targets.setdefault(target, []).append(piece_id)
            if len(groups) > 1:
                low, high = cad._mesh_bbox(bodies[0]['vertices'])
                change['protected'] = []
                for n, region in enumerate(protected):
                    if all(a <= x <= y <= b for a, x, y, b in zip(low, *region['bounds_mm'], high)):
                        change['protected'].append(region)
                        assigned[n] += 1
            spec = _piece(instance, bodies, piece_id, change, root, report)
            specs[piece_id] = spec
            transform = list(cad._parse_transform(spec['transform']))
            items.append((instance['source'], instance['name'], transform, bodies))
            inserts[piece_id] = []
            for n, op in operations.items():
                if len(groups) > 1 and not any(r['name'] == op['name'] for r in change['protected']):
                    continue
                if 'pause_mm' in op and (transform[:9] != matrix[:9] or
                                         op['pause_mm'] >= report['parts'][-1]['dimensions_mm'][2]):
                    raise ValueError('Reconfirm insert pause height for this print orientation')
                inserts[piece_id].append(dict(op, instance_id=piece_id))
                recipients[n] += 1
            report['parts'][-1]['source_instance_id'] = source_id
        if len(groups) > 1 and any(count != 1 for count in assigned):
            raise ValueError('Every protected volume must belong to one split piece')
    if any(count != 1 for count in recipients):
        raise ValueError('Resolve missing or ambiguous insert placement; identify protected volumes by insert name')
    steps = []
    for step in report['settings'].get('assembly_steps', []):
        iid = step['instance_id']
        if iid not in assembly_targets:
            raise ValueError(f'Assembly instruction for unknown instance {iid}')
        steps.append(dict(step, piece_ids=assembly_targets[iid]))
    if steps:
        report['settings'] = dict(report['settings'], assembly_steps=steps)
    assets = {}
    instances = importer._summarize(items, assets)
    for obj, part in zip(instances, report['parts']):
        obj.update(id=part['id'], source_instance_id=part['source_instance_id'], protected=part['protected'])
    for name, data in assets.items():
        (root / name).write_bytes(data)
    report['instances'] = instances
    return specs, inserts


def _plates(report, profile, specs, inserts, root):
    slots = report['slot_map']
    colors = list(pack._load_project_settings(None, None, profile)['filament_colour'])
    colors[:len(slots)] = [s['color'] for s in slots]
    brim = float(report['settings'].get('brim_mm', 0))
    supports = report['settings'].get('supports', False)
    if not math.isfinite(brim) or brim < 0 or type(supports) is not bool:
        raise ValueError('Use nonnegative brim_mm and boolean supports')
    overrides = {'filament_colour': colors, 'enable_support': '1' if supports else '0',
                 'enable_prime_tower': '1' if len(slots) > 1 else '0',
                 'brim_type': 'outer_only' if brim else 'no_brim', 'brim_width': str(brim)}
    base = {'printer': profile.key, 'nozzle': profile.nozzle_mm, 'mode': 'functional',
            'material': report['cad_options']['material'], 'project_overrides': overrides,
            'slot_materials': {str(s['filament']): s['material'] for s in slots}}
    if profile.is_multi_nozzle:
        base['filament_nozzles'] = {str(s['filament']): s['extruder'] for s in slots}
    gap = pack.DEFAULT_MIN_GAP_MM + 2 * brim
    pending = [list(specs)]
    while pending:
        ids = pending.pop(0)
        number = len(report['plates']) + 1
        prefix = f'plate-{number}/'
        folder = root / prefix
        folder.mkdir(exist_ok=True)
        operations = [op for iid in ids for op in inserts[iid]]
        manifest = dict(base, objects=[specs[iid] for iid in ids],
                        pause_z=[op['pause_mm'] for op in operations if 'pause_mm' in op])
        path, packed = folder / 'manifest.json', folder / 'packed.3mf'
        path.write_bytes(importer._json(manifest))
        try:
            result = pack.pack_from_manifest(path, packed, auto_brim=False, auto_arrange=True, min_gap_mm=gap)
        except pack.AutoArrangeError as exc:
            if not exc.multi_plate_split:
                raise
            pending[:0] = [p['objects'] for p in exc.multi_plate_split]
            continue
        # Freeze the exact placements, not a request to arrange again at replay.
        for placement, obj in zip(result['layout_placements'], manifest['objects']):
            obj['transform'] = pack._replace_affine_xy(obj['transform'], placement['tx'], placement['ty'])
            placement['transform'] = list(cad._parse_transform(obj['transform']))
        path.write_bytes(importer._json(manifest))
        audit = pack.audit_3mf(packed, printer=profile.key, min_gap_mm=gap)
        audit['path'] = prefix + packed.name
        check = cad.inspect_cad(packed, **report['cad_options'])
        png = 'packed_turnaround.png'
        check.update(input_path=packed.name, png_path=png, receipt_path='cad-preview-receipt.json')
        (folder / check['receipt_path']).write_bytes(importer._json(check))
        report['plates'].append({
            'plate_id': number, 'instance_ids': ids, 'inserts': operations, 'pause_layers': result['pause_layers'],
            'manifest': prefix + path.name, 'packed': audit['path'], 'packed_sha256': check['input_sha256'],
            'cad_receipt': prefix + check['receipt_path'], 'png': prefix + png,
            'assembly_receipt': prefix + 'assembly-check-receipt.json', 'audit': audit,
            'placements': result['layout_placements'], 'filaments_used': result['filaments_used'],
            'preset': result['preset'], 'notes': result['notes'], 'findings': check['findings'],
        })
        report['blockers'].extend(audit['errors'] + check['blockers'])
        if not check['png_generated'] or len(check['objects']) != len(ids):
            report['blockers'].append('Packed preview image or object count missing')


def _assembly(report, root, output):
    paths = [root / plate['packed'] for plate in report['plates']]
    return cad.assemble_check(paths[0], root / 'assembly_poses.json', additional_plates=paths[1:],
                              min_clearance_mm=report['settings'].get('clearance_mm', 0),
                              receipt_path=output / 'assembly-check-receipt.json', render_png=False)


def _poses(report, root):
    supplied = report['settings'].get('poses', {})
    sources = {i['id']: i['source_instance_id'] for i in report['instances']}
    if not supplied and len(set(sources.values())) == 1:
        supplied = {next(iter(sources.values())): {}}
    if set(supplied) != set(sources.values()):
        raise ValueError('Supply explicit assembly poses keyed by every original instance ID')
    poses = []
    for plate in report['plates']:
        for iid in plate['instance_ids']:
            pose = supplied[sources[iid]]
            poses.append({'build_index': len(poses), 'instance_id': iid, 'object': iid,
                          'translate': _vector(pose.get('translate', [0, 0, 0])),
                          'rotate_deg': _vector(pose.get('rotate_deg', [0, 0, 0]))})
    (root / 'assembly_poses.json').write_bytes(importer._json({'poses': poses}))
    receipt = _assembly(report, root, root)
    receipt.update(input_path=report['plates'][0]['packed'], poses_path='assembly_poses.json',
                   receipt_path='assembly-check-receipt.json')
    (root / receipt['receipt_path']).write_bytes(importer._json(receipt))
    report['assembly'] = receipt
    for plate in report['plates']:
        local = dict(receipt, input_path='packed.3mf', input_sha256=plate['packed_sha256'],
                     poses_path='../assembly_poses.json')
        (root / plate['assembly_receipt']).write_bytes(importer._json(local))
    if receipt['verdict'] != 'OK':
        report['blockers'].extend(receipt['blockers'] or [receipt['verdict']])


def _brief(report):
    lines = ['Revise the export without changing protected interfaces or intended colors.']
    lines.extend(report['blockers'])
    for part in report['parts']:
        lines.append(f"{part['id']} ({part['name']}): {part['dimensions_mm']} mm; "
                     f"suggested orientation XYZ {part['orientation']['euler_xyz_deg']} degrees.")
        if max(part['suggested_grid']) > 1:
            lines.append(f"Try grid {part['suggested_grid']}; recheck joint and brim margins.")
        for region in part['protected']:
            lines.append(f"Protect {region['name']} at {region['bounds_mm']} mm.")
            if 'required_mm' in region:
                lines.append(f"{region['available_mm']:g} mm available; need {region['required_mm']:g} mm.")
        for finding in part['findings']:
            lines.append(f"{finding.get('where', part['id'])}: {finding['message']}")
    for plate in report['plates']:
        lines.extend(note for note in plate['notes'] if note.startswith('WARNING'))
        lines.extend(plate['audit']['warnings'])
    return '\n'.join(lines)


def _store(home):
    return importer._store(home).parent / 'preparations'


def preview(candidate_id, settings, *, workshop=None, home=None):
    """Generate one immutable review. A review is neither a candidate nor approval to print."""
    scene = importer.load_scene(candidate_id, home=home)
    report = {'schema_version': 1, 'parent_id': candidate_id, 'settings': settings,
              'expectations': scene['expectations'], 'parts': [], 'plates': [], 'blockers': [],
              'assembly': {'verdict': 'UNVERIFIED'}, 'studio': 'pending', 'physical_fit': 'pending'}
    store = _store(home)
    store.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=store) as temp:
        root = Path(temp)
        try:
            if scene['completeness'] != 'matched':
                raise ValueError(f"Confirm part counts and inserts: missing {scene['missing']}, unexpected {scene['unexpected']}")
            profile = printers.get_printer(settings['printer'], settings['nozzle_mm'])
            slots = _slot_plan(scene, profile, settings, workshop or {})
            material = max((s['material'] for s in slots), key=pack._needs_enclosure_material)
            report.update(printer=profile.key, nozzle_mm=float(profile.nozzle_mm), slot_map=slots,
                          palette=scene['palette'], bed_mm=list(profile.bed_mm),
                          cad_options={'printer': profile.key, 'nozzle_mm': float(profile.nozzle_mm), 'material': material})
            specs, inserts = _pieces(scene, report, workshop or {}, root, home)
            _plates(report, profile, specs, inserts, root)
            _poses(report, root)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            report['blockers'].append(str(exc))
        report['verdict'] = 'BLOCKED' if report['blockers'] else 'REVIEW'
        report['correction_request'] = _brief(report)
        report['files'] = {p.relative_to(root).as_posix(): cad.sha256_file(p) for p in root.rglob('*') if p.is_file()}
        data = importer._json(report)
        preview_id = importer._digest(data)
        (root / 'preview.json').write_bytes(data)
        directory = store / preview_id
        if not directory.exists():
            root.rename(directory)
    return dict(report, preview_id=preview_id, directory=str(directory))


def _load(preview_id, home):
    if not re.fullmatch('[0-9a-f]{64}', preview_id):
        raise ValueError('Invalid preparation ID')
    root = _store(home) / preview_id
    data = (root / 'preview.json').read_bytes()
    if importer._digest(data) != preview_id:
        raise ValueError('Preparation digest mismatch')
    report = json.loads(data)
    if report['schema_version'] != 1 or report['verdict'] != 'REVIEW':
        raise ValueError('Unsupported or blocked preparation')
    for name, digest in report['files'].items():
        path = root / name
        if not path.is_file() or cad.sha256_file(path) != digest:
            raise ValueError(f'Missing file or digest mismatch: {name}')
    return dict(report, preview_id=preview_id, directory=str(root))


def accept(candidate_id, preview_id, *, home=None):
    """Accept the specific settings and warnings, never suppress failures or reuse stale reviews."""
    parent = importer.load_candidate(candidate_id, home=home)
    report = _load(preview_id, home)
    if report['parent_id'] != candidate_id:
        raise ValueError('Review is stale for this candidate; preview again')
    root = Path(report['directory'])
    with tempfile.TemporaryDirectory(dir=root.parent) as temp:
        for plate in report['plates']:
            packed = root / plate['packed']
            audit = pack.audit_3mf(packed, printer=report['printer'], min_gap_mm=plate['audit']['min_gap_mm'])
            check = cad.inspect_cad(packed, render_png=False, receipt_path=Path(temp) / 'check.json', **report['cad_options'])
            if (audit['verdict'] != 'PROCEED' or check['verdict'] != 'PASS' or
                    check['input_sha256'] != plate['packed_sha256'] or check['findings'] != plate['findings']):
                raise ValueError('Packed plate or findings changed; preview again')
        if _assembly(report, root, Path(temp))['verdict'] != 'OK':
            raise ValueError('Assembly no longer verified; preview again')
    source = parent['source']
    name = source['sha256'] + '.' + source['format']
    assets = {name: (importer._store(home) / candidate_id / name).read_bytes()}
    for item in report['instances']:
        for body in item['bodies']:
            name = body['mesh_sha256'] + '.json'
            assets[name] = (root / name).read_bytes()
    child = dict(parent, parent_id=candidate_id, preparation_id=preview_id, instances=report['instances'],
                 palette=report['palette'], diff=importer._diff(parent, report['instances'], report['palette']))
    del child['candidate_id']
    child['candidate_id'] = importer._digest(importer._json(child))
    return importer._save_candidate(child, assets, home)


def load_preparation(candidate_id, *, home=None):
    """Resolve the accepted child to its digest-checked local files and plate map."""
    child = importer.load_scene(candidate_id, home=home)
    if 'preparation_id' not in child:
        raise ValueError('Candidate has no accepted preparation')
    return dict(_load(child['preparation_id'], home), candidate_id=candidate_id)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    review = sub.add_parser('preview')
    review.add_argument('candidate_id')
    review.add_argument('settings', type=Path)
    review.add_argument('--workshop', type=Path, help='Private bambu_context.py inspect JSON snapshot')
    save = sub.add_parser('accept')
    save.add_argument('candidate_id')
    save.add_argument('preview_id')
    sub.add_parser('show').add_argument('candidate_id')
    args = parser.parse_args(argv)
    try:
        if args.command == 'preview':
            workshop = json.loads(args.workshop.read_bytes()) if args.workshop else None
            result = preview(args.candidate_id, json.loads(args.settings.read_bytes()), workshop=workshop)
        elif args.command == 'accept':
            result = accept(args.candidate_id, args.preview_id)
        else:
            result = load_preparation(args.candidate_id)
    except (ValueError, OSError, TypeError, KeyError) as exc:
        print(json.dumps({'error': str(exc)}))
        return 2
    print(json.dumps(result, indent=2))
    return int(result.get('verdict') == 'BLOCKED')


if __name__ == '__main__':
    raise SystemExit(main())
