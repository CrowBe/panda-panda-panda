"""Offline unit and packing tests for the Bambu Lab X2D (0.2/0.4/0.6/0.8 mm dual-nozzle profiles)."""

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
import bambu_preflight  # noqa: E402
import bambu_printers  # noqa: E402
import bambu_spools  # noqa: E402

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


# --- live LAN telemetry, AMS/external-spool mapping, runway, G-code, and spool swaps ---


def _x2d_tray(
    tray_id: int,
    *,
    color: str = "FEC600FF",
    remain: int = 100,
    tray_type: str = "PLA",
    sub_brand: str = "PLA Basic",
    tray_id_name: str = "A00-Y2",
) -> Dict[str, Any]:
    return {
        "id": str(tray_id),
        "state": 11,
        "tray_type": tray_type,
        "tray_sub_brands": sub_brand,
        "tray_color": color,
        "remain": remain,
        "tray_weight": "1000",
        "tray_id_name": tray_id_name,
        "tag_uid": f"1234567890ABCDEF{tray_id:02X}",
    }


def _x2d_live_mqtt_status(
    *,
    nested: bool = False,
    with_aux_ams: bool = False,
    with_aux_ht: bool = False,
    ext_right_type: str = "",
) -> Dict[str, Any]:
    """Sanitized Bambu Lab X2D status matching observed hardware telemetry (N6, AMS 2 Pro info=11001103 on main)."""
    units: List[Dict[str, Any]] = [
        {
            "id": "0",
            "info": "11001103",  # AMS 2 Pro (type 3), device_id=1 -> main (left) nozzle
            "humidity": "1",
            "humidity_raw": "61",
            "temp": "23.5",
            "tray": [
                _x2d_tray(0, color="C12E1FFF", remain=2, tray_id_name="A00-R00"),
                _x2d_tray(1, color="6F5034FF", remain=72, tray_id_name="A00-N1"),
                _x2d_tray(2, color="68724DFF", remain=80, sub_brand="PLA Matte", tray_id_name="A01-G7"),
                _x2d_tray(3, color="FEC600FF", remain=100, tray_id_name="A00-Y2"),
            ],
        }
    ]
    exist_bits = 0xF
    if with_aux_ams:
        units.append(
            {
                "id": "1",
                "info": "11001003",  # AMS 2 Pro (type 3), device_id=0 -> auxiliary (right) nozzle
                "humidity": "4",
                "humidity_raw": "28",
                "temp": "24.0",
                "tray": [_x2d_tray(i, color="FFFFFFFF", remain=85) for i in range(4)],
            }
        )
        exist_bits |= 0xF0
    if with_aux_ht:
        units.append(
            {
                "id": "128",
                "info": "2004",  # AMS HT (type 4), device_id=0 -> auxiliary (right) nozzle
                "humidity": "5",
                "humidity_raw": "18",
                "temp": "25.0",
                "tray": [_x2d_tray(0, color="0A2989FF", remain=60, tray_type="PETG", sub_brand="PETG HF")],
            }
        )
        exist_bits |= 1 << 16

    ams_body: Dict[str, Any] = {
        "ams": units,
        "tray_exist_bits": f"{exist_bits:x}",
        "tray_is_bbl_bits": f"{exist_bits:x}",
        "tray_read_done_bits": f"{exist_bits:x}",
    }
    vir_slot = [
        {"id": "254", "tray_type": "", "tray_color": "00000000", "remain": 0, "tray_weight": "0"},
        {
            "id": "255",
            "tray_type": ext_right_type,
            "tray_color": "28A55AFF" if ext_right_type else "00000000",
            "remain": -1 if ext_right_type else 0,
            "tray_weight": "0",
        },
    ]
    return {
        "state": "IDLE",
        "print_error": 0,
        "hms": [{"attr": 83952640, "code": 196610}],  # HMS_0501_0400_0003_0002 (common lubrication reminder)
        "printer": {"name": "X2D", "model": "N6"},
        "temperatures": {"bed_temper": 21.0, "bed_target_temper": 0.0, "nozzle_temper": 17.0, "nozzle_target_temper": 0.0},
        "ams": {"ams": ams_body, "vir_slot": vir_slot} if nested else ams_body,
        **({} if nested else {"vir_slot": vir_slot}),
    }


def _plate_meta(path: Path) -> Dict[str, str]:
    import xml.etree.ElementTree as ET

    with zipfile.ZipFile(path, "r") as zf:
        root = ET.fromstring(zf.read("Metadata/model_settings.config"))
    return {m.attrib["key"]: m.attrib.get("value", "") for m in root.find("plate").findall("metadata")}


