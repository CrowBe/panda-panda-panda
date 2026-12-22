"""Offline Studio and device doubles. No printer, account or real slicer involved."""

import json
import shutil
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import bambu_3mf_pack as pack
import bambu_import as intake
import bambu_prepare as prep
import bambu_release as release
import bambu_slice_gate as gate
from test_bambu_prepare import CONFIG, box
from test_layout_and_materials import _write_box_stl


@pytest.fixture
def candidate(tmp_path, monkeypatch, request):
    monkeypatch.setenv('PPP_HOME', str(tmp_path))
    op = {'name': 'magnet', 'part': 'dock', 'count': 2, 'pause_mm': 5}
    parent = box(tmp_path, inserts=[op])['candidate_id']
    material = getattr(request, 'param', CONFIG['material'])
    stock = {'loaded_slots': [{'slot': 3, 'material': material, 'hex': '#FF6600'}]}
    run = prep.preview(parent, dict(CONFIG, material=material), workshop={'spools': stock})
    child = prep.accept(parent, run['preview_id'])['candidate_id']
    (tmp_path / 'hardware_inventory.json').write_text(json.dumps({
        'parts': [{'id': 'magnet', 'status': 'on_hand', 'qty': 2}]}))
    return child


@pytest.fixture
def studio(tmp_path, monkeypatch):
    path = tmp_path / 'studio'
    path.write_text('''#!/usr/bin/env python3
import json, os, sys, zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
out = Path(sys.argv[sys.argv.index('--outputdir') + 1])
source = Path(sys.argv[-1])
Path(__file__).with_suffix('.called').touch()
with zipfile.ZipFile(source) as packed:
    config = ET.fromstring(packed.read('Metadata/model_settings.config'))
    name = config.find('object/metadata[@key="name"]').get('value')
    settings = json.loads(packed.read('Metadata/project_settings.config'))
    settings.pop('filament_cost', None)
fault = os.getenv('SLICE_FAULT')
filament_type = settings['filament_type'][0]
if fault == 'wrong-type':
    filament_type = 'PETG'
if fault == 'wrong-project-type':
    settings['filament_type'][0] = 'PETG'
if fault == 'wrong-preset':
    settings['filament_settings_id'][0] = 'Bambu PLA Silk @BBL A1M'
if fault == 'missing-preset':
    settings.pop('filament_settings_id')
if fault == 'missing' or (fault == 'missing-knob' and source.parent.name == 'plate-2'):
    name = 'other'
gc = ';VT0\\nM83\\n; start printing object, unique label id: 1\\nG1 X50 E1000\\n; Z_HEIGHT: 5\\n'
if fault == 'missing-toolpath':
    gc = gc.replace('start printing object', 'missing')
if fault != 'missing-knob':
    gc += '; M400 U1\\n' if fault in ('metadata', 'other-plate') else 'M400 U1 ; insert\\n'
with zipfile.ZipFile(out / sys.argv[sys.argv.index('--export-3mf') + 1], 'w') as archive:
    archive.writestr('Metadata/plate_1.png', source.with_name('packed_turnaround.png').read_bytes())
    archive.writestr('Metadata/plate_1.gcode', gc)
    if fault == 'preview':
        archive.writestr('Metadata/plate_1.json', '{"bbox_objects": [{"name":"other"}]}')
    if fault == 'other-plate':
        archive.writestr('Metadata/plate_2.gcode', gc + 'M400 U1\\n')
    archive.writestr('Metadata/project_settings.config', json.dumps(settings))
    archive.writestr('Metadata/custom_gcode_per_layer.xml', '<layer top_z="5" extra="M400 U1"/>')
    archive.writestr('Metadata/slice_info.config', f'<config><plate><metadata key="index" value="1"/>'
        '<metadata key="prediction" value="900"/><metadata key="weight" value="3.03"/>'
        f'<object identify_id="101" name="{name}" skipped="false"/>'
        f'<filament id="1" color="{settings["filament_colour"][0]}" type="{filament_type}" used_g="3.03"/></plate></config>')
(out / 'result.json').write_text(json.dumps({'return_code': 0, 'warning_message': 'floating' if fault == 'warn' else '',
    'sliced_plates': [{'index': 1, 'filaments': [{'id': 1, 'total_used_g': 3.03}]}]}))
''')
    path.chmod(0o755)
    monkeypatch.setenv('BAMBU_STUDIO_BIN', str(path))
    return path


