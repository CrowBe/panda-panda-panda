# Panda Panda Panda Workflow Playbook

Execute the section matching the requested canonical verb. Resolve `SCRIPTS_ROOT` and `PPP_RUN_DIR` via `references/host-adapter.md` first.

## 1. `doctor` — Environment and dependency check

```bash
set -euo pipefail
SCRIPTS_ROOT="${PPP_SCRIPTS_DIR:-${PPP_HOME:-$HOME/.panda-panda-panda}/scripts}"
python3 "$SCRIPTS_ROOT/bambu_preflight.py" doctor
```

- `verdict == "OK"` means `bambu` CLI, Bambu Studio CLI, and `cua-driver` are all present.
- All core `bambu_*.py` scripts (`preflight`, `3mf_pack`, `cad_preview`, `slice_gate`, `measurements`, `fit_test`, `viewer`, `guide`, `hardware`, `printers`) run on pure Python 3.9+ stdlib with zero pip dependencies.

## 2. `status` — Live printer and AMS discovery

```bash
set -euo pipefail
SCRIPTS_ROOT="${PPP_SCRIPTS_DIR:-${PPP_HOME:-$HOME/.panda-panda-panda}/scripts}"
python3 "$SCRIPTS_ROOT/bambu_preflight.py" status
```

If local LAN SSDP misses, pass `--host` or export `BAMBU_HOST`:

```bash
python3 "$SCRIPTS_ROOT/bambu_preflight.py" status --host "${BAMBU_HOST:?Set BAMBU_HOST to your printer LAN IP}"
```

Check `state`, `print_error`, and each entry in `ams_slots[]`: `label`, `hex`, `type`, `present`, `rfid_verified`, `needs_manual_assignment`, `remain_grams`, and `remain_unknown`.

Slots are numbered across every AMS unit (`A1`-`A4` = 1-4, `B1`-`B4` = 5-8). On an H2D each slot also reports the `nozzle` its AMS feeds; save the output (`> "$PPP_RUN_DIR/status.json"`) for `pack --ams-status`. If `printer.profile` is `null` (printer reached by IP without announcing its model), add `--printer h2d` or export `PANDA_PRINTER=h2d`.

## 3. `concept` — Filament-honest design visualization

1. Run `status` first so you have the exact live hex palette from `ams_slots`.
2. Check the user's local hardware drawer (`python3 "$SCRIPTS_ROOT/bambu_hardware.py" suggest --topic "<theme>"`) so you can proactively propose interactive upgrades (magnets, NFC tags, 608 bearings, LED pucks, MX clickers, bobble springs, pull-back motors) using parts they already own.
3. Read `references/design-and-cad-rules.md`.
4. Generate 2–3 visual options restricted strictly to the loaded AMS hex colors (plus Beer-Lambert `0.08 mm` HueForge optical simulations for flat relief plaques).

## 4. `build` — HueForge oil painting or CAD/mesh authoring

1. Read `references/design-and-cad-rules.md`.
2. For mating parts, use `bambu_hardware.py cad-spec --id <part_id>` for starting dimensions and local overrides. Check actual dimensions with calipers, especially when `measure_before_print` is true. Record them in `measurements.json` via `bambu_measurements.py record` and check prior clearances with `bambu_measurements.py suggest`. Test an unverified fit with a 5-step coupon before printing a large housing.
   ```bash
   python3 "$SCRIPTS_ROOT/bambu_fit_test.py" --kind bore --nominal-mm 6.0 --start-clearance 0.2 --output "$PPP_RUN_DIR/fit_coupon.stl"
   ```
3. Default to **HueForge (`0.08 mm` continuous impasto heightfield)** for detailed portraits, animals, scenes, plaques, and mezuzah art. For mechanical parts, reuse `cad_lib/` (`counterbore`, `nut_pocket`, `horizontal_hole`, `magnet_pocket`, `keyhole_hanger`, `mx_switch_cutout`, `snap_arm`, `corbel`, `grille_cutout`, `render_text_solid`, `apply_color_region`).
4. For 3D sculpted builds, enforce >= 70 mm height for detailed characters, `<= 0.12 mm` (or upright orientation) for curved faces/eyes/beaks, `>= 1.6 mm` solid white core backing, `<= 45 deg` zero-support bas-relief lofting, >= 0.60 mm flexi joints, flat-printed thin props, and non-coplanar boolean offsets.
5. Inspect drafts with `bambu_cad_preview.py inspect` (using `--views operator` or `--cut z=...` for cavities/joints), or open the interactive offline viewer with `bambu_viewer.py serve --input "$MODEL" --open`.

