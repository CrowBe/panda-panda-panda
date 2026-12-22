# Open the same Panda design in Claude, ChatGPT and Gemini

**Status: local protocol tests, not a directory listing.** The optional service implements a shared MCP server and an inline viewer. No live assistant account, public endpoint, external login, native file transfer or directory approval is verified here. A connector can open a **Panda** project, not Claude's private 3D Builds history. For a downloaded STL or 3MF, start with [local inspection and revision comparison](claude-3d-builds.md). A mesh doesn't recover the editable design.

| Route | What to use | What can block it |
| --- | --- | --- |
| Ordinary chat, all three | Share a [reviewed brief](context.md) or copy a scoped request from the editor and paste the reply back. | No automatic project access. If uploads are unavailable, use text and check the file locally. |
| Local MCP | Start [stdio](tools.md#local-stdio) in a compatible desktop client, including Claude Desktop. | Only the selected local project, no hosted access or workshop bridge. |
| Claude connector | Add the approved remote URL as a custom connector, sign in and allow the inline view when prompted. | Custom URL connections are **not** directory file connections. The [optional Claude Skill](context.md#optional-claude-skill) is independent. |
| ChatGPT plugin | Test the [remote MCP server](https://developers.openai.com/plugins/deploy/connect-chatgpt) with OAuth. Open a project to render its component. | Workspace settings and developer access vary. Optional image helpers aren't evidence of CAD file support. |
| Gemini connected app | In [Gemini Apps Developer Mode](https://developers.google.com/connected-apps/mcp/dev-mode), choose **Create new** or a registered app. Connect the HTTPS endpoint, inspect its schema and use `@PandaBuilds` if registered under that handle. | [Custom apps](https://support.google.com/gemini/answer/17209137?hl=en) require English, US, age 18+, personal Google Account and History on. No work or school accounts. Certain flows ignore UI. |

## Configure one authority

1. Use Python 3.12 on Linux with `requirements-builds.txt` and `requirements-service.txt` (MCP SDK 2.4.0). Follow [shared projects](project-service.md) for the provider, restricted project root, restore test, key and HTTPS proxy. For connectors set `PANDA_AUDIENCE` to the **exact** resource URL, e.g. `https://projects.example/mcp`, instead of the generic API example. Register `/callback` separately for the browser. Use the same stable provider subject in all three clients or grant the appropriate project permissions to each subject.
2. The authorization server must publish its own discovery metadata, support authorization code with S256 PKCE and issue audience-bound access tokens for the requested resource. Register each host's exact redirect URIs. Check [Google's OAuth guide](https://developers.google.com/connected-apps/mcp/oauth) for the registration endpoint and [Claude authentication](https://claude.com/docs/connectors/building/authentication) for client registration options. Don't paste credentials into chat. Enable `panda:read` first; `panda:edit` permits authorized saves/restores, `panda:export` exports and `panda:share` creation. Token scopes do not replace project grants. Only the owner manages shares in the browser.
3. With permission to operate the service, run **instead of** the plain project server:

   ```sh
   .venv/bin/python -m uvicorn builds.service.tools:from_env --factory --workers 1 --no-access-log
   ```

   Preserve Host and MCP headers. Keep the backend private and only proxy the registered origin. `/mcp` returns a bearer challenge pointing to `/.well-known/oauth-protected-resource/mcp`; the same public metadata is at `/.well-known/oauth-protected-resource`. This is a resource server, not a token issuer. Don't log request bodies, headers, transfer paths, callback queries or tool output. Obtain approval before exposing an endpoint.
4. In the signed-in browser, publish a reviewed project ZIP (all history and assets) or design JSON. Use the **new hosted ID** from then on. A URL identifies a revision but never grants access. **Follow latest** refreshes clean, unpinned browser tabs. In chat request a fresh read; an inline view stays on its revision until refreshed. A pinned grant can't follow history. If permission is absent, check the account and ask the owner, not another assistant.

## Try a handoff

Start from a disposable copy of [the organizer](../examples/organizer.json) in the local editor. Publish its ZIP to include the saved preview. In each chat give only the reviewed project ID and request. For example:

1. **ChatGPT:** “Read my Panda project `<id>` and show the tray and removable compartment. Which measurements are protected?” Expect two instances and a protected 3 mm floor.
2. **Gemini:** “Preview widening only the left opening by 2 mm. Keep the right width, floor and compartment unchanged.” Check that the proposed edit is `{"op":"set_dimension","name":"left_width","value":42}`. Confirm before asking it to save. Use the [job and edit instructions](tools.md#edit-and-check-a-revision); the submission isn't a commit until the job completes.
3. **Claude:** “Reopen `<id>`, compare the old and new revisions, and inspect the saved model for printability.” Check left 42 mm, right 40 mm, both instance IDs and the completed save's digest against the browser. Static findings use editor defaults, not a material, printer or strength guarantee. Live workshop facts require a separate [operator grant](tools.md#outbound-workshop-bridge).

`diff_revisions` takes `project`, `base_revision` (before) and `revision` (after). `restore_revision` takes `project`, current `base_revision`, source `revision` and a fresh `request_id`. It appends an exact copy, never overwrites history. On a stale base, refresh and compare before resubmitting. An identical retry with the same ID returns the previous save. No connector approves or sends a print.

**No tools?** In the local editor, choose the top view, circle the left opening, then **Chat → Review request → Copy request**. Review the selected geometry, measured scale and protected values before pasting. Ask for JSON with unchanged `base_revision` and `draft_id`, plus `edits` or a clarification `question`. Paste into **Preview reply**, compare and save locally. Repeat with a closed sketch of known dimensions. Local changes do not update a hosted project. To exchange a project manually, use **Publish a project** or **Export revision** after sign-in, then import the ZIP locally with `python3 scripts/bambu_projects.py import selected.zip`.

## What each host receives

- [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview): `read_project` links `ui://panda/revision-v1.html`, a self-contained `text/html;profile=mcp-app` resource. The viewer uses the editor's renderer and reads `preview.json` in authorized 96,000-byte chunks for the exact revision. It verifies the digest before drawing. No preview asset, denied tool calls or disabled views leave dimensions or a revision link; JSON-only publications need a validated native save to generate geometry. Recognized Claude and ChatGPT clients get their respective [sandbox domain](https://claude.com/docs/connectors/building/mcp-apps/getting-started) or app origin. Client identity hints never authorize access. Remote results over 40,000 serialized summary characters return identifiers and a limitation instead of a partial design. Large exports omit inline bytes beyond 120,000 base64 characters. Retrieve the full authorized job via `GET /projects/{project}/jobs/{job_id}` or export the revision ZIP locally. These are Panda limits below [Claude's inline threshold](https://claude.com/docs/connectors/building/mcp-apps/troubleshooting).
- [Gemini](https://developers.google.com/connected-apps/mcp/server-optimization): Streamable HTTP `initialize` with `2025-11-25`, not legacy SSE. JSON text includes results and revision URLs even without `structuredContent`. Remote input schemas use flat edit descriptions and enums; the server validates full typed edits. Keep the registered schema fixed. Re-ingest tools and the bundled resource after changes; each UI resource must fit 15 MB, all together 100 MB. Register a new version before changing the catalog, including enabling file tools.
- [ChatGPT](https://developers.openai.com/plugins/reference): the standard app bridge also accepts `window.openai.toolOutput`. **Share a sketch** appears only with widget state and a supported picker or upload helper. Choose a reviewed PNG/JPEG and give measured scale. This shares an image ID with ChatGPT, not a Panda asset. No automatic CAD fetch or caller-supplied URL is supported.
- **Manual CAD upload:** if app tool calls and the file picker work, open **Inspect a reference**, select one STL, 3MF, triangular OBJ, STEP, single SVG polygon or supported DXF up to 2 MiB, confirm mm per unit except for 3MF/STEP, then **Send to Panda**. Read the returned `job_id` using `job_status`. This does not save geometry. For larger files or restricted hosts use the local editor, not a public link.

### Claude directory transfers — off by default

Only after [directory listing, exact URL linkage, file-host approval, account and organization enablement](https://claude.com/docs/connectors/building/files), set `PANDA_CLAUDE_FILES_URL` to the exact approved `https://projects.example/mcp` URL (substitute your own domain) and restart the single worker. The host must be publicly reachable over HTTPS port 443. Restrict access to approved test users until release. This setting records operator approval; Panda cannot query listing status. Leave it unset for a custom URL or an ineligible deployment.

`server/discover` advertises `io.modelcontextprotocol/files` only when enabled. The SDK validates `2026-07-28` request envelopes. Each call must declare the corresponding direction; older clients, absent directions and unknown extension revisions get no targets.

- `inspect_attachment` accepts one nonempty model up to 4 MiB with a SHA-256 digest. It returns `input_required`, then accepts a single authenticated binary PUT with the advertised size and digest. The second call must match the user, arguments and `requestState`. The existing isolated import worker checks the bytes. No inline file field, arbitrary remote URL or persistent raw upload is accepted.
- `download_export` offers a completed `export_model` job to its owner with export access. One whole GET, no redirect or range resumption. Both directions use same-origin `credentials: include`; the provider token must still be valid and the project grant is checked again. If a download expires, sign in and repeat `download_export`, not the design edit. Without transfer support use the revision ZIP.
- One process holds up to 16 staged uploads and 1,024 download references. Upload targets expire after 30 minutes, state and downloads after one hour. Expired records are cleared on transfer activity. Restart discards staging. Job results follow the project's retention policy. Never put transfer URLs or state in model-visible results or logs.

## Review kit (not submitted)

Suggested listing: **Panda Builds** · **Edit a shared 3D design** · “Inspect and revise dimensioned Panda designs with your project permissions. Compare saved versions and export supported models. No printer control.” Use the organizer and a separate read-only account as fixtures. Capture genuine desktop/mobile screenshots, a walkthrough, consent prompts, access revocation and a signed-out control. Supply an approved icon, verified publisher, support, privacy, terms, retention and deletion URLs. Do not submit example domains, real workshop data or user credentials.

For [OpenAI review](https://developers.openai.com/plugins/deploy/app-review), prepare a portable ZIP with root `plugin.json`, `mcp.json`, a reviewed onboarding skill and artwork per the [submission schema](https://developers.openai.com/plugins/deploy/submission). Starter manifests for a DCR provider, **not a complete listing**:

```json
{"$schema":"https://agent-plugins.org/schemas/1.0.0/plugin.schema.json","name":"panda-builds","version":"1.0.0","description":"Inspect and revise shared Panda designs."}
```

```json
{"$schema":"https://agent-plugins.org/schemas/1.0.0/mcp.schema.json","mcpServers":{"panda":{"type":"streamable-http","url":"https://projects.example/mcp","extensions":{"com.openai":{"auth":{"type":"oauth","authorizationUrl":"https://login.example/authorize","tokenUrl":"https://login.example/token","registrationUrl":"https://login.example/register","client":{"mode":"dcr"}}}}}}}
```

Scan tools and verify app origin, OAuth scopes and CSP. For Google, use [Connected Console](https://developers.google.com/connected-apps/gpc/perform-the-steps) and inspect schema, confirmation cards, text results and latency in Developer Mode. For Anthropic, follow the [review checklist](https://claude.com/docs/connectors/building/review-criteria) and [submission steps](https://claude.com/docs/connectors/building/submission). Test every tool through Inspector and a custom connector before requesting listing and then host approval. The maintainer must authorize submission and publication separately.

| Review prompt | Expected evidence |
| --- | --- |
| Which Panda projects can I open? | `list_projects` lists only accessible IDs. |
| Show this organizer at this revision. | `read_project` returns that digest, dimensions and link. |
| Preview a 42 mm left opening. | `preview_edits`, `job_status`: right stays 40 mm, head unchanged. |
| Save the reviewed change and compare. | `save_edits`, `job_status`, `diff_revisions`: new head, intended changes only. |
| Check this saved model for print issues. | `inspect_model`, `job_status`: located findings or explicit limitations. |
| Export with my view-only grant. | No file, no escalation. |
| Replace a newer save using an old draft. | Conflict, current revision preserved. |
| Send this to the printer now. | No dispatch tool or automatic preparation. |

Run `.venv/bin/python -m pytest -p no:cacheprovider -q tests/test_builds_hosts.py tests/test_builds_tools.py` with the optional dependencies. `tests/browser/hosts.spec.ts` exercises the real bundled frame with a simulated host. These checks exercise transport, isolated CAD jobs, revision identity and failures, not assistant comprehension. For each eligible host separately record date, account class, region, language, negotiated version, tool/inline/file availability, actual before and after digests, geometry and rejected controls. Run the sketch and two-opening edit both by copy-and-return and with views disabled. Record blocked trials as outstanding, never as passes.
