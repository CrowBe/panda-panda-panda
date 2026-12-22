"""Two real MCP transports, one disposable project fixture. No provider calls."""

import asyncio
import base64
from pathlib import Path
import sys
import time

import pytest

mcp = pytest.importorskip('mcp')
pytest.importorskip('fastapi')
pytest.importorskip('build123d')
pytest.importorskip('manifold3d')
from test_project_service import service, key, publish
from test_builds_editor import api
from builds.service.projects import create_app
from builds.service.tools import connect
from bambu_projects import ProjectStore


def rpc(client, name, args, *, error=False):
    response = client.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                        'params': {'name': name, 'arguments': args}},
                           headers={'host': 'projects.example', 'accept': 'application/json, text/event-stream',
                                    'mcp-protocol-version': '2025-11-25'})
    assert response.status_code == 200, response.text
    result = response.json()['result']
    assert result.get('isError', False) == error, result
    return result['structuredContent']


def finish(client, job):
    end = time.monotonic() + 45
    while job['state'] == 'running':
        assert time.monotonic() < end
        time.sleep(.1)
        job = rpc(client, 'job_status', dict(project=job['project'], job_id=job['job_id']))
    return job


def test_same_browser_stdio_and_http_edit(service, api, tmp_path):
    app, client = service
    connect(app)
    base = api('/api/project')['revision_id']
    original = ProjectStore(tmp_path).export_bundle('organizer')
    payload = dict(base_revision=base, request_id='resize', edits=[dict(op='set_dimension', name='left_width', value=42)])
    copy = ProjectStore(tmp_path).import_bundle(original)
    browser = api('/api/save', dict(project=copy['project_id'], **payload))

    async def local():
        cmd = mcp.StdioServerParameters(command=sys.executable, args=[
            '-m', 'builds.service.tools', '--root', str(tmp_path), '--project', 'organizer'])
        async with mcp.Client(cmd) as session:
            names = {t.name for t in (await session.list_tools()).tools}
            assert 'save_edits' in names and not any(('dispatch' in n or 'approve' in n) for n in names)
            assert (await session.call_tool('read_project', dict(project=copy['project_id']))).is_error
            job = (await session.call_tool('save_edits', dict(project='organizer', **payload))).structured_content
            while job['state'] == 'running':
                await asyncio.sleep(.1)
                job = (await session.call_tool('job_status', dict(project='organizer', job_id=job['job_id']))).structured_content
            assert job['state'] == 'completed', job
            return job['result']['revision_id']

    saved = asyncio.run(local())
    assert api('/api/project')['revision_id'] == saved == browser['revision_id']
    with client('maker') as owner:
        assert owner.post('/mcp', headers={'authorization': ''}).status_code == 401
        assert owner.post('/mcp', headers={'host': 'projects.example', 'origin': 'https://other.example'},
                          json={}).status_code == 403
        path = publish(owner, original, 'application/zip')
        project = path.split('/')[-1]
        assert owner.post(path + '/save', json=dict(expected_base=base, request_id='raw', design={})).status_code == 400
        record = rpc(owner, 'read_project', dict(project=project))
        assert record['revision_id'] == base
        assert record['revision_url'] == f'https://projects.example/#project={project}&revision={base}'
        args = dict(payload, project=project)
        job = finish(owner, rpc(owner, 'save_edits', args))
        assert job['result']['revision_id'] == saved
        assert rpc(owner, 'save_edits', args) == job
        changed = dict(args, edits=[dict(payload['edits'][0], value=43)])
        assert rpc(owner, 'save_edits', changed, error=True)['status'] == 409
        rpc(owner, 'save_edits', dict(args, request_id='stale'), error=True)
        rpc(owner, 'save_edits', dict(args, path='/private'), error=True)
        blocked = dict(args, request_id='protected', base_revision=saved,
                       edits=[dict(op='set_dimension', name='floor', value=5)])
        assert 'protected' in finish(owner, rpc(owner, 'save_edits', blocked))['error']
        assert owner.get(path + '/history').json() == [base, saved]
        assert owner.get(path).json()['design']['dimensions']['left_width'] == 42


@pytest.mark.parametrize('action,example,options', [
    ('motion', 'organizer', dict(mode='sweep', joint='lift', target=55)),
    ('stress', 'beam', dict(instance='beam', fixed_face='-X', loaded_face='+X', direction='-Z',
                            force_n=0.5, modulus_mpa=2000, poisson=0.3)),
])
def test_analysis_jobs_bind_estimates_to_the_saved_revision(service, action, example, options):
    pytest.importorskip('mujoco' if action == 'motion' else 'skfem')
    app, client = service
    connect(app)
    with client('maker') as owner:
        path = publish(owner, Path(f'examples/{example}.json').read_bytes())
        base = owner.get(path).json()['revision_id']
        args = dict(project=path.split('/')[-1], base_revision=base, request_id='simulate', options=options)
        job = finish(owner, rpc(owner, action, args))
        assert job['state'] == 'completed' and job['base_revision'] == base
        if action == 'motion':
            assert job['result']['frames'][-1]['position'] == pytest.approx(55)
        else:
            assert job['result']['deflection_mm'] == pytest.approx(.8, rel=.05)
        assert owner.get(path + '/history').json() == [base]


