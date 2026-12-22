#!/usr/bin/env python3
"""Save, compare and exchange local Panda projects. No printer or account required.

    bambu_projects.py adopt CANDIDATE_ID
    bambu_projects.py save tray design.json --request-id create --asset tray.stl=out.stl
    bambu_projects.py save tray revised.json --base REVISION_ID --request-id edit-1
    bambu_projects.py export tray tray.zip
    bambu_projects.py import tray.zip

Save replaces the complete design and asset set. Export includes all history;
fork first for a single snapshot. Only attach files intended for disclosure:
binary assets are inert, not interpreted or scrubbed. Imports always get a new
local project ID. Neither a revision nor its digest grants access or consent.
"""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import io
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Iterable, Optional
import uuid
import zipfile

import bambu_import as intake
from bambu_import import _digest, _json
import bambu_prepare as prep


MAX_BUNDLE = 256 * 1024 * 1024
MAX_MANIFEST = 16 * 1024 * 1024
NAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}')
DIGEST = re.compile(r'[a-f0-9]{64}')
LOCAL_FIELD = re.compile(
    r'(?:^|[_-])(?:authority|approvals?|approved|permissions?|grants?|credentials?|token|secret|'
    r'password|access_code|directory|local_path|request_id|project_id)(?:$|[_-])', re.I)
LOCAL_PATH = re.compile(r'(?:^|\s)(?:/|\\|[a-z]:[/\\]|file:|(?:~|\.\.?)[/\\])', re.I)


def _portable(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str) or LOCAL_FIELD.search(key) or LOCAL_PATH.search(key):
                raise ValueError('Local fields are not portable design data')
            _portable(child)
    elif isinstance(value, list):
        for child in value:
            _portable(child)
    elif isinstance(value, str):
        if LOCAL_PATH.search(value):
            raise ValueError('Local paths are not portable design data')
    elif value is not None and type(value) not in (int, float, bool):
        raise ValueError('Expected portable JSON design data')


def _revision(design, assets, kind, generator, parent_revision_id=None, restored_from=None):
    if not isinstance(design, dict) or not isinstance(assets, dict) or kind not in ('design', 'mesh'):
        raise ValueError('Invalid project revision')
    _portable(design)
    if generator is not None and not re.fullmatch(r'[\w.-]+@[\w.+-]+', generator):
        raise ValueError('Pin the generator as name@version')
    for name, digest in assets.items():
        if not NAME.fullmatch(name) or not DIGEST.fullmatch(digest):
            raise ValueError('Expected a relative asset name and SHA-256 digest')
    if kind == 'mesh':
        candidate = dict(design['candidate'])
        if candidate['schema_version'] != 1 or candidate.pop('candidate_id') != _digest(_json(candidate)):
            raise ValueError('Unsupported candidate version or digest mismatch')
        for instance in candidate['instances']:
            for body in instance['bodies']:
                digest = body['mesh_sha256']
                if assets.get(digest + '.json') != digest:
                    raise ValueError('Missing candidate mesh')
        for plate in design['plates']:
            if assets.get(plate['asset']) != plate['packed_sha256']:
                raise ValueError('Missing prepared plate')
    record = dict(schema_version=1, parent_revision_id=parent_revision_id, restored_from=restored_from,
                  kind=kind, generator=generator, design=design, assets=assets)
    return dict(record, revision_id=_digest(_json(record)))


def _detached_revision(source):
    return _revision(source['design'], source['assets'], source['kind'], source['generator'])


def compare(before: dict, after: dict) -> list[dict]:
    """Compare two read results or a draft, including named asset hashes, not local IDs."""
    changes = []

    def visit(path, a, b):
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(a.keys() | b.keys()):
                if key in a and key in b:
                    visit(path + [key], a[key], b[key])
                elif key in a:
                    changes.append(dict(path=path + [key], before=a[key]))
                else:
                    changes.append(dict(path=path + [key], after=b[key]))
        elif _json(a) != _json(b):
            changes.append(dict(path=path, before=a, after=b))

    for key in ('kind', 'generator', 'design', 'assets'):
        visit([key], before[key], after[key])
    return changes


class Conflict(ValueError):
    """The caller retains its original asset bytes for retry against a reviewed base."""

    def __init__(self, current, draft):
        self.current_revision_id = current['revision_id'] if current else None
        self.draft = draft
        self.changes = compare(current, draft) if current else []
        super().__init__('Stale base; compare the draft with the current revision before saving')


def _blob(db, digest):
    row = db.execute('SELECT data FROM assets WHERE digest=?', (digest,)).fetchone()
    if not row or not isinstance(row[0], bytes) or _digest(row[0]) != digest:
        raise ValueError('Missing asset or digest mismatch')
    return row[0]


