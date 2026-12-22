"""Local, synthetic preparation evidence only; not a Studio or physical fit trial."""

import json
import zipfile
from functools import partial
from pathlib import Path

import pytest

import bambu_3mf_pack as pack
import bambu_cad_preview as cad
import bambu_guide as guide
import bambu_import as intake
import bambu_prepare as prep
from test_layout_and_materials import _write_box_npz, _write_box_stl


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('PPP_HOME', str(tmp_path))


CONFIG = {'printer': 'a1_mini', 'nozzle_mm': 0.4, 'color': '#FF6600', 'material': 'PLA'}


def box(tmp_path, size=(32, 20, 10), inserts=None, name='dock'):
    path = _write_box_stl(tmp_path / (name + '.stl'), *size)
    return intake.import_model(path, stl_unit='millimeter', expectations={
        'parts': {name: 1}, 'inserts': inserts or []})


def test_review_to_packed_child_and_stale_review(tmp_path, capsys):
    op = {'part': 'dock', 'name': 'magnet', 'count': 2, 'pause_mm': 5}
    parent = box(tmp_path, inserts=[op])
    cid = parent['candidate_id']
    settings = tmp_path / 'settings.json'
    settings.write_text(json.dumps(dict(CONFIG, brim_mm=3, supports=True)))
    assert prep.main(['preview', cid, str(settings)]) == 0
    proposal = json.loads(capsys.readouterr().out)
    assert proposal['verdict'] == 'REVIEW'
    assert len(list((tmp_path / 'candidates').iterdir())) == 1
    revised = box(tmp_path, (33, 20, 10), [op])
    with pytest.raises(ValueError, match='stale'):
        prep.accept(revised['candidate_id'], proposal['preview_id'])
    assert prep.main(['accept', cid, proposal['preview_id']]) == 0
    child = json.loads(capsys.readouterr().out)
    assert child['parent_id'] == cid and child['candidate_id'] != cid
    assert intake.load_scene(child['candidate_id'])['expectations'] == parent['expectations']
    assert intake.load_candidate(cid) == parent
    run = prep.load_preparation(child['candidate_id'])
    root = Path(run['directory'])
    plate, = run['plates']
    assert plate['inserts'][0]['count'] == 2
    assert plate['pause_layers'][0]['z_mm'] == 5
    assert plate['audit']['verdict'] == 'PROCEED'
    assert run['assembly']['verdict'] == 'OK'
    assert run['studio'] == run['physical_fit'] == 'pending'
    receipt = json.loads((root / plate['cad_receipt']).read_text())
    assert receipt['input_sha256'] == plate['packed_sha256'] and receipt['verdict'] == 'PASS'
    assert (root / plate['png']).read_bytes().startswith(b'\x89PNG')
    with zipfile.ZipFile(root / plate['packed']) as archive:
        config = json.loads(archive.read('Metadata/project_settings.config'))
        assert config['enable_support'] == '1' and float(config['brim_width']) == 3
        assert config['filament_colour'][0] == CONFIG['color']
    (root / plate['packed']).write_bytes(b'changed')
    with pytest.raises(ValueError, match='digest'):
        prep.load_preparation(child['candidate_id'])


def test_missing_knob_and_unsafe_material_block(tmp_path):
    first = box(tmp_path)
    missing = intake.import_model(tmp_path / 'dock.stl', stl_unit='millimeter',
                                  expectations={'parts': {'dock': 1, 'knob': 2}, 'inserts': []})
    review = prep.preview(missing['candidate_id'], CONFIG)
    assert review['verdict'] == 'BLOCKED' and not review['plates']
    assert 'knob' in review['correction_request']
    review = prep.preview(first['candidate_id'], dict(CONFIG, nozzle_mm=0.2, material='PLA-CF'))
    assert review['verdict'] == 'BLOCKED' and '0.2' in review['correction_request']


def test_unknown_assembly_instance_blocks_preview_before_packing(tmp_path):
    parent = box(tmp_path)
    unknown = parent['instances'][0]['id'] + '-piece-1'
    settings = dict(CONFIG, assembly_steps=[{'instance_id': unknown, 'do': 'Dry-fit the joint.'}])
    review = prep.preview(parent['candidate_id'], settings)
    assert review['verdict'] == 'BLOCKED' and not review['plates']
    assert f'unknown instance {unknown}' in review['correction_request']


