"""Disposable connector clients; the actual hosts and directory approvals are separate gates."""

import base64
import hashlib
import json
from pathlib import Path
import time
from urllib.parse import urlsplit

import pytest

pytest.importorskip('mcp')
pytest.importorskip('fastapi')
pytest.importorskip('build123d')
pytest.importorskip('manifold3d')
from test_project_service import service, key, publish
from test_builds_tools import finish, rpc
from test_builds_editor import api
from bambu_projects import ProjectStore
from builds.service.tools import connect


ORIGIN = 'https://projects.example'
FILES = 'io.modelcontextprotocol/files'
MODERN = '2026-07-28'
LEGACY = '2025-11-25'


def request(client, method, params=None, *, version=LEGACY, files=None, status=200, host='Gemini'):
    params = dict(params or {})
    headers = {'host': 'projects.example', 'accept': 'application/json, text/event-stream',
               'mcp-protocol-version': version, 'user-agent': host}
    if version == MODERN:
        headers['Mcp-Method'] = method
        if 'name' in params:
            headers['Mcp-Name'] = params['name']
        params['_meta'] = {'io.modelcontextprotocol/protocolVersion': version,
                           'io.modelcontextprotocol/clientInfo': dict(name=host, version='1'),
                           'io.modelcontextprotocol/clientCapabilities': {
                               'extensions': {FILES: files} if files is not None else {}}}
    response = client.post('/mcp', headers=headers, json=dict(jsonrpc='2.0', id=1, method=method, params=params))
    assert response.status_code == status, response.text[:500]
    body = response.json()
    return body['error'] if 'error' in body else body['result']


def test_discovery_and_view_registration(service):
    app, client = service
    connect(app)
    with client('maker') as owner:
        unauthenticated = owner.post('/mcp', headers={'Authorization': ''})
        assert unauthenticated.status_code == 401
        url = '/.well-known/oauth-protected-resource/mcp'
        assert f'resource_metadata="{ORIGIN}{url}"' in unauthenticated.headers['WWW-Authenticate']
        metadata = owner.get(url, headers={'Authorization': ''}).json()
        assert metadata == owner.get('/.well-known/oauth-protected-resource').json()
        assert metadata['resource'] == ORIGIN + '/mcp'
        assert metadata['authorization_servers'] == [app.state.oauth.issuer]
        assert 'panda:edit' in metadata['scopes_supported']
        hello = request(owner, 'initialize', dict(protocolVersion=LEGACY, capabilities={},
                                                  clientInfo=dict(name='Gemini', version='1')))
        assert hello['protocolVersion'] == LEGACY
        assert 'resources' in hello['capabilities']
        catalog = {t['name']: t for t in request(owner, 'tools/list')['tools']}
        assert 'inspect_attachment' not in catalog
        assert catalog['save_edits']['annotations']['destructiveHint']
        assert catalog['read_project']['annotations']['readOnlyHint']
        assert all(t['annotations']['title'] and len(t['name']) <= 64 for t in catalog.values())
        for tool in catalog.values():
            schema = tool['inputSchema']
            assert schema['type'] == 'object'
            assert not any(key in json.dumps(schema) for key in ('$ref', 'oneOf', 'anyOf', 'patternProperties'))
        meta = catalog['read_project']['_meta']
        uri = meta['ui']['resourceUri']
        assert uri == meta['openai/outputTemplate'] == request(owner, 'resources/list')['resources'][0]['uri']
        for name in ('ChatGPT', 'Claude'):
            view = request(owner, 'resources/read', dict(uri=uri), host=name)['contents'][0]
            assert view['mimeType'] == 'text/html;profile=mcp-app'
            assert len(view['text'].encode()) < 15_000_000 and 'ui/initialize' in view['text']
            digest = hashlib.sha256((ORIGIN + '/mcp').encode()).hexdigest()
            assert view['_meta']['ui']['domain'] == (ORIGIN if name == 'ChatGPT' else
                                                      digest[:32] + '.claudemcpcontent.com')
        info = request(owner, 'server/discover', version=MODERN)
        assert MODERN in info['supportedVersions']
        assert FILES not in info['capabilities'].get('extensions', {})
        project = publish(owner, dict(notes='x' * 155000)).split('/')[-1]
        large = request(owner, 'tools/call', dict(name='read_project', arguments=dict(project=project)))
        assert len(json.dumps(large)) < 150000
        assert large['structuredContent']['limitation'] and project in large['content'][0]['text']


