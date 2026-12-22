"""Unit tests for scripts/bambu_preflight.py, bambu_3mf_pack.py, bambu_cad_preview.py, and bambu_slice_gate.py."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bambu_3mf_pack  # noqa: E402
import bambu_cad_preview  # noqa: E402
import bambu_fit_test  # noqa: E402
import bambu_guide  # noqa: E402
import bambu_log  # noqa: E402
import bambu_measurements  # noqa: E402
import bambu_preflight  # noqa: E402
import bambu_release  # noqa: E402
import bambu_slice_gate  # noqa: E402
import bambu_viewer  # noqa: E402
from test_bambu_release import attempt, candidate, studio  # noqa: E402,F401


def _make_box_stl(path: Path, dx: float, dy: float, dz: float, z0: float = 0.0, drop_last_face: bool = False) -> Path:
    """Write a watertight ASCII STL box centered at XY=0 with Z in [z0, z0+dz]."""
    hx, hy = dx / 2.0, dy / 2.0
    z1 = z0 + dz
    v = [
        (-hx, -hy, z0), (hx, -hy, z0), (hx, hy, z0), (-hx, hy, z0),
        (-hx, -hy, z1), (hx, -hy, z1), (hx, hy, z1), (-hx, hy, z1),
    ]
    tris = [
        (0, 2, 1), (0, 3, 2),  # bottom
        (4, 5, 6), (4, 6, 7),  # top
        (0, 1, 5), (0, 5, 4),  # front
        (2, 3, 7), (2, 7, 6),  # back
        (0, 4, 7), (0, 7, 3),  # left
        (1, 2, 6), (1, 6, 5),  # right
    ]
    if drop_last_face:
        tris = tris[:-1]
    lines = ["solid box"]
    for a, b, c in tris:
        lines.append("  facet normal 0 0 1")
        lines.append("    outer loop")
        for idx in (a, b, c):
            x, y, z = v[idx]
            lines.append(f"      vertex {x:.4f} {y:.4f} {z:.4f}")
        lines.append("    endloop")
        lines.append("  endfacet")
    lines.append("endsolid box")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _sample_raw_status(remain_slot4: int = 80, remain_slot3: int = 50) -> dict:
    return {
        "state": "IDLE",
        "print_error": 0,
        "printer": {"name": "TestPrinter", "model": "P2S", "host": "127.0.0.1"},
        "job": {"name": "", "percent": 0, "current_layer": 0, "total_layers": 0, "remaining_minutes": 0},
        "temperatures": {"bed_temper": 25.0, "bed_target_temper": 0.0, "nozzle_temper": 28.0, "nozzle_target_temper": 0.0},
        "ams": {
            "ams": {
                "ams": [
                    {
                        "id": "0",
                        "tray": [
                            {"id": "0", "tray_color": "FFFFFFFF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "state": 11, "remain": 75, "tray_weight": "1000"},
                            {"id": "1", "tray_color": "C12E1FFF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "state": 11, "remain": 60, "tray_weight": "1000"},
                            {"id": "2", "tray_color": "0A2989FF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "state": 27, "remain": remain_slot3, "tray_weight": "1000"},
                            {"id": "3", "tray_color": "F4EE2AFF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "state": 11, "remain": remain_slot4, "tray_weight": "1000"},
                        ],
                    }
                ]
            }
        },
    }


def _make_executable(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# --- bambu_preflight.py tests ---


def test_preflight_status_normalizes_ams_slots_and_remain_grams(tmp_path: Path) -> None:
    raw = _sample_raw_status(remain_slot4=-1, remain_slot3=42)
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps(raw), encoding="utf-8")

    norm = bambu_preflight.fetch_status(status_file=str(status_file))
    assert norm["state"] == "IDLE"
    assert len(norm["ams_slots"]) == 4
    assert norm["ams_slots"][0]["hex"] == "#FFFFFF"
    assert norm["ams_slots"][0]["remain_grams"] == 750.0
    assert norm["ams_slots"][2]["state"] == 27
    assert norm["ams_slots"][2]["remain_grams"] == 420.0
    assert norm["ams_slots"][3]["remain_unknown"] is True
    assert norm["ams_slots"][3]["remain_grams"] is None


def test_preflight_status_retries_with_bambu_host_on_ssdp_miss(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cli = _make_executable(
        tmp_path / "bambu",
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "if not os.environ.get('BAMBU_HOST'):\n"
        "    sys.stderr.write('SSDP discovery failed\\n')\n"
        "    sys.exit(1)\n"
        f"print(json.dumps({json.dumps(_sample_raw_status())}))\n",
    )
    monkeypatch.setenv("BAMBU_HOST", "127.0.0.1")
    norm = bambu_preflight.fetch_status(cli_override=str(fake_cli))
    assert norm["state"] == "IDLE"
    assert len(norm["ams_slots"]) == 4


def test_preflight_status_missing_cli_fails_loudly(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("BAMBU_CLI_PATH", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(bambu_preflight, "DEFAULT_BAMBU_CLI_CANDIDATES", ())
    with pytest.raises(FileNotFoundError, match="bambu CLI not found"):
        bambu_preflight.fetch_status()


def test_preflight_doctor_reports_core_ok_and_optional_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cli = _make_executable(tmp_path / "bambu", "#!/bin/sh\nexit 0\n")
    fake_studio = _make_executable(tmp_path / "BambuStudio", "#!/bin/sh\nexit 0\n")
    _make_executable(tmp_path / "cua-driver", "#!/bin/sh\nexit 0\n")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ.get('PATH', '')}")
    monkeypatch.setattr(bambu_preflight.importlib.util, "find_spec", lambda name: None if name == "manifold3d" else object())

    report = bambu_preflight.run_doctor(cli_override=str(fake_cli), studio_override=str(fake_studio))
    assert report["verdict"] == "OK"
    assert report["optional_3d_libs"]["manifold3d"] == "optional_missing"


def test_preflight_runway_active_slot_unknown_runway_deficit_and_unsliced_fail_closed(tmp_path: Path) -> None:
    result_json = tmp_path / "result.json"
    result_json.write_text(
        json.dumps(
            {
                "return_code": 0,
                "warning_message": "",
                "sliced_plates": [
                    {
                        "filaments": [
                            {"id": 3, "total_used_g": 100.0},
                            {"id": 4, "total_used_g": 20.0},
                        ]
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # Active slot 3 (state=27) has 500g, slot 4 has remain=-1 -> UNKNOWN_RUNWAY (non-blocking warning)
    status_unknown = bambu_preflight.normalize_printer_status(_sample_raw_status(remain_slot4=-1, remain_slot3=50))
    req = bambu_preflight.extract_required_grams(result_json)
    res_unknown = bambu_preflight.evaluate_runway(req, status_unknown)
    assert res_unknown["verdict"] == "UNKNOWN_RUNWAY"
    assert any("remain=-1" in w for w in res_unknown["warnings"])

    # Slot 3 short (50g available vs 115g needed with 15% buffer) -> BLOCKED
    status_short = bambu_preflight.normalize_printer_status(_sample_raw_status(remain_slot4=80, remain_slot3=5))
    res_short = bambu_preflight.evaluate_runway(req, status_short)
    assert res_short["verdict"] == "BLOCKED"
    assert any("Slot A3 short" in b for b in res_short["blockers"])

    # Unsliced .3mf without Metadata/slice_info.config -> fails closed
    unsliced = tmp_path / "unsliced.3mf"
    with zipfile.ZipFile(unsliced, "w") as zf:
        zf.writestr("3D/3dmodel.model", "<model/>")
    with pytest.raises(ValueError, match="unsliced .3mf"):
        bambu_preflight.extract_required_grams(unsliced)

    # Sliced .gcode.3mf with Metadata/slice_info.config -> extracts grams cleanly
    sliced = tmp_path / "sliced.gcode.3mf"
    with zipfile.ZipFile(sliced, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            '<?xml version="1.0"?><config><plate><filament id="3" used_g="45.5"/></plate></config>',
        )
    assert bambu_preflight.extract_required_grams(sliced) == {3: 45.5}


# --- bambu_3mf_pack.py tests ---


def _write_npy_bytes(shape: tuple, descr: str, flat_values: list) -> bytes:
    """Create a valid NPY v1.0 buffer using Python stdlib only."""
    header_dict = f"{{'descr': {descr!r}, 'fortran_order': False, 'shape': {shape!r}, }}"
    preamble_len = 10
    pad_len = 16 - ((preamble_len + len(header_dict) + 1) % 16)
    header = (header_dict + (" " * pad_len) + "\n").encode("latin1")
    fmt_char = bambu_3mf_pack.NPY_DTYPE_MAP[descr.lstrip("<>=|")]
    payload = struct.pack(f"<{len(flat_values)}{fmt_char}", *flat_values)
    return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header + payload


def _make_box_npz(path: Path, dx: float, dy: float, dz: float, tri_colors: list) -> Path:
    """Write a watertight box .npz with 12 triangles and 0-based tri_colors using stdlib only."""
    hx, hy = dx / 2.0, dy / 2.0
    verts = [
        -hx, -hy, 0.0, hx, -hy, 0.0, hx, hy, 0.0, -hx, hy, 0.0,
        -hx, -hy, dz, hx, -hy, dz, hx, hy, dz, -hx, hy, dz,
    ]
    faces = [
        0, 2, 1, 0, 3, 2,
        4, 5, 6, 4, 6, 7,
        0, 1, 5, 0, 5, 4,
        2, 3, 7, 2, 7, 6,
        0, 4, 7, 0, 7, 3,
        1, 2, 6, 1, 6, 5,
    ]
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("vertices.npy", _write_npy_bytes((8, 3), "<f4", verts))
        zf.writestr("faces.npy", _write_npy_bytes((12, 3), "<i4", faces))
        zf.writestr("tri_colors.npy", _write_npy_bytes((len(tri_colors),), "<i4", tri_colors))
    return path


def test_remap_paint_single_pass_and_in_place_atomic(tmp_path: Path) -> None:
    xml_in = '<triangle v1="0" v2="1" v3="2" paint_color="4"/><triangle v1="0" v2="1" v3="2" paint_color="8"/><triangle v1="0" v2="1" v3="2" paint_color="0C"/><triangle v1="0" v2="1" v3="2" paint_color="1C"/>'
    mapping = bambu_3mf_pack.parse_slot_remap("4:0C,8:1C,0C:8,1C:4")
    xml_out = bambu_3mf_pack.remap_paint_colors_xml(xml_in, mapping)
    tokens = bambu_3mf_pack.PAINT_ATTR_RE.findall(xml_out)
    assert tokens == ["0C", "1C", "8", "4"]

    # In-place remapping (src == dst) must not truncate or lose non-model members
    archive = tmp_path / "inplace.3mf"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("3D/Objects/object_1.model", f"<model>{xml_in}</model>")
        zf.writestr("Metadata/keep.txt", "preserved-data")
    res = bambu_3mf_pack.remap_3mf_paint_colors(archive, archive, mapping)
    assert res["files_modified"] == 1
    with zipfile.ZipFile(archive, "r") as zf:
        assert bambu_3mf_pack.PAINT_ATTR_RE.findall(zf.read("3D/Objects/object_1.model").decode("utf-8")) == [
            "0C", "1C", "8", "4"
        ]
        assert zf.read("Metadata/keep.txt") == b"preserved-data"


def test_npz_tri_colors_parity_between_preview_and_packer(tmp_path: Path) -> None:
    tri_colors = [0, 1, 2, 3, 0, 1, 2, 3, 0, 1, 2, 3]
    npz_path = _make_box_npz(tmp_path / "colored_box.npz", 30.0, 30.0, 72.0, tri_colors)

    # Preview inspects .npz directly with 0-based tri_colors -> slots 1, 2, 3, 4
    preview = bambu_cad_preview.inspect_cad(
        npz_path,
        profile="detailed-character",
        render_png=True,
        out_png=tmp_path / "npz_turnaround.png",
        receipt_path=tmp_path / "npz_rcpt.json",
    )
    assert preview["verdict"] == "PASS", preview
    assert preview["plate_summary"]["extruders_used"] == [1, 2, 3, 4]
    assert preview["png_generated"] is True
    assert Path(preview["png_path"]).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    # Pack the same .npz and verify packed .3mf uses the exact same slots 1, 2, 3, 4
    packed = tmp_path / "colored_box.3mf"
    _pack_helper(
        tmp_path,
        {
            "preset": "0.24mm Standard @BBL P2S",
            "flush_multiplier": "0.80",
            "objects": [
                {
                    "name": "ColoredBox",
                    "extruder": 1,
                    "transform": "1 0 0 0 1 0 0 0 1 100.0 100.0 0.0",
                    "parts": [{"name": "ColoredBox", "source": str(npz_path), "extruder": 1}],
                }
            ],
        },
        packed,
    )
    packed_preview = bambu_cad_preview.inspect_cad(packed, render_png=False, receipt_path=tmp_path / "packed_rcpt.json")
    assert packed_preview["plate_summary"]["extruders_used"] == [1, 2, 3, 4]
    with zipfile.ZipFile(packed, "r") as zf:
        codes = bambu_3mf_pack.PAINT_ATTR_RE.findall(zf.read("3D/Objects/object_1.model").decode("utf-8"))
    assert codes[:4] == ["4", "8", "0C", "1C"]


def test_nested_components_resolved_and_dangling_components_blocked(tmp_path: Path) -> None:
    stl_box = _make_box_stl(tmp_path / "leaf.stl", 30.0, 30.0, 72.0)
    base_3mf = tmp_path / "base.3mf"
    _pack_helper(
        tmp_path,
        {
            "preset": "0.24mm Standard @BBL P2S",
            "objects": [
                {
                    "name": "Leaf",
                    "extruder": 1,
                    "transform": "1 0 0 0 1 0 0 0 1 100.0 100.0 0.0",
                    "parts": [{"name": "Leaf", "source": str(stl_box), "extruder": 1}],
                }
            ],
        },
        base_3mf,
    )

    # Rewrite 3D/3dmodel.model so build item 100 -> assembly 200 -> sub-model leaf 1 (2 levels of nesting)
    nested_3mf = tmp_path / "nested.3mf"
    with zipfile.ZipFile(base_3mf, "r") as zin, zipfile.ZipFile(nested_3mf, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "3D/3dmodel.model":
                data = (
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
                    'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">\n'
                    ' <resources>\n'
                    '  <object id="200" type="model"><components>\n'
                    '   <component p:path="/3D/Objects/object_1.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 10 0 0"/>\n'
                    '  </components></object>\n'
                    '  <object id="100" type="model"><components>\n'
                    '   <component objectid="200" transform="1 0 0 0 1 0 0 0 1 0 5 0"/>\n'
                    '  </components></object>\n'
                    ' </resources>\n'
                    ' <build><item objectid="100" transform="1 0 0 0 1 0 0 0 1 90 95 0"/></build>\n'
                    '</model>\n'
                ).encode("utf-8")
            zout.writestr(info, data)

    audit_nested = bambu_3mf_pack.audit_3mf(nested_3mf)
    assert audit_nested["verdict"] == "PROCEED", audit_nested
    assert audit_nested["objects"][0]["x_min"] == 85.0  # (90+10) - 15
    assert audit_nested["objects"][0]["y_min"] == 85.0  # (95+5) - 15

    cad_nested = bambu_cad_preview.inspect_cad(nested_3mf, profile="detailed-character", render_png=False, receipt_path=tmp_path / "n.json")
    assert cad_nested["verdict"] == "PASS", cad_nested
    assert cad_nested["objects"][0]["size_mm"] == [30.0, 30.0, 72.0]

    # Dangling component reference must BLOCK both auditor and CAD previewer
    dangling_3mf = tmp_path / "dangling.3mf"
    with zipfile.ZipFile(nested_3mf, "r") as zin, zipfile.ZipFile(dangling_3mf, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "3D/3dmodel.model":
                text = data.decode("utf-8").replace(
                    '<component objectid="200" transform="1 0 0 0 1 0 0 0 1 0 5 0"/>',
                    '<component objectid="200" transform="1 0 0 0 1 0 0 0 1 0 5 0"/>\n'
                    '   <component objectid="999" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>',
                )
                data = text.encode("utf-8")
            zout.writestr(info, data)
    assert bambu_3mf_pack.audit_3mf(dangling_3mf)["verdict"] == "BLOCKED"
    assert bambu_cad_preview.inspect_cad(dangling_3mf, render_png=False, receipt_path=tmp_path / "d.json")["verdict"] == "BLOCKED"


def _pack_helper(tmp_path: Path, manifest: dict, out_path: Path) -> dict:
    """Write manifest JSON and pack via bambu_3mf_pack.pack_from_manifest."""
    mpath = tmp_path / f"{out_path.stem}_manifest.json"
    mpath.write_text(json.dumps(manifest), encoding="utf-8")
    return bambu_3mf_pack.pack_from_manifest(mpath, out_path)


def test_pack_and_audit_roundtrip_and_failure_gates(tmp_path: Path) -> None:
    stl_a = _make_box_stl(tmp_path / "part_a.stl", 40.0, 40.0, 72.0)
    stl_b = _make_box_stl(tmp_path / "part_b.stl", 40.0, 40.0, 72.0)

    manifest = {
        "preset": "0.24mm Standard @BBL P2S",
        "flush_multiplier": "0.80",
        "objects": [
            {
                "name": "ObjA",
                "extruder": 1,
                "transform": "1 0 0 0 1 0 0 0 1 70.0 120.0 0.0",
                "parts": [{"name": "ObjA", "source": str(stl_a), "extruder": 1}],
            },
            {
                "name": "ObjB",
                "extruder": 3,
                "transform": "1 0 0 0 1 0 0 0 1 150.0 120.0 0.0",
                "parts": [{"name": "ObjB", "source": str(stl_b), "extruder": 3}],
            },
        ],
    }
    out_3mf = tmp_path / "valid_plate.3mf"
    _pack_helper(tmp_path, manifest, out_3mf)

    audit_ok = bambu_3mf_pack.audit_3mf(out_3mf)
    assert audit_ok["verdict"] == "PROCEED", audit_ok

    # HueForge 100% rectilinear infill must be blocked
    hf_3mf = tmp_path / "hueforge_bad.3mf"
    _pack_helper(
        tmp_path,
        {
            **manifest,
            "preset": "0.08mm High Quality @BBL P2S",
            "project_overrides": {
                "sparse_infill_density": "100%",
                "sparse_infill_pattern": "rectilinear",
            },
        },
        hf_3mf,
    )
    audit_hf = bambu_3mf_pack.audit_3mf(hf_3mf)
    assert audit_hf["verdict"] == "BLOCKED"
    assert any("alignedrectilinear" in b for b in audit_hf["errors"])

    # Low flush_multiplier (< 0.75) on multi-color plate must block unless allowed
    low_flush_3mf = tmp_path / "low_flush.3mf"
    _pack_helper(tmp_path, {**manifest, "flush_multiplier": "0.55"}, low_flush_3mf)
    assert bambu_3mf_pack.audit_3mf(low_flush_3mf)["verdict"] == "BLOCKED"
    assert bambu_3mf_pack.audit_3mf(low_flush_3mf, allow_low_flush_blocks=True)["verdict"] == "PROCEED"

    # Overlapping objects must block
    overlap_3mf = tmp_path / "overlap.3mf"
    _pack_helper(
        tmp_path,
        {
            **manifest,
            "objects": [
                {
                    "name": "ObjA",
                    "extruder": 1,
                    "transform": "1 0 0 0 1 0 0 0 1 100.0 100.0 0.0",
                    "parts": [{"name": "ObjA", "source": str(stl_a), "extruder": 1}],
                },
                {
                    "name": "ObjB",
                    "extruder": 3,
                    "transform": "1 0 0 0 1 0 0 0 1 110.0 100.0 0.0",
                    "parts": [{"name": "ObjB", "source": str(stl_b), "extruder": 3}],
                },
            ],
        },
        overlap_3mf,
    )
    audit_overlap = bambu_3mf_pack.audit_3mf(overlap_3mf)
    assert audit_overlap["verdict"] == "BLOCKED"
    assert any("collide" in b or "overlap" in b or "clearance" in b for b in audit_overlap["errors"])

    # 4mm gap between two 40mm boxes (centers 44mm apart) must block under default 6mm clearance rule
    tight_gap_3mf = tmp_path / "tight_gap.3mf"
    _pack_helper(
        tmp_path,
        {
            **manifest,
            "objects": [
                {
                    "name": "ObjA",
                    "extruder": 1,
                    "transform": "1 0 0 0 1 0 0 0 1 70.0 100.0 0.0",
                    "parts": [{"name": "ObjA", "source": str(stl_a), "extruder": 1}],
                },
                {
                    "name": "ObjB",
                    "extruder": 3,
                    "transform": "1 0 0 0 1 0 0 0 1 114.0 100.0 0.0",
                    "parts": [{"name": "ObjB", "source": str(stl_b), "extruder": 3}],
                },
            ],
        },
        tight_gap_3mf,
    )
    audit_tight = bambu_3mf_pack.audit_3mf(tight_gap_3mf)
    assert audit_tight["verdict"] == "BLOCKED"
    assert audit_tight["min_gap_mm"] == 6.0

    # Object overlapping the configured Prime Tower (+ brim) zone must block
    tower_hit_3mf = tmp_path / "tower_hit.3mf"
    _pack_helper(
        tmp_path,
        {
            **manifest,
            "objects": [
                {
                    "name": "TowerCrash",
                    "extruder": 1,
                    "transform": "1 0 0 0 1 0 0 0 1 180.0 220.0 0.0",
                    "parts": [{"name": "TowerCrash", "source": str(stl_a), "extruder": 1}],
                }
            ],
        },
        tower_hit_3mf,
    )
    audit_tower = bambu_3mf_pack.audit_3mf(tower_hit_3mf)
    assert audit_tower["verdict"] == "BLOCKED"
    assert any("Prime Tower" in e for e in audit_tower["errors"])

    # Missing parent <object> extruder metadata must be caught even when child <part> has extruder
    missing_parent = tmp_path / "missing_parent_ext.3mf"
    with zipfile.ZipFile(out_3mf, "r") as zin, zipfile.ZipFile(missing_parent, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "Metadata/model_settings.config":
                text = data.decode("utf-8").replace('    <metadata key="extruder" value="3"/>\n', "", 1)
                data = text.encode("utf-8")
            zout.writestr(info, data)
    audit_mp = bambu_3mf_pack.audit_3mf(missing_parent)
    assert audit_mp["verdict"] == "BLOCKED"
    assert any("extruder" in b.lower() for b in audit_mp["errors"])


# --- bambu_cad_preview.py tests ---


def test_cad_preview_passes_72mm_watertight_and_blocks_43mm_floating_or_open(tmp_path: Path) -> None:
    stl_72 = _make_box_stl(tmp_path / "tall.stl", 35.0, 35.0, 72.0, z0=0.0)
    packed_72 = tmp_path / "tall_plate.3mf"
    _pack_helper(
        tmp_path,
        {
            "preset": "0.16mm High Quality @BBL P2S",
            "flush_multiplier": "0.80",
            "objects": [
                {
                    "name": "Hero72",
                    "extruder": 3,
                    "transform": "1 0 0 0 1 0 0 0 1 128.0 128.0 0.0",
                    "parts": [{"name": "Hero72", "source": str(stl_72), "extruder": 3}],
                }
            ],
        },
        packed_72,
    )
    rcpt_path = tmp_path / "cad-preview-receipt.json"
    receipt = bambu_cad_preview.inspect_cad(
        packed_72,
        profile="detailed-character",
        render_png=True,
        receipt_path=rcpt_path,
    )
    assert receipt["verdict"] == "PASS", receipt
    assert receipt["input_sha256"] == bambu_cad_preview.sha256_file(packed_72)
    assert receipt["timestamp"].endswith("Z")
    assert receipt["png_generated"] is True
    assert Path(receipt["png_path"]).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert rcpt_path.is_file()

    # 43mm detailed character -> BLOCKED
    stl_43 = _make_box_stl(tmp_path / "mini43.stl", 30.0, 30.0, 43.0, z0=0.0)
    res_43 = bambu_cad_preview.inspect_cad(stl_43, profile="detailed-character", render_png=False, receipt_path=tmp_path / "r43.json")
    assert res_43["verdict"] == "BLOCKED"
    assert any("70.0mm" in b for b in res_43["blockers"])

    # Same 43mm mesh under simple-block -> PASS
    res_43_block = bambu_cad_preview.inspect_cad(stl_43, profile="simple-block", render_png=False, receipt_path=tmp_path / "r43b.json")
    assert res_43_block["verdict"] == "PASS"

    # Floating above Z=0 -> BLOCKED
    stl_float = _make_box_stl(tmp_path / "float.stl", 30.0, 30.0, 40.0, z0=1.5)
    res_float = bambu_cad_preview.inspect_cad(stl_float, render_png=False, receipt_path=tmp_path / "rfloat.json")
    assert res_float["verdict"] == "BLOCKED"
    assert any("floats above Z=0" in b for b in res_float["blockers"])

    # Non-watertight open edges -> BLOCKED
    stl_open = _make_box_stl(tmp_path / "open.stl", 30.0, 30.0, 40.0, z0=0.0, drop_last_face=True)
    res_open = bambu_cad_preview.inspect_cad(stl_open, render_png=False, receipt_path=tmp_path / "ropen.json")
    assert res_open["verdict"] == "BLOCKED"
    assert any("not watertight" in b for b in res_open["blockers"])


# --- bambu_slice_gate.py tests ---


def test_slice_gate_happy_path_relative_export_arg_and_fail_closed_checks(tmp_path: Path) -> None:
    stl_a = _make_box_stl(tmp_path / "a.stl", 35.0, 35.0, 72.0)
    stl_b = _make_box_stl(tmp_path / "b.stl", 35.0, 35.0, 72.0)
    plate = tmp_path / "multi_plate.3mf"
    _pack_helper(
        tmp_path,
        {
            "preset": "0.24mm Standard @BBL P2S",
            "flush_multiplier": "0.80",
            "objects": [
                {
                    "name": "A",
                    "extruder": 1,
                    "transform": "1 0 0 0 1 0 0 0 1 70.0 120.0 0.0",
                    "parts": [{"name": "A", "source": str(stl_a), "extruder": 1}],
                },
                {
                    "name": "B",
                    "extruder": 3,
                    "transform": "1 0 0 0 1 0 0 0 1 140.0 120.0 0.0",
                    "parts": [{"name": "B", "source": str(stl_b), "extruder": 3}],
                },
            ],
        },
        plate,
    )

    rcpt_path = tmp_path / "cad-preview-receipt.json"
    receipt = bambu_cad_preview.inspect_cad(plate, profile="detailed-character", render_png=False, receipt_path=rcpt_path)
    # Mark png_generated=True for happy-path test regardless of CI Pillow availability
    saved_rcpt = json.loads(rcpt_path.read_text(encoding="utf-8"))
    saved_rcpt["png_generated"] = True
    saved_rcpt["png_path"] = str(tmp_path / "turnaround.png")
    rcpt_path.write_text(json.dumps(saved_rcpt), encoding="utf-8")

    # Fake BambuStudio binary that asserts --export-3mf is bare relative, writes result.json + exported .gcode.3mf with plate_1.png
    fake_studio = _make_executable(
        tmp_path / "FakeBambuStudio",
        "#!/usr/bin/env python3\n"
        "import json, sys, zipfile\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "outdir = Path(args[args.index('--outputdir') + 1])\n"
        "export_arg = args[args.index('--export-3mf') + 1]\n"
        "assert '/' not in export_arg and '\\\\' not in export_arg, f'non-relative export arg: {export_arg}'\n"
        "outdir.mkdir(parents=True, exist_ok=True)\n"
        "(outdir / 'result.json').write_text(json.dumps({\n"
        "    'return_code': 0,\n"
        "    'warning_message': '',\n"
        "    'sliced_plates': [{'prediction': 3600, 'weight': 42.0, 'filaments': [{'id': 1, 'total_used_g': 20.0}, {'id': 3, 'total_used_g': 22.0}]}]\n"
        "}))\n"
        "with zipfile.ZipFile(outdir / export_arg, 'w') as zf:\n"
        "    zf.writestr('Metadata/plate_1.png', b'\\x89PNG\\r\\n\\x1a\\nFAKE')\n",
    )
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps(_sample_raw_status(remain_slot4=80, remain_slot3=60)), encoding="utf-8")

    out_dir = tmp_path / "slice_out"
    report = bambu_slice_gate.run_slice_gate(
        input_path=plate,
        output_dir=out_dir,
        export_name=str(tmp_path / "abs_should_be_stripped" / "final_plate.gcode.3mf"),
        bambu_studio_bin=fake_studio,
        cad_receipt=rcpt_path,
        status_file=str(status_file),
    )
    assert report["verdict"] == "PROCEED", report
    assert report["export_3mf_arg"] == "final_plate.gcode.3mf"
    assert "/" not in report["export_3mf_arg"]
    assert report["plate_preview_png"] is not None
    assert Path(report["plate_preview_png"]).is_file()

    # Multi-color plate cannot bypass CAD receipt with --skip-cad-receipt
    blocked_skip = bambu_slice_gate.run_slice_gate(
        input_path=plate,
        output_dir=tmp_path / "out_skip",
        bambu_studio_bin=fake_studio,
        skip_cad_receipt=True,
    )
    assert blocked_skip["verdict"] == "BLOCKED"
    assert any("disallowed for multi-color" in b for b in blocked_skip["blockers"])

    # Stale receipt SHA-256 must block
    stale_rcpt = tmp_path / "stale-receipt.json"
    saved_rcpt["input_sha256"] = "0" * 64
    stale_rcpt.write_text(json.dumps(saved_rcpt), encoding="utf-8")
    blocked_stale = bambu_slice_gate.run_slice_gate(
        input_path=plate,
        output_dir=tmp_path / "out_stale",
        bambu_studio_bin=fake_studio,
        cad_receipt=stale_rcpt,
    )
    assert blocked_stale["verdict"] == "BLOCKED"
    assert any("SHA-256 mismatch" in b for b in blocked_stale["blockers"])

    # Warning message in result.json must block even when return_code == 0
    warn_json = tmp_path / "warn_result.json"
    warn_json.write_text(
        json.dumps({"return_code": 0, "warning_message": "Floating cantilever detected on object A", "sliced_plates": []}),
        encoding="utf-8",
    )
    blocked_warn = bambu_slice_gate.run_slice_gate(
        input_path=plate,
        output_dir=tmp_path / "out_warn",
        cad_receipt=rcpt_path,
        mock_result_json=warn_json,
    )
    assert blocked_warn["verdict"] == "BLOCKED"
    assert any("slice warning" in b for b in blocked_warn["blockers"])

    # Missing exported archive must block even when result.json has return_code=0,
    # and any stale plate_1.png from a prior run must be purged rather than reused.
    no_archive_studio = _make_executable(
        tmp_path / "NoArchiveStudio",
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "outdir = Path(args[args.index('--outputdir') + 1])\n"
        "outdir.mkdir(parents=True, exist_ok=True)\n"
        "(outdir / 'result.json').write_text(json.dumps({'return_code': 0, 'warning_message': '', 'sliced_plates': []}))\n",
    )
    stale_dir = tmp_path / "stale_out"
    stale_dir.mkdir()
    (stale_dir / "plate_1.png").write_bytes(b"\x89PNG\r\n\x1a\nOLDSTALE")
    blocked_no_archive = bambu_slice_gate.run_slice_gate(
        input_path=plate,
        output_dir=stale_dir,
        bambu_studio_bin=no_archive_studio,
        cad_receipt=rcpt_path,
    )
    assert blocked_no_archive["verdict"] == "BLOCKED"
    assert not (stale_dir / "plate_1.png").exists()
    assert any("missing" in b.lower() for b in blocked_no_archive["blockers"])

    # Corrupt exported archive must block
    corrupt_dir = tmp_path / "corrupt_out"
    corrupt_dir.mkdir()
    (corrupt_dir / "multi_plate.gcode.3mf").write_bytes(b"not-a-zip")
    ok_res_json = tmp_path / "ok_result.json"
    ok_res_json.write_text(json.dumps({"return_code": 0, "warning_message": "", "sliced_plates": []}), encoding="utf-8")
    blocked_corrupt = bambu_slice_gate.run_slice_gate(
        input_path=plate,
        output_dir=corrupt_dir,
        cad_receipt=rcpt_path,
        mock_result_json=ok_res_json,
    )
    assert blocked_corrupt["verdict"] == "BLOCKED"
    assert any("corrupt" in b.lower() for b in blocked_corrupt["blockers"])

    # Export path aliasing the input .3mf must fail BEFORE deleting anything, leaving source intact
    input_bytes_before = plate.read_bytes()
    with pytest.raises(ValueError, match="resolves to the input file"):
        bambu_slice_gate.run_slice_gate(
            input_path=plate,
            output_dir=plate.parent,
            export_name=plate.name,
            bambu_studio_bin=fake_studio,
            cad_receipt=rcpt_path,
        )
    assert plate.is_file() and plate.read_bytes() == input_bytes_before

    # Single-color utility part CAN pass with --skip-cad-receipt
    single_plate = tmp_path / "single.3mf"
    _pack_helper(
        tmp_path,
        {
            "preset": "0.24mm Standard @BBL P2S",
            "objects": [
                {
                    "name": "Bracket",
                    "extruder": 1,
                    "transform": "1 0 0 0 1 0 0 0 1 128.0 128.0 0.0",
                    "parts": [{"name": "Bracket", "source": str(stl_a), "extruder": 1}],
                }
            ],
        },
        single_plate,
    )
    ok_single = bambu_slice_gate.run_slice_gate(
        input_path=single_plate,
        output_dir=tmp_path / "out_single",
        bambu_studio_bin=fake_studio,
        skip_cad_receipt=True,
    )
    assert ok_single["verdict"] == "PROCEED", ok_single
    assert ok_single["cad_receipt"]["skipped"] is True


def test_preflight_decodes_tray_exist_bits_missed_rfid_and_ssdp_retry(tmp_path: Path) -> None:
    raw = _sample_raw_status()
    raw["ams"]["ams"]["tray_exist_bits"] = "f"
    raw["ams"]["ams"]["tray_is_bbl_bits"] = "3"
    raw["ams"]["ams"]["tray_read_done_bits"] = "7"
    raw["ams"]["ams"]["ams"][0]["tray"][2] = {"id": "2", "state": 9}
    raw["ams"]["ams"]["ams"][0]["tray"][3] = {"id": "3", "state": 1}

    norm = bambu_preflight.normalize_printer_status(raw)
    assert norm["ams_slots"][0]["present"] is True
    assert norm["ams_slots"][0]["rfid_verified"] is True
    assert norm["ams_slots"][0]["needs_manual_assignment"] is False
    assert norm["ams_slots"][2]["present"] is True
    assert norm["ams_slots"][2]["rfid_verified"] is False
    assert norm["ams_slots"][2]["needs_manual_assignment"] is True
    assert norm["ams_slots"][3]["present"] is True
    assert norm["ams_slots"][3]["needs_manual_assignment"] is True

    runway = bambu_preflight.evaluate_runway({1: 10.0, 3: 50.0}, norm)
    assert runway["verdict"] == "BLOCKED"
    assert any("without RFID/material assignment" in b for b in runway["blockers"])

    # Transient SSDP miss on first call succeeds cleanly on automatic retry
    counter_file = tmp_path / "calls.txt"
    flaky_cli = _make_executable(
        tmp_path / "flaky_bambu",
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        f"p = Path({str(counter_file)!r})\n"
        "n = int(p.read_text()) if p.exists() else 0\n"
        "p.write_text(str(n + 1))\n"
        "if n == 0:\n"
        "    sys.stderr.write('SSDP timeout\\n')\n"
        "    sys.exit(1)\n"
        f"print(json.dumps({json.dumps(_sample_raw_status())}))\n",
    )
    recovered = bambu_preflight.fetch_status(cli_override=str(flaky_cli), ssdp_retry_delay=0.0)
    assert recovered["state"] == "IDLE"
    assert int(counter_file.read_text()) == 2


def test_preflight_rejects_zeroed_rfid_tags_despite_bbl_bitmask() -> None:
    raw = _sample_raw_status()
    raw["ams"]["ams"]["tray_exist_bits"] = "f"
    raw["ams"]["ams"]["tray_is_bbl_bits"] = "f"
    raw["ams"]["ams"]["tray_read_done_bits"] = "f"
    trays = raw["ams"]["ams"]["ams"][0]["tray"]
    # Slot 1: real RFID tag UID + UUID + tray_id_name
    trays[0]["tag_uid"] = "EE6356AF00000100"
    trays[0]["tray_uuid"] = "B81E857C52284EF185FFB3D14C9D62D8"
    trays[0]["tray_id_name"] = "A00-W01"
    # Slot 3 & 4: manually configured Bambu profile with all-zero tag_uid & tray_uuid and remain=-1
    trays[2]["tag_uid"] = "0000000000000000"
    trays[2]["tray_uuid"] = "00000000000000000000000000000000"
    trays[2]["tray_id_name"] = ""
    trays[2]["tray_sub_brands"] = ""
    trays[2]["remain"] = -1
    trays[3]["tag_uid"] = "0000000000000000"
    trays[3]["tray_uuid"] = "00000000000000000000000000000000"
    trays[3]["tray_id_name"] = ""
    trays[3]["tray_sub_brands"] = ""
    trays[3]["remain"] = -1

    norm = bambu_preflight.normalize_printer_status(raw)
    s1, s3, s4 = norm["ams_slots"][0], norm["ams_slots"][2], norm["ams_slots"][3]
    assert s1["rfid_verified"] is True
    assert s1["rfid_uuid"] == "B81E857C52284EF185FFB3D14C9D62D8"
    assert s1["slot_assignment_source"] == "rfid"
    assert s3["rfid_verified"] is False
    assert s3["rfid_uuid"] is None
    assert s3["rfid_tag_uid"] is None
    assert s3["slot_assignment_source"] == "manual"
    assert s4["rfid_verified"] is False
    assert s4["slot_assignment_source"] == "manual"


def test_slice_gate_accepts_benign_success_string_and_reads_slice_info_metrics(tmp_path: Path) -> None:
    stl_a = _make_box_stl(tmp_path / "part.stl", 30.0, 30.0, 40.0)
    single_plate = tmp_path / "part_plate.3mf"
    _pack_helper(
        tmp_path,
        {
            "preset": "0.20mm Standard @BBL P2S",
            "objects": [
                {
                    "name": "Part",
                    "extruder": 1,
                    "transform": "1 0 0 0 1 0 0 0 1 128.0 128.0 0.0",
                    "parts": [{"name": "Part", "source": str(stl_a), "extruder": 1}],
                }
            ],
        },
        single_plate,
    )
    bambu29_studio = _make_executable(
        tmp_path / "Bambu29Studio",
        "#!/usr/bin/env python3\n"
        "import json, sys, zipfile\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "outdir = Path(args[args.index('--outputdir') + 1])\n"
        "export_arg = args[args.index('--export-3mf') + 1]\n"
        "outdir.mkdir(parents=True, exist_ok=True)\n"
        "(outdir / 'result.json').write_text(json.dumps({\n"
        "    'return_code': 0,\n"
        "    'error_string': 'Success.',\n"
        "    'warning_message': '',\n"
        "    'sliced_plates': [{'filaments': [{'id': 1, 'total_used_g': 15.0}]}]\n"
        "}))\n"
        "with zipfile.ZipFile(outdir / export_arg, 'w') as zf:\n"
        "    zf.writestr('Metadata/plate_1.png', b'\\x89PNG\\r\\n\\x1a\\nFAKE')\n"
        "    zf.writestr('Metadata/slice_info.config', "
        "'<config><plate><metadata key=\"prediction\" value=\"5540\"/><metadata key=\"weight\" value=\"22.25\"/></plate></config>')\n",
    )
    res = bambu_slice_gate.run_slice_gate(
        input_path=single_plate,
        output_dir=tmp_path / "b29_out",
        bambu_studio_bin=bambu29_studio,
        skip_cad_receipt=True,
    )
    assert res["verdict"] == "PROCEED", res
    assert res["slice_summary"]["prediction_seconds"] == 5540
    assert res["slice_summary"]["weight_g"] == 22.25


def test_audit_emits_arachne_and_coarse_multicolor_warnings(tmp_path: Path) -> None:
    stl_a = _make_box_stl(tmp_path / "a.stl", 30.0, 30.0, 40.0)
    stl_b = _make_box_stl(tmp_path / "b.stl", 30.0, 30.0, 40.0)
    plate = tmp_path / "warn_plate.3mf"
    _pack_helper(
        tmp_path,
        {
            "preset": "0.24mm Standard @BBL P2S",
            "flush_multiplier": "0.85",
            "project_overrides": {"wall_generator": "arachne"},
            "objects": [
                {
                    "name": "MultiWarn",
                    "extruder": 1,
                    "transform": "1 0 0 0 1 0 0 0 1 100.0 100.0 0.0",
                    "parts": [
                        {"name": "A", "source": str(stl_a), "extruder": 1},
                        {"name": "B", "source": str(stl_b), "extruder": 3},
                    ],
                }
            ],
        },
        plate,
    )
    audit = bambu_3mf_pack.audit_3mf(plate)
    assert audit["verdict"] == "PROCEED"
    assert any("arachne" in w.lower() for w in audit["warnings"])
    assert any("0.24mm" in w for w in audit["warnings"])


# --- v2 FDM physics checks, views, cross-section, auto-brim, measurements, fit tests, and viewer ---


def _write_multi_box_stl(path: Path, boxes: list) -> Path:
    """Write an ASCII STL containing multiple axis-aligned watertight boxes: [(x0,x1,y0,y1,z0,z1), ...]."""
    lines = ["solid multi"]
    tri_idx = [
        (0, 2, 1), (0, 3, 2),
        (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4),
        (2, 3, 7), (2, 7, 6),
        (0, 4, 7), (0, 7, 3),
        (1, 2, 6), (1, 6, 5),
    ]
    for x0, x1, y0, y1, z0, z1 in boxes:
        v = [
            (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
            (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
        ]
        for a, b, c in tri_idx:
            lines.append("  facet normal 0 0 1")
            lines.append("    outer loop")
            for idx in (a, b, c):
                x, y, z = v[idx]
                lines.append(f"      vertex {x:.4f} {y:.4f} {z:.4f}")
            lines.append("    endloop")
            lines.append("  endfacet")
    lines.append("endsolid multi")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_cad_preview_v2_physics_rules_and_baseline_acceptance(tmp_path: Path) -> None:
    # 1. Clean 20x20x20 cube -> zero findings
    cube = _make_box_stl(tmp_path / "cube.stl", 20.0, 20.0, 20.0, z0=0.0)
    r_cube = bambu_cad_preview.inspect_cad(cube, render_png=False, receipt_path=tmp_path / "r_cube.json")
    assert r_cube["verdict"] == "PASS"
    assert r_cube["findings"] == []

    # 2. Disconnected two shells + floating second shell -> triggers solids (fail) and floating (fail)
    two_shells = _write_multi_box_stl(
        tmp_path / "two.stl",
        [(0.0, 20.0, 0.0, 20.0, 0.0, 10.0), (40.0, 50.0, 0.0, 10.0, 5.0, 15.0)],
    )
    r_two = bambu_cad_preview.inspect_cad(two_shells, render_png=False, receipt_path=tmp_path / "r_two.json")
    assert r_two["verdict"] == "BLOCKED"
    rules_two = {f["rule"] for f in r_two["findings"]}
    assert "solids" in rules_two
    assert "floating" in rules_two

    # 3. Oversized build volume -> triggers build_volume (fail)
    huge = _make_box_stl(tmp_path / "huge.stl", 280.0, 40.0, 10.0, z0=0.0)
    r_huge = bambu_cad_preview.inspect_cad(huge, render_png=False, receipt_path=tmp_path / "r_huge.json")
    assert r_huge["verdict"] == "BLOCKED"
    assert any(f["rule"] == "build_volume" and f["severity"] == "fail" for f in r_huge["findings"])

    # 4. Thin wall (0.5mm slab) -> triggers min_wall (warn); skipped under profile='hueforge' and suppressible via accepted
    thin = _make_box_stl(tmp_path / "thin.stl", 20.0, 20.0, 0.5, z0=0.0)
    r_thin = bambu_cad_preview.inspect_cad(thin, render_png=False, receipt_path=tmp_path / "r_thin.json")
    assert any(f["rule"] == "min_wall" and f["severity"] == "warn" for f in r_thin["findings"])
    r_hf = bambu_cad_preview.inspect_cad(thin, profile="hueforge", render_png=False, receipt_path=tmp_path / "r_hf.json")
    assert not any(f["rule"] == "min_wall" for f in r_hf["findings"])
    r_acc = bambu_cad_preview.inspect_cad(thin, accepted={"min_wall": 1}, render_png=False, receipt_path=tmp_path / "r_acc.json")
    assert not any(f["rule"] == "min_wall" for f in r_acc["findings"])
    assert any(f["rule"] == "min_wall" for f in r_acc["accepted_findings"])

    # 5. Warp risk: 100x100mm slab (10,000 mm2) is fine in PLA (<20,000) but triggers warp_risk in ABS (>4,000)
    slab = _make_box_stl(tmp_path / "slab.stl", 100.0, 100.0, 6.0, z0=0.0)
    r_pla = bambu_cad_preview.inspect_cad(slab, material="pla", render_png=False, receipt_path=tmp_path / "r_pla.json")
    assert not any(f["rule"] == "warp_risk" for f in r_pla["findings"])
    r_abs = bambu_cad_preview.inspect_cad(slab, material="abs", render_png=False, receipt_path=tmp_path / "r_abs.json")
    assert any(f["rule"] == "warp_risk" for f in r_abs["findings"])

    # 6. Stability: tall 150x8x8 tower -> triggers stability (warn)
    tower = _make_box_stl(tmp_path / "tower.stl", 8.0, 8.0, 150.0, z0=0.0)
    r_tower = bambu_cad_preview.inspect_cad(tower, render_png=False, receipt_path=tmp_path / "r_tower.json")
    assert any(f["rule"] == "stability" for f in r_tower["findings"])

    # 7. Skinny pin: 3x3x18mm vertical spike -> triggers pin (warn)
    pin_stl = _make_box_stl(tmp_path / "pin.stl", 3.0, 3.0, 18.0, z0=0.0)
    r_pin = bambu_cad_preview.inspect_cad(pin_stl, render_png=False, receipt_path=tmp_path / "r_pin.json")
    assert any(f["rule"] == "pin" for f in r_pin["findings"])

    # 8. Steep overhang shelf (grounded base + protruding upper ledge at Z=10mm) -> triggers overhang (warn)
    overhang_stl = _write_multi_box_stl(
        tmp_path / "overhang.stl",
        [(0.0, 10.0, 0.0, 20.0, 0.0, 14.0), (10.0, 30.0, 0.0, 20.0, 10.0, 14.0)],
    )
    r_oh = bambu_cad_preview.inspect_cad(overhang_stl, render_png=False, receipt_path=tmp_path / "r_oh.json")
    assert any(f["rule"] == "overhang" for f in r_oh["findings"])


def test_cad_preview_operator_views_and_cross_section_cut(tmp_path: Path) -> None:
    cube = _make_box_stl(tmp_path / "cut_cube.stl", 24.0, 24.0, 24.0, z0=0.0)
    op_png = tmp_path / "operator.png"
    r_op = bambu_cad_preview.inspect_cad(
        cube,
        views="operator",
        cut="z=12.0",
        render_png=True,
        out_png=op_png,
        receipt_path=tmp_path / "r_op.json",
    )
    assert r_op["verdict"] == "PASS"
    assert r_op["views"] == "operator"
    assert r_op["cut"] == "Z=12"
    assert op_png.is_file() and op_png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    full_png = tmp_path / "full.png"
    r_full = bambu_cad_preview.inspect_cad(
        cube,
        views="full",
        render_png=True,
        out_png=full_png,
        receipt_path=tmp_path / "r_full.json",
    )
    assert r_full["verdict"] == "PASS"
    assert full_png.is_file() and full_png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_pack_auto_brim_functional_mode_and_pause_layers(tmp_path: Path) -> None:
    # 160x160mm slab (25,600 mm2 > 20,000 PLA limit) triggers geometry-driven outer brim automatically
    big_slab = _make_box_stl(tmp_path / "big_slab.stl", 160.0, 160.0, 6.0, z0=0.0)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "preset": "0.20mm Standard @BBL P2S",
                "mode": "functional",
                "pause_z": [3.6],
                "objects": [
                    {
                        "name": "BigPlate",
                        "extruder": 1,
                        "transform": "1 0 0 0 1 0 0 0 1 110.0 110.0 0.0",
                        "parts": [{"name": "BigPlate", "source": str(big_slab), "extruder": 1}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    out_3mf = tmp_path / "functional_brim.3mf"
    res = bambu_3mf_pack.pack_from_manifest(manifest, out_3mf)
    assert res["verdict"] == "PROCEED"
    assert res["mode"] == "functional"
    assert res["auto_brim_applied"] is True
    assert res["pause_layers"] == [{"z_mm": 3.6, "layer": 18}]

    with zipfile.ZipFile(out_3mf, "r") as zf:
        proj = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))
        assert proj["sparse_infill_pattern"] == "gyroid"
        assert proj["sparse_infill_density"] == "10%"
        assert proj["wall_loops"] == "3"
        assert proj["brim_type"] == "outer_only"
        assert proj["brim_width"] == "5"
        pause_xml = zf.read("Metadata/custom_gcode_per_layer.xml").decode("utf-8")
        assert "M400 U1" in pause_xml
        assert 'top_z="3.600"' in pause_xml


def test_measurements_provenance_lookup_and_empirical_history(tmp_path: Path) -> None:
    m3 = bambu_measurements.lookup_spec("fastener", "M3")
    assert m3["spec"]["clearance_medium_mm"] == 3.4
    assert m3["spec"]["nut_across_flats_mm"] == 5.5

    snug = bambu_measurements.lookup_spec("fit", "snug")
    assert snug["spec"]["extra_mm"] == 0.2

    mx = bambu_measurements.lookup_spec("hardware", "cherry_mx")
    assert mx["spec"]["cutout_x_mm"] == 14.1

    ledger = tmp_path / "measurements.json"
    history = tmp_path / "tolerance_history.json"

    with pytest.raises(KeyError, match="Unknown measurement"):
        bambu_measurements.get_measurement(ledger, "peg_gap")

    rec = bambu_measurements.record_measurement(
        ledger, "peg_gap", 0.2, "snug fit table, not printed yet", provisional=True
    )
    assert rec["provisional"] is True

    cfm = bambu_measurements.confirm_measurement(
        ledger, "peg_gap", 0.3, printer="P2S", material="pla", nozzle_mm=0.4, history_path=history
    )
    assert cfm["measurement"]["provisional"] is False
    assert cfm["measurement"]["value_mm"] == 0.3

    sug = bambu_measurements.suggest_clearance(0.2, printer="P2S", material="pla", nozzle_mm=0.4, history_path=history)
    assert sug["found"] is True
    assert sug["suggested_mm"] == 0.3


def test_fit_test_coupons_are_watertight_and_pass_cad_preview(tmp_path: Path) -> None:
    for kind, nom in (("bore", 6.0), ("slot", 14.1), ("peg", 6.0)):
        stl = tmp_path / f"coupon_{kind}.stl"
        res = bambu_fit_test.generate_fit_test_stl(stl, kind=kind, nominal_mm=nom)
        assert len(res["steps"]) == 5
        assert Path(res["manifest_path"]).is_file()
        ins = bambu_cad_preview.inspect_cad(stl, render_png=False, receipt_path=tmp_path / f"rcpt_{kind}.json")
        assert ins["verdict"] == "PASS", ins
        assert ins["objects"][0]["is_watertight"] is True
        assert ins["objects"][0]["open_edges"] == 0
        assert ins["objects"][0]["non_manifold_edges"] == 0
        assert ins["findings"] == [], ins["findings"]

        # Verify consistent outward orientation (every directed half-edge appears exactly once, zero flipped facets)
        verts, faces = bambu_cad_preview._parse_stl(stl)
        _, wfaces = bambu_cad_preview._weld_vertices(verts, faces, decimals=4)
        directed: dict = {}
        for a, b, c in wfaces:
            for u, v in ((a, b), (b, c), (c, a)):
                directed[(u, v)] = directed.get((u, v), 0) + 1
        assert all(cnt == 1 for cnt in directed.values()), f"{kind} coupon has flipped facets"

    # Fine 0.05mm step produces 5 distinct labels without clipping
    fine = bambu_fit_test.generate_fit_test_stl(
        tmp_path / "fine.stl", kind="bore", nominal_mm=6.0, start_clearance=0.2, step_mm=0.05
    )
    assert len({s["label"] for s in fine["steps"]}) == 5

    # Peg sweep whose smallest peg drops below 2.0mm must be rejected rather than silently clamped identical
    with pytest.raises(ValueError, match="Smallest peg diameter"):
        bambu_fit_test.generate_fit_test_stl(tmp_path / "bad_peg.stl", kind="peg", nominal_mm=2.0)


def test_clip_triangle_preserves_winding_for_all_vertex_rotations() -> None:
    # Triangle in XY with +Z normal: (0,0,0), (10,0,0), (0,10,0); clip x <= 4 across all 3 cyclic rotations
    base = ((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0))
    for rot in range(3):
        t = (base[rot], base[(rot + 1) % 3], base[(rot + 2) % 3])
        clipped = bambu_cad_preview._clip_triangle_plane(t[0], t[1], t[2], axis_idx=0, cut_pos=4.0)
        assert clipped
        for a, b, c in clipped:
            nz = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            assert nz > 0.0, f"Flipped winding on rotation {rot}: {a}, {b}, {c}"


def _write_viewer_param_fixture(tmp_path: Path) -> Path:
    """Create a parametric part script + sibling helper exercising keyword-only and typed Literal params."""
    (tmp_path / "sibling_helper.py").write_text("SCALE = 1.0\n", encoding="utf-8")
    part_script = tmp_path / "param_box.py"
    part_script.write_text(
        "from pathlib import Path\n"
        "from typing import Literal\n"
        "import sibling_helper\n"
        "def build(\n"
        "    out_path: Path,\n"
        "    width: float = 20.0,\n"
        "    *,\n"
        "    count: int = 2,\n"
        "    teeth: Literal[12, 24] = 12,\n"
        "    mirror: Literal[True, False] = True,\n"
        "    hollow: bool = False,\n"
        "):\n"
        "    assert type(teeth) is int, f'expected int teeth, got {type(teeth)}'\n"
        "    assert type(mirror) is bool, f'expected bool mirror, got {type(mirror)}'\n"
        "    hx = (width * sibling_helper.SCALE + (2.0 if teeth == 24 else 0.0) + (0.0 if mirror else 4.0)) / 2.0\n"
        "    v = [(-hx,-10,0),(hx,-10,0),(hx,10,0),(-hx,10,0),(-hx,-10,10),(hx,-10,10),(hx,10,10),(-hx,10,10)]\n"
        "    tris = [(0,2,1),(0,3,2),(4,5,6),(4,6,7),(0,1,5),(0,5,4),(2,3,7),(2,7,6),(0,4,7),(0,7,3),(1,2,6),(1,6,5)]\n"
        "    lines = ['solid b']\n"
        "    for a,b,c in tris:\n"
        "        lines += ['facet normal 0 0 1', 'outer loop'] + [f'vertex {v[i][0]} {v[i][1]} {v[i][2]}' for i in (a,b,c)] + ['endloop', 'endfacet']\n"
        "    lines.append('endsolid b')\n"
        "    out_path.write_text('\\n'.join(lines) + '\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    return part_script


def test_viewer_http_endpoints_and_parametric_rebuild(tmp_path: Path) -> None:
    import threading
    import urllib.error
    import urllib.request

    part_script = _write_viewer_param_fixture(tmp_path)

    schema = bambu_viewer.extract_parametric_schema(part_script)
    kinds = {p["name"]: p["kind"] for p in schema}
    assert kinds == {"width": "float", "count": "int", "teeth": "choice", "mirror": "choice", "hollow": "bool"}
    teeth_param = next(p for p in schema if p["name"] == "teeth")
    assert teeth_param["choices"] == [12, 24]
    mirror_param = next(p for p in schema if p["name"] == "mirror")
    assert mirror_param["choices"] == [True, False]

    state = bambu_viewer.build_viewer_state(model_path=None, script_path=part_script)
    server = bambu_viewer.make_viewer_server(state, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        html_body = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode("utf-8")
        assert "Panda Panda Panda" in html_body
        scene_data = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/scene").read().decode("utf-8"))
        assert scene_data["mesh"]["triangle_count"] == 12
        assert scene_data["mesh"]["bounds_max"][0] == pytest.approx(10.0)

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/rebuild",
            data=json.dumps({"width": 30.0, "teeth": 24, "mirror": False}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-PPP-Token": state["csrf_token"]},
            method="POST",
        )
        rebuilt = json.loads(urllib.request.urlopen(req).read().decode("utf-8"))
        # width 30 + 2 (teeth=24) + 4 (mirror=False) = 36 -> max_x = 18.0
        assert rebuilt["mesh"]["bounds_max"][0] == pytest.approx(18.0)

        # Missing CSRF token -> 403
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/rebuild",
            data=json.dumps({"width": 36.0}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(bad_req)
        assert exc_info.value.code == 403

        # Unknown kwarg -> 400
        bad_kw = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/rebuild",
            data=json.dumps({"out_path": "/tmp/evil.stl"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-PPP-Token": state["csrf_token"]},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info2:
            urllib.request.urlopen(bad_kw)
        assert exc_info2.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
        if state.get("_tmp_dir") is not None:
            state["_tmp_dir"].cleanup()


def test_viewer_dropdown_js_handler_preserves_literal_types(tmp_path: Path) -> None:
    import re
    import shutil
    import subprocess
    import threading
    import urllib.request

    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node not installed; skipping viewer JS dropdown execution check")
    probe = subprocess.run(
        [node_bin, "-e", "process.exit(typeof globalThis.fetch === 'function' ? 0 : 1)"],
        capture_output=True,
        check=False,
    )
    if probe.returncode != 0:
        pytest.skip("node lacks globalThis.fetch (requires Node 18+); skipping viewer JS dropdown check")

    part_script = _write_viewer_param_fixture(tmp_path)
    state = bambu_viewer.build_viewer_state(model_path=None, script_path=part_script)
    server = bambu_viewer.make_viewer_server(state, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        html_body = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode("utf-8")
        script_match = re.search(r"<script>(.*?)</script>", html_body, re.S)
        assert script_match is not None
        viewer_js = script_match.group(1)
        harness_js = f"""
