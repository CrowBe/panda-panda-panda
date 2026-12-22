"""MCP Apps, compact connector schemas and opt-in directory file exchange."""

import base64
import hashlib
import json
from secrets import token_urlsafe
from time import monotonic
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from mcp import types
from mcp.shared.exceptions import MCPError

from .auth import SCOPES
from .worker import decode, encode
from builds.editor import WEB, WEBGL_PROGRAM


VIEW = 'ui://panda/revision-v1.html'
MIME = 'text/html;profile=mcp-app'
FILES = 'io.modelcontextprotocol/files'
MAX_UPLOAD = 4 * 1024**2
MODEL_TYPES = {'stl': 'model/stl', '3mf': 'model/3mf', 'step': 'model/step', 'obj': 'model/obj',
               'svg': 'image/svg+xml', 'dxf': 'image/vnd.dxf', 'patterns': 'application/pdf'}


def viewer_html():
    # Use the editor's actual renderer and shader without requiring a CDN or iframe network access.
    script = '\n'.join((WEBGL_PROGRAM, (WEB / 'renderer.js').read_text(), (WEB / 'host.js').read_text()))
    return ('<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Panda Builds</title><body><script type="module">' +
            script.replace('</script', r'<\/script') + '</script></body></html>')


async def list_resources(ctx, params):
    return types.ListResourcesResult(resources=[types.Resource(name='Panda revision', uri=VIEW, mimeType=MIME)])


async def read_resource(ctx, params):
    if params.uri != VIEW:
        raise MCPError(-32002, 'Unknown viewer resource. Check resources/list.')
    ui = dict(prefersBorder=True, csp=dict(connectDomains=[], resourceDomains=[]))
    if ctx.request:
        origin = ctx.request.app.state.panda_origin
        # A rendering hint only. Never use client identity for access checks.
        info = (ctx.meta or {}).get('io.modelcontextprotocol/clientInfo') or {}
        client = (ctx.request.headers.get('user-agent', '') + ' ' + info.get('name', '')).lower()
        if 'claude' in client or 'anthropic' in client:
            digest = hashlib.sha256((origin + '/mcp').encode()).hexdigest()
            ui['domain'] = digest[:32] + '.claudemcpcontent.com'
        elif 'openai' in client or 'chatgpt' in client:
            ui['domain'] = origin
    return types.ReadResourceResult(contents=[types.TextResourceContents(
        uri=VIEW, mimeType=MIME, text=viewer_html(), meta={'ui': ui})])


def descriptor(name, model, description, remote):
    schema = model.model_json_schema()
    props = schema['properties']
    if remote:
        # Flatten the wire description, not the strict server-side discriminated union.
        if 'edits' in props:
            ops = list(props['edits']['items']['discriminator']['mapping'])
            fields = dict(op=dict(type='string', enum=ops), name=dict(type='string'),
                          value=dict(type=['number', 'object'], description='mm or a derived {ref, offset}.'),
                          part=dict(type=['string', 'object'], description='Part definition for add_part, else its name.'),
                          feature=dict(type='object'), instance=dict(type='object'), joint=dict(type='object'),
                          color=dict(type='string'), at=dict(type='array', items=dict(type=['number', 'string'])),
                          rotate=dict(type='array', items=dict(type='number')))
            props['edits']['items'] = dict(type='object', required=['op'], properties=fields, description=(
                    'Millimetre edits. set_dimension/add_dimension: name, value. add_part: name, part '
                    '(kernel build123d or manifold3d, #RRGGBB color, features such as '
                    '{"id":"base","op":"extrude","height":3,"profile":{"type":"rect","width":40,"depth":20}}). '
                    'add_instance: name, instance (part, at, rotate). '
                    'add_joint: name, joint. add_feature: part, feature. set_color: part, color. '
                    'move_instance: name, at, rotate. Example: {"op":"set_dimension","name":"width","value":42}'))
            schema.pop('$defs')
            props['sources'] = dict(type='object', description='New .step asset names mapped to base64 bytes.')
        for key in ('revision', 'mm_per_unit'):
            if 'anyOf' in props.get(key, {}):
                props[key] = props[key]['anyOf'][0]
        if 'file' in props:
            # Claude recognizes this exact top-level file shape, not a nested $ref.
            props['file'] = {'type': 'object', 'required': ['id', 'mimeType', 'size', 'digest'],
                'description': 'One nonempty model up to 4 MiB, with SHA-256 digest.',
                'x-mcp-file': {'maxSize': MAX_UPLOAD}, 'properties': {
                    'id': dict(type='string', minLength=1, maxLength=128), 'name': dict(type='string'),
                    'mimeType': dict(type='string'), 'size': dict(type='integer', minimum=0),
                    'digest': dict(type='object', properties={'algorithm': {'const': 'sha-256'},
                                   'value': dict(type='string')}, required=['algorithm', 'value'])}}
            schema.pop('$defs')
    title = name.replace('_', ' ').capitalize()
    write = name in ('save_edits', 'restore_revision', 'new_project', 'request_preparation',
                     'cancel_job', 'inspect_attachment')
    annotations = types.ToolAnnotations(title=title, readOnlyHint=not write, destructiveHint=write,
                                        openWorldHint=name == 'request_preparation')
    meta = {}
    if remote:
        scopes = ['panda:read']
        if name in ('save_edits', 'restore_revision'):
            scopes.append('panda:edit')
        if name == 'new_project':
            scopes.append('panda:share')
        if name in ('export_model', 'download_export', 'request_preparation'):
            scopes.append('panda:export')
        meta['securitySchemes'] = [dict(type='oauth2', scopes=scopes)]
    if name == 'read_project':
        meta.update({'ui': {'resourceUri': VIEW}, 'openai/outputTemplate': VIEW})
    if name == 'read_preview':
        meta['ui'] = {'visibility': ['app']}
    return types.Tool(name=name, title=title, description=description, inputSchema=schema,
                      annotations=annotations, meta=meta)


