"""Drive the optional editor over HTTP and verify the persisted revision separately."""

import json
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

import bambu_cad_preview as preview
import bambu_viewer as viewer
from bambu_projects import ProjectStore
from test_layout_and_materials import _write_box_stl


def test_changed_mesh_cannot_inherit_accepted_findings(tmp_path):
    path = _write_box_stl(tmp_path / 'part.stl', 200, 30, 20)
    receipt = tmp_path / 'report.json'
    preview.inspect_cad(path, printer='a1_mini', render_png=False,
                        receipt_path=receipt, accepted={'build_volume': 1})
    assert not any(f['rule'] == 'build_volume' for f in viewer.build_viewer_state(path, receipt)['findings'])
    _write_box_stl(path, 202, 30, 20)
    assert any(f['rule'] == 'build_volume' for f in viewer.build_viewer_state(path, receipt)['findings'])


@pytest.fixture
def api(tmp_path, request):
    pytest.importorskip('build123d')
    pytest.importorskip('manifold3d')
    from builds.editor import make_server

    with make_server(tmp_path, origin=getattr(request, 'param', None)) as server:
        origin = f'http://127.0.0.1:{server.server_port}'
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def call(path, data=None, status=200, origin_header=origin):
            headers = {'Content-Type': 'application/json'}
            if origin_header:
                headers['Origin'] = origin_header
            if data is not None and not isinstance(data, bytes):
                data = json.dumps(data).encode()
            try:
                response = urlopen(Request(origin + path, data, headers))
            except HTTPError as exc:
                response = exc
            with response:
                raw = response.read()
                assert response.status == status, raw[:250]
                return json.loads(raw) if response.headers.get_content_type() == 'application/json' else raw

        try:
            yield call
        finally:
            server.shutdown()
            thread.join()


def test_edit_preview_save_conflict_and_download(api, tmp_path):
    head = api('/api/project')
    edit = dict(op='set_dimension', name='left_width', value=42)
    payload = dict(project='organizer', base_revision=head['revision_id'], edits=[edit], request_id='tab-a')
    draft = api('/api/preview', payload)
    assert draft['dimensions']['left_width'] == 42 and draft['dimensions']['right_width'] == 40
    assert api('/api/project')['dimensions']['left_width'] == 40
    assert api('/api/export?format=3mf', payload).startswith(b'PK')
    saved = api('/api/save', payload)
    assert api('/api/save', payload)['revision_id'] == saved['revision_id']
    stale = dict(payload, edits=[dict(edit, value=41)], request_id='tab-b')
    conflict = api('/api/save', stale, 409)
    assert conflict['current_revision_id'] == saved['revision_id']
    assert {'path': ['design', 'dimensions', 'left_width'], 'before': 42, 'after': 41} in conflict['changes']
    store = ProjectStore(tmp_path)
    assert store.history('organizer') == [head['revision_id'], saved['revision_id']]
    assert store.read('organizer')['design'] == draft['design']
    restored = api('/api/restore', dict(project='organizer', revision=head['revision_id'],
                                       base_revision=saved['revision_id'], request_id='restore'))
    assert restored['dimensions']['left_width'] == 40
    assert len(store.history('organizer')) == 3


def test_invalid_edits_and_foreign_writes_leave_base_intact(api):
    head = api('/api/project')
    payload = dict(project='organizer', base_revision=head['revision_id'], request_id='draft',
                   edits=[dict(op='set_dimension', name='left_width', value=42)])
    for origin in (None, 'null', 'https://foreign.example', 'http://127.0.0.1:1'):
        api('/api/save', payload, 403, origin)
    for edit, reason in [(dict(op='set_dimension', name='floor', value=4), 'protected'),
                         (dict(op='set_dimension', name='left_width', value=60), 'constraint'),
                         (dict(op='inflate'), 'inflate')]:
        assert reason in api('/api/save', dict(payload, edits=[edit]), 400)['error']
    assert api('/api/project')['revision_id'] == head['revision_id']
    assert not api('/api/project?project=new')['instances']


@pytest.mark.parametrize('api', ['https://studio.example'], indirect=True)
def test_proxy_pins_the_configured_origin_for_all_posts(api):
    outline = b'<svg><polygon points="0,0 10,0 10,10 0,10"/></svg>'
    path = '/api/reference?format=svg'
    api(path, outline, 403)
    api(path, outline, 403, 'https://other.example')
    assert 'scale' in api(path, outline, 400, 'https://studio.example')['error']
    ref = api(path + '&scale=2', outline, 200, 'https://studio.example')
    assert ref['profile']['points'][2] == [20, 20]


def test_new_draft_inspection_relocates_pins_after_a_move(api):
    payload = dict(project='organizer', base_revision=api('/api/project')['revision_id'], edits=[])
    first = api('/api/checks', payload)['findings']
    payload['edits'].append(dict(op='move_instance', name='compartment', at=[48, 0, 13]))
    second = api('/api/checks', payload)['findings']
    assert len(first) == len(second) > 0
    z = [next(f['where'][2] for f in findings if f['instance'] == 'compartment' and f['rule'] == 'overhang')
         for findings in (first, second)]
    assert z[1] - z[0] == pytest.approx(10)