def test_worker_results_and_acl(service):
    app, client = service
    connect(app)
    with client('maker') as owner:
        path = publish(owner, Path('examples/shelf.json').read_bytes())
        pid = path.split('/')[-1]
        base = owner.get(path).json()['revision_id']
        args = dict(project=pid, base_revision=base)
        assert owner.post(path + '/save', json=dict(expected_base=base, request_id='raw', design={})).status_code == 400
        assert owner.post(path + '/grants', json={'subject': 'reader'}).is_success
        reader = client('reader')
        rpc(reader, 'export_model', dict(args, request_id='bad', format='3mf'), error=True)
        rpc(reader, 'save_edits', dict(args, edits=[dict(op='set_dimension', name='width', value=3)],
                                       request_id='bad'), error=True)
        for action in ['inspect_model', 'instructions', 'export_model', 'import_reference', 'preview_edits']:
            opts = {}
            if action == 'export_model':
                opts = dict(format='3mf')
            if action == 'preview_edits':
                opts = dict(edits=[dict(op='set_dimension', name='length', value=320)])
            if action == 'import_reference':
                raw = b'<svg><polygon points="0,0 10,0 10,10"/></svg>'
                opts = dict(format='svg', data=base64.b64encode(raw).decode(), mm_per_unit=2)
            job = finish(owner, rpc(owner, action, dict(args, request_id=action, **opts)))
            assert job['state'] == 'completed', job
            result = job['result']
            if action == 'preview_edits':
                assert result['dimensions']['length'] == 320 and result['bounds_mm']['top'][1][0] == 160
            if action == 'instructions':
                assert result['cut_list'] and result['steps']
            if action == 'inspect_model':
                assert 'findings' in result
            if action == 'import_reference':
                assert result['profile']['points'][2] == [20, 20]
            if action == 'export_model':
                assert base64.b64decode(result['data']).startswith(b'PK')
                assert client('maker', scope='panda:read').get(path + '/jobs/' + job['job_id']).status_code == 403
            rpc(reader, 'job_status', dict(project=pid, job_id=job['job_id']), error=True)
        assert owner.get(path + '/history').json() == [base]


@pytest.mark.parametrize('limits,state', [({'seconds': .01}, 'timed_out'), ({'memory': 64 * 1024**2}, 'failed')])
def test_worker_limits_leave_head_intact(service, limits, state):
    app, client = service
    connect(app, **limits)
    with client('maker') as owner:
        blank = rpc(owner, 'new_project', {})
        pid = blank['project_id']
        args = dict(project=pid, base_revision=blank['revision_id'], request_id='first',
                    edits=[dict(op='add_dimension', name='height', value=20)])
        assert finish(owner, rpc(owner, 'save_edits', args))['state'] == state
        assert rpc(owner, 'read_project', dict(project=pid)) == blank


def test_restart_exact_retry_cancel_and_revoke(service, tmp_path):
    app, client = service
    connect(app)
    with client('maker') as owner:
        blank = rpc(owner, 'new_project', {})
        pid = blank['project_id']
        args = dict(project=pid, base_revision=blank['revision_id'], request_id='first',
                    edits=[dict(op='add_dimension', name='height', value=20)])
        job = rpc(owner, 'save_edits', args)
        ref = dict(project=pid, job_id=job['job_id'])
        restarted = connect(create_app(tmp_path / 'host', app.state.oauth))
        with client('maker', instance=restarted) as new:
            assert rpc(new, 'job_status', ref)['state'] == 'interrupted'
            rpc(new, 'save_edits', dict(args, edits=[dict(args['edits'][0], value=21)]), error=True)
            resumed = rpc(new, 'save_edits', args)
            assert resumed['job_id'] == job['job_id'] and resumed['state'] == 'running'
            assert rpc(new, 'cancel_job', ref)['state'] == 'cancelled'
            assert rpc(new, 'save_edits', args)['state'] == 'cancelled'
            path = '/projects/' + pid
            assert new.post(path + '/grants', json=dict(subject='guest', edit=True)).is_success
            guest = client('guest', instance=restarted)
            pending = rpc(guest, 'save_edits', args)
            assert new.delete(path + '/grants').is_success
            rpc(guest, 'job_status', dict(ref, job_id=pending['job_id']), error=True)
            assert new.post(path + '/grants', json=dict(subject='guest', edit=True)).is_success
            assert rpc(guest, 'save_edits', args)['state'] == 'cancelled'
            assert new.get(path + '/history').json() == [blank['revision_id']]