def preview(projects, actor, project, revision, offset=0):
    raw = projects.asset(actor, project, revision, 'preview.json')
    if offset >= len(raw):
        raise HTTPException(400, 'Preview offset out of range.')
    # Keep even the widget-only data below Claude's inline result threshold.
    chunk = raw[offset:offset + 96000]
    end = offset + len(chunk)
    result = dict(project_id=project, revision_id=revision, size=len(raw))
    if end < len(raw):
        result['next_offset'] = end
    return result, {'data': encode(chunk)}


def tool_result(result, error, meta, origin):
    if origin:
        project = result.get('project_id') or result.get('project')
        revision = result.get('revision_id') or result.get('base_revision')
        if result.get('action') == 'save_edits' and result.get('state') == 'completed':
            revision = result['result']['revision_id']
        if project and revision:
            result = dict(result, revision_url=f'{origin}/#project={project}&revision={revision}')
    summary = result
    if result.get('action') == 'export_model' and result.get('state') == 'completed':
        file = result['result']
        summary = dict(result, result=dict(format=file['format'], sha256=file['sha256']))
        if origin and len(file['data']) > 120000:
            summary['limitation'] = ('Too large for chat. Export the revision ZIP and open locally, '
                                     'or use download_export if available.')
            result = summary
        else:
            summary['message'] = 'Base64 in structuredContent.result.data. Without it, export the revision ZIP and open locally.'
    if origin and len(json.dumps(summary)) > 40000:
        keys = ('project_id', 'project', 'revision_id', 'base_revision', 'revision_url', 'permissions',
                'pinned', 'job_id', 'action', 'state', 'status', 'error')
        result = summary = {k: result[k] for k in keys if k in result}
        result['limitation'] = 'Details exceed the inline limit. Open the signed-in project or inspect locally.'
    return types.CallToolResult(content=[types.TextContent(type='text', text=json.dumps(summary))],
                                structuredContent=result, isError=error, meta=meta)


def discovery(app, origin, issuer):
    path = '/.well-known/oauth-protected-resource/mcp'

    @app.get('/.well-known/oauth-protected-resource')
    @app.get(path)
    def metadata():
        return dict(resource=origin + '/mcp', authorization_servers=[issuer], bearer_methods_supported=['header'],
                    scopes_supported=['panda:' + scope for scope in SCOPES if scope != 'fork'])

    return f'Bearer resource_metadata="{origin}{path}", scope="panda:read"'


def declared(ctx, direction):
    if ctx.protocol_version != '2026-07-28':
        return False
    caps = (ctx.meta or {}).get('io.modelcontextprotocol/clientCapabilities') or {}
    settings = (caps.get('extensions') or {}).get(FILES) or {}
    return isinstance(settings, dict) and 'revision' not in settings and isinstance(settings.get(direction), dict)


def digest(raw):
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).decode().rstrip('=')


