"""Disposable authority, local signing key, no identity provider or printer."""

import base64
import hashlib
import json
import sqlite3
import time

import pytest

pytest.importorskip('fastapi')
pytest.importorskip('httpx')
jwt = pytest.importorskip('jwt')
pytest.importorskip('cryptography')
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from bambu_projects import ProjectStore
from builds.service.auth import OAuth
from builds.service.projects import create_app


ISSUER = 'https://login.example/'
SCOPES = 'panda:read panda:edit panda:share panda:fork panda:export'


@pytest.fixture(scope='module')
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def service(tmp_path, key):
    oauth = OAuth(ISSUER, 'panda-api', 'browser', 'https://login.example/authorize',
                  'https://login.example/token', 'https://projects.example/callback', key.public_key())
    app = create_app(tmp_path / 'host', oauth)

    def client(subject, *, instance=app, signing_key=key, **overrides):
        claims = dict(sub=subject, iss=ISSUER, aud='panda-api', scope=SCOPES, exp=int(time.time()) + 300)
        token = jwt.encode({**claims, **overrides}, signing_key, algorithm='RS256')
        return TestClient(instance, headers={'Authorization': 'Bearer ' + token})

    return app, client


def publish(client, design, content_type='application/json'):
    data = design if isinstance(design, bytes) else json.dumps(design).encode()
    response = client.post('/projects', content=data, headers={
        'Content-Type': content_type, 'X-Reviewed-SHA256': hashlib.sha256(data).hexdigest()})
    assert response.status_code == 201, response.text
    return '/projects/' + response.json()['project_id']


def test_provider_and_disclosure_boundaries(service):
    app, client = service
    browser = TestClient(app)
    assert 'Review' in browser.get('/').text
    assert browser.get('/share.js').status_code == 200
    assert browser.get('/oauth/config').json()['client_id'] == 'browser'
    assert browser.get('/projects').status_code == 401
    for claims in [dict(exp=1), dict(iss='other'), dict(aud='browser'),
                   dict(signing_key=rsa.generate_private_key(public_exponent=65537, key_size=2048))]:
        assert client('a', **claims).get('/projects').status_code == 401
    owner = client('a')
    assert owner.post('/projects', json={'width': 10}).status_code == 400
    assert owner.post('/projects', json={}, headers={'X-Reviewed-SHA256': '0' * 64}).status_code == 400
    assert owner.get('/projects').json() == []
    project = publish(owner, {'width': 10})
    limited = client('a', scope='panda:read')
    assert limited.get(project).json()['design'] == {'width': 10}
    assert limited.post(project + '/grants', json={'subject': 'b'}).status_code == 403
    assert limited.get(project + '/export').status_code == 403


def test_pin_history_asset_job_export_and_fork(service, tmp_path):
    app, client = service
    owner, guest = client('owner'), client('guest')
    local = ProjectStore(tmp_path / 'maker')
    one = local.save('part', {'width': 1}, assets={'old.step': b'private-one'},
                     expected_base=None, request_id='one')['revision_id']
    two = local.save('part', {'width': 2}, assets={'part.step': b'public-two'},
                     expected_base=one, request_id='two')['revision_id']
    project = publish(owner, local.export_bundle('part'), 'application/zip')
    pid = project.split('/')[-1]
    pin = dict(subject='guest', revision_id=two)
    assert owner.post(project + '/grants', json={**pin, 'edit': True}).status_code == 422
    assert owner.post(project + '/grants', json=pin).is_success
    save = dict(expected_base=two, request_id='third', design={'width': 3},
                assets={'new.step': base64.b64encode(b'private-three').decode()})
    assert guest.get(project).json()['read_only']
    assert guest.post(project + '/save', json=save).status_code == 403
    three = owner.post(project + '/save', json=save).json()['revision_id']
    assert guest.get(project).json()['revision_id'] == two
    assert guest.get(project).json()['parent_revision_id'] is None
    assert guest.get(project + '/history').json() == [two]
    assert guest.get(f'{project}/revisions/{two}/assets/part.step').content == b'public-two'
    assert guest.get(project + '/export').status_code == 403
    assert guest.post(f'{project}/revisions/{two}/fork').status_code == 403
    assert owner.post(project + '/grants', json={**pin, 'fork': True, 'export': True}).is_success
    for rid, name in [(one, 'old.step'), (three, 'new.step')]:
        path = f'{project}/revisions/{rid}'
        for suffix in ['', '/assets/' + name, '/export']:
            assert guest.get(path + suffix).status_code == 404
        assert guest.post(path + '/fork').status_code == 404
    assert guest.get(f'{project}/revisions/{two}/assets/old.step').status_code == 404
    actor = app.state.oauth.verify(owner.headers['authorization'].split()[1])
    job = app.state.projects.record_job(actor, pid, one, {'result': 'private'})
    assert owner.get(f'{project}/jobs/{job}').json()['result'] == 'private'
    assert guest.get(f'{project}/jobs/{job}').status_code == 404
    other = publish(guest, {'width': 9})
    assert guest.get(f'{other}/jobs/{job}').status_code == 404
    assert owner.get(other).status_code == 404
    assert owner.get(f'{other}/revisions/{two}/assets/part.step').status_code == 404
    bundle = guest.get(project + '/export').content
    assert b'private' not in bundle and one.encode() not in bundle and three.encode() not in bundle
    copied = local.import_bundle(bundle)
    assert len(local.history(copied['project_id'])) == 1
    fork = guest.post(f'{project}/revisions/{two}/fork').json()
    assert fork['parent_revision_id'] is None and fork['design'] == copied['design'] == {'width': 2}
    assert owner.delete(project).is_success
    assert owner.get(project).status_code == 404
    assert local.asset(copied['project_id'], copied['revision_id'], 'part.step') == b'public-two'
    assert guest.get(f"/projects/{fork['project_id']}/revisions/{fork['revision_id']}/assets/part.step").content == b'public-two'


