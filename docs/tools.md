# Panda Builds tools

Use Python 3.12 on Linux from the repository root. The optional tools need both
`requirements-builds.txt` and `requirements-service.txt` in the same environment.
Core workshop scripts do not need them. Run one tools process per database.

## Local stdio

Configure an MCP client to start this command with its working directory set to
the checkout. The client owns stdin and stdout. Use absolute paths in clients
that do not expand shell variables.

```sh
.venv/bin/python -m builds.service.tools --root "$HOME/.panda-panda-panda" --project organizer
```

This opens one **local** project or creates a blank design if absent. To use the
organizer example, start the [editor](../builds/editor.py) with the same root first.
The stdio process can read, edit and export only the named project. It does not
serve the hosted database, expose a network listener or read the printer. Choose
the project yourself. Do not pass assistant-supplied CLI arguments.

## Authenticated Streamable HTTP

Configure the OAuth provider, root, key and HTTPS proxy as in [shared projects](project-service.md).
Use this command **instead of** the plain project server:

```sh
.venv/bin/python -m uvicorn builds.service.tools:from_env --factory --workers 1 --no-access-log
```

Keep the backend on loopback. Preserve the registered Host header. `/mcp` expects
a provider-issued bearer access token on each request. Only the registered site
origin or no Origin header is accepted. The SDK handles the stateless transport;
client account setup and token acquisition are separate. Do not paste tokens in
prompts. Browser and tools use the same projects, grants and revision checks.
Opening a `revision_url` requires sign-in and opens that snapshot. Use **Follow
latest** for automatic refresh when permitted. The raw browser form cannot change
native geometry. Use a matching generator and typed edits.

## Edit and check a revision

1. Use `list_projects`, then `read_project` with `project` set to an accessible ID.
   Omit `revision` to refresh. On the hosted service `new_project` creates a private
   blank design with `panda:share`; do not repeat it after a lost response without
   checking the list. To continue an existing model, publish a reviewed bundle instead.
2. Example `preview_edits` arguments for the organizer, substituting the returned
   project ID and revision digest:

   ```json
   {"project":"organizer","base_revision":"<revision_id>","request_id":"preview-width",
    "edits":[{"op":"set_dimension","name":"left_width","value":42}]}
   ```

3. Poll `job_status` with `project` and `job_id`. Review the dimensions and bounds.
   To commit, call `save_edits` with the same input except for a new `request_id`.
   For an editor proposal use the reviewed draft ID as the save request ID and
   include all unsaved operations. A completed save returns `result.revision_id`.
   A stale base needs a fresh read and a reconciled draft, not an unconditional retry.
4. `inspect_model` checks each instance using editor defaults, not verified workshop
   settings. `instructions` reports parts, steps and supported cuts without a local
   stock claim. `export_model` requires export permission; choose `stl`, `3mf`,
   `step` (solid only) or `patterns` (PDF). Read base64 `structuredContent.result.data`
   and verify `sha256`. Geometry exports are not sliced jobs or editable projects.
5. `import_reference` takes base64 `data` and `format`. Supply confirmed `mm_per_unit`
   for STL, triangular OBJ or a single SVG/DXF outline. STEP and 3MF declare units.
   Review losses before editing: use the returned polygon as a profile or supply
   original STEP bytes under `sources` keyed by a new logical `.step` asset name.
   Mesh summaries do not recover feature history. No tool reads a caller's path or URL.

### Jobs and recovery

Use a distinct request ID per operation. The authority records the subject, base,
action, input and generator fingerprint, state and terminal result in SQLite. Replay
identical requests to recover a response; changed inputs with the same ID fail.
Restart marks running work `interrupted`; only an explicit matching retry resumes it.
Use `cancel_job` with `project` and `job_id` before completion or collection. It
cannot undo a commit. Expired access, cancellation or revocation prevents a pending
save. A failed or timed-out job needs a new request ID. Results describe their
original base, not later edits. Retention and backups follow the project.

The service permits two concurrent calculations, with 45 seconds wall/CPU, 4 GiB
address space, and 32 MiB serialized input and file limits per child. The SDK HTTP
request limit is 4 MiB including encoding. Use browser bundle exchange for larger
files. Each worker gets a temporary directory, stripped environment and fixed
Python entry point. This is process isolation, not an OS security sandbox. Restrict
the service account, filesystem, network, disk and request rate before external use.

## Outbound workshop bridge

On the operator's machine, supply `PANDA_ACCESS_TOKEN` through the environment
from a trusted client. The operator must own the project and have `panda:read`
and `panda:share`, plus `panda:export` to collect. Choose an existing member's
exact subject, a registered printer alias and only the fields they may see.

```sh
.venv/bin/python -m builds.bridge "$ORIGIN" "$PROJECT" share --subject "$SUBJECT" \
  --target desk --fields target filament --seconds 300 --prepare
```

Review the preview and type `share` to allow those fields **and subsequent refreshes**
every ten seconds. The third available field is `hardware`. Reads are offline unless
the operator adds `--live` for printer status. A target mismatch stops refresh.
`workshop` returns the last observation time. Disconnect clears the live flag;
after abrupt loss it clears within 30 seconds. Inventory dates remain independent.
Access ends at grant or token expiry, at most one hour. Replacing a grant or
revoking it clears the observation and cancels pending requests. Expired data can
remain in the database and backups; revoke to remove the stored observation.

`--prepare` lets this member request **collection only** with `request_preparation`
and export permission. In a second terminal, use the session ID from the operator
CLI. Select an exact job and review its base revision before collecting it once:

```sh
.venv/bin/python -m builds.bridge "$ORIGIN" "$PROJECT" pending "$SESSION"
.venv/bin/python -m builds.bridge "$ORIGIN" "$PROJECT" collect "$SESSION" "$JOB" selected.zip
.venv/bin/python -m builds.bridge "$ORIGIN" "$PROJECT" revoke "$SESSION"
python3 scripts/bambu_projects.py import selected.zip
```

Collection creates a detached snapshot, not a live writer. Use the returned local
ID in the editor, review the geometry, then export and prepare locally. Neither
collection nor any tool approves, dispatches or starts a print.

## Verify without a printer or external account

```sh
.venv/bin/python -m pytest -q tests/test_builds_tools.py tests/test_workshop_bridge.py tests/test_project_service.py
```

The tests use a real SDK stdio subprocess, in-process HTTP transport, local signing
keys and simulated printer status. They do not verify public HTTPS, external OAuth
or assistant-specific UI, account eligibility or file limits.
