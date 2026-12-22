#!/usr/bin/env python3
"""Review an accepted preparation locally. Only the operator sends in Studio.

    bambu_release.py review CHILD --plate 1 --device bench [--status-file status.json]
    bambu_release.py handoff ATTEMPT [--on-hand magnet=2]
    bambu_release.py show ATTEMPT
    bambu_release.py cancel ATTEMPT

Each packed project contains one Studio plate. --plate selects a project in
the complete preparation, not an index inside a multi-plate Studio archive.
No device adapter ships here. Approval and dispatch are local contracts only,
not CLI actions. Neither an offline status file nor a GUI can prove delivery.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing, contextmanager
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile

import bambu_3mf_pack as pack
import bambu_hardware as hardware
import bambu_preflight as preflight
import bambu_prepare as prepare
import bambu_printers as printers
import bambu_slice_gate as gate


def _root():
    return hardware.default_inventory_path().parent / 'releases'


@contextmanager
def _transaction():
    _root().mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(_root() / 'attempts.sqlite3')) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS attempts '
                   '(id TEXT PRIMARY KEY, device TEXT, state TEXT, data TEXT)')
        yield db


def _read(db, aid):
    row = db.execute('SELECT state, data FROM attempts WHERE id=?', (aid,)).fetchone()
    if not row:
        raise ValueError('Unknown local attempt')
    job = dict(json.loads(row[1]), state=row[0])
    if job['state'] == 'approved' and not 0 <= time.time() - job['reviewed_at'] <= 120:
        job['state'] = 'expired'
    return job


def _save(db, job):
    db.execute('INSERT OR REPLACE INTO attempts VALUES (?, ?, ?, ?)',
               (job['attempt_id'], job['device'], job['state'], json.dumps(job, allow_nan=False)))
    return job


def _available(db, device):
    pending = db.execute("SELECT id FROM attempts WHERE device=? AND state='uncertain'", (device,)).fetchone()
    if pending:
        raise ValueError(f'Uncertain dispatch: reconcile {pending[0]} before retrying or accounting')


def _selected(job):
    return job['plates'][job['plate_id'] - 1]


def _check_files(job):
    prepare.load_preparation(job['candidate_id'])
    for plate in job['plates']:
        for key in ('sliced', 'preview', 'verdict'):
            if gate.sha256_file(Path(plate[key])) != plate[key + '_sha256']:
                raise ValueError(f'Changed {key} evidence; review again')


def load_attempt(attempt_id):
    """Reload the local review, including its selected plate and checked paths."""
    with _transaction() as db:
        job = _read(db, attempt_id)
    _check_files(job)
    return job


def _check_set(run):
    # A split part has multiple printable IDs but only one source instance.
    parts = {i['id']: i for i in run['instances']}
    sources = {i['source_instance_id']: i['name'] for i in parts.values()}
    expected = run['expectations']
    if Counter(sources.values()) != expected['parts']:
        raise ValueError(f"Part counts differ: expected {expected['parts']}, found {dict(Counter(sources.values()))}")
    ids = [iid for plate in run['plates'] for iid in plate['instance_ids']]
    if Counter(ids) != Counter(parts.keys()):
        raise ValueError('Incomplete or duplicate plate instances')
    pending = list(expected['inserts'])
    for plate in run['plates']:
        for op in plate['inserts']:
            iid = op['instance_id']
            if iid not in plate['instance_ids'] or op['part'] != parts[iid]['name']:
                raise ValueError(f"Wrong plate or recipient for {op['name']}")
            for wanted in pending:
                if (wanted.get('instance_id', parts[iid]['source_instance_id']) == parts[iid]['source_instance_id']
                        and dict(wanted, instance_id=iid) == op):
                    pending.remove(wanted)
                    break
            else:
                raise ValueError(f"Unexpected insert {op['name']}")
    if pending:
        raise ValueError(f'Missing inserts: {pending}')


def _toolpath(stream):
    """Count distinct Studio object labels with extrusion, not layer repeats."""
    labels, pauses = set(), []
    label = z = None
    for line in stream:
        line = line.strip()
        if line.startswith(b';'):
            start = re.match(rb';\s*start printing object, unique label id:\s*(\d+)', line)
            height = re.match(rb';\s*Z_HEIGHT:\s*([\d.]+)', line)
            if start:
                label = int(start[1])
            elif b'stop printing object' in line:
                label = None
            elif height:
                z = round(float(height[1]), 3)
            continue
        cmd = line.partition(b';')[0].strip()
        if re.fullmatch(rb'M400\s+U1', cmd):
            if z is None:
                raise ValueError('Cannot locate executable pause height in plate')
            pauses.append(z)
        elif label is not None and cmd.startswith((b'G1 ', b'G2 ', b'G3 ')):
            extrusion = re.search(rb'\sE([\d.]+)', cmd)
            if extrusion and float(extrusion[1]) > 0 and (b' X' in cmd or b' Y' in cmd):
                labels.add(label)
    return len(labels), pauses


def _filament_values(settings, key, fid):
    # Like the packer, allow multiple entries per filament, with a stride per key.
    colors, values = settings.get('filament_colour'), settings.get(key)
    if (not isinstance(colors, list) or not 1 <= fid <= len(colors) or
            not isinstance(values, list) or not values or len(values) % len(colors)):
        raise ValueError(f'Filament {fid}: missing or ambiguous sliced material setting {key}')
    stride = len(values) // len(colors)
    return values[(fid - 1) * stride:fid * stride]


def _stock_matches(slot, material):
    """A family alone cannot establish a specific variant on a physical spool."""
    preset = pack.MATERIAL_PRESETS[material]
    name = preset['settings_prefix'].casefold()
    labels = {material, name, name.removeprefix('bambu ')}
    kind = str(slot.get('type') or '').strip().casefold()
    brand = str(slot.get('sub_brand') or '').strip().casefold()
    if kind != preset['filament_type'].casefold() and kind not in labels:
        return False
    if brand:
        return slot.get('rfid_verified') is True and brand in labels
    return kind in labels


def _archive(run, plate, sliced, preview, status):
    with zipfile.ZipFile(sliced) as archive:
        members = archive.namelist()
        if (len(set(members)) != len(members) or
                [m for m in members if m.endswith('.gcode')] != ['Metadata/plate_1.gcode']):
            raise ValueError('Expected a single unambiguous Studio plate with archived G-code')
        png = archive.read('Metadata/plate_1.png')
        if not png.startswith(b'\x89PNG\r\n\x1a\n') or png != preview.read_bytes():
            raise ValueError('Plate preview mismatch')
        xml = ET.fromstring(archive.read('Metadata/slice_info.config'))
        info, index = preflight._select_plate_from_xml(xml)
        if index != 1:
            raise ValueError('Wrong Studio plate')
        objects = [obj.get('name') for obj in info.findall('object')
                   if obj.get('skipped', 'false').lower() in ('false', '0')]
        if 'Metadata/plate_1.json' in members:
            boxes = json.loads(archive.read('Metadata/plate_1.json'))['bbox_objects']
            visible = [box['name'] for box in boxes if box['name'].lower() != 'wipe_tower']
            if Counter(visible) != Counter(objects):
                raise ValueError('Plate preview objects differ from slice')
        with archive.open('Metadata/plate_1.gcode') as stream:
            count, pauses = _toolpath(stream)
        names = {i['id']: i['name'] for i in run['instances'] if i['id'] in plate['instance_ids']}
        if Counter(objects) != Counter(plate['instance_ids']) or count != len(objects):
            raise ValueError(f"Plate {plate['plate_id']} instance mismatch: expected {names}, "
                             f'found {objects} and {count} toolpaths')
        required = sorted({round(op['pause_mm'], 3) for op in plate['inserts'] if 'pause_mm' in op})
        if pauses != required:
            raise ValueError(f"Plate {plate['plate_id']} executable pauses at {pauses} mm; need {required} mm")
        settings = json.loads(archive.read('Metadata/project_settings.config'))
    printer, nozzles = preflight.plate_nozzle_info(sliced, plate_index=1)
    if printer != run['printer'] or printers.validate_project_nozzles(settings) != str(run['nozzle_mm']):
        raise ValueError('Sliced printer or nozzle differs from preparation')
    if printers.PRINTERS[printer].is_multi_nozzle:
        pin = info.find("metadata[@key='filament_maps']")
        if pin is None or not pin.get('value', '').strip():
            raise ValueError('Missing sliced nozzle assignments')
    metrics = gate._extract_slice_info_metrics(sliced, 1)
    if any(not math.isfinite(metrics.get(k, 0)) or metrics.get(k, 0) <= 0 for k in ('weight_g', 'prediction_seconds')):
        raise ValueError('Missing sliced weight or time')
    grams = preflight.extract_reconciled_slot_grams(sliced)
    if (grams.warnings or not grams.gcode_complete or set(grams.grams) != set(plate['filaments_used'])
            or set(grams.gcode_grams) != set(grams.grams)):
        raise ValueError(f'Unverified filament usage: {grams.warnings}')
    # Small rounding differences can be below the parser's warning threshold.
    required_g = {fid: max(used, grams.gcode_grams[fid]) for fid, used in grams.grams.items()}
    slots = {s['slot']: s for s in status.get('ams_slots', [])}
    rows = []
    for fid, used in required_g.items():
        row = run['slot_map'][fid - 1]
        filament = info.find(f"filament[@id='{fid}']")
        preset = pack.MATERIAL_PRESETS[row['material']]
        types = _filament_values(settings, 'filament_type', fid)
        ids = _filament_values(settings, 'filament_settings_id', fid)
        if (filament.get('color', '').upper() != row['color'] or
                filament.get('type', '').upper() != preset['filament_type'] or
                any(t != preset['filament_type'] for t in types) or
                any(str(name).partition(' @BBL ')[0] != preset['settings_prefix'] for name in ids) or
                (printers.PRINTERS[printer].is_multi_nozzle and nozzles.get(fid) != row['extruder'])):
            raise ValueError(f'Filament {fid}: sliced color, material or nozzle changed')
        slot = slots.get(row['slot'], {})
        available = slot.get('remain_grams')
        if slot.get('remain_unknown') or slot.get('hex') != row['color'] or not _stock_matches(slot, row['material']):
            available = None
        rows.append(dict(row, grams=used, buffered_g=round(used * (1 + preflight.DEFAULT_RUNWAY_MARGIN), 2),
                         remaining_g=None if available is None else round(available - used, 2)))
    cost = gate._extract_waste_and_cost(sliced, 1, metrics['weight_g'], required_g)
    if not cost['cost_available']:
        cost['cost_source'] = 'unknown'
    return dict(metrics, instances=names, sliced=str(sliced), sliced_sha256=gate.sha256_file(sliced), preview=str(preview),
                preview_sha256=gate.sha256_file(preview), pauses_mm=pauses, slot_map=rows, waste_and_cost=cost,
                supports=settings.get('enable_support'), brim_type=settings.get('brim_type'),
                brim_width=settings.get('brim_width'))


def check_final_plate(attempt_id, path):
    """Check the operator's final archive for guides, not proof of sending or a CLI verdict."""
    job = load_attempt(attempt_id)
    if job['state'] != 'manual':
        raise ValueError('Expected a manual Studio handoff')
    run = prepare.load_preparation(job['candidate_id'])
    plate = run['plates'][job['plate_id'] - 1]
    sliced = Path(path).resolve()
    digest = gate.sha256_file(sliced)
    folder = _root().resolve() / attempt_id / 'manual' / digest
    folder.mkdir(parents=True, exist_ok=True)
    preview, error = gate.extract_plate_preview(sliced, folder)
    if error:
        raise ValueError(error)
    data = _archive(run, plate, sliced, preview, {})
    if data['sliced_sha256'] != digest:
        raise ValueError('Changed manual slice during review')
    return dict(data, plate_id=plate['plate_id'], inserts=plate['inserts'], instance_ids=plate['instance_ids'])