def text_call(client, host, name, **args):
    deadline = time.monotonic() + 45
    while True:
        result = request(client, 'tools/call', dict(name=name, arguments=args), host=host)
        assert not result.get('isError'), result
        data = json.loads(result['content'][0]['text'])
        if data.get('state') != 'running':
            return data
        assert time.monotonic() < deadline, data
        time.sleep(.1)
        name = 'job_status'
        args = dict(project=data['project'], job_id=data['job_id'])


def test_shared_design_text_only_restore_and_pin(service):
    app, client = service
    connect(app)
    design = json.loads(Path('examples/organizer.json').read_text())
    with client('maker') as owner:
        blank = text_call(owner, 'ChatGPT', 'new_project')
        project = blank['project_id']
        edits = [dict(op='add_dimension', name=n, value=v) for n, v in design['dimensions'].items()]
        edits += [dict(op='add_part', name='organizer', part=design['parts']['organizer']),
                  dict(op='add_instance', name='tray', instance=design['instances']['tray'])]
        first = text_call(owner, 'ChatGPT', 'save_edits', project=project, edits=edits,
                          base_revision=blank['revision_id'], request_id='tray')['result']['revision_id']
        edits = [dict(op='add_part', name='cup', part=design['parts']['cup']),
                 dict(op='add_instance', name='compartment', instance=design['instances']['compartment']),
                 dict(op='set_dimension', name='left_width', value=42)]
        second = text_call(owner, 'Gemini', 'save_edits', project=project, edits=edits,
                           base_revision=first, request_id='cup')['result']['revision_id']
        opened = text_call(owner, 'Claude', 'read_project', project=project)
        assert opened['revision_url'] == f'{ORIGIN}/#project={project}&revision={second}'
        assert opened['design']['dimensions']['left_width'] == 42
        assert opened['design']['dimensions']['right_width'] == 40
        assert opened['design'] == owner.get('/projects/' + project).json()['design']
        check = text_call(owner, 'Claude', 'inspect_model', project=project, base_revision=second, request_id='fit')
        assert 'findings' in check['result']
        chunk = 0
        raw = bytearray()
        while True:
            result = request(owner, 'tools/call', dict(name='read_preview', arguments=dict(
                project=project, revision=second, offset=chunk)))
            raw.extend(base64.b64decode(result['_meta']['data']))
            chunk = result['structuredContent'].get('next_offset')
            if not chunk:
                break
        tray, cup = sorted(json.loads(raw)['instances'], key=lambda i: i['id'], reverse=True)
        assert tray['id'] == 'tray' and cup['id'] == 'compartment'
        assert cup['dimensions_mm'][0] == pytest.approx(42)
        assert hashlib.sha256(raw).hexdigest() == opened['assets']['preview.json']
        diff = dict(project=project, base_revision=first, revision=second)
        changes = rpc(owner, 'diff_revisions', diff)['changes']
        assert any(c['path'] == ['design', 'instances', 'compartment'] for c in changes)
        path = f'/projects/{project}/grants'
        assert owner.post(path, json=dict(subject='reader', revision_id=first)).is_success
        reader = client('reader')
        rpc(reader, 'diff_revisions', diff, error=True)
        rpc(reader, 'read_preview', dict(project=project, revision=second), error=True)
        restore = dict(project=project, base_revision=second, revision=first, request_id='undo')
        rpc(reader, 'restore_revision', restore, error=True)
        restored = rpc(owner, 'restore_revision', restore)
        assert restored['revision_id'] not in (first, second) and restored['restored_from'] == first
        assert rpc(owner, 'restore_revision', restore) == restored
        assert rpc(owner, 'restore_revision', dict(restore, request_id='stale'), error=True)['status'] == 409
        assert rpc(reader, 'read_project', dict(project=project))['revision_id'] == first


def test_reviewed_sketch_and_opening_match_text_only_clients(service, api, tmp_path):
    app, client = service
    connect(app)
    original = api('/api/project')
    bundle = ProjectStore(tmp_path).export_bundle('organizer')
    reply = dict(base_revision=original['revision_id'], request_id='reviewed', edits=[
        dict(op='set_dimension', name='left_width', value=42),
        dict(op='add_part', name='sketch', part=dict(kernel='build123d', color='#486C76', features=[
            dict(id='outline', op='extrude', height=4, profile=dict(type='polygon',
                 points=[[0, 0], [20, 0], [20, 10], [0, 10]]))])),
        dict(op='add_instance', name='panel', instance=dict(part='sketch', at=[100, 0, 0]))])
    saved = api('/api/save', dict(project='organizer', **reply))
    with client('maker') as owner:
        for host in ('Claude', 'Gemini', 'ChatGPT'):
            project = publish(owner, bundle, 'application/zip').split('/')[-1]
            job = text_call(owner, host, 'save_edits', project=project, **reply)
            record = text_call(owner, host, 'read_project', project=project)
            assert record['revision_id'] == job['result']['revision_id'] == saved['revision_id']
            assert record['design'] == saved['design']
            assert record['design']['protected'] == ['floor']
            assert set(record['design']['instances']) == {'tray', 'compartment', 'panel'}
            assert record['design']['dimensions']['right_width'] == 40