@pytest.mark.parametrize('missing', ['plate-1/cad-preview-receipt.json', 'assembly_poses.json'])
def test_missing_receipt_stops_before_studio(candidate, studio, missing):
    root = Path(prep.load_preparation(candidate)['directory'])
    (root / missing).unlink()
    with pytest.raises(ValueError, match='Missing'):
        release.review(candidate, 1, 'bench')
    blocked = gate.run_slice_gate(root / 'plate-1/packed.3mf', root / 'out')
    assert blocked['verdict'] == 'BLOCKED' and blocked['slice_source'] == 'not_run'
    assert not studio.with_suffix('.called').exists()


def test_other_project_missing_knob_blocks_selected_plate(tmp_path, studio, monkeypatch):
    monkeypatch.setenv('PPP_HOME', str(tmp_path))
    mesh = _write_box_stl(tmp_path / 'knob.stl', 100, 90, 8)
    spec = tmp_path / 'model.json'
    obj = {'name': 'knob', 'parts': [{'source': mesh.name}]}
    spec.write_text(json.dumps({'objects': [obj, obj]}))
    path = tmp_path / 'dial.3mf'
    pack.pack_from_manifest(spec, path)
    parent = intake.import_model(path, expectations={'parts': {'knob': 2}, 'inserts': []})
    a, b = (i['id'] for i in parent['instances'])
    config = dict(CONFIG, poses={a: {}, b: {'translate': [101, 0, 0]}})
    run = prep.preview(parent['candidate_id'], config)
    child = prep.accept(parent['candidate_id'], run['preview_id'])['candidate_id']
    monkeypatch.setenv('SLICE_FAULT', 'missing-knob')
    with pytest.raises(ValueError, match='Plate 2.*knob'):
        release.review(child, 1, 'bench')


@pytest.mark.parametrize('fault,reason', [('missing', 'instance'), ('missing-toolpath', 'instance'),
    ('warn', 'warning'), ('metadata', 'pause'), ('other-plate', 'plate'), ('preview', 'preview')])
def test_slice_failures(candidate, studio, monkeypatch, fault, reason):
    monkeypatch.setenv('SLICE_FAULT', fault)
    with pytest.raises(ValueError, match=reason):
        release.review(candidate, 1, 'bench')


@pytest.mark.parametrize('candidate', ['pla-matte'], indirect=True)
@pytest.mark.parametrize('fault', ['wrong-type', 'wrong-project-type', 'wrong-preset', 'missing-preset'])
def test_sliced_material_mismatch(candidate, studio, monkeypatch, fault):
    monkeypatch.setenv('SLICE_FAULT', fault)
    with pytest.raises(ValueError, match='material'):
        release.review(candidate, 1, 'bench')


class Device:
    exact_payload = True

    def __init__(self):
        self.calls = []
        self.slot = dict(slot=3, state=11, present=True, hex='#FF6600', type='PLA', extruder=1,
                         rfid_verified=True, rfid_uuid='spool', remain_grams=30)
        self.live = dict(source='live', device_id='bench', printer={'model': 'A1 mini'}, nozzle_mm=0.4,
                         state='IDLE', print_error=0, hms_alerts=[], hms_telemetry_present=True,
                         observed_at=time.time(), bed_clear=True, bed_at=time.time(), ams_slots=[self.slot])

    def observe(self, device):
        return self.live

    def send(self, device, payload, mapping):
        self.calls.append((device, payload, mapping))
        return 'job-1'

    def running(self, device):
        import hashlib
        return dict(state='RUNNING', print_error=0, device_id=device, job_id='job-1',
                    sliced_sha256=hashlib.sha256(self.calls[0][1]).hexdigest())


