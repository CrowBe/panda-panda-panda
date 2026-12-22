# Keep editing a design across chats

Start with [your workshop brief](context.md). If you want to change dimensions later, keep the **Panda project ZIP**. A 3MF or STL is a model snapshot. Neither the ZIP nor an MCP connector opens Anthropic's private Claude 3D Builds history.

## Which path works here?

| Path | What you can try | Evidence and limits |
| --- | --- | --- |
| [Panda Context](context.md) | Preview a brief in Claude Code or Codex. Paste reviewed text into Claude, ChatGPT or Gemini. Optionally package the Claude Skill. | Local brief and single-STL checker tests. No verified fresh-chat trial, Skill upload or access to an assistant's files. |
| [Panda Print](claude-3d-builds.md) | Inspect downloaded STL or 3MF files, compare revisions, preview corrections and prepare plates locally. | Original and synthetic files. Real Claude exports, Studio round trip, operator review and physical fit are outstanding. |
| Local Builds | Edit dimensioned parts, compare saves, generate assembly steps and exchange projects. Optional motion and stress tools run locally. | Native examples and automated tests. No account or printer needed. No measured strength or printed demonstration of these examples. |
| [MCP tools](tools.md) | Use one local project over stdio, or an authenticated shared project over Streamable HTTP. | Disposable clients, local signing keys and isolated workers. No production provider, endpoint or live workshop trial. |
| [Claude connector, ChatGPT plugin, Gemini connected app](connectors.md) | Configure an eligible client, or use text and files if the inline view or tools are unavailable. | Simulated hosts only. No verified host versions, listings, approvals or native file transfers. Claude directory transfers are off by default. |

## Run the local editor

From the checkout, or the runtime directory copied by [install.sh](../install.sh), use Python 3.12 in its own environment. The following Linux example uses a separate practice workshop. Keep the same `PPP_HOME` for the commands below. Don't replace your real inventory with sample data.

```sh
export PPP_HOME="$PWD/out/practice"
python3 scripts/bambu_context.py register --alias mini --printer a1_mini --nozzle 0.4
python3 scripts/bambu_context.py brief --target mini --project assembly --material PLA --include filament hardware
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-analysis.txt
.venv/bin/python builds/editor.py --port 8765
```

`requirements-analysis.txt` includes the editor. For editing without the solvers, use `requirements-builds.txt` instead. The core CLI, including ZIP inspection and exchange, needs only Python 3.9+ with its standard library. Don't expose the local editor to the internet.

Registration selects a profile, not a detected device. Confirm the mini's 180 × 180 × 180 mm limit. Without observations, stock is unknown. In the [sample inventory](../README.md#offline-a1-mini-example), orange is loaded, cream needs a swap and magnets are still on order. Don't assume those spools match the model's display colors. For a real project select your printer, verify any stale quantities and ask for measured pin diameter, travel and fit before accepting dimensions. Never paste private inspection output into chat.

## Try the hinged organizer

1. Open the address printed by the editor with `?project=hinged` appended to the trailing slash. The [hinged example](../examples/hinged.json) has four solids: a teal 138 × 68 mm tray, an orange lift-out cup, a cream lid and a dark 50 mm pin. The 56 × 54 mm cup seats in a 57 × 55 mm pocket. Its seated position and the inserted pin are fixed for the simulation. Only the lid moves. The default `?project=organizer` is a **different** two-part slider.
2. Drag to orbit, zoom with **+**, use **Section** to see the socket and **Measure** to pick two points. **Build → Exploded** separates the parts for viewing only. Step through tray, compartment, lid and pin. The pin passes through two outer knuckles and the lid's center knuckle. It has no retainer. These are nominal design dimensions, not a tested fit.
3. In **Design → Motion**, run the `open_lid` sweep and scrub to 90°. Expect box overlap with the pin and cup: contact boxes fill even the holes. This isn't proof of interference or clearance. Close the dialog.
4. Change **Pin diameter** from 3 to 3.2 mm and press Enter. **Bore** should change from 3.5 to 3.7 mm, preserving the 0.5 mm diametral gap. The floor stays locked at 3 mm. Compare the draft and saved model. The earlier sweep and assembly steps are out of date. **Save**, reload, then rerun Motion and use **Build → Update** if prompted. Review **Checks** separately.
5. Click the revision number to compare saves. **Restore** appends a revision. A stale save cannot replace a newer one: compare the latest version, keep a record of your intended changes and reapply them on a fresh base. Reloading discards unsaved edits. Examples are seeded only once per root. Use a fresh practice root to start over.

### Make the same edit with an ordinary chat

