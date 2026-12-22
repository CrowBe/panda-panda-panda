# Shared Panda projects

The optional FastAPI app serves a browser at `/` and a bearer-token API. It owns one
SQLite project store. The local editor and printer tools do not connect to it or
follow its changes. A published bundle starts a **new hosted project**. Stop editing
the original as if it were the hosted head. Use the hosted ID from then on. A
download is a snapshot, never a second writer.

## Configure a private instance

Use Python 3.12 in a separate environment, from this repository's root:

```sh
python -m pip install -r requirements-service.txt
export PANDA_PROJECT_ROOT=/srv/panda-private
export PANDA_ISSUER=https://tenant.example.auth0.com/
export PANDA_AUDIENCE=https://projects.example/api
export PANDA_CLIENT_ID=registered-public-spa-id
export PANDA_AUTHORIZE_URL=https://tenant.example.auth0.com/authorize
export PANDA_TOKEN_URL=https://tenant.example.auth0.com/oauth/token
export PANDA_REDIRECT_URI=https://projects.example/callback
export PANDA_PUBLIC_KEY=/etc/panda/provider-signing-public.pem
python -m uvicorn builds.service.projects:from_env --factory --workers 1 --no-access-log
```

Replace the example values. Use a dedicated, access-restricted persistent root,
not the workshop's `PPP_HOME`. Serve the loopback application through an approved
HTTPS reverse proxy at the registered origin. Restrict host names, request size
(at most 256 MiB), rate and access at the proxy. Keep query strings, authorization
headers, file bodies and design data out of logs, including callback URLs.

Configure an OAuth provider such as Auth0 with a public single-page application,
authorization code flow, required S256 PKCE, exact callback URL and token-endpoint
CORS for that origin. Allow the sign-in popup and preserve its opener. Use a
dedicated API audience, distinct from the SPA ID. Issue short-lived **access** JWTs
signed with RS256, with exact `iss`, API `aud`, stable user `sub`, `exp` and
space-separated `scope`. Restrict which users and clients can receive these scopes.
Pin the provider's RSA public signing key (PEM, at least 2048 bits) from its trusted
configuration. Replace it and restart on rotation. A database binds to one issuer.
There is no anonymous mode, client secret, automatic key discovery or refresh token.
Sign out clears the tab, not the provider session. Access JWTs remain valid until
expiry or key replacement; project grant changes apply on the next request.

## Publish, follow and share

1. Sign in. Under **Publish a project**, select an unpinned design JSON object
   or an unmodified ZIP from `python scripts/bambu_projects.py export NAME project.zip`.
   Inspect the local preview. A ZIP sends **all revisions and all assets**; the
   preview shows the manifest, not the binary contents. Check those separately.
   Only **Publish reviewed file** sends the file. The host checks its SHA-256
   against the review header; that binds bytes, not proof that a human read them.
2. In **Manage access**, enter the exact recipient subject shown after they sign
   in. By default they get only the selected revision and its named assets. Enabling
   all history also shares future saves; only that grant can allow edits. Export
   and fork are separate permissions. Review the confirmation before granting.
   A fork gives the recipient independent ownership, including rights to share
   their copy. Viewing exposes data and cannot prevent someone copying it manually.
3. Recipients sign in and refresh the project list. Clean tabs following latest
   poll every five seconds. Pinned grants and history views never advance on their
   own. The shared page edits plain JSON, not geometry. Mesh archives and projects
   requiring a generator stay read-only here. Preserve the original generator and
   assets by using a Panda bundle rather than republishing extracted JSON.
4. Keep the tab open during an interruption. Drafts and tokens exist only in
   memory. Reconnect with **Refresh**, or sign back in as the same subject after
   expiration. A stale save shows a diff, leaving the draft intact. Review the
   changed fields, choose the new base, reconcile the draft and save again. A
   save replaces the design, not just the changed fields. Closing loses drafts.

## API and adapters

Send `Authorization: Bearer …` over HTTPS. All commands require `panda:read`.
Additional scopes never override project permissions. Let `P` stand for
`/projects/{project_id}` and `R` for `P/revisions/{revision_id}`.

| Request | Additional scope and effect |
| --- | --- |
| `GET /me`, `/projects`, `P`, `P/history`, `R`, `R/assets/{name}` | Only visible projects, revisions and named assets. |
| `GET P/jobs/{id}` | Only the requesting subject's result for a still-visible revision, with the original action permission. |
| `POST /projects` | `panda:share`. Send raw `application/json` or `application/zip` with `X-Reviewed-SHA256` (lowercase hex). Returns a private project. |
| `POST P/save` | `panda:edit`. Plain designs only. JSON with `expected_base`, `request_id`, `design`, optionally `assets` (complete name → base64 map; omitted keeps base assets). Native designs require [validated edits](tools.md). |
| `POST R/restore` | `panda:edit`. `expected_base` and `request_id`. Appends an archival revision. |
| `GET P/export`, `GET R/export` | `panda:export`. Full accessible history or a detached single revision, respectively. Pinned users get only that revision in either case. |
| `POST R/fork` | `panda:fork`. New project with only this revision and its assets. |
| `GET P/grants`, `POST P/grants` | Owner with `panda:share`. List or replace one grant: `{"subject":"recipient","revision_id":null,"edit":false,"export":false,"fork":false}`. Null means **all history and future revisions**. |
| `DELETE P/grants?subject=…`, `DELETE P/grants`, `DELETE P` | Owner with `panda:share`. Revoke one, unpublish to everyone, or permanently delete the hosted project. |

Reuse the same request ID and content to retry a save or restore. A 409 response
includes `current_revision_id`, `draft` and `changes`. Retain original asset bytes
for retries. Do not blindly retry publication or fork. A 401 means sign in again;
403 means insufficient rights and 404 also covers resources outside the grant.

Trusted Python adapters can share `app = create_app(root, oauth)` from
`builds.service.projects`. Obtain `actor = app.state.oauth.verify(access_token)`
from the transport, never tool arguments. Call `app.state.projects.read(actor,
project, revision=None)`, `history`, `asset`, `save`, `restore`, `fork`, `export`
or `job` with the same actor first. `save` takes raw bytes by asset name.
`record_job(actor, project, revision, result)` stores an already completed JSON
result, not a queue. Pass only safe result data. Recheck permission at action
time. Do not expose grant management, arbitrary paths, local approvals or device
actions to assistants. To enable [MCP tools, bounded workers and workshop sharing](tools.md),
run the tools factory **instead of** this factory, with the same authority settings.
Records marked `typed_edits` cannot be replaced through the raw JSON form.

## Retention and restore

Revoke one grant or use **Revoke all grants** to unpublish while preserving the
owner's history. The service retains projects, results and grants until deletion;
there is no automatic expiry. Export before deleting. Deletion removes the project's
revisions, grants, jobs and assets not referenced by other projects. It does not
securely wipe disk pages, independent forks, downloads or previous backups.

Back up `projects/projects.sqlite3` under the configured root with SQLite's
online backup API, including access records. Encrypt and restrict backups and set
an explicit expiry policy before accepting anyone else's data. Restore into an
isolated empty root with the same issuer. Verify integrity, history, asset hashes
and denied reads. Reconcile any deletions and revocations since the backup before
using it. Stop the previous writer before switching the sole service to that root.
Do not open external access without operator approval and a real provider trial.