const BASE = "http://127.0.0.1:{port}";
const sentPayloads = [];
let completedRebuilds = 0;
const realFetch = globalThis.fetch;
globalThis.fetch = async (url, opts) => {{
  const full = url.startsWith("http") ? url : BASE + url;
  const isRebuild = Boolean(opts && opts.method === "POST" && url === "/api/rebuild");
  if (isRebuild) sentPayloads.push(JSON.parse(opts.body));
  const res = await realFetch(full, opts);
  if (isRebuild) {{
    const origJson = res.json.bind(res);
    res.json = async () => {{
      const data = await origJson();
      queueMicrotask(() => {{ completedRebuilds += 1; }});
      return data;
    }};
  }}
  return res;
}};
function makeEl(tag) {{
  return {{
    tagName: tag.toUpperCase(),
    children: [],
    style: {{}},
    value: "",
    textContent: "",
    innerHTML: "",
    disabled: false,
    checked: false,
    selected: false,
    clientWidth: 400,
    clientHeight: 300,
    width: 400,
    height: 300,
    appendChild(c) {{ this.children.push(c); return c; }},
    addEventListener() {{}},
    getContext() {{
      return new Proxy({{}}, {{
        get(_, prop) {{
          if (prop === "getShaderParameter") return () => true;
          if (prop === "getAttribLocation") return () => 0;
          return () => ({{}});
        }},
      }});
    }},
  }};
}}
const byId = Object.fromEntries(
  ["gl","meta","title","cutAxis","cutSlider","cutVal","paramsCard","paramsList","paramStatus","findingsList"]
    .map(id => [id, makeEl("div")])
);
byId.cutAxis.value = "-1";
globalThis.window = {{ devicePixelRatio: 1, addEventListener() {{}} }};
globalThis.document = {{
  getElementById(id) {{ return byId[id] || (byId[id] = makeEl("div")); }},
  createElement(tag) {{ return makeEl(tag); }},
}};
globalThis.atob = (s) => Buffer.from(s, "base64").toString("binary");

