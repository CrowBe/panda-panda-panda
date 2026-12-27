#!/usr/bin/env python3
"""Pack a set of test plates and slice each one with a real Bambu Studio CLI.

Maintainer tool (not installed, not run by CI). It covers what unit tests cannot: that Bambu Studio itself
accepts the bundled templates and what `pack` writes into them. Each case is packed, audited, and sliced through
`bambu_slice_gate.py`; the report shows Bambu Studio's return code and warnings, print time and grams, and which
nozzle / hotend group each filament landed on.

    python3 tools/check_with_bambu_studio.py                       # macOS default Bambu Studio path
    python3 tools/check_with_bambu_studio.py --bambu-studio /path/to/bambu-studio --only h2c

Headless Linux needs a display for the plate thumbnail; without a GPU the slice still succeeds but the gate
reports the missing plate_1.png, which this tool lists as a note rather than a failure.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import bambu_3mf_pack  # noqa: E402
import bambu_preflight  # noqa: E402
import bambu_slice_gate  # noqa: E402

THUMBNAIL_BLOCKER = "missing Metadata/plate_1.png"


def _box_tris(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> List[str]:
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    tris = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6), (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5)]
    lines: List[str] = []
    for tri in tris:
        lines += ["  facet normal 0 0 1", "    outer loop", *(f"      vertex {v[i][0]} {v[i][1]} {v[i][2]}" for i in tri), "    endloop", "  endfacet"]
    return lines


def _box(path: Path, dx: float, dy: float, dz: float) -> str:
    hx, hy = dx / 2.0, dy / 2.0
    lines = ["solid box", *_box_tris(-hx, -hy, 0.0, hx, hy, dz), "endsolid box"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path.name


def _overhang_part(path: Path) -> str:
    """Watertight manifold inverted-L prism (10x10x10 mm) so Bambu Studio generates real support toolpaths."""
    poly = [(-5.0, 0.0), (-1.0, 0.0), (-1.0, 6.0), (5.0, 6.0), (5.0, 10.0), (-5.0, 10.0)]
    y0, y1 = -5.0, 5.0
    front = [(x, y0, z) for x, z in poly]
    back = [(x, y1, z) for x, z in poly]
    tris = []
    # Front (Y=-5, outward -Y) and back (Y=+5, outward +Y) caps decomposed into 4 triangles.
    for a, b, c in ((0, 1, 2), (0, 2, 5), (2, 3, 4), (2, 4, 5)):
        tris.append((front[a], front[b], front[c]))
        tris.append((back[a], back[c], back[b]))
    n = len(poly)
    for i in range(n):
        j = (i + 1) % n
        tris.append((front[i], back[i], back[j]))
        tris.append((front[i], back[j], front[j]))
    lines = ["solid overhang"]
    for a, b, c in tris:
        lines += ["  facet normal 0 0 1", "    outer loop", *(f"      vertex {p[0]} {p[1]} {p[2]}" for p in (a, b, c)), "    endloop", "  endfacet"]
    lines.append("endsolid overhang")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path.name


def _grid_manifest(
    folder: Path,
    slots: List[int],
    x0: float = 60.0,
    y0: float = 40.0,
    cols: int = 6,
    part_size: tuple = (14.0, 10.0, 3.0),
    **extra: Any,
) -> Path:
    part = _box(folder / "part.stl", *part_size)
    objects = [
        {
            "name": f"slot{slot}",
            "transform": f"1 0 0 0 1 0 0 0 1 {x0 + (i % cols) * 22} {y0 + (i // cols) * 18} 0",
            "parts": [{"name": f"slot{slot}", "source": part, "extruder": slot}],
        }
        for i, slot in enumerate(slots)
    ]
    path = folder / "manifest.json"
    path.write_text(json.dumps({"objects": objects, **extra}), encoding="utf-8")
    return path


def _ultimate_status() -> Dict[str, Any]:
    """H2C Ultimate combo wiring: AMS A + B (AMS 2 Pro) on the right nozzle, one AMS HT on the left."""
    def tray(i: int, color: str) -> Dict[str, Any]:
        return {"id": str(i), "tray_color": color, "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "state": 11, "remain": 80, "tray_weight": "1000"}

    colors = ["FFFFFFFF", "101010FF", "C12E1FFF", "0A2989FF", "FEC600FF", "28A55AFF", "F08228FF", "8C46C8FF"]
    raw = {
        "state": "IDLE",
        "printer": {"model": "O1C2"},
        "ams": {"ams": {
            "ams": [
                {"id": "0", "info": "2003", "tray": [tray(i, colors[i]) for i in range(4)]},
                {"id": "1", "info": "2003", "tray": [tray(i, colors[4 + i]) for i in range(4)]},
                {"id": "128", "info": "2104", "tray": [tray(0, "00FF00FF")]},
            ],
            "tray_exist_bits": "100ff",
            "tray_is_bbl_bits": "100ff",
        }},
    }
    return bambu_preflight.normalize_printer_status(raw)


def _x2d_ams_status() -> Dict[str, Any]:
    """Sanitized X2D + AMS 2 Pro status (model N6, AMS A info=11001103 on main nozzle)."""
    colors = ["C12E1FFF", "6F5034FF", "68724DFF", "FEC600FF"]
    trays = [
        {"id": str(i), "tray_color": colors[i], "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "state": 11, "remain": 80, "tray_weight": "1000"}
        for i in range(4)
    ]
    raw = {
        "state": "IDLE",
        "printer": {"model": "N6"},
        "ams": {"ams": [{"id": "0", "info": "11001103", "tray": trays}], "tray_exist_bits": "f", "tray_is_bbl_bits": "f"},
        "vir_slot": [
            {"id": "254", "tray_type": "", "tray_color": "00000000", "remain": 0, "tray_weight": "0"},
            {"id": "255", "tray_type": "", "tray_color": "00000000", "remain": 0, "tray_weight": "0"},
        ],
    }
    return bambu_preflight.normalize_printer_status(raw)


CASES: List[Dict[str, Any]] = [
    {"name": "p2s 2 colors", "printer": "p2s", "slots": [1, 2]},
    {"name": "p2s 3 AMS, 12 colors", "printer": "p2s", "slots": list(range(1, 13)), "x0": 40},
    {"name": "x1c 2 colors", "printer": "x1c", "slots": [1, 2]},
    {"name": "x1e 2 colors", "printer": "x1e", "slots": [1, 2]},
    {"name": "p1s 2 colors", "printer": "p1s", "slots": [1, 2]},
    {"name": "p1p 2 colors", "printer": "p1p", "slots": [1, 2]},
    {"name": "a1 4 colors (AMS lite)", "printer": "a1", "slots": [1, 2, 3, 4]},
    {"name": "a1 4 AMS + external slot 5", "printer": "a1", "slots": [1, 2, 5]},
    {"name": "a1_mini 4 colors (AMS lite)", "printer": "a1_mini", "slots": [1, 2, 3, 4], "x0": 40, "y0": 40, "cols": 4},
    {"name": "h2s 2 colors", "printer": "h2s", "slots": [1, 2]},
    {"name": "h2d 2 nozzles", "printer": "h2d", "slots": [1, 5], "filament_nozzles": "1:R,5:L", "min_groups": 2},
    {"name": "h2d_pro 2 nozzles", "printer": "h2d_pro", "slots": [1, 5], "filament_nozzles": "1:R,5:L", "min_groups": 2},
    {"name": "h2c 2 nozzles", "printer": "h2c", "slots": [1, 5], "filament_nozzles": "1:R,5:L", "min_groups": 2},
    {"name": "h2c hueforge 0.08", "printer": "h2c", "slots": [1, 2, 3, 4], "filament_nozzles": "R,R,R,R", "mode": "hueforge"},
    {"name": "h2c 4 colors, 1 hotend", "printer": "h2c", "slots": [1, 2, 3, 4], "filament_nozzles": "R,R,R,R", "expected_groups": 1},
    {"name": "h2c 4 colors, 4 hotends", "printer": "h2c", "slots": [1, 2, 3, 4], "filament_nozzles": "R,R,R,R", "hotends": 4, "expected_groups": 4},
    {"name": "h2c mixed flow 2+1hf", "printer": "h2c", "slots": [1, 2, 5], "filament_nozzles": "1:R,2:R,5:L", "hotends": "2+1hf", "min_groups": 3},
    {"name": "h2c 0.2 nozzle", "printer": "h2c", "nozzle": "0.2", "slots": [1, 2, 5], "filament_nozzles": "1:R,2:R,5:L", "hotends": 2, "min_groups": 3},
    {"name": "h2c 0.6 nozzle", "printer": "h2c", "nozzle": "0.6", "slots": [1, 2, 5], "filament_nozzles": "1:R,2:R,5:L", "hotends": 2, "min_groups": 3},
    {"name": "h2c 0.8 nozzle", "printer": "h2c", "nozzle": "0.8", "slots": [1, 2, 5], "filament_nozzles": "1:R,2:R,5:L", "hotends": 2, "min_groups": 3},
    {"name": "h2c 2 x AMS 2 Pro + AMS HT", "printer": "h2c", "slots": list(range(1, 10)), "ams_status": "ultimate", "hotends": 6, "min_groups": 7},
    {"name": "h2c 24 slots", "printer": "h2c", "slots": list(range(1, 25)), "filament_nozzles": ",".join(["R"] * 16 + ["L"] * 8), "hotends": 6, "cols": 8, "min_groups": 7},
    {"name": "h2c 26 slots (with Ext-L/R)", "printer": "h2c", "slots": [1, 25, 26], "filament_nozzles": "1:R,25:L,26:R", "hotends": 2, "min_groups": 3},
    {"name": "x1c auto-arrange 4 colors", "printer": "x1c", "slots": [1, 2, 3, 4], "auto_arrange": True, "overlap_inputs": True},
    {"name": "p1s petg-hf material", "printer": "p1s", "slots": [1, 2], "material": "petg-hf", "expect_material_type": "PETG", "expect_nozzle_temp": "245"},
    {"name": "h2d_pro petg-hf 2 nozzles", "printer": "h2d_pro", "slots": [1, 5], "filament_nozzles": "1:R,5:L", "material": "petg-hf", "expect_material_type": "PETG", "expect_nozzle_temp": "245", "min_groups": 2},
    {"name": "x2d main only x=10", "printer": "x2d", "slots": [1], "x0": 10.0, "y0": 100.0, "part_size": (10.0, 10.0, 4.0), "filament_nozzles": "1:M"},
    {"name": "x2d 2 nozzles", "printer": "x2d", "slots": [1, 5], "filament_nozzles": "1:M,5:A", "min_groups": 2},
    {"name": "x2d hueforge 0.08", "printer": "x2d", "slots": [1, 2, 3, 4], "filament_nozzles": "M,M,M,M", "mode": "hueforge"},
    {"name": "x2d tower brim at 20.5", "printer": "x2d", "slots": [1, 5], "x0": 80.0, "y0": 60.0, "filament_nozzles": "1:M,5:A", "project_overrides": {"wipe_tower_x": ["23.5"], "wipe_tower_y": ["200"], "prime_tower_width": "35", "prime_tower_brim_width": "3"}, "min_groups": 2},
    {"name": "x2d aux supports auto-arrange", "printer": "x2d", "slots": [1], "x0": 10.0, "y0": 100.0, "overhang_part": True, "filament_nozzles": "1:M,5:A", "project_overrides": {"enable_support": "1", "support_filament": "5"}, "auto_arrange": True, "min_groups": 2},
    {"name": "x2d petg-hf 2 nozzles", "printer": "x2d", "slots": [1, 5], "filament_nozzles": "1:M,5:A", "material": "petg-hf", "expect_material_type": "PETG", "expect_nozzle_temp": "245", "min_groups": 2},
    {"name": "x2d live ams status x=10", "printer": "x2d", "slots": [4], "x0": 10.0, "y0": 100.0, "part_size": (14.0, 14.0, 4.0), "ams_status": "x2d_ams", "expected_nozzles": {4: 1}},
    {"name": "x2d 0.2 nozzle", "printer": "x2d", "nozzle": "0.2", "slots": [1, 5], "filament_nozzles": "1:M,5:A", "min_groups": 2},
    {"name": "x2d 0.6 nozzle", "printer": "x2d", "nozzle": "0.6", "slots": [1, 5], "filament_nozzles": "1:M,5:A", "min_groups": 2},
    {"name": "x2d 0.6 petg-hf", "printer": "x2d", "nozzle": "0.6", "slots": [1, 5], "filament_nozzles": "1:M,5:A", "material": "petg-hf", "expect_material_type": "PETG", "expect_nozzle_temp": "245", "min_groups": 2},
    {"name": "x2d 0.8 nozzle", "printer": "x2d", "nozzle": "0.8", "slots": [1, 5], "filament_nozzles": "1:M,5:A", "min_groups": 2},
]


def run_case(case: Dict[str, Any], studio: Path, workdir: Path) -> Dict[str, Any]:
    folder = workdir / re.sub(r"[^a-z0-9]+", "_", case["name"].lower()).strip("_")
    folder.mkdir(parents=True)
    if case.get("overlap_inputs"):
        # Intentionally stack all objects at the cutter corner (5, 5) to prove --auto-arrange clears both overlap and keepout.
        part = _box(folder / "part.stl", 20.0, 16.0, 4.0)
        objects = [
            {
                "name": f"slot{slot}",
                "transform": "1 0 0 0 1 0 0 0 1 5 5 0",
                "parts": [{"name": f"slot{slot}", "source": part, "extruder": slot}],
            }
            for slot in case["slots"]
        ]
        manifest = folder / "manifest.json"
        manifest.write_text(json.dumps({"objects": objects}), encoding="utf-8")
    elif case.get("overhang_part"):
        part = _overhang_part(folder / "part.stl")
        objects = [
            {
                "name": f"slot{slot}",
                "transform": f"1 0 0 0 1 0 0 0 1 {case.get('x0', 60.0)} {case.get('y0', 40.0)} 0",
                "parts": [{"name": f"slot{slot}", "source": part, "extruder": slot}],
            }
            for slot in case["slots"]
        ]
        extra = {k: case[k] for k in ("project_overrides",) if k in case}
        manifest = folder / "manifest.json"
        manifest.write_text(json.dumps({"objects": objects, **extra}), encoding="utf-8")
    else:
        extra = {k: case[k] for k in ("project_overrides",) if k in case}
        manifest = _grid_manifest(
            folder,
            case["slots"],
            x0=case.get("x0", 60.0),
            y0=case.get("y0", 40.0),
            cols=case.get("cols", 6),
            part_size=case.get("part_size", (14.0, 10.0, 3.0)),
            **extra,
        )
    plate = folder / "plate.3mf"
    status = (
        _ultimate_status()
        if case.get("ams_status") == "ultimate"
        else (_x2d_ams_status() if case.get("ams_status") == "x2d_ams" else None)
    )
    result: Dict[str, Any] = {"case": case["name"]}
    try:
        packed = bambu_3mf_pack.pack_from_manifest(
            manifest,
            plate,
            printer=case["printer"],
            mode=case.get("mode"),
            material=case.get("material"),
            nozzle=case.get("nozzle"),
            hotends=case.get("hotends"),
            filament_nozzles=case.get("filament_nozzles"),
            ams_status=status,
            auto_arrange=bool(case.get("auto_arrange")),
        )
    except ValueError as exc:
        return {**result, "ok": False, "detail": f"pack refused: {exc}"}
    audit = bambu_3mf_pack.audit_3mf(plate)
    cad_cmd = [
        sys.executable, str(SCRIPTS / "bambu_cad_preview.py"), "inspect", "--input", str(plate), "--no-render",
        "--profile", "simple-block", "--receipt", str(folder / "cad-preview-receipt.json"),
    ]
    if case.get("overhang_part"):
        cad_cmd += ["--accept", "overhang=1"]
    subprocess.run(cad_cmd, capture_output=True, check=False)
    slice_cmd = [
        sys.executable, str(SCRIPTS / "bambu_slice_gate.py"), "slice", "--input", str(plate), "--outputdir", str(folder / "out"),
        "--bambu-studio", str(studio), "--cad-receipt", str(folder / "cad-preview-receipt.json"), "--allow-no-png-ci",
    ]
    if status is not None:
        status_path = folder / "status.json"
        status_path.write_text(json.dumps(status, indent=2), encoding="utf-8")
        slice_cmd += ["--check-runway", "--status-file", str(status_path)]
    proc = subprocess.run(slice_cmd, capture_output=True, text=True, check=False)
    try:
        verdict = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return {**result, "ok": False, "detail": f"slice gate output unreadable: {(proc.stdout + proc.stderr)[-300:]}"}
    if proc.returncode != 0:
        return {**result, "ok": False, "detail": f"slice gate exited {proc.returncode}: {verdict.get('blockers')}"}
    summary = verdict.get("slice_summary") or {}
    raw_blockers = list(verdict.get("blockers") or [])
    # macOS Bambu Studio renders plate_1.png reliably; only suppress the missing-thumbnail blocker on headless Linux.
    blockers = [b for b in raw_blockers if sys.platform == "darwin" or THUMBNAIL_BLOCKER not in b]
    groups = ""
    group_map: Dict[str, str] = {}
    sliced = verdict.get("exported_3mf_path")
    if sliced and Path(sliced).is_file():
        with zipfile.ZipFile(sliced) as zf:
            info = zf.read("Metadata/slice_info.config").decode("utf-8", "replace")
            pairs = re.findall(r'<filament id="(\d+)"[^>]*group_id="(\d+)"', info)
            groups = " ".join(f"{f}>{g}" for f, g in pairs)
            group_map = dict(pairs)
            if case.get("expect_material_type") or case.get("expect_nozzle_temp"):
                sproj = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))
                ftypes = [str(x).upper() for x in (sproj.get("filament_type") or [])]
                ntemps = [str(x) for x in (sproj.get("nozzle_temperature") or [])]
                want_type = str(case.get("expect_material_type") or "").upper()
                want_temp = str(case.get("expect_nozzle_temp") or "")
                if want_type and (not ftypes or ftypes[0] != want_type):
                    blockers.append(f"expected sliced filament_type={want_type}, got {ftypes[:2]}")
                if want_temp and (not ntemps or ntemps[0] != want_temp):
                    blockers.append(f"expected sliced nozzle_temperature={want_temp}, got {ntemps[:3]}")
    distinct_groups = len(set(group_map.values()))
    if case.get("expected_nozzles"):
        if not sliced or not Path(sliced).is_file():
            blockers.append("missing exported .gcode.3mf to verify sliced nozzles")
        else:
            _, sliced_nozzles = bambu_preflight.plate_nozzle_info(Path(sliced))
            for slot, want_ext in case["expected_nozzles"].items():
                got_ext = sliced_nozzles.get(int(slot))
                if got_ext != int(want_ext):
                    blockers.append(f"expected filament {slot} on extruder {want_ext}, got {got_ext}")
    if "expected_groups" in case and distinct_groups != case["expected_groups"]:
        blockers.append(f"expected {case['expected_groups']} distinct hotend group(s), got {distinct_groups} ({groups})")
    if "min_groups" in case and distinct_groups < case["min_groups"]:
        blockers.append(f"expected >= {case['min_groups']} distinct hotend group(s), got {distinct_groups} ({groups})")
    ok = audit["verdict"] == "PROCEED" and summary.get("return_code") == 0 and not summary.get("warning_message") and not blockers
    detail = (
        f"rc={summary.get('return_code')} {summary.get('prediction_seconds', 0) // 60}min {summary.get('weight_g')}g "
        f"preset={packed['preset']} filament>group: {groups}"
    )
    if not ok:
        detail += f" | audit={audit['verdict']} {audit['errors']} warning={summary.get('warning_message')!r} blockers={blockers}"
    return {**result, "ok": ok, "detail": detail}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bambu-studio", default=str(bambu_slice_gate.DEFAULT_BAMBU_STUDIO_BIN), help="Bambu Studio CLI binary.")
    parser.add_argument("--only", default=None, help="Run only cases whose name contains any comma- or pipe-separated term (e.g. arrange,petg).")
    parser.add_argument("--keep", default=None, help="Keep plates and slices in this folder instead of a temporary one.")
    args = parser.parse_args(argv)
    studio = Path(args.bambu_studio)
    if not studio.exists():
        print(f"Bambu Studio CLI not found at {studio}; pass --bambu-studio.", file=sys.stderr)
        return 2
    if args.only:
        terms = [t.strip().lower() for t in re.split(r"[,|]", args.only) if t.strip()]
        cases = [c for c in CASES if any(t in c["name"].lower() or t == c["printer"].lower() for t in terms)]
        if not cases:
            print(f"No check cases matched --only {args.only!r}.", file=sys.stderr)
            return 2
    else:
        cases = list(CASES)
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(args.keep) if args.keep else Path(tmp)
        workdir.mkdir(parents=True, exist_ok=True)
        results = [run_case(case, studio, workdir) for case in cases]
    for r in results:
        print(f"{'PASS' if r['ok'] else 'FAIL'}  {r['case']:30s} {r['detail']}")
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
