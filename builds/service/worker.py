"""Run one fixed CAD operation per process. The parent alone touches the authority."""

import base64
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from uuid import uuid4


MAX_BYTES = 32 * 1024 * 1024


def encode(raw):
    return base64.b64encode(raw).decode('ascii')


def decode(text):
    return base64.b64decode(text, validate=True)


def compute(action, args, design, sources):
    from builds.editor import _checks
    from builds.instructions import instructions, patterns_pdf
    from cad_lib.exchange import import_reference
    from cad_lib.exporters import export_model
    from cad_lib.features import build

    if action == 'import_reference':
        ref = import_reference(decode(args['data']), args['format'], mm_per_unit=args['mm_per_unit'])
        ref.pop('solid', None)
        for instance in ref.get('instances', []):
            instance['triangles'] = len(instance.pop('faces'))
            instance.pop('vertices')
            instance.pop('tri_colors')
        return ref
    assets = {k: decode(v) for k, v in sources.items()}
    scene = build(design, assets, edits=args.get('edits'))
    if action == 'save_edits':
        return dict(design=scene.design, assets={k: encode(v) for k, v in scene.assets().items()})
    if action == 'preview_edits':
        return dict(design=scene.design, dimensions=scene.dimensions,
                    bounds_mm={name: b.mesh.bounds.tolist() for name, b in scene.bodies.items()})
    if action == 'inspect_model':
        return _checks(scene)
    if action == 'instructions':
        return instructions(scene)
    if action == 'motion':
        from builds.analysis.motion import calculate
        return calculate(scene, args['options'])
    if action == 'stress':
        from builds.analysis.stress import calculate
        estimate = calculate(scene, args['options'])
        # The mesh map is for the editor. Chat clients need the convergence report and values.
        del estimate['surface']
        return estimate
    if action == 'export_model':
        fmt = args['format']
        raw = patterns_pdf(scene, args['base_revision']) if fmt == 'patterns' else export_model(scene, fmt)
        return dict(format=fmt, data=encode(raw), sha256=hashlib.sha256(raw).hexdigest())
    raise ValueError('Unsupported operation')


def _child():
    import resource

    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root), str(root / 'scripts')]
    for key, value in [(resource.RLIMIT_AS, int(sys.argv[1])), (resource.RLIMIT_CPU, int(sys.argv[2])),
                       (resource.RLIMIT_FSIZE, MAX_BYTES), (resource.RLIMIT_CORE, 0)]:
        resource.setrlimit(key, (value, value))
    try:
        result = compute(**json.loads(Path('input').read_bytes()))
        output = json.dumps(dict(state='completed', result=result), allow_nan=False, separators=(',', ':'))
    except MemoryError:
        output = '{"state":"failed","error":"Memory limit exceeded"}'
    except Exception as exc:
        # Kernel and parser errors can include absolute paths or the entire input.
        reason = 'Check units, edits, constraints, supported geometry and format.'
        if isinstance(exc, ImportError):
            reason = 'Missing optional engine. Check the installed Builds and analysis requirements.'
        elif 'protected or derived' in str(exc):
            reason = 'A protected or derived dimension cannot be changed.'
        elif 'constraint failed' in str(exc):
            reason = 'The edit violates a design constraint.'
        output = json.dumps(dict(state='failed', error=reason))
    Path('output').write_text(output)