def _append(db, project_id, history, blobs, request_id=None):
    # Stage each unique asset once before publishing the head. Never replace
    # content shared with an older revision, even for detached imports.
    for digest in {d for r in history for d in r['assets'].values()}:
        if digest in blobs:
            if _digest(blobs[digest]) != digest:
                raise ValueError('Asset digest mismatch')
            if db.execute('INSERT OR IGNORE INTO assets VALUES (?, ?)', (digest, blobs[digest])).rowcount:
                continue
        _blob(db, digest)
    for revision in history:
        db.execute('INSERT INTO revisions(project, id, request, data) VALUES (?, ?, ?, ?)',
                   (project_id, revision['revision_id'], request_id, _json(revision)))


def _decode(revision_id, data):
    record = json.loads(data)
    if (not isinstance(record, dict) or record.pop('revision_id', None) != revision_id
            or _digest(_json(record)) != revision_id):
        raise ValueError('Revision digest mismatch')
    if record.get('schema_version') != 1:
        raise ValueError('Unsupported revision version')
    return dict(record, revision_id=revision_id)


def _lookup(db, project_id, revision_id=None):
    if revision_id is None:
        row = db.execute('SELECT id, data FROM revisions WHERE project=? ORDER BY seq DESC LIMIT 1',
                         (project_id,)).fetchone()
    else:
        row = db.execute('SELECT id, data FROM revisions WHERE project=? AND id=?',
                         (project_id, revision_id)).fetchone()
    if not row:
        raise KeyError('Unknown project or revision')
    return _decode(*row)


