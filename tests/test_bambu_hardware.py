"""Unit tests for scripts/bambu_hardware.py."""

from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "bambu_hardware.py"


def run_cli(*args: str, env: dict | None = None) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    payload = json.loads(proc.stdout)
    return proc.returncode, payload


def test_catalog_lists_all_and_filters_by_category() -> None:
    rc, all_out = run_cli("catalog")
    assert rc == 0
    assert all_out["verdict"] == "OK"
    assert all_out["count"] >= 10
    ids = {item["id"] for item in all_out["catalog"]}
    assert {
        "mx_switch_outemu_blue",
        "magnets_6x3",
        "nfc_ntag215_25mm",
        "bearings_608_2rs",
        "led_lamp_kit_001_rgb",
        "bobble_springs_35x25",
        "pullback_motor_technic",
    } <= ids

    rc_mag, mag_out = run_cli("catalog", "--category", "magnetic")
    assert rc_mag == 0
    assert mag_out["count"] >= 2
    assert all(item["category"] == "magnetic" for item in mag_out["catalog"])


def test_inventory_missing_file_returns_empty_ok(tmp_path: Path) -> None:
    inv = tmp_path / "hardware_inventory.json"
    rc, out = run_cli("inventory", "--file", str(inv))
    assert rc == 0
    assert out["verdict"] == "OK"
    assert out["exists"] is False
    assert out["counts"] == {"total": 0, "on_hand": 0, "ordered": 0, "delivery_due": 0}
    assert out["parts"] == []


def test_add_update_mark_arrived_and_remove_lifecycle(tmp_path: Path) -> None:
    inv = tmp_path / "hardware_inventory.json"

    # Add catalog part as ordered with expected arrival date.
    rc, added = run_cli(
        "add",
        "--file",
        str(inv),
        "--id",
        "magnets_6x3",
        "--qty",
        "80",
        "--arrives",
        "2026-12-12",
        "--asin",
        "EXAMPLE001",
    )
    assert rc == 0
    assert added["action"] == "added"
    assert added["part"]["status"] == "ordered"
    assert added["part"]["cad_spec"]["pocket_diameter_mm"] == 6.2
    assert added["part"]["pause_at_layer"] is True

    # Add another ordered part arriving later.
    rc2, _ = run_cli(
        "add",
        "--file",
        str(inv),
        "--id",
        "pullback_motor_technic",
        "--qty",
        "4",
        "--arrives",
        "2026-12-14",
    )
    assert rc2 == 0

    # Check delivery_due evaluated against explicit --today.
    rc_inv, inv_out = run_cli("inventory", "--file", str(inv), "--today", "2026-12-12")
    assert rc_inv == 0
    assert inv_out["counts"]["ordered"] == 2
    assert inv_out["counts"]["delivery_due"] == 1
    assert inv_out["delivery_due_ids"] == ["magnets_6x3"]

    # Update qty on existing part without wiping asin or cad_spec.
    rc_upd, upd = run_cli(
        "add",
        "--file",
        str(inv),
        "--id",
        "magnets_6x3",
        "--qty",
        "100",
        "--cad-spec",
        '{"pocket_diameter_mm": 6.35}',
    )
    assert rc_upd == 0
    assert upd["action"] == "updated"
    assert upd["part"]["qty"] == 100
    assert upd["part"]["asin"] == "EXAMPLE001"
    assert upd["part"]["cad_spec"]["pocket_diameter_mm"] == 6.35
    assert upd["part"]["cad_spec"]["height_mm"] == 3.0

    # Mark due deliveries as arrived.
    rc_arr, arr = run_cli("mark-arrived", "--file", str(inv), "--all-due", "--today", "2026-12-12")
    assert rc_arr == 0
    assert arr["marked_on_hand"] == ["magnets_6x3"]

    rc_inv2, inv_out2 = run_cli("inventory", "--file", str(inv), "--status", "on_hand")
    assert rc_inv2 == 0
    assert [p["id"] for p in inv_out2["parts"]] == ["magnets_6x3"]

    # Remove part.
    rc_rm, rm = run_cli("remove", "--file", str(inv), "--id", "pullback_motor_technic")
    assert rc_rm == 0
    assert rm["removed_id"] == "pullback_motor_technic"

    rc_rm_missing, rm_err = run_cli("remove", "--file", str(inv), "--id", "does_not_exist")
    assert rc_rm_missing == 2
    assert rm_err["verdict"] == "ERROR"


