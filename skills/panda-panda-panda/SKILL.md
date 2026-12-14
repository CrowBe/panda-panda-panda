---
name: panda-panda-panda
description: "End-to-end Bambu Lab multi-color 3D printing orchestrator backed by deterministic preflight, HueForge oil-painting relief workflows, .3mf packaging, CAD preview receipts, CLI zero-warning slice gates, and stealth background sending. Dynamically discovers live printer and AMS spool state (including missed-RFID seated spools), enforces physical FDM quality gates, verifies zero-warning Bambu Studio CLI slicing with SHA-256 receipts and AMS runway checks, and provides physical recovery runbooks for AMS tangles and tight flexi joints."
argument-hint: "<status|concept|build|pack|slice|print|guide|hardware|spools|troubleshoot|doctor> [target] [--profile standard|detailed-character|simple-block] [--printer p2s|h2d] [--preset <preset>] [--host <lan-ip>] [--skip-cad-receipt]"
allowed-tools: "Bash(python3 *), Bash(open *), Read, Write, Edit"
---

# Panda Panda Panda — Bambu Lab 3D Printing Workflow

Run verified, multi-color Bambu Lab 3D printing workflows from live AMS discovery and concept design through HueForge oil-painting or CAD builds, `.3mf` packaging, zero-warning CLI slicing, stealth background sending, and physical recovery.

## Cardinal rules

1. Discover live printer and AMS spools dynamically first. Always run `bambu_preflight.py status` (with `BAMBU_HOST` fallback when LAN SSDP misses) to read live loaded colors, states, `present`/`needs_manual_assignment` flags, and remaining grams. Never hardcode personal LAN IPs, printer serials, access codes, or household spool orders in tracked files.
2. Keep concept visuals strictly filament-honest and calibrate expectations to real FDM output. Check both live loaded AMS slots (`bambu_preflight.py status`) and your off-printer spool shelf (`bambu_spools.py palette`) so every concept uses real owned filament hex colors (preferring loaded spools first, and explicitly showing the exact 30-second AMS swap plan via `bambu_spools.py plan-swaps` when a concept uses shelf spools; never silently invent colors the user does not own). Render realistic layer lines (or Beer-Lambert `0.08 mm` HueForge optical simulations for flat relief plaques), and before printing any new sculptural model, inspect a real-layer-height preview (raking-light HueForge simulation, raw CAD preview, or zoomed Bambu Studio Preview toolpath screenshot) rather than relying on idealized AI concept art.
3. Default to HueForge ("Oil Painting" filament painting at `0.08 mm`) for detailed portraits, animals, scenes, plaques, and mezuzah art, and enforce hard 3D geometry quality gates for sculptural builds: detailed multi-color characters >= 70 mm tall on a 0.4 mm nozzle; never print upward-facing curved eyes/faces/beaks at coarse `0.24 mm` layers; back pure white surfaces with `>= 1.6 mm` solid white core + `flush_multiplier >= 0.90` next to red/blue/yellow; eliminate narrow `2-5 mm` overhang crevices behind reliefs so zero supports scar visible seams; keep print-in-place joints >= 0.60 mm with 45-degree teardrop ceilings and recessed bottom spines; separate thin spears/sticks into flat CAD snap-in parts; and use strictly non-coplanar boolean offsets on multi-body CAD inlays.
4. Pack `.3mf` assemblies deterministically. Use `bambu_3mf_pack.py` so the target printer's official presets (P2S by default; `--printer h2d` for the dual-nozzle H2D, see `references/printers.md`), parent `<object>` extruder metadata, single-pass `paint_color` remapping, `flush_multiplier >= 0.75` (`>= 0.90` when pure white borders red/blue/yellow), `alignedrectilinear` 100% infill for HueForge slabs, `classic` walls at `>= 0.20 mm` (avoiding Arachne negative-spacing crashes), and bed/Prime Tower clearances (256 x 256 mm on the P2S; per-nozzle reach on the H2D) are validated in code. On the H2D always pack with `--ams-status` so every filament is pinned to the nozzle its AMS feeds.
5. Visually inspect every packed `.3mf` and bind a SHA-256 receipt before slicing. Run `bambu_cad_preview.py inspect` on the packed `.3mf` to run all FDM physics checks (`solids`, `mesh`, `build_volume`, `floating`, `overhang`, `min_wall`, `hole_ceiling`, `warp_risk`, `stability`, `pin`, and height floor), render multi-angle / cross-section (`--views operator`, `--cut AXIS=MM`) PNGs, and write `cad-preview-receipt.json`. Use `bambu_measurements.py` + `bambu_fit_test.py` for real caliper provenance and stepped tolerance calibration, and `bambu_viewer.py serve` for offline interactive WebGL inspection.
6. Gate every print with zero-warning Bambu Studio CLI slicing and AMS runway checks. Run `bambu_slice_gate.py slice` (passing a bare relative filename to `--export-3mf`), verify `return_code == 0`, `warning_message == ""`, matching CAD receipt SHA-256, extracted `plate_1.png`, real `slice_info.config` time/weight, and sufficient AMS runway before opening the GUI.
7. Never send to an unverified bed, mis-mapped AMS slot, or steal desktop focus. Check the live printer bed camera before sending, reuse a single Bambu Studio instance with `open -g -a BambuStudio` (never `open -n`), assign any physically-seated missed-RFID slots (`needs_manual_assignment: true`) in the Device tab before opening Send, verify target printer name and exact 1-to-1 AMS slot mapping in the Send dialog screenshot, and confirm `state: RUNNING` with `print_error: 0` afterward.
8. Generate an inline animated assembly or disconnect guide after every print that needs post-print steps. Right after confirming `state == "RUNNING"`, run `bambu_guide.py inspect-steps` on the printed `.3mf`. Whenever `needs_guide == true` (multi-part assembly, supports, brims, stabilizer fins, `pause_z` inserts, or flexi joints) - or whenever the user asks how to assemble or disconnect parts during `troubleshoot` - follow `stopmotion_plan.recommended_mode`:
   - For multi-part assemblies (`recommended_mode == "real_life_stopmotion_mp4"`), default to the real-life stop-motion MP4 workflow: pure image generation (CAD angle refs -> pixel-locked studio photo waves, 4-6 parallel edits per batch, gravity-clamped tabletop orientations, spaced 2 mm centered glue dots vs flood lines, 3 pinhead micro-dots on visible seams, zero glue on moving/snap parts) -> `bambu_guide.py build-stopmotion` -> `bambu_guide.py render-html --embed-base64` -> `html_preview` -> `html_render` (zero paid video APIs, zero Blender).
   - For disconnect-only or single-step pause prints, use `bambu_guide.py animate-studio` + `bambu_guide.py render-html`.
   - When image generation or `ffmpeg` is unavailable, fall back cleanly to offline 60fps WebGL2 via `bambu_guide.py render-webgl`.
