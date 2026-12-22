"""Optional local stdio and hosted Streamable HTTP tools for the same project API."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from mcp import stdio_server, types
from mcp.server import Server
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .auth import Actor, unauthorized
from .projects import Projects, from_env as project_app
from .worker import Jobs
from builds.bridge import mount_bridge, workshop_read
from builds.editor import BLANK
from cad_lib.features import Edit, GENERATOR


Revision = Annotated[str, Field(pattern='^[a-f0-9]{64}$')]
StepName = Annotated[str, Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}\.step$')]


class Empty(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')


class Project(Empty):
    project: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$')


class Read(Project):
    revision: Revision | None = None


class Work(Project):
    base_revision: Revision
    request_id: str = Field(min_length=1, max_length=128, pattern=r'\S')


class Patch(Work):
    edits: list[Edit] = Field(min_length=1, max_length=64)
    sources: dict[StepName, str] = Field(default_factory=dict, max_length=64)


class Import(Work):
    format: Literal['stl', '3mf', 'obj', 'svg', 'dxf', 'step']
    data: str
    mm_per_unit: float | None = Field(default=None, gt=0, le=10000)


class Export(Work):
    format: Literal['stl', '3mf', 'step', 'patterns']


class Job(Project):
    job_id: str = Field(pattern='^[a-f0-9]{32}$')


TOOLS = {
    'list_projects': (Empty, 'List accessible project IDs. Use read_project to see a saved design.'),
    'new_project': (Empty, 'Create a private blank millimetre design. Requires share access. Retrying creates another project.'),
    'read_project': (Read, 'Read a revision and permissions. Omit revision to refresh the latest accessible save.'),
    'preview_edits': (Patch, 'Validate edits without saving. Returns dimensions and bounds. Sources map new .step asset names to base64 bytes.'),
    'save_edits': (Patch, 'Save validated edits against the current base. Use preview_edits first for uncertain changes. Sources are new .step assets in base64.'),
    'import_reference': (Import, 'Inspect base64 model data without saving. Confirm mm_per_unit except for 3MF and STEP. Meshes have no feature history.'),
    'inspect_model': (Work, 'Get located static printability findings using editor defaults, not live workshop or strength checks.'),
    'instructions': (Work, 'Get the assembly sequence, parts and supported cuts. Local hardware stock is unknown.'),
    'export_model': (Export, 'Generate base64 model bytes or a flat-pattern PDF for supported panels. Requires export access.'),
    'job_status': (Job, 'Read your job state and result. Only completed saves have a new revision_id.'),
    'cancel_job': (Job, 'Cancel your running or uncollected job. Repeating returns its current state.'),
    'workshop': (Project, 'Read only fields shared by the operator. Check live and observed_at; omitted facts are unknown.'),
    'request_preparation': (Work, 'Ask the local operator to collect this revision for preparation. Requires export and workshop permission. Never prints.'),
}


def execute(jobs, actor, name, params):
    model, _ = TOOLS[name]
    data = model.model_validate(params).model_dump(mode='json', exclude_unset=True)
    projects = jobs.projects
    if name == 'list_projects':
        return dict(projects=projects.list_projects(actor))
    if name == 'new_project':
        payload = json.dumps(BLANK).encode()
        saved = projects.publish(actor, payload, 'application/json', hashlib.sha256(payload).hexdigest())
        return projects.read(actor, saved['project_id'])
    if name == 'read_project':
        return projects.read(actor, **data)
    if name == 'workshop':
        return workshop_read(projects, actor, **data)
    if name == 'job_status':
        return projects.job(actor, data['project'], data['job_id'])
    if name == 'cancel_job':
        return jobs.cancel(actor, **data)
    if name == 'import_reference':
        data.setdefault('mm_per_unit', None)
    return jobs.submit(actor, name, data)


def make_server(jobs, local_actor=None, *, origin=None):
    catalog = []
    for name, (model, description) in TOOLS.items():
        if local_actor and name in ('workshop', 'request_preparation', 'new_project'):
            continue
        if issubclass(model, Work):
            description += ' Returns a job for job_status. Reuse request_id only with identical inputs.'
        catalog.append(types.Tool(name=name, description=description, inputSchema=model.model_json_schema()))

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=catalog)

    async def call_tool(ctx, params):
        actor = local_actor or ctx.request.state.actor
        error = True
        try:
            if not any(t.name == params.name for t in catalog):
                raise HTTPException(400, 'Unknown tool. Check tools/list.')
            result = await run_in_threadpool(execute, jobs, actor, params.name, params.arguments or {})
            if origin:
                project = result.get('project_id') or result.get('project')
                revision = result.get('revision_id') or result.get('base_revision')
                if result.get('action') == 'save_edits' and result.get('state') == 'completed':
                    revision = result['result']['revision_id']
                if project and revision:
                    result = dict(result, revision_url=f'{origin}/#project={project}&revision={revision}')
            error = False
        except HTTPException as exc:
            result = dict(error=exc.detail, status=exc.status_code)
        except ValidationError as exc:
            fields = [e['loc'] for e in exc.errors(include_input=False)[:5]]
            result = dict(error='Check these fields against the tool schema.', fields=fields)
        except (ValueError, KeyError, TypeError):
            result = dict(error='Check revision, project, inputs and permissions.')
        summary = result
        if result.get('action') == 'export_model' and result.get('state') == 'completed':
            file = result['result']
            summary = dict(result, result=dict(format=file['format'], sha256=file['sha256'],
                                               data='Base64 bytes in structuredContent.result.data'))
        return types.CallToolResult(content=[types.TextContent(type='text', text=json.dumps(summary))],
                                    structuredContent=result, isError=error)

    return Server('Panda Builds', on_list_tools=list_tools, on_call_tool=call_tool)


def connect(app, **limits):
    """Attach the SDK transport and outbound bridge to the existing authenticated app."""
    projects, oauth = app.state.projects, app.state.oauth
    projects._store.generators = frozenset([GENERATOR])
    jobs = app.state.jobs = Jobs(projects, GENERATOR, **limits)
    origin = urlsplit(oauth.redirect_uri)
    server = make_server(jobs, origin='https://' + origin.netloc)
    security = TransportSecuritySettings(allowed_hosts=[origin.netloc], allowed_origins=['https://' + origin.netloc])
    transport = server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security)

    @app.middleware('http')
    async def authenticate(request: Request, call_next):
        if request.url.path == '/mcp' or request.url.path.startswith('/bridge/'):
            try:
                scheme, _, token = request.headers.get('authorization', '').partition(' ')
                if scheme.lower() != 'bearer':
                    raise unauthorized()
                actor = oauth.verify(token)
                actor.require(oauth.issuer, 'read')
                request.state.actor = actor
            except HTTPException as exc:
                return JSONResponse({'detail': exc.detail}, status_code=exc.status_code, headers=exc.headers)
        return await call_next(request)

    mount_bridge(app)
    app.router.lifespan_context = transport.router.lifespan_context
    app.mount('/', transport)
    return app


def from_env():
    return connect(project_app())


async def stdio(root, project):
    projects = Projects(root, 'local', generators=[GENERATOR])
    actor = Actor('local', project, frozenset(['read', 'edit', 'export']), 2**53)
    with projects._store._transaction(write=True) as db:
        if not projects._store.history(project):
            projects._store.save(project, BLANK, expected_base=None, request_id='blank')
        db.execute('INSERT OR IGNORE INTO members VALUES (?, ?, 1, NULL, 1, 1, 0)', (project, project))
    server = make_server(Jobs(projects, GENERATOR), actor)
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--project', required=True, help='Open or create this one local project')
    options = parser.parse_args()
    asyncio.run(stdio(options.root, options.project))