def test_cad_spec_merges_inventory_overrides_and_resolves_aliases(tmp_path: Path) -> None:
    inv = tmp_path / "hardware_inventory.json"

    # Catalog lookup via alias when inventory does not exist yet.
    rc_cat, out_cat = run_cli("cad-spec", "--file", str(inv), "--id", "608")
    assert rc_cat == 0
    assert out_cat["source"] == "catalog"
    assert out_cat["id"] == "bearings_608_2rs"
    assert out_cat["cad_spec"]["press_fit_bore_mm"] == 22.15

    # Alias-matched custom inventory ID merges local override over catalog defaults.
    run_cli(
        "add",
        "--file",
        str(inv),
        "--id",
        "bobble_springs_hngson_35x25",
        "--qty",
        "10",
        "--status",
        "on_hand",
        "--cad-spec",
        '{"socket_diameter_mm": 26.2}',
    )
    rc_inv, out_inv = run_cli("cad-spec", "--file", str(inv), "--id", "bobble_spring")
    assert rc_inv == 0
    assert out_inv["source"] == "inventory"
    assert out_inv["id"] == "bobble_springs_hngson_35x25"
    assert out_inv["cad_spec"]["socket_diameter_mm"] == 26.2
    assert out_inv["cad_spec"]["height_mm"] == 34.8

    # Unknown ID returns clean JSON error.
    rc_bad, err_out = run_cli("cad-spec", "--file", str(inv), "--id", "flux_capacitor")
    assert rc_bad == 2
    assert err_out["verdict"] == "ERROR"


def test_suggest_empty_drawer_and_topic_ranking(tmp_path: Path) -> None:
    inv = tmp_path / "hardware_inventory.json"

    # Empty drawer returns starter kit recommendations.
    rc_empty, empty_out = run_cli("suggest", "--file", str(inv))
    assert rc_empty == 0
    assert empty_out["count"] == 0
    assert len(empty_out["recommended_starter_kit"]) == 5

    # Populate drawer with on_hand + ordered items (including a false-substring trap "Lucario").
    run_cli("add", "--file", str(inv), "--id", "magnets_6x3", "--status", "on_hand")
    run_cli("add", "--file", str(inv), "--id", "bearings_608_2rs", "--status", "on_hand")
    run_cli(
        "add",
        "--file",
        str(inv),
        "--id",
        "nfc_ntag215_25mm",
        "--status",
        "on_hand",
        "--idea",
        "Tap-to-play Lucario base",
    )
    run_cli("add", "--file", str(inv), "--id", "pullback_motor_technic", "--arrives", "2026-12-14")

    # Topic "car" without --include-ordered returns bearings (on_hand) only and ignores "Lucario".
    rc_car, car_out = run_cli("suggest", "--file", str(inv), "--topic", "car")
    assert rc_car == 0
    assert [s["id"] for s in car_out["suggestions"]] == ["bearings_608_2rs"]

    # With --include-ordered, pullback motor also surfaces with ready_now=False.
    rc_car_all, car_all = run_cli("suggest", "--file", str(inv), "--topic", "car", "--include-ordered")
    assert rc_car_all == 0
    ids = [s["id"] for s in car_all["suggestions"]]
    assert "pullback_motor_technic" in ids
    assert "bearings_608_2rs" in ids
    pb = next(s for s in car_all["suggestions"] if s["id"] == "pullback_motor_technic")
    assert pb["ready_now"] is False

    rc_plural, plural = run_cli("suggest", "--file", str(inv), "--topic", "cars", "--include-ordered")
    assert rc_plural == 0
    assert [s["id"] for s in plural["suggestions"]] == ids


@pytest.mark.parametrize("diameter", [6, 8])
def test_magnet_pocket_matches_measurements(tmp_path: Path, diameter: int) -> None:
    key = f"magnet_{diameter}x3"
    lookup = subprocess.check_output(
        [sys.executable, str(SCRIPT.with_name("bambu_measurements.py")), "lookup", "--category", "hardware", "--key", key],
        text=True,
    )
    measured = json.loads(lookup)["spec"]
    rc, out = run_cli("cad-spec", "--file", str(tmp_path / "parts.json"), "--id", key)
    assert rc == 0
    spec = out["cad_spec"]
    assert spec["pocket_diameter_mm"] == measured["press_dia_mm"]
    assert spec["pocket_depth_mm"] == 3.15
    assert spec["embed_cover_mm"] == measured["embed_cover_mm"] == 0.6
    assert spec["min_wall_mm"] == measured["min_wall_mm"]
    assert "pause_cover_layers" not in spec


def test_overlapping_drawer_edits_keep_all_additions(tmp_path: Path) -> None:
    inv = tmp_path / "drawer" / "hardware_inventory.json"
    ids = [f"custom_{i}" for i in range(16)]

    def add(part_id: str) -> None:
        rc, out = run_cli("add", "--file", str(inv), "--id", part_id, "--name", part_id)
        assert rc == 0 and out["action"] == "added"

    with ThreadPoolExecutor(max_workers=8) as workers:
        list(workers.map(add, ids))
    assert sorted(p["id"] for p in json.loads(inv.read_text())["parts"]) == sorted(ids)