@pytest.mark.parametrize("nested", [False, True])
def test_x2d_live_status_normalization_matches_hardware_capture(nested: bool) -> None:
    norm = bambu_preflight.normalize_printer_status(_x2d_live_mqtt_status(nested=nested))
    assert norm["printer"]["profile"] == "x2d"
    assert norm["printer"]["model"] == "N6"
    assert len(norm["ams_units"]) == 1
    unit = norm["ams_units"][0]
    assert (unit["label"], unit["type"], unit["nozzle"], unit["extruder"]) == ("A", "ams_2_pro", "main", MAIN)
    assert unit["humidity_status"] == "warning"

    by_label = {s["label"]: s for s in norm["ams_slots"]}
    assert [s["label"] for s in norm["ams_slots"]] == ["A1", "A2", "A3", "A4", "Ext-L", "Ext-R"]
    assert by_label["A1"]["remain_grams"] == 20.0 and by_label["A1"]["rfid_verified"] is True
    assert by_label["A4"]["hex"] == "#FEC600" and by_label["A4"]["nozzle"] == "main" and by_label["A4"]["extruder"] == MAIN
    assert (by_label["Ext-L"]["nozzle"], by_label["Ext-L"]["extruder"], by_label["Ext-L"]["present"]) == ("main", MAIN, False)
    assert (by_label["Ext-R"]["nozzle"], by_label["Ext-R"]["extruder"], by_label["Ext-R"]["present"]) == ("auxiliary", AUXILIARY, False)
    assert len(norm["hms_alerts"]) == 1 and norm["hms_alerts"][0]["code"] == "HMS_0501_0400_0003_0002"
    assert norm["hms_alerts"][0]["severity"] != "fatal"


def test_x2d_pack_pins_nozzles_and_colors_from_live_ams(tmp_path: Path) -> None:
    status = bambu_preflight.normalize_printer_status(_x2d_live_mqtt_status())
    out = tmp_path / "x2d_live_x10.3mf"
    manifest = _manifest(
        tmp_path, [4], size=(14.0, 14.0, 4.0), center=(10.0, 100.0), preset="0.20mm Standard @BBL X2D"
    )
    res = bambu_3mf_pack.pack_from_manifest(manifest, out, printer="x2d", ams_status=status)
    assert res["filament_map_mode"] == "Manual"
    assert res["filament_nozzles"] == {"4": "main"}
    assert res["filament_colors_synced"] == [1, 2, 3, 4]

    proj = _project(out)
    assert proj["filament_colour"][:4] == ["#C12E1F", "#6F5034", "#68724D", "#FEC600"]
    assert proj["extruder_ams_count"] == ["1#0|4#1", "1#0|4#0"]
    assert _plate_meta(out)["filament_maps"].split()[3] == str(MAIN)

    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["nozzles_used"] == ["main"]
    assert (audit["objects"][0]["x_min"], audit["objects"][0]["x_max"]) == (3.0, 17.0)


def test_x2d_multi_ams_ht_and_external_spools_grow_template(tmp_path: Path) -> None:
    status = bambu_preflight.normalize_printer_status(
        _x2d_live_mqtt_status(with_aux_ams=True, with_aux_ht=True, ext_right_type="PLA")
    )
    by_slot = {s["slot"]: s for s in status["ams_slots"]}
    # 1-4: A1-A4 (main), 5-8: B1-B4 (aux), 9: HT-A (aux), 10: Ext-L (main), 11: Ext-R (aux)
    assert (by_slot[1]["label"], by_slot[1]["nozzle"]) == ("A1", "main")
    assert (by_slot[5]["label"], by_slot[5]["nozzle"]) == ("B1", "auxiliary")
    assert (by_slot[9]["label"], by_slot[9]["nozzle"]) == ("HT-A", "auxiliary")
    assert (by_slot[10]["label"], by_slot[10]["nozzle"]) == ("Ext-L", "main")
    assert (by_slot[11]["label"], by_slot[11]["nozzle"], by_slot[11]["present"]) == ("Ext-R", "auxiliary", True)

    out = tmp_path / "x2d_multi_ams.3mf"
    res = bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, [4, 9, 11], center=(100.0, 60.0)), out, printer="x2d", ams_status=status
    )
    assert res["filament_nozzles"] == {"4": "main", "9": "auxiliary", "11": "auxiliary"}
    proj = _project(out)
    assert len(proj["filament_colour"]) == 11
    assert proj["extruder_ams_count"] == ["1#0|4#1", "1#1|4#1"]
    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["nozzles_used"] == ["main", "auxiliary"]