@pytest.fixture
def attempt(candidate, studio):
    return release.review(candidate, 1, 'bench')['attempt_id']


def test_mock_success_is_not_a_studio_slice(attempt, candidate, monkeypatch):
    source = Path(release.load_attempt(attempt)['plates'][0]['sliced'])
    run_gate = gate.run_slice_gate

    def replay(packed, output, **opts):
        output.mkdir(parents=True)
        shutil.copy(source, output / source.name)
        return run_gate(packed, output, mock_result_json=source.with_name('result.json'), **opts)

    monkeypatch.setattr(gate, 'run_slice_gate', replay)
    with pytest.raises(ValueError, match='Studio slice'):
        release.review(candidate, 1, 'bench')


def test_final_manual_plate_rechecks_executable_pause(attempt, tmp_path):
    with pytest.raises(ValueError, match='manual'):
        release.approve(attempt, object(), on_hand={'magnet': 2}, confirm=lambda review: True)
    job = release.handoff(attempt, {'magnet': 2})
    sliced = Path(job['plates'][0]['sliced'])
    final = tmp_path / 'gui.gcode.3mf'
    with zipfile.ZipFile(sliced) as src, zipfile.ZipFile(final, 'w') as dest:
        for member in src.namelist():
            data = src.read(member)
            if member.endswith('.gcode'):
                data = data.replace(b'Z_HEIGHT: 5', b'Z_HEIGHT: 6')
            dest.writestr(member, data)
    with pytest.raises(ValueError, match='pause'):
        release.check_final_plate(attempt, final)
    assert release.check_final_plate(attempt, sliced)['pauses_mm'] == [5]
    assert release.load_attempt(attempt)['state'] == 'manual'


def test_manual_review_cli(candidate, studio, tmp_path, capsys):
    status = tmp_path / 'status.json'
    status.write_text(json.dumps(Device().live))
    assert release.main(['review', candidate, '--plate', '1', '--device', 'bench', '--status-file', str(status)]) == 0
    review = json.loads(capsys.readouterr().out)
    aid = review['attempt_id']
    plate, = review['plates']
    assert plate['pauses_mm'] == [5] and plate['prediction_seconds'] == 900
    assert plate['weight_g'] == 3.03 and plate['waste_and_cost']['waste_g'] == 0
    assert plate['waste_and_cost']['cost_source'] == 'unknown'
    assert plate['slot_map'][0]['remaining_g'] == 26.97
    assert release.main(['handoff', aid]) != 0
    assert release.main(['handoff', aid, '--on-hand', 'magnet=2']) == 0
    assert release.load_attempt(aid)['state'] == 'manual'
    with pytest.raises(ValueError):
        release.dispatch(aid, Device())


def test_insufficient_or_ordered_stock(attempt, tmp_path):
    printer = Device()
    for stock in [{'status': 'ordered', 'qty': 2}, {'status': 'on_hand', 'qty': 1}]:
        (tmp_path / 'hardware_inventory.json').write_text(json.dumps({'parts': [dict(stock, id='magnet')]}))
        with pytest.raises(ValueError, match='magnet'):
            release.handoff(attempt, {'magnet': 2})
        with pytest.raises(ValueError, match='magnet'):
            approve(attempt, printer)
    assert printer.calls == []


def approve(aid, device):
    return release.approve(aid, device, on_hand={'magnet': 2}, confirm=lambda review: True)


@pytest.mark.parametrize('candidate,family,variant', [('petg-hf', 'PETG', 'PETG HF'),
    ('pla-matte', 'PLA', 'PLA Matte'), ('pla-silk', 'PLA', 'PLA Silk')], indirect=['candidate'])