Instead of step 4, expand **Pin → Shaft**, choose **Chat**, request a 3.2 mm pin, then **Review request**. Check the selection, dimensions and protected values before copying. Give the text to any one of the three chats. For a fully offline rehearsal, put the two IDs from the request into this reply yourself:

```json
{"base_revision":"<full revision>","draft_id":"<draft ID>","edits":[{"op":"set_dimension","name":"pin_diameter","value":3.2}]}
```

Close the review, paste the JSON and choose **Preview reply**. Verify *all* affected features, not just the selected one: a named dimension can drive several parts. Resolve questions before editing. Save only after checking the comparison. To switch assistants, generate a new request from this revision. An old reply won't apply to a different draft.

For a new design, open a new project name. **Sketch** a closed outline, check the plane and grid scale, then extrude or ask a chat. **Crop photo** needs the crop's actual width. Copy the reviewed crop separately. A photo isn't a measurement. **Import** accepts STEP as a base solid, supported planar SVG/DXF outlines as extrusions, and STL, triangular OBJ or 3MF as read-only mesh references. Confirm mm per unit where requested and review losses. Imported shapes don't recover constraints.

## Continue offline

Stop the editor with Ctrl+C or use another shell pointing to the same `PPP_HOME`. Export includes **every revision and asset**. Inspect them before sharing. To share one snapshot instead, use `python3 scripts/bambu_projects.py fork hinged REVISION` and export the returned project ID.

```sh
python3 scripts/bambu_projects.py history hinged
python3 scripts/bambu_projects.py compare hinged FIRST SECOND
python3 scripts/bambu_projects.py export hinged hinged.zip
```

Replace `FIRST` and `SECOND` with full digests from `history`. Transfer the unmodified ZIP. On another machine or in an empty runtime root:

```sh
export PPP_HOME="$PWD/out/offline"
python3 scripts/bambu_projects.py import hinged.zip
python3 scripts/bambu_projects.py show LOCAL_ID
python3 scripts/bambu_projects.py history LOCAL_ID
```

Use the **new** `project_id` for `LOCAL_ID`. A full-history copy keeps the revision IDs. A detached fork or single-revision download drops ancestry and can have a different digest. The project store doesn't transfer grants, solver jobs or print approval. Review your own assets separately: Panda doesn't scrub their contents.

The standard-library CLI reports a pinned design as read-only. With the matching generator installed, start the editor in this root and open `?project=LOCAL_ID`. Without a matching generator, inspect the saved design and existing preview rather than silently rebuilding with another kernel. An offline edit doesn't update the original.

## Continue with tools