def test_x2d_runway_nozzle_checks_external_and_m620_gcode() -> None:
    status = bambu_preflight.normalize_printer_status(_x2d_live_mqtt_status(ext_right_type="PLA"))

    # Matching slot 4 on main nozzle passes with non-blocking advisories.
    ok = bambu_preflight.evaluate_runway({4: 0.58}, status, filament_nozzles={4: MAIN}, printer="x2d")
    assert ok["verdict"] == "PROCEED" and not ok["blockers"]
    assert any("HMS_0501_0400_0003_0002" in a for a in ok["advisories"])

    # Slot 4 sliced for auxiliary while A4 feeds main -> blocked.
    wrong_nozzle = bambu_preflight.evaluate_runway({4: 0.58}, status, filament_nozzles={4: AUXILIARY}, printer="x2d")
    assert wrong_nozzle["verdict"] == "BLOCKED"
    assert any("sliced for nozzle 2" in b and "main nozzle (1)" in b for b in wrong_nozzle["blockers"])

    # Missing nozzle map on dual-nozzle X2D -> blocked.
    missing_map = bambu_preflight.evaluate_runway({4: 0.58}, status, filament_nozzles={}, printer="x2d")
    assert missing_map["verdict"] == "BLOCKED"
    assert any("nozzle assignments" in b for b in missing_map["blockers"])

    # Printer mismatch (H2D plate checked against live X2D status) -> blocked.
    mismatch = bambu_preflight.evaluate_runway({4: 0.58}, status, filament_nozzles={4: MAIN}, printer="h2d")
    assert mismatch["verdict"] == "BLOCKED"
    assert any("targets Bambu Lab H2D" in b and "Bambu Lab X2D" in b for b in mismatch["blockers"])

    # External spool (slot 6 = Ext-R on auxiliary) has unknown weight -> UNKNOWN_RUNWAY.
    ext = bambu_preflight.evaluate_runway({6: 2.5}, status, filament_nozzles={6: AUXILIARY}, printer="x2d")
    assert ext["verdict"] == "UNKNOWN_RUNWAY"

    # Real X2D sliced G-code emits `M620 M ;enable remap`, which stays conservative and keeps slice metadata.
    x2d_gcode = "\n".join(
        [
            "; filament_density: 1.26,1.26,1.26,1.26",
            "; filament_diameter: 1.75,1.75,1.75,1.75",
            "M620 M ;enable remap",
            "M83",
            "M620 S3A H-1 B",
            "T3 H-1",
            "G1 X10 Y100 E190.0",
            "M620 S65279 B",
            "T65279",
        ]
    )
    parsed = bambu_preflight.parse_gcode_filament_grams(x2d_gcode)
    assert parsed.complete is False
    assert parsed.unsupported_reason == "unsupported_m620_mode:M620 M"
    rec = bambu_preflight.reconcile_slot_grams({4: 0.58}, parsed)
    assert rec.source == "slice_metadata_incomplete_gcode"
    assert rec.grams == {4: 0.58}


