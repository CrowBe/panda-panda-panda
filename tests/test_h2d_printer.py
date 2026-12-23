"""Printer profile tests: Bambu Lab H2D dual-nozzle support alongside the original P2S behavior."""

from __future__ import annotations

import json
import subprocess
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
import bambu_slice_gate  # noqa: E402

LEFT, RIGHT = 1, 2  # Bambu Studio extruder ids on the H2D


@pytest.fixture(autouse=True)
def _no_printer_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(bambu_printers.PRINTER_ENV_VAR, raising=False)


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
    size: tuple = (40.0, 30.0, 4.0),
    center: Optional[tuple] = None,
    **extra: Any,
) -> Path:
    """One object per filament slot, spread along Y so they never collide with each other."""
    stl = _box_stl(tmp_path / "part.stl", *size)
    objects = []
    for idx, ext in enumerate(extruders):
        obj: Dict[str, Any] = {"name": f"part{ext}", "parts": [{"name": f"part{ext}", "source": stl.name, "extruder": ext}]}
        if center is not None:
            obj["transform"] = f"1 0 0 0 1 0 0 0 1 {center[0]} {center[1] + idx * (size[1] + 12.0)} 0.0"
        objects.append(obj)
    if center is None and len(objects) > 1:
        for idx, obj in enumerate(objects):
            obj["transform"] = f"1 0 0 0 1 0 0 0 1 105.0 {40.0 + idx * (size[1] + 12.0)} 0.0"
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"plate_name": "test plate", "objects": objects, **extra}), encoding="utf-8")
    return path


def _project(path: Path) -> Dict[str, Any]:
    with zipfile.ZipFile(path, "r") as zf:
        return json.loads(zf.read("Metadata/project_settings.config"))


def _plate_meta(path: Path) -> Dict[str, str]:
    import xml.etree.ElementTree as ET

    with zipfile.ZipFile(path, "r") as zf:
        root = ET.fromstring(zf.read("Metadata/model_settings.config"))
    return {m.attrib["key"]: m.attrib.get("value", "") for m in root.find("plate").findall("metadata")}