class ProjectStore:
    """One explicit PPP_HOME root. Safe to share across threads; no ambient service state.

    Callers authorize the project and revision before invoking these methods.
    Pass the exact installed generator pins (e.g. ['solid@1.0']) to enable edits.
    This store never loads a generator or interprets native design schemas.
    """

    def __init__(self, root: Path, *, generators: Iterable[str] = ()):
        self.root = Path(root).resolve()
        self.generators = frozenset(generators)
        self.database = self.root / 'projects' / 'projects.sqlite3'
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction(write=True) as db:
            version, = db.execute('PRAGMA user_version').fetchone()
            if version == 0:
                db.execute('CREATE TABLE assets (digest TEXT PRIMARY KEY, data BLOB NOT NULL)')
                db.execute('''CREATE TABLE revisions (
                    seq INTEGER PRIMARY KEY, project TEXT NOT NULL, id TEXT NOT NULL,
                    request TEXT, data BLOB NOT NULL, UNIQUE(project, id), UNIQUE(project, request))''')
                db.execute('CREATE INDEX history ON revisions(project, seq)')
                db.execute('PRAGMA user_version=1')
            elif version != 1:
                raise ValueError('Unsupported project database version')

    @contextmanager
    def _transaction(self, *, write=False):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db

    def _view(self, project_id, revision):
        pin = revision['generator']
        locked = revision['kind'] == 'mesh' or (pin is not None and pin not in self.generators)
        return dict(revision, project_id=project_id, read_only=locked)

    def read(self, project_id: str, revision_id: Optional[str] = None) -> dict:
        """Read a specific revision or the current head. Assets map names to SHA-256."""
        with self._transaction() as db:
            return self._view(project_id, _lookup(db, project_id, revision_id))

    def history(self, project_id: str) -> list[str]:
        """Return revision IDs from the initial save through the current head."""
        with self._transaction() as db:
            return [row[0] for row in db.execute('SELECT id FROM revisions WHERE project=? ORDER BY seq',
                                                (project_id,))]

    def asset(self, project_id: str, revision_id: str, name: str) -> bytes:
        """Read only by scoped logical name, never by filesystem path or bare digest."""
        with self._transaction() as db:
            return _blob(db, _lookup(db, project_id, revision_id)['assets'][name])

    def save(self, project_id: str, design: dict, *, expected_base: Optional[str], request_id: str,
             assets: Optional[dict[str, bytes]] = None, generator: Optional[str] = None) -> dict:
        """Create with expected_base=None or append a complete JSON + binary snapshot."""
        assets = {} if assets is None else assets
        hashes = {name: _digest(data) for name, data in assets.items()}
        revision = _revision(design, hashes, 'design', generator, expected_base)
        return self._commit(project_id, revision, request_id, {hashes[k]: v for k, v in assets.items()})

    def restore(self, project_id: str, revision_id: str, *, expected_base: str, request_id: str) -> dict:
        """Append an exact archival copy; no regeneration, even if the engine is available."""
        source = self.read(project_id, revision_id)
        revision = _revision(source['design'], source['assets'], source['kind'], source['generator'],
                             expected_base, revision_id)
        return self._commit(project_id, revision, request_id, {})

    def _commit(self, project_id, revision, request_id, blobs):
        if not NAME.fullmatch(project_id) or not isinstance(request_id, str) or not request_id.strip():
            raise ValueError('Provide a project name and a non-empty request ID')
        with self._transaction(write=True) as db:
            replay = db.execute('SELECT id FROM revisions WHERE project=? AND request=?',
                                (project_id, request_id)).fetchone()
            if replay:
                if replay[0] != revision['revision_id']:
                    raise ValueError('Reused request ID with different content')
                return self._view(project_id, _lookup(db, project_id, replay[0]))
            try:
                current = self._view(project_id, _lookup(db, project_id))
            except KeyError:
                current = None
            if (current and current['revision_id']) != revision['parent_revision_id']:
                raise Conflict(current, revision)
            view = self._view(project_id, revision)
            if revision['restored_from'] is None:
                if view['read_only'] or (current and current['read_only']):
                    raise ValueError('Archived geometry is read-only; use the pinned generator')
                if current and current['generator'] and not revision['generator']:
                    raise ValueError('Edits to generated designs must pin the generator')
            _append(db, project_id, [revision], blobs, request_id)
            return view

    def fork(self, project_id: str, revision_id: str) -> dict:
        """Detach just this revision and its assets, without earlier or later private data."""
        source = self.read(project_id, revision_id)
        return self._install([_detached_revision(source)], {})

    def _install(self, history, blobs):
        project_id = uuid.uuid4().hex
        with self._transaction(write=True) as db:
            _append(db, project_id, history, blobs)
        return self._view(project_id, history[-1])

    def adopt(self, candidate_id: str) -> dict:
        """Archive the reviewed lineage, normalized meshes, poses and exact corrected plates.

        Keep source downloads local: the candidate pins their original digest and scale.
        Do not copy machine reports, settings files, spool state or approval records.
        """
        chain = []
        while candidate_id is not None:
            candidate = intake.load_candidate(candidate_id, home=self.root)
            chain.append(candidate)
            candidate_id = candidate['parent_id']
        history, blobs = [], {}
        for candidate in reversed(chain):
            cid = candidate['candidate_id']
            design = {'candidate': candidate, 'plates': []}
            assets = {}
            for instance in candidate['instances']:
                for body in instance['bodies']:
                    digest = body['mesh_sha256']
                    name = digest + '.json'
                    assets[name] = digest
                    blobs[digest] = (intake._store(self.root) / cid / name).read_bytes()
            if 'preparation_id' in candidate:
                report = prep.load_preparation(cid, home=self.root)
                if report['parent_id'] != candidate['parent_id']:
                    raise ValueError('Preparation parent mismatch')
                directory = Path(report['directory'])
                design['assembly_poses'] = json.loads((directory / 'assembly_poses.json').read_bytes())['poses']
                for plate in report['plates']:
                    name = f"plate-{plate['plate_id']}.3mf"
                    digest = plate['packed_sha256']
                    assets[name] = digest
                    blobs[digest] = (directory / plate['packed']).read_bytes()
                    fields = ('plate_id', 'instance_ids', 'placements', 'inserts', 'pause_layers', 'packed_sha256')
                    design['plates'].append(dict(asset=name, **{k: plate[k] for k in fields}))
            parent = history[-1]['revision_id'] if history else None
            pin = 'bambu_prepare@1' if 'preparation_id' in candidate else 'bambu_import@1'
            history.append(_revision(design, assets, 'mesh', pin, parent))
        return self._install(history, blobs)

    def export_bundle(self, project_id: str, revision_id: Optional[str] = None) -> bytes:
        """Export full history or one detached revision. No local project or request IDs."""
        with self._transaction() as db:
            if revision_id is not None:
                item = _detached_revision(_lookup(db, project_id, revision_id))
                history = [item]
                digests = dict.fromkeys(item['assets'].values())
            else:
                history = []
                size = 0
                for key, data in db.execute('SELECT id, data FROM revisions WHERE project=? ORDER BY seq', (project_id,)):
                    size += len(data)
                    if size > MAX_MANIFEST:
                        raise ValueError('Project manifest exceeds size limit')
                    history.append(_decode(key, data))
                if not history:
                    raise KeyError('Unknown project')
                digests = sorted({d for r in history for d in r['assets'].values()})
            manifest = _json({'schema_version': 1, 'revisions': history})
            if len(manifest) > MAX_MANIFEST:
                raise ValueError('Manifest too large' if revision_id is not None else 'Project manifest exceeds size limit')
            too_large = 'Bundle too large' if revision_id is not None else 'Bundle exceeds size limit'
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w') as archive:
                archive.writestr('manifest.json', manifest)
                for digest in digests:
                    row = db.execute('SELECT length(data) FROM assets WHERE digest=?', (digest,)).fetchone()
                    if row and buf.tell() + row[0] > MAX_BUNDLE:
                        raise ValueError(too_large)
                    archive.writestr('assets/' + digest, _blob(db, digest))
            if buf.tell() > MAX_BUNDLE:
                raise ValueError(too_large)
            return buf.getvalue()

    def import_bundle(self, payload: bytes) -> dict:
        """Validate a stored ZIP without extracting paths. Always install detached."""
        if len(payload) > MAX_BUNDLE:
            raise ValueError('Bundle exceeds size limit')
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                infos = archive.infolist()
                if (len(infos) != len(set(archive.namelist())) or
                        any(i.compress_type != zipfile.ZIP_STORED or i.orig_filename != i.filename or
                            i.flag_bits & 1 or i.file_size != i.compress_size for i in infos) or
                        sum(i.file_size for i in infos) > MAX_BUNDLE or
                        archive.getinfo('manifest.json').file_size > MAX_MANIFEST):
                    raise ValueError('Invalid or oversized bundle members')
                manifest = json.loads(archive.read('manifest.json'))
                if (set(manifest) != {'schema_version', 'revisions'} or
                        type(manifest['schema_version']) is not int or manifest['schema_version'] != 1):
                    raise ValueError('Unsupported project manifest version or fields')
                history = manifest['revisions']
                if not isinstance(history, list) or not history:
                    raise ValueError('Missing project history')
                parent, seen, hashes = None, {}, set()
                for item in history:
                    source = item['restored_from']
                    if source is not None and source not in seen:
                        raise ValueError('Unknown restore source')
                    original = seen[source] if source is not None else item
                    expected = _revision(original['design'], original['assets'], original['kind'],
                                         original['generator'], parent, source)
                    if _json(item) != _json(expected):
                        raise ValueError('Invalid revision version, link or digest')
                    parent = item['revision_id']
                    seen[parent] = item
                    hashes.update(item['assets'].values())
                if set(archive.namelist()) != {'manifest.json'} | {'assets/' + d for d in hashes}:
                    raise ValueError('Unexpected or missing bundle asset')
                blobs = {d: archive.read('assets/' + d) for d in hashes}
        except (zipfile.BadZipFile, KeyError, TypeError, RecursionError, RuntimeError) as exc:
            raise ValueError('Invalid project bundle') from exc
        return self._install(history, blobs)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, default=os.environ.get('PPP_HOME') or Path.home() / '.panda-panda-panda',
                        help='Runtime root (default: PPP_HOME)')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('adopt').add_argument('candidate_id')
    sub.add_parser('import').add_argument('bundle', type=Path)
    for name in ('save', 'show', 'history', 'compare', 'restore', 'fork', 'export'):
        command = sub.add_parser(name)
        command.add_argument('project')
        if name == 'save':
            command.add_argument('design', type=Path)
            command.add_argument('--asset', action='append', default=[], metavar='NAME=FILE')
        if name in ('save', 'restore'):
            command.add_argument('--base', required=name == 'restore', help='Expected head; omit only to create')
            command.add_argument('--request-id', required=True)
        if name in ('restore', 'fork', 'compare'):
            command.add_argument('revision')
        if name == 'show':
            command.add_argument('revision', nargs='?')
        if name == 'compare':
            command.add_argument('other_revision')
            command.add_argument('--other-project')
        if name == 'export':
            command.add_argument('bundle', type=Path)
    args = parser.parse_args(argv)
    try:
        store = ProjectStore(args.root)
        if args.command == 'adopt':
            result = store.adopt(args.candidate_id)
        elif args.command == 'save':
            assets = {}
            for pair in args.asset:
                name, path = pair.split('=', 1)
                if name in assets:
                    raise ValueError('Duplicate asset name')
                assets[name] = Path(path).read_bytes()
            result = store.save(args.project, json.loads(args.design.read_bytes()), assets=assets,
                                expected_base=args.base, request_id=args.request_id)
        elif args.command == 'show':
            result = store.read(args.project, args.revision)
        elif args.command == 'history':
            result = store.history(args.project)
        elif args.command == 'compare':
            result = compare(store.read(args.project, args.revision),
                             store.read(args.other_project or args.project, args.other_revision))
        elif args.command == 'restore':
            result = store.restore(args.project, args.revision, expected_base=args.base, request_id=args.request_id)
        elif args.command == 'fork':
            result = store.fork(args.project, args.revision)
        elif args.command == 'export':
            payload = store.export_bundle(args.project)
            with args.bundle.open('xb') as stream:
                stream.write(payload)
            result = {'bundle_sha256': _digest(payload)}
        else:
            with args.bundle.open('rb') as stream:
                result = store.import_bundle(stream.read(MAX_BUNDLE + 1))
    except Conflict as exc:
        print(json.dumps(dict(error=str(exc), current_revision_id=exc.current_revision_id, changes=exc.changes)))
        return 1
    except (OSError, KeyError, ValueError, sqlite3.Error) as exc:
        print(json.dumps({'error': str(exc)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
