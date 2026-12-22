# From a Claude 3D Builds download to a reviewed plate

**File handoff only.** You can paste a [reviewed workshop brief](context.md) into a chat and inspect a downloaded STL or 3MF locally. Panda can't open a private [Claude 3D Build](https://support.claude.com/en/articles/19151300), fetch it from a share link, sync edits or recover the feature tree. The optional Claude Skill checks accessible single-part STLs. The local scripts below handle 3MF and multi-part preparation.

**What ran:** the original [retro TV dock generator](../examples/retro_tv_dock.py), import, revision comparison, preview, acceptance and local rechecks. This is a preparation example, **not** an Anthropic export, Studio slice, print or fit trial. Tests use local doubles for Studio and the printer. [Real export comparison and permissions](../tests/fixtures/claude/README.md), Studio results (baseline 2.9.2.62 where available) and operator evidence remain outstanding.

## Reproduce the dock without a printer

Run from the repository root in a fresh shell. Use Python 3.9+ for the scripts. The generator also needs the [optional CAD environment](../README.md#optional-3d-cad-authoring-libraries) (tested with Python 3.12 and manifold3d 4.0.0). The practice workshop below is isolated. For an installed runtime, use `S="${PPP_SCRIPTS_DIR:-${PPP_HOME:-$HOME/.panda-panda-panda}/scripts}"` **before** changing `PPP_HOME`. Examples and packaging tools run from the checkout.

```bash
S=scripts
D=out/tv-dock
export PPP_HOME="$PWD/$D/workshop"
python3 examples/retro_tv_dock.py --outdir "$D"
python3 "$S/bambu_import.py" inspect "$D/first.3mf"
```

**Without the brief:** the mesh alone can't tell you how many knobs you intended. `completeness` is `unverified`. Compare `parts.json` with the design: one dock, two identical knobs, one inert ceramic token at a 5 mm pause and one unplugged puck **after cooling**. The example uses nominal dimensions: a 48 mm puck in a 48.6 mm recess, 6 mm deep, a 6 mm cable channel and an 8 × 2 mm token. None is a measured fit or an electrical or thermal safety rating.

**With the brief:** for a real project, keep your normal `PPP_HOME`, use your actual printer and take caliper readings before design. The following optional branch uses `PUCK_MM` set to your measured diameter (30–56 mm). Skip it for the nominal demo. Check thickness, cable bend, insert dimensions, ventilation and fit separately. Only the puck diameter changes in this generator.

```bash
python3 "$S/bambu_context.py" register --alias desk --printer a1_mini --nozzle 0.4
python3 "$S/bambu_measurements.py" record --file "$D/measurements.json" \
  --name puck_diameter --mm "$PUCK_MM" --how 'Calipers across the puck'
python3 "$S/bambu_context.py" brief --target desk --project assembly --material PLA \
  --measurements "$D/measurements.json" --include filament hardware history
python3 examples/retro_tv_dock.py --outdir "$D" --measurements "$D/measurements.json"
python3 "$S/bambu_context.py" inspect --target desk --material PLA \
  --measurements "$D/measurements.json" > "$D/private.json"
```

Review the brief before sharing. Never share `private.json`. For this branch add `--workshop "$D/private.json"` to **both** `preview` commands below. This checks the protected pocket against your reading. To include loaded filament, add `--status-file status.json` from the target machine to both context reads. No printer read happens by default.

### Catch the missing knob

Run each command separately. Replace uppercase IDs with the **full** values from the preceding JSON after inspecting it. `import` saves a snapshot, even an incomplete one, not a printable job.

```bash
python3 "$S/bambu_import.py" inspect "$D/first.3mf" --expectations "$D/parts.json"
# FIRST = candidate_id above
python3 "$S/bambu_import.py" import "$D/first.3mf" --expectations "$D/parts.json" --reviewed-id FIRST
python3 "$S/bambu_prepare.py" preview FIRST "$D/settings.json"
```

Expected: `missing: {"knob": 1}`, then `BLOCKED` (exit 1), no plates. Review `correction_request` before giving it to the designer. The generator already made a revision with the missing knob. Compare it against the same expectations:

```bash
python3 "$S/bambu_import.py" inspect "$D/revised.3mf" --parent-id FIRST
# REVISED = new candidate_id. Check diff.added and completeness: matched.
python3 "$S/bambu_import.py" import "$D/revised.3mf" --parent-id FIRST --reviewed-id REVISED
python3 "$S/bambu_prepare.py" preview REVISED "$D/settings.json"
```

Expect `REVIEW`, one plate, both knobs and `assembly.verdict: OK`. Inspect the PNG under the reported `directory`, the slot plan, poses, findings and 3 mm brim. Orange PLA is requested, **not** assumed loaded. The token sits from Z = 2.12 to 4.12 mm. The 5 mm pause leaves the pocket open below its 5.36 mm roof. Verify that the sliced toolpaths pause before the first bridge over the pocket. Don't fill it with supports or bury the charger. Redesign if uncertain. To accept the preview for further review only:

```bash
# PREVIEW = preview_id, CHILD = candidate_id returned by accept
python3 "$S/bambu_prepare.py" accept REVISED PREVIEW
python3 "$S/bambu_prepare.py" show CHILD
```

**Stop here for the offline demo.** `studio` and `physical_fit` are still `pending`. Keep the original files under `PPP_HOME` intact. Acceptance rechecks the packed plates and static assembly; it does not authorize printing.

### Substitute your own download

Use the actual file from Build it or Share → Export where available. Inspect scale, instance transforms, colors, body grouping and losses against the originating view. For STL confirm a known dimension and pass e.g. `--stl-unit millimeter` on **both** inspect and import. STL doesn't carry units or colors. Unsupported paint or mixed triangle colors require a revised export. Panda ignores supplied machine commands and rebuilds plates locally.

Write your own `parts.json` with names, counts and `inserts` (empty list only for none). For repeated recipients add `instance_id` to each insert operation. Use the generated `settings.json` as a schema example, **not** as placements for another model. Supply `printer`, `nozzle_mm`, `material`, uncolored `color` and assembly `poses` keyed by every instance ID for multi-part builds. Use `assembly_steps` with `instance_id`, `do` and optional `title` and `avoid` for the actual mating parts. Only steps for instances on the selected plate appear. Spares and color bodies never imply glue. After any change preview again and accept the new IDs.

## Review and guide on a Studio machine

These are operating instructions, not recorded results. `review` requires a real zero-warning Studio CLI slice for **every** project. `--plate` selects one prepared project for this attempt, not an internal Studio index. `--device` is your local identifier, not discovery. If available, add `--status-file status.json` with saved preflight data for estimates.

```bash
python3 "$S/bambu_release.py" review CHILD --plate 1 --device desk
# ATTEMPT = attempt_id from the successful review
python3 "$S/bambu_release.py" show ATTEMPT
python3 "$S/bambu_guide.py" attempt ATTEMPT --out-html "$D/review.html"
```

Check the preview, actual toolpaths, parts, executable pauses, materials, nozzles, buffered grams, time, waste and cost. Unknown stock or cost isn't zero. If you decline, run `python3 "$S/bambu_release.py" cancel ATTEMPT`. Otherwise, **only the operator** should hand off. First verify real on-hand stock in `bambu_hardware.py inventory` and count the inserts at the machine. For the dock's IDs, only if both are present:

```bash
python3 "$S/bambu_release.py" handoff ATTEMPT --on-hand ceramic_token=1 --on-hand puck=1
```

Handoff expires the review guide. It does not send, approve or verify delivery. Open the selected `packed` or `sliced` file in Studio. A re-slice requires fresh review. Export the actual final single-plate `.gcode.3mf` separately as `final.gcode.3mf`, never over the review evidence. Before relying on instructions:

```bash
python3 "$S/bambu_guide.py" attempt ATTEMPT --final-plate final.gcode.3mf --out-html "$D/final.html"
python3 "$S/bambu_guide.py" attempt ATTEMPT --final-plate final.gcode.3mf --out-html "$D/final.html" --check
```

Open the HTML locally. WebGL shows the **original packed layout**; the instructions use the checked final archive's support/brim settings and executable pauses. Verify actual removable material in Studio. Optionally add `--video assembly.mp4` when generating to embed your matching footage instead. Panda cannot verify footage or detect changes from an open static page. Run `--check` with the latest archive after any change. A stale guide fails; regenerate only after resolving discrepancies. A missing pause or a move from 5 to 6 mm fails even if metadata says 5. To change the requirement, review new expectations, reimport and repeat preparation and review.

Only the operator decides whether to click Send after checking the final preview, clear bed, idle state, alerts, device, nozzle, slot mapping, filament margin and attended inserts. No automatic send adapter ships. If job identity is uncertain, don't retry, assume success or deduct inventory.

## Record the actual job and fit

After observing a job, replace `JOB_ID` with its unique device job identifier, not a filename. `track` rechecks the final plate and returns `entry.id` (`ENTRY` below). Manual delivery and outcomes remain **operator reports**. No polling or automatic completion takes place.

```bash
python3 "$S/bambu_log.py" track ATTEMPT --job-id JOB_ID --final-plate final.gcode.3mf
python3 "$S/bambu_log.py" update-outcome --id ENTRY --outcome started --progress 45 --hms-code 0700-8006
python3 "$S/bambu_log.py" query --printer a1_mini --material PLA
```

Use only observed percentages and codes. `recovery` includes local HMS instructions where known. Record **one** actual outcome: `canceled`, `failed`, `skipped_objects` or `success`. Add `--failure-mode` and `--fix` only for a diagnosed problem and a verified action. A canceled job cannot become successful. Repeating the same job and outcome doesn't create a second usage estimate. Totals are slice estimates, not actual consumption. These commands never deduct spools. Only for independently verified completion and known send-time mapping, use `bambu_spools.py log-usage` with `--only-manual-slots` and the same unique `--job-key` on retries.

For a successful fit test, record the starting clearance as provisional with `bambu_measurements.py record` and confirm the **tested** value, not a guess. Example with `START_MM` and `FIT_MM` supplied by the maker:

```bash
python3 "$S/bambu_log.py" update-outcome --id ENTRY --outcome success
python3 "$S/bambu_measurements.py" record --file "$D/measurements.json" --name clearance \
  --mm "$START_MM" --how 'Starting diametral gap from drawing' --provisional
python3 "$S/bambu_log.py" confirm-fit --id ENTRY --measurements "$D/measurements.json" \
  --name clearance --chosen-mm "$FIT_MM" --material PLA
python3 "$S/bambu_context.py" brief --target desk --project assembly --material PLA --include history
```

The brief matches printer **model**, nozzle and material, not individual machines. It shares recognized measurements and actions such as `added brim`, not arbitrary notes. Record the final archive digest, Studio version, actual pause, pocket and cable fit, and both knobs assembled before claiming a successful physical demonstration.