def review(candidate_id, plate_id, device, *, status=None):
    """Slice every accepted plate into fresh local evidence. Never contact a device."""
    run = prepare.load_preparation(candidate_id)
    _check_set(run)
    if not 1 <= plate_id <= len(run['plates']) or not device.strip():
        raise ValueError('Select a prepared plate and target device')
    with _transaction() as db:
        _available(db, device)
    root = Path(run['directory']).resolve()
    aid = uuid.uuid4().hex
    job = dict(attempt_id=aid, candidate_id=candidate_id, preparation_id=run['preview_id'],
               plate_id=plate_id, device=device, printer=run['printer'], nozzle_mm=run['nozzle_mm'],
               settings=run['settings'], state='review', plates=[], stock_source='snapshot' if status else 'unknown')
    for plate in run['plates']:
        paths = {k: root / plate[k] for k in ('packed', 'manifest', 'cad_receipt', 'assembly_receipt', 'png')}
        out = _root().resolve() / aid / str(plate['plate_id'])
        result = gate.run_slice_gate(paths['packed'], out, cad_receipt=paths['cad_receipt'],
                                     assembly_receipt=paths['assembly_receipt'], plate_index=1)
        if (result['slice_source'] != 'studio' or result['verdict'] != 'PROCEED' or result['warnings'] or
                result['input_sha256'] != plate['packed_sha256']):
            raise ValueError(f"Plate {plate['plate_id']} needs a zero-warning Studio slice: "
                             f"{result['blockers'] + result['warnings']}")
        data = _archive(run, plate, Path(result['exported_3mf_path']), Path(result['plate_preview_png']), status or {})
        if data['sliced_sha256'] != result['exported_3mf_sha256']:
            raise ValueError('Changed slice during review')
        job['plates'].append(dict(data, plate_id=plate['plate_id'], instance_ids=plate['instance_ids'],
                                  inserts=plate['inserts'], packed=str(paths['packed']), manifest=str(paths['manifest']),
                                  packed_sha256=plate['packed_sha256'], cad_preview=str(paths['png']),
                                  verdict=result['verdict_path'], verdict_sha256=gate.sha256_file(Path(result['verdict_path']))))
    with _transaction() as db:
        _available(db, device)
        db.execute("UPDATE attempts SET state='stale' WHERE device=? AND state IN ('approved','review')", (device,))
        return _save(db, job)


