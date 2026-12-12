# Panda Panda Panda

Prompt-to-print multi-color Bambu Lab 3D printing toolkit and AI agent skill.

Turn ideas, photos, and sketches into multi-color Bambu Lab 3D prints, including HueForge ("oil painting") optical filament reliefs, mechanical switch clicker plaques, and watertight multi-body CAD parts. The pipeline handles live AMS discovery, FDM physics linting, cross-section rendering, stepped fit-test coupons, local WebGL inspection, `.3mf` packing, zero-warning CLI slicing, background sending on macOS, and animated post-print assembly and disconnect guides.

> Wondering why it's called Panda Panda Panda? Listen to [this song](https://www.youtube.com/watch?v=E5ONTXHS2mM). 🐼

## The one rule

When my family got a 3D printer, I immediately made one rule: no printing anything basic and boring. Everything we print has to be creative, interesting, unique, and something no one else has ever printed before.

If we want to print Sonic the Hedgehog, it has to be in a creative way - so the first Sonic we printed was holding a lacrosse stick, which my son Kane plays.

Here is a real example we one-shotted using this skill: a 4-spool HueForge ("oil painting") wall plaque of our golden retriever Miso with a sculpted 3D nose button mounted on a clicky mechanical keyboard switch ("BOOP FOR GOOD LUCK"):

<p align="center">
  <img src="assets/boop-clicker-demo.gif" alt="One-shotted Miso Boop for Good Luck 3D-printed clicker plaque demo" width="360" />
</p>

