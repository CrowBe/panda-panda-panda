"""Optional hosted Panda authority. Run uvicorn builds.service.projects:from_env --factory."""

import base64
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
from threading import local
import time
from uuid import uuid4
import zipfile

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .auth import Actor, OAuth, unauthorized

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from bambu_projects import Conflict, MAX_BUNDLE, MAX_MANIFEST, ProjectStore, _json, _revision


class Grant(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    subject: str = Field(min_length=1)
    revision_id: str | None = Field(default=None, pattern='^[0-9a-f]{64}$')
    edit: bool = False
    export: bool = False
    fork: bool = False

    @model_validator(mode='after')
    def pinned_is_read_only(self):
        if self.revision_id and self.edit:
            raise ValueError('A pinned grant cannot edit the project')
        return self


class Write(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_base: str = Field(pattern='^[0-9a-f]{64}$')
    request_id: str = Field(min_length=1, max_length=128)


class Save(Write):
    design: dict
    assets: dict[str, str] | None = None


class _HostedStore(ProjectStore):
    """Join nested store operations to the same SQLite transaction as the ACL check."""

    def __init__(self, root, generators):
        self._session = local()
        super().__init__(root, generators=generators)

    @contextmanager
    def _transaction(self, *, write=False):
        if hasattr(self._session, 'db'):
            yield self._session.db
            return
        with super()._transaction(write=write) as db:
            db.row_factory = sqlite3.Row
            self._session.db = db
            try:
                yield db
            finally:
                del self._session.db


def missing():
    return HTTPException(404, 'Project resource not found')


def native(design):
    return design.get('unit') == 'mm' and {'parts', 'instances'} <= design.keys()


def _request_key(actor, request_id):
    if not request_id.strip():
        raise ValueError('Expected a nonempty request ID')
    return json.dumps([actor.subject, request_id])


class Projects:
    """Synchronous API shared by the web app and trusted tool adapters."""

    def __init__(self, root, issuer, *, generators=()):
        self.issuer = issuer
        self._store = _HostedStore(root, generators)
        with self._store._transaction(write=True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS provider (issuer TEXT PRIMARY KEY)')
            db.execute('INSERT OR IGNORE INTO provider VALUES (?)', (issuer,))
            if db.execute('SELECT count(*) FROM provider').fetchone()[0] != 1:
                raise ValueError('Project authority already bound to a different issuer')
            db.execute('''CREATE TABLE IF NOT EXISTS members (
                project TEXT, subject TEXT, owner INTEGER NOT NULL, revision_id TEXT,
                edit INTEGER NOT NULL, export INTEGER NOT NULL, fork INTEGER NOT NULL,
                PRIMARY KEY(project, subject))''')
            db.execute('''CREATE TABLE IF NOT EXISTS project_jobs (
                id TEXT PRIMARY KEY, project TEXT, revision_id TEXT, subject TEXT, result TEXT)''')

    @contextmanager
    def _access(self, actor, project, action='read', revision=None, *, write=False):
        with self._store._transaction(write=write) as db:
            actor.require(self.issuer, action)
            member = db.execute('SELECT * FROM members WHERE project=? AND subject=?',
                                (project, actor.subject)).fetchone()
            if not member or (revision is not None and member['revision_id'] not in (None, revision)):
                raise missing()
            if action != 'read' and not member['owner' if action == 'share' else action]:
                raise HTTPException(403, 'Grant does not allow this action')
            yield db, member

    def list_projects(self, actor):
        actor.require(self.issuer, 'read')
        with self._store._transaction() as db:
            return [row[0] for row in db.execute('SELECT project FROM members WHERE subject=?',
                                                 (actor.subject,))]

    @staticmethod
    def _own(db, actor, record):
        db.execute('INSERT INTO members VALUES (?, ?, 1, NULL, 1, 1, 1)',
                   (record['project_id'], actor.subject))
        return record

    def publish(self, actor, payload: bytes, content_type: str, reviewed_sha256: str):
        actor.require(self.issuer, 'share')
        if len(payload) > MAX_BUNDLE or hashlib.sha256(payload).hexdigest() != reviewed_sha256:
            raise HTTPException(400, 'Review the exact project before publishing')
        with self._store._transaction(write=True) as db:
            if content_type == 'application/zip':
                record = self._store.import_bundle(payload)
            elif content_type == 'application/json' and len(payload) <= MAX_MANIFEST:
                record = self._store.save(uuid4().hex, json.loads(payload), expected_base=None,
                                          request_id=uuid4().hex)
            else:
                raise HTTPException(400, 'Expected a Panda ZIP bundle or design JSON')
            return self._own(db, actor, record)

    def grant(self, actor, project, grant: Grant):
        with self._access(actor, project, 'share', write=True) as (db, _):
            if actor.subject == grant.subject:
                raise HTTPException(400, 'The owner cannot change their own grant')
            if grant.revision_id:
                self._store.read(project, grant.revision_id)
            # An explicit delete also invalidates outstanding work bound to the old grant.
            db.execute('DELETE FROM members WHERE project=? AND subject=?', (project, grant.subject))
            db.execute('INSERT INTO members VALUES (?, ?, 0, ?, ?, ?, ?)',
                       (project, grant.subject, grant.revision_id, grant.edit, grant.export, grant.fork))

    def grants(self, actor, project):
        with self._access(actor, project, 'share') as (db, _):
            return [dict(row) for row in db.execute('''SELECT subject, revision_id, edit, export, fork
                FROM members WHERE project=? AND owner=0''', (project,))]

    def revoke(self, actor, project, subject=None):
        with self._access(actor, project, 'share', write=True) as (db, _):
            db.execute('DELETE FROM members WHERE project=? AND owner=0 AND (? IS NULL OR subject=?)',
                       (project, subject, subject))

    def delete(self, actor, project):
        with self._access(actor, project, 'share', write=True) as (db, _):
            db.execute('DELETE FROM members WHERE project=?', (project,))
            db.execute('DELETE FROM project_jobs WHERE project=?', (project,))
            db.execute('DELETE FROM revisions WHERE project=?', (project,))
            db.execute('''DELETE FROM assets WHERE digest NOT IN
                (SELECT a.value FROM revisions r, json_each(CAST(r.data AS TEXT), '$.assets') a)''')

    def read(self, actor, project, revision=None):
        with self._access(actor, project, revision=revision) as (_, member):
            pin = member['revision_id']
            record = self._store.read(project, pin or revision)
            if pin:
                record.update(parent_revision_id=None, restored_from=None)
            permissions = {name for name in ('edit', 'export', 'fork') if member[name]}
            if member['owner']:
                permissions.add('share')
            permissions &= actor.scopes
            return dict(record, permissions=sorted(permissions), pinned=bool(pin),
                        typed_edits=bool(record['generator'] or native(record['design'])),
                        read_only=record['read_only'] or 'edit' not in permissions)

    def history(self, actor, project):
        with self._access(actor, project) as (_, member):
            return [member['revision_id']] if member['revision_id'] else self._store.history(project)

    def asset(self, actor, project, revision, name):
        with self._access(actor, project, revision=revision) as (_, member):
            revision = member['revision_id'] or revision
            return self._store.asset(project, revision, name)

    def save(self, actor, project, design, *, expected_base, request_id, assets=None):
        with self._access(actor, project, 'edit', expected_base, write=True):
            base = self._store.read(project, expected_base)
            if base['generator'] or native(base['design']) or native(design):
                raise ValueError('Native revisions require validated edits')
            if assets is None:
                assets = {name: self._store.asset(project, expected_base, name) for name in base['assets']}
            return self._store.save(project, design, expected_base=expected_base, assets=assets,
                                    request_id=_request_key(actor, request_id))

    def restore(self, actor, project, revision, *, expected_base, request_id):
        with self._access(actor, project, 'edit', revision, write=True):
            return self._store.restore(project, revision, expected_base=expected_base,
                                       request_id=_request_key(actor, request_id))

    def fork(self, actor, project, revision):
        with self._access(actor, project, 'fork', revision, write=True) as (db, member):
            return self._own(db, actor, self._store.fork(project, member['revision_id'] or revision))

    def export(self, actor, project, revision=None):
        with self._access(actor, project, 'export', revision) as (_, member):
            revision = member['revision_id'] or revision
            if revision is None:
                return self._store.export_bundle(project)
            # Detach ancestry exactly as ProjectStore.fork does, without persisting a copy.
            source = self._store.read(project, revision)
            item = _revision(source['design'], source['assets'], source['kind'], source['generator'])
            manifest = _json(dict(schema_version=1, revisions=[item]))
            if len(manifest) > MAX_MANIFEST:
                raise ValueError('Manifest too large')
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w') as archive:
                archive.writestr('manifest.json', manifest)
                for digest, name in {v: k for k, v in item['assets'].items()}.items():
                    archive.writestr('assets/' + digest, self._store.asset(project, revision, name))
            if output.tell() > MAX_BUNDLE:
                raise ValueError('Bundle too large')
            return output.getvalue()

    def record_job(self, actor, project, revision, result):
        """Trusted worker output, never a client-supplied job ID or device command."""
        with self._access(actor, project, revision=revision, write=True) as (db, member):
            revision = self._store.read(project, member['revision_id'] or revision)['revision_id']
            job = uuid4().hex
            db.execute('INSERT INTO project_jobs VALUES (?, ?, ?, ?, ?)',
                       (job, project, revision, actor.subject, json.dumps(result, allow_nan=False)))
            return job

    def job(self, actor, project, job):
        with self._access(actor, project) as (db, member):
            row = db.execute('''SELECT revision_id, result FROM project_jobs
                WHERE id=? AND project=? AND subject=?''', (job, project, actor.subject)).fetchone()
            if not row or member['revision_id'] not in (None, row['revision_id']):
                raise missing()
            result = json.loads(row['result'])
            if isinstance(result, dict) and result.get('required_scope'):
                with self._access(actor, project, result['required_scope'], row['revision_id']):
                    if result.get('state') == 'awaiting_operator' and result['expires_at'] <= time.time():
                        result['state'] = 'cancelled'
            return result


def create_app(root, oauth: OAuth):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, max_body_size=MAX_BUNDLE)
    app.state.oauth = oauth
    projects = app.state.projects = Projects(root, oauth.issuer)

    def authenticate(credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer(auto_error=False))):
        if not credentials:
            raise unauthorized()
        return oauth.verify(credentials.credentials)

    user = Depends(authenticate)

    @app.middleware('http')
    async def private(request: Request, call_next):
        response = await call_next(request)
        response.headers.update({'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
                                 'X-Content-Type-Options': 'nosniff', 'Content-Security-Policy':
                                 "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                                 "style-src 'unsafe-inline'; object-src 'none'; connect-src 'self' " + oauth.token_url})
        return response

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return JSONResponse(dict(current_revision_id=exc.current_revision_id, draft=exc.draft,
                                 changes=exc.changes), status_code=409)

    @app.exception_handler(KeyError)
    async def not_found(request, exc):
        return JSONResponse({'detail': missing().detail}, status_code=404)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({'detail': 'Invalid or read-only project data'}, status_code=400)

    @app.get('/')
    @app.get('/callback')
    def page():
        return HTMLResponse(PAGE)

    @app.get('/share.js')
    def script():
        return FileResponse(ROOT / 'builds/web/share.js', media_type='text/javascript')

    @app.get('/oauth/config')
    def config():
        return oauth.browser_config()

    @app.get('/me')
    def me(actor: Actor = user):
        actor.require(oauth.issuer, 'read')
        return dict(subject=actor.subject, scopes=sorted(actor.scopes))

    @app.get('/projects')
    def index(actor: Actor = user):
        return projects.list_projects(actor)

    @app.post('/projects', status_code=201)
    async def publish(request: Request, actor: Actor = user):
        actor.require(oauth.issuer, 'share')
        return await run_in_threadpool(projects.publish, actor, await request.body(),
                                       request.headers.get('content-type', '').split(';')[0],
                                       request.headers.get('x-reviewed-sha256'))

    @app.get('/projects/{project}')
    @app.get('/projects/{project}/revisions/{revision}')
    def read(project: str, revision: str | None = None, actor: Actor = user):
        return projects.read(actor, project, revision)

    @app.get('/projects/{project}/history')
    def history(project: str, actor: Actor = user):
        return projects.history(actor, project)

    @app.get('/projects/{project}/revisions/{revision}/assets/{name}')
    def asset(project: str, revision: str, name: str, actor: Actor = user):
        return Response(projects.asset(actor, project, revision, name), media_type='application/octet-stream',
                        headers={'Content-Disposition': 'attachment'})

    @app.get('/projects/{project}/jobs/{job}')
    def job(project: str, job: str, actor: Actor = user):
        return projects.job(actor, project, job)

    @app.post('/projects/{project}/save')
    def save(project: str, data: Save, actor: Actor = user):
        assets = None if data.assets is None else {
            name: base64.b64decode(value, validate=True) for name, value in data.assets.items()}
        return projects.save(actor, project, data.design, expected_base=data.expected_base,
                             request_id=data.request_id, assets=assets)

    @app.post('/projects/{project}/revisions/{revision}/restore')
    def restore(project: str, revision: str, data: Write, actor: Actor = user):
        return projects.restore(actor, project, revision, **data.model_dump())

    @app.post('/projects/{project}/revisions/{revision}/fork', status_code=201)
    def fork(project: str, revision: str, actor: Actor = user):
        return projects.fork(actor, project, revision)

    @app.get('/projects/{project}/export')
    @app.get('/projects/{project}/revisions/{revision}/export')
    def export(project: str, revision: str | None = None, actor: Actor = user):
        return Response(projects.export(actor, project, revision), media_type='application/zip',
                        headers={'Content-Disposition': 'attachment; filename="panda.zip"'})

    @app.get('/projects/{project}/grants')
    def grants(project: str, actor: Actor = user):
        return projects.grants(actor, project)

    @app.post('/projects/{project}/grants')
    def grant(project: str, data: Grant, actor: Actor = user):
        projects.grant(actor, project, data)

    @app.delete('/projects/{project}/grants')
    def revoke(project: str, subject: str | None = None, actor: Actor = user):
        projects.revoke(actor, project, subject)

    @app.delete('/projects/{project}')
    def delete(project: str, actor: Actor = user):
        projects.delete(actor, project)

    return app


def from_env():
    return create_app(Path(os.environ['PANDA_PROJECT_ROOT']), OAuth.from_env())


PAGE = '''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Panda • Shared projects</title>
<style>
body{font:1rem/1.55 system-ui;color:#173334;background:#f5f8f6;margin:2rem auto;padding:0 1rem;
max-width:54rem;overflow-wrap:anywhere}section,details{background:white;border:1px solid #bccfc7;
border-radius:.7rem;padding:1rem;margin:1rem 0}summary{cursor:pointer;font-weight:bold}
button,input,select,textarea{box-sizing:border-box;max-width:100%;font-size:1rem;padding:.6rem;
margin:.25rem 0;border:1px solid #708786;border-radius:.35rem}button{background:#125850;color:white;
cursor:pointer}button:disabled{background:#647272;cursor:default}textarea{display:block;width:100%}
pre{white-space:pre-wrap;max-height:26rem;overflow:auto}label{display:inline-block;max-width:100%}
#status{color:#853609;font-weight:bold}h1,h2{line-height:1.2;margin-top:0}
</style>
<h1>Panda / Shared projects</h1>
<button id="login">Sign in</button> <button id="logout" hidden>Sign out</button> <span id="identity"></span>
<p id="status" role="status">Sign in to open a project or publish a reviewed file.</p>
<main hidden id="workspace">
<label>Project <select id="projects"></select></label> <button id="refresh">Refresh</button>
<details id="publishPanel"><summary>Publish a project</summary>
<p>Review a design JSON file or Panda ZIP locally. Publishing sends the entire file, including all
history and binary assets, to this host. The project stays private until you grant access.</p>
<input id="file" type="file" accept=".json,.zip" aria-label="Project file">
<pre id="review"></pre><button id="publish" disabled>Publish reviewed file</button></details>
<section id="document" hidden><h2 id="mode"></h2>
<label>Revision <select id="history"></select></label> <button id="head">Follow latest</button>
<p id="assets"></p><label for="design">Design JSON</label>
<textarea id="design" rows="12" spellcheck="false"></textarea>
<button id="save">Save revision</button> <button id="discard">Discard draft</button>
<button id="fork">Fork revision</button> <button id="export">Export revision</button>
<pre id="changes"></pre><button id="rebase" hidden>Use reviewed head as base, keep draft</button>
<details id="sharing"><summary>Manage access</summary>
<p>Anyone who can view can see the design and its assets. Revocation cannot recall copies.</p>
<label>Recipient subject <input id="subject" autocomplete="off"></label>
<label><input type="checkbox" id="follow"> All history and future revisions</label>
<label><input type="checkbox" id="edit" disabled> Edit</label>
<label><input type="checkbox" id="allowExport"> Export</label>
<label><input type="checkbox" id="allowFork"> Fork</label>
<button id="grant">Review grant</button><div id="grants"></div>
<button id="revoke">Revoke all grants</button>
</details></section></main><script type="module" src="/share.js"></script></html>'''