def _inserts(job, on_hand):
    required = Counter()
    for op in _selected(job)['inserts']:
        required[op['name']] += op['count']
    if not required:
        return
    inventory, _ = hardware.load_inventory(hardware.default_inventory_path())
    for name, count in required.items():
        item = hardware._find_part(inventory['parts'], name)
        if (not item or hardware._enrich_part(item)['status'] != 'on_hand' or
                item.get('qty', 0) < count or type(on_hand.get(name)) is not int or on_hand[name] < count):
            raise ValueError(f'Need {count} × {name}: update on-hand inventory and confirm physical count')


def handoff(attempt_id, on_hand):
    """Transfer control to the operator. This does not mark the printer ready."""
    with _transaction() as db:
        job = _read(db, attempt_id)
        if job['state'] not in ('review', 'approved'):
            raise ValueError('Not awaiting handoff')
        _available(db, job['device'])
        _check_files(job)
        _inserts(job, on_hand)
        return _save(db, dict(job, state='manual', on_hand=on_hand,
                              next_action='Operator only: verify the final Studio preview, pauses, inserts, device, '
                              'nozzles, slots, buffered grams, idle status, alerts and fresh clear bed before Send. '
                              'A re-slice requires a new review. Delivery is unverified.'))


def cancel(attempt_id):
    with _transaction() as db:
        job = _read(db, attempt_id)
        if job['state'] not in ('review', 'approved'):
            raise ValueError('Cannot cancel after handoff or dispatch')
        return _save(db, dict(job, state='cancelled'))


