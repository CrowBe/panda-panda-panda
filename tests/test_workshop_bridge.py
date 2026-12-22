"""Disposable outbound workshop client; no device access."""

import json
from pathlib import Path
import time

import pytest

pytest.importorskip('mcp')
pytest.importorskip('fastapi')
pytest.importorskip('build123d')
pytest.importorskip('manifold3d')
from starlette.testclient import httpx as test_http
from test_builds_tools import rpc, connect
from test_project_service import key, service, publish
from builds.bridge import observe, Client
import bambu_context
import bambu_preflight
from bambu_projects import ProjectStore


def test_only_selected_fields_and_jobs(service, tmp_path, monkeypatch):
    monkeypatch.setenv('PPP_HOME', str(tmp_path))
    assert bambu_context.main(['register', '--alias', 'private', '--printer', 'a1_mini']) == 0
    reading = observe('private', ['target'])
    assert 'private' not in json.dumps(reading)
    assert reading['fields']['target']['bed_mm'] == [180] * 3
    assert 'hardware' not in reading['fields']
    monkeypatch.setattr(bambu_preflight, 'fetch_status', lambda **kw: {'printer': {'model': 'N1'}})
    reading = observe('private', ['target'], live=True)
    app, client = service
    connect(app)
    with client('operator') as owner:
        path = publish(owner, Path('examples/shelf.json').read_bytes())
        pid = path.split('/')[-1]
        base = owner.get(path).json()['revision_id']
        grant = dict(subject='designer', export=True)
        assert owner.post(path + '/grants', json=grant).is_success
        bridge = Client(owner, pid)
        session = bridge.open('designer', ['target'], 60, prepare=True)
        reader = client('designer')
        args = dict(project=pid, base_revision=base)
        bridge.refresh(session, reading)
        with pytest.raises(test_http.HTTPStatusError, match='400'):
            bridge.refresh(session, dict(reading, fields={'hardware': []}))
        facts = rpc(reader, 'workshop', {'project': pid})
        assert facts['observed_at'] == reading['observed_at'] and facts['live']
        rpc(owner, 'workshop', {'project': pid}, error=True)
        job = rpc(reader, 'request_preparation', dict(args, request_id='first'))
        ref = dict(project=pid, job_id=job['job_id'])
        assert job['state'] == 'awaiting_operator'
        assert rpc(reader, 'cancel_job', ref)['state'] == 'cancelled'
        assert not bridge.pending(session)
        with pytest.raises(test_http.HTTPStatusError, match='404'):
            bridge.collect(session, job['job_id'])
        selected = rpc(reader, 'request_preparation', dict(args, request_id='selected'))
        copy = ProjectStore(tmp_path).import_bundle(bridge.collect(session, selected['job_id']))
        assert copy['design'] == owner.get(path).json()['design']
        with pytest.raises(test_http.HTTPStatusError, match='404'):
            bridge.collect(session, selected['job_id'])
        job = rpc(reader, 'request_preparation', dict(args, request_id='second'))
        assert bridge.pending(session)[0]['job_id'] == job['job_id']
        bridge.disconnect(session)
        stale = rpc(reader, 'workshop', {'project': pid})
        assert stale['observed_at'] == reading['observed_at'] and not stale['live']
        bridge.revoke(session)
        rpc(reader, 'workshop', {'project': pid}, error=True)
        rpc(reader, 'request_preparation', dict(args, request_id='third'), error=True)
        assert rpc(reader, 'job_status', dict(ref, job_id=job['job_id']))['state'] == 'cancelled'
        assert owner.get(path + '/history').json() == [base]


def test_expired_grant_cannot_refresh_or_collect(service):
    app, client = service
    connect(app)
    with client('operator') as owner:
        blank = rpc(owner, 'new_project', {})
        pid = blank['project_id']
        bridge = Client(owner, pid)
        session = bridge.open('operator', ['hardware'], 1, prepare=True)
        reading = dict(observed_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                       live=False, fields={'hardware': []})
        bridge.refresh(session, reading)
        assert rpc(owner, 'workshop', {'project': pid})['fields'] == reading['fields']
        args = dict(project=pid, base_revision=blank['revision_id'], request_id='expire')
        job = rpc(owner, 'request_preparation', args)
        time.sleep(1.1)
        assert rpc(owner, 'workshop', {'project': pid}, error=True)['status'] == 403
        with pytest.raises(test_http.HTTPStatusError, match='404'):
            bridge.refresh(session, reading)
        with pytest.raises(test_http.HTTPStatusError, match='404'):
            bridge.collect(session, job['job_id'])
        info = rpc(owner, 'job_status', dict(project=pid, job_id=job['job_id']))
        assert info['state'] == 'cancelled'