def _tray(tray_id: int, color: str = "FFFFFFFF", remain: int = 80) -> Dict[str, Any]:
    return {"id": str(tray_id), "tray_color": color, "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "state": 11, "remain": remain, "tray_weight": "1000"}


def _h2d_raw_status(model: str = "O1D", with_ht: bool = False) -> Dict[str, Any]:
    """Two AMS 2 Pro units: unit A feeds the right nozzle, unit B the left. Optional AMS HT on the left."""
    units: List[Dict[str, Any]] = [
        {"id": "0", "info": "2003", "tray": [_tray(i) for i in range(4)]},  # type 3, extruder 0 (right)
        {"id": "1", "info": "2103", "tray": [_tray(i, color="101010FF") for i in range(4)]},  # extruder 1 (left)
    ]
    if with_ht:
        units.append({"id": "128", "info": "2104", "tray": [_tray(0, color="00FF00FF", remain=40)]})  # type 4 (HT), left
    return {
        "state": "IDLE",
        "print_error": 0,
        "printer": {"name": "Workshop", "model": model, "host": "printer.local"},
        "job": {},
        "temperatures": {"bed_temper": 25.0, "nozzle_temper": 30.0},
        "ams": {"ams": {"ams": units, "tray_exist_bits": "100ff" if with_ht else "ff", "tray_is_bbl_bits": "100ff" if with_ht else "ff"}},
    }


# --- printer registry ---


def test_printer_registry_lookup_reach_and_paint_codes() -> None:
    h2d = bambu_printers.get_printer("h2d")
    assert bambu_printers.get_printer("O1D") is h2d
    assert bambu_printers.get_printer("Bambu Lab H2D") is h2d
    assert bambu_printers.printer_from_model("Bambu Lab H2D 0.4 nozzle") is h2d
    assert bambu_printers.printer_from_model("Bambu Lab H2D Pro 0.4 nozzle") is bambu_printers.get_printer("h2d_pro")
    assert bambu_printers.printer_from_model("Bambu Lab H2D Ultra 0.4 nozzle") is None  # different machine, not supported
    assert bambu_printers.printer_from_model("") is None
    assert bambu_printers.resolve_printer().key == "p2s"
    with pytest.raises(ValueError, match="Unsupported printer"):
        bambu_printers.get_printer("unknown_model")

    assert h2d.is_multi_nozzle and not bambu_printers.get_printer("p2s").is_multi_nozzle
    assert bambu_printers.reach(h2d, [LEFT]) == {"x_min": 0.0, "x_max": 325.0, "y_min": 0.0, "y_max": 320.0, "z_max": 320.0}
    assert bambu_printers.reach(h2d, [RIGHT])["x_min"] == 25.0 and bambu_printers.reach(h2d, [RIGHT])["z_max"] == 325.0
    both = bambu_printers.reach(h2d)
    assert (both["x_min"], both["x_max"], both["z_max"]) == (25.0, 325.0, 320.0)
    assert bambu_printers.reach(bambu_printers.get_printer("p2s"))["x_max"] == 256.0

    # The four original codes are unchanged; a second AMS continues the same series.
    assert [bambu_printers.SLOT_TO_PAINT_CODE[s] for s in range(1, 9)] == ["4", "8", "0C", "1C", "2C", "3C", "4C", "5C"]
    assert bambu_3mf_pack.parse_slot_remap("1:3,3:1") == {"4": "0C", "0C": "4"}
    assert bambu_3mf_pack.parse_slot_remap("1:5,5:1") == {"4": "2C", "2C": "4"}
    assert bambu_3mf_pack.parse_slot_remap("s1:s8,s8:s1") == {"4": "5C", "5C": "4"}
    assert bambu_3mf_pack.parse_slot_remap("4:8,8:4") == {"4": "8", "8": "4"}  # bare 8 stays a paint_color code


def test_parse_filament_nozzles_forms_and_errors() -> None:
    h2d = bambu_printers.get_printer("h2d")
    assert bambu_printers.parse_filament_nozzles("R,R,L,L", h2d) == {1: RIGHT, 2: RIGHT, 3: LEFT, 4: LEFT}
    assert bambu_printers.parse_filament_nozzles("1:right, 5:left", h2d) == {1: RIGHT, 5: LEFT}
    assert bambu_printers.parse_filament_nozzles({"2": "left", 6: 2}, h2d) == {2: LEFT, 6: RIGHT}
    assert bambu_printers.parse_filament_nozzles(["right", "left"], h2d) == {1: RIGHT, 2: LEFT}
    assert bambu_printers.parse_filament_nozzles(None, h2d) == {}
    with pytest.raises(ValueError, match="Unknown nozzle"):
        bambu_printers.parse_filament_nozzles("1:middle", h2d)
    assert bambu_printers.parse_filament_nozzles("9:left", h2d) == {9: LEFT}  # third AMS / AMS HT slots
    assert bambu_printers.parse_filament_nozzles("25:left,26:right", h2d) == {25: LEFT, 26: RIGHT}  # external slots
    with pytest.raises(ValueError, match="outside 1-26"):
        bambu_printers.parse_filament_nozzles("27:left", h2d)
    with pytest.raises(ValueError, match="Mixed filament nozzle syntax"):
        bambu_printers.parse_filament_nozzles("1:left,right", h2d)


# --- packing ---


def test_h2d_pack_defaults_template_and_preset_deltas(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path, [1])
    out = tmp_path / "h2d.3mf"
    res = bambu_3mf_pack.pack_from_manifest(manifest, out, printer="h2d", mode="hueforge")
    assert res["printer"] == "h2d"
    assert res["preset"] == "0.08mm Extra Fine @BBL H2D"
    assert res["filament_map_mode"] == "Auto For Flush"
    assert any("nozzle assignment left to Bambu Studio" in note for note in res["notes"])

    proj = _project(out)
    assert bambu_printers.PRESET_OVERRIDES_KEY not in proj
    assert proj["printer_model"] == "Bambu Lab H2D"
    assert proj["printer_settings_id"] == "Bambu Lab H2D 0.4 nozzle"
    assert proj["print_settings_id"] == proj["inherits"] == "0.08mm Extra Fine @BBL H2D"
    assert proj["layer_height"] == "0.08" and proj["initial_layer_print_height"] == "0.16"
    assert proj["sparse_infill_pattern"] == "alignedrectilinear"  # hueforge mode still wins over the preset
    assert proj["flush_multiplier"] == ["0.80", "0.80"]  # one per nozzle
    # The named preset's own speeds are applied, not the 0.20mm Standard ones the template starts from.
    template = json.loads(bambu_printers.template_path(bambu_printers.get_printer("h2d")).read_text(encoding="utf-8"))
    assert proj["outer_wall_speed"] == template[bambu_printers.PRESET_OVERRIDES_KEY]["0.08mm Extra Fine @BBL H2D"]["outer_wall_speed"]
    assert proj["outer_wall_speed"] != template["outer_wall_speed"]

    plate = _plate_meta(out)
    assert plate["filament_map_mode"] == "Auto For Flush"
    assert plate["filament_maps"] == "1 1 1 1 1 1 1 1"
    assert plate["filament_volume_maps"] == "0 0 0 0 0 0 0 0"

    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["printer"] == "h2d"
    # Default placement follows the H2D's preferred object position and clears the prime tower.
    assert (audit["objects"][0]["x_min"], audit["objects"][0]["x_max"]) == (85.0, 125.0)
    assert audit["prime_tower_bbox"]["x_min"] > 200.0


def test_h2d_pack_pins_nozzles_from_flag_manifest_and_live_ams(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path, [1, 5])

    flagged = tmp_path / "flag.3mf"
    res = bambu_3mf_pack.pack_from_manifest(manifest, flagged, printer="h2d", filament_nozzles="1:R,5:L")
    assert res["filament_map_mode"] == "Manual"
    assert res["filament_nozzles"] == {"1": "right", "5": "left"}
    assert _plate_meta(flagged)["filament_map_mode"] == "Manual"
    assert _plate_meta(flagged)["filament_maps"] == "2 2 2 2 1 2 2 2"  # unused slots follow the first used filament
    assert _project(flagged)["filament_map"] == ["2", "2", "2", "2", "1", "2", "2", "2"]
    assert _project(flagged)["filament_map_mode"] == "Manual"
    audit = bambu_3mf_pack.audit_3mf(flagged)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["nozzles_used"] == ["left", "right"] and audit["filaments_used"] == [1, 5]
    assert not any("lets Bambu Studio choose" in w for w in audit["warnings"])
    assert bambu_preflight.extract_filament_nozzles(flagged)[5] == LEFT

    in_manifest = _manifest(tmp_path, [1, 5], printer="h2d", filament_nozzles={"1": "left", "5": "left"})
    res = bambu_3mf_pack.pack_from_manifest(in_manifest, tmp_path / "manifest.3mf")
    assert res["printer"] == "h2d" and res["filament_nozzles"] == {"1": "left", "5": "left"}

    status = bambu_preflight.normalize_printer_status(_h2d_raw_status())
    live = tmp_path / "live.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 5]), live, printer="h2d", ams_status=status)
    assert res["filament_nozzles"] == {"1": "right", "5": "left"}
    assert any("live AMS status" in note for note in res["notes"])
    assert _plate_meta(live)["filament_maps"] == "2 2 2 2 1 1 1 1"
    assert _project(live)["extruder_ams_count"] == ["1#0|4#1", "1#0|4#1"]  # one 4-slot AMS per nozzle (left, right)


def test_flush_volumes_match_bambu_studio_reference_values() -> None:
    # Values from the flush table in Bambu Studio's own dual-nozzle sample project
    # (resources/calib/pressure_advance/auto_pa_line_dual.3mf): 130 mm3 left nozzle, 145 mm3 right nozzle.
    reference = {
        ("#0080C0", "#FFFF00"): (673, 688),
        ("#FFFF00", "#0080C0"): (345, 360),
        ("#400040", "#FFFF00"): (777, 792),
        ("#FF0000", "#00FFFF"): (624, 639),
        ("#00FFFF", "#800080"): (306, 321),
        ("#0000FF", "#7C4B00"): (533, 548),
    }
    for (src, dst), (left, right) in reference.items():
        assert bambu_3mf_pack.estimate_flush_volume(src, dst, 130.0) == left, (src, dst)
        assert bambu_3mf_pack.estimate_flush_volume(src, dst, 145.0) == right, (src, dst)
    # Dark -> light needs far more purge than light -> dark, and nothing exceeds Bambu Studio's auto cap.
    assert bambu_3mf_pack.estimate_flush_volume("#000000", "#FFFFFF", 130.0) > 2 * bambu_3mf_pack.estimate_flush_volume("#FFFFFF", "#000000", 130.0)
    assert bambu_3mf_pack.estimate_flush_volume("#000000", "#FFFFFF", 500.0) == bambu_3mf_pack.MAX_AUTO_FLUSH_MM3

    colors = ["#FFFFFF", "#101010", "#FFFFFF"]
    matrix = bambu_3mf_pack.build_flush_matrix(colors, [130.0, 145.0])
    assert len(matrix) == 2 * 3 * 3
    assert [matrix[i * 3 + i] for i in range(3)] == ["0", "0", "0"]  # no purge onto the same filament
    assert matrix[2] != "0"  # two different spools of the same color still get a minimum purge
    assert int(matrix[9 + 1]) - int(matrix[1]) == 15  # right-nozzle block is offset by its larger melt zone

    # The bundled template's table is exactly what the packer computes for the template's own colors.
    h2d = bambu_printers.get_printer("h2d")
    template = json.loads(bambu_printers.template_path(h2d).read_text(encoding="utf-8"))
    assert bambu_3mf_pack.project_nozzle_volumes(template, h2d) == [130.0, 145.0]
    assert template["flush_volumes_matrix"] == bambu_3mf_pack.build_flush_matrix(template["filament_colour"], [130.0, 145.0])


def test_h2d_pack_uses_live_ams_colors_and_matching_flush_volumes(tmp_path: Path) -> None:
    raw = _h2d_raw_status()
    raw["ams"]["ams"]["ams"][0]["tray"][0]["tray_color"] = "112233FF"
    raw["ams"]["ams"]["ams"][1]["tray"][3] = {"id": "3", "state": 0}  # B4 empty
    raw["ams"]["ams"]["tray_exist_bits"] = "7f"
    status = bambu_preflight.normalize_printer_status(raw)

    out = tmp_path / "live.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 5]), out, printer="h2d", ams_status=status)
    assert res["filament_colors_synced"] == [1, 2, 3, 4, 5, 6, 7]
    proj = _project(out)
    template = json.loads(bambu_printers.template_path(bambu_printers.get_printer("h2d")).read_text(encoding="utf-8"))
    assert proj["filament_colour"][:7] == ["#112233", "#FFFFFF", "#FFFFFF", "#FFFFFF", "#101010", "#101010", "#101010"]
    assert proj["filament_colour"][7] == template["filament_colour"][7]  # empty slot keeps the template color
    assert proj["flush_volumes_matrix"] == bambu_3mf_pack.build_flush_matrix(proj["filament_colour"], [130.0, 145.0])
    assert proj["flush_volumes_matrix"] != template["flush_volumes_matrix"]

    # Without live status, or when the manifest sets colors itself, the packer leaves colors alone.
    plain = tmp_path / "plain.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), plain, printer="h2d", filament_nozzles="1:R")
    assert res["filament_colors_synced"] == [] and _project(plain)["filament_colour"] == template["filament_colour"]
    custom = ["#ABCDEF"] * 8
    manifest = _manifest(tmp_path, [1], project_overrides={"filament_colour": custom})
    res = bambu_3mf_pack.pack_from_manifest(manifest, tmp_path / "custom.3mf", printer="h2d", ams_status=status)
    assert res["filament_colors_synced"] == [] and _project(tmp_path / "custom.3mf")["filament_colour"] == custom


def test_h2d_pack_rejects_unknown_nozzles_and_mismatched_inputs(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path, [1, 5])
    with pytest.raises(ValueError, match=r"No nozzle known for filament slot\(s\) \[5\]"):
        bambu_3mf_pack.pack_from_manifest(manifest, tmp_path / "a.3mf", printer="h2d", filament_nozzles="1:R")

    # A single AMS on the right nozzle cannot supply filament 5.
    one_ams = _h2d_raw_status()
    one_ams["ams"]["ams"]["ams"] = one_ams["ams"]["ams"]["ams"][:1]
    with pytest.raises(ValueError, match="No nozzle known"):
        bambu_3mf_pack.pack_from_manifest(
            manifest, tmp_path / "b.3mf", printer="h2d", ams_status=bambu_preflight.normalize_printer_status(one_ams)
        )

    h2d_status = bambu_preflight.normalize_printer_status(_h2d_raw_status())
    with pytest.raises(ValueError, match="AMS status comes from a Bambu Lab H2D"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "c.3mf", printer="p2s", ams_status=h2d_status)
    with pytest.raises(ValueError, match="only applies to multi-nozzle printers"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "d.3mf", filament_nozzles="1:R")
    with pytest.raises(
        ValueError,
        match=r"Filament slot 22 is past what Bambu Lab P2S can feed: 4 AMS 2 Pro x 4 \+ 4 AMS HT \+ 1 external = 21",
    ):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 22]), tmp_path / "e.3mf")
    with pytest.raises(ValueError, match="Template is a Bambu Lab P2S project"):
        bambu_3mf_pack.pack_from_manifest(
            _manifest(tmp_path, [1]),
            tmp_path / "f.3mf",
            printer="h2d",
            template_json=REPO_ROOT / "data" / "bambu_p2s_project_settings_template.json",
        )