def test_job_follows_grant_not_just_subject_and_project(service):
    app, client = service
    maker, reader = client('maker'), client('reader')
    project = publish(maker, {'width': 10})
    pid = project.split('/')[-1]
    assert maker.post(project + '/grants', json={'subject': 'reader'}).is_success
    assert reader.delete(project + '/grants').status_code == 403
    assert reader.delete(project).status_code == 403
    first = reader.get(project).json()['revision_id']
    actor = app.state.oauth.verify(reader.headers['authorization'].split()[1])
    job = app.state.projects.record_job(actor, pid, first, {'result': 'private'})
    assert reader.get(f'{project}/jobs/{job}').is_success
    assert maker.get(f'{project}/jobs/{job}').status_code == 404
    second = maker.post(project + '/save', json=dict(expected_base=first, request_id='second',
                                                    design={'width': 20})).json()['revision_id']
    assert maker.post(project + '/grants', json=dict(subject='reader', revision_id=second)).is_success
    assert reader.get(f'{project}/jobs/{job}').status_code == 404
    assert maker.delete(project + '/grants').is_success
    assert reader.get('/projects').json() == []
    restore = dict(expected_base=second, request_id='restore')
    saved = maker.post(f'{project}/revisions/{first}/restore', json=restore).json()
    assert saved['restored_from'] == first and saved['parent_revision_id'] == second


def test_reconnect_conflict_revocation_and_restored_backup(service, tmp_path):
    app, client = service
    maker, editor = client('maker'), client('editor')
    project = publish(maker, {'width': 140})
    assert maker.post(project + '/grants', json=dict(subject='editor', edit=True)).is_success
    base = editor.get(project).json()['revision_id']
    draft = dict(expected_base=base, request_id='edit', design={'width': 141})
    saved = maker.post(project + '/save', json={**draft, 'design': {'width': 142}}).json()
    conflict = editor.post(project + '/save', json=draft)
    assert conflict.status_code == 409
    assert conflict.json()['draft']['design'] == draft['design']
    assert conflict.json()['changes'] == [{'path': ['design', 'width'], 'before': 142, 'after': 141}]
    draft.update(expected_base=saved['revision_id'])
    revision = editor.post(project + '/save', json=draft).json()['revision_id']
    assert editor.post(project + '/save', json=draft).json()['revision_id'] == revision
    assert maker.get(project + '/history').json() == [base, saved['revision_id'], revision]
    assert maker.delete(project + '/grants', params={'subject': 'editor'}).is_success
    assert editor.post(project + '/save', json=draft).status_code == 404
    assert editor.post(project + '/save', json={**draft, 'request_id': 'new', 'expected_base': revision}).status_code == 404
    assert editor.get(project).status_code == 404
    backup = ProjectStore(tmp_path / 'restore')
    with sqlite3.connect(ProjectStore(tmp_path / 'host').database) as src, sqlite3.connect(backup.database) as dst:
        src.backup(dst)
    restored = create_app(backup.root, app.state.oauth)
    assert client('maker', instance=restored).get(project).json()['revision_id'] == revision
    assert client('editor', instance=restored).get(project).status_code == 404
