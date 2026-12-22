"""Operator-initiated workshop sharing. Never listen on the workshop network."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import time
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException, Request, Response
import httpx
from pydantic import BaseModel, ConfigDict, Field

from builds.service.projects import missing
from builds.service.worker import update
from bambu_projects import NAME


Section = Literal['target', 'filament', 'hardware']


class Offer(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    subject: str = Field(min_length=1)
    fields: list[Section] = Field(min_length=1, max_length=3)
    seconds: int = Field(ge=1, le=3600)
    prepare: bool = False


class Reading(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    observed_at: str
    live: bool
    fields: dict[Section, dict | list]


def workshop_grant(db, project, subject):
    row = db.execute('SELECT * FROM workshop WHERE project=? AND subject=? AND expires>?',
                     (project, subject, time.time())).fetchone()
    if not row:
        raise HTTPException(403, 'No current workshop grant for this project and account')
    return row


def workshop_read(projects, actor, project):
    with projects._access(actor, project) as (db, _):
        grant = workshop_grant(db, project, actor.subject)
        if not grant['reading']:
            raise HTTPException(404, 'No observation yet')
        data = json.loads(grant['reading'])
        observed = datetime.fromisoformat(data['observed_at']).timestamp()
        data['live'] = data['live'] and bool(grant['connected']) and 0 <= time.time() - observed < 30
        return dict(data, expires_at=grant['expires'])


def mount_bridge(app):
    projects = app.state.projects
    with projects._store._transaction(write=True) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS workshop (
            project TEXT, subject TEXT, session TEXT UNIQUE, fields TEXT, expires REAL,
            prepare INTEGER, connected INTEGER, reading TEXT, PRIMARY KEY(project, subject))''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS stop_bridge AFTER DELETE ON members BEGIN
            DELETE FROM workshop WHERE project=OLD.project AND subject=OLD.subject; END''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS stop_preparation AFTER DELETE ON workshop BEGIN
            UPDATE project_jobs SET result=json_set(result,'$.state','cancelled') WHERE project=OLD.project
            AND subject=OLD.subject AND json_extract(result,'$.state')='awaiting_operator'; END''')
        db.execute('UPDATE workshop SET connected=0')

    def session_row(db, project, session):
        row = db.execute('SELECT * FROM workshop WHERE project=? AND session=? AND expires>?',
                         (project, session, time.time())).fetchone()
        if not row:
            raise missing()
        return row

    @app.post('/bridge/{project}')
    def open_session(project: str, data: Offer, request: Request):
        actor = request.state.actor
        with projects._access(actor, project, 'share', write=True) as (db, _):
            if not db.execute('SELECT 1 FROM members WHERE project=? AND subject=?', (project, data.subject)).fetchone():
                raise missing()
            session = uuid4().hex
            db.execute('DELETE FROM workshop WHERE project=? AND subject=?', (project, data.subject))
            db.execute('INSERT INTO workshop VALUES (?,?,?,?,?,?,0,NULL)',
                       (project, data.subject, session, json.dumps(data.fields),
                        min(actor.expires_at, time.time() + data.seconds), data.prepare))
            return session

    @app.put('/bridge/{project}/{session}')
    def refresh(project: str, session: str, data: Reading, request: Request):
        with projects._access(request.state.actor, project, 'share', write=True) as (db, _):
            row = session_row(db, project, session)
            if set(data.fields) != set(json.loads(row['fields'])) or len(data.model_dump_json()) > 256 * 1024:
                raise HTTPException(400, 'Expected only the selected fields within 256 KiB')
            stamp = datetime.fromisoformat(data.observed_at)
            if not stamp.tzinfo or abs(time.time() - stamp.timestamp()) > 30:
                raise HTTPException(400, 'Refresh the observation and check the workshop clock')
            db.execute('UPDATE workshop SET reading=?, connected=1 WHERE session=?', (data.model_dump_json(), session))

    @app.post('/bridge/{project}/{session}/disconnect')
    def disconnect(project: str, session: str, request: Request):
        with projects._access(request.state.actor, project, 'share', write=True) as (db, _):
            db.execute('UPDATE workshop SET connected=0 WHERE project=? AND session=?', (project, session))

    @app.delete('/bridge/{project}/{session}')
    def revoke(project: str, session: str, request: Request):
        with projects._access(request.state.actor, project, 'share', write=True) as (db, _):
            db.execute('DELETE FROM workshop WHERE project=? AND session=?', (project, session))

    @app.get('/bridge/{project}/{session}')
    @app.post('/bridge/{project}/{session}/collect/{job}')
    def collect(project: str, session: str, request: Request, job: str | None = None):
        actor = request.state.actor
        with projects._access(actor, project, 'share', write=True) as (db, _):
            grant = session_row(db, project, session)
            pending = []
            for row in db.execute('''SELECT result FROM project_jobs WHERE project=? AND subject=?
                    AND json_extract(result,'$.state')='awaiting_operator' ''', (project, grant['subject'])):
                task = json.loads(row[0])
                if task['expires_at'] <= time.time():
                    update(db, task, state='cancelled')
                elif request.method == 'POST' and task['job_id'] == job and grant['prepare']:
                    bundle = projects.export(actor, project, task['base_revision'])
                    update(db, task, state='collected')
                    return Response(bundle, media_type='application/zip')
                else:
                    pending.append(dict(job_id=task['job_id'], base_revision=task['base_revision']))
            if request.method == 'POST':
                raise missing()
            return pending


def observe(target, fields, live=False):
    import bambu_context

    reading = bambu_context.snapshot(target=target, live=live)
    if not reading['target'] or reading['reconciliation_required']:
        raise ValueError('Check the target and printer status before sharing.')
    brief = bambu_context._brief(reading, argparse.Namespace(project='part', include=fields, measurements=None))
    return dict(observed_at=reading['status']['observed_at'] if live else reading['generated_at'],
                live=live, fields={name: brief[name] for name in fields})


class Client:
    def __init__(self, http, project):
        if not NAME.fullmatch(project):
            raise ValueError('Expected a project ID')
        self.http = http
        self.path = '/bridge/' + project

    def open(self, subject, fields, seconds, prepare=False):
        data = Offer(subject=subject, fields=fields, seconds=seconds, prepare=prepare)
        return self.http.post(self.path, json=data.model_dump()).raise_for_status().json()

    def refresh(self, session, reading):
        self.http.put(f'{self.path}/{session}', json=reading).raise_for_status()

    def pending(self, session):
        return self.http.get(f'{self.path}/{session}').raise_for_status().json()

    def collect(self, session, job):
        return self.http.post(f'{self.path}/{session}/collect/{job}').raise_for_status().content

    def disconnect(self, session):
        self.http.post(f'{self.path}/{session}/disconnect').raise_for_status()

    def revoke(self, session):
        self.http.delete(f'{self.path}/{session}').raise_for_status()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('origin')
    parser.add_argument('project')
    commands = parser.add_subparsers(dest='command', required=True)
    share = commands.add_parser('share')
    share.add_argument('--subject', required=True)
    share.add_argument('--target', required=True)
    share.add_argument('--fields', nargs='+', required=True, choices=['target', 'hardware', 'filament'])
    share.add_argument('--seconds', type=int, default=300)
    share.add_argument('--live', action='store_true', help='Contact the selected printer for status')
    share.add_argument('--prepare', action='store_true', help='Accept proposals for manual collection')
    for command in ['pending', 'collect', 'revoke']:
        sub = commands.add_parser(command)
        sub.add_argument('session', type=identifier)
        if command == 'collect':
            sub.add_argument('job', type=identifier)
            sub.add_argument('output', type=Path)
    args = parser.parse_args()
    url = urlsplit(args.origin)
    if not url.hostname or url.username or args.origin != 'https://' + url.netloc:
        parser.error('Expected an HTTPS project authority origin')
    headers = {'Authorization': 'Bearer ' + os.environ['PANDA_ACCESS_TOKEN']}
    with httpx.Client(base_url=args.origin, headers=headers, follow_redirects=False, trust_env=False) as http:
        client = Client(http, args.project)
        if args.command == 'revoke':
            return client.revoke(args.session)
        if args.command == 'pending':
            return print(json.dumps(client.pending(args.session)))
        if args.command == 'collect':
            with args.output.open('xb') as output:
                output.write(client.collect(args.session, args.job))
            return print('Collected a detached revision for local preparation. No print approval.')
        reading = observe(args.target, args.fields, args.live)
        print(json.dumps(reading, indent=2))
        if input(f'Share these fields and refreshes with {args.subject} for {args.seconds}s? Type share: ') != 'share':
            return
        session = client.open(args.subject, args.fields, args.seconds, args.prepare)
        print('Session:', session, flush=True)
        end = time.monotonic() + args.seconds
        try:
            while time.monotonic() < end:
                client.refresh(session, reading)
                time.sleep(min(10, max(0, end - time.monotonic())))
                if time.monotonic() < end:
                    reading = observe(args.target, args.fields, args.live)
        finally:
            client.disconnect(session)


def identifier(value):
    if len(value) != 32 or not all(c in '0123456789abcdef' for c in value):
        raise ValueError('Expected an opaque ID')
    return value


if __name__ == '__main__':
    try:
        main()
    except (httpx.HTTPError, ValueError, OSError, KeyError):
        sys.exit('Bridge stopped. Check access, selection, expiry, local output and connection.')
