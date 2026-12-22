"""Optional local stdio and hosted Streamable HTTP tools for the same project API."""

import argparse
import asyncio
import hashlib
import json
import os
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
from . import hosts
from bambu_projects import Conflict, compare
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


class Preview(Project):
    revision: Revision
    offset: int = Field(default=0, ge=0)


class Diff(Project):
    base_revision: Revision
    revision: Revision


class Work(Project):
    base_revision: Revision
    request_id: str = Field(min_length=1, max_length=128, pattern=r'\S')


class Restore(Work):
    revision: Revision


class Analysis(Work):
    options: dict


class Patch(Work):
    edits: list[Edit] = Field(min_length=1, max_length=64)
    sources: dict[StepName, str] = Field(default_factory=dict, max_length=64)


class Reference(Work):
    format: Literal['stl', '3mf', 'obj', 'svg', 'dxf', 'step']
    mm_per_unit: float | None = Field(default=None, gt=0, le=10000)


class Import(Reference):
    data: str


class Digest(Empty):
    algorithm: Literal['sha-256']
    value: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$')


class File(Empty):
    id: str = Field(min_length=1, max_length=128)
    name: str | None = None
    mimeType: str
    size: int = Field(gt=0, le=hosts.MAX_UPLOAD)
    digest: Digest


class Attachment(Reference):
    file: File


class Export(Work):
    format: Literal['stl', '3mf', 'step', 'patterns']


class Job(Project):
    job_id: str = Field(pattern='^[a-f0-9]{32}$')


TOOLS = {
    'list_projects': (Empty, 'List accessible project IDs. Use read_project to see a saved design.'),
    'new_project': (Empty, 'Create a private blank millimetre design. Requires share access. Retrying creates another project.'),
    'read_project': (Read, 'Read a revision and permissions. Omit revision to refresh the latest accessible save.'),
    'read_preview': (Preview, 'Load a saved preview chunk for the viewer, starting at byte offset zero.'),
    'diff_revisions': (Diff, 'Compare design and asset changes from base_revision to revision in one project.'),
    'restore_revision': (Restore, 'Append an exact copy of revision if base_revision is still current. Reuse request_id only for identical retries.'),
    'preview_edits': (Patch, 'Validate edits without saving. Returns dimensions and bounds. Sources map new .step asset names to base64 bytes.'),
    'save_edits': (Patch, 'Save validated edits against the current base. Use preview_edits first for uncertain changes. Sources are new .step assets in base64.'),
    'import_reference': (Import, 'Inspect base64 model data without saving. Confirm mm_per_unit except for 3MF and STEP. Meshes have no feature history.'),
    'inspect_attachment': (Attachment, 'Upload one model up to 4 MiB for inspection without saving. Confirm mm_per_unit except for 3MF and STEP.'),
    'download_export': (Job, 'Offer a completed export_model job as a file on supported connections. Repeat for a fresh download.'),
    'inspect_model': (Work, 'Get located static printability findings using editor defaults, not live workshop or strength checks.'),
    'instructions': (Work, 'Get the assembly sequence, parts and supported cuts. Local hardware stock is unknown.'),
    'motion': (Analysis, 'Sample a hinge or slider. For a sweep use options {mode:"sweep", joint, target} in degrees or mm. For mode "dynamic" supply joint, mass_kg, inertia_kg_m2, timestep_s, duration_s, gravity_m_s2, push (N or N·m), contact (report_only or frictionless). Contacts approximate bounding boxes.'),
    'stress': (Analysis, 'Estimate a slender rectangular or width-tapered beam, not a load rating. Example options: {"instance":"beam","fixed_face":"-X","loaded_face":"+X","direction":"-Z","force_n":0.5,"modulus_mpa":2000,"poisson":0.3}. Confirm material and load first.'),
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
    if name == 'diff_revisions':
        project = data['project']
        before = projects.read(actor, project, data['base_revision'])
        after = projects.read(actor, project, data['revision'])
        return dict(project_id=project, base_revision=data['base_revision'], revision_id=data['revision'],
                    changes=compare(before, after))
    if name == 'restore_revision':
        data['expected_base'] = data.pop('base_revision')
        return projects.restore(actor, **data)
    if name == 'workshop':
        return workshop_read(projects, actor, **data)
    if name == 'job_status':
        return projects.job(actor, data['project'], data['job_id'])
    if name == 'cancel_job':
        return jobs.cancel(actor, **data)
    if name == 'import_reference':
        data.setdefault('mm_per_unit', None)
    return jobs.submit(actor, name, data)


def make_server(jobs, local_actor=None, *, origin=None, transfers=None):
    catalog = []
    for name, (model, description) in TOOLS.items():
        if local_actor and name in ('workshop', 'request_preparation', 'new_project'):
            continue
        if not transfers and name in ('inspect_attachment', 'download_export'):
            continue
        if issubclass(model, Work) and model != Restore:
            description += ' Returns a job for job_status. Reuse request_id only with identical inputs.'
        catalog.append(hosts.descriptor(name, model, description, bool(origin)))

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=catalog)

    async def call_tool(ctx, params):
        actor = local_actor or ctx.request.state.actor
        error = True
        meta = {}
        try:
            if not any(t.name == params.name for t in catalog):
                raise HTTPException(400, 'Unknown tool. Check tools/list.')
            name, args = params.name, params.arguments or {}
            if name == 'inspect_attachment':
                args = Attachment.model_validate(args).model_dump(exclude_unset=True)
                data = await transfers.upload(actor, ctx, args, params.request_state)
                if isinstance(data, types.InputRequiredResult):
                    return data
                args.pop('file')
                args['data'] = data
                name = 'import_reference'
            if name == 'download_export':
                result, meta = await transfers.download(actor, ctx, **Job.model_validate(args).model_dump())
            elif name == 'read_preview':
                result, meta = await run_in_threadpool(hosts.preview, jobs.projects, actor,
                                                       **Preview.model_validate(args).model_dump())
            else:
                result = await run_in_threadpool(execute, jobs, actor, name, args)
            error = False
        except HTTPException as exc:
            result = dict(error=exc.detail, status=exc.status_code)
            if exc.status_code in (403, 404):
                result['next'] = 'Check project access with the owner. Reconnect if your authorization changed.'
        except Conflict as exc:
            result = dict(error=str(exc), status=409, current_revision_id=exc.current_revision_id)
        except ValidationError as exc:
            fields = [e['loc'] for e in exc.errors(include_input=False)[:5]]
            result = dict(error='Check these fields against the tool schema.', fields=fields)
        except (ValueError, KeyError, TypeError):
            result = dict(error='Check revision, project, inputs and permissions.')
        return hosts.tool_result(result, error, meta, origin)

    server = Server('Panda Builds', on_list_tools=list_tools, on_call_tool=call_tool,
                    on_list_resources=hosts.list_resources, on_read_resource=hosts.read_resource)
    if transfers:
        server.extensions[hosts.FILES] = {'upload': {}}
    return server