def test_manifest_preset_from_another_printer_is_translated(tmp_path: Path) -> None:
    h2d, p2s = bambu_printers.get_printer("h2d"), bambu_printers.get_printer("p2s")
    assert bambu_printers.translate_preset("0.08mm High Quality @BBL P2S", h2d) == "0.08mm Extra Fine @BBL H2D"
    assert bambu_printers.translate_preset("0.20mm Standard @BBL P2S", h2d) == "0.20mm Standard @BBL H2D"
    assert bambu_printers.translate_preset("0.16mm High Quality @BBL P2S", h2d) == "0.16mm Standard @BBL H2D"
    assert bambu_printers.translate_preset("0.28mm Extra Draft @BBL P2S", h2d) is None  # no 0.28mm preset on the H2D
    assert bambu_printers.translate_preset("0.12mm Fine @BBL H2D", p2s) == "0.12mm High Quality @BBL P2S"
    assert bambu_printers.translate_preset("0.20mm Custom", h2d) is None

    manifest = _manifest(tmp_path, [1], preset="0.20mm Standard @BBL P2S")
    res = bambu_3mf_pack.pack_from_manifest(manifest, tmp_path / "t.3mf", printer="h2d")
    assert res["preset"] == "0.20mm Standard @BBL H2D"
    assert any("is not a Bambu Lab H2D preset" in note for note in res["notes"])
    with pytest.raises(ValueError, match="Unsupported preset"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1], preset="0.28mm Extra Draft @BBL P2S"), tmp_path / "u.3mf", printer="h2d")