def test_x2d_spools_sync_ams_and_plan_swaps(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    inv = tmp_path / "spools.json"
    status_file = tmp_path / "status.json"
    status = bambu_preflight.normalize_printer_status(_x2d_live_mqtt_status(ext_right_type="PLA"))
    status_file.write_text(json.dumps(status), encoding="utf-8")

    rc = bambu_spools.main(["sync-ams", "--file", str(inv), "--ams-status", str(status_file)])
    assert rc == 0
    sync_out = json.loads(capsys.readouterr().out)
    assert sync_out["verdict"] == "OK"

    rc = bambu_spools.main(
        ["plan-swaps", "--file", str(inv), "--ams-status", str(status_file), "--printer", "x2d", "--colors", "#FEC600,#6F5034"]
    )
    assert rc == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["verdict"] == "OK" and plan["swaps"] == []
    kept = {k["slot"]: k for k in plan["keep_slots"]}
    assert kept["A4"]["nozzle"] == "main" and kept["A2"]["nozzle"] == "main"


# --- nozzle variants (0.2, 0.6, 0.8 mm) ---


def test_x2d_nozzle_size_profiles(monkeypatch: pytest.MonkeyPatch) -> None:
    x2d = bambu_printers.get_printer("x2d")
    assert bambu_printers.nozzle_sizes(x2d) == ["0.2", "0.4", "0.6", "0.8"]

    x2d6 = bambu_printers.get_printer("x2d", "0.6mm")
    assert x2d6.key == "x2d" and x2d6.nozzle_mm == "0.6" and x2d6.label == "Bambu Lab X2D (0.6 mm nozzle)"
    assert x2d6.bed_mm == x2d.bed_mm and x2d6.nozzles == x2d.nozzles
    assert x2d6.default_presets["hueforge"] is None
    assert bambu_printers.get_printer("x2d", "0.4") is x2d

    monkeypatch.setenv(bambu_printers.NOZZLE_ENV_VAR, "0.8")
    assert bambu_printers.resolve_printer("x2d").nozzle_mm == "0.8"
    assert bambu_printers.resolve_printer("x2d", nozzle="0.2").nozzle_mm == "0.2"

    # Presets translate across nozzle sizes by layer height when available.
    assert bambu_printers.translate_preset("0.24mm Standard @BBL P2S", x2d6) == "0.24mm Balanced Quality @BBL X2D 0.6 nozzle"
    assert bambu_printers.translate_preset("0.08mm High Quality @BBL X2D", x2d6) is None
    assert bambu_printers.translate_preset("0.08mm High Quality @BBL X2D 0.2 nozzle", x2d) == "0.08mm High Quality @BBL X2D"

    # Project detection reads both printer and bundled nozzle size.
    assert bambu_printers.printer_from_project({"printer_model": "Bambu Lab X2D", "nozzle_diameter": ["0.8", "0.8"]}).nozzle_mm == "0.8"
    assert bambu_printers.printer_from_project({"printer_settings_id": "Bambu Lab X2D 0.2 nozzle"}).nozzle_mm == "0.2"


@pytest.mark.parametrize(
    "size,line_width,low,high,base",
    [
        ("0.2", "0.22", "0.04", "0.14", "0.10mm Standard @BBL X2D 0.2 nozzle"),
        ("0.6", "0.62", "0.12", "0.42", "0.30mm Standard @BBL X2D 0.6 nozzle"),
        ("0.8", "0.82", "0.16", "0.56", "0.40mm Standard @BBL X2D 0.8 nozzle"),
    ],
)
def test_x2d_nozzle_templates_match_official_presets(
    size: str, line_width: str, low: str, high: str, base: str
) -> None:
    base_tpl = json.loads(bambu_printers.template_path(bambu_printers.get_printer("x2d")).read_text(encoding="utf-8"))
    profile = bambu_printers.get_printer("x2d", size)
    tpl = json.loads(bambu_printers.template_path(profile).read_text(encoding="utf-8"))
    assert set(tpl) == set(base_tpl)
    assert tpl["printer_model"] == "Bambu Lab X2D"
    assert tpl["printer_settings_id"] == f"Bambu Lab X2D {size} nozzle"
    assert tpl["nozzle_diameter"] == tpl["extruder_nozzle_diameter"] == [size, size]
    assert tpl["filament_settings_id"] == [f"Bambu PLA Basic @BBL X2D {size} nozzle"] * 8
    assert tpl["line_width"] == line_width
    assert tpl["min_layer_height"] == [low, low] and tpl["max_layer_height"] == [high, high]
    assert tpl["print_settings_id"] == base
    assert tpl["wipe_tower_y"] == ["183.000"]
    assert tpl["extruder_nozzle_slot"] == ["0", "1"]
    assert set(tpl[bambu_printers.PRESET_OVERRIDES_KEY]) == profile.presets - {base}


def test_x2d_pack_audit_and_cad_preview_other_nozzle_sizes(tmp_path: Path) -> None:
    out6 = tmp_path / "x2d_06.3mf"
    res6 = bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, [1, 5]), out6, printer="x2d", nozzle="0.6", filament_nozzles="1:M,5:A"
    )
    assert res6["nozzle_mm"] == "0.6" and res6["preset"] == "0.24mm Balanced Quality @BBL X2D 0.6 nozzle"
    proj6 = _project(out6)
    assert proj6["printer_settings_id"] == "Bambu Lab X2D 0.6 nozzle" and proj6["layer_height"] == "0.24"
    audit6 = bambu_3mf_pack.audit_3mf(out6)
    assert audit6["verdict"] == "PROCEED", audit6["errors"]
    assert audit6["nozzle_mm"] == "0.6"

    # Functional default and CAD preview nozzle scaling on 0.8 mm.
    out8 = tmp_path / "x2d_08.3mf"
    res8 = bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, [1], nozzle="0.8"), out8, printer="x2d", mode="functional", filament_nozzles="1:M"
    )
    assert res8["preset"] == "0.40mm Standard @BBL X2D 0.8 nozzle"
    cad8 = bambu_cad_preview.inspect_cad(out8, render_png=False, receipt_path=tmp_path / "r8.json", profile="simple-block")
    assert cad8["printer"] == "x2d" and cad8["nozzle_mm"] == 0.8

    # HueForge runs on 0.2 mm (first layer capped at 0.14 mm) and is refused on 0.6 / 0.8 mm.
    out2 = tmp_path / "x2d_hf02.3mf"
    res2 = bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, [1]), out2, printer="x2d", nozzle="0.2", mode="hueforge", filament_nozzles="1:M"
    )
    proj2 = _project(out2)
    assert res2["preset"] == "0.08mm High Quality @BBL X2D 0.2 nozzle"
    assert (proj2["layer_height"], proj2["initial_layer_print_height"]) == ("0.08", "0.14")
    for size in ("0.6", "0.8"):
        with pytest.raises(ValueError, match="needs 0.08mm layers"):
            bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "bad_hf.3mf", printer="x2d", nozzle=size, mode="hueforge")

    # Layer heights outside the 0.2 mm nozzle's range and abrasive materials on 0.2 mm are refused.
    with pytest.raises(ValueError, match=r"layer_height=0.3mm is outside what a 0.2 mm nozzle prints \(0.04-0.14mm\)"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1], layer_height="0.3"), tmp_path / "bad_lh.3mf", printer="x2d", nozzle="0.2")
    with pytest.raises(ValueError, match="Abrasive fiber/filled filament"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "bad_cf.3mf", printer="x2d", nozzle="0.2", material="pla-cf")