def test_color_faces_slots_and_shelf_swap(tmp_path):
    mesh = _write_box_npz(tmp_path / 'faces.npz', 12, 16, 8, [0, 1] * 6)
    spec = tmp_path / 'model.json'
    spec.write_text(json.dumps({'objects': [{'name': 'knob', 'parts': [{'source': mesh.name}]}],
                                 'project_overrides': {'filament_colour': ['#112233', '#FFFFFF', '#CCCCCC', '#000000']}}))
    path = tmp_path / 'dial.3mf'
    pack.pack_from_manifest(spec, path)
    parent = intake.import_model(path, expectations={'parts': {'knob': 1}, 'inserts': []})
    workshop = {'spools': {'loaded_slots': [{'slot': 3, 'hex': '#112233', 'material': 'PLA Basic'}],
                           'spools': [{'location': 'shelf', 'hex': '#FFFFFF', 'material': 'PLA'}]}}
    result = prep.preview(parent['candidate_id'], CONFIG, workshop=workshop)
    assert result['verdict'] == 'REVIEW', result['correction_request']
    first, second = result['slot_map']
    assert (first['palette_index'], first['filament'], first['slot']) == (0, 1, 3)
    assert second['action'] == 'swap' and second['slot'] is None
    scene = intake.inspect_model(Path(result['directory']) / result['plates'][0]['packed'])
    assert scene['palette'] == parent['palette']


def test_repeated_rotated_copy_and_pose_checks(tmp_path, monkeypatch):
    mesh = _write_box_stl(tmp_path / 'knob.stl', 100, 90, 8)
    spec = tmp_path / 'model.json'
    obj = {'name': 'knob', 'parts': [{'source': mesh.name}]}
    spec.write_text(json.dumps({'objects': [obj, obj]}))
    path = tmp_path / 'dial.3mf'
    pack.pack_from_manifest(spec, path)
    parent = intake.import_model(path, expectations={'parts': {'knob': 2}, 'inserts': []})
    cid = parent['candidate_id']
    a, b = (i['id'] for i in parent['instances'])
    config = dict(CONFIG, changes={a: {'rotate_deg': [0, 0, 90]}})
    assert prep.preview(cid, config)['verdict'] == 'BLOCKED'
    config['poses'] = {a: {}, b: {'translate': [99, 0, 0]}}
    assert prep.preview(cid, config)['assembly']['verdict'] == 'FAIL'
    with monkeypatch.context() as limited:
        limited.setattr(cad, 'assemble_check', partial(cad.assemble_check, max_tri_pair_tests=0))
        uncertain = prep.preview(cid, config)
        assert uncertain['assembly']['verdict'] == 'INCONCLUSIVE'
        with pytest.raises(ValueError, match='blocked'):
            prep.accept(cid, uncertain['preview_id'])
    config['poses'][b]['translate'][0] = 101
    assert prep.preview(cid, dict(config, clearance_mm=2))['assembly']['verdict'] == 'FAIL'
    result = prep.preview(cid, config)
    assert result['assembly']['verdict'] == 'OK' and len(result['plates']) == 2
    assert result['assembly']['assembled_size_mm'] == [201, 90, 8]
    assert result['plates'][0]['placements'][0]['transform'][1] == pytest.approx(1)