def test_p2s_pack_output_is_unchanged_by_printer_support(tmp_path: Path) -> None:
    out = tmp_path / "p2s.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), out)
    assert res["printer"] == "p2s" and res["preset"] == "0.24mm Standard @BBL P2S"
    assert res["filament_map_mode"] is None and res["filament_nozzles"] == {}
    plate = _plate_meta(out)
    assert (plate["filament_map_mode"], plate["filament_maps"], plate["filament_volume_maps"]) == ("Auto For Flush", "1 1 1 1", "0 0 0 0")

    proj = _project(out)
    template = json.loads((REPO_ROOT / "data" / "bambu_p2s_project_settings_template.json").read_text(encoding="utf-8"))
    changed = {k for k in template if proj.get(k) != template[k]}
    assert changed <= {"print_settings_id", "inherits", "layer_height", "initial_layer_print_height", "flush_multiplier", "enable_prime_tower", "timelapse_type"}
    assert set(proj) == set(template)
    assert proj["flush_multiplier"] == "0.80"

    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED" and audit["printer"] == "p2s"
    assert (audit["objects"][0]["x_min"], audit["objects"][0]["x_max"]) == (108.0, 148.0)  # still centered at 128


def test_panda_printer_env_selects_default_printer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(bambu_printers.PRINTER_ENV_VAR, "h2d")
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "env.3mf")
    assert res["printer"] == "h2d"
    # An explicit flag still wins over the environment.
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "flag.3mf", printer="p2s")
    assert res["printer"] == "p2s"


# --- audit ---


def test_h2d_audit_enforces_per_nozzle_reach(tmp_path: Path) -> None:
    def audit(center: tuple, nozzles: Optional[str], size: tuple = (40.0, 30.0, 4.0)) -> Dict[str, Any]:
        out = tmp_path / "plate.3mf"
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1], size=size, center=center), out, printer="h2d", filament_nozzles=nozzles)
        return bambu_3mf_pack.audit_3mf(out)

    # X 0-40: only the left nozzle reaches the first 25mm.
    assert audit((20.0, 100.0), "1:L")["verdict"] == "PROCEED"
    right = audit((20.0, 100.0), "1:R")
    assert right["verdict"] == "BLOCKED"
    assert any("outside the area the right nozzle(s) can reach (X 25-350mm)" in e for e in right["errors"])
    assert any("move it at least 25.0mm in +X" in e for e in right["errors"])
    # X 310-350: only the right nozzle reaches the last 25mm.
    assert audit((330.0, 100.0), "1:R")["verdict"] == "PROCEED"
    assert any("move it at least 25.0mm in -X" in e for e in audit((330.0, 100.0), "1:L")["errors"])
    assert any("wider than that reach" in e for e in audit((175.0, 100.0), "1:L", size=(340.0, 30.0, 4.0))["errors"])
    # Unpinned plates are not blocked, but the single-nozzle constraint is called out.
    auto = audit((20.0, 100.0), None)
    assert auto["verdict"] == "PROCEED"
    assert any("only one nozzle can print it" in w for w in auto["warnings"])
    # Past the plate itself is always an error, with the H2D plate size in the message.
    off = audit((345.0, 100.0), "1:R")
    assert any("exceeds 350x320 bed bounds" in e for e in off["errors"])
    assert audit((105.0, 310.0), "1:R")["verdict"] == "BLOCKED"  # Y 295-325 passes the 320mm plate depth

    # The left nozzle prints 5mm less height than the right one.
    tall = (20.0, 20.0, 322.0)
    assert audit((60.0, 60.0), "1:R", size=tall)["verdict"] == "PROCEED"
    left_tall = audit((60.0, 60.0), "1:L", size=tall)
    assert any("left nozzle(s) print up to 320mm" in e for e in left_tall["errors"])
    assert any("prints up to 325mm" in e for e in audit((60.0, 60.0), "1:R", size=(20.0, 20.0, 330.0))["errors"])