9. Never yank loaded filament out of a clamped AMS feeder funnel on overload errors (`0700-8006`, `0700-8007`, `0700-8010`). Relieve tension by rotating the spool backward, free any pinched strand from the spool-flange crack, check the two-piece refill spool lock, close the lid, and Resume.

## Start here

Load `references/host-adapter.md` first to resolve `SCRIPTS_ROOT` (`${PPP_SCRIPTS_DIR:-$HOME/.panda-panda-panda/scripts}`), create a fresh `$PPP_RUN_DIR`, and check installed core tools.

## Route table

Match the user's request to a canonical verb and execute the corresponding section in `references/workflow.md`:

| Verb | Purpose | Mutates printer / GUI |
|---|---|---|
| `status` | Query live printer state, temperatures, active job, and loaded AMS slot colors/grams/RFID status | No |
| `concept` | Generate filament-honest FDM concept renders or HueForge optical previews | No |
| `build` | Author HueForge oil-painting tiles or CAD/mesh geometry enforcing physical quality tolerances | Local files only |
| `pack` | Assemble, remap `paint_color`, and audit a `.3mf` plate with bed/Prime Tower collision and nozzle-reach checks | Local files only |
| `slice` | Run post-pack CAD preview receipt + Bambu Studio CLI zero-warning slice + AMS runway gate | Local files only |
| `print` | Verify bed camera clear, assign missed-RFID slots if needed, send silently via single-instance Bambu Studio, confirm `RUNNING`, then auto-show inline animated assembly/disconnect guide if needed | Yes |
| `guide` | Build real-life stop-motion assembly MP4s (standard for multi-part assemblies), looping disconnect GIFs, or offline 60fps WebGL2 3D fallback and render inline in T3 HTML | Local files only |
| `hardware` | Track parts in `~/.panda-panda-panda/hardware_inventory.json`, look up CAD dimensions and suggest builds from parts on hand | Local files only |
| `spools` | Track owned filament spools (loaded + off-printer shelf) in `~/.panda-panda-panda/spool_inventory.json`, pin mis-colored/unverified bays, reconcile AMS dropout history, plan minimum-swap palettes, and emit reorder/bay alerts | Local files only |
| `troubleshoot` | Guided recovery (with inline animated disconnect GIFs when helpful) for AMS tangles/overloads, missed-RFID mapping, spool swaps, standing supports, or tight flexi joints | Guided physical / resume |
| `doctor` | Check `bambu` CLI, Bambu Studio CLI, `cua-driver`, and optional 3D Python libs | No |

## References

- `references/host-adapter.md` — Script/run-dir resolution, stealth background Bambu Studio interaction, wide-window Device-tab AMS assignment, and dynamic button measurement.
- `references/workflow.md` — Step-by-step commands for all eleven verbs wired 1-to-1 to `bambu_preflight.py`, `bambu_3mf_pack.py`, `bambu_cad_preview.py`, `bambu_slice_gate.py`, `bambu_measurements.py`, `bambu_fit_test.py`, `bambu_viewer.py`, `bambu_guide.py`, `bambu_hardware.py`, and `bambu_spools.py`.
- `references/design-and-cad-rules.md` — HueForge ("oil painting") default recipe, Z-staggered selective HueForge, sculptural quality gates, non-coplanar boolean hygiene, hardware cavities, and preview honesty.
- `references/printers.md` — Printer profiles (`p2s`, `h2d`), H2D dual-nozzle rules: per-nozzle reach, global AMS slot numbers, and pinning filaments to nozzles with `--ams-status`.
- `references/slicing-and-ams.md` — Official P2S presets, parent extruder XML metadata, single-pass `paint_color` remapping, flush floors, Arachne guard, multi-set swap-sharing math, and missed-RFID decoding.
- `references/troubleshooting.md` — Recovery runbooks for AMS feeder overloads, 30-second AMS 2 Pro spool swaps, hot-bed removal safety, tight flexi joints, and duplicate Bambu Studio cleanup.
