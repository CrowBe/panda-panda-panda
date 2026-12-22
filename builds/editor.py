"""Local native project editor. Run with Python 3.12 and requirements-builds.txt.

    python builds/editor.py --port 8765

The root page opens the organizer. /?project=shelf opens a hand-build example.
Other new project names start from a blank draft.
"""

from __future__ import annotations

import argparse
import base64
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import parse_qsl, urlsplit

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'builds/web'
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT)]

from bambu_cad_preview import inspect_cad
from bambu_hardware import cmd_inventory
from bambu_projects import Conflict, NAME, ProjectStore
from bambu_viewer import WEBGL_PROGRAM
from builds.instructions import instructions, patterns_pdf
from cad_lib.exchange import import_reference
from cad_lib.exporters import export_model
from cad_lib.features import GENERATOR, build


BLANK = dict(schema_version=1, unit='mm', parts={}, instances={}, dimensions={})
STATIC = {'index.html': 'text/html', 'editor.css': 'text/css',
          'assembly.js': 'text/javascript', 'motion.js': 'text/javascript', 'stress.js': 'text/javascript',
          'editor.js': 'text/javascript', 'renderer.js': 'text/javascript'}


def _assets(store, record):
    return {name: store.asset(record['project_id'], record['revision_id'], name)
            for name in record['assets'] if name.endswith('.step')}


def _snapshot(store, project, revision=None):
    history = store.history(project)
    if not history and revision is None:
        return dict(project=project, revision_id=None, history=[], read_only=False,
                    design=BLANK, **build(BLANK).preview())
    record = store.read(project, revision or history[-1])
    if 'preview.json' in record['assets']:
        preview = json.loads(store.asset(project, record['revision_id'], 'preview.json'))
    elif record['read_only']:
        raise ValueError('No native preview. Open the original mesh in bambu_viewer.py.')
    else:
        preview = build(record['design'], _assets(store, record)).preview()
    return dict(project=project, history=history, revision_id=record['revision_id'],
                design=record['design'], read_only=record['read_only'], **preview)


def _draft(store, project, data):
    base = data['base_revision']
    record = store.read(project, base) if base is not None else None
    if record and record['read_only']:
        raise ValueError('This revision is read-only')
    assets = _assets(store, record) if record else {}
    for name, encoded in data.get('sources', {}).items():
        if not NAME.fullmatch(name) or not name.endswith('.step') or name in assets:
            raise ValueError('Expected a new STEP asset name')
        assets[name] = base64.b64decode(encoded, validate=True)
    return build(record['design'] if record else BLANK, assets, edits=data['edits'])


def _checks(scene):
    # Check each part on the bed, not floating in assembly space. Convert pins back.
    findings = []
    if not scene.bodies:
        return dict(findings=[])
    with TemporaryDirectory() as tmp:
        for name, body in scene.bodies.items():
            path = Path(tmp) / 'part.stl'
            z = float(body.mesh.bounds[0][2])
            body.mesh.copy().apply_translation([0, 0, -z]).export(path)
            receipt = inspect_cad(path, render_png=False)
            for item in receipt['findings']:
                if 'where' in item:
                    item['where'][2] += z
                findings.append(dict(item, instance=name))
    return dict(findings=findings, printer=receipt['printer'], nozzle_mm=receipt['nozzle_mm'],
                material=receipt['material'])