def test_h2d_audit_two_nozzle_plate_needs_shared_reach(tmp_path: Path) -> None:
    out = tmp_path / "two.3mf"
    manifest = _manifest(tmp_path, [1, 5], center=(20.0, 60.0))
    bambu_3mf_pack.pack_from_manifest(manifest, out, printer="h2d", filament_nozzles="1:L,5:R")
    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "BLOCKED"
    assert sum("left+right nozzle(s) can reach (X 25-325mm)" in e for e in audit["errors"]) == 2


@pytest.mark.parametrize("printer", ["h2d", "h2d_pro", "h2c"])
@pytest.mark.parametrize("setting", ["support_filament", "support_interface_filament"])
def test_support_only_nozzle_limits_reach(tmp_path: Path, printer: str, setting: str) -> None:
    out = tmp_path / "supports.3mf"
    manifest = _manifest(tmp_path, [1], center=(30, 100), project_overrides={"enable_support": "1", setting: "5"})
    packed = bambu_3mf_pack.pack_from_manifest(manifest, out, printer=printer, filament_nozzles="1:L,5:R")
    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "BLOCKED"
    assert any("left+right nozzle(s) can reach" in error for error in audit["errors"])
    assert packed["filaments_used"] == audit["filaments_used"] == [1, 5]
    with pytest.raises(ValueError, match="No nozzle known"):
        bambu_3mf_pack.pack_from_manifest(manifest, out, printer=printer, filament_nozzles="1:L")


def test_disabled_or_automatic_supports_need_no_extra_slot(tmp_path: Path) -> None:
    out = tmp_path / "left.3mf"
    for enabled, slot in [("0", "5"), ("1", "0")]:
        settings = {"enable_support": enabled, "support_filament": slot}
        manifest = _manifest(tmp_path, [1], center=(30, 100), project_overrides=settings)
        bambu_3mf_pack.pack_from_manifest(manifest, out, printer="h2d", filament_nozzles="1:L")
        assert bambu_3mf_pack.audit_3mf(out)["verdict"] == "PROCEED"


def test_object_support_override_counts_toward_estimated_tower(tmp_path: Path) -> None:
    out = tmp_path / "interface.3mf"
    settings = {"support_interface_filament": "5", "wipe_tower_x": ["302"], "prime_tower_width": "15"}
    manifest = _manifest(tmp_path, [1], project_overrides=settings)
    spec = json.loads(manifest.read_text())
    spec["objects"][0]["metadata"] = {"enable_support": "1"}
    manifest.write_text(json.dumps(spec))
    bambu_3mf_pack.pack_from_manifest(manifest, out, printer="h2d", filament_nozzles="1:L,5:R")
    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED"
    assert audit["prime_tower_bbox"]["x_max"] <= 325 < audit["prime_tower_estimate"]["bbox"]["x_max"]
    assert any("Prime tower estimate" in w and "reach" in w for w in audit["warnings"])


@pytest.mark.parametrize("printer", ["h2d", "h2d_pro", "h2c"])
def test_tower_brim_must_fit_active_nozzle_reach(tmp_path: Path, printer: str) -> None:
    out = tmp_path / "tower.3mf"

    def audit(x: float, mapping: Optional[str]) -> Dict[str, Any]:
        settings = {"wipe_tower_x": [str(x)], "prime_tower_width": "60", "prime_tower_brim_width": "3"}
        manifest = _manifest(tmp_path, [1, 5], project_overrides=settings)
        bambu_3mf_pack.pack_from_manifest(manifest, out, printer=printer, filament_nozzles=mapping)
        return bambu_3mf_pack.audit_3mf(out)

    assert audit(10, "1:L,5:L")["verdict"] == "PROCEED"
    auto = audit(10, None)
    assert auto["verdict"] == "PROCEED"
    assert any("Prime tower" in w and "reach" in w for w in auto["warnings"])
    for x in (28, 262):
        assert audit(x, "1:L,5:R")["verdict"] == "PROCEED"
    for x in (27.99, 262.01):
        blocked = audit(x, "1:L,5:R")
        assert blocked["verdict"] == "BLOCKED"
        assert any("Prime tower" in e and "reach" in e for e in blocked["errors"])


def test_layout_moves_support_tower_and_part_into_shared_reach(tmp_path: Path) -> None:
    src, dst = tmp_path / "src.3mf", tmp_path / "dst.3mf"
    settings = {"enable_support": "1", "support_filament": "5", "wipe_tower_x": ["10"]}
    manifest = _manifest(tmp_path, [1], center=(30, 100), project_overrides=settings)
    bambu_3mf_pack.pack_from_manifest(manifest, src, printer="h2d", filament_nozzles="1:L,5:R")
    bambu_3mf_pack.auto_layout_3mf(src, dst)
    audit = bambu_3mf_pack.audit_3mf(dst)
    assert audit["verdict"] == "PROCEED"
    assert audit["prime_tower_bbox"]["x_min"] >= 25
    assert audit["objects"][0]["x_min"] >= 25