def test_negotiated_file_targets_and_recovery(service, monkeypatch):
    app, client = service
    connect(app, claude_files_url=ORIGIN + '/mcp')
    with client('maker') as owner:
        info = request(owner, 'server/discover', version=MODERN)
        assert info['capabilities']['extensions'][FILES] == {'upload': {}}
        tools = request(owner, 'tools/list', version=MODERN)
        assert tools['cacheScope'] == 'private'
        descriptor = next(t for t in tools['tools'] if t['name'] == 'inspect_attachment')
        assert 'x-mcp-file' in descriptor['inputSchema']['properties']['file']
        path = publish(owner, Path('examples/shelf.json').read_bytes())
        base = owner.get(path).json()['revision_id']
        project = path.split('/')[-1]
        model = b'<svg><polygon points="0,0 10,0 10,10"/></svg>'
        digest = base64.urlsafe_b64encode(hashlib.sha256(model).digest()).decode().rstrip('=')
        file = dict(id='shape', size=len(model), mimeType='image/svg+xml',
                    digest=dict(algorithm='sha-256', value=digest))
        args = dict(project=project, base_revision=base, request_id='check', format='svg', mm_per_unit=2, file=file)
        inspect = dict(name='inspect_attachment', arguments=args)
        for missing in [None, {'download': {}}, {'revision': 'unknown', 'upload': {}}]:
            error = request(owner, 'tools/call', inspect, version=MODERN, files=missing, status=400)
            assert error['code'] == -32021
        upload = dict(version=MODERN, files={'upload': {}})
        result = request(owner, 'tools/call', inspect, **upload)
        assert result['resultType'] == 'input_required' and 'inputRequests' not in result
        target, = result['_meta'][FILES]['uploads']
        assert target['credentials'] == 'include' and target['fileId'] == 'shape'
        assert urlsplit(target['url'])[:2] == urlsplit(ORIGIN)[:2]
        put = urlsplit(target['url']).path
        assert client('other').put(put, content=model, headers=target['headers']).status_code == 404
        assert owner.put(put, content=model.upper(), headers=target['headers']).status_code == 400
        assert owner.put(put, content=model, headers=target['headers']).is_success
        assert not owner.put(put, content=model, headers=target['headers']).is_success
        second = dict(inspect, requestState=result['requestState'])
        changed = dict(second, arguments=dict(args, mm_per_unit=1))
        assert request(owner, 'tools/call', changed, **upload)['code'] == -32602
        job = request(owner, 'tools/call', second, **upload)['structuredContent']
        assert finish(owner, job)['result']['profile']['points'][2] == [20, 20]
        export = finish(owner, rpc(owner, 'export_model', dict(project=project, base_revision=base,
                                                               request_id='export', format='3mf')))
        get_file = dict(name='download_export', arguments=dict(project=project, job_id=export['job_id']))
        for version, files in ((LEGACY, None), (MODERN, {'upload': {}})):
            fallback = request(owner, 'tools/call', get_file, version=version, files=files)
            assert FILES not in fallback.get('_meta', {})
            assert 'No file' in fallback['content'][0]['text'] and base in fallback['content'][0]['text']
        result = request(owner, 'tools/call', get_file, version=MODERN, files={'download': {}})
        target, = result['_meta'][FILES]['downloads']
        assert urlsplit(target['url'])[:2] == urlsplit(ORIGIN)[:2]
        get = urlsplit(target['url']).path
        assert target['credentials'] == 'include' and target['mimeType'] == 'model/3mf'
        assert get not in str(result['content']) and 'data' not in result['structuredContent']
        assert client('maker', scope='panda:read').get(get).status_code == 403
        assert client('other').get(get).status_code == 404
        data = owner.get(get).content
        assert data.startswith(b'PK') and len(data) == target['size']
        assert hashlib.sha256(data).hexdigest() == export['result']['sha256']
        monkeypatch.setattr('builds.service.hosts.monotonic', lambda: float('inf'))
        expired = owner.get(get)
        assert expired.status_code in (404, 410) and 'download_export' in expired.text
