# Panda Panda Panda

**Design and print parts on your Bambu Lab printer with the filament and hardware you already have.**

“Can I fit this organizer on my A1 mini and use the magnets in my drawer?” Panda is an open-source 3D printing assistant that helps you check the fit before you print. You can work on the same Panda project with ChatGPT, Claude or Gemini.

## Try Panda Builds in v1.1.0

- [Give any chat a workshop brief](https://github.com/mvanhorn/panda-panda-panda/blob/v1.1.0/docs/context.md). Choose which printer limits, spool colors, hardware and measurements to share. Paste the brief into your chat. No installation required.
- [Edit a hinged organizer](https://github.com/mvanhorn/panda-panda-panda/blob/v1.1.0/docs/builds.md#try-the-hinged-organizer). Select the hinge pin in Panda’s browser editor and copy a request to change its diameter into your chat. Paste the reply back into Panda to preview the change before saving.
- [Check an STL or 3MF before printing](https://github.com/mvanhorn/panda-panda-panda/blob/v1.1.0/docs/claude-3d-builds.md). Compare the model with your printer limits and parts list before sending it to Bambu Studio. For Claude 3D Builds, Panda reads exported files and can’t sync private project history.

[Get Panda Builds v1.1.0](https://github.com/mvanhorn/panda-panda-panda/releases/tag/v1.1.0) · [Optional MCP connectors](https://github.com/mvanhorn/panda-panda-panda/blob/v1.1.0/docs/connectors.md) · [Claude Skill for single-part STL checks (ZIP)](https://github.com/mvanhorn/panda-panda-panda/releases/download/v1.1.0/panda-context.zip)

The examples use local models and simulated chat connections. We haven’t verified live assistant integrations, a real Claude export, a Bambu Studio round trip or physical fit.

## Print with the local skill

You describe what you want to make - a custom clicker plaque of your dog, a Gridfinity drawer organizer, a multi-color toy with embedded magnets, or a photo turned into a textured filament painting - and Panda Panda Panda handles the whole loop from idea to physical object:

- Checks what filament colors are actually loaded in your AMS (and what is sitting on your shelf)
- Designs the 3D model or HueForge relief and shows you a realistic preview before slicing
- Runs automated FDM printability checks (watertight mesh, overhangs, thin walls, warp risk, cutter-corner keepout) and picks the best print orientation
- Auto-arranges parts on the bed with real material presets (temps, speeds, cooling fans) across 12 Bambu Lab printers
- Slices headlessly through Bambu Studio with zero warnings, calculates purge waste and dollar cost, and checks you have enough filament left on the spool
- Hands the checked plate to you for final review and manual Send in Bambu Studio
- Builds an animated assembly, insert or support-removal guide for the selected plate
- Decodes cryptic Bambu HMS error codes, checks AMS humidity, and logs past prints so it remembers what worked and what failed

> Wondering why it's called Panda Panda Panda? Listen to [this song](https://www.youtube.com/watch?v=E5ONTXHS2mM). 🐼

## The one rule

When my family got a 3D printer, I immediately made one rule: no printing anything basic and boring. Everything we print has to be creative, interesting, unique, and something no one else has ever printed before.

If we want to print Sonic the Hedgehog, it has to be in a creative way - so the first Sonic we printed was holding a lacrosse stick, which my son Kane plays.

## See it in action

### 1. One-shotted multi-color hardware build ("BOOP FOR GOOD LUCK")

A real example we one-shotted with this skill: a 4-spool HueForge ("oil painting") wall plaque of our golden retriever Miso with a sculpted 3D nose button mounted on a clicky mechanical keyboard switch:

<p align="center">
  <img src="assets/boop-clicker-demo.gif" alt="One-shotted Miso Boop for Good Luck 3D-printed clicker plaque demo" width="380" />
</p>

### 2. Automatic stop-motion assembly guides

When you print a multi-part build, Panda Panda Panda doesn't stop once the printer starts. It inspects the `.3mf` you just sent and builds a locked-camera stop-motion assembly video (showing tabletop orientation, exact glue dot placement, piece drops, and dry-fit checks):

<p align="center">
  <img src="assets/doghouse-stopmotion-guide.gif" alt="Real-life locked-camera stop-motion assembly guide for a 5-piece 3D-printed doghouse and articulated puppy" width="680" />
</p>

<p align="center">
  <img src="assets/bcst-assembly-guide.gif" alt="Looping animated studio guide showing 5-part BCST Swim Fast clicker plaque assembly" width="680" />
</p>

### 3. Automatic support and stabilizer-fin removal guides

Prints with tree supports, brims, or standing stabilizer fins get a looping disconnect guide showing which way to fold and snap away supports without breaking thin parts:

<p align="center">
  <img src="assets/disconnect-supports-guide.gif" alt="Looping animated studio guide showing how to fold away standing stabilizer fins and tree supports without damaging thin parts" width="680" />
</p>

## Start in 2 minutes

Follow the steps below to install the local skill for Claude Code or Codex. For the browser editor, follow the [Panda Builds setup guide](docs/builds.md#run-the-local-editor).

### 1. Clone and install the skill

```bash
git clone https://github.com/mvanhorn/panda-panda-panda.git
cd panda-panda-panda
./install.sh
```

`install.sh` copies the scripts, `cad_lib/`, Builds editor, native examples, requirements files and official Bambu Studio printer templates into `~/.panda-panda-panda/` (or `PPP_HOME`). It installs the `panda-panda-panda` agent skill for Claude Code (`~/.claude/skills/panda-panda-panda`) and Codex (`~/.codex/skills/panda-panda-panda`, if present).

The core scripts use the Python 3.9+ standard library. The installer doesn't install the [optional Python 3.12 editor, service or solver dependencies](docs/builds.md#run-the-local-editor) or start a service.

### 2. Tell it which Bambu printer you have and check your setup

The toolkit defaults to the P2S. If you have any of the other 11 supported Bambu Lab printers (`x1c`, `x1e`, `p1s`, `p1p`, `a1`, `a1_mini`, `h2s`, `h2d`, `h2d_pro`, `h2c`, `x2d`), set `PANDA_PRINTER` in your shell profile (or just mention your printer when prompting):

```bash
export PANDA_PRINTER=p1s   # p2s, x1c, x1e, p1s, p1p, a1, a1_mini, h2s, h2d, h2d_pro, h2c, or x2d
python3 scripts/bambu_preflight.py doctor
```

`doctor` checks three core binaries (`bambu_studio`, `bambu_cli`, and `cua_driver`). When all three are installed, it prints `"verdict": "OK"` and exits `0`. If one is missing on a partial setup, it prints `"verdict": "MISSING_CORE"` (exit code `1`) and lists what is missing in `missing_core`, and you can still use every part of the toolkit that does not depend on the missing binary:

- `bambu_studio` is needed for headless CLI slicing (`bambu_slice_gate.py slice`).
- `bambu_cli` is needed for live LAN printer status, AMS slot/humidity reads, and runway checks (`status`, `runway`, `--live`). Offline packing, auditing, CAD inspection, orientation scoring, and local inventory work without it.
- `cua_driver` (macOS) is an optional GUI tool. It isn't required for manual Studio handoff and can't prove which slice reached a printer.

See [Requirements](#requirements) for install links and optional CAD/media tools.

### 3. Try your first prompt

Open Claude Code or Codex and ask for something real:

- `"Check what filament colors are loaded in my AMS right now"`
- `"Turn this photo of my dog into a 4-color HueForge wall plaque using the spools I own"`
- `"Build a 2x3 Gridfinity bin for my calipers in PETG-HF and auto-arrange it for my P1S"`
- `"Design a fridge magnet holder using the 6x3 magnets in my hardware drawer"`
- `"My printer paused with error 0700-8006 - what happened and how do I fix it without snapping the filament?"`

### Share a workshop brief in Claude, ChatGPT or Gemini

See [the chat walkthrough and Claude Skill upload instructions](docs/context.md). To build the optional offline STL checker ZIP from the repository root, run `python3 tools/package_context.py`. Upload only `dist/panda-context.zip`, not your workshop files.

In Claude Code or Codex, ask: **“Preview an offline workshop brief for a two-piece case. Include filament and hardware only. Ask me about missing measurements.”** For a regular chat, run the preview locally and paste only the reviewed Markdown into your first message. Nothing is uploaded automatically. This is a text handoff, not access to Claude's 3D Builds files or your printer.

Register your printer once with a local nickname, then preview as often as you like. Registration records a preference, not an observation. The brief never assumes you own the default printer.

```bash
SCRIPTS="${PPP_SCRIPTS_DIR:-${PPP_HOME:-$HOME/.panda-panda-panda}/scripts}"
python3 "$SCRIPTS/bambu_context.py" register --alias desk --printer a1_mini --nozzle 0.4
python3 "$SCRIPTS/bambu_context.py" brief --target desk --project assembly --include filament hardware
```

- Without `--include`, the preview omits inventory and history. Pick `part`, `assembly` or `relief` for `--project`. Add `--measurements measurements.json` for recognized dimensions such as `magnet_diameter`, `magnet_thickness` and `magnet_clearance`. Add `history` to `--include` with `--material PLA` for matching calibrated fits and recognized logged fixes such as `added brim`. Custom names and free-form notes stay local.
- To see loaded colors, supply `--status-file status.json` from the selected machine, or request a printer read explicitly with `--live`. Without either, loaded spools are unknown. A quantity observed before today's UTC date is marked stale; recheck stale and undated amounts. After a swap, update the status file before refreshing.
- Add `--json` for a machine-readable preview. Add `--save my-brief` to review first, then type `save` to create a **new** folder containing `brief.md` and matching `brief.json`, `copy` to print the reviewed text for copying, `refresh` to reread, or `cancel` to write nothing. Spool and part IDs apply only to that snapshot. Never share `inspect`, status files or raw ledgers. **Shared copies cannot be recalled.**

#### Offline A1 mini example

Run this example after installation. It uses a separate sample workshop and a simulated status file, not your inventory. Type `save` at the prompt.

```bash
(
  set -e
  SCRIPTS="${PPP_SCRIPTS_DIR:-${PPP_HOME:-$HOME/.panda-panda-panda}/scripts}"
  PPP_HOME=$(mktemp -d)
  export PPP_HOME
  python3 "$SCRIPTS/bambu_context.py" register --alias mini --printer a1_mini --nozzle 0.4 >/dev/null
  python3 "$SCRIPTS/bambu_spools.py" add --id cream --name Cream --hex '#FFFDD0' --material PLA --qty 1 >/dev/null
  python3 "$SCRIPTS/bambu_hardware.py" add --id magnets_6x3 --qty 4 --status ordered >/dev/null
  echo '{"printer":{"model":"N1"},"ams_slots":[{"present":true,"type":"PLA","hex":"#FF9016","rfid_verified":true,"remain_grams":124}]}' > "$PPP_HOME/status.json"
  python3 "$SCRIPTS/bambu_context.py" brief --target mini --project assembly --material PLA \
    --status-file "$PPP_HOME/status.json" --include filament hardware --save mini-brief
)
```

Paste `mini-brief/brief.md` with: **“Design a two-piece case with a removable magnetic lid. What do you need to measure before sizing the pockets?”** Check for a 180 × 180 × 180 mm build volume, orange PLA loaded (124 g, age unknown), cream PLA on the shelf and four magnets **on order**, not on hand. Ask for measured magnet diameter and thickness rather than trusting the nominal size.

For a multi-part build, list every piece and count repeated parts. Locate matching holes and pegs from the same reference edge. Keep pockets at actual size when scaling the body. Check each oriented piece with its tabs and brim, then check the assembled fit, lid travel and access for tools. Print a small fit coupon first. Mark magnet polarity, plan insertion before closing a cavity and dry-fit everything before gluing.

### What you can ask it to do

| Ask about... | Skill verb | What it does |
|---|---|---|
| Workshop brief | `brief` | Previews selected constraints for a design chat without sending them anywhere |
| Live printer & spools | `status` | Reads loaded AMS colors, remaining grams, missed-RFID bays, humidity, and active HMS errors |
| Ideas & previews | `concept` | Proposes creative prints using only colors you actually own (AMS + shelf) with realistic previews |
| Designing 3D parts | `build` | Builds HueForge reliefs or parametric CAD parts (Gridfinity, Multiboard, magnets, switches, joints) |
| Bed layout & materials | `pack` | Auto-arranges parts on the plate, applies 18 real material profiles, sets `--pause-z`, and audits spacing |
| Pre-print safety check | `slice` | Runs FDM physics checks, renders multi-angle PNGs, slices with zero warnings, checks cost and filament runway |
| Printer handoff | `print` | Reviews the plate and insert counts. The operator checks the bed and AMS mapping and sends manually. |
| Post-print help | `guide` | Generates stop-motion assembly videos, support-removal GIFs, or offline 60fps WebGL2 guides |
| Parts you have on hand | `hardware` | Tracks magnets, bearings, NFC tags, LED pucks, and motors in your local drawer and suggests builds |
| Spools on your shelf | `spools` | Tracks off-printer spools, plans minimum AMS swaps (dual-nozzle aware), and flags low spools |
| Past prints & fixes | `log` | Logs verified prints, failures, and fixes locally so the agent remembers what worked |
| Jams & error codes | `troubleshoot` | Decodes HMS / `print_error` codes, plans safe drying cycles, and walks through physical recovery |
| Setup check | `doctor` | Verifies Bambu Studio CLI, `bambu` LAN CLI, `cua-driver`, `ffmpeg`, and optional CAD libraries |

## How the pipeline works

AI-generated 3D prints fail in predictable ways: tiny figurines smear into confetti, single-view 2D photo projections wreck faces, `0.24 mm` horizontal layers turn eyes into bullseye rings, thin white shells turn pink over red cores, ABS prints with PLA cooling fans, missed-RFID AMS slots print the wrong color, and absolute CLI `--export-3mf` paths drop sliced archives.

Panda Panda Panda turns those failures into automated checks before filament leaves the spool:

```text
1. Live AMS, spools & drawer ->   2. Build (HueForge or CAD)
   bambu_preflight.py                examples/ & cad_lib/ (incl. modular.py)
   bambu_hms.py                      bambu_fit_test.py
   bambu_spools.py + hardware        bambu_measurements.py
            |                                 |
            v                                 v
4. Review, guide & remember  <-   3. Orient, pack, lint & slice
   bambu_release.py + Studio         bambu_3mf_pack.py (--auto-arrange, 18 materials)
   bambu_guide.py                    bambu_cad_preview.py (orient, FDM physics checks)
   bambu_log.py                      bambu_viewer.py + bambu_slice_gate.py
```

### Live AMS discovery, HMS decoding, and wet-filament checks

`bambu_preflight.py` reads loaded spool colors, remaining grams, AMS humidity/temperature telemetry, active `hms` / `print_error` alerts, and raw `tray_exist_bits` and `tray_is_bbl_bits` from the printer over LAN. Physically seated non-RFID or missed-RFID spools are flagged as `needs_manual_assignment` instead of treated as empty slots, so they do not get mapped onto the wrong color in the Send dialog.

`bambu_hms.py` separates Bambu's 16-hex `device_hms` alerts from 8-hex `device_error` (`print_error`) codes, reads your local Bambu Studio `hms_en_*.json` catalog first with an offline catalog and recovery runbooks, flags humid AMS bays for hygroscopic filaments (PETG, TPU, ABS, ASA, PC, PA), and generates hardware-safe active-AMS or enclosed-bed drying plans (never recommending enclosed bed drying on open-frame A1, A1 mini, or P1P printers).

### HueForge ("oil painting") reliefs and multi-body CAD

For portraits, animals, scenes, and plaques, the default workflow builds continuous `0.08 mm` heightfields (`0.40 mm` nozzle pitch, `UnsharpMask` micro-contrast, and Beer-Lambert optical Transmission Distance blending) and Z-staggered selective HueForge layers that render 7+ painterly shades from 4 AMS spools in about 14 swaps.

For functional parts and assemblies, `cad_lib/` provides composable `manifold3d` primitives built around real FDM constraints: sacrificial-bridge counterbores, hex nut pockets, roofed horizontal holes, press-fit and embedded magnet pockets, wall keyholes, Cherry MX switch cutouts, strain-checked snap arms, 45-degree corbels, tilted bed stances, raised/engraved/flush lettering, hex and slot grilles, non-coplanar multi-color region splits, Gridfinity baseplates and bins (`42 mm / 7 mm Z` spec), Multiboard snaps and tile mounts (`25 mm` pitch), and `scaled_with_preserved_hardware()` to scale a body up or down while keeping magnet and screw cavities at exact 1:1 size with recalculated pause heights.

### FDM physics linting, orientation scoring, cross-sections, and local WebGL viewer

`bambu_cad_preview.py` inspects `.3mf`, `.stl`, and `.npz` meshes in pure stdlib across 13 geometric and printability checks: watertightness and non-manifold edges (`mesh`), disconnected stray solids (`solids`), build volume (`build_volume`), X1/P1 cutter-corner keepout (`bed_exclude_zone`), bed clipping (`bed_clip`), floating regions (`floating`), steep overhangs past 45 degrees (`overhang`), thin walls via spatial-grid raycasting (`min_wall`), unsupported counterbore roofs (`hole_ceiling`), material-scaled warp risk (`warp_risk`), tipping balance (`stability`), skinny vertical spikes (`pin`), and the nozzle-scaled detailed-character height floor (`character_scale`), plus hardware height/profile caps and multi-part `assemble-check` collision/occlusion verification.

`bambu_cad_preview.py orient` evaluates canonical axis rotations plus the largest planar faces of a mesh by overhang area, bed contact, aspect stability, height, and target printer build volume, returning an orthonormal 3x3 rotation matrix and XYZ Euler angles (including +90 deg Z rotation when a flat part only fits swapped on rectangular beds like H2S).

Every inspection renders depth-tested, crease-stroked PNGs (4-angle turnaround, operator views including underside, 6-panel full view, or `--cut AXIS=MM` cross-sections) and writes a SHA-256 `cad-preview-receipt.json` tied to the exact `.3mf` file. `bambu_viewer.py` serves an offline localhost WebGL2 workbench with real AMS filament colors, an interactive clipping-plane slider, clickable 3D finding pins, and auto-generated parameter controls that rebuild parametric Python scripts live.

### Measurement provenance and stepped tolerance coupons

`bambu_measurements.py` ships ISO metric fastener tables (`M2` through `M8`), printed fit clearances, and proven hardware specs (`cherry_mx`, `magnet_6x3`, wall keyholes). It tracks every project dimension in `measurements.json` with how it was obtained (caliper reading, datasheet, or fit test) and stores confirmed results in an empirical `(printer, material, nozzle)` history so later projects start from calibrated clearances.

When a tight fit matters, `bambu_fit_test.py` generates a pure-stdlib binary STL of a 5-step labeled bore, slot, or peg tolerance coupon (scaled to `--nozzle`). You print it in about 10 minutes, try the mating part across the five steps, and feed the winning clearance back into `bambu_measurements.py confirm`.

### Auto-arranged `.3mf` packing, 18 material presets, zero-warning CLI slicing, and print memory

`bambu_3mf_pack.py` packages STL and NPZ parts using official Bambu Studio 2.9 presets across 12 supported printers, `--mode art|functional|hueforge`, 18 verified `--material` presets (temperatures, densities, max volumetric speeds, flow ratios, costs, and cooling fan speeds applied with per-key template strides), deterministic 2D `--auto-arrange` / `auto-layout` (dodging grown prime towers and X1/P1 cutter corners, preserving dual-nozzle shared reach, reporting multi-plate splits on overflow, stripping stale slice files, and auditing before atomic replace), automatic `5 mm` outer brim escalation when `warp_risk` or `stability` fires, repeatable `--pause-z` hardware pauses (`M400 U1`), 0.2 mm abrasive nozzle blocking, open-frame enclosure warnings, parent `<object>` extruder metadata, single-pass `paint_color` remapping, and `flush_multiplier` floors.

`bambu_slice_gate.py` normalizes `--export-3mf` to a bare relative filename so Bambu Studio CLI does not drop the output, checks `return_code == 0` and empty `warning_message`, verifies the SHA-256 CAD receipt, parses real print time and filament grams from `Metadata/slice_info.config`, extracts `plate_1.png`, maps every object's `identify_id` and `pick_id` bounding box for mid-print Skip Objects, streams `plate_<N>.gcode` line-by-line for model vs flush/prime-tower waste grams and reconciled per-slot USD cost, and checks live AMS runway with a 15% safety buffer.

`bambu_log.py` keeps local history at `~/.panda-panda-panda/print_log.json`. A `PROCEED` verdict checks the slice, not delivery. Use `track` to link a job to its final plate, `update-outcome` for progress, HMS recovery and outcomes, and `confirm-fit` after a physical test.

### Operator review in Bambu Studio

For imported designs, follow [the import, preview, acceptance and release walkthrough](docs/claude-3d-builds.md). Check the final slice, pauses, device, idle state, alerts, empty bed, nozzle, AMS mapping and filament margin yourself. Only the operator clicks Send. After a re-slice, check the new archive and regenerate the guide with `bambu_guide.py attempt` rather than relying on the earlier instructions.

### Animated post-print assembly and disconnect guides

Right after a print starts, `bambu_guide.py` inspects the sent `.3mf` for multi-part assembly steps, mid-print `--pause-z` hardware inserts, tree supports, outer brims, standing stabilizer fins, or print-in-place flexi joints (see the real GIF examples in [See it in action](#see-it-in-action) above):

- For multi-part assemblies, the standard workflow builds a high-density, locked-camera real-life stop-motion MP4 (`build-stopmotion`) from pure image-generated studio photos + `ffmpeg` (showing gravity-clamped tabletop orientations, spaced 2 mm centered gel CA glue dots vs flood lines, piece drops, and dry-fit checks) and wraps it in an interactive HTML5 `<video>` card (`render-html --embed-base64`) with `0.5x/1x/1.5x` speed, live synced step captions, clickable chapters, and technique cards.
- For disconnect-only prints (standing stabilizer fins, tree supports, brims), `animate-studio` turns a single studio render into a 24fps looping HD GIF.
- When running offline without image generation or `ffmpeg`, `render-webgl` builds a zero-dependency 60fps WebGL2 3D HTML fallback directly from the `.3mf`.

### Hardware drawer

Ask for car ideas and the skill checks your drawer. With 608 bearings it can suggest a ramp racer. With a pull-back motor it can suggest a reusable chassis with swappable shells.

`bambu_hardware.py` saves your inventory locally in `~/.panda-panda-panda/hardware_inventory.json`. Suggestions use parts on hand. Add `--include-ordered` to plan around deliveries. An expected delivery date alone never marks a part as received.

The catalog gives starting dimensions. Measure the parts you received and test the fit before a long print. Save measured overrides with `add --cad-spec`.

| Part | Concept illustration | Design notes |
|---|---|---|
| 6x3 and 8x3 mm disc magnets | <img src="assets/hardware/1-magnets.jpg" alt="Magnet pockets on the back of a fridge slider" width="420" /> | Use a 6.2 or 8.2 mm diameter pocket, 3.15 mm deep. For embedded magnets, leave a 0.60 mm cover and set `--pause-z` to the cavity's top in the model. Open pockets need no pause. |
| 25 mm NTAG215 NFC stickers | <img src="assets/hardware/2-nfc-tags.jpg" alt="Phone scanning a tag inside a figure base" width="420" /> | A 26 mm pocket, 0.8 mm deep, fits the example sticker. Test the phone shortcut before sealing the tag inside the base. |
| 608-2RS bearings | <img src="assets/hardware/3-bearings-608.jpg" alt="Bearings and a printed spinner" width="420" /> | Try a 22.15 mm bore and a 7.85 mm axle pin for a spinner or turntable. |
| USB LED pucks | <img src="assets/hardware/4-led-pucks.jpg" alt="USB light and a backlit dog portrait" width="420" /> | The example nightlight uses a 60.2 mm socket and a 6.5 mm cord notch. Check the puck diameter and cable exit first. |
| Motors and springs | <img src="assets/hardware/5-windup-springs.jpg" alt="Wind-up kart and a dog bobblehead" width="420" /> | Measure the motor housing and axle position before designing a car. For a bobblehead with a 25.4 mm spring base, try a 26 mm socket. |

```bash
# Browse parts and check your drawer
python3 scripts/bambu_hardware.py catalog
python3 scripts/bambu_hardware.py inventory

# Record the bearings you have and a motor on order
python3 scripts/bambu_hardware.py add --id 608 --qty 4
python3 scripts/bambu_hardware.py add --id pullback_motor_technic --qty 1 --status ordered
python3 scripts/bambu_hardware.py suggest --topic cars

# After the motor arrives, check the dimensions and try the same search
python3 scripts/bambu_hardware.py mark-arrived --id pullback_motor_technic
python3 scripts/bambu_hardware.py cad-spec --id pullback_motor_technic
python3 scripts/bambu_hardware.py suggest --topic cars
```

### Filament spool shelf inventory

Bambu Studio and Bambu Handy only know the 4 (or 8) spools currently seated in your AMS; once you unload a spool back to a shelf, the official apps stop tracking it. `bambu_spools.py` keeps your full owned filament stash locally in `~/.panda-panda-panda/spool_inventory.json` (never committed to git) with built-in official Bambu filament codes and hex values (including PLA, PETG, PETG Translucent, ABS, ASA, TPU 95A HF, TPU for AMS, PLA-CF, PETG-CF, and Support for PLA), live AMS sync, and a minimum-swap planner that is dual-nozzle aware on H2D, H2D Pro, and H2C printers.

```bash
# Add owned spools by Bambu 5-digit code (auto-fills color name, hex, material) or custom hex
python3 scripts/bambu_spools.py add --code 10501 --qty 1
python3 scripts/bambu_spools.py add --code 10301 --qty 1

# Sync currently loaded AMS spools (captures RFID colors and remaining grams without erasing shelf spools)
python3 scripts/bambu_spools.py sync-ams --live

# See your full creative palette (loaded AMS slots + shelf spools ready for a 30-second swap)
python3 scripts/bambu_spools.py palette --live

# Plan the minimum AMS swaps for a desired 4-color concept (dual-nozzle aware on H2D/H2C)
python3 scripts/bambu_spools.py plan-swaps --live --colors "Jade White,Red,Bambu Green,Pumpkin Orange"

# Check low/critical/suspect-low/unknown spools and print a deduplicated reorder list
python3 scripts/bambu_spools.py low --live

# Emit actionable reorder, RFID/roller-dropout, and bay-mismatch alerts (add --notify for macOS notification)
python3 scripts/bambu_spools.py alerts --live

# Pin an AMS bay to the real physical spool if RFID drops out or touchscreen color is wrong (auto-clears on a new verified RFID tag)
python3 scripts/bambu_spools.py pin-slot --slot A4 --id 10301 --notes "Touchscreen mis-colored; physical spool is Pumpkin Orange"

# Reconcile historical Bambu snapshots for RFID UUIDs, repeated roller dropouts, and suspect-low alerts
python3 scripts/bambu_spools.py reconcile-history

# Deduct filament usage from a sliced .gcode.3mf (or manually with --id + --grams)
python3 scripts/bambu_spools.py log-usage --from-3mf out/slice/plate.gcode.3mf --ams-status out/status.json

# Decode Bambu HMS / print_error codes with recovery runbooks, or plan AMS/bed drying
python3 scripts/bambu_hms.py decode 0700-8006
python3 scripts/bambu_hms.py inspect-status --status-file out/status.json
python3 scripts/bambu_hms.py drying-plan --material petg --ams-type ams_2_pro --printer p2s

# Record a verified print, log outcomes/fixes, and query local print history
python3 scripts/bambu_log.py record --from-3mf out/slice/plate.gcode.3mf --slice-verdict out/slice/slice-gate-verdict.json
python3 scripts/bambu_log.py update-outcome --id <entry-id> --outcome failed --failure-mode adhesion_lift --fix "5mm outer brim"
python3 scripts/bambu_log.py stats
```

## Requirements

### Core requirements

| Dependency | Purpose | Where to get it |
|---|---|---|
| Bambu Lab Printer + AMS | Built on P2S + AMS 2 Pro; bundled official profiles for P2S, X1C, X1E, P1S, P1P, A1, A1 mini, H2S, H2D, H2D Pro, and H2C (`--printer <key>`) | [bambulab.com](https://bambulab.com) |
| Bambu CLI (from Printing Press) | Local LAN MQTT/FTPS printer telemetry, live AMS slot colors and grams, and runway checks | [mvanhorn/printing-press-library](https://github.com/mvanhorn/printing-press-library) (`bambu` / `bambu-pp-cli`) |
| Bambu Studio | Desktop slicer and headless CLI (`--slice 0 --export-3mf`) | [bambulab.com/en/download/studio](https://bambulab.com/en/download/studio) |
| Python 3.9+ | Runs all core scripts (`scripts/bambu_*.py`) with zero pip dependencies | System Python or Homebrew |
| `cua-driver` (macOS, optional) | GUI tooling detected by `doctor`; not required to prepare or review plates | `cua-driver` CLI |

### Optional 3D CAD authoring libraries

Install these only if you run `cad_lib/`, `examples/`, or write custom parametric CAD and HueForge scripts in Python:

```bash
python3 -m venv .venv3d
source .venv3d/bin/activate
pip install -r requirements-cad.txt
```

See [requirements-cad.txt](requirements-cad.txt) (`numpy`, `Pillow`, `scipy`, `scikit-image`, `shapely`, `trimesh`, `manifold3d`).

## Manual CLI walkthrough

If you prefer running the individual scripts directly from the terminal (or wiring them into your own automation):

```bash
# 1. Inspect live printer, AMS spools, humidity, and any active HMS errors
python3 scripts/bambu_preflight.py status
# Optional LAN IP fallback if local SSDP misses:
BAMBU_HOST=<your-printer-lan-ip> python3 scripts/bambu_preflight.py status

# 2. Pack from a JSON manifest (mode, real material preset, auto-arrange, and hardware pause heights)
python3 scripts/bambu_3mf_pack.py pack \
  --manifest plate_manifest.json \
  --mode functional \
  --material petg-hf \
  --auto-arrange \
  --pause-z 6.4 \
  --output out/plate.3mf

# 2b. Or auto-arrange an existing .3mf in XY (audited before atomic replace)
python3 scripts/bambu_3mf_pack.py auto-layout --input out/plate.3mf --output out/plate.3mf

# 3. Audit presets, parent extruders, flush floor, Prime Tower, material safety gates, and >=6mm spacing
python3 scripts/bambu_3mf_pack.py audit --input out/plate.3mf

# 4. Score print orientations or run all FDM physics checks, render PNG preview, and bind a SHA-256 receipt
python3 scripts/bambu_cad_preview.py orient --input out/part.stl --printer p1s
python3 scripts/bambu_cad_preview.py inspect \
  --input out/plate.3mf \
  --profile standard \
  --material petg-hf \
  --views operator \
  --out-png out/cad_operator.png \
  --receipt out/cad-preview-receipt.json

# 5. Run zero-warning Bambu Studio CLI slice, waste/cost math, skip-object map, and live AMS runway check
python3 scripts/bambu_slice_gate.py slice \
  --input out/plate.3mf \
  --outputdir out/slice \
  --cad-receipt out/cad-preview-receipt.json \
  --check-runway
```

## Printer support

The scripts default to the P2S. Pick another printer with `--printer`, a `"printer"` key in the plate manifest, or `export PANDA_PRINTER=h2d`. `python3 scripts/bambu_printers.py` lists each profile's plate size, nozzle reach, and presets.

| Printer | Key | Plate | Nozzles | Nozzle sizes | AMS slots | Status |
|---|---|---|---|---|---|---|
| Bambu Lab P2S | `p2s` (default) | `256 x 256 x 256 mm` | 1 | 0.4 | up to 20 (4 AMS 2 Pro + 4 AMS HT) + 1 external | Print-tested |
| Bambu Lab X1 Carbon | `x1c` | `256 x 256 x 250 mm` (cutter keepout `X 0-18, Y 0-28`) | 1 | 0.4 | up to 20 (4 AMS / AMS 2 Pro + 4 AMS HT) + 1 external | Unit-tested and CLI-sliced with Bambu Studio 2.9.2.62 |
| Bambu Lab X1E | `x1e` | `256 x 256 x 250 mm` (cutter keepout `X 0-18, Y 0-28`) | 1 | 0.4 | up to 20 (4 AMS / AMS 2 Pro + 4 AMS HT) + 1 external | Unit-tested and CLI-sliced with Bambu Studio 2.9.2.62 |
| Bambu Lab P1S | `p1s` | `256 x 256 x 250 mm` (cutter keepout `X 0-18, Y 0-28`) | 1 | 0.4 | up to 20 (4 AMS / AMS 2 Pro + 4 AMS HT) + 1 external | Unit-tested and CLI-sliced with Bambu Studio 2.9.2.62 |
| Bambu Lab P1P | `p1p` | `256 x 256 x 250 mm` (cutter keepout `X 0-18, Y 0-28`) | 1 | 0.4 | up to 20 (4 AMS / AMS 2 Pro + 4 AMS HT) + 1 external | Unit-tested and CLI-sliced with Bambu Studio 2.9.2.62 |
| Bambu Lab A1 | `a1` | `256 x 256 x 256 mm` | 1 | 0.4 | 4 (one AMS lite) + 1 external | Unit-tested; CLI-sliced zero-warning and runway-checked against a live A1 (hand-assigned non-RFID spools) |
| Bambu Lab A1 mini | `a1_mini` (`a1mini`) | `180 x 180 x 180 mm` | 1 | 0.4 | 4 (one AMS lite) + 1 external | Unit-tested and CLI-sliced with Bambu Studio 2.9.2.62 |
| Bambu Lab H2S | `h2s` | `340 x 320 x 340 mm` | 1 | 0.4 | up to 20 (4 AMS 2 Pro + 4 AMS HT) + 1 external | Unit-tested and CLI-sliced with Bambu Studio 2.9.2.62 |
| Bambu Lab H2D | `h2d` | `350 x 320 x 325 mm` | 2 | 0.4 | up to 24 (4 AMS 2 Pro + 8 AMS HT) + 2 external | Unit-tested and sliced with the Bambu Studio 2.9.2.62 CLI; not yet printed on a physical H2D |
| Bambu Lab H2D Pro | `h2d_pro` (`h2dpro`) | `350 x 320 x 325 mm` | 2 | 0.4 | up to 24 (4 AMS 2 Pro + 8 AMS HT) + 2 external | Unit-tested and CLI-sliced with Bambu Studio 2.9.2.62 |
| Bambu Lab H2C | `h2c` | `330 x 320 x 325 mm` | 2 (right nozzle swaps between up to 6 Vortek hotends) | 0.2, 0.4, 0.6, 0.8 | up to 24 (4 AMS 2 Pro + 8 AMS HT) + 2 external | Unit-tested and sliced with the Bambu Studio 2.9.2.62 CLI (Linux and macOS); printed on a real H2C (2 x AMS 2 Pro on the right, external spool on the left, mixed Vortek rack) |
| Bambu Lab X2D | `x2d` | `256 x 256 x 260 mm` | 2 (main `X 0-256`, `Z 260`; auxiliary `X 20.5-256`, `Z 256`) | 0.2, 0.4, 0.6, 0.8 | up to 24 (4 AMS 2 Pro + 8 AMS HT) + 2 external | Unit-tested and CLI-sliced with Bambu Studio 2.9.2.62 across 0.2/0.4/0.6/0.8 mm nozzles (single-nozzle, dual-nozzle, auxiliary supports, 20.5 mm tower-brim boundary); live LAN (`N6`), AMS 2 Pro (`device_id=1` main/left), and single-nozzle `0.4 mm` main-only `X = 10 mm` print physically verified on an X2D + AMS 2 Pro (dual-nozzle and 0.2/0.6/0.8 mm physical prints not yet tested) |

### X1 / P1 series, A1 mini, H2S, H2D Pro, and X2D

- **X1C, X1E, P1S, and P1P** (`x1c`, `x1e`, `p1s`, `p1p`): `256 x 256 x 250 mm` build volume with Bambu Studio's front-left filament cutter exclusion corner (`X 0-18 mm, Y 0-28 mm`) enforced in both `bambu_3mf_pack.py audit` and `bambu_cad_preview.py inspect`. X1C, X1E, and P1S use official `@BBL X1C` process presets; P1P uses `@BBL P1P`.
- **A1 mini** (`a1_mini` / `a1mini`): `180 x 180 x 180 mm` build volume, AMS lite (`4 + 1` external), `@BBL A1M` presets, default object center `(90, 90)`, and Prime Tower parked cleanly inside the plate at `(15, 130)`.
- **H2S** (`h2s`): large single-nozzle `340 x 320 x 340 mm` enclosed CoreXY with `@BBL H2S` presets.
- **H2D Pro** (`h2d_pro` / `h2dpro`): dual-nozzle enterprise H2D (`350 x 320 x 325 mm`, shared reach `X 25-325 mm, Z 320 mm`) with `@BBL H2DP` presets.
- **X2D** (`x2d`): dual-nozzle CoreXY (`256 x 256 x 260 mm` main nozzle reach capped to Bambu's 260 mm spec vs Studio's 261 mm; auxiliary Bowden nozzle reaches `X 20.5-256 mm, Z 256 mm`) with `@BBL X2D` presets across `0.2`, `0.4`, `0.6`, and `0.8 mm` nozzles (`--nozzle 0.2|0.4|0.6|0.8`, HueForge on `0.2`/`0.4` only), live LAN/AMS pinning (`--ams-status`, verified against `N6` firmware `01.03.00.00` with AMS 2 Pro on `device_id=1` main/left nozzle and physical `0.4 mm` `X = 10 mm` main-only print), and offline `--filament-nozzles "1:main,5:aux"` (or `1:M,5:A`). Dual-nozzle and non-0.4 mm physical prints are not yet tested.
- **Cross-platform Bambu Studio discovery**: `bambu_preflight.py doctor` and `bambu_slice_gate.py` resolve Bambu Studio via `--bambu-studio`, `$BAMBU_STUDIO_BIN`, macOS `/Applications/BambuStudio.app`, `PATH`, Linux Flatpak, and standard Windows install locations.

**Several AMS units and external spools.** Slots are numbered across units in the order the printer reports them: four-slot units first (`A1-A4` = 1-4, `B1-B4` = 5-8, ...), then each AMS HT (`HT-A`, `HT-B`, ...), then external spools (`Ext-L`/`Ext-R` on dual-nozzle, `Ext` on single-nozzle). The firmware letters units by the order of the data-cable chain, not where they sit, so read the slots from `bambu_preflight.py status` rather than assuming. The bundled templates define 4 (P2S/A1) or 8 (H2D/H2C/X2D) filaments; `pack` adds rows for higher slots automatically (up to 5 on A1, 21 on P2S, 26 on H2D/H2C/X2D), copying filament 1's settings and taking loaded colors from `--ams-status` on both single-nozzle and multi-nozzle printers. With many filaments Bambu Studio grows the prime tower (about 19 mm x the square root of the filament count, larger for thin layers), so `pack` moves the tower back onto the plate when needed and `audit` checks parts against the larger footprint.

### Bambu Lab A1 (AMS lite)

The A1 is a single-nozzle bed-slinger with the same `256 mm` cube as the P2S, so the P2S workflow applies unchanged with `export PANDA_PRINTER=a1` (or `--printer a1`). HueForge mode defaults to `0.08mm High Quality @BBL A1` and art/functional to `0.24mm Draft @BBL A1`; P2S presets in a manifest are mapped to the A1 preset at the same layer height. The template (`data/bambu_a1_project_settings_template.json`) uses the Textured PEI Plate and parks the Prime Tower at the back-left (`X 15, Y 206`), clear of the default object position. A1s with an AMS lite report `state=3` (or no `state`) for seated non-RFID spools that were assigned a material in the Device tab, and set `tray_is_bbl_bits` for them although no tag was read. So on AMS lite units only, `bambu_preflight.py` treats a seated tray with an assigned material and valid color (outside dropout states `9`/`25`) as ready regardless of state, as Bambu Studio does, and an unassigned seated tray still needs manual assignment. RFID detection follows Bambu Studio: when `tag_uid` is supplied, a spool is RFID-read only when its `tag_uid` is non-zero. A tray with `tray_weight` `0` has unknown remaining grams (the A1 sends `remain=100` with it), so `--check-runway` asks you to check the spool by hand instead of assuming a full 1 kg. Not yet observed on an A1: an RFID-read Bambu spool (remaining grams then need A1 firmware 01.06.10.33+ with AMS remaining-capacity calibration on), and a seated spool before assignment. The template was generated from Bambu Studio 02.09.02.65's profiles. LAN auto-detection uses the `N2S` model code, which has not been confirmed on hardware (the tested A1 reported no model); set `PANDA_PRINTER=a1` or pass `--printer a1`.

### Bambu Lab H2D (dual nozzle)

On the H2D every filament prints from the nozzle its AMS is plumbed to, and neither nozzle reaches the whole plate (left: X `0-325 mm`, `320 mm` tall; right: X `25-350 mm`, `325 mm` tall). The pipeline handles both:

```bash
export PANDA_PRINTER=h2d

# 1. Read every AMS unit. Slots are numbered A1-A4 = 1-4, B1-B4 = 5-8, each with the nozzle it feeds.
python3 scripts/bambu_preflight.py status > out/status.json

# 2. Pack with the live AMS state so each filament is pinned to the nozzle its spool is on
python3 scripts/bambu_3mf_pack.py pack \
  --manifest plate_manifest.json \
  --ams-status out/status.json \
  --output out/plate.3mf

# 3. Audit: H2D presets, per-nozzle reach, Prime Tower, spacing (the printer is read from the .3mf)
python3 scripts/bambu_3mf_pack.py audit --input out/plate.3mf
```

- `bambu_preflight.py status` reads all AMS units (including single-slot AMS HT), decodes which nozzle each one feeds, and applies missed-RFID detection per unit.
- `pack --ams-status` writes a `Manual` filament-to-nozzle map into the plate, sets each filament to the color of the spool actually loaded, and recomputes the per-nozzle flush volumes for those colors (same color-distance formula Bambu Studio uses). Without a printer on the network, pass `--filament-nozzles "1:right,5:left"` instead. With neither, Bambu Studio assigns nozzles itself and `audit` warns.
- `audit` blocks objects outside the reach of the nozzles that print them; a plate that uses both nozzles must stay within X `25-325 mm`.
- `bambu_cad_preview.py inspect` uses the H2D build volume and warns when a part only fits a single nozzle.
- `bambu_slice_gate.py slice --check-runway` also blocks when a filament was sliced for a different nozzle than its AMS slot feeds.
- H2D presets (`0.08mm Extra Fine @BBL H2D` for HueForge, `0.24mm Standard @BBL H2D` otherwise) are applied with their official speeds. Manifests that name a P2S preset are mapped to the H2D preset at the same layer height.

The H2D project template (`data/bambu_h2d_project_settings_template.json`) is generated from Bambu Studio's official H2D machine, process, and filament presets by `tools/build_printer_template.py`.

### Bambu Lab H2C (dual nozzle + Vortek hotend changer)

The H2C is an H2D chassis whose right nozzle swaps between up to six induction-heated Vortek hotends. Everything in the H2D section applies (`export PANDA_PRINTER=h2c`, the printer also announces itself as `O1C2` on the LAN), with these differences:

- The hotend rack takes 20 mm of plate: `330 x 320 mm`. The right nozzle reaches X `25-330 mm` (`325 mm` tall), the left nozzle X `0-325 mm` (`320 mm` tall). Two-nozzle plates still stay within X `25-325 mm`.
- H2C presets: `0.08mm High Quality @BBL H2C` for HueForge, `0.24mm Standard @BBL H2C` otherwise. P2S and H2D presets in a manifest map to the H2C preset at the same layer height.
- `pack` refuses filament types Bambu Studio will not slice on a nozzle: TPU on the left nozzle, PPS-CF and PPA-CF on the right (Vortek) nozzle. It reads each slot's type from `--ams-status`, or uses `--material` otherwise. Bambu's manual also recommends the left hotend for PET-CF; Bambu Studio does not enforce that, so `pack` does not either.
- Other hotend sizes: `pack --nozzle 0.2|0.6|0.8` (or `"nozzle"` in the manifest, or `$PANDA_NOZZLE`) uses that size's official presets and template. Bambu Studio cannot mix diameters in one print, so every hotend the plate uses must be that size. HueForge needs 0.08 mm layers and runs on 0.2 or 0.4 only (the 0.6 and 0.8 mm nozzles start at 0.12 and 0.16 mm). `pack` refuses layer heights outside the nozzle's range, and `audit` reads the size from the plate.
- Tell `pack` how many Vortek hotends you have installed with `--hotends N` (or `"hotends": N` in the manifest). Each right-nozzle filament then gets its own hotend and its swaps need almost no purge: a 4-color test plate on the right nozzle sliced to `13.8 g` and `71 min` with `--hotends 4`, against `45.8 g` and `109 min` without it. The default is one hotend, so a plate never counts on hotends you have not installed. `--hotends` also takes flow types: `--hotends 2+1hf` means two Standard and one High Flow hotend on the right nozzle. Bambu Studio then picks the hotend type each filament needs; a plain number means that many Standard hotends.
- Ultimate combo layout (2 x AMS 2 Pro + 1 x AMS HT): Bambu recommends two AMS units on the right hotend and one on the left. With both AMS 2 Pros on the right (Vortek) nozzle and the HT on the left, `status` reports slots 1-8 on the right and slot 9 (`HT-A`) on the left. Pack with `--ams-status` and `--hotends N`: up to `N` right-side colors each get their own hotend, and when there are more colors than hotends Bambu Studio puts the two with the least purge between them on one hotend. A 9-color test plate in that layout sliced to `24 g` with 6 hotends, against `56 g` with 1.
- External spools count too. `status` adds each external spool as a slot after the AMS and AMS HT slots: on the H2D and H2C `Ext-L` (left nozzle) then `Ext-R` (right nozzle), on single-nozzle printers one `Ext`. An external spool reports no remaining weight, so `--check-runway` returns `UNKNOWN_RUNWAY` for it: confirm by hand that it holds enough.
- Not yet supported: the Filament Track Switch, which lets one AMS feed both nozzles (the printer then reports no fixed nozzle for that unit, and `pack` asks for `--filament-nozzles`).

The H2C project templates (`data/bambu_h2c_project_settings_template.json`, plus `bambu_h2c_0.2_`, `_0.6_` and `_0.8_` variants) are generated the same way from the `Bambu Lab H2C <size> nozzle` presets in Bambu Studio `v02.09.02.62`.

## CAD inspection, fit testing, and local viewer

### Cross-sections and baseline acceptance

Slice any `.3mf`, `.stl`, or `.npz` at an exact plane to inspect internal pockets, counterbore roofs, or magnet cavities, or accept known intentional findings with `--accept`:

```bash
python3 scripts/bambu_cad_preview.py inspect \
  --input out/plate.3mf \
  --cut z=5.0 \
  --out-png out/section_z5.png \
  --accept overhang=1
```

### Interactive offline WebGL2 viewer

Inspect any mesh alongside its findings receipt in a local browser tab, or attach a parametric Python script (`def build(out_path=..., ...):`) to rebuild on the fly from auto-generated sliders and dropdowns:

```bash
# Inspect a packed .3mf with AMS colors, clipping slider, and clickable finding pins
python3 scripts/bambu_viewer.py serve \
  --input out/plate.3mf \
  --findings out/cad-preview-receipt.json \
  --open

# Live parametric mode: edits parameters in the browser and re-runs build()
python3 scripts/bambu_viewer.py serve \
  --script my_part.py \
  --fn build \
  --open
```

### Measurement ledger and tolerance coupons

Look up standard hardware dimensions, record caliper measurements, print a 5-step labeled fit coupon, and store the winning tolerance for future prints:

```bash
# Look up ISO fasteners, printed fit clearances, or hardware specs
python3 scripts/bambu_measurements.py lookup --category fastener --key M3
python3 scripts/bambu_measurements.py lookup --category hardware --key magnet_6x3

# Record a provisional clearance in your project ledger
python3 scripts/bambu_measurements.py record \
  --file out/measurements.json \
  --name magnet_clearance \
  --mm 0.2 \
  --how "fit table" \
  --provisional

# Generate a 5-step labeled bore, slot, or peg tolerance coupon STL
python3 scripts/bambu_fit_test.py \
  --kind bore \
  --nominal-mm 6.0 \
  --start-clearance 0.2 \
  --step 0.1 \
  --output out/magnet_bore_coupon.stl

# After printing and testing, confirm the winning clearance into empirical history
python3 scripts/bambu_measurements.py confirm \
  --file out/measurements.json \
  --name magnet_clearance \
  --chosen-mm 0.3 \
  --printer P2S \
  --material pla \
  --nozzle 0.4
```

### Composable `cad_lib/` primitives

When authoring functional parts in Python (with `requirements-cad.txt` installed), `cad_lib/` exports print-ready `manifold3d` building blocks:

```python
from cad_lib import (
    counterbore,
    nut_pocket,
    horizontal_hole,
    magnet_pocket,
    scaled_with_preserved_hardware,
    keyhole_hanger,
    mx_switch_cutout,
    snap_arm,
    corbel,
    stand_tilted,
    gridfinity_baseplate,
    gridfinity_bin,
    multiboard_snap,
    multiboard_tile_mount,
    render_text_solid,
    apply_color_region,
    grille_cutout,
    export_multicolor_manifest,
)
```

Counterbores add two sacrificial bridge layers (requiring `depth > head_depth + 2 * layer_height`) so screw pockets print clean without supports, horizontal holes wider than `16 mm` add a 30-degree self-supporting roof crown, magnet pockets support both press-fit and mid-print embedded cavities, `scaled_with_preserved_hardware` scales an uncut body while keeping hardware cavities at exact 1:1 dimensions and returning updated pause heights, Gridfinity and Multiboard primitives follow their exact 42 mm / 7 mm and 25 mm grid standards, snap arms check material strain limits, and `apply_color_region` applies non-coplanar boolean offsets so Bambu Studio never chokes on overlapping multi-color faces.

### Post-print assembly and disconnect guides

Inspect any `.3mf` for assembly or support-removal steps (including a structured `stopmotion_plan`), compile locked-camera real-life stop-motion photos into a 24fps H.264 MP4 + companion GIF, animate single-image support-disconnect renders, wrap MP4 videos and/or GIFs in an inline HTML card, or build a zero-dependency 60fps WebGL2 fallback directly from the `.3mf`:

```bash
# Detect assembly, support, brim, stabilizer fin, or pause-z steps + stopmotion_plan
python3 scripts/bambu_guide.py inspect-steps --input out/plate.3mf

# Standard multi-part assembly: compile locked-camera photos into a 24fps H.264 MP4 (+ optional GIF)
python3 scripts/bambu_guide.py build-stopmotion \
  --spec out/storyboard.json \
  --output out/assembly_guide.mp4 \
  --out-gif out/assembly_guide.gif

# Single-image support/fin disconnect: animate a studio render into a looping 24fps HD GIF
python3 scripts/bambu_guide.py animate-studio \
  --image out/studio_disconnect.jpg \
  --mode disconnect-supports \
  --output out/disconnect_guide.gif

# Wrap MP4 video(s) and/or GIFs, live chapters, speed controls, and technique cards in T3-native HTML
python3 scripts/bambu_guide.py render-html \
  --spec out/guide_bundle.json \
  --out-html out/guide.html \
  --embed-base64

# Offline zero-dependency fallback: live 60fps WebGL2 3D HTML directly from the .3mf
python3 scripts/bambu_guide.py render-webgl \
  --input out/plate.3mf \
  --out-html out/guide_webgl.html
```

## Starter examples

- [examples/hinged.json](examples/hinged.json): [Edit a removable compartment with a hinged lid](docs/builds.md), compare revisions and export a four-color model. The [slider](docs/motion.md), [beam](docs/stress.md) and [flat-stock shelf](examples/shelf.json) demonstrate different tools.
- [examples/retro_tv_dock.py](examples/retro_tv_dock.py): Generate two original 3MF snapshots, catch a missing dial and prepare a corrected dock with a puck recess, cable channel and attended insert. [Run the example](docs/claude-3d-builds.md).
- [examples/hueforge_oil_painting_starter.py](examples/hueforge_oil_painting_starter.py): Turn any image into a `0.08 mm` 4-slab HueForge ("oil painting") relief tile with Beer-Lambert optical preview, watertight `.npz` meshes, and a ready-to-pack `.3mf` manifest.
- [examples/mx_clicker_plaque_starter.py](examples/mx_clicker_plaque_starter.py): Parametric Cherry/OUTEMU MX mechanical switch clicker wall plaque frame (`140 x 176 mm`, `14.10 x 14.10 mm` snap socket, top keyhole hanger, 4 Command-strip corner recesses, raised banner text, and matching sculpted MX keycap).

## Agent skill

Running `./install.sh` installs the `panda-panda-panda` skill for Claude Code and Codex. It routes the requests above to scripts in `scripts/`, decodes live HMS alerts and AMS humidity telemetry, reports per-object skip-object pick maps and flush/prime-tower waste & cost in slice verdicts, checks selected workshop facts during ideation and CAD authoring, tracks local print outcomes and fixes in `~/.panda-panda-panda/print_log.json`, displays animated assembly and disconnect guides automatically after prints with post-print steps, and includes physical recovery runbooks for AMS feeder overloads (`0700-8006`, `0700-8007`, `0700-8010`), 30-second AMS 2 Pro spool swaps, and tight print-in-place flexi joints.

## Repository layout

```text
panda-panda-panda/
├── README.md
├── LICENSE
├── assets/
│   ├── boop-clicker-demo.gif                   # One-shotted Miso Boop clicker plaque demo
│   ├── doghouse-stopmotion-guide.gif           # Real-life locked-camera stop-motion guide for 5-piece doghouse + puppy assembly
│   ├── bcst-assembly-guide.gif                 # Looping studio macro guide for BCST Swim Fast assembly
│   ├── disconnect-supports-guide.gif           # Looping studio macro guide for removing standing fins & tree supports
│   └── hardware/                               # Part-to-result visuals for hardware drawer add-ons (magnets, NFC, 608, LED, motors/springs)
├── install.sh                                  # Installs scripts, cad_lib, template, and agent skill
├── requirements-cad.txt                        # Optional Python 3D CAD authoring deps
├── requirements-builds.txt                     # Optional native CAD editor and patterns
├── requirements-analysis.txt                   # Builds plus motion and stress solvers
├── requirements-service.txt                    # Shared projects and MCP transport
├── builds/                                     # Local editor, web UI, service and analysis
├── data/
│   ├── bambu_{p2s,x1c,x1e,p1s,p1p,a1,a1_mini,h2s,h2d,h2d_pro,h2c,x2d}_project_settings_template.json
│   └── bambu_{h2c,x2d}_{0.2,0.6,0.8}_project_settings_template.json
├── scripts/                                    # Pure Python 3.9+ stdlib (zero pip deps)
│   ├── bambu_context.py                        # Local printer selection, private inspection and reviewed briefs
│   ├── bambu_projects.py                       # Revision history and portable project bundles
│   ├── bambu_import.py                         # STL/3MF inspection, expected parts and revisions
│   ├── bambu_prepare.py                        # Corrections, assembly checks and packed plates
│   ├── bambu_release.py                        # Slice evidence, local review and operator handoff
│   ├── bambu_preflight.py                      # doctor, live AMS status + HMS/humidity/missed-RFID decoding, runway
│   ├── bambu_3mf_pack.py                       # .3mf packager (auto-arrange, material presets, auto-brim, pause-z), paint remapper, auditor
│   ├── bambu_cad_preview.py                    # FDM physics linter (incl. cutter keepout), orientation scorer, multi-view PNG, SHA-256 receipt
│   ├── bambu_slice_gate.py                     # Bambu Studio CLI zero-warning gate + skip-object pick map + waste/cost breakdown
│   ├── bambu_hms.py                            # 16-hex HMS & 8-hex print_error decoder, recovery runbooks, AMS humidity/drying planner
│   ├── bambu_log.py                            # atomic local print history, outcome tracker, and failure-fix memory
│   ├── bambu_measurements.py                   # measurement provenance ledger, ISO/fit/hardware tables, empirical history
│   ├── bambu_fit_test.py                       # 5-step labeled bore/slot/peg tolerance coupon STL generator (--nozzle aware)
│   ├── bambu_viewer.py                         # offline localhost WebGL2 3D viewer (AMS colors, cut slider, finding pins)
│   ├── bambu_guide.py                          # post-print stop-motion MP4, studio GIF, & inline HTML assembly/disconnect guides
│   ├── bambu_hardware.py                       # maker hardware catalog, local drawer inventory, CAD pocket specs, build suggester
│   ├── bambu_spools.py                         # filament spool catalog, local shelf inventory, live AMS sync, minimum-swap planner
│   └── bambu_printers.py                       # 12 Bambu Lab printer profiles: plate, cutter keepout, reach, presets, templates
├── tools/
│   ├── package_context.py                      # Build dist/panda-context.zip for Claude
│   ├── build_printer_template.py               # maintainer tool: regenerate a printer template from Bambu Studio presets
│   └── check_with_bambu_studio.py              # maintainer tool: pack test plates and slice them with a real Bambu Studio CLI
├── cad_lib/                                    # Optional composable manifold3d CAD primitives (requirements-cad.txt)
│   ├── fasteners.py                            # sacrificial-bridge counterbores, hex nut pockets, roofed horizontal holes
│   ├── hardware.py                             # press-fit/embedded magnets, wall keyholes, Cherry MX cutouts, hardware-preserving scaling
│   ├── mechanisms.py                           # strain-checked snap arms, 45-deg corbels, tilted bed stances
│   ├── modular.py                              # Gridfinity 42mm/7mm baseplates & bins, Multiboard 25mm snaps & tile mounts
│   ├── text_and_color.py                       # raised/engraved/flush lettering, hex/slot grilles, non-coplanar color splits
│   └── exporters.py                            # manifold3d -> .stl / .npz / multi-color plate manifest
├── skills/
│   └── panda-panda-panda/                      # Portable AI coding agent skill (Claude Code / Codex / OpenCode)
│       ├── SKILL.md
│       └── references/
│           ├── design-and-cad-rules.md
│           ├── host-adapter.md
│           ├── printers.md
│           ├── slicing-and-ams.md
│           ├── troubleshooting.md
│           └── workflow.md
├── examples/
│   ├── organizer.json, hinged.json, shelf.json, beam.json
│   ├── retro_tv_dock.py
│   ├── hueforge_oil_painting_starter.py
│   └── mx_clicker_plaque_starter.py
└── tests/
    ├── browser/                                # Playwright journeys
    ├── test_builds_*.py                        # Optional editor, tools and engineering checks
    ├── test_a1_printer.py
    ├── test_bambu_hardware.py
    ├── test_bambu_hms.py
    ├── test_bambu_log.py
    ├── test_bambu_spools.py
    ├── test_bambu_tools.py
    ├── test_cad_lib.py
    ├── test_h2c_printer.py
    ├── test_h2d_printer.py
    ├── test_layout_and_materials.py
    ├── test_popular_printers.py
    ├── test_repo_hygiene.py
    └── test_x2d_printer.py
```

## Running tests

```bash
python3 -m pytest -v
```

All core script tests run offline using pure Python stdlib fixtures (no printer or Bambu Studio installation required). The `cad_lib/` test suite runs automatically when `manifold3d` and the optional CAD libraries from `requirements-cad.txt` are installed.

See [Builds verification](docs/builds.md#reproduce-the-local-checks) for the optional solver, authenticated project and browser tests. They use disposable data and don't require a live account.

To check the printer templates against a real Bambu Studio, `tools/check_with_bambu_studio.py` packs a set of test plates (all 12 printers, every H2C nozzle size, Vortek racks, several AMS units) and slices each one through `bambu_slice_gate.py`:

```bash
python3 tools/check_with_bambu_studio.py                                  # macOS Bambu Studio
python3 tools/check_with_bambu_studio.py --bambu-studio /path/to/bambu-studio --only h2c
```

## Contributors

Thank you to the community contributors who helped expand and improve Panda Panda Panda:

- [@drake](https://github.com/drake) (Jonathan Drake) - Bambu Lab H2D dual-nozzle profile, official H2D template, per-nozzle reach, and global multi-AMS numbering ([#5](https://github.com/mvanhorn/panda-panda-panda/pull/5), [#6](https://github.com/mvanhorn/panda-panda-panda/pull/6))
- [@bcanata](https://github.com/bcanata) (Buğra Canata) - Bambu Lab A1 profile, official A1 template, and live AMS lite readiness and zero-weight findings ([#9](https://github.com/mvanhorn/panda-panda-panda/pull/9), [#15](https://github.com/mvanhorn/panda-panda-panda/pull/15))
- [@mgalpert](https://github.com/mgalpert) (Michael Galpert) - Bambu Lab H2C profile, Vortek hotend rack support, `0.2`/`0.4`/`0.6`/`0.8` mm H2C nozzle templates, multi-AMS template growth, external spool support, H2D nozzle-slot fix, and Bambu Studio CLI test harness ([#18](https://github.com/mvanhorn/panda-panda-panda/pull/18), [#19](https://github.com/mvanhorn/panda-panda-panda/pull/19))
- [@CrowBe](https://github.com/CrowBe) (Ben Crow) - Bambu Lab X2D dual-nozzle profile, official `0.4 mm` X2D template, asymmetric main/auxiliary reach and prime-tower boundary tests, and Bambu Studio CLI slice coverage ([#34](https://github.com/mvanhorn/panda-panda-panda/pull/34), [#37](https://github.com/mvanhorn/panda-panda-panda/pull/37))
- [@alphadl](https://github.com/alphadl) (Liam Liang Ding) - Worked mounting-hole spacing check example after a Panda Context `PASS` in `docs/context.md` ([#36](https://github.com/mvanhorn/panda-panda-panda/pull/36), [#38](https://github.com/mvanhorn/panda-panda-panda/pull/38))

## License

The project code is [MIT licensed](LICENSE). The bundled printer templates include
settings and machine G-code from Bambu Studio. See the [source notice](data/BambuStudio-NOTICE.md)
and [upstream license](data/BambuStudio-LICENSE.txt).