def test_sliced_variant_requires_separate_stock_evidence(candidate, studio, family, variant):
    device = Device()
    device.slot['type'] = family
    review = release.review(candidate, 1, 'bench', status=device.live)
    row, = review['plates'][0]['slot_map']
    assert row['material'] == pack._normalize_material_preset_key(variant)
    assert row['remaining_g'] is None
    with pytest.raises(ValueError, match='Unverified filament'):
        approve(review['attempt_id'], device)
    device.slot['sub_brand'] = variant
    device.slot['rfid_verified'] = False
    with pytest.raises(ValueError, match='Unverified filament'):
        approve(review['attempt_id'], device)
    device.slot['rfid_verified'] = True
    assert approve(review['attempt_id'], device)['state'] == 'approved'
    device.slot['sub_brand'] = family + ' Basic'
    with pytest.raises(ValueError, match='Unverified filament'):
        release.dispatch(review['attempt_id'], device)
    assert not device.calls


def test_concurrent_single_use(attempt):
    device = Device()
    with pytest.raises(ValueError):
        release.dispatch(attempt, device)
    assert device.calls == []

    def click(_):
        try:
            approve(attempt, device)
            return release.dispatch(attempt, device)['state']
        except ValueError:
            return 'rejected'

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(click, range(2))) == ['rejected', 'running']
    job = release.load_attempt(attempt)
    assert job['job_id'] == 'job-1'
    with pytest.raises(ValueError):
        release.dispatch(attempt, device)
    assert device.calls == [('bench', Path(job['plates'][0]['sliced']).read_bytes(), {1: 3})]


@pytest.mark.parametrize('case', ['unknown', 'short', 'swap', 'color', 'camera', 'nozzle', 'busy',
                                  'alert', 'expiry', 'denial', 'cancel', 'edit', 'reslice'])
def test_stops_before_send(attempt, monkeypatch, case):
    device = Device()
    if case == 'denial':
        release.approve(attempt, device, on_hand={'magnet': 2}, confirm=lambda review: False)
    else:
        approve(attempt, device)
    if case == 'unknown':
        device.slot['remain_grams'] = None
    elif case == 'short':
        device.slot['remain_grams'] = 3.2
    elif case == 'swap':
        device.slot['rfid_uuid'] = 'replacement'
    elif case == 'color':
        device.slot['hex'] = '#FFFF00'
    elif case == 'camera':
        device.live['bed_at'] -= 120
    elif case == 'nozzle':
        device.live['nozzle_mm'] = 0.6
    elif case == 'busy':
        device.live['state'] = 'RUNNING'
    elif case == 'alert':
        device.live['hms_alerts'].append({'severity': 'serious'})
    elif case == 'expiry':
        later = time.time() + 600
        device.live.update(observed_at=later, bed_at=later)
        monkeypatch.setattr(time, 'time', lambda: later)
    elif case == 'cancel':
        release.cancel(attempt)
    elif case == 'edit':
        Path(release.load_attempt(attempt)['plates'][0]['sliced']).write_bytes(b'changed')
    elif case == 'reslice':
        release.handoff(attempt, {'magnet': 2})
    with pytest.raises(ValueError):
        release.dispatch(attempt, device)
    assert not device.calls


@pytest.mark.parametrize('fault', ['lost', 'job_id', 'device_id', 'sliced_sha256'])
def test_lost_ack_and_unrelated_job(attempt, candidate, fault):
    device = Device()
    approve(attempt, device)
    actual = device.running

    def running(target):
        if fault == 'lost':
            raise TimeoutError
        status = actual(target)
        status[fault] = 'other'
        return dict(status, name='packed')

    device.running = running
    assert release.dispatch(attempt, device)['state'] == 'uncertain'
    assert release.load_attempt(attempt)['state'] == 'uncertain'
    with pytest.raises(ValueError):
        release.dispatch(attempt, device)
    with pytest.raises(ValueError, match='reconcile'):
        release.review(candidate, 1, 'bench')
    assert len(device.calls) == 1
    assert release.reconcile(attempt, 'not-sent')['state'] == 'not-sent'
