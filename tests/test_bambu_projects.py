"""Exercise project exchange between independent runtime roots, without a printer."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from threading import Barrier
import zipfile

import pytest

import bambu_import as intake
import bambu_prepare as prep
import bambu_projects as projects
from test_layout_and_materials import _write_box_stl


def test_two_clients_and_request_replay(tmp_path):
    store = projects.ProjectStore(tmp_path)
    base = store.save('organizer', {'width': 140}, expected_base=None, request_id='create')
    barrier = Barrier(2)

    def edit(width):
        client = projects.ProjectStore(tmp_path)
        barrier.wait()
        try:
            return client.save('organizer', {'width': width}, expected_base=base['revision_id'],
                               request_id=str(width))
        except projects.Conflict as exc:
            return exc

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(edit, [141, 142]))
    conflict, = [r for r in results if isinstance(r, projects.Conflict)]
    saved = store.read('organizer')
    assert saved in results
    assert conflict.current_revision_id == saved['revision_id']
    assert {saved['design']['width'], conflict.draft['design']['width']} == {141, 142}
    assert conflict.changes == projects.compare(saved, conflict.draft)
    assert store.save('organizer', {'width': 140}, expected_base=None, request_id='create') == base
    with pytest.raises(ValueError, match='request'):
        store.save('organizer', {}, expected_base=None, request_id='create')
    assert len(store.history('organizer')) == 2


def test_native_archive_restore_and_scoped_fork(tmp_path):
    generator = 'solid@1.2'
    original = projects.ProjectStore(tmp_path / 'maker', generators=[generator])
    design = {'dimensions': {'width': 140}, 'parts': [{'id': 'bin', 'color': '#123456', 'count': 2}],
              'joints': [{'from': 'bin', 'to': 'hinge'}], 'constraints': ['flush']}
    solid = b'\x00\xffbinary geometry'
    first = original.save('bins', design, generator=generator, assets={'bins.step': solid},
                          expected_base=None, request_id='local-request')
    second = original.save('bins', dict(design, dimensions={'width': 175}), generator=generator,
                           assets={'bins.step': b'new'}, expected_base=first['revision_id'], request_id='change')
    assert projects.compare(first, second) == [
        {'path': ['design', 'dimensions', 'width'], 'before': 140, 'after': 175},
        {'path': ['assets', 'bins.step'], 'before': hashlib.sha256(solid).hexdigest(),
         'after': hashlib.sha256(b'new').hexdigest()}]
    bundle = original.export_bundle('bins')
    assert b'local-request' not in bundle
    other = projects.ProjectStore(tmp_path / 'other', generators=['solid@2'])
    moved = other.import_bundle(bundle)
    pid = moved['project_id']
    assert pid != 'bins' and moved['read_only'] and not second['read_only']
    assert other.history(pid) == original.history('bins')
    restored = other.restore(pid, first['revision_id'], expected_base=second['revision_id'], request_id='undo')
    assert restored['read_only'] and restored['design'] == design
    assert restored['parent_revision_id'] == second['revision_id']
    assert restored['restored_from'] == first['revision_id']
    assert other.asset(pid, restored['revision_id'], 'bins.step') == solid
    with pytest.raises(ValueError, match='read-only'):
        other.save(pid, {}, expected_base=restored['revision_id'], request_id='edit')
    fork = other.fork(pid, second['revision_id'])
    assert fork['design'] == second['design'] and fork['parent_revision_id'] is None
    assert len(other.history(fork['project_id'])) == 1
    assert solid not in other.export_bundle(fork['project_id'])
    assert original.read('bins') == second
    with pytest.raises(ValueError, match='generator'):
        original.save('bins', design, expected_base=second['revision_id'], request_id='unpin')
    back = original.import_bundle(other.export_bundle(pid))
    assert back['revision_id'] == restored['revision_id'] and not back['read_only']
    assert original.history(back['project_id']) == other.history(pid)


def test_adopt_corrected_candidate_preserves_ancestry_and_plate(tmp_path, monkeypatch):
    home = tmp_path / 'runtime'
    monkeypatch.setenv('PPP_HOME', str(tmp_path / 'unused'))
    path = _write_box_stl(tmp_path / 'dock.stl', 32, 20, 10)
    parent = intake.import_model(path, stl_unit='millimeter', home=home,
                                 expectations={'parts': {'dock': 1}, 'inserts': []})
    iid = parent['instances'][0]['id']
    review = prep.preview(parent['candidate_id'], {
        'printer': 'a1_mini', 'nozzle_mm': 0.4, 'color': '#FF6600', 'material': 'PLA',
        'changes': {iid: {'rotate_deg': [0, 0, 90]}}, 'private': str(tmp_path)}, home=home)
    child = prep.accept(parent['candidate_id'], review['preview_id'], home=home)
    store = projects.ProjectStore(home)
    saved = store.adopt(child['candidate_id'])
    assert saved['kind'] == 'mesh' and saved['read_only']
    payload = store.export_bundle(saved['project_id'])
    assert str(tmp_path).encode() not in payload
    clean = projects.ProjectStore(tmp_path / 'other')
    moved = clean.import_bundle(payload)
    pid = moved['project_id']
    assert clean.history(pid) == store.history(saved['project_id'])
    assert moved['design']['candidate'] == child
    assert moved['design']['candidate']['instances'][0]['dimensions_mm'] == pytest.approx([20, 32, 10])
    assert clean.read(pid, moved['parent_revision_id'])['design']['candidate'] == parent
    assert moved['design']['assembly_poses'][0]['instance_id'] == iid
    plate, = moved['design']['plates']
    raw = clean.asset(pid, moved['revision_id'], plate['asset'])
    assert raw == (Path(review['directory']) / review['plates'][0]['packed']).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == plate['packed_sha256']
    assert not (tmp_path / 'unused').exists()


def test_interruption_rolls_back_assets_and_head(tmp_path):
    store = projects.ProjectStore(tmp_path)
    base = store.save('tray', {}, expected_base=None, request_id='create')
    with sqlite3.connect(store.database) as db:
        db.execute("""CREATE TRIGGER interrupt BEFORE INSERT ON revisions
                      BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
        with pytest.raises(sqlite3.IntegrityError, match='interrupted'):
            store.save('tray', {}, assets={'part.stl': b'new'},
                       expected_base=base['revision_id'], request_id='edit')
        assert db.execute('SELECT count(*) FROM assets').fetchone() == (0,)
    assert store.read('tray') == base