## 5. `pack` — Assemble, remap, and audit `.3mf`

```bash
set -euo pipefail
SCRIPTS_ROOT="${PPP_SCRIPTS_DIR:-${PPP_HOME:-$HOME/.panda-panda-panda}/scripts}"
python3 "$SCRIPTS_ROOT/bambu_3mf_pack.py" pack \
  --manifest "${PLATE_MANIFEST:?Set PLATE_MANIFEST JSON path}" \
  --output "${PACKED_3MF:?Set PACKED_3MF output path}" \
  --mode "${PACK_MODE:-art}"

python3 "$SCRIPTS_ROOT/bambu_3mf_pack.py" audit --input "$PACKED_3MF"
```

For pre-painted `.3mf` models, remap slots in one pass with:

```bash
python3 "$SCRIPTS_ROOT/bambu_3mf_pack.py" remap-paint \
  --input "${SRC_3MF:?Set SRC_3MF}" \
  --output "${OUT_3MF:?Set OUT_3MF}" \
  --map "1:3,2:4,3:2,4:1"
```

For an H2D add `--printer h2d --ams-status "$PPP_RUN_DIR/status.json"` to `pack` so each filament is pinned to the nozzle its spool is loaded on (details and manual `--filament-nozzles` fallback in `references/printers.md`). `audit` reads the printer from the `.3mf`.

Resolve all `BLOCKED` errors (and review any Arachne, coarse multi-color, or nozzle-assignment warnings) before slicing.

## 6. `slice` — Mandatory post-pack CAD receipt + CLI zero-warning gate

```bash
set -euo pipefail
SCRIPTS_ROOT="${PPP_SCRIPTS_DIR:-${PPP_HOME:-$HOME/.panda-panda-panda}/scripts}"
OUT_DIR="${SLICE_OUT_DIR:-$PPP_RUN_DIR/slice}"
mkdir -p "$OUT_DIR"

python3 "$SCRIPTS_ROOT/bambu_cad_preview.py" inspect \
  --input "${PACKED_3MF:?Set PACKED_3MF}" \
  --profile "${CAD_PROFILE:-standard}" \
  --out-png "$OUT_DIR/cad_turnaround.png" \
  --receipt "$OUT_DIR/cad-preview-receipt.json"

python3 "$SCRIPTS_ROOT/bambu_slice_gate.py" slice \
  --input "$PACKED_3MF" \
  --outputdir "$OUT_DIR" \
  --cad-receipt "$OUT_DIR/cad-preview-receipt.json" \
  --check-runway
```

Visually inspect both `$OUT_DIR/cad_turnaround.png` and `$OUT_DIR/plate_1.png` and confirm `verdict == "PROCEED"` before opening the GUI.

## 7. `print` — Clear-bed check, stealth single-instance send, and `RUNNING` confirmation

1. Confirm live `state` is `IDLE` or `FINISH` via `bambu_preflight.py status`.
2. Open the verified `.3mf` silently: `open -g -a BambuStudio "$PACKED_3MF"`.
3. Follow `references/host-adapter.md`:
   - Inspect live bed camera on `Device` tab (confirm clear PEI sheet).
   - If any required slot has `needs_manual_assignment: true`, widen window (`1580 x 900`) and assign `Bambu PLA Basic` + color in `Device` tab.
   - Click `Slice plate`, click `Print plate`, verify printer name and exact 1-to-1 AMS slot mapping in the Send dialog screenshot, then click `Send`.
4. Confirm `state == "RUNNING"` and `print_error == 0` via `bambu_preflight.py status`.
5. Automatically run the post-print animated guide check on the sent `.3mf` (passing `--manifest` whenever `PLATE_MANIFEST` is set):
   ```bash
   python3 "$SCRIPTS_ROOT/bambu_guide.py" inspect-steps \
     --input "$PACKED_3MF" \
     ${PLATE_MANIFEST:+--manifest "$PLATE_MANIFEST"}
   ```
   If `needs_guide == true` (multi-part assembly, tree supports, outer brim, standing stabilizer fins, `pause_z` inserts, or flexi joints), immediately execute Section 9 (`guide`) so the user sees the looping animated assembly/disconnect card inline right after the print starts.

