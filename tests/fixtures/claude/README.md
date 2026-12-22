# Mesh exchange evidence

**Claude 3D Builds verification is pending.** No authorized Build it or Share → Export downloads were available. The STL and 3MF examples in `tests/test_bambu_import.py` establish format behavior only, not compatibility with a particular exporter or slicer. No third-party design or redistribution grant is included.

The tests generate original synthetic geometry covered by the [repository license](../../../LICENSE). One test also runs Panda’s local packer. The resulting temporary archive contains Bambu Studio profile data subject to [separate terms](../../../data/BambuStudio-NOTICE.md); it is not checked in.

Run `python3 -m pytest -q tests/test_bambu_import.py` from the repository root. To review a local download, use:

```sh
python3 scripts/bambu_import.py inspect dock.3mf --expectations parts.json
python3 scripts/bambu_import.py import dock.3mf --expectations parts.json --reviewed-id REVIEWED_ID
python3 scripts/bambu_import.py show REVIEWED_ID
```

Replace `REVIEWED_ID` with the `candidate_id` from inspection after reviewing the report. Use `--parent-id PREVIOUS_ID` on both commands for revisions. Names alone do not establish ancestry. The previous confirmed list carries forward unless replaced. For a single STL, confirm the scale with e.g. `--stl-unit millimeter` on both commands. Without a confirmed list, completeness stays unverified. Example maker-supplied `parts.json`:

```json
{"parts":{"dock":1,"knob":2},"inserts":[{"part":"dock","name":"puck","count":1,"pause_mm":8}]}
```

Use `"inserts":[]` only when no inserts are required. Matching counts do not verify a fit or a pause. The importer keeps the original bytes and normalized mesh assets under `PPP_HOME/candidates/` (default `~/.panda-panda-panda/candidates/`). It treats build items as instances and their component meshes as aligned bodies. Check this grouping, especially after an exporter renumbers objects. No feature history, confirmed assembly poses, printer commands or permissions transfer.

## Pending comparison

Obtain permission to test a single STL, a multicolor 3MF, a repeated assembly and an edited version. For each, record the download route, date, source digest, units, maker’s expected parts and insert operations, and explicit redistribution terms. Compare the report with the originating view and a recorded Bambu Studio version (baseline 2.9.2.62 where available): check counts, transformations, dimensions, labeled face regions and revision differences. Record discrepancies before making compatibility claims. Keep private files outside the repository; permission to test is not permission to redistribute.