def test_audit_printer_override_and_unknown_printer(tmp_path: Path) -> None:
    out = tmp_path / "h2d.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), out, printer="h2d")
    wrong = bambu_3mf_pack.audit_3mf(out, printer="p2s")
    assert wrong["verdict"] == "BLOCKED"
    assert any("packed for Bambu Lab H2D" in e for e in wrong["errors"])
    assert any("not an official installed P2S preset" in e for e in wrong["errors"])
    assert bambu_3mf_pack.audit_3mf(out, printer="h2d")["verdict"] == "PROCEED"

    # A project for a printer without a profile is refused instead of being checked against P2S limits.
    foreign = tmp_path / "foreign.3mf"
    with zipfile.ZipFile(out, "r") as src, zipfile.ZipFile(foreign, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "Metadata/project_settings.config":
                proj = json.loads(data)
                proj["printer_model"] = "Bambu Lab H2D Ultra"
                proj["printer_settings_id"] = "Bambu Lab H2D Ultra 0.4 nozzle"
                data = json.dumps(proj).encode("utf-8")
            dst.writestr(item, data)
    res = bambu_3mf_pack.audit_3mf(foreign)
    assert res["verdict"] == "BLOCKED"
    assert any("is not a supported printer" in e for e in res["errors"])


def test_h2d_audit_blocks_invalid_manual_filament_map(tmp_path: Path) -> None:
    out = tmp_path / "ok.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), out, printer="h2d", filament_nozzles="1:R")
    broken = tmp_path / "broken.3mf"
    with zipfile.ZipFile(out, "r") as src, zipfile.ZipFile(broken, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "Metadata/model_settings.config":
                data = data.replace(b'value="2 2 2 2 2 2 2 2"', b'value="3 2 2 2 2 2 2 2"')
            dst.writestr(item, data)
    res = bambu_3mf_pack.audit_3mf(broken)
    assert res["verdict"] == "BLOCKED"
    assert any("Filament 1 has no valid nozzle" in e for e in res["errors"])


# --- preflight ---


def test_preflight_numbers_slots_across_ams_units_and_reports_nozzles() -> None:
    norm = bambu_preflight.normalize_printer_status(_h2d_raw_status(with_ht=True))
    assert norm["printer"]["profile"] == "h2d"
    assert [s["slot"] for s in norm["ams_slots"]] == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert [s["label"] for s in norm["ams_slots"]] == ["A1", "A2", "A3", "A4", "B1", "B2", "B3", "B4", "HT-A"]
    assert {s["nozzle"] for s in norm["ams_slots"][:4]} == {"right"}
    assert {s["extruder"] for s in norm["ams_slots"][:4]} == {RIGHT}
    assert {s["nozzle"] for s in norm["ams_slots"][4:]} == {"left"}
    assert all(s["present"] and s["rfid_verified"] for s in norm["ams_slots"])  # bits 0-7 plus HT bit 16
    assert norm["ams_slots"][8]["remain_grams"] == 400.0

    units = norm["ams_units"]
    assert [(u["label"], u["type"], u["slot_count"], u["nozzle"]) for u in units] == [
        ("A", "ams_2_pro", 4, "right"),
        ("B", "ams_2_pro", 4, "left"),
        ("HT-A", "ams_ht", 1, "left"),
    ]
    assert units[1]["slots"] == [5, 6, 7, 8]

    # A spool seated in unit B without RFID is caught from that unit's own bits, not unit A's.
    raw = _h2d_raw_status()
    raw["ams"]["ams"]["tray_is_bbl_bits"] = "df"  # bit 5 (B2) clear
    raw["ams"]["ams"]["ams"][1]["tray"][1] = {"id": "1", "state": 9}
    norm = bambu_preflight.normalize_printer_status(raw)
    b2 = norm["ams_slots"][5]
    assert (b2["label"], b2["present"], b2["rfid_verified"], b2["needs_manual_assignment"]) == ("B2", True, False, True)
    assert norm["ams_slots"][1]["needs_manual_assignment"] is False

    assert bambu_printers.filament_nozzles_from_status(norm, bambu_printers.get_printer("h2d")) == {
        1: RIGHT, 2: RIGHT, 3: RIGHT, 4: RIGHT, 5: LEFT, 6: LEFT, 7: LEFT, 8: LEFT,
    }


def test_preflight_printer_detection_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    # A printer reached by IP reports no model: nozzles stay unknown until the printer is named.
    anonymous = bambu_preflight.normalize_printer_status(_h2d_raw_status(model=""))
    assert anonymous["printer"]["profile"] is None
    assert {s["nozzle"] for s in anonymous["ams_slots"]} == {None}
    assert [s["slot"] for s in anonymous["ams_slots"]] == list(range(1, 9))  # numbering never depends on the profile

    named = bambu_preflight.normalize_printer_status(_h2d_raw_status(model=""), printer="h2d")
    assert named["ams_slots"][4]["nozzle"] == "left"
    monkeypatch.setenv(bambu_printers.PRINTER_ENV_VAR, "h2d")
    assert bambu_preflight.normalize_printer_status(_h2d_raw_status(model=""))["printer"]["profile"] == "h2d"

    # An AMS that is not bound to a nozzle (info extruder bits 0xE) reports no nozzle.
    raw = _h2d_raw_status()
    raw["ams"]["ams"]["ams"][1]["info"] = "2e03"
    unbound = bambu_preflight.normalize_printer_status(raw)
    assert unbound["ams_slots"][4]["nozzle"] is None and unbound["ams_units"][1]["extruder"] is None

    # Single-nozzle printers always feed their one nozzle.
    p2s = bambu_preflight.normalize_printer_status({"printer": {"model": "N7"}, "ams": {"ams": {"ams": [{"id": "0", "tray": [_tray(0)]}]}}})
    assert (p2s["printer"]["profile"], p2s["ams_slots"][0]["nozzle"], p2s["ams_slots"][0]["extruder"]) == ("p2s", "main", 1)


def _sliced_archive(path: Path, filament_maps: str, grams: Dict[int, float], model_id: str = "O1D") -> Path:
    filaments = "".join(f'    <filament id="{slot}" type="PLA" used_g="{g}"/>\n' for slot, g in grams.items())
    slice_info = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <plate>\n'
        '    <metadata key="index" value="1"/>\n'
        f'    <metadata key="printer_model_id" value="{model_id}"/>\n'
        f'    <metadata key="filament_maps" value="{filament_maps}"/>\n'
        f"{filaments}  </plate>\n</config>\n"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Metadata/slice_info.config", slice_info)
    return path


def test_runway_blocks_filament_sliced_for_the_wrong_nozzle(tmp_path: Path) -> None:
    status = bambu_preflight.normalize_printer_status(_h2d_raw_status())
    good = _sliced_archive(tmp_path / "good.gcode.3mf", "2 2 2 2 1 1 1 1", {1: 20.0, 5: 12.0})
    nozzles = bambu_preflight.extract_filament_nozzles(good)
    assert nozzles == {1: 2, 2: 2, 3: 2, 4: 2, 5: 1, 6: 1, 7: 1, 8: 1}
    required = bambu_preflight.extract_required_grams(good)
    assert bambu_preflight.evaluate_runway(required, status, filament_nozzles=nozzles)["verdict"] == "PROCEED"

    # Bambu Studio put filament 5 on the right nozzle, but slot B1 is plumbed to the left one.
    bad = _sliced_archive(tmp_path / "bad.gcode.3mf", "2 2 2 2 2 1 1 1", {1: 20.0, 5: 12.0})
    report = bambu_preflight.evaluate_runway(required, status, filament_nozzles=bambu_preflight.extract_filament_nozzles(bad))
    assert report["verdict"] == "BLOCKED"
    assert any("Filament 5 was sliced for nozzle 2 but slot B1 feeds the left nozzle" in b for b in report["blockers"])

    # Slot labels follow the AMS unit; a filament with no matching slot is named the same way.
    short = bambu_preflight.evaluate_runway({6: 5000.0, 12: 1.0}, status)
    assert any("Slot B2 short by" in b for b in short["blockers"])
    assert any("Slot C4 required" in b for b in short["blockers"])

    # Single-nozzle and unrecognized archives never produce a nozzle map.
    assert bambu_preflight.extract_filament_nozzles(_sliced_archive(tmp_path / "p2s.gcode.3mf", "1 1 1 1", {1: 5.0}, model_id="N7")) == {}
    assert bambu_preflight.extract_filament_nozzles(tmp_path / "missing.gcode.3mf") == {}
    assert bambu_preflight.extract_filament_nozzles(tmp_path / "result.json") == {}


def test_slice_gate_runway_uses_nozzles_from_the_packed_plate(tmp_path: Path) -> None:
    plate = tmp_path / "plate.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), plate, printer="h2d", filament_nozzles="1:L")
    out_dir = tmp_path / "slice"
    out_dir.mkdir()
    # Mocked slice: only the result.json and a preview-bearing export exist, as in the other slice gate tests.
    export = out_dir / "plate.gcode.3mf"
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    with zipfile.ZipFile(export, "w") as zf:
        zf.writestr("Metadata/plate_1.png", png)
    result = out_dir / "result.json"
    result.write_text(
        json.dumps({"return_code": 0, "error_string": "Success.", "warning_message": "", "sliced_plates": [{"filaments": [{"id": 1, "total_used_g": 9.0}]}]}),
        encoding="utf-8",
    )
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps(_h2d_raw_status(model="")), encoding="utf-8")

    report = bambu_slice_gate.run_slice_gate(
        input_path=plate,
        output_dir=out_dir,
        export_name="plate.gcode.3mf",
        skip_cad_receipt=True,
        status_file=str(status_file),
        mock_result_json=result,
    )
    # Filament 1 was pinned to the left nozzle but AMS unit A (slots 1-4) feeds the right one.
    assert report["verdict"] == "BLOCKED"
    assert any("Filament 1 was sliced for nozzle 1 but slot A1 feeds the right nozzle" in b for b in report["blockers"])


# --- CAD preview ---


def test_cad_preview_build_volume_follows_the_printer(tmp_path: Path) -> None:
    def inspect(size: tuple, **kwargs: Any) -> Dict[str, Any]:
        stl = _box_stl(tmp_path / "block.stl", *size)
        return bambu_cad_preview.inspect_cad(stl, render_png=False, receipt_path=tmp_path / "r.json", profile="simple-block", **kwargs)

    def rules(result: Dict[str, Any]) -> List[tuple]:
        return [(f["rule"], f["severity"]) for f in result["findings"] if f["rule"] == "build_volume"]

    # 300mm wide: too big for a P2S, fine for an H2D.
    assert rules(inspect((300.0, 60.0, 10.0))) == [("build_volume", "fail")]
    h2d = inspect((300.0, 60.0, 10.0), printer="h2d")
    assert rules(h2d) == [] and h2d["printer"] == "h2d"
    assert h2d["bed_mm"] == [325.0, 320.0, 325.0] and h2d["all_nozzle_reach_mm"] == [300.0, 320.0, 320.0]
    # 310mm long fits both nozzles when turned along the 320mm plate depth.
    assert rules(inspect((310.0, 60.0, 10.0), printer="h2d")) == []
    # 310 x 310mm: one H2D nozzle can print it, both cannot.
    single = inspect((310.0, 310.0, 10.0), printer="h2d")
    assert rules(single) == [("build_volume", "warn")]
    assert any("only print from one nozzle" in f["message"] for f in single["findings"])
    # 330mm wide (and too deep to rotate onto the plate): no single nozzle spans it.
    assert rules(inspect((330.0, 321.0, 10.0), printer="h2d")) == [("build_volume", "fail")]
    # 322mm tall: only the right nozzle reaches it.
    assert rules(inspect((30.0, 30.0, 322.0), printer="h2d")) == [("build_volume", "warn")]
    # An explicit --bed still overrides the printer entirely.
    assert rules(inspect((300.0, 60.0, 10.0), printer="h2d", bed_mm=(200.0, 200.0, 200.0))) == [("build_volume", "fail")]

    # A packed .3mf carries its printer, so no flag is needed.
    plate = tmp_path / "h2d.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1], size=(300.0, 60.0, 10.0), center=(175.0, 100.0)), plate, printer="h2d")
    packed = bambu_cad_preview.inspect_cad(plate, render_png=False, receipt_path=tmp_path / "p.json", profile="simple-block")
    assert packed["printer"] == "h2d" and rules(packed) == []


def test_cad_preview_and_packer_accept_second_ams_paint_slots(tmp_path: Path) -> None:
    plate = tmp_path / "p.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [6]), plate, printer="h2d", filament_nozzles="6:L")
    receipt = bambu_cad_preview.inspect_cad(plate, render_png=False, receipt_path=tmp_path / "r.json", profile="simple-block")
    assert receipt["verdict"] == "PASS", receipt["findings"]
    assert bambu_cad_preview.PAINT_CODE_TO_SLOT["3C"] == 6 and 8 in bambu_cad_preview.DEFAULT_SLOT_RGB


# --- command line ---


def _run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS_DIR / script), *args], capture_output=True, text=True, check=False)


