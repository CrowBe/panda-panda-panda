"""Offline tests for popular Bambu Lab printer profiles (X1C, X1E, P1S, P1P, A1 mini, H2S, H2D Pro) and multi-printer hardening."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bambu_3mf_pack  # noqa: E402
import bambu_cad_preview  # noqa: E402
import bambu_fit_test  # noqa: E402
import bambu_preflight  # noqa: E402
import bambu_printers  # noqa: E402
import bambu_spools  # noqa: E402
import bambu_viewer  # noqa: E402


NEW_PRINTER_KEYS = ("x1c", "x1e", "p1s", "p1p", "a1_mini", "h2s", "h2d_pro")


def _box_stl(path: Path, dx: float, dy: float, dz: float) -> Path:
    hx, hy = dx / 2.0, dy / 2.0
    v = [
        (-hx, -hy, 0.0), (hx, -hy, 0.0), (hx, hy, 0.0), (-hx, hy, 0.0),
        (-hx, -hy, dz), (hx, -hy, dz), (hx, hy, dz), (-hx, hy, dz),
    ]
    tris = [
        (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
        (2, 3, 7), (2, 7, 6), (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5),
    ]
    lines = ["solid box"]
    for tri in tris:
        lines += ["  facet normal 0 0 1", "    outer loop"]
        lines += [f"      vertex {v[i][0]:.4f} {v[i][1]:.4f} {v[i][2]:.4f}" for i in tri]
        lines += ["    endloop", "  endfacet"]
    lines.append("endsolid box")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _manifest(tmp_path: Path, dx: float = 40.0, dy: float = 30.0, dz: float = 10.0, tx: float = 128.0, ty: float = 128.0, **extra: Any) -> Path:
    stl = _box_stl(tmp_path / "part.stl", dx, dy, dz)
    objects = [
        {
            "name": "part1",
            "transform": f"1 0 0 0 1 0 0 0 1 {tx} {ty} 0",
            "parts": [{"name": "part1", "source": stl.name, "extruder": 1}],
        }
    ]
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"plate_name": "test plate", "objects": objects, **extra}), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("query", "expected_key"),
    [
        ("x1c", "x1c"),
        ("BL-P001", "x1c"),
        ("Bambu Lab X1 Carbon", "x1c"),
        ("Bambu Lab X1 Carbon 0.4 nozzle", "x1c"),
        ("x1e", "x1e"),
        ("C13", "x1e"),
        ("Bambu Lab X1E 0.4 nozzle", "x1e"),
        ("p1s", "p1s"),
        ("C12", "p1s"),
        ("Bambu Lab P1S 0.4 nozzle", "p1s"),
        ("p1p", "p1p"),
        ("C11", "p1p"),
        ("Bambu Lab P1P 0.4 nozzle", "p1p"),
        ("a1_mini", "a1_mini"),
        ("a1mini", "a1_mini"),
        ("a1 mini", "a1_mini"),
        ("N1", "a1_mini"),
        ("Bambu Lab A1 mini", "a1_mini"),
        ("Bambu Lab A1 mini 0.4 nozzle", "a1_mini"),
        ("h2s", "h2s"),
        ("O1S", "h2s"),
        ("Bambu Lab H2S 0.4 nozzle", "h2s"),
        ("h2d_pro", "h2d_pro"),
        ("h2dpro", "h2d_pro"),
        ("O1E", "h2d_pro"),
        ("Bambu Lab H2D Pro", "h2d_pro"),
        ("Bambu Lab H2D Pro 0.4 nozzle", "h2d_pro"),
    ],
)
def test_popular_printer_aliases_and_model_ids(query: str, expected_key: str) -> None:
    profile = bambu_printers.printer_from_model(query)
    assert profile is not None
    assert profile.key == expected_key


@pytest.mark.parametrize(
    "unknown",
    [
        "Bambu Lab H2D Ultra",
        "Bambu Lab H2D Ultra 0.4 nozzle",
        "Bambu Lab A1 Pro",
        "Bambu Lab A1 Pro 0.4 nozzle",
        "Bambu Lab X1 Carbon Plus",
        "Bambu Lab P1S Max 0.4 nozzle",
        "Prusa MK4",
    ],
)
def test_unknown_suffixed_models_rejected(unknown: str) -> None:
    assert bambu_printers.printer_from_model(unknown) is None


@pytest.mark.parametrize("key", NEW_PRINTER_KEYS)
def test_new_templates_match_p2s_key_set_and_structure(key: str) -> None:
    profile = bambu_printers.get_printer(key)
    tpl_path = bambu_printers.template_path(profile)
    assert tpl_path.is_file(), f"Missing template {tpl_path}"
    tpl = json.loads(tpl_path.read_text(encoding="utf-8"))
    p2s = json.loads(bambu_printers.template_path(bambu_printers.get_printer("p2s")).read_text(encoding="utf-8"))

    assert tpl["printer_model"] == profile.name
    assert tpl["printer_settings_id"] == f"{profile.name} 0.4 nozzle"
    overrides = tpl.pop(bambu_printers.PRESET_OVERRIDES_KEY)
    dev_counts = tpl.pop("filament_dev_value_count", [])
    assert set(tpl) == set(p2s)

    n_fil = len(tpl["filament_colour"])
    assert n_fil == profile.template_filaments
    assert len(tpl["pre_start_fan_time"]) == n_fil
    for entry in dev_counts:
        k, counts = entry.split(":")
        assert sum(int(c) for c in counts.split(",")) == len(tpl[k])
        assert len(counts.split(",")) == n_fil

    assert len(overrides) == len(profile.presets) - 1
    for preset_name, delta in overrides.items():
        assert preset_name in profile.presets
        assert set(delta) <= set(tpl)
        assert "print_settings_id" not in delta

    if profile.is_multi_nozzle:
        assert tpl["extruder_nozzle_slot"] == ["0", "1"]
        assert len(tpl["flush_volumes_matrix"]) == 2 * n_fil * n_fil
    else:
        assert len(tpl["flush_volumes_matrix"]) == n_fil * n_fil


def test_cross_printer_preset_translation() -> None:
    for key in NEW_PRINTER_KEYS:
        p = bambu_printers.get_printer(key)
        mapped_20 = bambu_printers.translate_preset("0.20mm Standard @BBL P2S", p)
        assert mapped_20 in p.presets and mapped_20.startswith("0.20mm")
        mapped_08 = bambu_printers.translate_preset("0.08mm High Quality @BBL P2S", p)
        assert mapped_08 in p.presets and mapped_08.startswith("0.08mm")


@pytest.mark.parametrize("key", ("x1c", "x1e", "p1s", "p1p"))
def test_cutter_exclusion_zone_blocked_in_audit_and_preview(tmp_path: Path, key: str) -> None:
    # Object placed in front-left cutter corner [0..18, 0..28]
    out_bad = tmp_path / f"{key}_bad.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, dx=16.0, dy=16.0, dz=10.0, tx=10.0, ty=12.0), out_bad, printer=key)
    audit_bad = bambu_3mf_pack.audit_3mf(out_bad)
    assert audit_bad["verdict"] == "BLOCKED"
    assert any("bed exclusion zone" in e for e in audit_bad["errors"])

    rcpt_bad = bambu_cad_preview.inspect_cad(out_bad, render_png=False, receipt_path=tmp_path / f"{key}_bad_rcpt.json", profile="simple-block")
    assert rcpt_bad["verdict"] == "BLOCKED"
    assert any(f["rule"] == "bed_exclude_zone" for f in rcpt_bad["findings"])

    # Same object centered cleanly passes both audit and preview
    out_ok = tmp_path / f"{key}_ok.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, dx=16.0, dy=16.0, dz=10.0, tx=128.0, ty=128.0), out_ok, printer=key)
    assert bambu_3mf_pack.audit_3mf(out_ok)["verdict"] == "PROCEED"
    rcpt_ok = bambu_cad_preview.inspect_cad(out_ok, render_png=False, receipt_path=tmp_path / f"{key}_ok_rcpt.json", profile="simple-block")
    assert not any(f["rule"] == "bed_exclude_zone" for f in rcpt_ok["findings"])


def test_a1_mini_180mm_volume_and_no_cutter_exclusion(tmp_path: Path) -> None:
    # Small part at (10, 12) on a1_mini has no cutter exclusion zone
    out_small = tmp_path / "a1m_small.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, dx=16.0, dy=16.0, dz=10.0, tx=10.0, ty=12.0), out_small, printer="a1_mini")
    assert bambu_3mf_pack.audit_3mf(out_small)["verdict"] == "PROCEED"

    # 200x200mm part exceeds A1 mini 180x180mm bed
    out_big = tmp_path / "a1m_big.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, dx=200.0, dy=200.0, dz=10.0, tx=90.0, ty=90.0), out_big, printer="a1_mini")
    audit_big = bambu_3mf_pack.audit_3mf(out_big)
    assert audit_big["verdict"] == "BLOCKED"
    assert any("180x180" in e for e in audit_big["errors"])
    rcpt_big = bambu_cad_preview.inspect_cad(out_big, render_png=False, receipt_path=tmp_path / "a1m_big_rcpt.json", profile="simple-block")
    assert any(f["rule"] == "build_volume" and f["severity"] == "fail" for f in rcpt_big["findings"])


def test_h2d_pro_dual_nozzle_and_describe_capabilities(tmp_path: Path) -> None:
    h2dp = bambu_printers.get_printer("h2d_pro")
    desc = bambu_printers.describe(h2dp)
    assert desc["enclosed"] is True
    assert desc["camera_protocol"] == "rtsps"
    assert desc["max_temps_c"] == {"nozzle": 350, "bed": 120, "chamber": 65}
    assert desc["all_nozzle_reach_mm"] == {"x_min": 25.0, "x_max": 325.0, "y_min": 0.0, "y_max": 320.0, "z_max": 320.0}

    p1p_desc = bambu_printers.describe(bambu_printers.get_printer("p1p"))
    assert p1p_desc["enclosed"] is False
    assert p1p_desc["camera_protocol"] == "tcp6000"
    assert p1p_desc["bed_exclude_zones"] == [[0.0, 0.0, 18.0, 28.0]]

    # Pack H2D Pro with dual-nozzle manual pin
    out = tmp_path / "h2dp.3mf"
    stl = _box_stl(tmp_path / "box.stl", 30.0, 30.0, 10.0)
    man = tmp_path / "h2dp_man.json"
    man.write_text(
        json.dumps(
            {
                "objects": [
                    {"name": "left_obj", "transform": "1 0 0 0 1 0 0 0 1 100 100 0", "parts": [{"name": "a", "source": stl.name, "extruder": 5}]},
                    {"name": "right_obj", "transform": "1 0 0 0 1 0 0 0 1 160 100 0", "parts": [{"name": "b", "source": stl.name, "extruder": 1}]},
                ]
            }
        ),
        encoding="utf-8",
    )
    bambu_3mf_pack.pack_from_manifest(man, out, printer="h2d_pro", filament_nozzles="1:R,5:L")
    assert bambu_3mf_pack.audit_3mf(out)["verdict"] == "PROCEED"


def test_resolve_bambu_studio_bin_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_bin = tmp_path / "bambu-studio"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_bin.chmod(fake_bin.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("BAMBU_STUDIO_BIN", str(fake_bin))
    assert bambu_preflight.resolve_bambu_studio_bin() == fake_bin


def test_spools_palette_and_plan_swaps_auto_size_multi_ams(tmp_path: Path) -> None:
    inv = tmp_path / "spools.json"
    status_file = tmp_path / "status.json"
    colors = ["#FFFFFF", "#101010", "#C12E1F", "#0A2989", "#00AE42", "#FF6A13", "#F4EE2A", "#5E43B7"]
    slots = [
        {
            "slot": i + 1,
            "label": f"{'A' if i < 4 else 'B'}{(i % 4) + 1}",
            "ams_id": 0 if i < 4 else 1,
            "tray_id": i % 4,
            "ams_type": "ams_2_pro",
            "nozzle": "main",
            "extruder": 1,
            "hex": colors[i],
            "type": "PLA",
            "sub_brand": "PLA Basic",
            "state": 11,
            "present": True,
            "rfid_verified": True,
            "rfid_tag_uid": f"TAG{i+1:04d}",
            "slot_assignment_source": "rfid",
            "needs_manual_assignment": False,
            "remain_pct": 80,
            "tray_weight_g": 1000.0,
            "remain_grams": 800.0,
            "remain_unknown": False,
        }
        for i in range(8)
    ]
    # Add an external spool to prove auto-sizing excludes Ext from AMS bay capacity
    slots.append(
        {
            "slot": 9,
            "label": "Ext",
            "ams_id": 255,
            "tray_id": 0,
            "ams_type": "external",
            "nozzle": "main",
            "extruder": 1,
            "hex": "#8E9089",
            "type": "PLA",
            "sub_brand": "PLA Basic",
            "state": 0,
            "present": True,
            "rfid_verified": False,
            "slot_assignment_source": "manual",
            "needs_manual_assignment": False,
            "remain_pct": -1,
            "tray_weight_g": 1000.0,
            "remain_grams": None,
            "remain_unknown": True,
        }
    )
    status_file.write_text(json.dumps({"state": "IDLE", "ams_slots": slots}), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "bambu_spools.py"), "palette", "--file", str(inv), "--ams-status", str(status_file)],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    pal = json.loads(proc.stdout)
    assert pal["ams_slot_limit"] == 8

    proc_plan = subprocess.run(
        [
            sys.executable, str(SCRIPTS_DIR / "bambu_spools.py"), "plan-swaps",
            "--file", str(inv), "--ams-status", str(status_file),
            "--colors", "#FFFFFF,#101010,#C12E1F,#0A2989,#00AE42,#FF6A13",
        ],
        capture_output=True, text=True, check=False,
    )
    assert proc_plan.returncode == 0, proc_plan.stdout + proc_plan.stderr
    plan = json.loads(proc_plan.stdout)
    assert plan["ams_slot_limit"] == 8
    assert plan["fits_ams_slots"] is True
    assert plan["swap_count"] == 0


def test_fit_test_nozzle_scaling_clears_min_wall(tmp_path: Path) -> None:
    stl_06 = tmp_path / "coupon_06.stl"
    res = bambu_fit_test.generate_fit_test_stl(stl_06, kind="bore", nominal_mm=8.0, nozzle_mm=0.6)
    assert res["nozzle_mm"] == 0.6
    rcpt = bambu_cad_preview.inspect_cad(
        stl_06, render_png=False, receipt_path=tmp_path / "coupon_06_rcpt.json", profile="simple-block", nozzle_mm=0.6
    )
    assert not any(f["rule"] == "min_wall" for f in rcpt["findings"])


def test_viewer_accepts_printer_nozzle_and_extended_materials(tmp_path: Path) -> None:
    stl = _box_stl(tmp_path / "block.stl", 40.0, 40.0, 10.0)
    state = bambu_viewer.build_viewer_state(stl, material="tpu", printer="a1_mini", nozzle_mm=0.4)
    assert state["printer"] == "a1_mini"
    assert state["nozzle_mm"] == 0.4
    assert state["material"] == "tpu"
    # Existing 'pp' material remains supported
    state_pp = bambu_viewer.build_viewer_state(stl, material="pp")
    assert state_pp["material"] == "pp"


def test_character_scale_adapts_for_02mm_nozzle(tmp_path: Path) -> None:
    # A 45mm character fails at 0.4mm nozzle (70mm floor) but passes at 0.2mm nozzle (35mm floor)
    stl = _box_stl(tmp_path / "mini_fig.stl", 30.0, 30.0, 45.0)
    rcpt_04 = bambu_cad_preview.inspect_cad(
        stl, render_png=False, receipt_path=tmp_path / "r04.json", profile="detailed-character", nozzle_mm=0.4
    )
    assert any(f["rule"] == "character_scale" and "0.4mm nozzle" in f["message"] for f in rcpt_04["findings"])
    rcpt_02 = bambu_cad_preview.inspect_cad(
        stl, render_png=False, receipt_path=tmp_path / "r02.json", profile="detailed-character", nozzle_mm=0.2
    )
    assert not any(f["rule"] == "character_scale" for f in rcpt_02["findings"])


def test_greptile_diagonal_bar_clear_of_cutter_corner_passes(tmp_path: Path) -> None:
    # Narrow diagonal bar from (5, 60) to (60, 5): bbox is [2..63, 2..63] (crosses [0..18, 0..28]),
    # but actual mesh stays clear of the cutter corner (min x+y >= 61 >> 18+28=46).
    p0 = (3.0, 58.0)
    p1 = (7.0, 62.0)
    p2 = (62.0, 7.0)
    p3 = (58.0, 3.0)
    v = [
        (p0[0], p0[1], 0.0), (p1[0], p1[1], 0.0), (p2[0], p2[1], 0.0), (p3[0], p3[1], 0.0),
        (p0[0], p0[1], 6.0), (p1[0], p1[1], 6.0), (p2[0], p2[1], 6.0), (p3[0], p3[1], 6.0),
    ]
    tris = [
        (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
        (2, 3, 7), (2, 7, 6), (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5),
    ]
    stl = tmp_path / "diag_bar.stl"
    lines = ["solid diag"]
    for tri in tris:
        lines += ["  facet normal 0 0 1", "    outer loop"]
        lines += [f"      vertex {v[i][0]:.4f} {v[i][1]:.4f} {v[i][2]:.4f}" for i in tri]
        lines += ["    endloop", "  endfacet"]
    lines.append("endsolid diag")
    stl.write_text("\n".join(lines) + "\n", encoding="utf-8")

    man = tmp_path / "diag_man.json"
    man.write_text(
        json.dumps(
            {
                "objects": [
                    {
                        "name": "diag_bar",
                        "transform": "1 0 0 0 1 0 0 0 1 0 0 0",
                        "parts": [{"name": "diag_bar", "source": stl.name, "extruder": 1}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "diag_x1c.3mf"
    bambu_3mf_pack.pack_from_manifest(man, out, printer="x1c")
    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert "_world_verts" not in audit["objects"][0]
    rcpt = bambu_cad_preview.inspect_cad(
        out, render_png=False, receipt_path=tmp_path / "diag_rcpt.json", profile="simple-block"
    )
    assert not any(f["rule"] == "bed_exclude_zone" for f in rcpt["findings"])


def test_greptile_explicit_bambu_studio_override_is_authoritative(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    valid_bin = tmp_path / "real-bambu-studio"
    valid_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    valid_bin.chmod(valid_bin.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("BAMBU_STUDIO_BIN", str(valid_bin))

    missing = str(tmp_path / "missing-bambu-studio")
    assert bambu_preflight.resolve_bambu_studio_bin(missing) is None
    doc = bambu_preflight.run_doctor(studio_override=missing)
    assert doc["core"]["bambu_studio"]["status"] == "missing"
    assert doc["core"]["bambu_studio"]["path"] is None


def test_greptile_viewer_recomputes_findings_when_receipt_printer_mismatches(tmp_path: Path) -> None:
    big_stl = _box_stl(tmp_path / "big_200.stl", 200.0, 200.0, 10.0)
    p2s_rcpt_path = tmp_path / "p2s_receipt.json"
    p2s_rcpt = bambu_cad_preview.inspect_cad(
        big_stl, render_png=False, receipt_path=p2s_rcpt_path, profile="simple-block", printer="p2s"
    )
    assert not any(f["rule"] == "build_volume" for f in p2s_rcpt["findings"])

    # Opening with --printer a1_mini and the old P2S receipt must recompute and surface the 180mm build_volume failure
    state = bambu_viewer.build_viewer_state(
        big_stl, findings_path=p2s_rcpt_path, printer="a1_mini", nozzle_mm=0.4
    )
    assert any(f["rule"] == "build_volume" and f["severity"] == "fail" for f in state["findings"])


def test_greptile_viewer_preserves_receipt_profile_and_settings_on_printer_override(tmp_path: Path) -> None:
    char_stl = _box_stl(tmp_path / "mini_char_45.stl", 25.0, 25.0, 45.0)
    p2s_rcpt_path = tmp_path / "char_p2s_receipt.json"
    p2s_rcpt = bambu_cad_preview.inspect_cad(
        char_stl,
        render_png=False,
        receipt_path=p2s_rcpt_path,
        profile="detailed-character",
        material="petg",
        printer="p2s",
        nozzle_mm=0.4,
    )
    assert any(f["rule"] == "character_scale" and f["severity"] == "fail" for f in p2s_rcpt["findings"])

    # Overriding only --printer a1_mini must preserve detailed-character profile and petg material
    state = bambu_viewer.build_viewer_state(
        char_stl, findings_path=p2s_rcpt_path, printer="a1_mini"
    )
    assert state["material"] == "petg"
    assert state["printer"] == "a1_mini"
    assert any(f["rule"] == "character_scale" and f["severity"] == "fail" for f in state["findings"])