def test_bad_exchange_is_atomic_and_good_import_detached(tmp_path):
    store = projects.ProjectStore(tmp_path)
    base = store.save('box', {}, assets={'part.stl': b'original'}, expected_base=None, request_id='save')
    payload = store.export_bundle('box')
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files['manifest.json'])
    asset = 'assets/' + base['assets']['part.stl']
    for change in [{asset: b'changed'}, {'../outside': b'unsafe'},
                   {'manifest.json': json.dumps(dict(manifest, schema_version=99))},
                   {'manifest.json': json.dumps(dict(manifest, authority='remote'))}]:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as archive:
            for key, data in {**files, **change}.items():
                archive.writestr(key, data)
        with pytest.raises(ValueError):
            store.import_bundle(buf.getvalue())
    with sqlite3.connect(store.database) as db:
        assert db.execute('SELECT count(*) FROM revisions').fetchone() == (1,)
    copy = store.import_bundle(payload)
    store.save(copy['project_id'], {}, expected_base=copy['revision_id'], request_id='edit')
    assert store.read('box') == base
    with sqlite3.connect(store.database) as db:
        db.execute("UPDATE assets SET data = X'00'")
    with pytest.raises(ValueError, match='digest'):
        store.export_bundle('box')


def test_altered_design_does_not_propagate(tmp_path):
    store = projects.ProjectStore(tmp_path)
    store.save('tray', {'width': 140}, expected_base=None, request_id='create')
    with sqlite3.connect(store.database) as db:
        db.execute("UPDATE revisions SET data=replace(data, '140', '150')")
    with pytest.raises(ValueError, match='digest'):
        store.read('tray')
    with pytest.raises(ValueError, match='digest'):
        store.export_bundle('tray')


@pytest.mark.parametrize('design', [{'assembly': [{'approval': True}]}, {'grant': 'edit'},
                                    {'source': '/home/owner/part.stl'}, {'mesh': r'C:\parts\box.stl'}])
def test_design_cannot_embed_local_state(tmp_path, design):
    store = projects.ProjectStore(tmp_path)
    with pytest.raises(ValueError, match='portable'):
        store.save('box', design, expected_base=None, request_id='save')


def test_cli_exchange(tmp_path, capsys):
    design = tmp_path / 'design.json'
    design.write_text('{"width":140}')
    bundle = tmp_path / 'box.zip'

    def run(root, *args):
        assert projects.main(['--root', str(tmp_path / root), *args]) == 0
        return json.loads(capsys.readouterr().out)

    saved = run('first', 'save', 'box', str(design), '--request-id', 'create')
    run('first', 'export', 'box', str(bundle))
    moved = run('second', 'import', str(bundle))
    assert moved['revision_id'] == saved['revision_id']
    assert run('second', 'show', moved['project_id'])['design'] == {'width': 140}