def test_cli_printer_flags_end_to_end(tmp_path: Path) -> None:
    listing = _run("bambu_printers.py", "--printer", "h2d")
    assert listing.returncode == 0, listing.stderr
    described = json.loads(listing.stdout)["printers"][0]
    assert described["bed_mm"] == [350.0, 320.0, 325.0]
    assert described["all_nozzle_reach_mm"]["x_min"] == 25.0
    assert _run("bambu_printers.py", "--printer", "x1c").returncode == 0
    assert _run("bambu_printers.py", "--printer", "unknown_model").returncode == 2

    raw_status = tmp_path / "raw_status.json"
    raw_status.write_text(json.dumps(_h2d_raw_status()), encoding="utf-8")
    status = _run("bambu_preflight.py", "status", "--status-file", str(raw_status))
    assert status.returncode == 0, status.stdout
    assert json.loads(status.stdout)["ams_slots"][7]["label"] == "B4"

    manifest = _manifest(tmp_path, [2, 7])
    plate = tmp_path / "cli.3mf"
    packed = _run("bambu_3mf_pack.py", "pack", "--manifest", str(manifest), "--output", str(plate), "--printer", "h2d", "--ams-status", str(raw_status))
    assert packed.returncode == 0, packed.stdout
    assert json.loads(packed.stdout)["filament_nozzles"] == {"2": "right", "7": "left"}

    audited = _run("bambu_3mf_pack.py", "audit", "--input", str(plate))
    assert audited.returncode == 0, audited.stdout
    assert json.loads(audited.stdout)["printer"] == "h2d"
    assert _run("bambu_3mf_pack.py", "audit", "--input", str(plate), "--printer", "p2s").returncode == 2

    inspected = _run("bambu_cad_preview.py", "inspect", "--input", str(plate), "--no-render", "--profile", "simple-block", "--receipt", str(tmp_path / "rc.json"))
    assert json.loads(inspected.stdout)["printer"] == "h2d"