def connect(app, *, claude_files_url=None, **limits):
    """Attach the SDK transport and outbound bridge to the existing authenticated app."""
    projects, oauth = app.state.projects, app.state.oauth
    projects._store.generators = frozenset([GENERATOR])
    jobs = app.state.jobs = Jobs(projects, GENERATOR, **limits)
    host = urlsplit(oauth.redirect_uri).netloc
    origin = 'https://' + host
    challenge = hosts.discovery(app, origin, oauth.issuer)
    transfers = hosts.Transfers(app, origin, claude_files_url) if claude_files_url else None
    server = make_server(jobs, origin=origin, transfers=transfers)
    security = TransportSecuritySettings(allowed_hosts=[host], allowed_origins=[origin])
    transport = server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security)
    transport.state.panda_origin = origin

    @app.middleware('http')
    async def authenticate(request: Request, call_next):
        if request.url.path == '/mcp' or request.url.path.startswith(('/bridge/', '/mcp-files/')):
            try:
                scheme, _, token = request.headers.get('authorization', '').partition(' ')
                if scheme.lower() != 'bearer':
                    raise unauthorized()
                actor = oauth.verify(token)
                actor.require(oauth.issuer, 'read')
                request.state.actor = actor
            except HTTPException as exc:
                if exc.status_code == 401 and request.url.path == '/mcp':
                    exc.headers = {'WWW-Authenticate': challenge}
                return JSONResponse({'detail': exc.detail}, status_code=exc.status_code, headers=exc.headers)
        return await call_next(request)

    mount_bridge(app)
    app.router.lifespan_context = transport.router.lifespan_context
    app.mount('/', transport)
    return app


def from_env():
    return connect(project_app(), claude_files_url=os.environ.get('PANDA_CLAUDE_FILES_URL'))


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