{viewer_js}

async function waitUntil(pred, label, timeoutMs = 10000) {{
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {{
    if (pred()) return;
    await new Promise(r => setTimeout(r, 20));
  }}
  throw new Error("Timed out waiting for: " + label);
}}

(async () => {{
  await waitUntil(() => byId.paramsList.children.length > 0, "initial renderParams");
  const selects = {{}};
  for (const wrap of byId.paramsList.children) {{
    const name = wrap.children[0].children[0].textContent;
    const ctrl = wrap.children[1];
    if (ctrl.tagName === "SELECT") selects[name] = ctrl;
  }}
  if (!selects.teeth || !selects.mirror) throw new Error("Missing Literal selects: " + Object.keys(selects));

  // Change numeric Literal choice teeth: 12 -> 24 and wait for full rebuild completion
  const opt24 = selects.teeth.children.find(o => o.textContent === "24");
  selects.teeth.value = opt24.value;
  selects.teeth.onchange();
  await waitUntil(() => completedRebuilds >= 1 && byId.paramStatus.textContent !== "Rebuilding...", "teeth rebuild");
  if (byId.paramStatus.textContent) throw new Error("Teeth rebuild error: " + byId.paramStatus.textContent);

  // Change boolean Literal choice mirror: true -> false and wait for full rebuild completion
  const optFalse = selects.mirror.children.find(o => o.textContent === "false");
  selects.mirror.value = optFalse.value;
  selects.mirror.onchange();
  await waitUntil(() => completedRebuilds >= 2 && byId.paramStatus.textContent !== "Rebuilding...", "mirror rebuild");
  if (byId.paramStatus.textContent) throw new Error("Mirror rebuild error: " + byId.paramStatus.textContent);

  console.log(JSON.stringify({{ sentPayloads }}));
}})().catch(err => {{ console.error(err); process.exit(1); }});
"""
        proc = subprocess.run([node_bin, "-e", harness_js], capture_output=True, text=True, timeout=25, check=False)
        assert proc.returncode == 0, f"Node harness failed: {proc.stderr}\n{proc.stdout}"
        js_out = json.loads(proc.stdout.strip().splitlines()[-1])
        payloads = js_out["sentPayloads"]
        assert len(payloads) == 2
        assert payloads[0]["teeth"] == 24 and type(payloads[0]["teeth"]) is int
        assert payloads[1]["mirror"] is False and type(payloads[1]["mirror"]) is bool

        updated_scene = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/scene").read().decode("utf-8"))
        assert updated_scene["mesh"]["bounds_max"][0] == pytest.approx(13.0)
    finally:
        server.shutdown()
        server.server_close()
        if state.get("_tmp_dir") is not None:
            state["_tmp_dir"].cleanup()


def test_retro_tv_dock_example_stops_at_preparation(tmp_path, monkeypatch):
    pytest.importorskip("manifold3d")
    import bambu_import
    import bambu_prepare

    monkeypatch.setenv("PPP_HOME", str(tmp_path / "workshop"))
    subprocess.run([sys.executable, REPO_ROOT / "examples/retro_tv_dock.py", "--outdir", tmp_path], check=True)
    settings = json.loads((tmp_path / "settings.json").read_bytes())
    parts = json.loads((tmp_path / "parts.json").read_bytes())
    first = bambu_import.import_model(tmp_path / "first.3mf", expectations=parts)
    assert first["missing"] == {"knob": 1}
    assert bambu_prepare.preview(first["candidate_id"], settings)["verdict"] == "BLOCKED"
    revised = bambu_import.import_model(tmp_path / "revised.3mf", parent_id=first["candidate_id"])
    assert revised["counts"] == {"knob": 2, "dock": 1}
    preview = bambu_prepare.preview(revised["candidate_id"], settings)
    assert preview["verdict"] == "REVIEW" and preview["assembly"]["verdict"] == "OK"
    assert preview["plates"][0]["pause_layers"][0]["z_mm"] == 5
    # The token pocket must still be open above the requested pause.
    import xml.etree.ElementTree as ET
    with zipfile.ZipFile(tmp_path / "revised.3mf") as archive:
        dock = ET.fromstring(archive.read("3D/dock.model")).find(".//{*}object")
    pocket = [float(v.get("z")) for v in dock.iterfind(".//{*}vertex")
              if abs(float(v.get("x")) - 32) < 5 and abs(float(v.get("y"))) < 5]
    assert min(pocket) + 2 < 5 < max(pocket)
    assert preview["studio"] == preview["physical_fit"] == "pending"


def test_guide_attempt_expires_at_handoff_and_rechecks_final_slice(attempt, tmp_path, capsys):
    page = tmp_path / "guide.html"
    args = ["attempt", attempt, "--out-html", str(page)]
    assert bambu_guide.main(args) == 0
    assert "review only" in page.read_text()
    job = bambu_release.handoff(attempt, {"magnet": 2})
    assert bambu_guide.main(args + ["--check"]) == 2
    final = tmp_path / "gui.gcode.3mf"
    args += ["--final-plate", str(final)]
    for z in (5, 6):
        with zipfile.ZipFile(job["plates"][0]["sliced"]) as src, zipfile.ZipFile(final, "w") as dst:
            for member in src.namelist():
                data = src.read(member)
                if member.endswith(".gcode"):
                    data = data.replace(b"Z_HEIGHT: 5", f"Z_HEIGHT: {z}".encode())
                if member.endswith("project_settings.config"):
                    data = json.dumps(dict(json.loads(data), enable_support="1", brim_type="outer_only", brim_width="4"))
                dst.writestr(member, data)
        assert bambu_guide.main(args + ["--check"]) == 2
        capsys.readouterr()
        if z == 6:
            assert bambu_guide.main(args) == 2
            assert "pause" in capsys.readouterr().out
            continue
        assert bambu_guide.main(args) == 0
        guide = json.loads(capsys.readouterr().out)
        assert [s["kind"] for s in guide["steps"]] == ["pause_insert", "disconnect_supports", "disconnect_brim"]
        assert all(text in page.read_text() for text in ("5 mm", "magnet", "dock", "4 mm", "unverified"))
        assert bambu_guide.main(args + ["--check"]) == 0
        movie = tmp_path / "movie.mp4"
        movie.write_bytes(b"test movie")
        assert bambu_guide.main(args + ["--video", str(movie)]) == 0
        assert "data:video/mp4" in page.read_text() and "magnet" in page.read_text()
        assert bambu_guide.main(args + ["--check"]) == 0
        assert bambu_log.main(["track", attempt, "--job-id", "job-7", "--final-plate", str(final)]) == 0
        # Even another valid archive isn't the one the operator linked to the job.
        assert bambu_guide.main(args[:-1] + [job["plates"][0]["sliced"]]) == 2


def test_guide_attempt_assembles_only_explicit_instances(tmp_path, monkeypatch, capsys):
    mesh = _make_box_stl(tmp_path / "base.stl", 10, 10, 4)
    detail = _make_box_stl(tmp_path / "detail.stl", 5, 5, 2, z0=4)
    plate = tmp_path / "packed.3mf"
    _pack_helper(tmp_path, {"objects": [
        {"name": "body", "parts": [{"source": mesh.name}, {"source": detail.name, "extruder": 2}]},
        {"name": "spare", "parts": [{"source": mesh.name}], "transform": "1 0 0 0 1 0 0 0 1 50 50 0"},
    ]}, plate)
    job = dict(state="review", plate_id=2, settings={}, plates=[{"instance_ids": ["other"]}, {
        "packed": str(plate), "sliced_sha256": "a" * 64, "plate_id": 2, "instance_ids": ["body", "spare"],
        "inserts": [], "pauses_mm": [], "supports": "0", "brim_type": "no_brim"}])
    monkeypatch.setattr(bambu_release, "load_attempt", lambda aid: job)
    page = tmp_path / "guide.html"
    args = ["attempt", "demo", "--out-html", str(page)]
    assert bambu_guide.main(args) == 0
    assert "glue" not in page.read_text() and "assembly" not in [s["kind"] for s in json.loads(capsys.readouterr().out)["steps"]]
    job["settings"]["assembly_steps"] = [{"instance_id": "body", "do": "Seat the puck"},
                                         {"instance_id": "other", "do": "Not this plate"}]
    assert bambu_guide.main(args) == 0
    assert "Seat the puck" in page.read_text() and "Not this plate" not in page.read_text()


def test_guide_inspect_steps_detects_supports_brim_pause_and_multipart(tmp_path: Path) -> None:
    # 1. Single plain box -> needs_guide == False
    box_stl = _make_box_stl(tmp_path / "box.stl", 20.0, 20.0, 10.0)
    manifest_plain = tmp_path / "plain.json"
    manifest_plain.write_text(
        json.dumps({
            "preset": "0.20mm Standard @BBL P2S",
            "objects": [{"name": "PlainBox", "parts": [{"source": str(box_stl), "extruder": 1}]}],
        }),
        encoding="utf-8",
    )
    plain_3mf = tmp_path / "plain.3mf"
    bambu_3mf_pack.pack_from_manifest(manifest_plain, plain_3mf, auto_brim=False)
    res_plain = bambu_guide.inspect_steps(plain_3mf)
    assert res_plain["needs_guide"] is False
    assert res_plain["triggers"] == []

    # 2. Multi-object + supports + outer brim + pause_z -> needs_guide == True with all triggers
    cap_stl = _make_box_stl(tmp_path / "cap.stl", 12.0, 12.0, 8.0)
    manifest_complex = tmp_path / "complex.json"
    manifest_complex.write_text(
        json.dumps({
            "preset": "0.16mm High Quality @BBL P2S",
            "project_overrides": {"enable_support": "1", "brim_type": "outer_only"},
            "objects": [
                {"name": "PlaqueFrame", "xy_center": [90.0, 128.0], "parts": [{"source": str(box_stl), "extruder": 3}]},
                {"name": "SwimCap", "xy_center": [170.0, 128.0], "parts": [{"source": str(cap_stl), "extruder": 4}]},
            ],
        }),
        encoding="utf-8",
    )
    complex_3mf = tmp_path / "complex.3mf"
    bambu_3mf_pack.pack_from_manifest(manifest_complex, complex_3mf, pause_z=[6.4], auto_brim=False)
    res_complex = bambu_guide.inspect_steps(complex_3mf)
    assert res_complex["needs_guide"] is True
    for expected in ("pause_z", "multi_part_assembly", "tree_supports", "brim"):
        assert expected in res_complex["triggers"], f"Missing trigger {expected} in {res_complex['triggers']}"
    assert res_complex["pause_z"] == [6.4]
    asm_steps = [s for s in res_complex["steps"] if s["kind"] == "assembly"]
    assert asm_steps and "super glue" in asm_steps[0]["do"].lower()
    assert "assembly" in res_complex["studio_prompts"]
    assert "disconnect" in res_complex["studio_prompts"]


    # 3. Brim-only and sacrificial-bridge-only triggers must still produce studio_prompts["disconnect"]
    manifest_brim = tmp_path / "brim.json"
    manifest_brim.write_text(
        json.dumps({
            "preset": "0.20mm Standard @BBL P2S",
            "project_overrides": {"brim_type": "outer_only"},
            "objects": [{"name": "BrimPart", "parts": [{"source": str(box_stl), "extruder": 1}]}],
        }),
        encoding="utf-8",
    )
    brim_3mf = tmp_path / "brim.3mf"
    bambu_3mf_pack.pack_from_manifest(manifest_brim, brim_3mf, auto_brim=False)
    res_brim = bambu_guide.inspect_steps(brim_3mf)
    assert res_brim["needs_guide"] is True
    assert res_brim["triggers"] == ["brim"]
    assert "disconnect" in res_brim["studio_prompts"]

    manifest_bridge = tmp_path / "bridge.json"
    manifest_bridge.write_text(
        json.dumps({
            "preset": "0.20mm Standard @BBL P2S",
            "sacrificial_bridge": True,
            "objects": [{"name": "BridgePart", "parts": [{"source": str(box_stl), "extruder": 1}]}],
        }),
        encoding="utf-8",
    )
    res_bridge = bambu_guide.inspect_steps(plain_3mf, manifest_path=manifest_bridge)
    assert res_bridge["needs_guide"] is True
    assert res_bridge["triggers"] == ["sacrificial_bridge"]
    assert "disconnect" in res_bridge["studio_prompts"]

    # 4. Explicit per-step glue: false must NOT inherit project-wide glue
    manifest_dry_step = tmp_path / "dry_step.json"
    manifest_dry_step.write_text(
        json.dumps({
            "preset": "0.16mm High Quality @BBL P2S",
            "glue": "gel CA super glue",
            "assembly_steps": [
                {"title": "Snap MX switch", "glue": False, "do": "Press switch straight into socket dry."},
                {"title": "Seat swimmer tile", "do": "Drop tile into pocket."},
            ],
            "objects": [{"name": "Frame", "parts": [{"source": str(box_stl), "extruder": 3}]}],
        }),
        encoding="utf-8",
    )
    res_dry = bambu_guide.inspect_steps(plain_3mf, manifest_path=manifest_dry_step)
    assert res_dry["steps"][0]["glue"] is None
    assert "glue" not in res_dry["steps"][0]["do"].lower()
    assert res_dry["steps"][1]["glue"] == "gel CA super glue"
    assert "gel ca super glue" in res_dry["steps"][1]["do"].lower()


def test_guide_render_html_t3_contract_and_webgl_fallback(tmp_path: Path) -> None:
    gif1 = tmp_path / "step1.gif"
    gif2 = tmp_path / "step2.gif"
    tiny_gif = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
    gif1.write_bytes(tiny_gif)
    gif2.write_bytes(tiny_gif)

    spec = {
        "title": "BCST Plaque <Guide>",
        "tabs": [
            {"label": "1. Assemble", "gif": str(gif1), "do": "Press straight down.", "avoid": "Do not </script> twist."},
            {"label": "2. Disconnect", "gif": str(gif2), "tone": "warn", "do": "Fold fin outward.", "avoid": "No side pry."},
        ],
    }
    out_html = tmp_path / "guide.html"
    res = bambu_guide.render_html_guide(spec, out_html, embed_base64=False)
    assert res["verdict"] == "OK"
    assert res["tab_count"] == 2
    html_text = out_html.read_text(encoding="utf-8")
    # T3 html_render contract checks
    assert re.search(r"\b\d+(?:\.\d+)?vh\b", html_text, re.I) is None
    assert "height: 100%" not in html_text.lower()
    assert "background: transparent" in html_text
    assert "--foreground" in html_text
    assert str(gif1.resolve()) in html_text
    assert str(gif2.resolve()) in html_text
    # XSS / script-breakout escaping
    assert "BCST Plaque &lt;Guide&gt;" in html_text
    assert "Do not <\\/script> twist." in html_text

    # --embed-base64 mode
    out_b64 = tmp_path / "guide_b64.html"
    bambu_guide.render_html_guide(spec, out_b64, embed_base64=True)
    assert "data:image/gif;base64,R0lGODlh" in out_b64.read_text(encoding="utf-8")

    # Offline WebGL2 fallback from a real .3mf with slot 3 color (#0A2989 -> [10, 41, 137]), multiple steps, and explicit assembly_offsets
    box_stl = _make_box_stl(tmp_path / "box.stl", 24.0, 24.0, 12.0)
    cap_stl = _make_box_stl(tmp_path / "cap.stl", 10.0, 10.0, 6.0)
    m_path = tmp_path / "m.json"
    m_path.write_text(
        json.dumps({
            "preset": "0.20mm Standard @BBL P2S",
            "project_overrides": {
                "enable_support": "1",
                "brim_type": "outer_only",
                "filament_colour": ["#FFFFFF", "#C12E1F", "#0A2989", "#FF6A13"],
            },
            "objects": [
                {"name": "Frame", "xy_center": [90.0, 128.0], "parts": [{"source": str(box_stl), "extruder": 3}]},
                {"name": "Cap", "xy_center": [170.0, 128.0], "parts": [{"source": str(cap_stl), "extruder": 4}]},
            ],
        }),
        encoding="utf-8",
    )
    p3mf = tmp_path / "plate.3mf"
    bambu_3mf_pack.pack_from_manifest(m_path, p3mf, pause_z=[5.0], auto_brim=False)
    out_gl = tmp_path / "guide_webgl.html"
    res_gl = bambu_guide.render_webgl_guide(p3mf, out_gl, manifest_path=m_path)
    assert res_gl["verdict"] == "OK"
    assert res_gl["object_count"] == 2
    assert res_gl["step_count"] == 4
    assert res_gl["has_explicit_assembly"] is False
    gl_text = out_gl.read_text(encoding="utf-8")
    assert 'getContext("webgl2"' in gl_text
    assert "background: transparent" in gl_text
    assert 'id="stepTabs"' in gl_text
    assert "<span>SEPARATE</span>" in gl_text
    # Exact slot 3 (#0A2989 = [10, 41, 137]) and slot 4 (#FF6A13 = [255, 106, 19]) colors from tri_slots
    assert "[10,41,137]" in gl_text
    assert "[255,106,19]" in gl_text

    # With explicit assembly_offsets -> switches honestly to ASSEMBLE mode, and omitted objects stay stationary ([0,0,0])
    m_asm = tmp_path / "m_asm.json"
    m_asm_data = json.loads(m_path.read_text(encoding="utf-8"))
    m_asm_data["objects"].append(
        {"name": "StationaryTrim", "xy_center": [90.0, 175.0], "parts": [{"source": str(cap_stl), "extruder": 1}]}
    )
    m_asm_data["assembly_offsets"] = {"Cap": [-80.0, 0.0, 12.0]}
    m_asm.write_text(json.dumps(m_asm_data), encoding="utf-8")
    p3mf_asm = tmp_path / "plate_asm.3mf"
    bambu_3mf_pack.pack_from_manifest(m_asm, p3mf_asm, auto_brim=False)
    out_gl_asm = tmp_path / "guide_webgl_asm.html"
    res_gl_asm = bambu_guide.render_webgl_guide(p3mf_asm, out_gl_asm, manifest_path=m_asm)
    assert res_gl_asm["has_explicit_assembly"] is True
    gl_asm_text = out_gl_asm.read_text(encoding="utf-8")
    assert "<span>ASSEMBLE</span>" in gl_asm_text
    assert '"name":"StationaryTrim","moveVec":[0.0,0.0,0.0]' in gl_asm_text

    # Verify _cluster_reduce_mesh converges within requested target_faces on a dense subdivided grid
    grid_v = [(float(ix), float(iy), 0.0) for iy in range(25) for ix in range(25)]
    grid_f = []
    for iy in range(24):
        for ix in range(24):
            a = iy * 25 + ix
            grid_f.append((a, a + 1, a + 26))
            grid_f.append((a, a + 26, a + 25))
    _, red_f, _ = bambu_guide._cluster_reduce_mesh(grid_v, grid_f, [1] * len(grid_f), target_faces=120)
    assert 0 < len(red_f) <= 120


def test_guide_animate_studio_fallback_when_ffmpeg_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dummy = tmp_path / "studio.png"
    dummy.write_bytes(b"\x89PNG\r\n\x1a\n")
    orig_which = bambu_guide.shutil.which
    monkeypatch.setattr(
        bambu_guide.shutil,
        "which",
        lambda name, *a, **kw: None if name == "ffmpeg" else orig_which(name, *a, **kw),
    )
    res = bambu_guide.animate_studio(dummy, tmp_path / "out.gif")
    assert res["verdict"] == "FALLBACK_WEBGL"


def test_guide_animate_studio_executes_both_modes_end_to_end(tmp_path: Path) -> None:
    import importlib.util

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed; skipping studio GIF worker test")
    has_local = all(importlib.util.find_spec(m) is not None for m in ("numpy", "PIL", "scipy"))
    if not has_local and shutil.which("uv") is None:
        pytest.skip("optional imaging stack (numpy/PIL/scipy) and uv not installed")

    # Build a synthetic dark-backdrop PNG (base blue block + floating orange block + amber side supports)
    # using pure-stdlib PNG writer from bambu_cad_preview so the test itself needs zero third-party imports
    w, h = 320, 180
    rgb = bytearray([14, 18, 28] * (w * h))

    def fill_rect(x0: int, y0: int, x1: int, y1: int, col: tuple[int, int, int]) -> None:
        for y in range(max(0, y0), min(h, y1)):
            row = y * w * 3
            for x in range(max(0, x0), min(w, x1)):
                idx = row + x * 3
                rgb[idx] = col[0]
                rgb[idx + 1] = col[1]
                rgb[idx + 2] = col[2]

    # Exploded assembly scene: base blue block at bottom, floating orange cap above it
    fill_rect(100, 118, 220, 160, (18, 58, 168))
    fill_rect(135, 32, 185, 68, (255, 112, 26))
    asm_png = tmp_path / "asm.png"
    bambu_cad_preview._write_rgb_png(asm_png, w, h, rgb)
    out_asm = tmp_path / "asm.gif"
    res_asm = bambu_guide.animate_studio(asm_png, out_asm, mode="exploded-assembly", fps=8, width=320)
    assert res_asm["verdict"] == "OK"
    raw_asm = out_asm.read_bytes()
    assert raw_asm[:6] == b"GIF89a"
    assert b"NETSCAPE2.0" in raw_asm

    # Disconnect supports scene: center navy body + left & right amber standing supports
    rgb2 = bytearray([24, 28, 36] * (w * h))
    def fill_rect2(x0: int, y0: int, x1: int, y1: int, col: tuple[int, int, int]) -> None:
        for y in range(max(0, y0), min(h, y1)):
            row = y * w * 3
            for x in range(max(0, x0), min(w, x1)):
                idx = row + x * 3
                rgb2[idx] = col[0]
                rgb2[idx + 1] = col[1]
                rgb2[idx + 2] = col[2]

    fill_rect2(130, 40, 190, 155, (18, 58, 168))
    fill_rect2(78, 55, 110, 155, (215, 155, 45))
    fill_rect2(210, 55, 242, 155, (215, 155, 45))
    disc_png = tmp_path / "disc.png"
    bambu_cad_preview._write_rgb_png(disc_png, w, h, rgb2)
    out_disc = tmp_path / "disc.gif"
    res_disc = bambu_guide.animate_studio(disc_png, out_disc, mode="disconnect-supports", fps=8, width=320)
    assert res_disc["verdict"] == "OK"
    raw_disc = out_disc.read_bytes()
    assert raw_disc[:6] == b"GIF89a"
    assert b"NETSCAPE2.0" in raw_disc


def test_guide_inspect_steps_stopmotion_plan_and_dry_glue(tmp_path: Path) -> None:
    box_stl = _make_box_stl(tmp_path / "base.stl", 30.0, 30.0, 12.0)
    roof_stl = _make_box_stl(tmp_path / "roof.stl", 20.0, 14.0, 6.0)

    # 1. Plain single-part print -> no guide, no stopmotion_plan
    m_plain = tmp_path / "plain.json"
    m_plain.write_text(
        json.dumps({
            "preset": "0.20mm Standard @BBL P2S",
            "objects": [{"name": "Single", "parts": [{"source": str(box_stl), "extruder": 1}]}],
        }),
        encoding="utf-8",
    )
    plain_3mf = tmp_path / "plain.3mf"
    bambu_3mf_pack.pack_from_manifest(m_plain, plain_3mf, auto_brim=False)
    res_plain = bambu_guide.inspect_steps(plain_3mf)
    assert res_plain["recommended_mode"] is None
    assert res_plain["stopmotion_plan"] is None

    # 2. Multi-part glued print -> real_life_stopmotion_mp4 with glue rules and glue_sweep shots
    m_multi = tmp_path / "multi.json"
    m_multi.write_text(
        json.dumps({
            "preset": "0.20mm Standard @BBL P2S",
            "objects": [
                {"name": "Shell", "xy_center": [90.0, 128.0], "parts": [{"source": str(box_stl), "extruder": 4}]},
                {"name": "Roof", "xy_center": [170.0, 128.0], "parts": [{"source": str(roof_stl), "extruder": 3}]},
            ],
        }),
        encoding="utf-8",
    )
    multi_3mf = tmp_path / "multi.3mf"
    bambu_3mf_pack.pack_from_manifest(m_multi, multi_3mf, auto_brim=False)
    res_glued = bambu_guide.inspect_steps(multi_3mf)
    assert res_glued["recommended_mode"] == "real_life_stopmotion_mp4"
    plan = res_glued["stopmotion_plan"]
    assert plan is not None
    assert plan["recommended_mode"] == "real_life_stopmotion_mp4"
    assert plan["glue_rules"]["has_glued_steps"] is True
    assert plan["glue_rules"]["dot_diameter_mm"] == 2.0
    assert len(plan["glue_rules"]["tips"]) == 3
    assert len(plan["orientation_guidance"]) >= 2
    shot_kinds = [s["kind"] for s in plan["shot_template"]]
    assert "flatlay" in shot_kinds
    assert "glue_sweep" in shot_kinds
    assert "piece_drop" in shot_kinds
    assert "finished_hero" in shot_kinds

    # 3. Multi-part explicitly dry print (glue: false, no custom assembly_steps) -> zero glue text & no glue_sweep
    m_dry = tmp_path / "multi_dry.json"
    m_dry.write_text(
        json.dumps({
            "preset": "0.20mm Standard @BBL P2S",
            "glue": False,
            "objects": [
                {"name": "Shell", "xy_center": [90.0, 128.0], "parts": [{"source": str(box_stl), "extruder": 4}]},
                {"name": "Roof", "xy_center": [170.0, 128.0], "parts": [{"source": str(roof_stl), "extruder": 3}]},
            ],
        }),
        encoding="utf-8",
    )
    res_dry = bambu_guide.inspect_steps(multi_3mf, manifest_path=m_dry)
    assert res_dry["recommended_mode"] == "real_life_stopmotion_mp4"
    asm_steps = [s for s in res_dry["steps"] if s["kind"] == "assembly"]
    assert asm_steps and asm_steps[0]["glue"] is None
    assert "super glue" not in asm_steps[0]["do"].lower()
    dry_plan = res_dry["stopmotion_plan"]
    assert dry_plan["glue_rules"]["has_glued_steps"] is False
    assert "glue_sweep" not in [s["kind"] for s in dry_plan["shot_template"]]
    assert any("dry" in t["title"].lower() or "snap" in t["title"].lower() for t in dry_plan["glue_rules"]["tips"])

    # 4. Mixed custom steps (one dry, one glued) -> glue_sweep generated ONLY for the glued step
    m_mix = tmp_path / "mix.json"
    m_mix.write_text(
        json.dumps({
            "preset": "0.20mm Standard @BBL P2S",
            "glue": "gel CA super glue",
            "assembly_steps": [
                {"title": "Snap switch dry", "glue": False, "do": "Press switch dry."},
                {"title": "Glue roof", "do": "Seat roof on walls."},
            ],
            "objects": [
                {"name": "Shell", "xy_center": [90.0, 128.0], "parts": [{"source": str(box_stl), "extruder": 4}]},
                {"name": "Roof", "xy_center": [170.0, 128.0], "parts": [{"source": str(roof_stl), "extruder": 3}]},
            ],
        }),
        encoding="utf-8",
    )
    res_mix = bambu_guide.inspect_steps(multi_3mf, manifest_path=m_mix)
    glue_sweeps = [s for s in res_mix["stopmotion_plan"]["shot_template"] if s["kind"] == "glue_sweep"]
    assert len(glue_sweeps) == 1
    assert "roof" in glue_sweeps[0]["description"].lower()

    # 5. Mixed plate (multi-part + pause_z + supports + brim + flexi) must include every step in shot_template
    m_full = tmp_path / "full_mixed.json"
    m_full.write_text(
        json.dumps({
            "preset": "0.20mm Standard @BBL P2S",
            "flexi_joint": True,
            "project_overrides": {"enable_support": "1", "brim_type": "outer_only"},
            "objects": [
                {"name": "Shell", "xy_center": [90.0, 128.0], "parts": [{"source": str(box_stl), "extruder": 4}]},
                {"name": "Roof", "xy_center": [170.0, 128.0], "parts": [{"source": str(roof_stl), "extruder": 3}]},
            ],
        }),
        encoding="utf-8",
    )
    full_3mf = tmp_path / "full_mixed.3mf"
    bambu_3mf_pack.pack_from_manifest(m_full, full_3mf, pause_z=[6.4], auto_brim=False)
    res_full = bambu_guide.inspect_steps(full_3mf, manifest_path=m_full)
    full_plan = res_full["stopmotion_plan"]
    assert full_plan["companion_disconnect_tab"] is True
    full_kinds = [s["kind"] for s in full_plan["shot_template"]]
    assert full_kinds[0] == "pause_insert"
    assert "flatlay" in full_kinds
    assert "prep_disconnect" in full_kinds
    prep_step_kinds = {s.get("step_kind") for s in full_plan["shot_template"] if s["kind"] == "prep_disconnect"}
    assert {"disconnect_supports", "disconnect_brim"} <= prep_step_kinds
    assert "glue_sweep" in full_kinds
    assert "piece_drop" in full_kinds
    assert "flexi_loosen" in full_kinds
    assert full_kinds[-1] == "finished_hero"

    # 6. Reachable modes for pause-only and disconnect-only prints
    pause_3mf = tmp_path / "pause_only.3mf"
    bambu_3mf_pack.pack_from_manifest(m_plain, pause_3mf, pause_z=[5.0], auto_brim=False)
    res_pause = bambu_guide.inspect_steps(pause_3mf)
    assert res_pause["recommended_mode"] == "exploded_studio_gif"

    m_brim = tmp_path / "brim_only.json"
    m_brim.write_text(
        json.dumps({
            "preset": "0.20mm Standard @BBL P2S",
            "project_overrides": {"brim_type": "outer_only"},
            "objects": [{"name": "BrimOnly", "parts": [{"source": str(box_stl), "extruder": 1}]}],
        }),
        encoding="utf-8",
    )
    brim_3mf = tmp_path / "brim_only.3mf"
    bambu_3mf_pack.pack_from_manifest(m_brim, brim_3mf, auto_brim=False)
    res_brim = bambu_guide.inspect_steps(brim_3mf)
    assert res_brim["recommended_mode"] == "disconnect_studio_gif"


def test_guide_build_stopmotion_validation_and_missing_ffmpeg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    png = tmp_path / "f1.png"
    bambu_cad_preview._write_rgb_png(png, 64, 48, bytearray([30, 80, 140] * (64 * 48)))

    # Validation errors
    with pytest.raises(ValueError, match="shots"):
        bambu_guide.build_stopmotion({"shots": []}, tmp_path / "out.mp4")
    with pytest.raises(FileNotFoundError):
        bambu_guide.build_stopmotion(
            {"shots": [{"frames": [{"path": str(tmp_path / "missing.png"), "hold_frames": 4}]}]},
            tmp_path / "out.mp4",
        )
    with pytest.raises(ValueError, match="hold_frames"):
        bambu_guide.build_stopmotion(
            {"shots": [{"frames": [{"path": str(png), "hold_frames": True}]}]},
            tmp_path / "out.mp4",
        )
    with pytest.raises(ValueError, match="hold_frames"):
        bambu_guide.build_stopmotion(
            {"shots": [{"frames": [{"path": str(png), "hold_frames": 0}]}]},
            tmp_path / "out.mp4",
        )
    with pytest.raises(ValueError, match="zoom_start"):
        bambu_guide.build_stopmotion(
            {"shots": [{"zoom_start": 0.5, "frames": [{"path": str(png), "hold_frames": 4}]}]},
            tmp_path / "out.mp4",
        )
    with pytest.raises(ValueError, match="collides"):
        bambu_guide.build_stopmotion(
            {"shots": [{"frames": [{"path": str(png), "hold_frames": 4}]}]},
            png,
        )
    with pytest.raises(ValueError, match="output_gif"):
        bambu_guide.build_stopmotion(
            {"shots": [{"frames": [{"path": str(png), "hold_frames": 4}]}]},
            tmp_path / "same.mp4",
            output_gif=tmp_path / "same.mp4",
        )

    # CLI exit code 2 on validation error
    bad_spec = tmp_path / "bad.json"
    bad_spec.write_text(json.dumps({"shots": []}), encoding="utf-8")
    assert bambu_guide.main(["build-stopmotion", "--spec", str(bad_spec), "--output", str(tmp_path / "x.mp4")]) == 2

    # Missing ffmpeg -> FALLBACK_WEBGL and CLI exit code 1
    orig_which = bambu_guide.shutil.which
    monkeypatch.setattr(
        bambu_guide.shutil,
        "which",
        lambda name, *a, **kw: None if name == "ffmpeg" else orig_which(name, *a, **kw),
    )
    good_spec = {"shots": [{"frames": [{"path": str(png), "hold_frames": 6}]}]}
    res = bambu_guide.build_stopmotion(good_spec, tmp_path / "out.mp4")
    assert res["verdict"] == "FALLBACK_WEBGL"
    spec_file = tmp_path / "good.json"
    spec_file.write_text(json.dumps(good_spec), encoding="utf-8")
    assert bambu_guide.main(["build-stopmotion", "--spec", str(spec_file), "--output", str(tmp_path / "out.mp4")]) == 1

    # Multi-shot 1-frame-per-shot slideshow (even with duplicated paths) is blocked by default,
    # allowed only when allow_slideshow=True / --allow-slideshow is explicitly passed.
    png2 = tmp_path / "f2.png"
    bambu_cad_preview._write_rgb_png(png2, 64, 48, bytearray([140, 80, 30] * (64 * 48)))
    slideshow_spec = {
        "shots": [
            {"id": "s1", "chapter": "1. Glue", "frames": [{"path": str(png), "hold_frames": 24}, {"path": str(png), "hold_frames": 24}]},
            {"id": "s2", "chapter": "2. Seat", "frames": [{"path": str(png2), "hold_frames": 24}]},
        ]
    }
    with pytest.raises(ValueError, match="1 unique photo per shot"):
        bambu_guide.build_stopmotion(slideshow_spec, tmp_path / "slide.mp4")
    slide_file = tmp_path / "slide.json"
    slide_file.write_text(json.dumps(slideshow_spec), encoding="utf-8")
    assert bambu_guide.main(["build-stopmotion", "--spec", str(slide_file), "--output", str(tmp_path / "slide.mp4")]) == 2
    # Explicit override passes validation (hits FALLBACK_WEBGL here since ffmpeg is mocked out)
    res_slide = bambu_guide.build_stopmotion(slideshow_spec, tmp_path / "slide.mp4", allow_slideshow=True)
    assert res_slide["verdict"] == "FALLBACK_WEBGL"
    assert (
        bambu_guide.main(
            ["build-stopmotion", "--spec", str(slide_file), "--output", str(tmp_path / "slide.mp4"), "--allow-slideshow"]
        )
        == 1
    )


def test_guide_build_stopmotion_encoders_mixed_dims_and_ffprobe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util
    import subprocess

    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin is None:
        pytest.skip("ffmpeg not installed; skipping stop-motion encode tests")

    def make_solid_png(path: Path, w: int, h: int, rgb: tuple[int, int, int]) -> Path:
        bambu_cad_preview._write_rgb_png(path, w, h, bytearray(list(rgb) * (w * h)))
        return path

    # Mix landscape even PNG, portrait odd PNG, odd-dim landscape PNG, and real JPEG
    f_land = make_solid_png(tmp_path / "f1_land.png", 320, 200, (240, 120, 30))
    f_port = make_solid_png(tmp_path / "f2_port_odd.png", 181, 275, (25, 70, 185))
    f_odd = make_solid_png(tmp_path / "f3_odd.png", 333, 211, (235, 240, 245))
    f_jpg = tmp_path / "f4_real.jpg"
    subprocess.run(
        [ffmpeg_bin, "-y", "-loglevel", "error", "-i", str(f_land), "-frames:v", "1", str(f_jpg)],
        check=True,
    )

    # Corrupt image must raise ValueError cleanly (not mask as dependency fallback)
    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(b"not-a-valid-image-at-all")
    with pytest.raises(ValueError, match="Failed to decode image"):
        bambu_guide.build_stopmotion(
            {"shots": [{"frames": [{"path": str(corrupt), "hold_frames": 4}]}]},
            tmp_path / "corrupt_out.mp4",
            encoder="ffmpeg",
        )

    storyboard = {
        "fps": 24,
        "width": 321,  # odd -> normalized to 320 even
        "shots": [
            {
                "id": "s1",
                "chapter": "1A Glue",
                "title": "1A. Apply spaced 2 mm dots",
                "subtitle": "Keep dots centered on wall",
                "accent": "#41f0dc",
                "blend_frames": 1,
                "zoom_start": 1.0,
                "zoom_end": 1.04,
                "frames": [
                    {"path": f_land.name, "hold_frames": 7},
                    {"path": f_port.name, "hold_frames": 7},
                ],
            },
            {
                "id": "s2",
                "chapter": "1B Seat",
                "title": "1B. Drop panel straight down",
                "subtitle": "Press 20 s",
                "accent": "#ff8f3a",
                "blend_frames": 0,
                "frames": [
                    {"path": f_odd.name, "hold_frames": 5},
                    {"path": f_jpg.name, "hold_frames": 6},
                ],
            },
        ],
    }
    # Expected schedule: shot 1 = 7 + 1 + 7 = 15 frames; shot 2 = 5 + 6 = 11 frames; total = 26 frames
    expected_frames = 26

    def probe_video(mp4_path: Path) -> tuple[int, int, int]:
        ffprobe_bin = shutil.which("ffprobe")
        assert ffprobe_bin is not None
        out = subprocess.check_output(
            [
                ffprobe_bin, "-v", "error", "-count_frames",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height,nb_read_frames",
                "-of", "csv=p=0",
                str(mp4_path),
            ],
            text=True,
        ).strip()
        w_s, h_s, n_s = out.split(",")
        return int(w_s), int(h_s), int(n_s)

    # 1. Pure-ffmpeg encoder + companion GIF
    out_ff = tmp_path / "out_ffmpeg.mp4"
    out_gif = tmp_path / "out_ffmpeg.gif"
    res_ff = bambu_guide.build_stopmotion(
        storyboard,
        out_ff,
        output_gif=out_gif,
        encoder="ffmpeg",
        base_dir=tmp_path,
    )
    assert res_ff["verdict"] == "OK"
    assert res_ff["encoder"] == "ffmpeg-fallback"
    assert res_ff["degraded"] == ["slider_zoom", "caption_bar"]
    assert res_ff["frame_count"] == expected_frames
    assert res_ff["unique_photos"] == 4
    assert res_ff["motion_density"] == {
        "total_shots": 2,
        "multi_frame_shots": 2,
        "unique_photos": 4,
        "avg_photos_per_shot": 2.0,
    }
    assert any("Low stop-motion frame density" in w for w in res_ff.get("warnings") or [])

    # Opening action shot (e.g. pause_insert before parts_flatlay) MUST warn when <3 unique photos,
    # while parts_flatlay itself is exempt by kind/id regardless of position.
    pause_first_spec = {
        "fps": 24,
        "width": 320,
        "shots": [
            {"id": "pause_insert_1", "kind": "pause_insert", "chapter": "Pause Insert", "frames": [{"path": f_land.name, "hold_frames": 6}]},
            {"id": "parts_flatlay", "kind": "flatlay", "chapter": "Parts", "frames": [{"path": f_port.name, "hold_frames": 6}]},
            {"id": "step_1_glue_sweep", "kind": "glue_sweep", "chapter": "1A Glue", "frames": [{"path": f_land.name, "hold_frames": 4}, {"path": f_port.name, "hold_frames": 4}, {"path": f_odd.name, "hold_frames": 4}]},
            {"id": "step_1_piece_drop", "kind": "piece_drop", "chapter": "1B Drop", "frames": [{"path": f_land.name, "hold_frames": 4}, {"path": f_port.name, "hold_frames": 4}, {"path": f_jpg.name, "hold_frames": 4}]},
        ],
    }
    res_pause = bambu_guide.build_stopmotion(
        pause_first_spec, tmp_path / "pause_first.mp4", encoder="ffmpeg", base_dir=tmp_path
    )
    assert res_pause["verdict"] == "OK"
    pause_warns = " ".join(res_pause.get("warnings") or [])
    assert "Pause Insert" in pause_warns
    assert "Parts" not in pause_warns
    assert res_ff["width"] == 320
    assert res_ff["height"] == 200
    assert res_ff["chapters"][0]["frame"] == 0
    assert res_ff["chapters"][0]["time"] == 0.0
    assert res_ff["chapters"][1]["frame"] == 15
    assert res_ff["chapters"][1]["time"] == round(15 / 24.0, 3)
    assert b"ftyp" in out_ff.read_bytes()[:32]
    gif_raw = out_gif.read_bytes()
    assert gif_raw[:6] == b"GIF89a"
    assert b"NETSCAPE2.0" in gif_raw
    if shutil.which("ffprobe"):
        pw, ph, pn = probe_video(out_ff)
        assert (pw, ph, pn) == (320, 200, expected_frames)

    # 2. Automatic fallback when PIL & uv are absent
    orig_find = bambu_guide.importlib.util.find_spec
    orig_which = bambu_guide.shutil.which
    with monkeypatch.context() as mp:
        mp.setattr(bambu_guide.importlib.util, "find_spec", lambda name, *a, **kw: None if name == "PIL" else orig_find(name, *a, **kw))
        mp.setattr(bambu_guide.shutil, "which", lambda name, *a, **kw: None if name == "uv" else orig_which(name, *a, **kw))
        out_auto = tmp_path / "out_auto_fb.mp4"
        res_auto = bambu_guide.build_stopmotion(storyboard, out_auto, encoder="auto", base_dir=tmp_path)
        assert res_auto["verdict"] == "OK"
        assert res_auto["encoder"] == "ffmpeg-fallback"
        assert res_auto["frame_count"] == expected_frames

    # 2b. Automatic fallback when Pillow worker fails dependency init (exit 42 DEPENDENCY_ERROR)
    orig_run = bambu_guide.subprocess.run
    def fake_dep_err_run(cmd, *a, **kw):
        if any("stopmotion_worker.py" in str(c) for c in cmd):
            return subprocess.CompletedProcess(
                cmd, 42, stdout='{"verdict": "DEPENDENCY_ERROR", "error": "broken PIL"}\n', stderr=""
            )
        return orig_run(cmd, *a, **kw)

    with monkeypatch.context() as mp:
        mp.setattr(bambu_guide.importlib.util, "find_spec", lambda name, *a, **kw: object() if name == "PIL" else orig_find(name, *a, **kw))
        mp.setattr(bambu_guide.subprocess, "run", fake_dep_err_run)
        out_dep_fb = tmp_path / "out_dep_fb.mp4"
        res_dep_fb = bambu_guide.build_stopmotion(storyboard, out_dep_fb, encoder="auto", base_dir=tmp_path)
        assert res_dep_fb["verdict"] == "OK"
        assert res_dep_fb["encoder"] == "ffmpeg-fallback"
        assert res_dep_fb["frame_count"] == expected_frames

    # 3. Pillow encoder (with caption_bar=True and caption_bar=False) when PIL is available
    if importlib.util.find_spec("PIL") is not None:
        with pytest.raises(ValueError, match="Failed to decode image"):
            bambu_guide.build_stopmotion(
                {"shots": [{"frames": [{"path": str(corrupt), "hold_frames": 4}]}]},
                tmp_path / "corrupt_pil.mp4",
                encoder="pillow",
            )
        out_pil = tmp_path / "out_pillow.mp4"
        res_pil = bambu_guide.build_stopmotion(
            storyboard, out_pil, caption_bar=True, encoder="pillow", base_dir=tmp_path
        )
        assert res_pil["verdict"] == "OK"
        assert res_pil["encoder"] == "pillow-ffmpeg"
        assert res_pil["degraded"] == []
        assert res_pil["width"] == 320
        assert res_pil["height"] == 256  # 200 photo + 56 caption bar
        assert res_pil["frame_count"] == expected_frames
        assert res_pil["chapters"] == res_ff["chapters"]
        if shutil.which("ffprobe"):
            pw, ph, pn = probe_video(out_pil)
            assert (pw, ph, pn) == (320, 256, expected_frames)

        out_nobar = tmp_path / "out_pillow_nobar.mp4"
        res_nobar = bambu_guide.build_stopmotion(
            storyboard, out_nobar, caption_bar=False, encoder="pillow", base_dir=tmp_path
        )
        assert res_nobar["verdict"] == "OK"
        assert res_nobar["height"] == 200
        assert res_nobar["frame_count"] == expected_frames
        if shutil.which("ffprobe"):
            pw, ph, pn = probe_video(out_nobar)
            assert (pw, ph, pn) == (320, 200, expected_frames)


def test_guide_render_html_video_mode_mixed_tabs_and_xss(tmp_path: Path) -> None:
    mp4 = tmp_path / "asm.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom")
    webm = tmp_path / "clip.webm"
    webm.write_bytes(b"\x1a\x45\xdf\xa3webm")
    gif = tmp_path / "disc.gif"
    gif.write_bytes(
        b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
    )

    # 1. Top-level video mode with chapters, tips, XSS payloads, and invalid tone/accent sanitization
    spec_vid = {
        "title": "Doghouse <Stop-Motion>",
        "subtitle": "24fps locked-camera build",
        "video": str(mp4),
        "do": "Apply spaced 2 mm dots.",
        "avoid": "Never flood </script><img onerror=alert(1)> lines.",
        "chapters": [
            {
                "time": 0.0,
                "label": "1A Glue",
                "title": "1A. </script> Dots",
                "subtitle": "Centered on wall",
                "accent": "red;background:url(evil)",
            },
            {
                "time": 3.5,
                "label": "1B Seat",
                "title": "1B. Seat",
                "subtitle": "Press 20s",
                "accent": "#ff8f3a",
            },
        ],
        "tips": [
            {"title": "Spaced Dots", "body": "2 mm dots every 10 mm", "tone": "evil\" onclick=x"},
            {"title": "Dry Puppy", "body": "Zero glue on flexi joints", "tone": "green"},
        ],
    }
    out_vid = tmp_path / "video_guide.html"
    res = bambu_guide.render_html_guide(spec_vid, out_vid, embed_base64=True)
    assert res["verdict"] == "OK"
    assert res["has_video"] is True
    assert res["tab_count"] == 1
    html_txt = out_vid.read_text(encoding="utf-8")
    assert re.search(r"\b\d+(?:\.\d+)?vh\b", html_txt, re.I) is None
    assert "height: 100%" not in html_txt.lower()
    assert "background: transparent" in html_txt
    assert "<video " in html_txt
    assert "data:video/mp4;base64," in html_txt
    assert 'data-rate="0.5"' in html_txt
    assert 'data-rate="1.5"' in html_txt
    assert 'id="chap-btns"' in html_txt
    assert 'id="live-cap"' in html_txt
    assert 'id="tips-box"' in html_txt
    assert "Doghouse &lt;Stop-Motion&gt;" in html_txt
    assert "</script><img" not in html_txt
    assert "red;background:url(evil)" not in html_txt
    assert "evil\\\" onclick=x" not in html_txt
    assert '"accent":"#41f0dc"' in html_txt
    assert '"tone":"cyan"' in html_txt

    # 2. Mixed .webm video + .gif tabs with pause-on-switch logic
    spec_mix = {
        "title": "Mixed Guide",
        "tabs": [
            {"label": "1. Assemble", "video": str(webm), "do": "Seat straight down.", "avoid": "No twisting."},
            {"label": "2. Disconnect", "gif": str(gif), "tone": "warn", "do": "Fold outward.", "avoid": "No prying."},
        ],
    }
    out_mix = tmp_path / "mixed_guide.html"
    res_mix = bambu_guide.render_html_guide(spec_mix, out_mix, embed_base64=True)
    assert res_mix["tab_count"] == 2
    assert res_mix["has_video"] is True
    mix_txt = out_mix.read_text(encoding="utf-8")
    assert "data:video/webm;base64," in mix_txt
    assert "data:image/gif;base64," in mix_txt
    assert 'data-gif="1"' in mix_txt
    assert "el.pause()" in mix_txt

    # 3. Invalid tab combinations raise ValueError
    with pytest.raises(ValueError, match="both"):
        bambu_guide.render_html_guide(
            {"tabs": [{"label": "Bad", "gif": str(gif), "video": str(mp4)}]},
            tmp_path / "bad1.html",
        )
    with pytest.raises(ValueError, match="exactly one"):
        bambu_guide.render_html_guide(
            {"tabs": [{"label": "Empty"}]},
            tmp_path / "bad2.html",
        )


def _make_sliced_3mf(
    path: Path,
    slice_info_xml: str,
    plate_gcodes: dict[int, str] | None = None,
    project_settings: dict | None = None,
    plate_pngs: list[int] | None = None,
) -> Path:
    png_stub = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Metadata/slice_info.config", slice_info_xml)
        if project_settings is not None:
            zf.writestr("Metadata/project_settings.config", json.dumps(project_settings))
        for p_idx in (plate_pngs if plate_pngs is not None else [1]):
            zf.writestr(f"Metadata/plate_{p_idx}.png", png_stub)
        for p_idx, gc in (plate_gcodes or {}).items():
            zf.writestr(f"Metadata/plate_{p_idx}.gcode", gc)
    return path


def test_gcode_filament_parser_and_reconciliation_vt2_bug(tmp_path: Path) -> None:
    # 1 mm of 1.75 mm PLA at 1.26 g/cm^3 is ~0.003030655 g -> ~329.96 mm per gram.
    mm_per_g = 1000.0 / (3.141592653589793 * (1.75 / 2.0) ** 2 * 1.26)
    s3_slab_mm = 11.47 * mm_per_g
    s3_extra_pos_mm = 1.23 * mm_per_g
    s3_retract_mm = 0.68 * mm_per_g  # 11.47 + 1.23 + 0.09 startup = 12.79g pos; minus 0.68g = 12.11g net
    s1_mm = 8.26 * mm_per_g
    s2_mm = 1.22 * mm_per_g
    s4_mm = 3.03 * mm_per_g

    gcode = "\n".join([
        "; filament_density: 1.26,1.26,1.26,1.26",
        "; filament_diameter: 1.75,1.75,1.75,1.75",
        "G92 E0; G1 E-500 F1200",  # inline comment must NOT execute G1 E-500
        "G1 X10 Y200 E15 ; absolute prime line part 1",
        "G1 X10 Y20 E30 ; absolute prime line part 2 (net 30mm ~ 0.09g before ;VT2)",
        "G92 E5.0 ; non-zero G92 reset",
        "G1 X20 E5.0 ; zero delta after non-zero G92",
        ";VT2 H-1",
        "M83 ; relative extrusion",
        f"G1 X50 E{s3_slab_mm:.4f}",
        "G1 E-.8 F1800",  # abbreviated negative float
        "G1 E.8 F1800",   # abbreviated positive float cancels retraction
        f"G1 X60 E{s3_extra_pos_mm:.4f}",
        f"G1 E-{s3_retract_mm:.4f}",
        "M620 S0A",
        "M620.1 E F523 T240",  # flush params, must NOT change tool or break parser
        "T0",
        "G92 E0",
        f"G1 X70 E{s1_mm:.4f}",
        "M620 S1A",
        "T1",
        f"G1 X80 E{s2_mm:.4f}",
        "M620 S3A",
        "T3",
        f"G1 X90 E{s4_mm:.4f}",
        "M620 S255",  # unload without trailing A
        "T255",
        "G1 E500 ; post-unload move must not be attributed",
    ])
    parsed = bambu_preflight.parse_gcode_filament_grams(gcode)
    assert parsed.complete is True
    assert parsed.observed_slots == [1, 2, 3, 4]
    assert abs(parsed.grams_by_slot[1] - 8.26) <= 0.05
    assert abs(parsed.grams_by_slot[2] - 1.22) <= 0.05
    assert abs(parsed.grams_by_slot[3] - 12.11) <= 0.05
    assert abs(parsed.grams_by_slot[4] - 3.03) <= 0.05

    # Metadata suffers Bambu Studio 2.9 initial-extruder misattribution: Slot 1 overcounted, Slot 3 undercounted
    slice_xml = """<config><plate>
      <metadata key="index" value="1" />
      <metadata key="prediction" value="10560" />
      <metadata key="weight" value="24.65" />
      <filament id="1" type="PLA" color="#FFFFFF" used_g="19.70" />
      <filament id="2" type="PLA" color="#C12E1F" used_g="1.25" />
      <filament id="3" type="PLA" color="#0A2989" used_g="0.65" />
      <filament id="4" type="PLA" color="#FF6A13" used_g="3.05" />
    </plate></config>"""
    sliced_3mf = _make_sliced_3mf(tmp_path / "tile.gcode.3mf", slice_xml, plate_gcodes={1: gcode})

    rec = bambu_preflight.extract_reconciled_slot_grams(sliced_3mf)
    assert rec.source == "gcode_reconciled"
    assert abs(rec.grams[1] - 8.26) <= 0.05
    assert abs(rec.grams[3] - 12.11) <= 0.05
    assert any("Slot 1" in w and "Slot 3" in w for w in rec.warnings)

    # Verify slice gate runway uses reconciled Slot 3 (12.11g * 1.15 = 13.93g > 10g remaining -> BLOCKED)
    packed_stl = _make_box_stl(tmp_path / "box.stl", 20, 20, 2)
    packed_3mf = tmp_path / "tile_packed.3mf"
    _pack_helper(
        tmp_path,
        {
            "preset": "0.24mm Standard @BBL P2S",
            "objects": [{
                "name": "tile",
                "extruder": 1,
                "transform": "1 0 0 0 1 0 0 0 1 128.0 128.0 0.0",
                "parts": [{"name": "tile", "source": str(packed_stl), "extruder": 1}],
            }],
        },
        packed_3mf,
    )

    out_dir = tmp_path / "slice_out"
    out_dir.mkdir()
    shutil.copyfile(sliced_3mf, out_dir / "tile_packed.gcode.3mf")
    # Drop a stale sibling plate_1.gcode that must NOT contaminate mock run
    (out_dir / "plate_1.gcode").write_text(";VT0\nM83\nG1 E99999\n", encoding="utf-8")

    mock_res = tmp_path / "result.json"
    mock_res.write_text(json.dumps({
        "return_code": 0,
        "warning_message": "",
        "error_string": "Success.",
        "sliced_plates": [{
            "index": 1,
            "filaments": [
                {"id": 1, "total_used_g": 19.70},
                {"id": 2, "total_used_g": 1.25},
                {"id": 3, "total_used_g": 0.65},
                {"id": 4, "total_used_g": 3.05},
            ],
        }],
    }), encoding="utf-8")
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps({
        "printer": {"model": "P2S", "state": "IDLE"},
        "ams_slots": [
            {"slot": 1, "label": "A1", "present": True, "remain_grams": 500.0, "remain_unknown": False},
            {"slot": 2, "label": "A2", "present": True, "remain_grams": 500.0, "remain_unknown": False},
            {"slot": 3, "label": "A3", "present": True, "remain_grams": 10.0, "remain_unknown": False},
            {"slot": 4, "label": "A4", "present": True, "remain_grams": 500.0, "remain_unknown": False},
        ],
    }), encoding="utf-8")

    report = bambu_slice_gate.run_slice_gate(
        input_path=packed_3mf,
        output_dir=out_dir,
        skip_cad_receipt=True,
        check_runway=True,
        status_file=str(status_file),
        mock_result_json=mock_res,
    )
    assert report["verdict"] == "BLOCKED"
    assert report["slice_summary"]["gram_source"] == "gcode_reconciled"
    assert abs(report["slice_summary"]["reconciled_filament_grams"]["3"] - 12.11) <= 0.05
    assert any("A3" in b or "Slot 3" in b for b in report["blockers"])


def test_gcode_parser_h2d_incomplete_and_implausible_never_lower_runway(tmp_path: Path) -> None:
    # H2D multi-hotend T1001 marks parse incomplete and retains metadata safely
    h2d_gc = "; filament_density: 1.26,1.26\n; filament_diameter: 1.75,1.75\nM83\nT1001\nG1 E100\n"
    res_h2d = bambu_preflight.parse_gcode_filament_grams(h2d_gc)
    assert res_h2d.complete is False
    assert res_h2d.unsupported_reason is not None
    rec_h2d = bambu_preflight.reconcile_slot_grams({1: 40.0, 2: 15.0}, res_h2d)
    assert rec_h2d.source == "slice_metadata_incomplete_gcode"
    assert rec_h2d.grams == {1: 40.0, 2: 15.0}
    assert rec_h2d.warnings

    # Implausible tiny gcode total vs metadata must never lower runway requirements
    tiny_gc = "; filament_density: 1.26,1.26\n; filament_diameter: 1.75,1.75\n;VT0\nM83\nG1 E330\n;VT1\nG1 E660\n"
    res_tiny = bambu_preflight.parse_gcode_filament_grams(tiny_gc)
    assert res_tiny.complete is True
    rec_tiny = bambu_preflight.reconcile_slot_grams({1: 50.0, 2: 1.0}, res_tiny)
    assert rec_tiny.source == "slice_metadata_guarded"
    assert rec_tiny.grams[1] >= 50.0
    assert rec_tiny.grams[2] >= res_tiny.grams_by_slot[2]


def test_gcode_parser_counts_arc_fitting_g2_g3_extrusion() -> None:
    mm_per_g = 1000.0 / (3.141592653589793 * (1.75 / 2.0) ** 2 * 1.26)
    arc_gc = "\n".join([
        "; filament_density: 1.26,1.26",
        "; filament_diameter: 1.75,1.75",
        ";VT0",
        "M83",
        f"G1 X50 Y50 E{80.0 * mm_per_g:.4f}",
        "M620 S1A",
        "T1",
        f"G2 X60 Y60 I5 J0 E{12.0 * mm_per_g:.4f}",
        f"G3 X50 Y50 I-5 J0 E{8.0 * mm_per_g:.4f}",
        "M620 S255",
    ])
    parsed = bambu_preflight.parse_gcode_filament_grams(arc_gc)
    assert parsed.complete is True
    assert abs(parsed.grams_by_slot[1] - 80.0) <= 0.05
    assert abs(parsed.grams_by_slot[2] - 20.0) <= 0.05
    rec = bambu_preflight.reconcile_slot_grams({1: 80.0, 2: 20.0}, parsed)
    assert rec.source == "slice_metadata"
    assert rec.grams == {1: 80.0, 2: 20.0}


def test_multi_plate_selection_rejects_ambiguity_and_selects_explicit_plate(tmp_path: Path) -> None:
    xml_two = """<config>
      <plate><metadata key="index" value="1" /><filament id="1" used_g="10.0" /></plate>
      <plate><metadata key="index" value="2" /><filament id="2" used_g="25.0" /></plate>
    </config>"""
    multi_3mf = _make_sliced_3mf(tmp_path / "multi.gcode.3mf", xml_two, plate_pngs=[1, 2])

    with pytest.raises(ValueError, match="Multi-plate"):
        bambu_preflight.extract_required_grams(multi_3mf)

    g2 = bambu_preflight.extract_required_grams(multi_3mf, plate_index=2)
    assert g2 == {2: 25.0}


def test_guide_render_html_max_embed_bytes_cap_and_fallbacks(tmp_path: Path) -> None:
    gif = tmp_path / "disc.gif"
    gif.write_bytes(
        b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
    )
    # 1. Missing ffmpeg degrades cleanly with warning and leaves source untouched
    fake_mp4 = tmp_path / "big_fake.mp4"
    orig_bytes = b"\x00\x00\x00\x18ftypmp42" + (b"\xAB" * 20000)
    fake_mp4.write_bytes(orig_bytes)
    out_nof = tmp_path / "no_ffmpeg.html"
    res_nof = bambu_guide.render_html_guide(
        {"title": "Cap Test", "video": str(fake_mp4)},
        out_nof,
        embed_base64=True,
        max_embed_bytes=12000,
        ffmpeg_override="",
    )
    assert res_nof["verdict"] == "OK"
    assert res_nof["inline_transcoded"] is False
    assert res_nof["exceeds_max_embed_bytes"] is True
    assert any("ffmpeg" in w.lower() for w in res_nof.get("warnings", []))
    assert fake_mp4.read_bytes() == orig_bytes

    # 2. max_embed_bytes=0 disables auto-transcoding consistently
    out_dis = tmp_path / "disabled_cap.html"
    res_dis = bambu_guide.render_html_guide(
        {"title": "Cap Disabled", "video": str(fake_mp4)},
        out_dis,
        embed_base64=True,
        max_embed_bytes=0,
    )
    assert res_dis["inline_transcoded"] is False
    assert res_dis["exceeds_max_embed_bytes"] is False
    assert res_dis["max_embed_bytes"] == 0

    # 3. Real ffmpeg auto-transcoding across mixed tabs + repeated video + WebM->MP4 MIME update
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        pytest.skip("ffmpeg not available")

    real_mp4 = tmp_path / "hd_guide.mp4"
    # Generate a 3-second noisy 960x540 MP4 that is reliably > 150 KB so downscaling shrinks it significantly
    subprocess_mod = __import__("subprocess")
    proc = subprocess_mod.run(
        [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=960x540:rate=24:duration=3",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "14",
            str(real_mp4),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0 and real_mp4.is_file()
    orig_hd_bytes = real_mp4.read_bytes()

    # Budget tight enough to force transcoding but achievable after downscale
    spec_mixed = {
        "title": "Stop-Motion Cap Test",
        "tabs": [
            {"label": "1. Assemble", "video": str(real_mp4), "do": "Seat flush."},
            {"label": "2. Repeat", "video": str(real_mp4), "do": "Same clip deduplicated."},
            {"label": "3. Disconnect", "gif": str(gif), "tone": "warn", "do": "Snap off."},
        ],
    }
    uncompressed_html = tmp_path / "raw_mixed.html"
    raw_res = bambu_guide.render_html_guide(spec_mixed, uncompressed_html, embed_base64=True, max_embed_bytes=0)
    target_budget = int(raw_res["bytes"] * 0.70)

    capped_html = tmp_path / "capped_mixed.html"
    cap_res = bambu_guide.render_html_guide(spec_mixed, capped_html, embed_base64=True, max_embed_bytes=target_budget)
    assert cap_res["verdict"] == "OK"
    assert cap_res["inline_transcoded"] is True
    assert cap_res["bytes"] < raw_res["bytes"]
    assert cap_res["bytes"] <= target_budget
    assert cap_res["exceeds_max_embed_bytes"] is False
    # Original HD MP4 on disk MUST remain completely untouched
    assert real_mp4.read_bytes() == orig_hd_bytes

    # Impossible budget keeps smallest valid output and flags exceeds_max_embed_bytes
    tiny_html = tmp_path / "tiny_impossible.html"
    tiny_res = bambu_guide.render_html_guide(
        {"title": "Tiny Cap", "video": str(real_mp4)},
        tiny_html,
        embed_base64=True,
        max_embed_bytes=5000,
    )
    assert tiny_res["inline_transcoded"] is True
    assert tiny_res["exceeds_max_embed_bytes"] is True
    assert tiny_res["bytes"] < len(orig_hd_bytes)
    assert tiny_res.get("warnings")

    # WebM input transcoded to MP4 updates <source type="video/mp4">
    real_webm = tmp_path / "clip.webm"
    p_webm = subprocess_mod.run(
        [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=960x540:rate=24:duration=2",
            "-c:v", "libvpx", "-b:v", "1500k",
            str(real_webm),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if p_webm.returncode == 0 and real_webm.is_file():
        webm_html = tmp_path / "webm_capped.html"
        w_raw = bambu_guide.render_html_guide({"title": "W", "video": str(real_webm)}, tmp_path / "wraw.html", embed_base64=True, max_embed_bytes=0)
        w_res = bambu_guide.render_html_guide({"title": "W", "video": str(real_webm)}, webm_html, embed_base64=True, max_embed_bytes=int(w_raw["bytes"] * 0.65))
        if w_res["inline_transcoded"]:
            txt = webm_html.read_text(encoding="utf-8")
            assert "data:video/mp4;base64," in txt
            assert 'type="video/mp4"' in txt
            assert "data:video/webm;base64," not in txt


def _make_cylinder_stl(path: Path, radius: float, height: float, segments: int = 24, z0: float = 0.0) -> Path:
    """Write a watertight binary STL cylinder centered on XY=(0,0) from z0 to z0+height."""
    import math as _math
    tris = []
    ring_bot = [(radius * _math.cos(2.0 * _math.pi * i / segments), radius * _math.sin(2.0 * _math.pi * i / segments), z0) for i in range(segments)]
    ring_top = [(x, y, z0 + height) for x, y, _ in ring_bot]
    c_bot = (0.0, 0.0, z0)
    c_top = (0.0, 0.0, z0 + height)
    for i in range(segments):
        j = (i + 1) % segments
        tris.append((c_bot, ring_bot[j], ring_bot[i]))
        tris.append((c_top, ring_top[i], ring_top[j]))
        tris.append((ring_bot[i], ring_bot[j], ring_top[j]))
        tris.append((ring_bot[i], ring_top[j], ring_top[i]))
    header = b"test_cyl".ljust(80, b"\x00")
    out = bytearray(header)
    out.extend(struct.pack("<I", len(tris)))
    for a, b, c in tris:
        out.extend(struct.pack("<3f3f3f3fH", 0.0, 0.0, 1.0, *a, *b, *c, 0))
    path.write_bytes(bytes(out))
    return path


def test_assemble_check_strips_bed_offsets_and_catches_v3_badge_failures(tmp_path: Path) -> None:
    import math as _math

    # Build a multi-object .3mf with non-zero bed layout offsets matching King Crunch v3's geometry
    body_stl = _make_cylinder_stl(tmp_path / "body.stl", radius=20.0, height=48.0)
    badge_stl = _make_cylinder_stl(tmp_path / "badge.stl", radius=16.0, height=5.2)  # 32mm diameter circular badge
    spinner_stl = _make_cylinder_stl(tmp_path / "spinner.stl", radius=18.0, height=8.0)

    manifest = {
        "preset": "0.20mm Standard @BBL P2S",
        "objects": [
            {"name": "KingCrunch_Body", "extruder": 3, "transform": "1 0 0 0 1 0 0 0 1 46 214 0", "parts": [{"name": "body", "source": str(body_stl), "extruder": 3}]},
            {"name": "Badge_Left", "extruder": 4, "transform": "1 0 0 0 1 0 0 0 1 34 22 0", "parts": [{"name": "b1", "source": str(badge_stl), "extruder": 4}]},
            {"name": "Badge_Center", "extruder": 2, "transform": "1 0 0 0 1 0 0 0 1 78 22 0", "parts": [{"name": "b2", "source": str(badge_stl), "extruder": 2}]},
            {"name": "Badge_Right", "extruder": 3, "transform": "1 0 0 0 1 0 0 0 1 122 22 0", "parts": [{"name": "b3", "source": str(badge_stl), "extruder": 3}]},
            {"name": "PhantomOrbit_Extra", "extruder": 3, "transform": "1 0 0 0 1 0 0 0 1 180 80 0", "parts": [{"name": "sp", "source": str(spinner_stl), "extruder": 3}]},
        ],
    }
    packed = tmp_path / "combo.3mf"
    assert _pack_helper(tmp_path, manifest, packed)["verdict"] == "PROCEED"

    def _badge_pose(inst_id: str, obj_name: str, deg: float, r_mount: float = 24.6, z_mount: float = 13.6) -> dict:
        rad = _math.radians(deg - 90.0)
        return {
            "instance_id": inst_id,
            "object": obj_name,
            "rotate_deg": [90.0, 0.0, deg],
            "translate": [r_mount * _math.cos(rad), r_mount * _math.sin(rad), z_mount],
        }

    # Failing v3 poses: 32mm badges at -38, 0, +38 deg collide on adjacent pairs (0/-38 and 0/+38) AND block -Y face zone
    bad_poses = {
        "exclude": ["PhantomOrbit_*"],
        "poses": [
            {"instance_id": "body", "object": "KingCrunch_Body", "translate": [0, 0, 0], "rotate_deg": [0, 0, 0]},
            _badge_pose("badge_left", "Badge_Left", -38.0),
            _badge_pose("badge_center", "Badge_Center", 0.0),
            _badge_pose("badge_right", "Badge_Right", 38.0),
        ],
        "allowed_contacts": [["body", "badge_left"], ["body", "badge_center"], ["body", "badge_right"]],
        "no_occlude_zones": [
            {"name": "face_smile", "box_mm": [[-12.0, -21.0, 22.5], [12.0, -17.0, 40.5]], "facing": "-Y", "protect_from": ["badge_*"]},
        ],
    }
    bad_poses_path = tmp_path / "bad_poses.json"
    bad_poses_path.write_text(json.dumps(bad_poses, indent=2), encoding="utf-8")

    bad_res = bambu_cad_preview.assemble_check(
        packed,
        bad_poses_path,
        out_png=tmp_path / "bad_asm.png",
        receipt_path=tmp_path / "bad_asm_receipt.json",
        min_clearance_mm=0.5,
        hardware=["windup_walking_small"],
    )
    assert bad_res["verdict"] == "FAIL"
    assert bad_res["png_generated"] is True and (tmp_path / "bad_asm.png").is_file()
    pair_map = {tuple(p["pair"]): p["status"] for p in bad_res["pair_checks"]}
    assert pair_map[("badge_center", "badge_left")] == "collision"
    assert pair_map[("badge_center", "badge_right")] == "collision"
    assert pair_map[("badge_left", "badge_right")] == "clear"
    assert any(o["instance_id"] == "badge_center" and o["zone"] == "face_smile" for o in bad_res["occlusions"])
    assert bad_res["assembled_height_mm"] == pytest.approx(50.4, abs=3.0)

    # Clean poses: place badges well separated around the waist (0, 120, -120 deg) and below Z=22.5 face zone -> OK!
    small_badge_stl = _make_cylinder_stl(tmp_path / "small_badge.stl", radius=8.0, height=4.0)
    clean_manifest = {
        "preset": "0.20mm Standard @BBL P2S",
        "objects": [
            {"name": "KingCrunch_Body", "extruder": 3, "transform": "1 0 0 0 1 0 0 0 1 46 214 0", "parts": [{"name": "body", "source": str(body_stl), "extruder": 3}]},
            {"name": "Badge_Left", "extruder": 4, "transform": "1 0 0 0 1 0 0 0 1 34 22 0", "parts": [{"name": "b1", "source": str(small_badge_stl), "extruder": 4}]},
            {"name": "Badge_Center", "extruder": 2, "transform": "1 0 0 0 1 0 0 0 1 78 22 0", "parts": [{"name": "b2", "source": str(small_badge_stl), "extruder": 2}]},
            {"name": "Badge_Right", "extruder": 3, "transform": "1 0 0 0 1 0 0 0 1 122 22 0", "parts": [{"name": "b3", "source": str(small_badge_stl), "extruder": 3}]},
        ],
    }
    clean_packed = tmp_path / "clean.3mf"
    assert _pack_helper(tmp_path, clean_manifest, clean_packed)["verdict"] == "PROCEED"
    clean_poses = {
        "poses": [
            {"instance_id": "body", "object": "KingCrunch_Body", "translate": [0, 0, 0], "rotate_deg": [0, 0, 0]},
            _badge_pose("badge_left", "Badge_Left", -60.0, r_mount=21.0, z_mount=11.0),
            _badge_pose("badge_center", "Badge_Center", 0.0, r_mount=21.0, z_mount=11.0),
            _badge_pose("badge_right", "Badge_Right", 60.0, r_mount=21.0, z_mount=11.0),
        ],
        "allowed_contacts": [["body", "badge_left"], ["body", "badge_center"], ["body", "badge_right"]],
        "no_occlude_zones": [
            {"name": "face_smile", "box_mm": [[-12.0, -21.0, 22.5], [12.0, -17.0, 40.5]], "facing": "-Y", "protect_from": ["badge_*"]},
        ],
    }
    clean_poses_path = tmp_path / "clean_poses.json"
    clean_poses_path.write_text(json.dumps(clean_poses, indent=2), encoding="utf-8")
    clean_res = bambu_cad_preview.assemble_check(
        clean_packed,
        clean_poses_path,
        out_png=tmp_path / "clean_asm.png",
        receipt_path=tmp_path / "clean_asm_receipt.json",
        min_clearance_mm=0.5,
        hardware=["windup_walking_small"],
    )
    assert clean_res["verdict"] == "OK", clean_res
    assert clean_res["collisions"] == []
    assert clean_res["occlusions"] == []

    # Fail-closed validation: unmatched protect_from pattern and unposed object both raise ValueError
    unmatched_poses = dict(clean_poses)
    unmatched_poses["no_occlude_zones"] = [
        {"name": "face", "box_mm": [[-10, -21, 22], [10, -17, 40]], "facing": "-Y", "protect_from": ["nonexistent_*"]},
    ]
    unmatched_path = tmp_path / "unmatched.json"
    unmatched_path.write_text(json.dumps(unmatched_poses), encoding="utf-8")
    with pytest.raises(ValueError, match="matched zero posed instances"):
        bambu_cad_preview.assemble_check(clean_packed, unmatched_path, render_png=False)

    missing_excl_poses = dict(bad_poses)
    missing_excl_poses.pop("exclude")
    missing_excl_path = tmp_path / "missing_excl.json"
    missing_excl_path.write_text(json.dumps(missing_excl_poses), encoding="utf-8")
    with pytest.raises(ValueError, match="neither posed nor excluded"):
        bambu_cad_preview.assemble_check(packed, missing_excl_path, render_png=False)


def test_inspect_hardware_height_and_profile_conflict(tmp_path: Path) -> None:
    tall_stl = _make_box_stl(tmp_path / "tall.stl", 30.0, 30.0, 72.0)
    short_stl = _make_box_stl(tmp_path / "short.stl", 30.0, 30.0, 48.0)

    # 72mm shell fails hardware_height under windup_walking_small (max 52mm)
    r_tall = bambu_cad_preview.inspect_cad(
        tall_stl, profile="simple-block", render_png=False, receipt_path=tmp_path / "tall.json", hardware=["windup_walking_small"]
    )
    assert r_tall["verdict"] == "BLOCKED"
    assert any(f["rule"] == "hardware_height" for f in r_tall["findings"])

    # Combining detailed-character (>=70mm) with windup_walking_small (<=52mm) raises profile_conflict
    r_conflict = bambu_cad_preview.inspect_cad(
        short_stl, profile="detailed-character", render_png=False, receipt_path=tmp_path / "conflict.json", hardware=["windup_walking_small"]
    )
    assert r_conflict["verdict"] == "BLOCKED"
    assert any(f["rule"] == "profile_conflict" for f in r_conflict["findings"])

    # 48mm shell with simple-block passes windup_walking_small height cap cleanly
    r_ok = bambu_cad_preview.inspect_cad(
        short_stl, profile="simple-block", render_png=False, receipt_path=tmp_path / "short.json", hardware=["windup_walking_small"]
    )
    assert r_ok["verdict"] == "PASS", r_ok


def test_slice_gate_hardware_weight_budget_and_assembly_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PPP_HOME", str(tmp_path / "ppp_home"))
    shell_stl = _make_box_stl(tmp_path / "shell.stl", 30.0, 30.0, 46.0)
    packed = tmp_path / "shell.3mf"
    manifest = {
        "preset": "0.20mm Standard @BBL P2S",
        "objects": [
            {"name": "Shell", "extruder": 1, "transform": "1 0 0 0 1 0 0 0 1 120 120 0", "parts": [{"name": "s", "source": str(shell_stl), "extruder": 1}]}
        ],
    }
    assert _pack_helper(tmp_path, manifest, packed)["verdict"] == "PROCEED"
    cad_rcpt = tmp_path / "cad-preview-receipt.json"
    bambu_cad_preview.inspect_cad(packed, profile="simple-block", render_png=True, receipt_path=cad_rcpt, hardware=["windup_walking_small"])

    def _run_mock(out_sub: str, weight_g: float | None, object_count: int, **extra_kwargs):
        out_dir = tmp_path / out_sub
        out_dir.mkdir(parents=True, exist_ok=True)
        res_json = out_dir / "result.json"
        res_json.write_text(json.dumps({"return_code": 0, "warning_message": "", "error_string": "", "sliced_plates": [{"index": 1, "prediction": 1800, "weight": weight_g, "filaments": [{"id": 1, "used_g": weight_g or 0.0}]}]}), encoding="utf-8")
        objs_xml = "".join(f'<object identify_id="{i}" name="Obj{i}" skipped="false"/>' for i in range(1, object_count + 1))
        si_xml = f'<?xml version="1.0" encoding="UTF-8"?><config><plate><metadata key="index" value="1"/>{objs_xml}</plate></config>'
        exported = out_dir / "shell.gcode.3mf"
        with zipfile.ZipFile(exported, "w") as zf:
            zf.writestr("Metadata/slice_info.config", si_xml)
            zf.writestr("Metadata/plate_1.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        return bambu_slice_gate.run_slice_gate(
            input_path=packed,
            output_dir=out_dir,
            export_name="shell.gcode.3mf",
            cad_receipt=cad_rcpt,
            mock_result_json=res_json,
            **extra_kwargs,
        )

    # Single-object 46g shell blocks under windup_walking_small (max 20g)
    r_heavy = _run_mock("heavy", 46.0, 1, hardware=["windup_walking_small"])
    assert r_heavy["verdict"] == "BLOCKED"
    assert any("exceeds hardware max_shell_weight_g 20.0g" in b for b in r_heavy["blockers"])

    # Single-object 18g shell passes cleanly
    r_light = _run_mock("light", 18.0, 1, hardware=["windup_walking_small"])
    assert r_light["verdict"] == "PROCEED", r_light

    # Multi-object combo plate cannot certify single-shell hardware weight without isolated slice
    r_combo = _run_mock("combo", 18.0, 2, hardware=["windup_walking_small"])
    assert r_combo["verdict"] == "BLOCKED"
    assert any("object_count=2" in b for b in r_combo["blockers"])

    # Missing weight_g fails closed when weight budget is active
    r_missing = _run_mock("missing_w", None, 1, max_weight_g=25.0)
    assert r_missing["verdict"] == "BLOCKED"
    assert any("missing or invalid" in b for b in r_missing["blockers"])

    # Assembly receipt verification: FAIL receipt blocks, valid OK receipt passes, mutated poses JSON blocks
    poses_path = tmp_path / "shell_poses.json"
    poses_path.write_text(json.dumps({"poses": [{"instance_id": "shell", "object": "Shell", "translate": [0, 0, 0], "rotate_deg": [0, 0, 0]}]}), encoding="utf-8")
    asm_rcpt = tmp_path / "assembly-check-receipt.json"
    asm_ok = bambu_cad_preview.assemble_check(packed, poses_path, render_png=False, receipt_path=asm_rcpt, hardware=["windup_walking_small"])
    assert asm_ok["verdict"] == "OK"
    r_asm_ok = _run_mock("asm_ok", 18.0, 1, hardware=["windup_walking_small"], assembly_receipt=asm_rcpt)
    assert r_asm_ok["verdict"] == "PROCEED", r_asm_ok

    # Mutating poses.json after receipt generation invalidates poses_sha256 -> BLOCKED
    poses_path.write_text(json.dumps({"poses": [{"instance_id": "shell", "object": "Shell", "translate": [1, 0, 0], "rotate_deg": [0, 0, 0]}]}), encoding="utf-8")
    r_asm_stale = _run_mock("asm_stale", 18.0, 1, hardware=["windup_walking_small"], assembly_receipt=asm_rcpt)
    assert r_asm_stale["verdict"] == "BLOCKED"
    assert any("poses_sha256 mismatch" in b for b in r_asm_stale["blockers"])


def test_greptile_pr17_regressions_buried_subsolid_repeated_items_nan_and_multiplate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Buried second connected solid inside a multipart mesh must be caught as collision
    outer_box = _make_box_stl(tmp_path / "outer.stl", 40.0, 40.0, 40.0)
    # Multipart mesh: first box outside at X=60..70, second box wholly buried inside outer_box at X=10..20, Y=10..20, Z=10..20
    multi_stl = _write_multi_box_stl(
        tmp_path / "multi.stl",
        [(60.0, 0.0, 0.0, 10.0, 10.0, 10.0), (10.0, 10.0, 10.0, 10.0, 10.0, 10.0)],
    )
    buried_3mf = tmp_path / "buried.3mf"
    buried_manifest = {
        "preset": "0.20mm Standard @BBL P2S",
        "objects": [
            {"name": "Outer", "extruder": 1, "transform": "1 0 0 0 1 0 0 0 1 0 0 0", "parts": [{"name": "o", "source": str(outer_box), "extruder": 1}]},
            {"name": "Multi", "extruder": 2, "transform": "1 0 0 0 1 0 0 0 1 0 0 0", "parts": [{"name": "m", "source": str(multi_stl), "extruder": 2}]},
        ],
    }
    assert _pack_helper(tmp_path, buried_manifest, buried_3mf)["verdict"] == "PROCEED"
    buried_poses = tmp_path / "buried_poses.json"
    buried_poses.write_text(
        json.dumps(
            {
                "poses": [
                    {"instance_id": "outer", "object": "Outer", "translate": [0, 0, 0], "rotate_deg": [0, 0, 0]},
                    {"instance_id": "multi", "object": "Multi", "translate": [0, 0, 0], "rotate_deg": [0, 0, 0]},
                ]
            }
        ),
        encoding="utf-8",
    )
    buried_res = bambu_cad_preview.assemble_check(buried_3mf, buried_poses, render_png=False, receipt_path=tmp_path / "b_rcpt.json")
    assert buried_res["verdict"] == "FAIL"
    assert any(p["status"] == "collision" for p in buried_res["pair_checks"])

    # 2. Repeated build items sharing one objectid must be tracked independently via build_index
    rep_3mf = tmp_path / "repeated.3mf"
    repeated_oid = "1"
    with zipfile.ZipFile(buried_3mf, "r") as zin, zipfile.ZipFile(rep_3mf, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "3D/3dmodel.model":
                text = data.decode("utf-8")
                # Duplicate the first <item .../> in <build> so the same objectid appears twice
                import re as _re
                m = _re.search(r"<item\b[^>]*/>", text)
                assert m is not None
                oid_m = _re.search(r'objectid="([^"]+)"', m.group(0))
                assert oid_m is not None
                repeated_oid = oid_m.group(1)
                text = text.replace(m.group(0), m.group(0) + "\n    " + m.group(0), 1)
                data = text.encode("utf-8")
            zout.writestr(item, data)
    # Posing the repeated object by object_id without build_index fails closed
    dup_bad = tmp_path / "dup_bad.json"
    dup_bad.write_text(
        json.dumps(
            {
                "exclude": ["Multi"],
                "poses": [{"instance_id": "copy0", "object_id": repeated_oid, "translate": [0, 0, 0], "rotate_deg": [0, 0, 0]}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="build_index"):
        bambu_cad_preview.assemble_check(rep_3mf, dup_bad, render_png=False)

    # Posing only build_index=0 while leaving build_index=1 unaccounted also fails closed
    dup_partial = tmp_path / "dup_partial.json"
    dup_partial.write_text(
        json.dumps(
            {
                "exclude": ["Multi"],
                "poses": [{"instance_id": "copy0", "build_index": 0, "translate": [0, 0, 0], "rotate_deg": [0, 0, 0]}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="neither posed nor excluded"):
        bambu_cad_preview.assemble_check(rep_3mf, dup_partial, render_png=False)

    # Posing both build_index=0 and build_index=1 cleanly separated passes
    dup_ok = tmp_path / "dup_ok.json"
    dup_ok.write_text(
        json.dumps(
            {
                "exclude": ["Multi"],
                "poses": [
                    {"instance_id": "copy0", "build_index": 0, "translate": [0, 0, 0], "rotate_deg": [0, 0, 0]},
                    {"instance_id": "copy1", "build_index": 1, "translate": [60, 0, 0], "rotate_deg": [0, 0, 0]},
                ],
            }
        ),
        encoding="utf-8",
    )
    dup_res = bambu_cad_preview.assemble_check(rep_3mf, dup_ok, render_png=False, receipt_path=tmp_path / "dup_rcpt.json")
    assert dup_res["verdict"] == "OK", dup_res

    # 3. Non-finite limits (nan/inf) must raise ValueError instead of silently passing checks
    with pytest.raises(ValueError, match="finite"):
        bambu_slice_gate.evaluate_payload_budget(25.0, 1, None, float("nan"))
    with pytest.raises(ValueError, match="finite"):
        bambu_slice_gate.evaluate_payload_budget(25.0, 1, None, float("inf"))
    with pytest.raises(ValueError, match="finite"):
        bambu_cad_preview.assemble_check(buried_3mf, buried_poses, min_clearance_mm=float("nan"), render_png=False)

    monkeypatch.setenv("PPP_HOME", str(tmp_path / "bad_inv"))
    (tmp_path / "bad_inv").mkdir(parents=True, exist_ok=True)
    (tmp_path / "bad_inv" / "hardware_inventory.json").write_text(
        json.dumps({"parts": [{"id": "windup_walking_small", "name": "W", "status": "on_hand", "cad_spec": {"max_shell_height_mm": float("inf"), "max_shell_weight_g": float("nan")}}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid max_shell_height_mm"):
        bambu_cad_preview._resolve_hardware_height_cap(["windup_walking_small"])
    with pytest.raises(ValueError, match="invalid max_shell_weight_g"):
        bambu_slice_gate.evaluate_payload_budget(18.0, 1, ["windup_walking_small"], None)

    # 4. Multi-plate archive object_count fallback counts ONLY the selected plate, never unrelated plates
    mp_3mf = tmp_path / "two_plate.3mf"
    ms_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><config>'
        '<plate><metadata key="plater_id" value="1"/><model_instance><metadata key="object_id" value="1"/></model_instance></plate>'
        '<plate><metadata key="plater_id" value="2"/><model_instance><metadata key="object_id" value="2"/></model_instance></plate>'
        '</config>'
    )
    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        '<resources/><build><item objectid="1"/><item objectid="2"/></build></model>'
    )
    with zipfile.ZipFile(mp_3mf, "w") as zf:
        zf.writestr("Metadata/model_settings.config", ms_xml)
        zf.writestr("3D/3dmodel.model", model_xml)
    assert bambu_slice_gate._count_input_build_items(mp_3mf, plate_index=1) == 1
    assert bambu_slice_gate._count_input_build_items(mp_3mf, plate_index=2) == 1
    assert bambu_slice_gate._count_input_build_items(mp_3mf, plate_index=3) is None