def test_resize_reconstructs_a_measured_cavity_before_scaling(tmp_path):
    m = pytest.importorskip('manifold3d')
    from cad_lib import manifold_to_stl

    blank = m.Manifold.cube((40, 30, 10))
    cutter = m.Manifold.cube((6, 6, 4))
    cut = blank - cutter.translate((8, 8, 0))

    def saved(solid, name):
        path = manifold_to_stl(solid, tmp_path / (name + '.stl'))
        return intake.import_model(path, stl_unit='millimeter', expectations={'parts': {name: 1}, 'inserts': []})

    parent = saved(cut, 'dock')
    cid, iid = parent['candidate_id'], parent['instances'][0]['id']
    feature = {'name': 'puck', 'bounds_mm': [[8, 8, 0], [14, 14, 4]], 'measurement': 'width',
               'axis': 'x', 'cutter_id': saved(cutter, 'tool')['candidate_id'], 'anchor': [8, 8, 0]}
    change = {'scale': 1.5, 'uncut_id': cid, 'protected': [feature]}
    config = dict(CONFIG, changes={iid: change})
    width = {'applicable': True, 'provisional': False, 'value_mm': 7}
    facts = {'measurements': {'measurements': {'width': width}}}
    assert 'need 7 mm' in prep.preview(cid, config, workshop=facts)['correction_request']
    width['value_mm'] = 6
    assert 'reconstruct' in prep.preview(cid, config, workshop=facts)['correction_request']
    change['uncut_id'] = saved(blank, 'blank')['candidate_id']
    result = prep.preview(cid, config, workshop=facts)
    assert result['verdict'] == 'REVIEW', result['correction_request']
    scene = intake.load_scene(prep.accept(cid, result['preview_id'])['candidate_id'])
    body = scene['instances'][0]['bodies'][0]
    assert sorted(set(v[0] for v in body['vertices'])) == [0, 12, 18, 60]
    assert result['parts'][0]['protected'][0]['bounds_mm'] == [[12, 12, 0], [18, 18, 4]]
    with pytest.raises(ValueError, match='blocked'):
        attempted = prep.preview(scene['candidate_id'], dict(CONFIG, changes={iid: {'scale': 2}}))
        prep.accept(scene['candidate_id'], attempted['preview_id'])


def test_keyed_organizer_checks_actual_margins_protected_volume_and_brim(tmp_path):
    m = pytest.importorskip('manifold3d')
    from cad_lib import manifold_to_stl

    slab = m.Manifold.cube((420, 350, 8)).translate((-210, -175, 0))
    hole = m.Manifold.cylinder(10, 30, 30, 32).translate((0, -80, -1))
    path = manifold_to_stl(slab - hole, tmp_path / 'dock.stl')
    parent = intake.import_model(path, stl_unit='millimeter', expectations={
        'parts': {'dock': 1}, 'inserts': [{'name': 'puck', 'part': 'dock', 'count': 1}]})
    cid, iid = parent['candidate_id'], parent['instances'][0]['id']
    request = prep.preview(cid, CONFIG)
    assert request['verdict'] == 'BLOCKED' and request['parts'][0]['suggested_grid'] == [3, 2]
    assert request['parts'][0]['suggested_brim_mm'] == 5
    puck = {'name': 'puck', 'bounds_mm': [[-30, -110, 0], [30, -50, 8]]}
    change = {'grid': [3, 2], 'key_mm': 6, 'protected': [puck]}
    settings = dict(CONFIG, changes={iid: change})
    assert prep.preview(cid, settings)['verdict'] == 'BLOCKED'
    change['key_mm'] = 1
    assert prep.preview(cid, dict(settings, brim_mm=4))['verdict'] == 'BLOCKED'
    settings['assembly_steps'] = [{'instance_id': iid, 'do': 'Dry-fit the joints.'},
                                  {'instance_id': iid + '-piece-2', 'do': 'Check the puck.'}]
    result = prep.preview(cid, settings)
    assert result['verdict'] == 'REVIEW', result['correction_request']
    assert len(result['plates']) == 6 and len(result['assembly']['pair_checks']) == 15
    assert [p['plate_id'] for p in result['plates'] if p['inserts']] == [2]
    child = prep.accept(cid, result['preview_id'])
    run = prep.load_preparation(child['candidate_id'])
    for plate in run['plates']:
        steps = guide._plate_steps(run, dict(plate, pauses_mm=[], supports='0', brim_type='no_brim'))
        expected = ['Dry-fit the joints.']
        if iid + '-piece-2' in plate['instance_ids']:
            expected.append('Check the puck.')
        assert [s['do'] for s in steps if s['kind'] == 'assembly'] == expected
    scene = intake.load_scene(child['candidate_id'])
    assert len(scene['instances']) == 6 and scene['counts'] == {'dock': 1}
    assert max(i['dimensions_mm'][1] for i in scene['instances']) > 175
    assert [i['id'] for i in scene['instances'] if i['protected']] == [iid + '-piece-2']
    rim = [x for x, y, _ in scene['instances'][1]['bodies'][0]['vertices'] if abs(y + 80) < 0.001]
    assert sorted(set(rim)) == [-30, 30]
    puck['bounds_mm'] = [[-30, -30, 0], [30, 30, 8]]
    assert 'protected' in prep.preview(cid, settings)['correction_request']
    settings['changes'][iid] = {'scale': 1.2, 'protected': [puck]}
    assert 'uncut' in prep.preview(cid, settings)['correction_request']
