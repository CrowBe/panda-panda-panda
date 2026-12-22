"""Offline workshop inspection and printer selection."""

import json

import pytest

import bambu_context
import bambu_measurements
import bambu_preflight
import bambu_printers
import bambu_spools


@pytest.fixture
def workshop(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PPP_HOME", str(tmp_path))
    monkeypatch.setattr(bambu_preflight, "_run_bambu_status", lambda *a, **kw: pytest.fail("unexpected LAN read"))

    def run(*args):
        rc = bambu_context.main(list(args))
        result = json.loads(capsys.readouterr().out)
        assert rc == 0, result
        return result

    return run


def test_offline_missing_empty_and_stock_provenance(workshop, tmp_path, monkeypatch):
    monkeypatch.setenv("PANDA_PRINTER", "p2s")
    monkeypatch.setenv("PANDA_NOZZLE", "0.4")
    initial = workshop("inspect")
    assert initial["target"] is None and initial["printers"] == []
    assert initial["status"]["source"] == "not_requested"
    assert not initial["spools"]["exists"] and initial["spools"]["updated"] is None
    assert not initial["hardware"]["exists"] and not list(tmp_path.iterdir())
    ledger = tmp_path / "spool_inventory.json"
    ledger.write_text('{"spools": []}')
    empty = workshop("inspect")["spools"]
    assert empty["exists"] and empty["spools"] == []
    ledger.write_text(json.dumps({"spools": [
        {"id": "bambu_10301", "remain_grams": 0, "remain_source": "manual"},
        {"id": "cream", "hex": "#FFEECC", "material": "PLA", "qty": 2},
        {"id": "bambu_10601", "last_seen_slots": ["A1"]},
    ]}))
    (tmp_path / "hardware_inventory.json").write_text(json.dumps({"parts": [
        {"id": "magnets_6x3", "arrives": "2000-01-01", "qty": 3},
        {"id": "bobble_springs_hngson_35x25", "cad_spec": {"socket_diameter_mm": 26.2}},
    ]}))
    before = {p: p.stat().st_mtime_ns for p in tmp_path.iterdir()}
    snapshot = workshop("inspect")
    assert before == {p: p.stat().st_mtime_ns for p in tmp_path.iterdir()}
    zero, cream, legacy = snapshot["spools"]["spools"]
    assert zero["remain_grams"] == 0 and zero["location"] == "empty"
    assert cream["remain_grams"] is None and cream["location"] == "shelf" and cream["qty"] == 2
    assert legacy["location"] == "unknown"
    order, spring = snapshot["hardware"]["parts"]
    assert order["delivery_due"] and order["status"] == "ordered" and order["qty"] == 3
    assert spring["qty"] is None and spring["status"] == "on_hand"
    assert spring["cad_spec"]["socket_diameter_mm"] == 26.2
    assert spring["cad_sources"]["socket_diameter_mm"] == "inventory_override"
    assert spring["cad_sources"]["height_mm"] == "catalog"
    assert "bambu_cli" in snapshot["tools"]["core"]


def test_matching_aliases_not_models_and_conflicting_observations(workshop, tmp_path, capsys, monkeypatch):
    left, right = [workshop("register", "--alias", name, "--printer", "a1_mini")["printer"]
                   for name in ("left", "right")]
    assert left["printer_id"] != right["printer_id"]
    workshop("select", "--alias", "right")
    assert bambu_spools.main(["add", "--code", "10301"]) == 0
    assert bambu_spools.main(["pin-slot", "--slot", "A1", "--id", "10301", "--printer-id", left["printer_id"]]) == 0
    capsys.readouterr()
    status = tmp_path / "status.json"
    status.write_text(json.dumps({"printer": {"model": "N1"}, "ams_slots": [{"present": True, "label": "A1"}]}))
    pinned = workshop("inspect", "--target", "left", "--status-file", str(status))
    assert pinned["spools"]["loaded_slots"][0]["resolution_source"] == "pinned"
    assert pinned["status"]["source"] == "file" and pinned["status"]["observed_at"] is None
    other = workshop("inspect", "--status-file", str(status))
    assert other["target"]["printer_id"] == right["printer_id"]
    assert not other["spools"]["loaded_slots"] and other["spools"]["unassigned_slots"][0]["label"] == "A1"
    raw = {"printer": {"model": "C12"}, "ams": {"ams": [{"humidity_raw": "78", "tray": [
        {"tray_color": "FFFFFFFF", "tray_type": "PETG", "state": 11},
    ]}]}, "print_error": "0700-8006"}
    monkeypatch.setattr(bambu_preflight, "resolve_bambu_cli", lambda override: "fake")
    monkeypatch.setattr(bambu_preflight, "_run_bambu_status", lambda *a, **kw: (0, json.dumps(raw), ""))
    conflict = workshop("inspect", "--live")
    assert conflict["target"]["profile"]["bed_mm"] == [180, 180, 180]
    assert conflict["status"]["observed_printer"] == "p1s" and conflict["status"]["observed_at"]
    assert conflict["reconciliation_required"] and not conflict["spools"]["loaded_slots"]
    assert conflict["status"]["ams_units"][0]["humidity_status"] == "warning"
    assert conflict["status"]["print_error_decoded"]["code"] == "0700-8006"


def test_saved_read_distinguishes_reported_and_verified_filament(workshop, tmp_path):
    workshop("register", "--alias", "desk", "--printer", "a1_mini")
    status = tmp_path / "status.json"
    status.write_text(json.dumps({
        "printer": {"model": "N1"}, "captured_at": "2025-01-01T00:00:00Z",
        "ams_units": [{"type": "ams_lite", "slots": [1, 2]}],
        "ams_slots": [
            {"present": True, "type": "PLA", "hex": "#FF9016", "rfid_verified": True, "remain_grams": 0},
            {"present": True, "type": "PLA", "hex": "#101010"},
        ],
    }))
    snapshot = workshop("inspect", "--target", "desk", "--status-file", str(status))
    verified, manual = snapshot["spools"]["loaded_slots"]
    assert verified["source"] == "file" and verified["observed_at"] == "2025-01-01T00:00:00Z"
    assert verified["remain_grams"] == 0 and verified["confidence"] == "verified"
    assert manual["resolution_source"] == "unverified_manual" and manual["confidence"] == "confirm"
    assert not snapshot["spools"]["spools"] and not (tmp_path / "spool_inventory.json").exists()
    assert snapshot["drying"][0]["enclosed_bed_drying_supported"] is False
    status.write_text(json.dumps({"printer": {"profile": "a1_mini"}, "ams_slots": [verified]}))
    unknown = workshop("inspect", "--target", "desk", "--status-file", str(status))
    assert unknown["status"]["observed_printer"] is None and unknown["reconciliation_required"]
    assert not unknown["spools"]["loaded_slots"]


def test_profiles_and_requested_nozzle_are_not_device_observations(workshop):
    profiles = {}
    for key in bambu_printers.PRINTERS:
        workshop("register", "--alias", key, "--printer", key)
        target = workshop("inspect", "--target", key)["target"]
        profiles[key] = target["profile"]
        assert target["nozzle_mm"] is None and "0.4" in profiles[key]["nozzle_sizes_mm"]
    assert len(profiles) == 11
    assert profiles["p1s"]["bed_exclude_zones"] == [[0, 0, 18, 28]]
    assert not profiles["a1_mini"]["enclosed"]
    assert profiles["h2d"]["all_nozzle_reach_mm"] == {
        "x_min": 25, "x_max": 325, "y_min": 0, "y_max": 320, "z_max": 320,
    }
    assert any("TPU" in n["unprintable_materials"] for n in profiles["h2c"]["nozzles"])


def test_project_measurements_and_calibration_scope(workshop, tmp_path):
    path = tmp_path / "measurements.json"
    bambu_measurements.record_measurement(path, "clearance", 0.2, "coupon", provisional=True)
    bambu_measurements.confirm_measurement(path, "clearance", 0.23, "H2C", "pla", 0.4,
                                           tmp_path / "data" / "tolerance_history.json")
    bambu_measurements.record_measurement(path, "puck", 43.1, "calipers")
    workshop("register", "--alias", "bench", "--printer", "h2c", "--nozzle", "0.4")
    workshop("register", "--alias", "other", "--printer", "p1s", "--nozzle", "0.4")
    workshop("register", "--alias", "fine", "--printer", "h2c", "--nozzle", "0.2")
    args = ["inspect", "--measurements", str(path)]
    pla = workshop(*args, "--target", "bench", "--material", "PLA")
    assert pla["fits"]["entries"][0]["confirmed_mm"] == 0.23
    assert pla["measurements"]["measurements"]["puck"]["how"] == "calipers"
    for target, material in [("bench", "PETG"), ("fine", "PLA"), ("other", "PLA")]:
        other = workshop(*args, "--target", target, "--material", material)
        assert other["fits"]["entries"] == []
        assert not other["measurements"]["measurements"]["clearance"]["applicable"]