def test_pack_model_less_status_uses_plate_printer(tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    status.write_text(json.dumps(_h2d_raw_status(model="")))
    plate = tmp_path / "plate.3mf"
    manifest = _manifest(tmp_path, [1, 5])
    assert bambu_3mf_pack.main(["pack", "--manifest", str(manifest), "--output", str(plate),
                                "--printer", "h2d", "--ams-status", str(status)]) == 0
    assert _plate_meta(plate)["filament_maps"] == "2 2 2 2 1 1 1 1"
    with pytest.raises(ValueError, match="No nozzle known"):
        bambu_3mf_pack.pack_from_manifest(manifest, plate, printer="h2d", ams_status={"ams_slots": []})


def test_runway_blocks_unknown_live_nozzle() -> None:
    status = bambu_preflight.normalize_printer_status(_h2d_raw_status(model=""))
    report = bambu_preflight.evaluate_runway({1: 1.0}, status, filament_nozzles={1: RIGHT})
    assert report["verdict"] == "BLOCKED"
    assert "no known nozzle" in report["blockers"][0]


def test_rgb_only_flush_has_no_dataset_surcharge() -> None:
    # Across both dataset thresholds, these grays use the 60 mm3 RGB floor plus 130 mm3 melt zone.
    for source in ("#B3B3B3", "#B4B4B4", "#B5B5B5"):
        for target in ("#000000", "#202020", "#4A4A4A", "#4B4B4B", "#4C4C4C"):
            assert bambu_3mf_pack.estimate_flush_volume(source, target, 130.0) == 190


def test_h2d_runway_requires_complete_nozzle_map(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    result = tmp_path / "result.json"
    result.write_text(json.dumps({"sliced_plates": [{"filaments": [{"id": 1, "total_used_g": 1}]}]}))
    status = tmp_path / "status.json"
    status.write_text(json.dumps(_h2d_raw_status(model="")))
    assert bambu_preflight.main(["runway", "--sliced", str(result), "--printer", "h2d",
                                 "--status-file", str(status)]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["verdict"] == "BLOCKED"
    assert "filament slots [1]" in report["blockers"][0]
    live = bambu_preflight.normalize_printer_status(_h2d_raw_status())
    partial = bambu_preflight.evaluate_runway({1: 1, 5: 1}, live, filament_nozzles={1: RIGHT})
    assert partial["verdict"] == "BLOCKED"
    assert "filament slots [5]" in partial["blockers"][0]
