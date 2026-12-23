"""Offline unit and packing tests for the Bambu Lab X2D (0.4 mm dual-nozzle profile)."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bambu_3mf_pack  # noqa: E402
import bambu_cad_preview  # noqa: E402
import bambu_printers  # noqa: E402

MAIN, AUXILIARY = 1, 2  # Bambu Studio extruder ids on the X2D


@pytest.fixture(autouse=True)
def _no_printer_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(bambu_printers.PRINTER_ENV_VAR, raising=False)
    monkeypatch.delenv(bambu_printers.NOZZLE_ENV_VAR, raising=False)


def _box_stl(path: Path, dx: float, dy: float, dz: float) -> Path:
    """Write a watertight ASCII STL box centered at XY=0 sitting on Z=0."""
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


def _manifest(
    tmp_path: Path,
    extruders: List[int],
    size: tuple = (20.0, 20.0, 6.0),
    center: Optional[tuple] = None,
    **extra: Any,
) -> Path:
    """One object per filament slot, spread along Y so objects never collide."""
    stl = _box_stl(tmp_path / "part.stl", *size)
    objects = []
    for idx, ext in enumerate(extruders):
        obj: Dict[str, Any] = {"name": f"part{ext}", "parts": [{"name": f"part{ext}", "source": stl.name, "extruder": ext}]}
        if center is not None:
            obj["transform"] = f"1 0 0 0 1 0 0 0 1 {center[0]} {center[1] + idx * (size[1] + 12.0)} 0.0"
        objects.append(obj)
    if center is None and len(objects) > 1:
        for idx, obj in enumerate(objects):
            obj["transform"] = f"1 0 0 0 1 0 0 0 1 90.0 {40.0 + idx * (size[1] + 12.0)} 0.0"
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"plate_name": "x2d test plate", "objects": objects, **extra}), encoding="utf-8")
    return path


def _project(path: Path) -> Dict[str, Any]:
    with zipfile.ZipFile(path, "r") as zf:
        return json.loads(zf.read("Metadata/project_settings.config"))


# --- registry, reach, nozzle parsing, template ---


def test_x2d_registry_reach_and_capabilities(monkeypatch: pytest.MonkeyPatch) -> None:
    x2d = bambu_printers.get_printer("x2d")
    assert bambu_printers.get_printer("N6") is x2d
    assert bambu_printers.get_printer("Bambu Lab X2D") is x2d
    assert bambu_printers.printer_from_model("Bambu Lab X2D 0.4 nozzle") is x2d
    assert bambu_printers.printer_from_model("Bambu Lab X2D Pro 0.4 nozzle") is None

    monkeypatch.setenv(bambu_printers.PRINTER_ENV_VAR, "x2d")
    assert bambu_printers.resolve_printer() is x2d

    assert x2d.is_multi_nozzle
    assert x2d.bed_mm == (256.0, 256.0, 260.0)
    assert x2d.bed_exclude_zones == ()
    assert bambu_printers.reach(x2d, [MAIN]) == {"x_min": 0.0, "x_max": 256.0, "y_min": 0.0, "y_max": 256.0, "z_max": 260.0}
    assert bambu_printers.reach(x2d, [AUXILIARY]) == {"x_min": 20.5, "x_max": 256.0, "y_min": 0.0, "y_max": 256.0, "z_max": 256.0}
    assert bambu_printers.reach(x2d) == {"x_min": 20.5, "x_max": 256.0, "y_min": 0.0, "y_max": 256.0, "z_max": 256.0}

    desc = bambu_printers.describe(x2d)
    assert desc["enclosed"] is True
    assert desc["camera_protocol"] == "rtsps"
    assert desc["max_temps_c"] == {"nozzle": 300, "bed": 120, "chamber": 65}
    assert desc["max_ams_filaments"] == 24
    assert desc["external_spool_slots"] == 2
    assert desc["max_filaments"] == 26


def test_x2d_parse_filament_nozzles() -> None:
    x2d = bambu_printers.get_printer("x2d")
    assert bambu_printers.parse_filament_nozzles("M,M,A,A", x2d) == {1: MAIN, 2: MAIN, 3: AUXILIARY, 4: AUXILIARY}
    assert bambu_printers.parse_filament_nozzles("1:main,5:auxiliary", x2d) == {1: MAIN, 5: AUXILIARY}
    assert bambu_printers.parse_filament_nozzles("1:main,5:aux", x2d) == {1: MAIN, 5: AUXILIARY}
    assert bambu_printers.parse_filament_nozzles({"1": 1, 5: "2"}, x2d) == {1: MAIN, 5: AUXILIARY}
    with pytest.raises(ValueError, match="Unknown nozzle"):
        bambu_printers.parse_filament_nozzles("1:left", x2d)
    with pytest.raises(ValueError, match="outside 1-26"):
        bambu_printers.parse_filament_nozzles("27:main", x2d)


def test_x2d_template_structure_and_presets() -> None:
    x2d = bambu_printers.get_printer("x2d")
    tpl = json.loads(bambu_printers.template_path(x2d).read_text(encoding="utf-8"))
    p2s = json.loads(bambu_printers.template_path(bambu_printers.get_printer("p2s")).read_text(encoding="utf-8"))

    assert tpl["printer_model"] == "Bambu Lab X2D"
    assert tpl["printer_settings_id"] == "Bambu Lab X2D 0.4 nozzle"
    overrides = tpl.pop(bambu_printers.PRESET_OVERRIDES_KEY)
    dev_counts = tpl.pop("filament_dev_value_count", [])
    assert set(tpl) == set(p2s)

    n_fil = len(tpl["filament_colour"])
    assert n_fil == x2d.template_filaments == 8
    assert tpl["nozzle_diameter"] == ["0.4", "0.4"]
    assert tpl["extruder_nozzle_slot"] == ["0", "1"]
    assert tpl["extruder_printable_area"] == ["0x0,256x0,256x256,0x256", "20.5x0,256x0,256x256,20.5x256"]
    assert len(tpl["flush_volumes_matrix"]) == 2 * n_fil * n_fil
    assert len(tpl["flush_multiplier"]) == 2
    assert "X2D" in tpl["change_filament_gcode"].splitlines()[0]

    for entry in dev_counts:
        key, counts = entry.split(":")
        assert sum(int(c) for c in counts.split(",")) == len(tpl[key])
        assert len(counts.split(",")) == n_fil

    assert len(overrides) == len(x2d.presets) - 1
    assert overrides["0.08mm High Quality @BBL X2D"]["layer_height"] == "0.08"
    for preset_name, delta in overrides.items():
        assert preset_name in x2d.presets
        assert set(delta) <= set(tpl)
        assert "print_settings_id" not in delta

    assert bambu_printers.translate_preset("0.20mm Standard @BBL P2S", x2d) == "0.20mm Standard @BBL X2D"
    assert bambu_printers.translate_preset("0.08mm Extra Fine @BBL H2D", x2d) == "0.08mm High Quality @BBL X2D"


# --- packing, reach, supports, tower brim boundary, height cap, auto-layout ---


def test_x2d_pack_defaults_hueforge_and_material_preset(tmp_path: Path) -> None:
    out = tmp_path / "x2d_hf.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), out, printer="x2d", mode="hueforge")
    assert res["printer"] == "x2d"
    assert res["preset"] == "0.08mm High Quality @BBL X2D"
    proj = _project(out)
    assert bambu_printers.PRESET_OVERRIDES_KEY not in proj
    assert proj["printer_model"] == "Bambu Lab X2D"
    assert proj["printer_settings_id"] == "Bambu Lab X2D 0.4 nozzle"
    assert proj["layer_height"] == "0.08"
    assert proj["sparse_infill_pattern"] == "alignedrectilinear"
    assert proj["flush_multiplier"] == ["0.80", "0.80"]

    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["printer"] == "x2d"
    # Default placement uses X2D's best_object_pos (76.8, 128.0) and clears the default prime tower.
    assert (audit["objects"][0]["x_min"], audit["objects"][0]["x_max"]) == (66.8, 86.8)
    assert audit["prime_tower_bbox"]["x_min"] == pytest.approx(161.86, abs=0.02)

    petg = tmp_path / "x2d_petg.3mf"
    bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, [1, 5]), petg, printer="x2d", filament_nozzles="1:M,5:A", material="petg-hf"
    )
    petg_proj = _project(petg)
    assert petg_proj["filament_settings_id"][0] == "Bambu PETG HF @BBL X2D 0.4 nozzle"
    assert petg_proj["filament_type"][0] == "PETG"
    assert petg_proj["nozzle_temperature"][0] == "245"
    assert bambu_3mf_pack.audit_3mf(petg)["verdict"] == "PROCEED"


def test_x2d_x10_main_only_vs_auxiliary_and_unpinned(tmp_path: Path) -> None:
    """A part centered at X=10 mm (X 5..15) is valid on the main nozzle, blocked on auxiliary or dual."""
    out = tmp_path / "x10.3mf"

    def audit(mapping: Optional[str], extruders: List[int] = [1]) -> Dict[str, Any]:
        manifest = _manifest(tmp_path, extruders, size=(10.0, 10.0, 10.0), center=(10.0, 100.0))
        bambu_3mf_pack.pack_from_manifest(manifest, out, printer="x2d", filament_nozzles=mapping)
        return bambu_3mf_pack.audit_3mf(out)

    # Main nozzle covers X 0..256: X=10 mm passes cleanly.
    main_only = audit("1:main")
    assert main_only["verdict"] == "PROCEED", main_only["errors"]

    # Auxiliary nozzle starts at X=20.5 mm: X=10 mm is blocked with a clear shift hint.
    aux_only = audit("1:auxiliary")
    assert aux_only["verdict"] == "BLOCKED"
    assert any("auxiliary nozzle(s) can reach (X 20.5-256mm)" in e for e in aux_only["errors"])
    assert any("move it at least 15.5mm in +X" in e for e in aux_only["errors"])

    # Dual-nozzle plate at X=10 mm is blocked on shared reach.
    dual = audit("1:main,5:aux", extruders=[1, 5])
    assert dual["verdict"] == "BLOCKED"
    assert sum("main+auxiliary nozzle(s) can reach (X 20.5-256mm)" in e for e in dual["errors"]) == 2

    # Unpinned plate warns that only one nozzle can print it.
    auto = audit(None)
    assert auto["verdict"] == "PROCEED"
    assert any("only one nozzle can print it" in w for w in auto["warnings"])


@pytest.mark.parametrize("setting", ["support_filament", "support_interface_filament"])
def test_x2d_x10_auxiliary_supports_blocked(tmp_path: Path, setting: str) -> None:
    """Main model at X=10 mm using an auxiliary support/interface filament must be blocked."""
    out = tmp_path / "x10_supports.3mf"
    manifest = _manifest(
        tmp_path,
        [1],
        size=(10.0, 10.0, 10.0),
        center=(10.0, 100.0),
        project_overrides={"enable_support": "1", setting: "5"},
    )
    packed = bambu_3mf_pack.pack_from_manifest(manifest, out, printer="x2d", filament_nozzles="1:M,5:A")
    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "BLOCKED"
    assert any("main+auxiliary nozzle(s) can reach (X 20.5-256mm)" in e for e in audit["errors"])
    assert packed["filaments_used"] == audit["filaments_used"] == [1, 5]

    with pytest.raises(ValueError, match="No nozzle known"):
        bambu_3mf_pack.pack_from_manifest(manifest, out, printer="x2d", filament_nozzles="1:M")


def test_x2d_x10_disabled_or_automatic_supports_stay_main_only(tmp_path: Path) -> None:
    out = tmp_path / "x10_main_support.3mf"
    for enabled, slot in [("0", "5"), ("1", "0")]:
        manifest = _manifest(
            tmp_path,
            [1],
            size=(10.0, 10.0, 10.0),
            center=(10.0, 100.0),
            project_overrides={"enable_support": enabled, "support_filament": slot},
        )
        bambu_3mf_pack.pack_from_manifest(manifest, out, printer="x2d", filament_nozzles="1:M")
        assert bambu_3mf_pack.audit_3mf(out)["verdict"] == "PROCEED"


@pytest.mark.parametrize("brim_setting", ["3", "-1"])
def test_x2d_tower_brim_at_20_5_boundary(tmp_path: Path, brim_setting: str) -> None:
    """Prime tower brim right at X=20.5 mm passes; 0.01 mm across the boundary is blocked."""
    out = tmp_path / "tower_boundary.3mf"

    def audit(x: float, mapping: Optional[str]) -> Dict[str, Any]:
        settings = {
            "wipe_tower_x": [str(x)],
            "wipe_tower_y": ["200"],
            "prime_tower_width": "35",
            "prime_tower_brim_width": brim_setting,
        }
        # Park objects at Y=60..110 so they never collide with the prime tower at Y=200.
        manifest = _manifest(tmp_path, [1, 5], center=(120.0, 60.0), project_overrides=settings)
        bambu_3mf_pack.pack_from_manifest(manifest, out, printer="x2d", filament_nozzles=mapping)
        return bambu_3mf_pack.audit_3mf(out)

    # Main-only job can place the tower brim at X=7..48 (wipe_tower_x=10, brim=3).
    assert audit(10.0, "1:M,5:M")["verdict"] == "PROCEED"

    # Unpinned dual-filament job warns instead of blocking.
    auto = audit(10.0, None)
    assert auto["verdict"] == "PROCEED"
    assert any("Prime tower" in w and "reach" in w for w in auto["warnings"])

    # Dual-nozzle pinned: x_min = wipe_tower_x - 3 >= 20.5 -> wipe_tower_x >= 23.5;
    # x_max = wipe_tower_x + 35 + 3 <= 256 -> wipe_tower_x <= 218.
    for x in (23.5, 218.0):
        ok = audit(x, "1:M,5:A")
        assert ok["verdict"] == "PROCEED", ok["errors"]
    for x in (23.49, 218.01):
        blocked = audit(x, "1:M,5:A")
        assert blocked["verdict"] == "BLOCKED"
        assert any("Prime tower" in e and "reach" in e for e in blocked["errors"])


def test_x2d_height_cap_260_main_and_256_auxiliary(tmp_path: Path) -> None:
    """Main nozzle is capped at 260 mm (Bambu specs, vs Studio's 261); auxiliary caps at 256 mm."""
    out = tmp_path / "tall.3mf"

    def audit(height: float, mapping: str, extruders: List[int] = [1]) -> Dict[str, Any]:
        manifest = _manifest(tmp_path, extruders, size=(20.0, 20.0, height), center=(80.0, 80.0))
        bambu_3mf_pack.pack_from_manifest(manifest, out, printer="x2d", filament_nozzles=mapping)
        return bambu_3mf_pack.audit_3mf(out)

    assert audit(260.0, "1:M")["verdict"] == "PROCEED"
    over_main = audit(260.5, "1:M")
    assert over_main["verdict"] == "BLOCKED"
    assert any("prints up to 260mm" in e for e in over_main["errors"])

    assert audit(256.0, "1:A")["verdict"] == "PROCEED"
    over_aux = audit(257.0, "1:A")
    assert over_aux["verdict"] == "BLOCKED"
    assert any("auxiliary nozzle(s) print up to 256mm" in e for e in over_aux["errors"])

    assert audit(257.0, "1:M")["verdict"] == "PROCEED"
    over_dual = audit(257.0, "1:M,5:A", extruders=[1, 5])
    assert over_dual["verdict"] == "BLOCKED"
    assert any("main+auxiliary nozzle(s) print up to 256mm" in e for e in over_dual["errors"])


def test_x2d_cad_preview_envelopes(tmp_path: Path) -> None:
    # 258 mm tall part fits main nozzle (260 mm) but exceeds shared height (256 mm) -> single-nozzle warning.
    tall_ok = tmp_path / "tall_258.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1], size=(20.0, 20.0, 258.0), center=(80.0, 80.0)), tall_ok, printer="x2d")
    rcpt_ok = bambu_cad_preview.inspect_cad(tall_ok, render_png=False, receipt_path=tmp_path / "r1.json", profile="simple-block")
    bv_ok = [f for f in rcpt_ok["findings"] if f["rule"] == "build_volume"]
    assert len(bv_ok) == 1 and bv_ok[0]["severity"] == "warn"

    # 261 mm tall part exceeds the 260 mm X2D cap -> build_volume failure.
    tall_bad = tmp_path / "tall_261.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1], size=(20.0, 20.0, 261.0), center=(80.0, 80.0)), tall_bad, printer="x2d")
    rcpt_bad = bambu_cad_preview.inspect_cad(tall_bad, render_png=False, receipt_path=tmp_path / "r2.json", profile="simple-block")
    assert any(f["rule"] == "build_volume" and f["severity"] == "fail" for f in rcpt_bad["findings"])


def test_x2d_layout_moves_x10_support_part_and_tower_into_shared_reach(tmp_path: Path) -> None:
    src, dst = tmp_path / "src.3mf", tmp_path / "dst.3mf"
    settings = {"enable_support": "1", "support_filament": "5", "wipe_tower_x": ["10"]}
    manifest = _manifest(tmp_path, [1], size=(10.0, 10.0, 10.0), center=(10.0, 100.0), project_overrides=settings)
    bambu_3mf_pack.pack_from_manifest(manifest, src, printer="x2d", filament_nozzles="1:M,5:A")
    assert bambu_3mf_pack.audit_3mf(src)["verdict"] == "BLOCKED"

    bambu_3mf_pack.auto_layout_3mf(src, dst)
    audit = bambu_3mf_pack.audit_3mf(dst)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["prime_tower_bbox"]["x_min"] >= 20.5
    assert audit["objects"][0]["x_min"] >= 20.5