def reconcile(attempt_id, outcome):
    """Close an uncertain attempt by operator report, never by matching job names."""
    with _transaction() as db:
        job = _read(db, attempt_id)
        if job['state'] != 'uncertain' or outcome not in ('sent', 'not-sent'):
            raise ValueError('Expected an uncertain attempt and an operator-reported outcome')
        return _save(db, dict(job, state=outcome, operator_reported=True))


def _observe(job, adapter):
    if (getattr(adapter, 'exact_payload', False) is not True or
            not all(callable(getattr(adapter, key, None)) for key in ('observe', 'send', 'running'))):
        raise ValueError('No exact payload proof; use manual handoff')
    status = adapter.observe(job['device'])
    now = time.time()
    model = printers.printer_from_model(status.get('printer', {}).get('model'))
    if (status.get('source') != 'live' or status.get('device_id') != job['device'] or
            not model or model.key != job['printer'] or status.get('nozzle_mm') != job['nozzle_mm'] or
            status.get('state') not in ('IDLE', 'FINISH') or status.get('print_error') != 0 or
            status.get('hms_telemetry_present') is not True or status.get('hms_alerts') != [] or
            status.get('bed_clear') is not True or
            any(not 0 <= now - status.get(key, 0) <= 30 for key in ('observed_at', 'bed_at'))):
        raise ValueError('Need a fresh live, idle, alert-free target, matching nozzle and clear bed')
    slots = {s['slot']: s for s in status['ams_slots']}
    grams, nozzles, spools = {}, {}, {}
    for row in _selected(job)['slot_map']:
        slot = row['slot']
        s = slots.get(slot, {})
        if (not slot or slot in grams or s.get('hex') != row['color'] or s.get('present') is not True or
                not _stock_matches(s, row['material']) or
                not s.get('rfid_uuid') or s.get('rfid_verified') is not True or
                not math.isfinite(s.get('remain_grams') or 0)):
            raise ValueError(f'Unverified filament or slot {slot}')
        grams[slot], nozzles[slot] = row['grams'], row['extruder']
        spools[str(slot)] = hashlib.sha256(s['rfid_uuid'].encode()).hexdigest()
    runway = preflight.evaluate_runway(grams, status, filament_nozzles=nozzles, printer=job['printer'])
    if runway['verdict'] != 'PROCEED':
        raise ValueError(str(runway['blockers'] + runway['warnings']))
    return spools, runway['checks']