def isolated(payload, active, *, seconds=45, memory=4 * 1024**3):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        data = json.dumps(payload, allow_nan=False, separators=(',', ':')).encode()
        if len(data) > MAX_BYTES:
            raise ValueError('Input exceeds worker limit')
        (root / 'input').write_bytes(data)
        env = dict(HOME=directory, TMPDIR=directory, PATH=os.defpath, OPENBLAS_NUM_THREADS='1',
                   OMP_NUM_THREADS='1', MALLOC_ARENA_MAX='2')
        cmd = [sys.executable, '-I', str(Path(__file__).resolve()), str(memory), str(math.ceil(seconds))]
        deadline = time.monotonic() + seconds
        with subprocess.Popen(cmd, env=env, cwd=root, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
            try:
                while process.poll() is None:
                    if not active():
                        return dict(state='cancelled')
                    if time.monotonic() >= deadline:
                        return dict(state='timed_out')
                    time.sleep(.1)
            finally:
                if process.poll() is None:
                    process.kill()
            if process.returncode:
                return dict(state='failed', error='Worker stopped. Check engine availability and resource limits.')
            return json.loads((root / 'output').read_bytes())


if __name__ == '__main__':
    _child()
    sys.exit(0)


from fastapi import HTTPException
from .projects import Conflict, _request_key, missing, native
from bambu_projects import _json


def update(db, job, **changes):
    job = dict(job, **changes)
    db.execute('UPDATE project_jobs SET result=? WHERE id=?', (_json(job).decode(), job['job_id']))
    return job


class Jobs:
    """One service process per root. Re-submit identical inputs to retry interrupted work."""

    def __init__(self, projects, generator, *, seconds=45, memory=4 * 1024**3):
        self.projects = projects
        self.generator = generator
        self.seconds = seconds
        self.memory = memory
        with projects._store._transaction(write=True) as db:
            db.execute('''UPDATE project_jobs SET result=json_set(result,'$.state','interrupted')
                          WHERE json_extract(result,'$.state')='running' ''')
            db.execute('''CREATE TRIGGER IF NOT EXISTS stop_jobs AFTER DELETE ON members BEGIN
                UPDATE project_jobs SET result=json_set(result,'$.state','cancelled')
                WHERE project=OLD.project AND subject=OLD.subject AND
                json_extract(result,'$.state') IN ('running','awaiting_operator'); END''')

    def cancel(self, actor, project, job_id):
        with self.projects._access(actor, project, write=True) as (db, _):
            job = self.projects.job(actor, project, job_id)
            if job.get('state') in ('running', 'awaiting_operator'):
                job = update(db, job, state='cancelled')
            return job

    def submit(self, actor, action, args):
        projects = self.projects
        project, base = args['project'], args['base_revision']
        scope = {'save_edits': 'edit', 'request_preparation': 'export', 'export_model': 'export'}.get(action, 'read')
        identity = hashlib.sha256(_json([action, args, self.generator])).hexdigest()
        with projects._access(actor, project, scope, base, write=True) as (db, _):
            pending = action == 'request_preparation'
            if pending:
                from builds.bridge import workshop_grant

                grant = workshop_grant(db, project, actor.subject)
                if not grant['prepare']:
                    raise missing()
                db.execute('''UPDATE project_jobs SET result=json_set(result,'$.state','cancelled')
                    WHERE json_extract(result,'$.state')='awaiting_operator'
                    AND json_extract(result,'$.expires_at')<=?''', (time.time(),))
            previous = db.execute('''SELECT result FROM project_jobs WHERE project=? AND subject=?
                AND json_extract(result,'$.request_id')=?''', (project, actor.subject, args['request_id'])).fetchone()
            if previous:
                job = json.loads(previous[0])
                if job['input_sha256'] != identity:
                    raise HTTPException(409, 'Request ID already used with different inputs')
                if job['state'] != 'interrupted':
                    return job
            record = projects.read(actor, project, base)
            if action != 'import_reference' and (record['generator'] not in (None, self.generator)
                                                 or not native(record['design']) or record['kind'] != 'design'):
                raise HTTPException(400, 'Use a native design with its pinned generator')
            if action in ('save_edits', 'request_preparation') and projects.read(actor, project)['revision_id'] != base:
                raise HTTPException(409, 'Stale base. Read the project and reconcile the draft.')
            state, capacity = ('awaiting_operator', 64) if pending else ('running', 2)
            count = db.execute("SELECT count(*) FROM project_jobs WHERE json_extract(result,'$.state')=?",
                               (state,)).fetchone()[0]
            if count >= capacity:
                raise HTTPException(429, 'Worker capacity reached. Retry later.')
            if not previous:
                job = dict(project=project, base_revision=base, request_id=args['request_id'], action=action,
                           input_sha256=identity, required_scope=scope)
                job['job_id'] = projects.record_job(actor, project, base, job)
            if pending:
                return update(db, job, state=state, expires_at=min(grant['expires'], actor.expires_at))
            job = update(db, job, state='running', attempt=uuid4().hex)
        Thread(target=self._run, args=(actor, job, record, args), daemon=True).start()
        return job

    def _run(self, actor, job, record, args):
        projects = self.projects
        project, base = args['project'], args['base_revision']

        def active():
            return actor.expires_at > time.time() and projects.job(actor, project, job['job_id']) == job

        try:
            args = dict(args)
            sources = args.pop('sources', {})
            remaining = MAX_BYTES - sum(map(len, sources.values()))
            for name in record['assets'] if job['action'] != 'import_reference' else ():
                if name.endswith('.step'):
                    if name in sources:
                        raise ValueError('Existing source')
                    raw = projects.asset(actor, project, base, name)
                    remaining -= 4 * ((len(raw) + 2) // 3)
                    if remaining < 0:
                        raise ValueError('STEP input exceeds worker limit')
                    sources[name] = encode(raw)
            data = dict(action=job['action'], args=args, design=record['design'], sources=sources)
            output = isolated(data, active, seconds=self.seconds, memory=self.memory)
            with projects._access(actor, project, job['required_scope'], base, write=True) as (db, _):
                if not active():
                    return
                if job['action'] == 'save_edits' and output['state'] == 'completed':
                    # Commit only the child's validated graph and generated assets, in
                    # the same edit-authorized transaction as the terminal job result.
                    scene = output['result']
                    saved = projects._store.save(project, scene['design'], expected_base=base,
                                                 request_id=_request_key(actor, args['request_id']),
                                                 generator=self.generator,
                                                 assets={k: decode(v) for k, v in scene['assets'].items()})
                    output['result'] = dict(revision_id=saved['revision_id'])
                update(db, job, **output)
        except Exception as exc:
            if isinstance(exc, Conflict):
                failure = dict(state='conflict', current_revision_id=exc.current_revision_id)
            elif isinstance(exc, HTTPException):
                failure = dict(state='cancelled')
            else:
                failure = dict(state='failed', error='Check model inputs, size, sources and request ID.')
            with projects._store._transaction(write=True) as db:
                row = db.execute('SELECT result FROM project_jobs WHERE id=?', (job['job_id'],)).fetchone()
                if row and json.loads(row[0]) == job:
                    update(db, job, **failure)