def test_alias_edits_preserve_overrides_and_arrival_history(tmp_path: Path) -> None:
    inv = tmp_path / "parts.json"
    file = ("--file", str(inv))
    override = {"pocket_diameter_mm": 6.25}
    assert run_cli("add", *file, "--id", "magnet_6x3", "--cad-spec", json.dumps(override))[0] == 0
    rc, changed = run_cli("add", *file, "--id", "magnets_6x3", "--arrives", "2026-01-12")
    assert rc == 0 and changed["action"] == "updated"
    assert changed["part"]["status"] == "ordered"
    assert changed["part"]["cad_spec"]["embed_cover_mm"] == 0.6
    assert [p["cad_spec"] for p in json.loads(inv.read_text())["parts"]] == [override]

    before = inv.read_bytes()
    assert run_cli("mark-arrived", *file, "--id", "missing", "--all-due")[0] == 2
    assert inv.read_bytes() == before
    for day in ("2026-01-12", "2026-01-14"):
        assert run_cli("mark-arrived", *file, "--id", "magnets_6x3", "--today", day)[0] == 0
    assert json.loads(inv.read_text())["parts"][0]["arrived_on"] == "2026-01-12"
    assert run_cli("remove", *file, "--id", "magnets_6x3")[1]["removed_id"] == "magnet_6x3"
    assert json.loads(inv.read_text())["parts"] == []


@pytest.mark.parametrize("entry", [None, {"id": "bad", "cad_spec": 1}, {"id": "bad", "status": "unknown"}])
def test_malformed_parts_reject_writes(tmp_path: Path, entry: object) -> None:
    inv = tmp_path / "parts.json"
    original = json.dumps({"parts": [entry]})
    inv.write_text(original)
    rc, result = run_cli("add", "--file", str(inv), "--id", "608")
    assert rc == 2 and result["verdict"] == "ERROR"
    assert inv.read_text() == original


def test_validation_errors_and_malformed_json(tmp_path: Path) -> None:
    inv = tmp_path / "hardware_inventory.json"

    # Custom part without --name is rejected.
    rc_name, out_name = run_cli("add", "--file", str(inv), "--id", "custom_servo_sg90")
    assert rc_name == 2
    assert out_name["verdict"] == "ERROR"

    # Non-positive qty is rejected.
    rc_qty, out_qty = run_cli("add", "--file", str(inv), "--id", "magnets_6x3", "--qty", "0")
    assert rc_qty == 2
    assert out_qty["verdict"] == "ERROR"

    # Bad ISO date is rejected.
    rc_date, out_date = run_cli("add", "--file", str(inv), "--id", "magnets_6x3", "--arrives", "tomorrow")
    assert rc_date == 2
    assert out_date["verdict"] == "ERROR"

    # Malformed inventory file returns error instead of overwriting.
    inv.write_text("{bad json", encoding="utf-8")
    rc_bad, out_bad = run_cli("inventory", "--file", str(inv))
    assert rc_bad == 2
    assert out_bad["verdict"] == "ERROR"


def test_windup_walker_catalog_measurements_and_inventory_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys as _sys
    scripts_dir = str(SCRIPT.parent)
    if scripts_dir not in _sys.path:
        _sys.path.insert(0, scripts_dir)
    import bambu_hardware  # noqa: E402

    # Measurements CLI exposes verified jarbins reference profile under `spec`
    lookup = subprocess.check_output(
        [sys.executable, str(SCRIPT.with_name("bambu_measurements.py")), "lookup", "--category", "hardware", "--key", "windup_walking_small"],
        text=True,
    )
    measured = json.loads(lookup)["spec"]
    assert measured["key_axis_when_face_neg_y"] == "-X"
    assert measured["max_shell_weight_g"] == 20.0
    assert measured["max_shell_height_mm"] == 52.0

    # Inventory-first resolver honors $PPP_HOME overrides while falling back to catalog defaults
    monkeypatch.setenv("PPP_HOME", str(tmp_path))
    cat_res = bambu_hardware.resolve_hardware_spec("windup_walking_small")
    assert cat_res["source"] == "catalog"
    assert cat_res["cad_spec"]["key_axis_when_face_neg_y"] == "-X"
    assert cat_res["cad_spec"]["max_shell_weight_g"] == 20.0
    assert cat_res["cad_spec"]["max_shell_height_mm"] == 52.0

    inv = tmp_path / "hardware_inventory.json"
    rc, _ = run_cli(
        "add",
        "--file",
        str(inv),
        "--id",
        "windup_walking_small",
        "--cad-spec",
        json.dumps({"max_shell_weight_g": 18.5, "max_shell_height_mm": 48.0}),
    )
    assert rc == 0
    inv_res = bambu_hardware.resolve_hardware_spec("windup_walking_small")
    assert inv_res["source"] == "inventory"
    assert inv_res["cad_spec"]["max_shell_weight_g"] == 18.5
    assert inv_res["cad_spec"]["max_shell_height_mm"] == 48.0
    assert inv_res["cad_spec"]["key_axis_when_face_neg_y"] == "-X"