Built on a Bambu Lab P2S + AMS 2 Pro (`0.4 mm` nozzle), with a printer profile for the dual-nozzle Bambu Lab H2D (see [Printer support](#printer-support)). All core scripts under `scripts/` run on Python 3.9+ stdlib with zero pip dependencies.

## How the pipeline works

AI-generated 3D prints fail in predictable ways: tiny figurines smear into confetti, single-view 2D photo projections wreck faces, `0.24 mm` horizontal layers turn eyes into bullseye rings, thin white shells turn pink over red cores, missed-RFID AMS slots print the wrong color, and absolute CLI `--export-3mf` paths drop sliced archives.

Panda Panda Panda turns those failures into automated checks before filament leaves the spool:

```text
1. Live AMS, drawer & dims   ->   2. Build (HueForge or CAD)
   bambu_preflight.py                examples/ & cad_lib/
   bambu_hardware.py                 bambu_fit_test.py
   bambu_measurements.py
            |                                 |
            v                                 v
4. Send & animated guide     <-   3. Pack, lint, view & slice
   Bambu Studio + cua-driver         bambu_3mf_pack.py
   bambu_guide.py                    bambu_cad_preview.py + bambu_viewer.py
                                     bambu_slice_gate.py
```

### Live AMS discovery and missed-RFID protection

`bambu_preflight.py` reads loaded spool colors, remaining grams, and raw `tray_exist_bits` and `tray_is_bbl_bits` from the printer over LAN. Physically seated non-RFID or missed-RFID spools are flagged as `needs_manual_assignment` instead of treated as empty slots, so they do not get mapped onto the wrong color in the Send dialog.

### HueForge ("oil painting") reliefs and multi-body CAD

For portraits, animals, scenes, and plaques, the default workflow builds continuous `0.08 mm` heightfields (`0.40 mm` nozzle pitch, `UnsharpMask` micro-contrast, and Beer-Lambert optical Transmission Distance blending) and Z-staggered selective HueForge layers that render 7+ painterly shades from 4 AMS spools in about 14 swaps.

For functional parts and assemblies, `cad_lib/` provides composable `manifold3d` primitives built around real FDM constraints: sacrificial-bridge counterbores, hex nut pockets, roofed horizontal holes, press-fit and embedded magnet pockets, wall keyholes, Cherry MX switch cutouts, strain-checked snap arms, 45-degree corbels, tilted bed stances, raised/engraved/flush lettering, hex and slot grilles, and non-coplanar multi-color region splits.

### FDM physics linting, cross-sections, and local WebGL viewer

`bambu_cad_preview.py` inspects `.3mf`, `.stl`, and `.npz` meshes in pure stdlib across 12 geometric and printability checks: watertightness and non-manifold edges (`mesh`), disconnected stray solids (`solids`), build volume (`build_volume`), bed clipping (`bed_clip`), floating regions (`floating`), steep overhangs past 45 degrees (`overhang`), thin walls via spatial-grid raycasting (`min_wall`), unsupported counterbore roofs (`hole_ceiling`), material-scaled warp risk (`warp_risk`), tipping balance (`stability`), skinny vertical spikes (`pin`), and the `70 mm` detailed-character height floor (`character_scale`).

Every inspection renders depth-tested, crease-stroked PNGs (4-angle turnaround, operator views including underside, 6-panel full view, or `--cut AXIS=MM` cross-sections) and writes a SHA-256 `cad-preview-receipt.json` tied to the exact `.3mf` file. `bambu_viewer.py` serves an offline localhost WebGL2 workbench with real AMS filament colors, an interactive clipping-plane slider, clickable 3D finding pins, and auto-generated parameter controls that rebuild parametric Python scripts live.

### Measurement provenance and stepped tolerance coupons

`bambu_measurements.py` ships ISO metric fastener tables (`M2` through `M8`), printed fit clearances, and proven hardware specs (`cherry_mx`, `magnet_6x3`, wall keyholes). It tracks every project dimension in `measurements.json` with how it was obtained (caliper reading, datasheet, or fit test) and stores confirmed results in an empirical `(printer, material, nozzle)` history so later projects start from calibrated clearances.

When a tight fit matters, `bambu_fit_test.py` generates a pure-stdlib binary STL of a 5-step labeled bore, slot, or peg tolerance coupon. You print it in about 10 minutes, try the mating part across the five steps, and feed the winning clearance back into `bambu_measurements.py confirm`.

### Geometry-driven `.3mf` packing and zero-warning CLI slicing

`bambu_3mf_pack.py` packages STL and NPZ parts using official `@BBL P2S` presets, `--mode art|functional|hueforge`, automatic `5 mm` outer brim escalation when `warp_risk` or `stability` fires, repeatable `--pause-z` hardware pauses (`M400 U1` for embedded magnets or nuts), parent `<object>` extruder metadata, single-pass `paint_color` remapping, `flush_multiplier` defaulting to `0.80` with a `>= 0.75` audit floor (set `0.90` in the manifest when pure white borders red, blue, or yellow), `alignedrectilinear` 100% infill for HueForge slabs, `classic` walls at `>= 0.20 mm`, and `256 x 256 mm` plus Prime Tower clearances.

`bambu_slice_gate.py` normalizes `--export-3mf` to a bare relative filename so Bambu Studio CLI does not drop the output, checks `return_code == 0` and empty `warning_message`, verifies the SHA-256 CAD receipt, parses real print time and filament grams from `Metadata/slice_info.config`, extracts `plate_1.png`, and checks live AMS runway with a 15% safety buffer.

### Stealth background sending on macOS

The bundled agent skill reuses a single Bambu Studio window (`open -g -a BambuStudio`), verifies an empty build plate on the live printer camera, assigns any missed-RFID slots in the Device tab, checks exact 1-to-1 AMS mapping in the Send dialog, and confirms `state: RUNNING` with `print_error: 0` without stealing focus or moving your cursor.

### Animated post-print assembly and disconnect guides

Right after a print starts, `bambu_guide.py` inspects the sent `.3mf` for multi-part assembly steps, mid-print `--pause-z` hardware inserts, tree supports, outer brims, standing stabilizer fins, or print-in-place flexi joints. When post-print steps exist, it builds a looping 24fps HD GIF (or an offline 60fps WebGL2 3D fallback when running without image generation or `ffmpeg`) and displays it inline as an interactive HTML card with DO and AVOID callouts.

<p align="center">
  <img src="assets/bcst-assembly-guide.gif" alt="Looping animated studio guide showing 5-part BCST Swim Fast clicker plaque assembly" width="680" />
</p>

<p align="center">
  <img src="assets/disconnect-supports-guide.gif" alt="Looping animated studio guide showing how to fold away standing stabilizer fins and tree supports without damaging thin parts" width="680" />
</p>

### Hardware drawer and maker superpowers

Just as `bambu_preflight.py` knows what filaments are loaded in your AMS, `bambu_hardware.py` tracks the cheap off-the-shelf hardware sitting in your local maker drawer (`~/.panda-panda-panda/hardware_inventory.json`, kept private on your machine) alongside a built-in catalog of proven millimeter CAD socket, bore, and `--pause-z` cavity specs. During ideation, the skill checks what you already own and proposes mechanical or smart upgrades without caliper guesswork.

| Hardware part | Raw part + CAD pocket -> Finished 3D print | CAD spec & builds |
|---|---|---|
| 6x3 mm & 8x3 mm Neodymium Magnets | <img src="assets/hardware/1-magnets.jpg" alt="6x3 mm neodymium magnets beside CAD pockets and finished magnetic fridge slider" width="420" /> | `6.3 x 3.3 mm` pocket + optional 2-layer `--pause-z` cover. Fridge sliders, magnetic fidgets, swappable toy accessories. |
| 25 mm NTAG215 NFC Coins | <img src="assets/hardware/2-nfc-tags.jpg" alt="25 mm NTAG215 NFC coin stickers beside mid-print base cavity and phone tap trigger" width="420" /> | `26.0 x 0.8 mm` `--pause-z` cavity sealed inside the base. Tap-to-play character bases (amiibo-compatible), Wi-Fi coasters, pet-feeding logs. |
| 608-2RS Skateboard Bearings | <img src="assets/hardware/3-bearings-608.jpg" alt="608-2RS steel bearings beside 3D printed spinner housing and spinning finished print" width="420" /> | `22.15 mm` press-fit bore, `7.85 mm` axle pin. Silent custom fidget spinners, rotating trophy turntables, fast ramp racers. |
| LED Lamp Kit 001 / USB RGB Pucks | <img src="assets/hardware/4-led-pucks.jpg" alt="USB LED puck kit beside hollow lightbox frame and glowing backlit dog nightlight" width="420" /> | `60.2 mm` drop-in socket + `6.5 mm` cord notch, `1.2-2.0 mm` diffuser face. Backlit stained-glass nightlights and glowing figure pedestals. |
| Pull-Back Motors, Wind-Ups & Steel Bobble Springs | <img src="assets/hardware/5-windup-springs.jpg" alt="Clockwork motor and steel coil springs beside pull-back kart and bobblehead dog" width="420" /> | `48 x 24 x 28 mm` pull-back bay (+`0.35 mm` clearance) and `26.0 mm` spring sockets. Swappable pull-back car shells and real steel-spring bobbleheads. |

```bash
# List built-in maker hardware catalog and CAD tolerances
python3 scripts/bambu_hardware.py catalog

# Track what is in your local drawer (~/.panda-panda-panda/hardware_inventory.json)
python3 scripts/bambu_hardware.py add --id magnets_6x3 --qty 80 --status on_hand
python3 scripts/bambu_hardware.py add --id pullback_motor_technic --qty 4 --arrives 2026-12-14
python3 scripts/bambu_hardware.py mark-arrived --all-due

# Fetch exact merged millimeter pocket/bore/pause specs for CAD scripts
python3 scripts/bambu_hardware.py cad-spec --id magnets_6x3

# Suggest interactive builds matching a theme from parts already on hand
python3 scripts/bambu_hardware.py suggest --topic "car"
```

## Requirements

### Core requirements

| Dependency | Purpose | Where to get it |
|---|---|---|
| Bambu Lab Printer + AMS | Tested on Bambu Lab P2S + AMS 2 Pro (`0.4 mm` nozzle); H2D profile included (`--printer h2d`); adaptable to X1, P1, and A1 | [bambulab.com](https://bambulab.com) |
| Bambu CLI (from Printing Press) | Local LAN MQTT/FTPS printer telemetry, live AMS slot colors and grams, and runway checks | [mvanhorn/printing-press-library](https://github.com/mvanhorn/printing-press-library) (`bambu` / `bambu-pp-cli`) |
| Bambu Studio | Desktop slicer and headless CLI (`--slice 0 --export-3mf`) | [bambulab.com/en/download/studio](https://bambulab.com/en/download/studio) |
| Python 3.9+ | Runs all core scripts (`scripts/bambu_*.py`) with zero pip dependencies | System Python or Homebrew |
| `cua-driver` (macOS, optional for automated sending) | Background GUI automation for Bambu Studio camera check, AMS assignment, and Send | `cua-driver` CLI |

### Optional 3D CAD authoring libraries

Install these only if you run `cad_lib/`, `examples/`, or write custom parametric CAD and HueForge scripts in Python:

```bash
python3 -m venv .venv3d
source .venv3d/bin/activate
pip install -r requirements-cad.txt
```

See [requirements-cad.txt](requirements-cad.txt) (`numpy`, `Pillow`, `scipy`, `scikit-image`, `shapely`, `trimesh`, `manifold3d`).

## Quickstart

### 1. Clone and install

```bash
git clone https://github.com/mvanhorn/panda-panda-panda.git
cd panda-panda-panda
./install.sh
```

`install.sh` copies the pure-stdlib scripts, `cad_lib/`, and the printer templates into `~/.panda-panda-panda/` and installs the `panda-panda-panda` agent skill for Claude Code (`~/.claude/skills/panda-panda-panda`) and Codex (`~/.codex/skills/panda-panda-panda`, if present).

### 2. Verify your environment

```bash
python3 scripts/bambu_preflight.py doctor
```

Expected output is `"verdict": "OK"` with `bambu_cli`, `bambu_studio`, and `cua_driver` detected.

### 3. Inspect live printer and AMS spools

```bash
python3 scripts/bambu_preflight.py status
# Optional LAN IP fallback if local SSDP misses:
BAMBU_HOST=<your-printer-lan-ip> python3 scripts/bambu_preflight.py status
```

### 4. Pack, audit, inspect, and slice a `.3mf` plate

```bash
# 1. Pack from a JSON manifest (with optional mode, material, and hardware pause heights)
python3 scripts/bambu_3mf_pack.py pack \
  --manifest plate_manifest.json \
  --mode functional \
  --material pla \
  --pause-z 6.4 \
  --output out/plate.3mf

# 2. Audit presets, parent extruders, flush floor, Prime Tower, and >=6mm spacing
python3 scripts/bambu_3mf_pack.py audit --input out/plate.3mf

# 3. Run all 12 FDM physics checks, render PNG preview, and bind a SHA-256 receipt
python3 scripts/bambu_cad_preview.py inspect \
  --input out/plate.3mf \
  --profile standard \
  --material pla \
  --views operator \
  --out-png out/cad_operator.png \
  --receipt out/cad-preview-receipt.json

# 4. Run zero-warning Bambu Studio CLI slice and live AMS runway check
python3 scripts/bambu_slice_gate.py slice \
  --input out/plate.3mf \
  --outputdir out/slice \
  --cad-receipt out/cad-preview-receipt.json \
  --check-runway
```

## Printer support

The scripts default to the P2S. Pick another printer with `--printer`, a `"printer"` key in the plate manifest, or `export PANDA_PRINTER=h2d`. `python3 scripts/bambu_printers.py` lists each profile's plate size, nozzle reach, and presets.

| Printer | Key | Plate | Nozzles | Filament slots | Status |
|---|---|---|---|---|---|
| Bambu Lab P2S | `p2s` (default) | `256 x 256 x 256 mm` | 1 | 4 | Print-tested |
| Bambu Lab H2D | `h2d` | `350 x 320 x 325 mm` | 2 | 8 (two AMS units) | Unit-tested; not yet verified on a physical H2D |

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
    keyhole_hanger,
    mx_switch_cutout,
    snap_arm,
    corbel,
    stand_tilted,
    render_text_solid,
    apply_color_region,
    grille_cutout,
    export_multicolor_manifest,
)
```

Counterbores add two sacrificial bridge layers (requiring `depth > head_depth + 2 * layer_height`) so screw pockets print clean without supports, horizontal holes wider than `16 mm` add a 30-degree self-supporting roof crown, magnet pockets support both press-fit and mid-print embedded cavities, snap arms check material strain limits, and `apply_color_region` applies non-coplanar boolean offsets so Bambu Studio never chokes on overlapping multi-color faces.

### Post-print assembly and disconnect guides

Inspect any `.3mf` for assembly or support-removal steps, animate a dark-backdrop studio render into a looping 24fps GIF, wrap one or more GIFs in an inline HTML card, or build a zero-dependency 60fps WebGL2 fallback directly from the `.3mf`:

```bash
# Detect assembly, support, brim, stabilizer fin, or pause-z steps
python3 scripts/bambu_guide.py inspect-steps --input out/plate.3mf

# Animate a studio render into a looping 24fps HD GIF (requires ffmpeg + numpy/Pillow/scipy or uv)
python3 scripts/bambu_guide.py animate-studio \
  --image out/studio_exploded.jpg \
  --mode exploded-assembly \
  --output out/assembly_guide.gif

# Wrap looping GIFs and DO/AVOID callouts in a theme-aware inline HTML card
python3 scripts/bambu_guide.py render-html \
  --spec out/guide_bundle.json \
  --out-html out/guide.html

# Offline zero-dependency fallback: live 60fps WebGL2 3D HTML directly from the .3mf
python3 scripts/bambu_guide.py render-webgl \
  --input out/plate.3mf \
  --out-html out/guide_webgl.html
```

## Starter examples

- [examples/hueforge_oil_painting_starter.py](examples/hueforge_oil_painting_starter.py): Turn any image into a `0.08 mm` 4-slab HueForge ("oil painting") relief tile with Beer-Lambert optical preview, watertight `.npz` meshes, and a ready-to-pack `.3mf` manifest.
- [examples/mx_clicker_plaque_starter.py](examples/mx_clicker_plaque_starter.py): Parametric Cherry/OUTEMU MX mechanical switch clicker wall plaque frame (`140 x 176 mm`, `14.10 x 14.10 mm` snap socket, top keyhole hanger, 4 Command-strip corner recesses, raised banner text, and matching sculpted MX keycap).

## Agent skill

Running `./install.sh` installs the `panda-panda-panda` skill for Claude Code and Codex. It routes natural-language requests through ten verbs (`status`, `concept`, `build`, `pack`, `slice`, `print`, `guide`, `hardware`, `troubleshoot`, `doctor`), wires each step to the scripts in `scripts/`, checks your local hardware drawer during ideation and CAD authoring, displays animated assembly and disconnect guides automatically after prints with post-print steps, and includes physical recovery runbooks for AMS feeder overloads (`0700-8006`, `0700-8007`, `0700-8010`), 30-second AMS 2 Pro spool swaps, and tight print-in-place flexi joints.

## Repository layout

```text
panda-panda-panda/
├── README.md
├── LICENSE
├── assets/
│   ├── boop-clicker-demo.gif                   # One-shotted Miso Boop clicker plaque demo
│   ├── bcst-assembly-guide.gif                 # Looping studio macro guide for BCST Swim Fast assembly
│   ├── disconnect-supports-guide.gif           # Looping studio macro guide for removing standing fins & tree supports
│   └── hardware/                               # Part-to-result visuals for hardware drawer add-ons (magnets, NFC, 608, LED, motors/springs)
├── install.sh                                  # Installs scripts, cad_lib, template, and agent skill
├── requirements-cad.txt                        # Optional Python 3D CAD authoring deps
├── data/
│   ├── bambu_p2s_project_settings_template.json
│   └── bambu_h2d_project_settings_template.json
├── scripts/                                    # Pure Python 3.9+ stdlib (zero pip deps)
│   ├── bambu_preflight.py                      # doctor, live AMS status + missed-RFID decoding, runway
│   ├── bambu_3mf_pack.py                       # .3mf packager (auto-brim, modes, pause-z), paint remapper, auditor
│   ├── bambu_cad_preview.py                    # 12-rule FDM physics linter + multi-view/cross-section PNG + SHA-256 receipt
│   ├── bambu_slice_gate.py                     # Bambu Studio CLI zero-warning gate + slice_info.config parser
│   ├── bambu_measurements.py                   # measurement provenance ledger, ISO/fit/hardware tables, empirical history
│   ├── bambu_fit_test.py                       # 5-step labeled bore/slot/peg tolerance coupon STL generator
│   ├── bambu_viewer.py                         # offline localhost WebGL2 3D viewer (AMS colors, cut slider, finding pins)
│   ├── bambu_guide.py                          # post-print animated GIF & inline HTML assembly/disconnect guide generator
│   ├── bambu_hardware.py                       # maker hardware catalog, local drawer inventory, CAD pocket specs, build suggester
│   └── bambu_printers.py                       # printer profiles (P2S, H2D): plate, nozzle reach, presets, templates
├── tools/
│   └── build_printer_template.py               # maintainer tool: regenerate a printer template from Bambu Studio presets
├── cad_lib/                                    # Optional composable manifold3d CAD primitives (requirements-cad.txt)
│   ├── fasteners.py                            # sacrificial-bridge counterbores, hex nut pockets, roofed horizontal holes
│   ├── hardware.py                             # press-fit/embedded magnets, wall keyholes, Cherry MX cutouts
│   ├── mechanisms.py                           # strain-checked snap arms, 45-deg corbels, tilted bed stances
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
│   ├── hueforge_oil_painting_starter.py
│   └── mx_clicker_plaque_starter.py
└── tests/
    ├── test_bambu_hardware.py
    ├── test_bambu_tools.py
    ├── test_cad_lib.py
    ├── test_h2d_printer.py
    └── test_repo_hygiene.py
```

## Running tests

```bash
python3 -m pytest -v
```

All core script tests run offline using pure Python stdlib fixtures (no printer or Bambu Studio installation required). The `cad_lib/` test suite runs automatically when `manifold3d` and the optional CAD libraries from `requirements-cad.txt` are installed.

## License

The project code is [MIT licensed](LICENSE). The bundled printer templates include
settings and machine G-code from Bambu Studio. See the [source notice](data/BambuStudio-NOTICE.md)
and [upstream license](data/BambuStudio-LICENSE.txt).