def approve(attempt_id, adapter, *, on_hand, confirm):
    """Local single-job operator decision. The CLI exposes no approval or send action."""
    job = load_attempt(attempt_id)
    if job['state'] != 'review':
        raise ValueError('Attempt is not awaiting review')
    _inserts(job, on_hand)
    spools, checks = _observe(job, adapter)
    job.update(on_hand=on_hand, spools=spools, runway=checks)
    accepted = confirm(deepcopy(job)) is True
    with _transaction() as db:
        _available(db, job['device'])
        if _read(db, attempt_id)['state'] != 'review':
            raise ValueError('Review already closed')
        return _save(db, dict(job, state='approved' if accepted else 'denied', reviewed_at=time.time()))


def dispatch(attempt_id, adapter):
    """Consume approval before the single attempt. No retry on a lost acknowledgement."""
    with _transaction() as db:
        job = _read(db, attempt_id)
        if job['state'] != 'approved':
            raise ValueError('No unused approval')
        device = job['device']
        _available(db, device)
    plate = _selected(job)
    try:
        _check_files(job)
        payload = Path(plate['sliced']).read_bytes()
        if hashlib.sha256(payload).hexdigest() != plate['sliced_sha256']:
            raise ValueError('Changed slice')
        _inserts(job, job['on_hand'])
        spools, checks = _observe(job, adapter)
        if spools != job['spools']:
            raise ValueError('Spool change; review again')
    except Exception:
        with _transaction() as db:
            db.execute("UPDATE attempts SET state='stale' WHERE id=? AND state='approved'", (attempt_id,))
        raise
    with _transaction() as db:
        _available(db, device)
        if _read(db, attempt_id)['state'] != 'approved':
            raise ValueError('Expired or consumed approval')
        _save(db, dict(job, state='uncertain', dispatch_runway=checks))
    mapping = {row['filament']: row['slot'] for row in plate['slot_map']}
    try:
        job_id = adapter.send(device, payload, mapping)
        if not isinstance(job_id, str) or not job_id.strip():
            return load_attempt(attempt_id)
        with _transaction() as db:
            job = _read(db, attempt_id)
            if job['state'] != 'uncertain':
                return job
            _save(db, dict(job, job_id=job_id))
        running = adapter.running(device)
    except Exception:
        return load_attempt(attempt_id)
    with _transaction() as db:
        job = _read(db, attempt_id)
        if (job['state'] == 'uncertain' and isinstance(running, dict) and
                running.get('device_id') == device and running.get('job_id') == job_id and
                running.get('state') == 'RUNNING' and running.get('print_error') == 0 and
                running.get('sliced_sha256') == plate['sliced_sha256']):
            return _save(db, dict(job, state='running'))
        return job


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    start = sub.add_parser('review')
    start.add_argument('candidate_id')
    start.add_argument('--plate', type=int, required=True)
    start.add_argument('--device', required=True)
    start.add_argument('--status-file', type=Path, help='Saved preflight JSON for estimates only')
    for cmd in ('show', 'handoff', 'cancel', 'reconcile'):
        action = sub.add_parser(cmd)
        action.add_argument('attempt_id')
        if cmd == 'handoff':
            action.add_argument('--on-hand', action='append', default=[], metavar='ID=COUNT')
        elif cmd == 'reconcile':
            action.add_argument('outcome', choices=('sent', 'not-sent'))
    args = parser.parse_args(argv)
    try:
        if args.command == 'review':
            status = json.loads(args.status_file.read_bytes()) if args.status_file else None
            result = review(args.candidate_id, args.plate, args.device, status=status)
        elif args.command == 'handoff':
            counts = dict(entry.rsplit('=', 1) for entry in args.on_hand)
            result = handoff(args.attempt_id, {k: int(v) for k, v in counts.items()})
        elif args.command == 'cancel':
            result = cancel(args.attempt_id)
        elif args.command == 'reconcile':
            result = reconcile(args.attempt_id, args.outcome)
        else:
            result = load_attempt(args.attempt_id)
    except (ValueError, OSError, TypeError, KeyError, ET.ParseError, zipfile.BadZipFile,
            sqlite3.Error, subprocess.TimeoutExpired) as exc:
        print(json.dumps({'error': str(exc)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