## 8. `troubleshoot` — Physical and slicer recovery

Follow `references/troubleshooting.md` for AMS overloads (`0700-8006`/`8007`/`8010`), missed-RFID mapping, safe AMS 2 Pro spool swaps, hot-bed removal safety, tight flexi joints, and duplicate Bambu Studio cleanup. When the user asks how to remove standing supports, stabilizer fins, brims, or fused flexi joints, also run Section 9 (`guide`) to show the looping disconnect animation inline.

## 9. `guide` — Post-print animated assembly and disconnect guides

1. Inspect the `.3mf` (passing `--manifest` whenever available):
   ```bash
   python3 "$SCRIPTS_ROOT/bambu_guide.py" inspect-steps \
     --input "$PACKED_3MF" \
     ${PLATE_MANIFEST:+--manifest "$PLATE_MANIFEST"}
   ```
2. Preferred high-res studio GIF mode (when image generation and `ffmpeg` are available):
   - Generate a clean dark-backdrop exploded-assembly and/or standing-support disconnect studio render using `studio_prompts.assembly` / `studio_prompts.disconnect` from `inspect-steps`.
   - Animate each render into a 24fps looping HD GIF:
     ```bash
     python3 "$SCRIPTS_ROOT/bambu_guide.py" animate-studio \
       --image "$PPP_RUN_DIR/studio_exploded.jpg" \
       --mode exploded-assembly \
       --output "$PPP_RUN_DIR/assembly_guide.gif"
     ```
   - Wrap the GIF(s) and DO / AVOID callouts into T3-native interactive HTML (explicitly calling out where small dots of gel CA super glue go on flat inlays/trim strips vs dry snap-fit parts like MX switches and keycap stems):
     ```bash
     python3 "$SCRIPTS_ROOT/bambu_guide.py" render-html \
       --spec "$PPP_RUN_DIR/guide_bundle.json" \
       --out-html "$PPP_RUN_DIR/guide.html"
     ```
3. Offline zero-dependency fallback (when image generation or `ffmpeg` is unavailable):
   ```bash
   python3 "$SCRIPTS_ROOT/bambu_guide.py" render-webgl \
     --input "$PACKED_3MF" \
     ${PLATE_MANIFEST:+--manifest "$PLATE_MANIFEST"} \
     --out-html "$PPP_RUN_DIR/guide.html"
   ```
4. Display inline per `references/host-adapter.md`: call `html_preview({ path })` to verify layout and read `contentHeight`, then call `html_render({ path, title, height: contentHeight })` (or embed Markdown `![Guide](/abs/path/assembly_guide.gif)` on hosts without `html_render`).

## 10. `hardware` - Local hardware drawer and build suggestions

Keep the inventory at `${PPP_HOME:-$HOME/.panda-panda-panda}/hardware_inventory.json` out of git. A due date does not confirm delivery. Use `mark-arrived` only for parts the user has received. Use `--all-due` only when every due item arrived.

For an open magnet pocket, skip the pause. For an embedded magnet, use `cad_lib.magnet_pocket(method="embed")` with the catalog's `embed_cover_mm`. Add the cutter's Z offset to its `pause_z_mm` for the packer's `--pause-z`. Check the resulting layer in the slice preview.

```bash
set -euo pipefail
SCRIPTS_ROOT="${PPP_SCRIPTS_DIR:-${PPP_HOME:-$HOME/.panda-panda-panda}/scripts}"

# Browse built-in maker hardware catalog and CAD pocket tolerances
python3 "$SCRIPTS_ROOT/bambu_hardware.py" catalog

# Check what is currently in your local drawer (and flag due deliveries)
python3 "$SCRIPTS_ROOT/bambu_hardware.py" inventory

# Add a newly ordered or on-hand part
python3 "$SCRIPTS_ROOT/bambu_hardware.py" add --id magnets_6x3 --qty 10 --status ordered

# Mark delivered parts as on_hand once they arrive
python3 "$SCRIPTS_ROOT/bambu_hardware.py" mark-arrived --id magnets_6x3

# Check the pocket dimensions and installation method
python3 "$SCRIPTS_ROOT/bambu_hardware.py" cad-spec --id magnets_6x3

# Suggest interactive builds matching a theme from parts already on hand
python3 "$SCRIPTS_ROOT/bambu_hardware.py" suggest --topic "car"
```