def make_server(root: Path, port=0, *, origin=None):
    if origin is not None:
        proxy = urlsplit(origin)
        if not proxy.hostname or proxy.username or origin != 'https://' + proxy.netloc:
            raise ValueError('Expected an HTTPS origin without a path')
    store = ProjectStore(root, generators=[GENERATOR])
    for project in ('organizer', 'hinged', 'shelf', 'beam'):
        path = ROOT / 'examples' / f'{project}.json'
        if path.is_file() and not store.history(project):
            example = build(json.loads(path.read_bytes()))
            store.save(project, example.design, assets=example.assets(), generator=GENERATOR,
                       expected_base=None, request_id='example')
    kernel = Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, result, status=200, mime='application/json'):
            raw = result if isinstance(result, bytes) else json.dumps(result, allow_nan=False, separators=(',', ':')).encode()
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Referrer-Policy', 'same-origin')
            if len(raw) > 4096 and 'gzip' in self.headers.get('Accept-Encoding', ''):
                raw = gzip.compress(raw, compresslevel=2)
                self.send_header('Content-Encoding', 'gzip')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def dispatch(self):
            host = self.headers.get('Host')
            local = {f'{h}:{self.server.server_port}' for h in ('localhost', '127.0.0.1')}
            expected = f'http://{host}' if host in local else None
            # A trusted proxy can preserve Host or rewrite it to the loopback listener.
            if origin and (host in local or host == proxy.netloc):
                expected = origin
            if not expected or (self.command == 'POST' and self.headers.get('Origin') != expected):
                return self.send({'error': 'Expected same-origin request'}, 403)
            url = urlsplit(self.path)
            args = dict(parse_qsl(url.query))
            path = url.path
            try:
                if self.command == 'GET':
                    file = 'index.html' if path == '/' else path[1:]
                    if file in STATIC:
                        source = (WEB / file).read_bytes()
                        if file == 'renderer.js':
                            source = WEBGL_PROGRAM.encode() + source
                        return self.send(source, mime=STATIC[file])
                    if path == '/api/project':
                        project = args.get('project', 'organizer')
                        if not NAME.fullmatch(project):
                            raise ValueError('Invalid project name')
                        with kernel:
                            result = _snapshot(store, project, args.get('revision'))
                        return self.send(result)
                elif path.startswith('/api/'):
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= 32 * 1024 * 1024:
                        return self.send({'error': 'Expected up to 32 MiB'}, 413)
                    body = self.rfile.read(size)
                    with kernel:
                        if path == '/api/reference':
                            scale = float(args['scale']) if 'scale' in args else None
                            result = import_reference(body, args['format'], mm_per_unit=scale)
                            result.pop('solid', None)  # Insert from the original STEP bytes.
                        else:
                            result = self.action(path, args, json.loads(body))
                    if isinstance(result, bytes):
                        return self.send(result, mime='application/octet-stream')
                    return self.send(result)
                self.send({'error': 'Not found'}, 404)
            except Conflict as exc:
                self.send(dict(error=str(exc), changes=exc.changes, current_revision_id=exc.current_revision_id), 409)
            except (KeyError, ValueError, TypeError, AttributeError, RecursionError) as exc:
                self.send({'error': str(exc)[:1500]}, 400)

        def action(self, path, args, data):
            project = data['project']
            if not NAME.fullmatch(project):
                raise ValueError('Invalid project name')
            if path == '/api/restore':
                saved = store.restore(project, data['revision'], expected_base=data['base_revision'],
                                      request_id=data['request_id'])
            else:
                scene = _draft(store, project, data)
                if path == '/api/preview':
                    return dict(design=scene.design, **scene.preview())
                if path == '/api/motion':
                    from builds.analysis.motion import calculate
                    return calculate(scene, data['options'])
                if path == '/api/stress':
                    try:
                        from builds.analysis.stress import calculate
                    except ImportError as exc:
                        raise ValueError('Stress unavailable. Install requirements-analysis.txt.') from exc
                    return calculate(scene, data['options'])
                if path == '/api/checks':
                    return _checks(scene)
                if path == '/api/instructions':
                    workshop = None
                    if data.get('use_inventory') is True:
                        options = argparse.Namespace(file=Path(root) / 'hardware_inventory.json', today=None, status='all')
                        try:
                            workshop = dict(hardware=cmd_inventory(options))
                        except (OSError, ValueError) as exc:
                            raise ValueError('Cannot read local hardware inventory.') from exc
                    return instructions(scene, workshop=workshop, plates=data.get('plates'))
                if path == '/api/export':
                    if args['format'] == 'patterns':
                        revision = data['base_revision'] or 'New'
                        if data['edits']:
                            revision = f"Draft {data.get('request_id', '')[:12]} on {revision[:12]}"
                        return patterns_pdf(scene, revision)
                    return export_model(scene, args['format'])
                if path != '/api/save':
                    raise ValueError('Unknown operation')
                saved = store.save(project, scene.design, assets=scene.assets(), generator=GENERATOR,
                                   expected_base=data['base_revision'], request_id=data['request_id'])
            return _snapshot(store, project, saved['revision_id'])

        do_GET = do_POST = dispatch

    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--root', type=Path, default=os.environ.get('PPP_HOME') or Path.home() / '.panda-panda-panda')
    parser.add_argument('--origin', help='Exact HTTPS origin for a trusted reverse proxy')
    options = parser.parse_args()
    with make_server(options.root, options.port, origin=options.origin) as server:
        print(f'Panda Builds: http://127.0.0.1:{server.server_port}/', flush=True)
        server.serve_forever()
