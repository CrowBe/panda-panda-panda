"""Unit tests for scripts/bambu_hardware.py."""

from __future__ import annotations

import json
import subprocess
import sys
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
        "B0FMP58G7B",
    )
    assert rc == 0
    assert added["action"] == "added"
    assert added["part"]["status"] == "ordered"
    assert added["part"]["cad_spec"]["pocket_diameter_mm"] == 6.3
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
    assert upd["part"]["asin"] == "B0FMP58G7B"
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
