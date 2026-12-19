"""Offline tests for HMS/print_error decoding, AMS humidity/drying planning, and skip-object / waste-cost extraction."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bambu_hms  # noqa: E402
import bambu_preflight  # noqa: E402
import bambu_slice_gate  # noqa: E402


def test_hms_and_device_error_catalogs_stay_strictly_separate() -> None:
    # Raw MQTT integer pair attr=117440512 (0x07000000), code=131078 (0x00020006) -> 16-hex device_hms
    hms_item = bambu_hms.decode_hms_entry(117440512, 131078, hms_dir=Path("/nonexistent-hms"))
    assert hms_item["catalog"] == "device_hms"
    assert hms_item["raw_hex"] == "0700000000020006"
    assert hms_item["code"] == "HMS_0700_0000_0002_0006"
    assert hms_item["severity"] == "serious"
    assert hms_item["module"] == "AMS / Filament Feed"
    assert hms_item["catalog_match"] is False

    # 8-hex print_error "0700-8006" -> device_error with non-yank AMS overload runbook
    err_item = bambu_hms.decode_print_error("0700-8006", hms_dir=Path("/nonexistent-hms"))
    assert err_item is not None
    assert err_item["catalog"] == "device_error"
    assert err_item["raw_hex"] == "07008006"
    assert err_item["code"] == "0700-8006"
    assert err_item["catalog_match"] is True
    assert err_item["runbook_id"] == "ams_tangle_overload"
    assert any("NEVER" in s or "do NOT yank" in s for s in err_item["runbook_steps"])

    # Integer equivalent 0x07008006 decodes identically
    err_int = bambu_hms.decode_print_error(0x07008006, hms_dir=Path("/nonexistent-hms"))
    assert err_int is not None and err_int["raw_hex"] == "07008006"
    assert bambu_hms.decode_print_error(0) is None


def test_local_bambu_studio_hms_override_by_catalog(tmp_path: Path) -> None:
    local_file = tmp_path / "hms_en_test.json"
    local_file.write_text(
        json.dumps(
            {
                "data": {
                    "device_hms": {
                        "en": [{"ecode": "0700000000020006", "intro": "Local Studio HMS text for 0700_0000_0002_0006."}]
                    },
                    "device_error": {
                        "en": [{"ecode": "07008006", "intro": "Local Studio error text for 0700-8006."}]
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    hms_res = bambu_hms.decode_hms_entry(117440512, 131078, hms_dir=tmp_path)
    assert hms_res["source"] == "local_bambu_studio"
    assert hms_res["catalog_match"] is True
    assert "Local Studio HMS text" in hms_res["description"]

    err_res = bambu_hms.decode_print_error("0700-8006", hms_dir=tmp_path)
    assert err_res is not None
    assert err_res["source"] == "local_bambu_studio"
    assert "Local Studio error text" in err_res["description"]


def test_drying_plan_enforces_hardware_and_material_limits() -> None:
    pla_2pro = bambu_hms.plan_drying("PLA", "ams_2_pro")
    assert pla_2pro["supported"] is True
    assert 45 <= pla_2pro["recommended_temp_c"] <= 55
    assert pla_2pro["limited_by_unit_max"] is False

    pacf_2pro = bambu_hms.plan_drying("PA-CF", "ams_2_pro")
    assert pacf_2pro["supported"] is True
    assert pacf_2pro["recommended_temp_c"] == 65
    assert pacf_2pro["limited_by_unit_max"] is True

    pacf_ht = bambu_hms.plan_drying("PA-CF", "ams_ht")
    assert pacf_ht["supported"] is True
    assert pacf_ht["recommended_temp_c"] == 80
    assert pacf_ht["limited_by_unit_max"] is False

    lite = bambu_hms.plan_drying("PETG", "ams_lite")
    assert lite["supported"] is False
    assert lite["recommended_temp_c"] == 60


def test_preflight_status_decodes_string_print_error_hms_and_humidity_without_hijacking_runway() -> None:
    raw: Dict[str, Any] = {
        "state": "IDLE",
        "print_error": "0700-8006",
        "hms": [{"attr": 0x07000100, "code": 0x00020001}],
        "printer": {"model": "C12", "name": "Workshop P1S"},
        "ams": {
            "ams": {
                "ams": [
                    {
                        "id": "0",
                        "info": "3",
                        "humidity": "1",
                        "humidity_raw": "62",
                        "temp": "24.5",
                        "tray": [
                            {"id": "0", "tray_color": "FFFFFFFF", "tray_type": "PETG", "state": 11, "remain": 80, "tray_weight": "1000"},
                        ],
                    }
                ],
                "tray_exist_bits": "1",
                "tray_is_bbl_bits": "1",
            }
        },
    }
    norm = bambu_preflight.normalize_printer_status(raw)
    assert norm["printer"]["profile"] == "p1s"
    assert norm["print_error"] == 0x07008006
    assert norm["print_error_decoded"]["code"] == "0700-8006"
    assert norm["hms_telemetry_present"] is True
    assert len(norm["hms_alerts"]) == 1
    assert norm["ams_units"][0]["humidity_index"] == 1
    assert norm["ams_units"][0]["humidity_pct"] == 62.0
    assert norm["ams_units"][0]["temp_c"] == 24.5
    assert norm["ams_units"][0]["humidity_status"] == "warning"

    # Runway with sufficient grams MUST stay PROCEED (not UNKNOWN_RUNWAY); humidity & non-fatal alerts go to advisories
    rw = bambu_preflight.evaluate_runway({1: 50.0}, norm)
    assert rw["verdict"] == "PROCEED"
    assert rw["warnings"] == []
    assert any("PETG" in a for a in rw["advisories"])
    assert any("0700-8006" in a for a in rw["advisories"])

    # Missing humidity & HMS telemetry are explicitly distinguished from OK/empty
    minimal = {
        "state": "IDLE",
        "printer": {"model": "C12"},
        "ams": {
            "ams": {
                "ams": [{"id": "0", "info": "3", "tray": [{"id": "0", "tray_color": "FFFFFFFF", "tray_type": "PLA", "state": 11, "remain": 80, "tray_weight": "1000"}]}],
                "tray_exist_bits": "1",
            }
        },
    }
    norm_min = bambu_preflight.normalize_printer_status(minimal)
    assert norm_min["hms_telemetry_present"] is False
    assert norm_min["ams_units"][0]["humidity_status"] == "unknown"


def test_slice_gate_extracts_plate_objects_and_waste_cost(tmp_path: Path) -> None:
    arch = tmp_path / "sliced.gcode.3mf"
    plate_json = {
        "bbox_objects": [
            {"id": 41, "name": "hero", "bbox": [50.0, 40.0, 90.0, 80.0]},
            {"id": 42, "name": "badge", "bbox": [110.0, 40.0, 140.0, 70.0]},
            {"id": 1000, "name": "wipe_tower", "bbox": [162.0, 203.0, 190.0, 230.0]},
        ]
    }
    slice_info = (
        '<config><plate>'
        '<metadata key="index" value="1"/>'
        '<metadata key="prediction" value="1800"/>'
        '<metadata key="weight" value="10.0"/>'
        '<object identify_id="100" name="hero" skipped="false"/>'
        '<object identify_id="101" name="badge" skipped="false"/>'
        '<filament id="1" type="PLA" used_g="6.0"/>'
        '<filament id="2" type="PLA" used_g="4.0"/>'
        '</plate></config>'
    )
    gcode = "\n".join(
        [
            "; filament_density: 1.26,1.26",
            "; filament_diameter: 1.75,1.75",
            "M83",
            "; FEATURE: Outer wall",
            "G1 X10 Y10 E2000.0",
            "; FLUSH_START",
            "G1 E800.0",
            "; FLUSH_END",
            "; FEATURE: Prime tower",
            "G1 X170 Y210 E500.0",
        ]
    )
    with zipfile.ZipFile(arch, "w") as zf:
        zf.writestr("Metadata/plate_1.json", json.dumps(plate_json))
        zf.writestr("Metadata/slice_info.config", slice_info)
        zf.writestr("Metadata/plate_1.gcode", gcode)
        zf.writestr("Metadata/project_settings.config", json.dumps({"filament_cost": ["20.0", "25.0"]}))

    objs, notes = bambu_slice_gate._extract_plate_objects(arch, plate_index=1)
    assert notes == []
    assert len(objs) == 2
    assert objs[0]["identify_id"] == 100 and objs[0]["pick_id"] == 41 and objs[0]["bbox_status"] == "matched"
    assert objs[1]["identify_id"] == 101 and objs[1]["pick_id"] == 42

    wc = bambu_slice_gate._extract_waste_and_cost(arch, plate_index=1, total_weight_g=10.0)
    assert wc["waste_available"] is True
    assert wc["cost_available"] is True
    assert wc["flush_g"] > 0.0 and wc["prime_tower_g"] > 0.0
    assert wc["waste_g"] == round(wc["flush_g"] + wc["prime_tower_g"], 2)
    assert wc["model_g"] == round(10.0 - wc["waste_g"], 2)
    assert wc["estimated_filament_cost_usd"] == pytest.approx(0.22, abs=0.01)

    # Minimal archive without gcode or plate_1.json reports unavailable instead of guessing zero
    minimal_arch = tmp_path / "minimal.gcode.3mf"
    with zipfile.ZipFile(minimal_arch, "w") as zf:
        zf.writestr("Metadata/slice_info.config", slice_info)
    objs_min, _ = bambu_slice_gate._extract_plate_objects(minimal_arch, plate_index=1)
    assert len(objs_min) == 2 and objs_min[0]["bbox_status"] == "unavailable"
    wc_min = bambu_slice_gate._extract_waste_and_cost(minimal_arch, plate_index=1, total_weight_g=10.0)
    assert wc_min["waste_available"] is False and wc_min["waste_g"] is None


def test_hms_strict_hex_parsing_and_waste_retractions_and_cost_alignment(tmp_path: Path) -> None:
    # 8-digit leading-zero hex string must parse as hex 0700-8006, not decimal
    d_hex8 = bambu_hms.decode_code("07008006")
    assert d_hex8["catalog"] == "device_error" and d_hex8["code"] == "0700-8006"

    # Non-hex words containing a-f letters must be rejected rather than silently stripped
    with pytest.raises(ValueError):
        bambu_hms.decode_code("not-a-code")
    with pytest.raises(ValueError):
        bambu_hms.decode_hms_hex16("070000000002ZZZZ")

    # Retractions inside flush/tower must cancel unretractions, and slot-aligned filament_cost=0 must not shift slot 2
    arch = tmp_path / "retract_cost.gcode.3mf"
    slice_info = (
        '<config><plate>'
        '<metadata key="index" value="1"/>'
        '<metadata key="weight" value="10.0"/>'
        '<filament id="1" type="PLA" used_g="5.0"/>'
        '<filament id="2" type="PLA" used_g="5.0"/>'
        '</plate></config>'
    )
    gcode = "\n".join(
        [
            "; filament_density: 1.24,1.24",
            "; filament_diameter: 1.75,1.75",
            "M83",
            "T0",
            "; FEATURE: Outer wall",
            "G1 X10 Y10 E2000.0",
            "; FLUSH_START",
            "G1 E100.0",
            "G1 E-50.0",
            "G1 E50.0",
            "; FLUSH_END",
        ]
    )
    with zipfile.ZipFile(arch, "w") as zf:
        zf.writestr("Metadata/slice_info.config", slice_info)
        zf.writestr("Metadata/plate_1.gcode", gcode)
        zf.writestr("Metadata/project_settings.config", json.dumps({"filament_cost": ["0", "30.0"]}))

    wc = bambu_slice_gate._extract_waste_and_cost(arch, plate_index=1, total_weight_g=10.0)
    assert wc["waste_available"] is True
    # Net flush is 100mm (100 - 50 + 50), not 150mm (100 + 50)
    expected_100mm_g = round(bambu_preflight._mm_to_grams(100.0, 1.75, 1.24), 2)
    assert wc["flush_g"] == pytest.approx(expected_100mm_g, abs=0.01)
    # Slot 1 has cost 0 -> slot 1 is unpriced, so total cost must be unavailable rather than shifting slot 2's $30 onto slot 1
    assert wc["cost_available"] is False and wc["estimated_filament_cost_usd"] is None


def test_greptile_pr22_normalized_fatal_alerts_cli_and_reconciled_cost(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1. Normalized status from bambu_preflight preserves fatal HMS alerts in inspect-status and decode --status
    raw = {
        "state": "PAUSE",
        "print_error": 0,
        "hms": [{"attr": 0x03000100, "code": 0x00010001}],
        "printer": {"model": "P2S"},
        "ams": [],
    }
    norm = bambu_preflight.normalize_printer_status(raw)
    assert norm["hms_alerts"] and norm["hms_alerts"][0]["severity"] == "fatal"
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps(norm), encoding="utf-8")

    # Direct decode_status_errors and both CLI forms must keep the fatal alert
    decoded_norm = bambu_hms.decode_status_errors(norm)
    assert decoded_norm["hms_telemetry_present"] is True
    assert decoded_norm["has_fatal"] is True
    assert len(decoded_norm["hms_alerts"]) == 1

    assert bambu_hms.main(["inspect-status", "--status-file", str(status_file)]) == 0
    out_ins = json.loads(capsys.readouterr().out)
    assert out_ins["has_fatal"] is True and len(out_ins["hms_alerts"]) == 1

    assert bambu_hms.main(["decode", "--status", str(status_file)]) == 0
    out_dec = json.loads(capsys.readouterr().out)
    assert out_dec["has_fatal"] is True and len(out_dec["hms_alerts"]) == 1

    # 2. drying-plan --printer works and distinguishes enclosed vs open-frame printers
    assert bambu_hms.main(["drying-plan", "--material", "petg", "--ams-type", "ams", "--printer", "a1_mini"]) == 0
    dry_open = json.loads(capsys.readouterr().out)
    assert dry_open["printer"] == "a1_mini"
    assert dry_open["enclosed_bed_drying_supported"] is False

    assert bambu_hms.main(["drying-plan", "--material", "petg", "--ams-type", "ams_2_pro", "--printer", "p2s"]) == 0
    dry_p2s = json.loads(capsys.readouterr().out)
    assert dry_p2s["printer"] == "p2s"
    assert dry_p2s["enclosed_bed_drying_supported"] is True

    # 3. _extract_waste_and_cost uses reconciled slot grams rather than wrong raw slice_info grams,
    #    and marks cost unavailable when reconciliation cannot be trusted.
    arch = tmp_path / "reconciled.gcode.3mf"
    slice_info = (
        '<config><plate>'
        '<metadata key="index" value="1"/>'
        '<metadata key="weight" value="100.0"/>'
        '<filament id="1" type="PLA" used_g="90.0"/>'
        '<filament id="3" type="PLA" used_g="10.0"/>'
        '</plate></config>'
    )
    gcode = "\n".join(["; filament_density: 1.24,1.24,1.24", "; filament_diameter: 1.75,1.75,1.75", "M83", "G1 X10 Y10 E500.0"])
    with zipfile.ZipFile(arch, "w") as zf:
        zf.writestr("Metadata/slice_info.config", slice_info)
        zf.writestr("Metadata/plate_1.gcode", gcode)
        zf.writestr("Metadata/project_settings.config", json.dumps({"filament_cost": ["20.0", "20.0", "50.0"]}))

    # Reconciled grams put 20g in slot 1 ($20/kg = $0.40) and 80g in slot 3 ($50/kg = $4.00) -> $4.40 (not raw $2.30)
    wc_rec = bambu_slice_gate._extract_waste_and_cost(
        arch, plate_index=1, total_weight_g=100.0, reconciled_slot_grams={1: 20.0, 3: 80.0}, reconciled_trusted=True
    )
    assert wc_rec["cost_available"] is True
    assert wc_rec["cost_source"] == "reconciled_profile"
    assert wc_rec["estimated_filament_cost_usd"] == pytest.approx(4.40, abs=0.01)

    wc_untrusted = bambu_slice_gate._extract_waste_and_cost(
        arch, plate_index=1, total_weight_g=100.0, reconciled_slot_grams={1: 90.0, 3: 10.0}, reconciled_trusted=False
    )
    assert wc_untrusted["cost_available"] is False and wc_untrusted["estimated_filament_cost_usd"] is None


