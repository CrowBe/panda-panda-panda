# Printer Profiles: P2S, H2D and A1

Every script takes the target printer from `--printer`, then the plate manifest's `"printer"` key, then `$PANDA_PRINTER`, then defaults to `p2s`. `bambu_printers.py` prints the profiles the scripts use:

```bash
python3 "$SCRIPTS_ROOT/bambu_printers.py" --printer h2d
```

| | P2S (`p2s`) | H2D (`h2d`) | A1 (`a1`) |
|---|---|---|---|
| Nozzles | 1 | 2 (left = Bambu Studio extruder 1, right = extruder 2) | 1 |
| Plate | `256 x 256 mm` | `350 x 320 mm` | `256 x 256 mm` |
| Reach | whole plate, `256 mm` tall | left nozzle X `0-325`, `320 mm` tall; right nozzle X `25-350`, `325 mm` tall | whole plate, `256 mm` tall |
| Filament slots | 4 (one AMS) | 8 (two AMS units: A = 1-4, B = 5-8) | 4 (AMS lite) |
| Presets | `@BBL P2S` | `@BBL H2D` | `@BBL A1` |
| Default object position | `128, 128` | `105, 160` | `128, 128` |
| Template | `data/bambu_p2s_project_settings_template.json` | `data/bambu_h2d_project_settings_template.json` | `data/bambu_a1_project_settings_template.json` |

A packed `.3mf` records its printer, so `audit`, `bambu_cad_preview.py inspect`, and `bambu_slice_gate.py` read it from the file. Only `pack` and `bambu_preflight.py status` need to be told (and `status` detects it when the printer announces its model on the LAN).

## A1 (`a1`)

Single nozzle, AMS lite with 4 slots, `256 x 256 x 256 mm`, so every P2S rule applies; only the presets differ (`0.08mm Extra Fine`, `0.08mm High Quality`, `0.12mm Fine`, `0.12mm High Quality`, `0.16mm High Quality`, `0.16mm Optimal`, `0.20mm Standard`, `0.20mm Strength`, `0.24mm Draft`, `0.28mm Extra Draft`, all `@BBL A1`). HueForge mode defaults to `0.08mm High Quality @BBL A1`, art/functional to `0.24mm Draft @BBL A1`. The template uses the Textured PEI Plate with the Prime Tower at the back-left (`X 15, Y 206`). An AMS lite reports `state=3` (or no `state`) for seated, hand-assigned non-RFID spools and sets `tray_is_bbl_bits` for them, so on AMS lite units a seated tray with an assigned material and valid non-transparent color (outside dropout states `9`/`25`) counts as ready, and an explicitly supplied `tag_uid` is authoritative for `rfid_verified` on every printer. Hand-assigned spools report no real remaining amount (`remain=100`, `tray_weight=0`), so `--check-runway` returns `UNKNOWN_RUNWAY`: ask the user to confirm each used spool holds at least the buffered grams before sending. LAN auto-detection of the model is unverified, so set `PANDA_PRINTER=a1`. The A1 mini is a different machine and is not supported.

## H2D rules

1. **Each filament prints from one nozzle, fixed by where its spool is plumbed.** An AMS unit feeds exactly one nozzle. `bambu_preflight.py status` reports that nozzle per slot (`nozzle`, `extruder`) and per unit (`ams_units[]`). Never assume which side an AMS is on; read it.
2. **Always pack with the live AMS state.** Save `status` to a file and pass it to `pack --ams-status`. The packer then writes `filament_map_mode: Manual` with each used filament pinned to the nozzle its slot feeds, so the CLI slice and the GUI slice agree and the Send dialog can map every filament. It also copies the loaded spool colors into the plate and recomputes the per-nozzle flush volumes for them, so previews and purge amounts match the real spools. Without it the plate falls back to `Auto For Flush`, where Bambu Studio picks nozzles to minimize purging and may choose a nozzle the spool is not on; `audit` warns about this.
3. **Filament slot numbers are global.** Filament 1-4 are AMS A, 5-8 are AMS B (`A1`...`B4` in `status`). A single-slot AMS HT is numbered after the four-slot units. Use `"extruder": 5` in a manifest for B1.
4. **Keep parts inside the reach of every nozzle that prints them.** `audit` blocks an object that leaves the reach of its pinned nozzles: a plate using both nozzles must stay within X `25-325 mm` and `320 mm` tall. A part that only fits one nozzle (X below 25 or above 325, or taller than 320 mm) must have all of its filaments on that nozzle.
5. **Presets are H2D presets.** `0.08mm Extra Fine`, `0.12mm Fine`, `0.16mm Balanced Quality`, `0.16mm Standard`, `0.20mm Balanced Strength`, `0.20mm Standard`, `0.24mm Standard` (all `@BBL H2D`). HueForge mode defaults to `0.08mm Extra Fine @BBL H2D`. A manifest that names a P2S preset is mapped to the H2D preset at the same layer height and the swap is listed in `notes`.
6. **Two nozzles cut purge waste only when colors are split across them.** Swaps between filaments on different nozzles need no flush; swaps between filaments on the same AMS still do. For a 4-color HueForge tile with all four spools on one AMS, expect the same swap count as a P2S.
7. **Send dialog:** in addition to the 1-to-1 slot check, confirm each filament row shows the expected nozzle (left/right) before clicking `Send`.

## H2D commands

```bash
set -euo pipefail
SCRIPTS_ROOT="${PPP_SCRIPTS_DIR:-${PPP_HOME:-$HOME/.panda-panda-panda}/scripts}"
export PANDA_PRINTER=h2d

python3 "$SCRIPTS_ROOT/bambu_preflight.py" status > "$PPP_RUN_DIR/status.json"

python3 "$SCRIPTS_ROOT/bambu_3mf_pack.py" pack \
  --manifest "${PLATE_MANIFEST:?Set PLATE_MANIFEST JSON path}" \
  --output "${PACKED_3MF:?Set PACKED_3MF output path}" \
  --mode "${PACK_MODE:-art}" \
  --ams-status "$PPP_RUN_DIR/status.json"

python3 "$SCRIPTS_ROOT/bambu_3mf_pack.py" audit --input "$PACKED_3MF"
```

When the printer is unreachable or a spool sits on an external holder, pin nozzles by hand instead of `--ams-status`: `--filament-nozzles "1:right,2:right,5:left"` (or `"filament_nozzles": {"1": "right", "5": "left"}` in the manifest). Every filament the plate uses must be listed.

`bambu_slice_gate.py slice --check-runway` compares the nozzle each filament was sliced for against the live AMS and blocks on a mismatch or missing assignment. For standalone H2D runway checks, pass the sliced `.gcode.3mf` to `--sliced`. A `result.json` file contains gram totals but lacks the nozzle map.

## Adding a printer

Add a `PrinterProfile` to `scripts/bambu_printers.py` and a project settings template under `data/`. `tools/build_printer_template.py` regenerates a template from the official presets in a Bambu Studio source checkout.