Install `requirements-service.txt` alongside the editor in the same environment. For [local stdio](tools.md#local-stdio), configure the client to launch `.venv/bin/python -m builds.service.tools --root "$PPP_HOME" --project hinged` from the runtime root, expanding paths yourself. Choose the practice root for `hinged` or use the imported ID for an offline copy. Open the example in the editor first or the tool may create a blank project. Refresh the local editor after an external save.

For a **shared** project, use an authorized [private service](project-service.md) and the [connector setup](connectors.md#configure-one-authority). Publish the reviewed starting ZIP in the signed-in page. Use only the returned hosted ID for shared work. Grant edit access to the designer and read access to the reviewer. A pinned view can't follow future saves. Export and fork are separate permissions. Revocation can't erase downloads.

Try this sequence on the starting revision, not the already resized copy:

1. In ChatGPT, use `read_project` and inspect the pin, floor and joint. Request `motion` with the sweep below.
2. In Gemini, read the same project and use `preview_edits` with the pin edit above. Pass `project`, `base_revision`, `request_id` and `edits`, not `draft_id`. After review, use `save_edits` with a new request ID. Check the completed save's revision against **Follow latest** in the shared browser, not a pinned link.
3. In Claude, read the new head, compare it with `diff_revisions` and request `inspect_model`, `instructions` and a fresh sweep. The old job still describes its original base. A static check cannot validate a moving joint. If the view doesn't load, use the text result and signed-in revision link. **Export revision** downloads a snapshot for local continuation.

The [outbound workshop bridge](tools.md#outbound-workshop-bridge) requires a separate operator grant. Share only selected facts. Live printer reads are opt-in. A preparation request can queue a revision for local collection, never send it.

### Solver tools

For each job use a unique `request_id` and the full digest from `read_project`. Poll `job_status` with `project` and the returned `job_id`. Check for `completed`, compare `base_revision` with the current head and inspect the result's assumptions. Rerun after changing a dimension, load or support. A missing engine or inconclusive solve is not a pass.

**`motion`** on the hinged organizer (degrees):

```json
{"project":"hinged","base_revision":"<revision>","request_id":"lid-90","options":{"mode":"sweep","joint":"open_lid","target":90}}
```

The [slider and dynamics guide](motion.md) covers travel in mm, mass, inertia, gravity, timestep, contact response and signed force (N) or torque (N·m). Only one independent child moves.

**`stress`** on `?project=beam` (open that project in the client first and use its own revision):

```json
{"project":"beam","base_revision":"<beam revision>","request_id":"beam-load","options":{"instance":"beam","fixed_face":"-X","loaded_face":"+X","direction":"-Z","force_n":0.5,"modulus_mpa":2000,"poisson":0.3}}
```

Substitute the actual project IDs on a host. **Stress → Estimate** in the editor also shows a surface map. Expect about 0.79 mm tip deflection for the example beam. The [stress guide](stress.md) describes supported rectangular and tapered beams. The perforated hinge is unsupported. This small-strain isotropic estimate ignores layers, infill, joints, impact and creep. It isn't a load rating.

## Choose how to make it

**Printer:** Save first. **Export → 3MF** gives assembly coordinates and display colors, not AMS assignments or a plate. STEP requires solids and loses the feature history. STL flattens everything into one unitless mesh without colors. For the example 3MF, put the download in the current directory and check against independent counts:

```sh
echo '{"parts":{"tray":1,"compartment":1,"lid":1,"pin":1},"inserts":[]}' > hinged-parts.json
python3 scripts/bambu_import.py inspect hinged.3mf --expectations hinged-parts.json
```

Expect `matched`, not permission to print. Resolve bed-contact and overhang findings before proceeding. Follow the [download, correction, Studio review and guide walkthrough](claude-3d-builds.md) with this model's actual instance IDs, assembly poses, orientations, hardware and materials. Check every slot, nozzle, pause and plate. The separate retro TV dock exercise covers a missing knob and attended insert. Only the operator decides whether to send in Studio. After a re-slice, review again and regenerate instructions from the final plate.

For an oversized part, the [420 × 350 mm split test](../tests/test_bambu_prepare.py) shows why nominal 140 × 175 mm sections don't guarantee a fit on a mini. A 3 × 2 grid with 6 mm keys fails, as do 1 mm keys with a 4 mm brim. Check the actual protrusions, spacing and protected interfaces. Never shrink a measured bore just to fit the bed.

**Hand tools:** The cup and hinge have no flat pattern. For a supported example open `?project=shelf` and choose **Build**. Check two sides, one deck, six M4 positions and the cut list. **Compare local inventory** distinguishes on-hand from pending stock. Verify unknown quantities, thickness, kerf and screw length yourself. Download the tiled A4 patterns, print at 100%, check the 50 mm mark, align the sheets and dry-fit before fastening. Update the kit and replace old templates after any edit.

## Reproduce the local checks

From the checkout with the analysis and service dependencies above, install pytest in `.venv`. Browser tests use Node 22, the Playwright 1.56.1 lockfile and a disposable editor on port 18765. Neither the assistant hosts nor a physical printer participate.

```sh
.venv/bin/python -m pytest -q tests/test_builds_journey.py tests/test_builds_hosts.py tests/test_builds_tools.py
.venv/bin/python -m pytest -q tests/test_builds_motion.py tests/test_builds_stress.py
(cd tests/browser && npm ci && npx playwright install chromium && npm test)
```

Local reference: Linux, Python 3.12.14, generator `panda@1+0.15.0+8.0.2.2+4.0.0+5.2.6`, MCP SDK 2.4.0. The [journey test](../tests/test_builds_journey.py) uses authenticated clients, rejects a stale save, imports without site packages and replays the edit offline. It compares the saved geometry, four display colors, revision and findings. A separate synthetic plate test checks that prior approval doesn't travel. The [browser journey](../tests/browser/journey.spec.ts) exercises the reviewed reply without changing the seed.

Observed local history for the seed and one pin edit on that generator (use your own IDs for commands):

| Pin / bore (mm) | Revision SHA-256 |
| --- | --- |
| 3 / 3.5 | `248ea5f91a29321375d614948760323b807dcd53f53190d67fe1cc71a387f79c` |
| 3.2 / 3.7 | `3308356e44b4cea73fdfd7317870c2963ffbff200747008dd57f79b86c6cfa58` |

For the 3.2 mm edit, local per-part checks with P2S defaults (0.4 mm, PLA) flagged floating geometry on the cup and lid, overhangs on cup, lid and pin, and lid stability. **Stop here for this demo.** The editor checks parts separately, not the mini from the brief, the assembled fit or the final slice.

Independent reproduction remains outstanding. Have a second maker select their own printer and repeat the handoff. Record the date, actual client and host versions, permissions, protocol, before/after digests, findings and any fallback. Keep separate evidence for real exports, Studio version, operator review and physical measurements. Record unavailable steps as outstanding, not successful.
