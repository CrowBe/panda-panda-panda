"""Printer profile tests: Bambu Lab H2C (H2D chassis with the Vortek hotend changer on the right nozzle)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
for extra in (REPO_ROOT / "scripts", Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import bambu_3mf_pack  # noqa: E402
import bambu_cad_preview  # noqa: E402
import bambu_preflight  # noqa: E402
import bambu_printers  # noqa: E402
from test_h2d_printer import _h2d_raw_status, _manifest, _plate_meta, _project  # noqa: E402

LEFT, RIGHT = 1, 2  # Bambu Studio extruder ids, same layout as the H2D


@pytest.fixture(autouse=True)
def _no_printer_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(bambu_printers.PRINTER_ENV_VAR, raising=False)


def _h2c_raw_status(types: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    """Unit A feeds the right (Vortek) nozzle, unit B the left. `types` overrides tray_type per global slot."""
    raw = _h2d_raw_status(model="O1C2")
    for slot, kind in (types or {}).items():
        unit, tray = divmod(slot - 1, 4)
        raw["ams"]["ams"]["ams"][unit]["tray"][tray]["tray_type"] = kind
    return raw


def _template() -> Dict[str, Any]:
    return json.loads(bambu_printers.template_path(bambu_printers.get_printer("h2c")).read_text(encoding="utf-8"))


# --- registry ---


def test_h2c_registry_lookup_reach_and_hotend_rack() -> None:
    h2c = bambu_printers.get_printer("h2c")
    assert bambu_printers.get_printer("O1C2") is h2c
    assert bambu_printers.get_printer("Bambu Lab H2C") is h2c
    assert bambu_printers.printer_from_model("Bambu Lab H2C 0.4 nozzle") is h2c
    assert bambu_printers.printer_from_model("O1D") is bambu_printers.get_printer("h2d")  # H2D detection unchanged
    assert h2c.is_multi_nozzle and h2c.bed_mm == (330.0, 320.0, 325.0)

    # The Vortek rack takes 20 mm off the right edge of the H2D plate; the left nozzle is unchanged.
    assert bambu_printers.reach(h2c, [LEFT]) == {"x_min": 0.0, "x_max": 325.0, "y_min": 0.0, "y_max": 320.0, "z_max": 320.0}
    assert bambu_printers.reach(h2c, [RIGHT]) == {"x_min": 25.0, "x_max": 330.0, "y_min": 0.0, "y_max": 320.0, "z_max": 325.0}
    both = bambu_printers.reach(h2c)
    assert (both["x_min"], both["x_max"], both["z_max"]) == (25.0, 325.0, 320.0)  # 300 mm shared width

    left, right = bambu_printers.nozzle_for(h2c, "L"), bambu_printers.nozzle_for(h2c, "right")
    assert (left.hotend_slots, right.hotend_slots) == (1, 6)
    assert (left.device_id, right.device_id) == (1, 0)
    assert bambu_printers.unprintable_on(left, "TPU") and bambu_printers.unprintable_on(left, "tpu-ams")
    assert not bambu_printers.unprintable_on(right, "TPU")
    assert bambu_printers.unprintable_on(right, "PPA-CF") and not bambu_printers.unprintable_on(left, "PPA-CF")
    assert not bambu_printers.unprintable_on(left, "PLA") and not bambu_printers.unprintable_on(left, "")

    described = bambu_printers.describe(h2c)
    assert [n["hotend_slots"] for n in described["nozzles"]] == [1, 6]
    assert described["presets"] == sorted(bambu_printers.PRINTERS["h2c"].presets)


def test_h2c_preset_translation_between_printers() -> None:
    h2c = bambu_printers.get_printer("h2c")
    assert bambu_printers.translate_preset("0.08mm High Quality @BBL P2S", h2c) == "0.08mm High Quality @BBL H2C"
    assert bambu_printers.translate_preset("0.08mm Extra Fine @BBL H2D", h2c) == "0.08mm High Quality @BBL H2C"
    assert bambu_printers.translate_preset("0.20mm Balanced Strength @BBL H2D", h2c) == "0.20mm Standard @BBL H2C"
    assert bambu_printers.translate_preset("0.28mm Extra Draft @BBL P2S", h2c) is None
    assert bambu_printers.translate_preset("0.16mm High Quality @BBL H2C", bambu_printers.get_printer("p2s")) == (
        "0.16mm High Quality @BBL P2S"
    )


# --- template ---


def test_h2c_template_matches_the_official_presets() -> None:
    tpl = _template()
    h2d = json.loads((REPO_ROOT / "data" / "bambu_h2d_project_settings_template.json").read_text(encoding="utf-8"))
    assert set(tpl) == set(h2d)  # same key set Bambu Studio writes for the H2 family
    assert tpl["printer_model"] == "Bambu Lab H2C"
    assert tpl["printer_settings_id"] == "Bambu Lab H2C 0.4 nozzle"
    assert tpl["print_settings_id"] == tpl["inherits"] == "0.20mm Standard @BBL H2C"
    assert tpl["printable_area"] == ["0x0", "330x0", "330x320", "0x320"]
    assert tpl["extruder_printable_area"] == ["0x0,325x0,325x320,0x320", "25x0,330x0,330x320,25x320"]
    assert tpl["extruder_printable_height"] == ["320", "325"]
    assert tpl["extruder_max_nozzle_count"] == ["1", "6"]
    # One hotend per nozzle declared: Bambu Studio fills in the real Vortek rack from the connected printer.
    assert tpl["extruder_nozzle_count"] == ["1", "1"]
    assert len(tpl["filament_colour"]) == 8
    assert tpl["filament_settings_id"] == ["Bambu PLA Basic @BBL H2C"] * 8
    assert "machine: H2C" in tpl["machine_start_gcode"]
    assert len(tpl["printer_extruder_id"]) == len(tpl["printer_extruder_variant"]) == len(tpl["retraction_length"])
    h2c = bambu_printers.get_printer("h2c")
    volumes = bambu_3mf_pack.project_nozzle_volumes(tpl, h2c)
    assert tpl["flush_volumes_matrix"] == bambu_3mf_pack.build_flush_matrix(tpl["filament_colour"], volumes)

    overrides = tpl[bambu_printers.PRESET_OVERRIDES_KEY]
    assert set(overrides) == h2c.presets - {"0.20mm Standard @BBL H2C"}
    assert overrides["0.08mm High Quality @BBL H2C"]["layer_height"] == "0.08"


# --- packing and audit ---


def test_h2c_pack_defaults_and_audit(tmp_path: Path) -> None:
    out = tmp_path / "h2c.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), out, printer="h2c", mode="hueforge")
    assert res["printer"] == "h2c" and res["preset"] == "0.08mm High Quality @BBL H2C"
    proj = _project(out)
    assert bambu_printers.PRESET_OVERRIDES_KEY not in proj
    assert proj["printer_model"] == "Bambu Lab H2C" and proj["layer_height"] == "0.08"
    assert proj["flush_multiplier"] == ["0.80", "0.80"]

    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["printer"] == "h2c"
    assert (audit["objects"][0]["x_min"], audit["objects"][0]["x_max"]) == (79.0, 119.0)  # centered at X 99
    assert 200.0 < audit["prime_tower_bbox"]["x_min"] and audit["prime_tower_bbox"]["x_max"] <= 330.0


def test_h2c_pack_pins_nozzles_from_live_ams(tmp_path: Path) -> None:
    status = bambu_preflight.normalize_printer_status(_h2c_raw_status())
    assert status["printer"]["profile"] == "h2c"
    assert {s["slot"]: s["nozzle"] for s in status["ams_slots"]}[1] == "right"

    out = tmp_path / "live.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 5]), out, ams_status=status, printer="h2c")
    assert res["filament_nozzles"] == {"1": "right", "5": "left"}
    assert _plate_meta(out)["filament_maps"] == "2 2 2 2 1 1 1 1"
    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["nozzles_used"] == ["left", "right"]


def test_h2c_pack_refuses_materials_a_nozzle_cannot_print(tmp_path: Path) -> None:
    # TPU on unit B (left nozzle) is refused; the same spool on unit A (right, Vortek) is fine.
    on_left = bambu_preflight.normalize_printer_status(_h2c_raw_status({5: "TPU-AMS"}))
    with pytest.raises(ValueError, match=r"filament 5 \(TPU-AMS\) on the left nozzle"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 5]), tmp_path / "a.3mf", printer="h2c", ams_status=on_left)
    on_right = bambu_preflight.normalize_printer_status(_h2c_raw_status({1: "TPU-AMS"}))
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 5]), tmp_path / "b.3mf", printer="h2c", ams_status=on_right)
    assert res["filament_nozzles"] == {"1": "right", "5": "left"}

    # PPA-CF cannot go through the Vortek hotends.
    with pytest.raises(ValueError, match="right nozzle"):
        bambu_3mf_pack.pack_from_manifest(
            _manifest(tmp_path, [1]), tmp_path / "c.3mf", printer="h2c", filament_nozzles="1:R", material="ppa-cf"
        )
    # The H2D has no such limits.
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "d.3mf", printer="h2d", filament_nozzles="1:L", material="tpu")


def test_h2c_audit_enforces_the_narrower_right_reach(tmp_path: Path) -> None:
    def audit(center: tuple, nozzles: str, extruders: tuple = (1,), size: tuple = (30.0, 30.0, 4.0)) -> Dict[str, Any]:
        out = tmp_path / "plate.3mf"
        manifest = _manifest(tmp_path, list(extruders), size=size, center=center)
        bambu_3mf_pack.pack_from_manifest(manifest, out, printer="h2c", filament_nozzles=nozzles)
        return bambu_3mf_pack.audit_3mf(out)

    # X 320-350 is fine for the H2D right nozzle but runs off the 330 mm H2C plate.
    off = audit((335.0, 100.0), "1:R")
    assert any("exceeds 330x320 bed bounds" in e for e in off["errors"]), off["errors"]
    # X 300-330: right nozzle only; the left nozzle stops at 325.
    assert audit((315.0, 100.0), "1:R")["verdict"] == "PROCEED"
    left = audit((315.0, 100.0), "1:L")
    assert any("move it at least 5.0mm in -X" in e for e in left["errors"]), left["errors"]
    # X 0-30: left nozzle only, as on the H2D.
    assert audit((15.0, 100.0), "1:L")["verdict"] == "PROCEED"
    assert any("(X 25-330mm)" in e for e in audit((15.0, 100.0), "1:R")["errors"])
    # A plate on both nozzles must stay inside X 25-325.
    both = audit((315.0, 40.0), "1:R,5:L", extruders=(1, 5))
    assert both["verdict"] == "BLOCKED"
    assert any("left+right nozzle(s) can reach (X 25-325mm)" in e for e in both["errors"]), both["errors"]


def test_h2c_cad_preview_uses_the_h2c_build_volume(tmp_path: Path) -> None:
    from test_h2d_printer import _box_stl

    def inspect(size: tuple, printer: str) -> Dict[str, Any]:
        stl = _box_stl(tmp_path / "block.stl", *size)
        return bambu_cad_preview.inspect_cad(
            stl, render_png=False, receipt_path=tmp_path / "r.json", profile="simple-block", printer=printer
        )

    def rules(result: Dict[str, Any]) -> List[tuple]:
        return [(f["rule"], f["severity"]) for f in result["findings"] if f["rule"] == "build_volume"]

    h2c = inspect((300.0, 60.0, 10.0), "h2c")
    assert h2c["printer"] == "h2c" and rules(h2c) == []
    assert h2c["all_nozzle_reach_mm"] == [300.0, 320.0, 320.0]
    # 310 mm wide: past the shared 300 mm, still inside the left nozzle's 325 mm.
    assert rules(inspect((310.0, 310.0, 10.0), "h2c")) == [("build_volume", "warn")]
    # 330 x 321 mm prints nowhere on the H2C.
    assert rules(inspect((330.0, 321.0, 10.0), "h2c")) == [("build_volume", "fail")]


# --- Bambu Studio nozzle slots (verified against the Bambu Studio 2.9.2.62 CLI) ---


@pytest.mark.parametrize("key", ["h2d", "h2c"])
def test_dual_nozzle_templates_declare_consistent_nozzle_slots(key: str) -> None:
    # With extruder_nozzle_slot empty, Bambu Studio 2.9 refuses to slice: "No valid nozzle found".
    tpl = json.loads(bambu_printers.template_path(bambu_printers.get_printer(key)).read_text(encoding="utf-8"))
    total = sum(int(c) for c in tpl["extruder_nozzle_count"])
    assert total == len(tpl["extruder_nozzle_slot"]) == len(tpl["extruder_nozzle_diameter"]) == len(tpl["extruder_nozzle_volume_type"])
    assert tpl["extruder_nozzle_slot"] == ["0", "1"]


def test_extruder_nozzle_slots_count_across_racks() -> None:
    assert bambu_printers.extruder_nozzle_slots(["1", "1"]) == ["0", "1"]
    assert bambu_printers.extruder_nozzle_slots(["1", "6"]) == ["0", "1"]
    assert bambu_printers.extruder_nozzle_slots([6, 1]) == ["0", "6"]


def test_h2c_pack_declares_the_vortek_rack(tmp_path: Path) -> None:
    out = tmp_path / "rack.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 2, 3, 4]), out, printer="h2c", filament_nozzles="R,R,R,R", hotends=4)
    assert res["hotends"] == {"left": 1, "right": 4}
    proj = _project(out)
    assert proj["extruder_nozzle_count"] == ["1", "4"]
    assert proj["extruder_nozzle_slot"] == ["0", "1", "2", "3", "4"]
    assert proj["extruder_nozzle_diameter"] == ["0.4"] * 5 and proj["extruder_nozzle_volume_type"] == ["Standard"] * 5
    assert bambu_3mf_pack.audit_3mf(out)["verdict"] == "PROCEED"

    # Manifest key works too; default leaves the template's one hotend per nozzle.
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1], hotends=6), tmp_path / "m.3mf", printer="h2c")
    assert res["hotends"] == {"left": 1, "right": 6}
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "d.3mf", printer="h2c")
    assert res["hotends"] == {} and _project(tmp_path / "d.3mf")["extruder_nozzle_count"] == ["1", "1"]

    with pytest.raises(ValueError, match="holds 1-6 hotends, not 7"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "x.3mf", printer="h2c", hotends=7)
    with pytest.raises(ValueError, match="has fixed hotends"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "y.3mf", printer="h2d", hotends=2)


# --- nozzle sizes ---


def test_h2c_nozzle_size_profiles() -> None:
    assert bambu_printers.nozzle_sizes(bambu_printers.get_printer("h2c")) == ["0.2", "0.4", "0.6", "0.8"]
    assert bambu_printers.nozzle_sizes(bambu_printers.get_printer("p2s")) == ["0.4"]
    h2c6 = bambu_printers.get_printer("h2c", "0.6mm")
    assert h2c6.key == "h2c" and h2c6.nozzle_mm == "0.6" and h2c6.label == "Bambu Lab H2C (0.6 mm nozzle)"
    assert h2c6.bed_mm == bambu_printers.get_printer("h2c").bed_mm and h2c6.nozzles == bambu_printers.get_printer("h2c").nozzles
    assert h2c6.default_presets["hueforge"] is None
    assert bambu_printers.get_printer("h2c", "0.4") is bambu_printers.PRINTERS["h2c"]
    with pytest.raises(ValueError, match=r"No 0.6 mm nozzle profile for Bambu Lab H2D; bundled sizes: 0.4 mm"):
        bambu_printers.get_printer("h2d", 0.6)
    with pytest.raises(ValueError, match="not a number"):
        bambu_printers.normalize_nozzle("big")

    # Presets translate across nozzle sizes by layer height when that height exists.
    assert bambu_printers.translate_preset("0.24mm Standard @BBL P2S", h2c6) == "0.24mm Balanced Quality @BBL H2C 0.6 nozzle"
    assert bambu_printers.translate_preset("0.08mm High Quality @BBL H2C", h2c6) is None
    assert bambu_printers.translate_preset("0.08mm High Quality @BBL H2C 0.2 nozzle", bambu_printers.get_printer("h2c")) == (
        "0.08mm High Quality @BBL H2C"
    )

    # A project says which nozzle it was built for.
    assert bambu_printers.printer_from_project({"printer_model": "Bambu Lab H2C", "nozzle_diameter": ["0.8", "0.8"]}).nozzle_mm == "0.8"
    assert bambu_printers.printer_from_project({"printer_settings_id": "Bambu Lab H2C 0.2 nozzle"}).nozzle_mm == "0.2"
    assert bambu_printers.printer_from_project({"printer_model": "Bambu Lab P2S", "nozzle_diameter": ["0.6"]}).nozzle_mm == "0.4"


def test_panda_nozzle_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(bambu_printers.NOZZLE_ENV_VAR, "0.8")
    assert bambu_printers.resolve_printer("h2c").nozzle_mm == "0.8"
    assert bambu_printers.resolve_printer("h2c", nozzle="0.2").nozzle_mm == "0.2"  # flag beats env


@pytest.mark.parametrize(
    "size,line_width,low,high,base",
    [
        ("0.2", "0.22", "0.04", "0.14", "0.10mm Standard @BBL H2C 0.2 nozzle"),
        ("0.6", "0.62", "0.12", "0.42", "0.30mm Standard @BBL H2C 0.6 nozzle"),
        ("0.8", "0.82", "0.16", "0.56", "0.40mm Standard @BBL H2C 0.8 nozzle"),
    ],
)
def test_h2c_nozzle_templates_come_from_the_matching_presets(size: str, line_width: str, low: str, high: str, base: str) -> None:
    profile = bambu_printers.get_printer("h2c", size)
    tpl = json.loads(bambu_printers.template_path(profile).read_text(encoding="utf-8"))
    assert set(tpl) == set(_template())
    assert tpl["printer_settings_id"] == f"Bambu Lab H2C {size} nozzle"
    assert tpl["nozzle_diameter"] == tpl["extruder_nozzle_diameter"] == [size, size]
    assert tpl["filament_settings_id"] == [f"Bambu PLA Basic @BBL H2C {size} nozzle"] * 8
    assert tpl["line_width"] == line_width and tpl["min_layer_height"][0] == low and tpl["max_layer_height"][0] == high
    assert tpl["print_settings_id"] == base
    assert set(tpl[bambu_printers.PRESET_OVERRIDES_KEY]) == profile.presets - {base}
    assert tpl["extruder_nozzle_slot"] == ["0", "1"]


def test_h2c_pack_and_audit_other_nozzle_sizes(tmp_path: Path) -> None:
    out = tmp_path / "n6.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 5]), out, printer="h2c", nozzle="0.6", filament_nozzles="1:R,5:L")
    assert res["nozzle_mm"] == "0.6" and res["preset"] == "0.24mm Balanced Quality @BBL H2C 0.6 nozzle"
    proj = _project(out)
    assert proj["printer_settings_id"] == "Bambu Lab H2C 0.6 nozzle" and proj["layer_height"] == "0.24"
    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["nozzle_mm"] == "0.6"
    assert bambu_3mf_pack.audit_3mf(out, printer="h2c")["verdict"] == "PROCEED"  # --printer keeps the plate's nozzle

    # Manifest key, functional default, hotend rack at the plate's diameter.
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1], nozzle="0.8"), tmp_path / "n8.3mf", printer="h2c", mode="functional", hotends=2)
    assert res["preset"] == "0.40mm Standard @BBL H2C 0.8 nozzle"
    assert _project(tmp_path / "n8.3mf")["extruder_nozzle_diameter"] == ["0.8", "0.8", "0.8"]

    # HueForge works on 0.2 (first layer capped at 0.14mm) and is refused on 0.6 / 0.8.
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "hf2.3mf", printer="h2c", nozzle="0.2", mode="hueforge")
    proj = _project(tmp_path / "hf2.3mf")
    assert res["preset"] == "0.08mm High Quality @BBL H2C 0.2 nozzle"
    assert (proj["layer_height"], proj["initial_layer_print_height"]) == ("0.08", "0.14")
    for size in ("0.6", "0.8"):
        with pytest.raises(ValueError, match="needs 0.08mm layers"):
            bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "x.3mf", printer="h2c", nozzle=size, mode="hueforge")

    # Layer heights outside the nozzle's range are refused.
    with pytest.raises(ValueError, match=r"layer_height=0.3mm is outside what a 0.2 mm nozzle prints \(0.04-0.14mm\)"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1], layer_height="0.3"), tmp_path / "y.3mf", printer="h2c", nozzle="0.2")
    # A 0.4 preset in the manifest maps to the 0.8 preset at that height, or is refused when there is none.
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1], preset="0.24mm Standard @BBL H2C"), tmp_path / "t.3mf", printer="h2c", nozzle="0.8")
    assert res["preset"] == "0.24mm Balanced Quality @BBL H2C 0.8 nozzle"
    with pytest.raises(ValueError, match="Unsupported preset"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1], preset="0.12mm High Quality @BBL H2C"), tmp_path / "u.3mf", printer="h2c", nozzle="0.8")
    with pytest.raises(ValueError, match="No 0.6 mm nozzle profile for Bambu Lab P2S"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "v.3mf", nozzle="0.6")


def test_audit_flags_a_nozzle_size_without_a_profile(tmp_path: Path) -> None:
    import zipfile

    # Packing rejects a project_overrides nozzle diameter that disagrees with the target profile or mixes diameters.
    with pytest.raises(ValueError, match="Mixed nozzle diameters"):
        bambu_3mf_pack.pack_from_manifest(
            _manifest(tmp_path, [1], project_overrides={"nozzle_diameter": ["0.6"]}), tmp_path / "bad_mix.3mf"
        )
    with pytest.raises(ValueError, match="does not match target Bambu Lab P2S"):
        bambu_3mf_pack.pack_from_manifest(
            _manifest(tmp_path, [1], project_overrides={"nozzle_diameter": ["0.6"], "extruder_nozzle_diameter": ["0.6"]}),
            tmp_path / "bad.3mf",
        )
    # An externally edited .3mf with an unbundled nozzle size is blocked by audit.
    out = tmp_path / "p.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), out)
    patched = tmp_path / "p_patched.3mf"
    with zipfile.ZipFile(out, "r") as zin, zipfile.ZipFile(patched, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "Metadata/project_settings.config":
                cfg = json.loads(data.decode("utf-8"))
                cfg["nozzle_diameter"] = ["0.6"]
                cfg["extruder_nozzle_diameter"] = ["0.6"]
                data = json.dumps(cfg).encode("utf-8")
            zout.writestr(item, data)
    audit = bambu_3mf_pack.audit_3mf(patched)
    assert audit["verdict"] == "BLOCKED"
    assert any("set up for a 0.6 mm nozzle, which has no bundled Bambu Lab P2S profile" in e for e in audit["errors"])


def test_cad_preview_min_wall_follows_the_plate_nozzle(tmp_path: Path) -> None:
    plate = tmp_path / "n8.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), plate, printer="h2c", nozzle="0.8")
    res = bambu_cad_preview.inspect_cad(plate, render_png=False, receipt_path=tmp_path / "r.json", profile="simple-block")
    assert res["nozzle_mm"] == 0.8 and res["printer"] == "h2c"
    stl = res  # STL input keeps the 0.4 mm default
    from test_h2d_printer import _box_stl

    res = bambu_cad_preview.inspect_cad(_box_stl(tmp_path / "b.stl", 20, 20, 5), render_png=False, receipt_path=tmp_path / "s.json", profile="simple-block")
    assert res["nozzle_mm"] == 0.4 and stl["nozzle_mm"] != res["nozzle_mm"]


# --- several AMS units: the H2C Ultimate combo layout (2 x AMS 2 Pro on the right nozzle, 1 x AMS HT on the left) ---


def _ultimate_raw_status() -> Dict[str, Any]:
    """AMS A + B (AMS 2 Pro, type 3) bound to the right nozzle (device extruder 0); AMS HT (type 4) on the left."""
    from test_h2d_printer import _tray

    colors = ["FFFFFFFF", "101010FF", "C12E1FFF", "0A2989FF", "FEC600FF", "28A55AFF", "F08228FF", "8C46C8FF"]
    units = [
        {"id": "0", "info": "2003", "tray": [_tray(i, color=colors[i]) for i in range(4)]},
        {"id": "1", "info": "2003", "tray": [_tray(i, color=colors[4 + i]) for i in range(4)]},
        {"id": "128", "info": "2104", "tray": [dict(_tray(0, color="00FF00FF"), tray_type="PETG")]},
    ]
    return {
        "state": "IDLE",
        "print_error": 0,
        "printer": {"name": "Workshop", "model": "O1C2", "host": "printer.local"},
        "job": {},
        "temperatures": {},
        "ams": {"ams": {"ams": units, "tray_exist_bits": "100ff", "tray_is_bbl_bits": "100ff"}},
    }


def test_h2c_two_ams_pro_and_one_ams_ht(tmp_path: Path) -> None:
    status = bambu_preflight.normalize_printer_status(_ultimate_raw_status())
    slots = {s["slot"]: s for s in status["ams_slots"]}
    assert sorted(slots) == list(range(1, 10))
    assert [slots[i]["label"] for i in (1, 4, 5, 8, 9)] == ["A1", "A4", "B1", "B4", "HT-A"]
    assert {slots[i]["nozzle"] for i in range(1, 9)} == {"right"} and slots[9]["nozzle"] == "left"
    assert slots[9]["type"] == "PETG"

    # Eight colors on the Vortek side plus the AMS HT on the left: the 8-filament template grows to 9.
    out = tmp_path / "ultimate.3mf"
    res = bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, list(range(1, 10)), size=(20.0, 12.0, 4.0)), out, printer="h2c", ams_status=status, hotends=6
    )
    assert res["filament_nozzles"] == {**{str(i): "right" for i in range(1, 9)}, "9": "left"}
    assert any("template grown to 9 filaments" in n for n in res["notes"])
    proj = _project(out)
    assert len(proj["filament_colour"]) == 9 and proj["filament_colour"][8] == "#00FF00"  # live AMS HT color
    assert proj["filament_map"] == ["2"] * 8 + ["1"]
    assert proj["extruder_ams_count"] == ["1#1|4#0", "1#0|4#2"]  # left: one AMS HT; right: two four-slot units
    assert len(proj["flush_volumes_matrix"]) == 2 * 9 * 9
    variants = len(proj["filament_extruder_variant"]) // 9
    assert proj["filament_self_index"] == [str(i + 1) for i in range(9) for _ in range(variants)]
    template = _template()
    for key in bambu_3mf_pack.PER_FILAMENT_KEYS:
        if isinstance(template.get(key), list) and len(template[key]) > 1:
            fixed = bambu_3mf_pack.PER_FILAMENT_EXTRA_ENTRIES.get(key, 0)
            assert (len(proj[key]) - fixed) * 8 == (len(template[key]) - fixed) * 9, key
    plate = _plate_meta(out)
    assert plate["filament_maps"] == "2 2 2 2 2 2 2 2 1"
    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["filaments_used"] == list(range(1, 10))


def test_filament_slots_up_to_the_printer_ams_limit(tmp_path: Path) -> None:
    h2c, p2s, a1 = (
        bambu_printers.get_printer("h2c"),
        bambu_printers.get_printer("p2s"),
        bambu_printers.get_printer("a1"),
    )
    assert (h2c.max_ams_filaments, p2s.max_ams_filaments, a1.max_ams_filaments) == (24, 20, 4)
    assert (h2c.max_filaments, p2s.max_filaments, a1.max_filaments) == (26, 21, 5)  # includes external spool holders
    proj = _template()
    added = bambu_3mf_pack.grow_filaments(proj, h2c, 26)
    assert added == list(range(9, 27)) and len(proj["filament_colour"]) == 26
    assert len(set(c.upper() for c in proj["filament_colour"])) == 26  # every new slot gets its own default color
    with pytest.raises(ValueError, match="past what Bambu Lab H2C can feed"):
        bambu_3mf_pack.grow_filaments(_template(), h2c, 27)
    assert bambu_3mf_pack.grow_filaments(_template(), h2c, 8) == []

    # Oversized custom template still cannot bypass printer limits.
    oversized = _template()
    oversized["filament_colour"] = ["#FFFFFF"] * 30
    with pytest.raises(ValueError, match="past what Bambu Lab H2C can feed"):
        bambu_3mf_pack.grow_filaments(oversized, h2c, 27)

    # A P2S plate with a third AMS: the one-value P2S settings stay shared.
    out = tmp_path / "p2s.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 12]), out)
    proj = _project(out)
    assert len(proj["filament_colour"]) == 12 and bambu_3mf_pack.audit_3mf(out)["verdict"] == "PROCEED"


def test_paint_codes_past_sixteen_filaments() -> None:
    codes = bambu_printers.SLOT_TO_PAINT_CODE
    assert [codes[s] for s in (1, 2, 3, 16, 17, 18, 24, 32)] == ["4", "8", "0C", "DC", "EC", "0FC", "6FC", "EFC"]
    assert len(set(codes.values())) == len(codes) == bambu_printers.MAX_PROJECT_FILAMENTS
    assert bambu_3mf_pack.parse_slot_remap("1:18,18:1") == {"4": "0FC", "0FC": "4"}


def test_prime_tower_grows_with_filaments_and_stays_on_the_plate(tmp_path: Path) -> None:
    side = bambu_3mf_pack.prime_tower_side_mm
    # Measured with the Bambu Studio 2.9.2.62 CLI (brim included): the estimate never comes in under these.
    measured = [(2, 0.24, 25.9), (4, 0.24, 37.3), (8, 0.24, 51.2), (12, 0.24, 61.8), (4, 0.08, 53.1), (4, 0.16, 41.6),
                (8, 0.12, 64.2), (12, 0.24, 64.4), (24, 0.24, 77.4), (9, 0.24, 55.4)]
    for filaments, layer, real in measured:
        assert real <= side(filaments, layer) <= real * 1.3, (filaments, layer)

    # Twelve filaments on a P2S: the default back-right tower would run off the plate, so pack moves it.
    from test_h2d_printer import _box_stl

    _box_stl(tmp_path / "part.stl", 12.0, 8.0, 3.0)
    objects = [
        {"name": f"p{s}", "transform": f"1 0 0 0 1 0 0 0 1 {40 + (i % 6) * 22} {40 + (i // 6) * 18} 0",
         "parts": [{"name": f"p{s}", "source": "part.stl", "extruder": s}]}
        for i, s in enumerate(range(1, 13))
    ]
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"objects": objects}))
    res = bambu_3mf_pack.pack_from_manifest(manifest, tmp_path / "p.3mf")
    assert any("prime tower for 12 filaments" in n for n in res["notes"])
    audit = bambu_3mf_pack.audit_3mf(tmp_path / "p.3mf")
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["prime_tower_bbox"]["y_max"] <= 256.0 and audit["prime_tower_bbox"]["x_max"] <= 256.0

    # A two-color plate keeps the template's tower position.
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 2]), tmp_path / "two.3mf")
    assert not any("prime tower" in n for n in res["notes"])
    assert _project(tmp_path / "two.3mf")["wipe_tower_y"] == json.loads(
        (REPO_ROOT / "data" / "bambu_p2s_project_settings_template.json").read_text(encoding="utf-8")
    )["wipe_tower_y"]


def _slab_stl(path: Path, z0: float, z1: float) -> Path:
    from test_h2d_printer import _box_stl

    _box_stl(path, 100.0, 70.0, z1 - z0)
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("vertex"):
            x, y, z = (float(v) for v in line.split()[1:])
            line = f"      vertex {x:.4f} {y:.4f} {z + z0:.4f}"
        lines.append(line)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_prime_tower_follows_the_busiest_layer_not_the_filament_count(tmp_path: Path) -> None:
    # HueForge-style: four color bands stacked in one object, so no layer prints more than one of them.
    # Bambu Studio slices this with the P2S template's tower position (checked with the 2.9.2.62 CLI).
    bands = [(0.0, 0.8), (0.8, 1.2), (1.2, 1.6), (1.6, 2.0)]
    parts = [
        {"name": f"b{i}", "source": _slab_stl(tmp_path / f"b{i}.stl", lo, hi).name, "extruder": i + 1}
        for i, (lo, hi) in enumerate(bands)
    ]
    manifest = tmp_path / "hf.json"
    manifest.write_text(json.dumps({"objects": [{"name": "tile", "extruder": 1, "parts": parts}]}))
    res = bambu_3mf_pack.pack_from_manifest(manifest, tmp_path / "hf.3mf", mode="hueforge")
    assert not any("prime tower" in n for n in res["notes"])
    audit = bambu_3mf_pack.audit_3mf(tmp_path / "hf.3mf")
    assert audit["verdict"] == "PROCEED" and audit["prime_tower_estimate"] is None
    assert not any("Prime tower" in w for w in audit["warnings"])

    # The same four colors side by side at 0.08mm put four filaments on every layer: the tower grows to ~55mm.
    from test_h2d_printer import _box_stl

    _box_stl(tmp_path / "p.stl", 10.0, 8.0, 2.0)
    objects = [
        {"name": f"p{s}", "transform": f"1 0 0 0 1 0 0 0 1 {40 + i * 16} 60 0",
         "parts": [{"name": f"p{s}", "source": "p.stl", "extruder": s}]}
        for i, s in enumerate(range(1, 5))
    ]
    side = tmp_path / "side.json"
    side.write_text(json.dumps({"objects": objects}))
    res = bambu_3mf_pack.pack_from_manifest(side, tmp_path / "side.3mf", mode="hueforge")
    assert any("prime tower for 4 filaments on one layer" in n for n in res["notes"])
    audit = bambu_3mf_pack.audit_3mf(tmp_path / "side.3mf")
    assert audit["verdict"] == "PROCEED" and audit["prime_tower_estimate"]["filaments_per_layer"] == 4

    # Pinned at the old spot it overhangs by less than the estimate's margin, so the audit warns but does not block
    # (Bambu Studio sliced this plate).
    side.write_text(json.dumps({"objects": objects, "project_overrides": {"wipe_tower_x": ["164.864"], "wipe_tower_y": ["206.362"]}}))
    bambu_3mf_pack.pack_from_manifest(side, tmp_path / "pinned.3mf", mode="hueforge")
    audit = bambu_3mf_pack.audit_3mf(tmp_path / "pinned.3mf")
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert any("may run off the 256x256 plate" in w for w in audit["warnings"])

    assert bambu_3mf_pack.max_filaments_per_layer([(0, 1, frozenset({1})), (1, 2, frozenset({2})), (0, 2, frozenset({3}))]) == 2
    assert bambu_3mf_pack.max_filaments_per_layer([]) == 0


# --- external spools and mixed-flow Vortek racks (verified against msg's H2C: AMS A + B right, Ext-L left) ---


def _h2c_status_with_external_spool() -> Dict[str, Any]:
    from test_h2d_printer import _tray

    raw = {
        "state": "FINISH",
        "printer": {"model": "O1C2"},
        "ams": {
            "ams": {
                "ams": [
                    {"id": "0", "info": "2003", "tray": [_tray(i) for i in range(4)]},
                    {"id": "1", "info": "2003", "tray": [_tray(0, color="FFFFFFFF"), {"id": "1"}, _tray(2, color="101010FF"), {"id": "3"}]},
                ],
                "tray_exist_bits": "5f",
                "tray_is_bbl_bits": "5f",
            },
            # `bambu-pp-cli printer status` passes the MQTT vir_slot list through under `ams`.
            "vir_slot": [
                {"id": "255", "tray_type": "", "tray_color": "00000000", "remain": -1},
                {"id": "254", "tray_type": "PLA", "tray_color": "D4E86AFF", "remain": -1, "tray_weight": "0"},
            ],
        },
    }
    return bambu_preflight.normalize_printer_status(raw)


def test_external_spools_become_slots_after_the_ams() -> None:
    status = _h2c_status_with_external_spool()
    slots = {s["slot"]: s for s in status["ams_slots"]}
    assert sorted(slots) == list(range(1, 11))
    ext_l, ext_r = slots[9], slots[10]
    assert (ext_l["label"], ext_l["nozzle"], ext_l["extruder"], ext_l["ams_type"]) == ("Ext-L", "left", LEFT, "external")
    assert ext_l["present"] and ext_l["hex"] == "#D4E86A" and ext_l["type"] == "PLA" and ext_l["remain_unknown"]
    assert not ext_l["needs_manual_assignment"]
    assert (ext_r["label"], ext_r["nozzle"], ext_r["present"]) == ("Ext-R", "right", False)
    # extruder_ams_count still counts AMS units only.
    assert bambu_3mf_pack._ams_counts_from_status(status, bambu_printers.get_printer("h2c")) == ["1#0|4#0", "1#0|4#2"]

    # Single-nozzle printers report one external spool as vt_tray; it follows the AMS slots.
    from test_h2d_printer import _tray

    p2s = bambu_preflight.normalize_printer_status(
        {"printer": {"model": "N7"}, "ams": {"ams": {"ams": [{"id": "0", "info": "1001", "tray": [_tray(i) for i in range(4)]}]},
                                              "vt_tray": {"id": "254", "tray_type": "PETG", "tray_color": "FF0000FF"}}},
        printer="p2s",
    )
    ext = p2s["ams_slots"][-1]
    assert (ext["slot"], ext["label"], ext["nozzle"], ext["type"]) == (5, "Ext", "main", "PETG")


def test_pack_pins_the_external_spool_from_status_and_runway_covers_it(tmp_path: Path) -> None:
    status = _h2c_status_with_external_spool()
    out = tmp_path / "ext.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [3, 5, 9]), out, printer="h2c", ams_status=status, hotends="2+1hf")
    assert res["filament_nozzles"] == {"3": "right", "5": "right", "9": "left"}
    proj = _project(out)
    assert proj["filament_colour"][8] == "#D4E86A"
    assert bambu_3mf_pack.audit_3mf(out)["verdict"] == "PROCEED"

    runway = bambu_preflight.evaluate_runway({3: 1.0, 5: 1.0, 9: 1.0}, status, filament_nozzles={3: RIGHT, 5: RIGHT, 9: LEFT})
    by_slot = {c["slot"]: c["status"] for c in runway["checks"]}
    assert by_slot == {3: "OK", 5: "OK", 9: "UNKNOWN_RUNWAY"}  # an external spool reports no weight: check it by hand
    assert not runway["blockers"]
    # Filament 9 sliced for the right nozzle while Ext-L feeds the left one: blocked.
    wrong = bambu_preflight.evaluate_runway({9: 1.0}, status, filament_nozzles={9: RIGHT})
    assert any("Ext-L" in b and "left" in b for b in wrong["blockers"])


def test_hotends_by_flow_type(tmp_path: Path) -> None:
    assert bambu_3mf_pack.parse_hotends("3") == ["Standard"] * 3
    assert bambu_3mf_pack.parse_hotends("2+1hf") == ["Standard", "Standard", "High Flow"]
    assert bambu_3mf_pack.parse_hotends("1std + 2HF") == ["Standard", "High Flow", "High Flow"]
    with pytest.raises(ValueError, match="Cannot read hotends"):
        bambu_3mf_pack.parse_hotends("lots")

    out = tmp_path / "mixed.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 2]), out, printer="h2c", filament_nozzles="R,R", hotends="2+1hf")
    assert res["hotends"] == {"left": 1, "right": 3, "right_flow": {"Standard": 2, "High Flow": 1}}
    proj = _project(out)
    assert proj["extruder_nozzle_volume_type"] == ["Standard", "Standard", "Standard", "High Flow"]
    assert proj["nozzle_volume_type"] == ["Standard", "Hybrid"]
    assert proj["extruder_nozzle_slot"] == ["0", "1", "2", "3"]
    with pytest.raises(ValueError, match="holds 1-6 hotends, not 7"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "x.3mf", printer="h2c", hotends="4+3hf")


# --- Greptile & cross-model review regressions ---


def test_external_slots_pack_at_printer_max_for_a1_p2s_and_full_h2c(tmp_path: Path) -> None:
    from test_h2d_printer import _tray

    # A1: 1 AMS lite (slots 1-4) + external spool (slot 5) packs, syncs color, and audits cleanly; slot 6 fails.
    a1_raw = {
        "state": "IDLE",
        "printer": {"model": "N2S"},
        "ams": {
            "ams": {"ams": [{"id": "0", "info": "1002", "tray": [_tray(i, color="FFFFFFFF") for i in range(4)]}], "tray_exist_bits": "f"},
            "vt_tray": {"id": "254", "tray_type": "PETG", "tray_color": "AA3344FF", "remain": -1, "tray_weight": "0"},
        },
    }
    a1_status = bambu_preflight.normalize_printer_status(a1_raw, printer="a1")
    assert a1_status["ams_slots"][-1]["slot"] == 5 and a1_status["ams_slots"][-1]["label"] == "Ext"
    a1_out = tmp_path / "a1_ext.3mf"
    a1_res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 5]), a1_out, printer="a1", ams_status=a1_status)
    assert 5 in a1_res["filament_colors_synced"]
    assert _project(a1_out)["filament_colour"][4] == "#AA3344"
    assert bambu_3mf_pack.audit_3mf(a1_out)["verdict"] == "PROCEED"
    with pytest.raises(ValueError, match=r"1 AMS lite x 4 \+ 1 external = 5 slots"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 6]), tmp_path / "a1_bad.3mf", printer="a1")

    # Fully populated H2C: 4 AMS 2 Pro (1-16) + 8 AMS HT (17-24) + Ext-L (25) + Ext-R (26).
    full_units = [{"id": str(u), "info": "2003", "tray": [_tray(i) for i in range(4)]} for u in range(4)]
    full_units += [{"id": str(128 + h), "info": "2104", "tray": [_tray(0)]} for h in range(8)]
    full_h2c_raw = {
        "state": "IDLE",
        "printer": {"model": "O1C2"},
        "ams": {
            "ams": {"ams": full_units, "tray_exist_bits": "ffffff"},
            "vir_slot": [
                {"id": "254", "tray_type": "PLA", "tray_color": "11AA22FF", "remain": -1, "tray_weight": "0"},
                {"id": "255", "tray_type": "PLA", "tray_color": "2233BBFF", "remain": -1, "tray_weight": "0"},
            ],
        },
    }
    full_status = bambu_preflight.normalize_printer_status(full_h2c_raw)
    ext_map = {s["slot"]: (s["label"], s["nozzle"]) for s in full_status["ams_slots"] if s["ams_type"] == "external"}
    assert ext_map == {25: ("Ext-L", "left"), 26: ("Ext-R", "right")}
    h2c_out = tmp_path / "h2c_full_ext.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 25, 26]), h2c_out, printer="h2c", ams_status=full_status)
    assert res["filament_nozzles"] == {"1": "right", "25": "left", "26": "right"}
    proj = _project(h2c_out)
    assert proj["filament_colour"][24] == "#11AA22" and proj["filament_colour"][25] == "#2233BB"
    assert bambu_3mf_pack.audit_3mf(h2c_out)["verdict"] == "PROCEED"


def test_single_nozzle_ams_status_syncs_grown_colors_and_preserves_overrides(tmp_path: Path) -> None:
    from test_h2d_printer import _tray

    # P2S with 3 AMS units (12 slots): slot 12 live color must replace EXTRA_SLOT_COLORS and update flush matrix.
    raw = {
        "state": "IDLE",
        "printer": {"model": "N7"},
        "ams": {
            "ams": {
                "ams": [
                    {"id": "0", "info": "1003", "tray": [_tray(i, color="FFFFFFFF") for i in range(4)]},
                    {"id": "1", "info": "1003", "tray": [_tray(i, color="101010FF") for i in range(4)]},
                    {"id": "2", "info": "1003", "tray": [_tray(i, color="FF00AAFF") for i in range(4)]},
                ],
                "tray_exist_bits": "fff",
            }
        },
    }
    status = bambu_preflight.normalize_printer_status(raw, printer="p2s")
    out = tmp_path / "p2s_12.3mf"
    res = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 12]), out, printer="p2s", ams_status=status)
    assert 12 in res["filament_colors_synced"]
    proj = _project(out)
    assert proj["filament_colour"][11] == "#FF00AA"
    assert proj["flush_volumes_matrix"] == bambu_3mf_pack.build_flush_matrix(proj["filament_colour"], [110.0])

    # Explicit flush_volumes_matrix and filament_colour overrides are preserved even when growing past template slots.
    custom_colors = [f"#{i:02X}2233" for i in range(1, 7)]
    custom_matrix = ["0" if i == j else "123" for i in range(6) for j in range(6)]
    out_ov = tmp_path / "p2s_override.3mf"
    res_ov = bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, [1, 6], project_overrides={"filament_colour": custom_colors, "flush_volumes_matrix": custom_matrix}),
        out_ov,
        printer="p2s",
        ams_status=status,
    )
    assert res_ov["filament_colors_synced"] == []
    proj_ov = _project(out_ov)
    assert proj_ov["filament_colour"] == custom_colors
    assert proj_ov["flush_volumes_matrix"] == custom_matrix
    assert bambu_3mf_pack.audit_3mf(out_ov)["verdict"] == "PROCEED"


def test_custom_template_nozzle_validation_and_mixed_diameters(tmp_path: Path) -> None:
    h2c_04 = bambu_printers.template_path(bambu_printers.get_printer("h2c", "0.4"))
    h2c_06 = bambu_printers.template_path(bambu_printers.get_printer("h2c", "0.6"))

    # Both with and without --printer, requesting 0.6 against a 0.4 custom template is rejected.
    with pytest.raises(ValueError, match="set up for a 0.4 mm nozzle but the plate targets 0.6 mm"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "a.3mf", printer="h2c", nozzle="0.6", template_json=h2c_04)
    with pytest.raises(ValueError, match="set up for a 0.4 mm nozzle but the plate targets 0.6 mm"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "b.3mf", nozzle="0.6", template_json=h2c_04)

    # Passing --printer h2c with a 0.6 custom template (no --nozzle) inherits 0.6 cleanly.
    out6 = tmp_path / "c.3mf"
    res6 = bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), out6, printer="h2c", template_json=h2c_06)
    assert res6["nozzle_mm"] == "0.6" and "0.6 nozzle" in res6["preset"]
    assert bambu_3mf_pack.audit_3mf(out6)["verdict"] == "PROCEED"

    # Lossy rounding (0.44 -> 0.4) and mixed nozzle arrays (["0.4", "0.8"]) are rejected.
    assert bambu_printers.normalize_nozzle("0.44") == "0.44"
    with pytest.raises(ValueError, match="No 0.44 mm nozzle profile"):
        bambu_printers.get_printer("h2c", "0.44")
    with pytest.raises(ValueError, match="positive finite"):
        bambu_printers.normalize_nozzle("nan")
    mixed_tpl = tmp_path / "mixed.json"
    tpl_data = _template()
    tpl_data["nozzle_diameter"] = ["0.4", "0.8"]
    mixed_tpl.write_text(json.dumps(tpl_data), encoding="utf-8")
    with pytest.raises(ValueError, match="Mixed nozzle diameters"):
        bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), tmp_path / "d.3mf", printer="h2c", template_json=mixed_tpl)


def test_cad_preview_keeps_plate_nozzle_with_printer_flag_and_checks_individual_nozzles(tmp_path: Path) -> None:
    from test_h2d_printer import _box_stl

    plate = tmp_path / "n8.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1]), plate, printer="h2c", nozzle="0.8")
    # Passing --printer h2c must NOT reset the packed 0.8 mm plate back to 0.4 mm (min_wall 2.0, not 1.0).
    res = bambu_cad_preview.inspect_cad(plate, render_png=False, receipt_path=tmp_path / "r1.json", profile="simple-block", printer="h2c")
    assert res["nozzle_mm"] == 0.8 and res["min_wall_mm"] == 2.0
    # Explicit --nozzle still overrides.
    res_ov = bambu_cad_preview.inspect_cad(
        plate, render_png=False, receipt_path=tmp_path / "r2.json", profile="simple-block", printer="h2c", nozzle_mm=0.4
    )
    assert res_ov["nozzle_mm"] == 0.4 and res_ov["min_wall_mm"] == 1.0

    # H2C right nozzle is 325mm tall (305x320x325) while left is 320mm tall (325x320x320):
    # a 20x20x322mm part fits the right nozzle (warn, not fail); a 310x310x322mm part fits neither (fail).
    def bv_rules(size: tuple) -> List[tuple]:
        stl = _box_stl(tmp_path / f"b_{size[0]}_{size[2]}.stl", *size)
        rep = bambu_cad_preview.inspect_cad(stl, render_png=False, receipt_path=tmp_path / "rb.json", profile="simple-block", printer="h2c")
        return [(f["rule"], f["severity"]) for f in rep["findings"] if f["rule"] == "build_volume"]

    assert bv_rules((20.0, 20.0, 322.0)) == [("build_volume", "warn")]
    assert bv_rules((310.0, 310.0, 322.0)) == [("build_volume", "fail")]


def test_external_spool_edge_cases_raw_mqtt_and_runway_printer_mismatch(tmp_path: Path) -> None:
    from test_h2d_printer import _tray

    # Active state=11 with transparent color 00000000 and missing tray_weight must NOT be ready, black, or 1000g.
    bad_ext = bambu_preflight.normalize_printer_status(
        {
            "printer": {"model": "O1C2"},
            "ams": {
                "vir_slot": [
                    {"id": "254", "state": 11, "tray_type": "PLA", "tray_color": "00000000", "remain": 100, "tag_uid": "AABBCCDD"},
                    {"id": "255", "state": 0, "tray_type": "PLA", "tray_color": "000000FF", "remain": 100},
                ]
            },
        }
    )
    ext_l, ext_r = bad_ext["ams_slots"][0], bad_ext["ams_slots"][1]
    assert ext_l["needs_manual_assignment"] is True
    assert ext_l["slot_assignment_source"] == "unassigned"
    assert ext_l["rfid_verified"] is False
    assert ext_l["hex"] == ""
    assert ext_l["remain_unknown"] is True and ext_l["remain_grams"] is None
    # Genuine opaque black (#000000FF) with missing weight is ready, keeps #000000, but remains unknown weight.
    assert ext_r["needs_manual_assignment"] is False
    assert ext_r["hex"] == "#000000"
    assert ext_r["remain_unknown"] is True and ext_r["remain_grams"] is None
    # Runway blocks the unassigned transparent external spool and returns UNKNOWN_RUNWAY for genuine black.
    rw_bad = bambu_preflight.evaluate_runway({1: 5.0}, bad_ext, filament_nozzles={1: LEFT})
    assert rw_bad["verdict"] == "BLOCKED"
    rw_blk = bambu_preflight.evaluate_runway({2: 5.0}, bad_ext, filament_nozzles={2: RIGHT})
    assert rw_blk["verdict"] == "UNKNOWN_RUNWAY"

    # Raw MQTT top-level ams list + right-only vir_slot preserves AMS units AND keeps Ext-R label even without model.
    raw_mqtt = {
        "ams": {
            "ams": [{"id": "0", "info": "2003", "tray": [_tray(i) for i in range(4)]}],
            "tray_exist_bits": "f",
        },
        "vir_slot": [{"id": "255", "tray_type": "PLA", "tray_color": "FFFFFFFF", "remain": -1}],
    }
    norm_mqtt = bambu_preflight.normalize_printer_status(raw_mqtt)
    assert [s["label"] for s in norm_mqtt["ams_slots"]] == ["A1", "A2", "A3", "A4", "Ext-R"]

    # Runway blocks when plate printer (h2c) disagrees with live status printer (h2d).
    h2d_live = bambu_preflight.normalize_printer_status(_h2d_raw_status(model="O1D"))
    mismatch = bambu_preflight.evaluate_runway({1: 5.0}, h2d_live, filament_nozzles={1: RIGHT}, printer="h2c")
    assert mismatch["verdict"] == "BLOCKED"
    assert any("Bambu Lab H2C" in b and "Bambu Lab H2D" in b for b in mismatch["blockers"])


def test_overridden_filament_type_paint_slot_audit_and_prime_tower_clamping(tmp_path: Path) -> None:
    import zipfile

    # Overriding filament_type to TPU on H2C left nozzle is refused even if live status says PLA.
    live_pla = bambu_preflight.normalize_printer_status(_h2c_raw_status())
    with pytest.raises(ValueError, match=r"filament 5 \(TPU\) on the left nozzle"):
        bambu_3mf_pack.pack_from_manifest(
            _manifest(tmp_path, [1, 5], project_overrides={"filament_type": ["PLA"] * 4 + ["TPU"] + ["PLA"] * 3}),
            tmp_path / "tpu_override.3mf",
            printer="h2c",
            ams_status=live_pla,
        )

    # Single-nozzle plate remapped to slot 18 without growing is caught by audit_3mf.
    p2s_plate = tmp_path / "p2s_4.3mf"
    bambu_3mf_pack.pack_from_manifest(_manifest(tmp_path, [1, 2]), p2s_plate, printer="p2s")
    remapped = tmp_path / "p2s_bad18.3mf"
    with zipfile.ZipFile(p2s_plate, "r") as zin, zipfile.ZipFile(remapped, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.endswith(".model") and "object_1" in item.filename:
                text = data.decode("utf-8").replace("<triangle ", f'<triangle paint_color="{bambu_printers.paint_code(18)}" ', 1)
                data = text.encode("utf-8")
            zout.writestr(item, data)
    audit_bad = bambu_3mf_pack.audit_3mf(remapped)
    assert audit_bad["verdict"] == "BLOCKED"
    assert 18 in audit_bad["filaments_used"]
    assert any("outside project filament_colour count" in e for e in audit_bad["errors"])

    # _fit_prime_tower handles missing wipe_tower_x/y and clamps negative positions onto the bed.
    p2s = bambu_printers.get_printer("p2s")
    proj_neg = {"enable_prime_tower": "1", "wipe_tower_x": ["-5.0"], "wipe_tower_y": ["-4.0"], "layer_height": "0.2"}
    note = bambu_3mf_pack._fit_prime_tower(proj_neg, p2s, 2)
    assert note is not None
    box = bambu_3mf_pack._extract_prime_tower_bbox(proj_neg, p2s, 2)
    assert box is not None and box["x_min"] >= 0.0 and box["y_min"] >= 0.0

    # All 4 H2C templates preserve filament_dev_value_count sum invariants.
    for size in ("0.2", "0.4", "0.6", "0.8"):
        tpl = json.loads(bambu_printers.template_path(bambu_printers.get_printer("h2c", size)).read_text(encoding="utf-8"))
        for entry in tpl["filament_dev_value_count"]:
            key, counts = entry.split(":")
            assert sum(int(c) for c in counts.split(",")) == len(tpl[key]), (size, key)
            assert len(counts.split(",")) == len(tpl["filament_colour"]), (size, key)

    # Guide HTML rejects out-of-palette slot references instead of wrapping modulo palette length.
    import bambu_guide

    with pytest.raises(ValueError, match="outside project filament_colour count"):
        bambu_guide.render_webgl_guide(remapped, tmp_path / "bad_guide.html")

    # Complete final-sized per-filament overrides (e.g. 9-entry filament_type on an 8->9 grown H2C plate) succeed,
    # while mismatched lengths fail cleanly.
    status_ult = bambu_preflight.normalize_printer_status(_ultimate_raw_status())
    out_9 = tmp_path / "h2c_9_override.3mf"
    bambu_3mf_pack.pack_from_manifest(
        _manifest(tmp_path, [1, 9], project_overrides={"filament_type": ["PLA"] * 8 + ["PETG"]}),
        out_9,
        printer="h2c",
        ams_status=status_ult,
    )
    assert _project(out_9)["filament_type"] == ["PLA"] * 8 + ["PETG"]
    assert bambu_3mf_pack.audit_3mf(out_9)["verdict"] == "PROCEED"
    with pytest.raises(ValueError, match=r"project_overrides\['filament_type'\] has 8 entries"):
        bambu_3mf_pack.pack_from_manifest(
            _manifest(tmp_path, [1, 9], project_overrides={"filament_type": ["PLA"] * 8}),
            tmp_path / "h2c_9_bad.3mf",
            printer="h2c",
            ams_status=status_ult,
        )

    # _part_layer_bands walks root meshes directly inside 3D/3dmodel.model and nested components.
    nested_3mf = tmp_path / "nested_root.3mf"
    root_model = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"'
        ' xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">\n'
        "  <resources>\n"
        '    <object id="1" type="model"><mesh><vertices>'
        '<vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="2"/>'
        '</vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>\n'
        '    <object id="2" type="model"><components>'
        '<component p:path="/3D/Objects/sub.model" objectid="10" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
        "</components></object>\n"
        '    <object id="3" type="model"><components>'
        '<component objectid="2" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
        "</components></object>\n"
        "  </resources>\n"
        "  <build>\n"
        '    <item objectid="1" transform="1 0 0 0 1 0 0 0 1 40 40 0"/>\n'
        '    <item objectid="3" transform="1 0 0 0 1 0 0 0 1 80 40 0"/>\n'
        "  </build>\n"
        "</model>\n"
    )
    sub_model = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        "  <resources>\n"
        '    <object id="10" type="model"><mesh><vertices>'
        '<vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="2"/>'
        '</vertices><triangles><triangle v1="0" v2="1" v3="2" paint_color="8"/></triangles></mesh></object>\n'
        "  </resources>\n"
        "</model>\n"
    )
    ms_xml = (
        '<config>'
        '<object id="1"><metadata key="extruder" value="1"/></object>'
        '<object id="3"><metadata key="extruder" value="2"/></object>'
        "</config>"
    )
    with zipfile.ZipFile(nested_3mf, "w") as zf:
        zf.writestr("3D/3dmodel.model", root_model)
        zf.writestr("3D/Objects/sub.model", sub_model)
        zf.writestr("Metadata/model_settings.config", ms_xml)
    with zipfile.ZipFile(nested_3mf, "r") as zf:
        import xml.etree.ElementTree as ET

        bands = bambu_3mf_pack._part_layer_bands(zf, ET.fromstring(ms_xml))
    assert len(bands) == 2
    assert bambu_3mf_pack.max_filaments_per_layer(bands) == 2
