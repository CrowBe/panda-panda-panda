"""A disposable project authority and a separate local editor, not live assistant accounts."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

cad = pytest.importorskip('build123d')
pytest.importorskip('manifold3d')
pytest.importorskip('mujoco')
pytest.importorskip('mcp')
pytest.importorskip('fastapi')

import bambu_import
import bambu_release
from bambu_projects import ProjectStore
from builds.service.tools import connect
from cad_lib.features import GENERATOR, build
from test_bambu_release import Device, approve, attempt, candidate, studio
from test_builds_editor import api
from test_builds_tools import finish, rpc
from test_project_service import key, publish, service


def test_cup_lifts_out_and_lid_clears_the_cup_at_sampled_angles():
    scene = build(json.loads(Path('examples/hinged.json').read_bytes()))
    tray, cup, lid, pin = [scene.bodies[k].solid for k in ('tray', 'compartment', 'lid', 'pin')]
    assert all(len(body.solids()) == 1 for body in (tray, cup, lid, pin))
    assert tray.distance_to(cup.translate((0, 0, 5))) == pytest.approx(0.5)
    assert cup.distance_to(pin) == pytest.approx(0.25)
    for angle in (0, 45, 90):
        opened = lid.rotate(cad.Axis((32, 31, 36), (-1, 0, 0)), angle)
        assert opened.distance_to(cup) == pytest.approx(0.5)
        assert opened.distance_to(pin) == pytest.approx(0.25)


def test_hinged_organizer_handoff_and_disconnected_rebuild(service, api, tmp_path):
    scene = build(json.loads(Path('examples/hinged.json').read_bytes()))
    maker = ProjectStore(tmp_path / 'maker', generators=[GENERATOR])
    first = maker.save('hinged', scene.design, assets=scene.assets(), generator=GENERATOR,
                       expected_base=None, request_id='start')['revision_id']
    change = [dict(op='set_dimension', name='pin_diameter', value=3.2)]
    app, client = service
    connect(app)
    with client('maker') as owner:
        designer, reviewer = client('designer'), client('reviewer')
        path = publish(owner, maker.export_bundle('hinged'), 'application/zip')
        project = path.split('/')[-1]
        for user, edit in [('designer', True), ('reviewer', False)]:
            assert owner.post(path + '/grants', json=dict(subject=user, edit=edit)).is_success
        initial = rpc(designer, 'read_project', dict(project=project))
        assert initial['revision_id'] == first
        base = dict(project=project, base_revision=first)
        sweep = dict(mode='sweep', joint='open_lid', target=90)
        run = finish(reviewer, rpc(reviewer, 'motion', dict(base, request_id='open', options=sweep)))
        assert run['state'] == 'completed' and run['base_revision'] == first
        assert run['result']['child'] == 'lid' and run['result']['anchor_mm'] == [32, 31, 36]
        assert run['result']['frames'][-1]['position'] == pytest.approx(90)

        save = finish(designer, rpc(designer, 'save_edits', dict(base, request_id='pin', edits=change)))
        assert save['state'] == 'completed', save
        second = save['result']['revision_id']
        reviewed = rpc(reviewer, 'read_project', dict(project=project))
        assert reviewed['revision_id'] == second != run['base_revision']
        assert reviewed['assets']['preview.json'] != initial['assets']['preview.json']
        assert rpc(owner, 'save_edits', dict(base, request_id='stale', edits=change), error=True)['status'] == 409
        check = finish(reviewer, rpc(reviewer, 'inspect_model', dict(project=project, base_revision=second,
                                                                     request_id='check')))
        assert check['state'] == 'completed' and check['base_revision'] == second
        assert any(f['instance'] == 'lid' and f['rule'] == 'overhang' for f in check['result']['findings'])
        assert owner.get(path + '/history').json() == [first, second]
        archive = owner.get(path + '/export')
        assert archive.is_success

    # Import with site packages disabled, then inspect the saved preview without rebuilding.
    bundle = tmp_path / 'hinged.zip'
    bundle.write_bytes(archive.content)
    copy = json.loads(subprocess.check_output([
        sys.executable, '-ESB', 'scripts/bambu_projects.py', '--root', tmp_path, 'import', bundle]))
    offline = ProjectStore(tmp_path)
    pid = copy['project_id']
    assert pid != project and copy['read_only'] and offline.history(pid) == [first, second]
    assert set(copy['assets']) == {'preview.json'}
    preview = json.loads(offline.asset(pid, second, 'preview.json'))
    assert preview['dimensions']['pin_diameter'] == 3.2
    assert preview['dimensions']['bore'] == pytest.approx(3.7)
    assert {p['id']: p['color'] for p in preview['instances']} == {
        'tray': '#356764', 'compartment': '#ED9951', 'lid': '#FFF0CA', 'pin': '#354660'}

    # Replay the same edit from the original revision on the local editor's matching generator.
    start = offline.fork(pid, first)
    rebuilt = api('/api/save', dict(project=start['project_id'], base_revision=first,
                                    request_id='repeat', edits=change))
    assert rebuilt['revision_id'] == second
    assert rebuilt['instances'] == preview['instances']
    draft = dict(project=start['project_id'], base_revision=second, edits=[])
    assert api('/api/checks', draft) == check['result']
    kit = api('/api/instructions', draft)
    assert [s['instance'] for s in kit['steps']] == ['tray', 'compartment', 'lid', 'pin']
    assert kit['unsupported'] and not kit['cut_list']
    assert all(part['printed'] is None for part in kit['parts'].values())
    model = tmp_path / 'hinged.3mf'
    model.write_bytes(api('/api/export?format=3mf', draft))
    expected = dict(parts=dict(tray=1, compartment=1, lid=1, pin=1), inserts=[])
    report = bambu_import.inspect_model(model, expectations=expected)
    assert report['completeness'] == 'matched'
    assert {p['color'] for p in report['palette']} == {p['color'] for p in preview['instances']}


def test_archiving_an_approved_plate_does_not_transfer_consent(attempt, candidate, tmp_path, monkeypatch):
    # Separate synthetic plate and Studio/device doubles from the release tests.
    device = Device()
    assert approve(attempt, device)['state'] == 'approved'
    original = ProjectStore(tmp_path)
    plate = original.adopt(candidate)
    detached = tmp_path / 'detached'
    monkeypatch.setenv('PPP_HOME', str(detached))
    copy = ProjectStore(detached).import_bundle(original.export_bundle(plate['project_id']))
    assert copy['revision_id'] == plate['revision_id'] and copy['read_only']
    with pytest.raises(ValueError, match='Unknown local attempt'):
        bambu_release.dispatch(attempt, device)
    assert not device.calls