def test_build_printer_template_spec_handles_existing_nozzle_suffix() -> None:
    tools_dir = REPO_ROOT / "tools"
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    import build_printer_template

    for size in ("0.2", "0.6", "0.8"):
        x2d_spec = build_printer_template.template_spec("x2d", size)
        assert x2d_spec["machine"] == f"Bambu Lab X2D {size} nozzle"
        assert x2d_spec["filament"] == f"Bambu PLA Basic @BBL X2D {size} nozzle"
        h2c_spec = build_printer_template.template_spec("h2c", size)
        assert h2c_spec["filament"] == f"Bambu PLA Basic @BBL H2C {size} nozzle"


def test_x2d_02_nozzle_preserves_flow_limits_with_slot_materials(tmp_path: Path) -> None:
    """slot_materials and non-PLA material presets must never overwrite 0.2 mm / Bowden volumetric flow limits."""
    # 1. Even `slot_materials={"1": "pla"}` on X2D 0.2 mm must keep main=2 and auxiliary(Bowden)=0.5.
    out_pla = tmp_path / "x2d_02_slot_pla.3mf"
    bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, [1, 5], slot_materials={"1": "pla"}),
        out_pla,
        printer="x2d",
        nozzle="0.2",
        filament_nozzles="1:M,5:A",
    )
    proj_pla = _project(out_pla)
    assert proj_pla["filament_max_volumetric_speed"] == ["2", "2", "0.5", "0.5"] * 8

    # 2. Mixed PLA + PETG-HF on X2D 0.2 mm applies PETG temps while keeping 0.2 mm / Bowden flow caps.
    out_mix = tmp_path / "x2d_02_slot_petg.3mf"
    bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, [1, 5], slot_materials={"1": "pla", "5": "petg-hf"}),
        out_mix,
        printer="x2d",
        nozzle="0.2",
        filament_nozzles="1:M,5:A",
    )
    proj_mix = _project(out_mix)
    assert proj_mix["filament_type"][0] == "PLA" and proj_mix["filament_type"][4] == "PETG"
    assert proj_mix["nozzle_temperature"][16:20] == ["245"] * 4
    assert proj_mix["filament_max_volumetric_speed"] == ["2", "2", "0.5", "0.5"] * 8

    # 3. On X2D 0.4 mm, PLA keeps per-variant High Flow / Bowden speeds while a slower material caps down.
    out_04 = tmp_path / "x2d_04_slot_silk.3mf"
    bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, [1, 5], slot_materials={"1": "pla", "5": "pla-silk"}),
        out_04,
        printer="x2d",
        nozzle="0.4",
        filament_nozzles="1:M,5:A",
    )
    proj_04 = _project(out_04)
    assert proj_04["filament_max_volumetric_speed"][:6] == ["21", "40", "40", "21", "30", "21"]
    assert proj_04["filament_max_volumetric_speed"][24:30] == ["12"] * 6

    # 4. H2C 0.2 mm also preserves its 2 mm^3/s limit when slot_materials is supplied.
    out_h2c = tmp_path / "h2c_02_slot_pla.3mf"
    bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, [1], slot_materials={"1": "pla"}),
        out_h2c,
        printer="h2c",
        nozzle="0.2",
        filament_nozzles="1:R",
    )
    assert _project(out_h2c)["filament_max_volumetric_speed"] == ["2", "2"] * 8