class Transfers:
    """Short-lived single-process staging. The same-origin targets also require the user's token."""

    def __init__(self, app, origin, approved_url):
        if approved_url != origin + '/mcp' or urlsplit(origin).port not in (None, 443):
            raise ValueError('Configure the exact approved HTTPS connector URL on port 443.')
        self.origin = origin
        self.projects = app.state.projects
        self.uploads = {}
        self.downloads = {}
        app.put('/mcp-files/{key}')(self.put)
        app.get('/mcp-files/{key}')(self.get)

    def expire(self):
        now = monotonic()
        for targets in (self.uploads, self.downloads):
            for key in [k for k, v in targets.items() if now >= v['expires']]:
                del targets[key]

    async def upload(self, actor, ctx, args, state):
        if not declared(ctx, 'upload'):
            raise MCPError(-32021, 'No upload support. Choose a file in the viewer or local editor.',
                           {'requiredCapabilities': {'extensions': {FILES: {'upload': {}}}}})
        self.expire()
        file = args['file']
        if file['mimeType'] not in (MODEL_TYPES[args['format']], 'application/octet-stream', 'text/plain'):
            raise HTTPException(400, 'File type does not match the model format.')
        if state is not None:
            pending = self.uploads.get(state)
            if not pending or pending['subject'] != actor.subject or pending['args'] != args:
                raise MCPError(-32602, 'Upload expired or changed. Request a fresh transfer.')
            if 'data' not in pending:
                raise HTTPException(400, 'Upload not received. Select the file again.')
            del self.uploads[state]
            return encode(pending['data'])
        await run_in_threadpool(self.projects.read, actor, args['project'], args['base_revision'])
        if len(self.uploads) >= 16:
            raise HTTPException(429, 'Staging full. Try later or inspect locally.')
        state, key = token_urlsafe(32), token_urlsafe(32)
        self.uploads[state] = dict(subject=actor.subject, args=args, key=key, expires=monotonic() + 3600)
        target = dict(fileId=file['id'], url=f'{self.origin}/mcp-files/{key}', credentials='include',
                      headers={'Content-Type': 'application/octet-stream'})
        return types.InputRequiredResult(requestState=state, meta={FILES: {'uploads': [target]}})

    async def put(self, key: str, request: Request):
        self.expire()
        actor = request.state.actor
        entry = next((v for v in self.uploads.values() if v['key'] == key), None)
        if not entry or entry['subject'] != actor.subject or monotonic() >= entry['expires'] - 1800:
            raise HTTPException(404, 'Upload unavailable. Request a new transfer.')
        args = entry['args']
        file = args['file']
        if (request.headers.get('content-length') != str(file['size']) or
                request.headers.get('content-type') != 'application/octet-stream'):
            raise HTTPException(400, 'Expected declared file size and binary content.')
        await run_in_threadpool(self.projects.read, actor, args['project'], args['base_revision'])
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > file['size']:
                raise HTTPException(400, 'Upload exceeds the declared size.')
        if len(raw) != file['size'] or digest(raw) != file['digest']['value']:
            raise HTTPException(400, 'Upload size or digest mismatch.')
        if 'data' in entry:
            raise HTTPException(409, 'Upload already received.')
        entry['data'] = raw
        return Response(status_code=204)

    async def download(self, actor, ctx, project, job_id):
        self.expire()
        job = await run_in_threadpool(self.projects.job, actor, project, job_id)
        if job.get('action') != 'export_model' or job['state'] != 'completed':
            raise HTTPException(400, 'Choose a completed export_model job.')
        file = job['result']
        fmt = file['format']
        info = dict(project=project, base_revision=job['base_revision'], job_id=job_id, sha256=file['sha256'])
        if not declared(ctx, 'download'):
            return dict(info, message='No file delivered. Export the revision ZIP and open it locally.'), {}
        if len(self.downloads) >= 1024:
            raise HTTPException(429, 'Transfer capacity reached. Try later or export the revision ZIP.')
        raw = decode(file['data'])
        key = token_urlsafe(32)
        self.downloads[key] = dict(subject=actor.subject, project=project, job=job_id, expires=monotonic() + 3600)
        name = 'panda.' + ('pdf' if fmt == 'patterns' else fmt)
        target = dict(name=name, mimeType=MODEL_TYPES[fmt], size=len(raw), credentials='include',
                      digest=dict(algorithm='sha-256', value=digest(raw)), url=f'{self.origin}/mcp-files/{key}')
        return dict(info, message=f'Offering {name} for download.'), {FILES: {'downloads': [target]}}

    async def get(self, key: str, request: Request):
        self.expire()
        actor = request.state.actor
        entry = self.downloads.get(key)
        if not entry or entry['subject'] != actor.subject:
            raise HTTPException(404, 'Download unavailable. Request a fresh download_export.')
        job = await run_in_threadpool(self.projects.job, actor, entry['project'], entry['job'])
        file = job['result']
        return Response(decode(file['data']), media_type=MODEL_TYPES[file['format']],
                        headers={'Content-Disposition': 'attachment', 'ETag': f'"{file["sha256"]}"'})
