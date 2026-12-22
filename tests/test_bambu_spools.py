"""Unit tests for pure-stdlib bambu_spools.py filament shelf inventory & swap planner."""

from __future__ import annotations

import json
import shutil
import sys
import threading
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bambu_spools  # noqa: E402


def _run_cli(argv: List[str], capsys: pytest.CaptureFixture[str]) -> Tuple[int, Dict[str, Any]]:
    rc = bambu_spools.main(argv)
    out = capsys.readouterr().out.strip()
    return rc, json.loads(out)


def _write_ams_status(path: Path, slots: List[Dict[str, Any]]) -> Path:
    path.write_text(json.dumps({"state": "IDLE", "ams_slots": slots}, indent=2), encoding="utf-8")
    return path


def test_catalog_lists_bambu_codes_and_filters(capsys: pytest.CaptureFixture[str]) -> None:
    rc, all_res = _run_cli(["catalog"], capsys)
    assert rc == 0
    assert all_res["verdict"] == "OK"
    assert all_res["count"] >= 20
    codes = {item["code"] for item in all_res["catalog"]}
    assert {"10100", "10200", "10301", "10402", "10501", "10601"} <= codes

    rc2, green_res = _run_cli(["catalog", "--search", "green"], capsys)
    assert rc2 == 0
    assert green_res["count"] >= 3
    assert any(item["code"] == "10501" and item["name"] == "Bambu Green" for item in green_res["catalog"])

    rc3, matte_res = _run_cli(["catalog", "--material", "Matte"], capsys)
    assert rc3 == 0
    assert matte_res["count"] >= 5
    assert all("matte" in item["material"].lower() for item in matte_res["catalog"])


def test_inventory_missing_file_returns_empty_ok(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    inv = tmp_path / "spool_inventory.json"
    rc, res = _run_cli(["inventory", "--file", str(inv)], capsys)
    assert rc == 0
    assert res["verdict"] == "OK"
    assert res["exists"] is False
    assert res["counts"]["total"] == 0
    assert res["spools"] == []


def test_printer_scoped_bay_memory_and_legacy_locations(tmp_path, capsys):
    inv = tmp_path / "spools.json"
    legacy = {"A1": {"spool_id": "bambu_10301", "pinned": True}}
    inv.write_text(json.dumps({"bay_state": legacy, "spools": [
        {"id": "bambu_10301", "last_seen_slots": ["A1"]},
    ]}))
    rfid = _write_ams_status(tmp_path / "rfid.json", [
        {"label": "A1", "present": True, "rfid_verified": True, "type": "PLA", "hex": "#0A2989"},
    ])
    blank = _write_ams_status(tmp_path / "blank.json", [{"label": "A1", "present": True}])

    def run(command, printer_id, *args):
        rc, result = _run_cli([command, "--file", str(inv), "--printer-id", printer_id, *args], capsys)
        assert rc == 0, result
        return result

    run("sync-ams", "first", "--ams-status", str(rfid))
    saved = json.loads(inv.read_text())
    assert saved["bay_state"] == legacy
    assert saved["spools"][0]["last_seen_slots"] == ["A1"]
    assert run("inventory", "first", "--ams-status", str(blank))["loaded_slots"][0]["resolution_source"] == "bay_memory"
    palette = run("palette", "second", "--ams-status", str(blank))
    assert not palette["loaded_slots"] and not palette["shelf_spools"]
    assert "bambu_10301" in palette["unknown_location_ids"]
    plan = run("plan-swaps", "second", "--ams-status", str(blank), "--colors", "10301")
    assert not plan["ready_without_swaps"] and "bambu_10301" in plan["unknown_location_ids"]
    manual = _write_ams_status(tmp_path / "manual.json", [
        {"label": "A1", "present": True, "type": "PLA", "hex": "#0A2989"},
    ])
    assert not run("plan-swaps", "second", "--ams-status", str(manual), "--colors", "10601")["ready_without_swaps"]
    assert run("sync-ams", "second", "--ams-status", str(manual))["synced_slots"] == 0
    run("pin-slot", "second", "--slot", "A1", "--id", "10301")
    assert run("plan-swaps", "second", "--ams-status", str(blank), "--colors", "10301")["ready_without_swaps"]
    assert run("inventory", "first", "--ams-status", str(blank))["loaded_slots"][0]["spool_id"] != "bambu_10301"


def test_add_update_ordered_mark_arrived_empty_and_remove_lifecycle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inv = tmp_path / "spool_inventory.json"

    # 1. Add by official Bambu 5-digit code auto-fills name, hex, material, brand
    rc, add_green = _run_cli(["add", "--file", str(inv), "--code", "10501", "--qty", "1"], capsys)
    assert rc == 0
    assert add_green["action"] == "added"
    assert add_green["spool"]["id"] == "bambu_10501"
    assert add_green["spool"]["name"] == "Bambu Green"
    assert add_green["spool"]["hex"] == "#00AE42"
    assert add_green["spool"]["material"] == "PLA Basic"
    assert add_green["spool"]["status"] == "on_hand"

    # 2. Add custom third-party spool with explicit hex
    rc, add_custom = _run_cli(
        [
            "add", "--file", str(inv),
            "--id", "polymaker_olive",
            "--name", "Olive Green",
            "--hex", "556b2f",
            "--material", "PLA Matte",
            "--brand", "Polymaker",
            "--remain-grams", "750",
        ],
        capsys,
    )
    assert rc == 0
    assert add_custom["spool"]["hex"] == "#556B2F"
    assert add_custom["spool"]["remain_grams"] == 750.0

    # 3. Add ordered spool with expected delivery date -> stays ordered even past due date
    rc, add_ord = _run_cli(
        ["add", "--file", str(inv), "--code", "10401", "--status", "ordered", "--arrives", "2026-12-10"],
        capsys,
    )
    assert rc == 0
    assert add_ord["spool"]["status"] == "ordered"

    rc, inv_due = _run_cli(["inventory", "--file", str(inv), "--today", "2026-12-13"], capsys)
    assert rc == 0
    assert inv_due["counts"]["on_hand"] == 2
    assert inv_due["counts"]["ordered"] == 1
    assert inv_due["delivery_due_ids"] == ["bambu_10401"]

    # 4. Mark arrived explicitly
    rc, arr = _run_cli(["mark-arrived", "--file", str(inv), "--all-due", "--today", "2026-12-13"], capsys)
    assert rc == 0
    assert arr["marked_on_hand"] == ["bambu_10401"]

    # 5. Qty 0 without explicit status marks empty cleanly
    rc, emp = _run_cli(["add", "--file", str(inv), "--id", "polymaker_olive", "--qty", "0"], capsys)
    assert rc == 0
    assert emp["spool"]["status"] == "empty"
    assert emp["spool"]["remain_grams"] == 0.0

    # 6. Remove spool by code
    rc, rm = _run_cli(["remove", "--file", str(inv), "--id", "10401"], capsys)
    assert rc == 0
    assert rm["removed_id"] == "bambu_10401"


def test_sync_ams_palette_and_minimum_swap_planner(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    inv = tmp_path / "spool_inventory.json"
    # Pre-populate shelf spools (Green, Pumpkin Orange, Sunflower Yellow) + ordered Purple
    for code in ("10501", "10301", "10402"):
        rc, _ = _run_cli(["add", "--file", str(inv), "--code", code], capsys)
        assert rc == 0
    rc, _ = _run_cli(["add", "--file", str(inv), "--code", "10700", "--status", "ordered", "--arrives", "2026-12-20"], capsys)
    assert rc == 0

    ams_json = _write_ams_status(
        tmp_path / "status.json",
        [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": 690.0, "remain_unknown": False},
            {"slot": 2, "label": "A2", "present": True, "hex": "#C12E1F", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": 920.0, "remain_unknown": False},
            {"slot": 3, "label": "A3", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": None, "remain_unknown": True},
            {"slot": 4, "label": "A4", "present": True, "hex": "#6F5034", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": None, "remain_unknown": True},
        ],
    )

    # Sync live AMS -> auto-adds A1-A4 while preserving shelf spools!
    rc, sync_res = _run_cli(["sync-ams", "--file", str(inv), "--ams-status", str(ams_json)], capsys)
    assert rc == 0
    assert sync_res["synced_slots"] == 4
    assert {"bambu_10100", "bambu_10200", "bambu_10601", "bambu_10801"} <= set(sync_res["added_ids"])

    # Palette shows 4 loaded + 3 shelf + 1 ordered (only when --include-ordered)
    rc, pal = _run_cli(["palette", "--file", str(inv), "--ams-status", str(ams_json), "--include-ordered"], capsys)
    assert rc == 0
    assert pal["counts"]["loaded"] == 4
    assert pal["counts"]["shelf"] == 3
    assert pal["counts"]["ordered"] == 1
    assert pal["counts"]["total_on_hand_colors"] == 7
    shelf_ids = {s["id"] for s in pal["shelf_spools"]}
    assert shelf_ids == {"bambu_10501", "bambu_10301", "bambu_10402"}

    # Plan swaps for King Crunch (Jade White + Red + Bambu Green + Pumpkin Orange)
    rc, plan = _run_cli(
        ["plan-swaps", "--file", str(inv), "--ams-status", str(ams_json), "--colors", "Jade White,Red,Bambu Green,Pumpkin Orange"],
        capsys,
    )
    assert rc == 0
    assert plan["can_print_with_owned_spools"] is True
    assert plan["fits_ams_slots"] is True
    assert plan["ready_without_swaps"] is False
    assert plan["swap_count"] == 2
    assert {k["slot"] for k in plan["keep_slots"]} == {"A1", "A2"}
    assert {s["slot"] for s in plan["swaps"]} == {"A3", "A4"}
    assert plan["missing_colors"] == []

    # Plan swaps with already-loaded colors -> 0 swaps needed
    rc, ready = _run_cli(
        ["plan-swaps", "--file", str(inv), "--ams-status", str(ams_json), "--colors", "White,Red,Blue"],
        capsys,
    )
    assert rc == 0
    assert ready["ready_without_swaps"] is True
    assert ready["swap_count"] == 0

    # Ordered-only color (Purple) is NOT on hand yet -> reported in missing_colors
    rc, miss = _run_cli(
        ["plan-swaps", "--file", str(inv), "--ams-status", str(ams_json), "--colors", "White,Purple"],
        capsys,
    )
    assert rc == 0
    assert miss["can_print_with_owned_spools"] is False
    assert miss["missing_colors"] == ["Purple"]

    # Requesting 5 distinct owned colors on a 4-slot AMS flags fits_ams_slots=False and overflow_colors
    rc, over = _run_cli(
        ["plan-swaps", "--file", str(inv), "--ams-status", str(ams_json), "--slots", "4", "--colors", "Jade White,Red,Blue,Bambu Green,Pumpkin Orange"],
        capsys,
    )
    assert rc == 0
    assert over["fits_ams_slots"] is False
    assert len(over["overflow_colors"]) == 1

    # Dual-AMS H2D (--slots 8) allocates B1 for the 5th color cleanly
    rc, h2d_plan = _run_cli(
        ["plan-swaps", "--file", str(inv), "--ams-status", str(ams_json), "--slots", "8", "--colors", "Jade White,Red,Blue,Cocoa Brown,Bambu Green"],
        capsys,
    )
    assert rc == 0
    assert h2d_plan["fits_ams_slots"] is True
    assert h2d_plan["swap_count"] == 1
    assert h2d_plan["swaps"][0]["slot"] == "B1"


def test_plan_swaps_works_before_first_sync_and_duplicate_ams_slots(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inv = tmp_path / "spool_inventory.json"
    ams_json = _write_ams_status(
        tmp_path / "status_dup.json",
        [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": 500.0, "remain_unknown": False},
            {"slot": 2, "label": "A2", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": 800.0, "remain_unknown": False},
        ],
    )
    # Works even before inventory file exists!
    rc, plan = _run_cli(["plan-swaps", "--file", str(inv), "--ams-status", str(ams_json), "--colors", "Jade White"], capsys)
    assert rc == 0
    assert plan["ready_without_swaps"] is True
    assert plan["keep_slots"][0]["slot"] == "A1"

    # Syncing duplicate same-color slots records both A1 and A2 in last_seen_slots
    rc, _ = _run_cli(["sync-ams", "--file", str(inv), "--ams-status", str(ams_json)], capsys)
    assert rc == 0
    raw = json.loads(inv.read_text(encoding="utf-8"))
    assert raw["spools"][0]["last_seen_slots"] == ["A1", "A2"]


def test_validation_errors_and_overlapping_writes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    inv = tmp_path / "spool_inventory.json"

    # Missing hex for custom spool
    rc, err = _run_cli(["add", "--file", str(inv), "--id", "my_custom_filament"], capsys)
    assert rc == 2 and err["verdict"] == "ERROR"

    # Invalid hex
    rc, _ = _run_cli(["add", "--file", str(inv), "--id", "bad_hex", "--hex", "#ZZZZZZ"], capsys)
    assert rc == 2

    # on_hand with qty 0
    rc, _ = _run_cli(["add", "--file", str(inv), "--code", "10501", "--status", "on_hand", "--qty", "0"], capsys)
    assert rc == 2

    # Invalid ISO date
    rc, _ = _run_cli(["add", "--file", str(inv), "--code", "10501", "--arrives", "12/13/2026"], capsys)
    assert rc == 2

    # Invalid slots
    rc, _ = _run_cli(["palette", "--file", str(inv), "--slots", "0"], capsys)
    assert rc == 2

    # Corrupt JSON fails cleanly
    inv.write_text("{not json", encoding="utf-8")
    rc, _ = _run_cli(["inventory", "--file", str(inv)], capsys)
    assert rc == 2
    inv.unlink()

    # Concurrent overlapping adds preserve every spool via sidecar lock
    codes = ["10100", "10200", "10301", "10402", "10501", "10601"]
    errors: List[BaseException] = []

    def worker(code: str) -> None:
        try:
            args = bambu_spools.build_parser().parse_args(["add", "--file", str(inv), "--code", code])
            bambu_spools.cmd_add(args)
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(c,)) for c in codes]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    saved = json.loads(inv.read_text(encoding="utf-8"))
    assert {sp["code"] for sp in saved["spools"]} == set(codes)


def test_greptile_regressions_slug_id_material_isolation_unassigned_and_empty_bays(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inv = tmp_path / "spool_inventory.json"

    # 1. Repeated hyphenated --id updates the single slugified record instead of writing duplicates
    rc1, r1 = _run_cli(["add", "--file", str(inv), "--id", "my-spool", "--hex", "#123456", "--qty", "1"], capsys)
    rc2, r2 = _run_cli(["add", "--file", str(inv), "--id", "my-spool", "--hex", "#123456", "--qty", "2"], capsys)
    assert rc1 == 0 and r1["action"] == "added" and r1["spool"]["id"] == "my_spool"
    assert rc2 == 0 and r2["action"] == "updated" and r2["spool"]["id"] == "my_spool" and r2["spool"]["qty"] == 2
    rc_inv, inv_check = _run_cli(["inventory", "--file", str(inv)], capsys)
    assert rc_inv == 0 and inv_check["counts"]["total"] == 1

    # 2. Different sub-materials sharing #FFFFFF (PLA Basic Jade White vs PLA Matte Ivory White) NEVER merge
    inv_mat = tmp_path / "mat_inv.json"
    rc, _ = _run_cli(["add", "--file", str(inv_mat), "--code", "10100"], capsys)
    assert rc == 0
    ams_matte = _write_ams_status(
        tmp_path / "ams_matte.json",
        [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Matte", "rfid_verified": True, "remain_grams": 850.0, "remain_unknown": False},
            {"slot": 2, "label": "A2", "present": False},
            {"slot": 3, "label": "A3", "present": False},
            {"slot": 4, "label": "A4", "present": False},
        ],
    )
    rc, sync_m = _run_cli(["sync-ams", "--file", str(inv_mat), "--ams-status", str(ams_matte)], capsys)
    assert rc == 0
    assert sync_m["added_ids"] == ["bambu_11100"]
    assert sync_m["updated_ids"] == []
    # Requesting PLA Basic Jade White (10100) must NOT keep PLA Matte Ivory White in A1; it loads into empty A2!
    rc, plan_m = _run_cli(["plan-swaps", "--file", str(inv_mat), "--ams-status", str(ams_matte), "--colors", "10100"], capsys)
    assert rc == 0
    assert plan_m["keep_slots"] == []
    assert plan_m["swap_count"] == 1
    assert plan_m["swaps"][0]["slot"] == "A2"
    assert plan_m["swaps"][0]["unload"] is None
    assert plan_m["swaps"][0]["load_spool_id"] == "bambu_10100"

    # 3. needs_manual_assignment=True seated spool with #000000 is NEVER saved as confirmed Black
    inv_un = tmp_path / "unassigned_inv.json"
    ams_un = _write_ams_status(
        tmp_path / "ams_unassigned.json",
        [
            {"slot": 1, "label": "A1", "present": True, "hex": "#000000", "type": "", "sub_brand": "", "rfid_verified": False, "needs_manual_assignment": True},
            {"slot": 2, "label": "A2", "present": False},
            {"slot": 3, "label": "A3", "present": False},
            {"slot": 4, "label": "A4", "present": False},
        ],
    )
    rc, sync_u = _run_cli(["sync-ams", "--file", str(inv_un), "--ams-status", str(ams_un)], capsys)
    assert rc == 0
    assert sync_u["synced_slots"] == 0
    assert sync_u["skipped_unassigned_slots"] == 1
    assert sync_u["added_ids"] == []
    assert len(sync_u["unassigned_slots"]) == 1 and sync_u["unassigned_slots"][0]["label"] == "A1"
    rc, plan_u = _run_cli(["plan-swaps", "--file", str(inv_un), "--ams-status", str(ams_un), "--colors", "Black"], capsys)
    assert rc == 0
    assert plan_u["ready_without_swaps"] is False
    assert plan_u["missing_colors"] == ["Black"]

    # 4. Empty bays (A2-A4) are preferred over unloading occupied Red in A1
    inv_emp = tmp_path / "empty_bays_inv.json"
    rc, _ = _run_cli(["add", "--file", str(inv_emp), "--code", "10501"], capsys)
    assert rc == 0
    ams_one = _write_ams_status(
        tmp_path / "ams_one.json",
        [
            {"slot": 1, "label": "A1", "present": True, "hex": "#C12E1F", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True},
            {"slot": 2, "label": "A2", "present": False},
            {"slot": 3, "label": "A3", "present": False},
            {"slot": 4, "label": "A4", "present": False},
        ],
    )
    rc, plan_e = _run_cli(["plan-swaps", "--file", str(inv_emp), "--ams-status", str(ams_one), "--colors", "Bambu Green"], capsys)
    assert rc == 0
    assert plan_e["swap_count"] == 1
    assert plan_e["swaps"][0]["slot"] == "A2"
    assert plan_e["swaps"][0]["unload"] is None


def test_low_spool_tracking_reorder_list_and_log_usage_from_3mf(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import zipfile

    inv = tmp_path / "low_inv.json"
    # Jade White: qty 2, active 150g + 1000g backup = 1150g total -> ok (NOT low!)
    rc, _ = _run_cli(["add", "--file", str(inv), "--code", "10100", "--qty", "2", "--remain-grams", "150"], capsys)
    assert rc == 0
    # Red: qty 1, 180g -> low (<= 200g)
    rc, _ = _run_cli(["add", "--file", str(inv), "--code", "10200", "--qty", "1", "--remain-grams", "180"], capsys)
    assert rc == 0
    # Blue: qty 1, 65g -> critical (<= 100g), AND already has an ordered replacement
    rc, _ = _run_cli(["add", "--file", str(inv), "--code", "10601", "--qty", "1", "--remain-grams", "65"], capsys)
    assert rc == 0
    rc, _ = _run_cli(
        ["add", "--file", str(inv), "--id", "blue_reorder", "--code", "10601", "--status", "ordered", "--arrives", "2026-12-20"],
        capsys,
    )
    assert rc == 0
    # Bambu Green: qty 1, unknown remain_grams -> unknown bucket
    rc, _ = _run_cli(["add", "--file", str(inv), "--code", "10501", "--qty", "1"], capsys)
    assert rc == 0

    rc, low_res = _run_cli(["low", "--file", str(inv)], capsys)
    assert rc == 0
    assert low_res["counts"]["ok"] == 1
    assert low_res["healthy_spools"][0]["id"] == "bambu_10100"
    assert low_res["healthy_spools"][0]["total_remain_grams"] == 1150.0
    assert [s["id"] for s in low_res["low_spools"]] == ["bambu_10200"]
    assert [s["id"] for s in low_res["critical_spools"]] == ["bambu_10601"]
    assert [s["id"] for s in low_res["unknown_spools"]] == ["bambu_10501"]
    # Blue is already ordered so reorder_list only asks to buy Red!
    assert [s["id"] for s in low_res["reorder_list"]] == ["bambu_10200"]
    assert low_res["already_ordered_low_ids"] == ["bambu_10601"]

    # Manual log-usage rolls over qty=2 Jade White cleanly when active spool drops past 0
    rc, u1 = _run_cli(["log-usage", "--file", str(inv), "--id", "10100", "--grams", "200"], capsys)
    assert rc == 0
    assert u1["deducted"][0]["before_total_grams"] == 1150.0
    assert u1["deducted"][0]["after_total_grams"] == 950.0
    assert u1["deducted"][0]["qty"] == 1
    assert u1["deducted"][0]["remain_grams"] == 950.0

    # Manual log-usage on unknown spool fails cleanly without --assume-full, succeeds with --assume-full
    rc_err, _ = _run_cli(["log-usage", "--file", str(inv), "--id", "10501", "--grams", "50"], capsys)
    assert rc_err == 2
    rc_ok, u2 = _run_cli(["log-usage", "--file", str(inv), "--id", "10501", "--grams", "850", "--assume-full"], capsys)
    assert rc_ok == 0
    assert u2["deducted"][0]["after_total_grams"] == 150.0
    assert u2["deducted"][0]["level"] == "low"
    assert "bambu_10501" in u2["low_spool_ids"]

    # Automatic log-usage from a sliced .gcode.3mf deducts matching spools and marks empty at 0g
    sliced = tmp_path / "plate.gcode.3mf"
    with zipfile.ZipFile(sliced, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                "<config><plate>"
                '<filament id="1" type="PLA" color="#C12E1F" used_g="185.0"/>'
                '<filament id="2" type="PLA" color="#00AE42" used_g="40.0"/>'
                "</plate></config>"
            ),
        )
    # Dry-run previews without saving
    rc_dry, dry_res = _run_cli(["log-usage", "--file", str(inv), "--from-3mf", str(sliced), "--dry-run"], capsys)
    assert rc_dry == 0 and dry_res["dry_run"] is True
    assert len(dry_res["deducted"]) == 2
    assert dry_res["deducted"][0]["status"] == "empty"
    # Confirm inventory unchanged after dry-run
    rc_chk, chk = _run_cli(["low", "--file", str(inv)], capsys)
    assert rc_chk == 0 and any(s["id"] == "bambu_10200" and s["total_remain_grams"] == 180.0 for s in chk["low_spools"])

    # Real run persists empty Red and 110g Bambu Green
    rc_real, real_res = _run_cli(["log-usage", "--file", str(inv), "--from-3mf", str(sliced)], capsys)
    assert rc_real == 0
    by_id = {d["spool_id"]: d for d in real_res["deducted"]}
    assert by_id["bambu_10200"]["status"] == "empty"
    assert by_id["bambu_10200"]["after_total_grams"] == 0.0
    assert by_id["bambu_10501"]["after_total_grams"] == 110.0

    # Invalid threshold (critical > low) fails cleanly
    rc_bad, _ = _run_cli(["low", "--file", str(inv), "--low-grams", "50", "--critical-grams", "100"], capsys)
    assert rc_bad == 2


def test_greptile_low_spool_and_usage_regressions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import zipfile

    # 1. Archive-vs-AMS slot conflict is REJECTED (never deducts from wrong color in A1)
    inv_c = tmp_path / "conflict_inv.json"
    _run_cli(["add", "--file", str(inv_c), "--code", "10100", "--remain-grams", "600"], capsys)
    _run_cli(["add", "--file", str(inv_c), "--code", "10200", "--remain-grams", "500"], capsys)
    ams_c = _write_ams_status(
        tmp_path / "ams_c.json",
        [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": 600.0},
            {"slot": 2, "label": "A2", "present": True, "hex": "#C12E1F", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": 500.0},
        ],
    )
    bad_3mf = tmp_path / "red_as_id1.gcode.3mf"
    with zipfile.ZipFile(bad_3mf, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            '<?xml version="1.0"?><config><plate><filament id="1" type="PLA" color="#C12E1F" used_g="40.0"/></plate></config>',
        )
    rc, res_c = _run_cli(["log-usage", "--file", str(inv_c), "--from-3mf", str(bad_3mf), "--ams-status", str(ams_c)], capsys)
    assert rc == 0
    assert res_c["deducted"] == []
    assert len(res_c["skipped"]) == 1 and "ams_slot_mismatch" in res_c["skipped"][0]["reason"]
    # Explicit --slot-map resolves it cleanly onto Red (10200) without touching White (10100)
    rc, res_map = _run_cli(
        ["log-usage", "--file", str(inv_c), "--from-3mf", str(bad_3mf), "--ams-status", str(ams_c), "--slot-map", "1:bambu_10200"],
        capsys,
    )
    assert rc == 0 and res_map["deducted"][0]["spool_id"] == "bambu_10200"
    assert res_map["deducted"][0]["after_total_grams"] == 460.0

    # 2. Ambiguous white PLA match (both PLA Basic Jade White and PLA Matte Ivory White in inventory) is SKIPPED
    inv_a = tmp_path / "ambig_inv.json"
    _run_cli(["add", "--file", str(inv_a), "--code", "10100", "--remain-grams", "500"], capsys)
    _run_cli(["add", "--file", str(inv_a), "--code", "11100", "--remain-grams", "500"], capsys)
    white_3mf = tmp_path / "white_pla.gcode.3mf"
    with zipfile.ZipFile(white_3mf, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            '<?xml version="1.0"?><config><plate><filament id="1" type="PLA" color="#FFFFFF" used_g="55.0"/></plate></config>',
        )
    rc, res_a = _run_cli(["log-usage", "--file", str(inv_a), "--from-3mf", str(white_3mf)], capsys)
    assert rc == 0
    assert res_a["deducted"] == []
    assert len(res_a["skipped"]) == 1
    assert "ambiguous_spool_match" in res_a["skipped"][0]["reason"]
    assert set(res_a["skipped"][0]["candidates"]) == {"bambu_10100", "bambu_11100"}

    # 3. Multi-bay loaded qty=2 with 70g + 80g sums to 150g (low), NOT 1070g (ok)
    inv_m = tmp_path / "multibay_inv.json"
    _run_cli(["add", "--file", str(inv_m), "--code", "10100", "--qty", "2", "--remain-grams", "700"], capsys)
    ams_m = _write_ams_status(
        tmp_path / "ams_m.json",
        [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": 70.0, "remain_unknown": False},
            {"slot": 2, "label": "A2", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": 80.0, "remain_unknown": False},
        ],
    )
    rc, low_m = _run_cli(["low", "--file", str(inv_m), "--ams-status", str(ams_m)], capsys)
    assert rc == 0
    assert len(low_m["low_spools"]) == 1
    assert low_m["low_spools"][0]["total_remain_grams"] == 150.0
    assert low_m["low_spools"][0]["level"] == "low"
    assert [r["id"] for r in low_m["reorder_list"]] == ["bambu_10100"]

    # 4. Reorder list deduplicates same-code low records and suppresses when replenished by an arrived replacement
    inv_r = tmp_path / "reorder_group_inv.json"
    _run_cli(["add", "--file", str(inv_r), "--id", "red_a", "--code", "10200", "--remain-grams", "80"], capsys)
    _run_cli(["add", "--file", str(inv_r), "--id", "red_b", "--code", "10200", "--remain-grams", "90"], capsys)
    # Combined 170g <= 200g -> emit ONE deduplicated reorder entry (not two!)
    rc, low_r1 = _run_cli(["low", "--file", str(inv_r)], capsys)
    assert rc == 0
    assert len(low_r1["reorder_list"]) == 1
    assert low_r1["reorder_list"][0]["total_remain_grams"] == 170.0
    assert set(low_r1["reorder_list"][0]["grouped_spool_ids"]) == {"red_a", "red_b"}

    # Add an empty Blue + a fresh 1000g Blue replacement -> combined 1000g > 200g -> NOT in reorder_list!
    _run_cli(["add", "--file", str(inv_r), "--id", "blue_old", "--code", "10601", "--status", "empty", "--qty", "0"], capsys)
    _run_cli(["add", "--file", str(inv_r), "--id", "blue_new", "--code", "10601", "--qty", "1", "--remain-grams", "1000"], capsys)
    rc, low_r2 = _run_cli(["low", "--file", str(inv_r)], capsys)
    assert rc == 0
    assert all(r["code"] != "10601" for r in low_r2["reorder_list"])
    assert "blue_old" in low_r2["replenished_low_ids"]

    # 5. Saved manual/estimated low weight is PRESERVED when single loaded bay reports remain_unknown=True
    inv_u = tmp_path / "saved_low_unknown_ams.json"
    _run_cli(["add", "--file", str(inv_u), "--code", "10601", "--qty", "1", "--remain-grams", "50"], capsys)
    ams_unk = _write_ams_status(
        tmp_path / "ams_unk.json",
        [
            {"slot": 3, "label": "A3", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "", "rfid_verified": True, "remain_grams": None, "remain_unknown": True},
        ],
    )
    rc, low_u = _run_cli(["low", "--file", str(inv_u), "--ams-status", str(ams_unk)], capsys)
    assert rc == 0
    assert [s["id"] for s in low_u["critical_spools"]] == ["bambu_10601"]
    assert low_u["critical_spools"][0]["total_remain_grams"] == 50.0
    assert [r["id"] for r in low_u["reorder_list"]] == ["bambu_10601"]


def test_bay_intelligence_phantom_guard_pinning_memory_recovery_and_alerts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import zipfile

    inv = tmp_path / "bay_intel_inv.json"
    # Own White, Red, Blue, and Pumpkin Orange (NO Cocoa Brown!)
    for code in ("10100", "10200", "10601", "10301"):
        rc, _ = _run_cli(["add", "--file", str(inv), "--code", code, "--qty", "1"], capsys)
        assert rc == 0

    # 1. Initial RFID sync remembers Blue's physical RFID UUID in A3
    ams_rfid = _write_ams_status(
        tmp_path / "ams_rfid.json",
        [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "B81E857C", "remain_grams": 700.0, "remain_unknown": False},
            {"slot": 2, "label": "A2", "present": True, "hex": "#C12E1F", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "F91D1B9F", "remain_grams": 950.0, "remain_unknown": False},
            {"slot": 3, "label": "A3", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "0DED50A1", "remain_grams": 800.0, "remain_unknown": False},
            {"slot": 4, "label": "A4", "present": True, "hex": "#6F5034", "type": "PLA", "sub_brand": "", "rfid_verified": False, "rfid_uuid": None, "slot_assignment_source": "manual", "remain_grams": None, "remain_unknown": True},
        ],
    )
    rc, sync1 = _run_cli(["sync-ams", "--file", str(inv), "--ams-status", str(ams_rfid)], capsys)
    assert rc == 0
    # Phantom-spool guard: unverified manual #6F5034 (Cocoa Brown) is NOT auto-added!
    assert sync1["added_ids"] == []
    assert sync1["skipped_unverified_manual_slots"] == 1
    assert any(d["code"] == "unverified_manual_bay" and d["slot"] == "A4" for d in sync1["bay_diagnostics"])
    saved1 = json.loads(inv.read_text(encoding="utf-8"))
    assert all(sp["id"] != "bambu_10801" for sp in saved1["spools"])

    # 2. Pin A4 -> Pumpkin Orange (bambu_10301); overrides touchscreen #6F5034 everywhere (inventory, palette, plan-swaps, log-usage, alerts)
    rc, pin_res = _run_cli(
        ["pin-slot", "--file", str(inv), "--slot", "A4", "--id", "10301", "--notes", "Touchscreen shows brown #6F5034"],
        capsys,
    )
    assert rc == 0 and pin_res["spool_id"] == "bambu_10301"

    rc, inv_pin = _run_cli(["inventory", "--file", str(inv), "--ams-status", str(ams_rfid)], capsys)
    assert rc == 0
    a4_view = next(s for s in inv_pin["loaded_slots"] if s["label"] == "A4")
    assert a4_view["spool_id"] == "bambu_10301"
    assert a4_view["resolution_source"] == "pinned"
    assert a4_view["ams_color_mismatch"] is True
    assert a4_view["reported_hex"] == "#6F5034"

    # plan-swaps sees Pumpkin Orange ALREADY loaded in A4 -> 0 swaps!
    rc, plan_pin = _run_cli(
        ["plan-swaps", "--file", str(inv), "--ams-status", str(ams_rfid), "--colors", "Jade White,Red,Blue,Pumpkin Orange"],
        capsys,
    )
    assert rc == 0
    assert plan_pin["ready_without_swaps"] is True
    assert plan_pin["swap_count"] == 0

    # log-usage --from-3mf resolves slicer Orange (#FF6A13) on slot 4 to pinned Pumpkin Orange (#FF9016) cleanly, with --job-key idempotency
    orange_3mf = tmp_path / "doghouse.gcode.3mf"
    with zipfile.ZipFile(orange_3mf, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            '<?xml version="1.0"?><config><plate><filament id="4" type="PLA" color="#FF6A13" used_g="40.5"/></plate></config>',
        )
    rc, use1 = _run_cli(
        ["log-usage", "--file", str(inv), "--from-3mf", str(orange_3mf), "--ams-status", str(ams_rfid), "--assume-full", "--job-key", "job_doghouse_1"],
        capsys,
    )
    assert rc == 0 and len(use1["deducted"]) == 1
    assert use1["deducted"][0]["spool_id"] == "bambu_10301"
    assert use1["deducted"][0]["after_total_grams"] == 959.5
    # Re-running with the same --job-key is idempotent (no double deduction)
    rc, use2 = _run_cli(
        ["log-usage", "--file", str(inv), "--from-3mf", str(orange_3mf), "--ams-status", str(ams_rfid), "--assume-full", "--job-key", "job_doghouse_1"],
        capsys,
    )
    assert rc == 0 and use2["already_logged"] is True and use2["deducted"] == []

    # 3. A3 drops off rollers (needs_manual_assignment=True) -> bay memory recovers Blue & increments dropout count (debounced!)
    ams_drop = _write_ams_status(
        tmp_path / "ams_drop.json",
        [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "B81E857C", "remain_grams": 690.0, "remain_unknown": False},
            {"slot": 2, "label": "A2", "present": True, "hex": "#C12E1F", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "F91D1B9F", "remain_grams": 950.0, "remain_unknown": False},
            {"slot": 3, "label": "A3", "present": True, "hex": "#000000", "type": "", "sub_brand": "", "state": 9, "rfid_verified": False, "needs_manual_assignment": True},
            {"slot": 4, "label": "A4", "present": True, "hex": "#6F5034", "type": "PLA", "sub_brand": "", "rfid_verified": False, "slot_assignment_source": "manual", "remain_grams": None, "remain_unknown": True},
        ],
    )
    rc, sync_d1 = _run_cli(["sync-ams", "--file", str(inv), "--ams-status", str(ams_drop)], capsys)
    assert rc == 0
    assert len(sync_d1["dropout_events"]) == 1 and sync_d1["dropout_events"][0]["spool_id"] == "bambu_10601"
    a3_rec = next(s for s in sync_d1["loaded_slots"] if s["label"] == "A3")
    assert a3_rec["spool_id"] == "bambu_10601" and a3_rec["resolution_source"] == "bay_memory"
    # Second sync while STILL dropped must NOT double-count the same incident
    rc, sync_d2 = _run_cli(["sync-ams", "--file", str(inv), "--ams-status", str(ams_drop)], capsys)
    assert rc == 0 and sync_d2["dropout_events"] == []

    # 4. Inserting a DIFFERENT verified RFID spool into pinned A4 auto-supersedes the old pin cleanly
    ams_new_a4 = _write_ams_status(
        tmp_path / "ams_new_a4.json",
        [
            {"slot": 4, "label": "A4", "present": True, "hex": "#FEC600", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "E9D2EA21", "remain_grams": 900.0, "remain_unknown": False},
        ],
    )
    rc, sync_sup = _run_cli(["sync-ams", "--file", str(inv), "--ams-status", str(ams_new_a4)], capsys)
    assert rc == 0
    assert "bambu_10402" in sync_sup["added_ids"]
    saved_sup = json.loads(inv.read_text(encoding="utf-8"))
    assert saved_sup["bay_state"]["A4"]["pinned"] is False
    assert saved_sup["bay_state"]["A4"]["spool_id"] == "bambu_10402"

    # 5. --trust-manual explicitly allows adding an unknown manual spool when desired
    ams_third_party = _write_ams_status(
        tmp_path / "ams_3p.json",
        [
            {"slot": 2, "label": "A2", "present": True, "hex": "#4B5320", "type": "PLA", "sub_brand": "", "rfid_verified": False, "slot_assignment_source": "manual", "remain_grams": None, "remain_unknown": True},
        ],
    )
    rc, sync_tm = _run_cli(["sync-ams", "--file", str(inv), "--ams-status", str(ams_third_party), "--trust-manual"], capsys)
    assert rc == 0 and len(sync_tm["added_ids"]) == 1


def test_reconcile_history_dropouts_suspect_low_and_alerts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import zipfile

    inv = tmp_path / "hist_inv.json"
    for code in ("10100", "10601", "10402", "10301"):
        rc, _ = _run_cli(["add", "--file", str(inv), "--code", code, "--qty", "1"], capsys)
        assert rc == 0
    _run_cli(["pin-slot", "--file", str(inv), "--slot", "A4", "--id", "10301"], capsys)

    def _raw_snap(ts: str, job: str, trays: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {
            "observed_at": ts,
            "data": json.dumps({
                "subtask_name": job,
                "raw": {"ams": {"tray_exist_bits": "f", "ams": [{"id": "0", "tray": trays}]}},
            }),
        }

    t_w = {"id": "0", "tray_color": "FFFFFFFF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "remain": 80, "state": 11, "tag_uid": "AA11", "tray_uuid": "UUIDW1", "tray_id_name": "A00-W01", "tray_weight": "1000"}
    t_b_rfid = {"id": "2", "tray_color": "0A2989FF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "remain": 88, "state": 11, "tag_uid": "BB22", "tray_uuid": "UUIDB1", "tray_id_name": "A00-B09", "tray_weight": "1000"}
    t_b_drop = {"id": "2", "tray_color": "", "tray_type": "", "tray_sub_brands": "", "remain": -1, "state": 9, "tag_uid": "0000000000000000", "tray_uuid": "00000000000000000000000000000000", "tray_id_name": "", "tray_weight": "0"}
    t_b_man = {"id": "2", "tray_color": "0A2989FF", "tray_type": "PLA", "tray_sub_brands": "", "remain": -1, "state": 11, "tag_uid": "0000000000000000", "tray_uuid": "00000000000000000000000000000000", "tray_id_name": "", "tray_weight": "0"}
    t_y_rfid = {"id": "3", "tray_color": "FEC600FF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "remain": 85, "state": 11, "tag_uid": "YY33", "tray_uuid": "UUIDY1", "tray_id_name": "A00-Y02", "tray_weight": "1000"}
    t_brn_man = {"id": "3", "tray_color": "6F5034FF", "tray_type": "PLA", "tray_sub_brands": "", "remain": -1, "state": 11, "tag_uid": "0000000000000000", "tray_uuid": "00000000000000000000000000000000", "tray_id_name": "", "tray_weight": "0"}

    # Blue drops out 3 distinct times (with consecutive blank polls debounced); A4 switches from Yellow -> manual brown (swap, NOT Yellow dropout!)
    snaps_payload = {
        "snapshots": [
            _raw_snap("2026-12-09T00:00:00Z", "Job1", [t_w, t_b_rfid, t_y_rfid]),
            _raw_snap("2026-12-09T01:00:00Z", "Job1", [t_w, t_b_drop, t_y_rfid]),
            _raw_snap("2026-12-09T01:05:00Z", "Job1", [t_w, t_b_drop, t_y_rfid]),
            _raw_snap("2026-12-09T02:00:00Z", "Job2", [t_w, t_b_rfid, t_y_rfid]),
            _raw_snap("2026-12-09T03:00:00Z", "Job2", [t_w, t_b_drop, t_y_rfid]),
            _raw_snap("2026-12-10T00:00:00Z", "Job3", [t_w, t_b_rfid, t_y_rfid]),
            _raw_snap("2026-12-10T01:00:00Z", "Job3", [t_w, t_b_drop, t_y_rfid]),
            _raw_snap("2026-12-11T00:00:00Z", "Doghouse_Playset", [t_w, t_b_man, t_brn_man]),
        ],
        "jobs": [
            {"job_key": "j_doghouse", "name": "Doghouse_Playset"},
        ],
    }
    snaps_file = tmp_path / "snaps.json"
    snaps_file.write_text(json.dumps(snaps_payload), encoding="utf-8")

    # Add a matching .gcode.3mf to verify --scan-3mf-dir + pinned A4 routing
    scan_dir = tmp_path / "prints"
    scan_dir.mkdir()
    with zipfile.ZipFile(scan_dir / "Doghouse_Playset.gcode.3mf", "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            '<?xml version="1.0"?><config><plate>'
            '<filament id="3" type="PLA" color="#0A2989" used_g="120.0"/>'
            '<filament id="4" type="PLA" color="#FF6A13" used_g="45.0"/>'
            '</plate></config>',
        )

    rc, rec = _run_cli(
        ["reconcile-history", "--file", str(inv), "--snapshots-json", str(snaps_file), "--scan-3mf-dir", str(scan_dir)],
        capsys,
    )
    assert rc == 0
    assert rec["snapshots_scanned"] == 8
    assert rec["discovered_rfid_uuids"]["bambu_10601"] == ["UUIDB1"]
    assert rec["dropout_counts_by_spool"] == {"bambu_10601": 3}
    assert "bambu_10402" not in rec["dropout_counts_by_spool"]
    assert rec["flagged_suspect_low_ids"] == ["bambu_10601"]
    assert rec["estimated_printed_grams_by_spool"]["bambu_10601"] == 120.0
    assert rec["estimated_printed_grams_by_spool"]["bambu_10301"] == 45.0

    # Re-running reconcile-history is idempotent (count stays 3, not 6)
    rc, rec2 = _run_cli(
        ["reconcile-history", "--file", str(inv), "--snapshots-json", str(snaps_file)],
        capsys,
    )
    assert rc == 0 and rec2["dropout_counts_by_spool"] == {"bambu_10601": 3}

    # alerts surfaces Blue suspect_low reorder warning AND A4 touchscreen mismatch info!
    ams_now = _write_ams_status(
        tmp_path / "ams_now.json",
        [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "UUIDW1", "remain_grams": 700.0, "remain_unknown": False},
            {"slot": 3, "label": "A3", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "", "rfid_verified": False, "slot_assignment_source": "manual", "remain_grams": None, "remain_unknown": True},
            {"slot": 4, "label": "A4", "present": True, "hex": "#6F5034", "type": "PLA", "sub_brand": "", "rfid_verified": False, "slot_assignment_source": "manual", "remain_grams": None, "remain_unknown": True},
        ],
    )
    rc, al = _run_cli(["alerts", "--file", str(inv), "--ams-status", str(ams_now)], capsys)
    assert rc == 0
    assert al["has_alerts"] is True
    assert al["counts_by_severity"]["warning"] == 1
    assert al["reorder_shopping_list"][0]["id"] == "bambu_10601"
    assert al["reorder_shopping_list"][0]["level"] == "suspect_low"
    assert any(a["code"] == "reorder_suspect_low" and a["spool_id"] == "bambu_10601" for a in al["alerts"])
    assert any(a["code"] == "ams_color_mismatch" and a["slot"] == "A4" for a in al["alerts"])


def test_greptile_bay_intelligence_regressions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import zipfile

    # 1. Saved stale RFID weight (800g) must NOT hide suspect_low dropout alerts (while qty=2 backup suppresses reorder)
    inv1 = tmp_path / "stale_weight_inv.json"
    _run_cli(["add", "--file", str(inv1), "--code", "10601", "--qty", "1"], capsys)
    # Seed stale 800g RFID weight directly via sync-ams
    ams_800 = _write_ams_status(
        tmp_path / "ams_800.json",
        [
            {"slot": 3, "label": "A3", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_tag_uid": None, "rfid_uuid": None, "tray_id_name": None, "remain_grams": 800.0, "remain_unknown": False},
        ],
    )
    # Also verifies [4906889283]: null normalized rfid_tag_uid/rfid_uuid from preflight do NOT undo rfid_verified=True!
    rc, sync_null = _run_cli(["sync-ams", "--file", str(inv1), "--ams-status", str(ams_800)], capsys)
    assert rc == 0 and sync_null["loaded_slots"][0]["rfid_verified"] is True
    assert sync_null["loaded_slots"][0]["resolution_source"] == "rfid"

    # Reconcile history ending in 2 dropouts on Blue -> suspect_low overrides stale 800g RFID in low/alerts!
    snaps_stale = [
        {"observed_at": "2026-12-09T00:00:00Z", "ams_slots": [{"slot": 3, "label": "A3", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "UB1", "remain_grams": 800.0, "remain_unknown": False}]},
        {"observed_at": "2026-12-09T01:00:00Z", "ams_slots": [{"slot": 3, "label": "A3", "present": True, "hex": "#000000", "type": "", "state": 9, "rfid_verified": False, "needs_manual_assignment": True}]},
        {"observed_at": "2026-12-09T02:00:00Z", "ams_slots": [{"slot": 3, "label": "A3", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "UB1", "remain_grams": 800.0, "remain_unknown": False}]},
        {"observed_at": "2026-12-09T03:00:00Z", "ams_slots": [{"slot": 3, "label": "A3", "present": True, "hex": "#000000", "type": "", "state": 9, "rfid_verified": False, "needs_manual_assignment": True}]},
    ]
    sf1 = tmp_path / "snaps_stale.json"
    sf1.write_text(json.dumps(snaps_stale), encoding="utf-8")
    rc, _ = _run_cli(["reconcile-history", "--file", str(inv1), "--snapshots-json", str(sf1)], capsys)
    assert rc == 0
    rc, low1 = _run_cli(["low", "--file", str(inv1)], capsys)
    assert rc == 0
    assert [s["id"] for s in low1["suspect_low_spools"]] == ["bambu_10601"]
    assert low1["healthy_spools"] == []
    assert [r["id"] for r in low1["reorder_list"]] == ["bambu_10601"]
    # With qty=2 backup spool, suspect_low is still surfaced, while confirmed backup suppresses reorder!
    _run_cli(["add", "--file", str(inv1), "--code", "10601", "--qty", "2"], capsys)
    rc, low1_bk = _run_cli(["low", "--file", str(inv1)], capsys)
    assert rc == 0 and [s["id"] for s in low1_bk["suspect_low_spools"]] == ["bambu_10601"]
    assert low1_bk["reorder_list"] == [] and "bambu_10601" in low1_bk["replenished_low_ids"]

    # 2. [4906889266] Two same-color/same-material spools + bay without UUID/pin/bay_memory must trigger ambiguous_spool_match in log-usage
    inv2 = tmp_path / "ambig_usage_inv.json"
    _run_cli(["add", "--file", str(inv2), "--id", "red_old", "--code", "10200", "--remain-grams", "300"], capsys)
    _run_cli(["add", "--file", str(inv2), "--id", "red_new", "--code", "10200", "--remain-grams", "900"], capsys)
    ams_no_uuid = _write_ams_status(
        tmp_path / "ams_no_uuid.json",
        [{"slot": 2, "label": "A2", "present": True, "hex": "#C12E1F", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": None, "remain_grams": 500.0, "remain_unknown": False}],
    )
    red_3mf = tmp_path / "red.gcode.3mf"
    with zipfile.ZipFile(red_3mf, "w") as zf:
        zf.writestr("Metadata/slice_info.config", '<?xml version="1.0"?><config><plate><filament id="2" type="PLA" color="#C12E1F" used_g="25.0"/></plate></config>')
    rc, use_amb = _run_cli(["log-usage", "--file", str(inv2), "--from-3mf", str(red_3mf), "--ams-status", str(ams_no_uuid)], capsys)
    assert rc == 0 and use_amb["deducted"] == []
    assert "ambiguous_spool_match" in use_amb["skipped"][0]["reason"]

    # 3. [4906889271] Partial job deductions do NOT block retrying fixed skipped slots (and never double-deduct completed slots)
    inv3 = tmp_path / "partial_retry_inv.json"
    _run_cli(["add", "--file", str(inv3), "--code", "10100", "--remain-grams", "500"], capsys)
    _run_cli(["add", "--file", str(inv3), "--code", "10200"], capsys)  # unknown remain_grams -> skipped without --assume-full
    two_3mf = tmp_path / "two_color.gcode.3mf"
    with zipfile.ZipFile(two_3mf, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            '<?xml version="1.0"?><config><plate>'
            '<filament id="1" type="PLA" color="#FFFFFF" used_g="50.0"/>'
            '<filament id="2" type="PLA" color="#C12E1F" used_g="30.0"/>'
            '</plate></config>',
        )
    rc, p1 = _run_cli(["log-usage", "--file", str(inv3), "--from-3mf", str(two_3mf), "--job-key", "job_partial"], capsys)
    assert rc == 0 and len(p1["deducted"]) == 1 and p1["deducted"][0]["spool_id"] == "bambu_10100"
    assert len(p1["skipped"]) == 1 and p1["skipped"][0]["slot"] == 2
    # Fix Red's weight and retry with the same job_key -> deducts ONLY Red (slot 2), skips already-done White (slot 1)!
    _run_cli(["add", "--file", str(inv3), "--code", "10200", "--remain-grams", "400"], capsys)
    rc, p2 = _run_cli(["log-usage", "--file", str(inv3), "--from-3mf", str(two_3mf), "--job-key", "job_partial"], capsys)
    assert rc == 0 and p2["already_logged"] is False
    assert p2["already_logged_slots"] == [1]
    assert len(p2["deducted"]) == 1 and p2["deducted"][0]["spool_id"] == "bambu_10200" and p2["deducted"][0]["after_total_grams"] == 370.0
    # Third call is now fully logged
    rc, p3 = _run_cli(["log-usage", "--file", str(inv3), "--from-3mf", str(two_3mf), "--job-key", "job_partial"], capsys)
    assert rc == 0 and p3["already_logged"] is True and p3["deducted"] == []

    # 4. [4906889275 & 4906889279] Exact filename beats longer superset filename, and pinned bay enforces material compatibility!
    inv4 = tmp_path / "match_mat_inv.json"
    _run_cli(["add", "--file", str(inv4), "--code", "10601", "--remain-grams", "500"], capsys)  # PLA Basic Blue
    _run_cli(["pin-slot", "--file", str(inv4), "--slot", "A3", "--id", "10601"], capsys)
    sdir = tmp_path / "scan_exact"
    sdir.mkdir()
    with zipfile.ZipFile(sdir / "Doghouse.gcode.3mf", "w") as zf:
        zf.writestr("Metadata/slice_info.config", '<?xml version="1.0"?><config><plate><filament id="3" type="PLA" color="#0A2989" used_g="20.0"/></plate></config>')
    with zipfile.ZipFile(sdir / "Doghouse_Playset.gcode.3mf", "w") as zf:
        zf.writestr("Metadata/slice_info.config", '<?xml version="1.0"?><config><plate><filament id="3" type="PLA" color="#0A2989" used_g="200.0"/></plate></config>')
    with zipfile.ZipFile(sdir / "Blue_PETG_Job.gcode.3mf", "w") as zf:
        zf.writestr("Metadata/slice_info.config", '<?xml version="1.0"?><config><plate><filament id="3" type="PETG" color="#0A2989" used_g="75.0"/></plate></config>')
    sf4 = tmp_path / "snaps_exact.json"
    sf4.write_text(json.dumps({
        "snapshots": [],
        "jobs": [
            {"job_key": "j_dog", "name": "Doghouse"},
            {"job_key": "j_petg", "name": "Blue_PETG_Job"},
        ],
    }), encoding="utf-8")
    rc, rec4 = _run_cli(["reconcile-history", "--file", str(inv4), "--snapshots-json", str(sf4), "--scan-3mf-dir", str(sdir), "--apply-usage"], capsys)
    assert rc == 0
    dog_match = next(j for j in rec4["matched_jobs"] if j["job_key"] == "j_dog")
    assert Path(dog_match["matched_3mf"]).name == "Doghouse.gcode.3mf"
    assert rec4["estimated_printed_grams_by_spool"]["bambu_10601"] == 20.0  # NOT 200.0 and NOT +75.0 from PETG!
    petg_match = next(j for j in rec4["matched_jobs"] if j["job_key"] == "j_petg")
    assert petg_match["slots"][0]["spool_id"] is None  # PETG rejected by PLA pin!

    # 5. [4906889281, 4906889287, 4906889293] AMS HT decoding (id=128, bit 16 -> HT-A), dual-bay backup does NOT erase dropouts, and empty final bay clears stale unpinned memory!
    inv5 = tmp_path / "ht_dual_inv.json"
    _run_cli(["add", "--file", str(inv5), "--code", "10100", "--qty", "2"], capsys)
    _run_cli(["add", "--file", str(inv5), "--code", "10501", "--qty", "1"], capsys)
    # Pre-seed stale unpinned memory in A4 that should be cleared when final snapshot is empty
    raw_i5 = json.loads(inv5.read_text(encoding="utf-8"))
    raw_i5["bay_state"] = {"A4": {"spool_id": "bambu_10501", "pinned": False, "last_state": "rfid"}}
    inv5.write_text(json.dumps(raw_i5), encoding="utf-8")

    def _dual_ht_snap(ts: str, a2_tray: Dict[str, Any], a4_empty: bool = False) -> Dict[str, Any]:
        # Regular unit id=0 (bits 0..3) + AMS HT id=128 (bit 16 -> 0x10000); tray_exist_bits = 0x10003 (A1, A2, HT-A) when a4_empty
        exist_bits = "10003" if a4_empty else "1000b"
        a4_tray = {"id": "3", "tray_color": "", "tray_type": "", "state": 0} if a4_empty else {"id": "3", "tray_color": "00AE42FF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "remain": 90, "state": 11, "tag_uid": "GG1", "tray_uuid": "UUIDG1", "tray_id_name": "A00-G01", "tray_weight": "1000"}
        return {
            "observed_at": ts,
            "data": json.dumps({
                "raw": {
                    "ams": {
                        "tray_exist_bits": exist_bits,
                        "ams": [
                            {
                                "id": "0",
                                "info": "10001003",
                                "tray": [
                                    {"id": "0", "tray_color": "FFFFFFFF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "remain": 90, "state": 11, "tag_uid": "W1", "tray_uuid": "UUID_W_HEALTHY", "tray_id_name": "A00-W01", "tray_weight": "1000"},
                                    a2_tray,
                                    a4_tray,
                                ],
                            },
                            {
                                "id": "128",
                                "info": "00000004",
                                "tray": [
                                    {"id": "0", "tray_color": "00AE42FF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "remain": 75, "state": 11, "tag_uid": "HT1", "tray_uuid": "UUID_HT_GREEN", "tray_id_name": "A00-G01", "tray_weight": "1000"},
                                ],
                            },
                        ],
                    }
                }
            }),
        }

    w2_ok = {"id": "1", "tray_color": "FFFFFFFF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "remain": 50, "state": 11, "tag_uid": "W2", "tray_uuid": "UUID_W_BOUNCE", "tray_id_name": "A00-W01", "tray_weight": "1000"}
    w2_drop = {"id": "1", "tray_color": "", "tray_type": "", "state": 9, "tag_uid": "0000000000000000", "tray_uuid": "00000000000000000000000000000000"}
    sf5 = tmp_path / "snaps_ht_dual.json"
    sf5.write_text(json.dumps([
        _dual_ht_snap("2026-12-09T00:00:00Z", w2_ok, a4_empty=False),
        _dual_ht_snap("2026-12-09T01:00:00Z", w2_drop, a4_empty=False),
        _dual_ht_snap("2026-12-09T02:00:00Z", w2_ok, a4_empty=False),
        _dual_ht_snap("2026-12-09T03:00:00Z", w2_drop, a4_empty=True),
    ]), encoding="utf-8")
    rc, rec5 = _run_cli(["reconcile-history", "--file", str(inv5), "--snapshots-json", str(sf5)], capsys)
    assert rc == 0
    # HT-A green UUID recovered!
    assert "UUID_HT_GREEN" in rec5["discovered_rfid_uuids"]["bambu_10501"]
    # Healthy A1 White backup did NOT erase A2 White's 2 dropouts!
    assert rec5["dropout_counts_by_spool"]["bambu_10100"] == 2
    assert "bambu_10100" in rec5["flagged_suspect_low_ids"]
    # Final empty A4 cleared stale unpinned bay_state["A4"], while HT-A is remembered!
    saved5 = json.loads(inv5.read_text(encoding="utf-8"))
    assert "A4" not in saved5["bay_state"]
    assert saved5["bay_state"]["HT-A"]["spool_id"] == "bambu_10501"

    # 6. [4906963676 & 4906963685] AMS Lite (id=0, info=00000002) parses cleanly, AND replacing a bouncing
    # spool across an intermediate empty-bay snapshot retires the old UUID and clears suspect_low!
    inv6 = tmp_path / "lite_swap_inv.json"
    _run_cli(["add", "--file", str(inv6), "--code", "10601", "--qty", "1"], capsys)

    def _lite_snap(ts: str, exist_bits: str, tray2: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "observed_at": ts,
            "data": json.dumps({
                "raw": {
                    "ams": {
                        "tray_exist_bits": exist_bits,
                        "ams": [{"id": "0", "info": "00000002", "tray": [tray2]}],
                    }
                }
            }),
        }

    b_old = {"id": "2", "tray_color": "0A2989FF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "remain": 30, "state": 11, "tag_uid": "B1", "tray_uuid": "UUID_BLUE_OLD", "tray_id_name": "A00-B09", "tray_weight": "1000"}
    b_drop = {"id": "2", "tray_color": "", "tray_type": "", "state": 9, "tag_uid": "0000000000000000", "tray_uuid": "00000000000000000000000000000000"}
    b_empty = {"id": "2", "tray_color": "", "tray_type": "", "state": 0}
    b_new = {"id": "2", "tray_color": "0A2989FF", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "remain": 98, "state": 11, "tag_uid": "B2", "tray_uuid": "UUID_BLUE_NEW", "tray_id_name": "A00-B09", "tray_weight": "1000"}
    sf6 = tmp_path / "snaps_lite_swap.json"
    sf6.write_text(json.dumps([
        _lite_snap("2026-12-09T00:00:00Z", "4", b_old),
        _lite_snap("2026-12-09T01:00:00Z", "4", b_drop),
        _lite_snap("2026-12-09T02:00:00Z", "4", b_old),
        _lite_snap("2026-12-09T03:00:00Z", "4", b_drop),
        _lite_snap("2026-12-09T04:00:00Z", "0", b_empty),
        _lite_snap("2026-12-09T05:00:00Z", "4", b_new),
    ]), encoding="utf-8")
    rc, rec6 = _run_cli(["reconcile-history", "--file", str(inv6), "--snapshots-json", str(sf6)], capsys)
    assert rc == 0
    assert rec6["flagged_suspect_low_ids"] == []
    assert rec6["dropout_counts_by_spool"] == {}
    saved6 = json.loads(inv6.read_text(encoding="utf-8"))
    assert saved6["spools"][0]["suspect_low"] is False
    assert saved6["spools"][0]["rfid_dropout_count"] == 0
    assert saved6["bay_state"]["A3"]["rfid_uuid"] == "UUID_BLUE_NEW"

    # 7. [4906978961] Moving a spool from A1 -> A2 (where it drops out twice) and inserting a new healthy spool
    # into A1 while A2 is still dropped must NOT retire the moved spool or erase its warnings!
    inv7 = tmp_path / "moved_spool_inv.json"
    _run_cli(["add", "--file", str(inv7), "--code", "10601", "--qty", "2"], capsys)
    snaps_move = [
        {"observed_at": "2026-12-09T00:00:00Z", "ams_slots": [
            {"slot": 1, "label": "A1", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "UUID_MOVED", "remain_grams": 150.0, "remain_unknown": False},
            {"slot": 2, "label": "A2", "present": False},
        ]},
        {"observed_at": "2026-12-09T01:00:00Z", "ams_slots": [
            {"slot": 1, "label": "A1", "present": False},
            {"slot": 2, "label": "A2", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "UUID_MOVED", "remain_grams": 140.0, "remain_unknown": False},
        ]},
        {"observed_at": "2026-12-09T02:00:00Z", "ams_slots": [
            {"slot": 1, "label": "A1", "present": False},
            {"slot": 2, "label": "A2", "present": True, "hex": "#000000", "type": "", "state": 9, "rfid_verified": False, "needs_manual_assignment": True},
        ]},
        {"observed_at": "2026-12-09T03:00:00Z", "ams_slots": [
            {"slot": 1, "label": "A1", "present": False},
            {"slot": 2, "label": "A2", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "UUID_MOVED", "remain_grams": 120.0, "remain_unknown": False},
        ]},
        {"observed_at": "2026-12-09T04:00:00Z", "ams_slots": [
            {"slot": 1, "label": "A1", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "UUID_FRESH_A1", "remain_grams": 990.0, "remain_unknown": False},
            {"slot": 2, "label": "A2", "present": True, "hex": "#000000", "type": "", "state": 9, "rfid_verified": False, "needs_manual_assignment": True},
        ]},
    ]
    sf7 = tmp_path / "snaps_move.json"
    sf7.write_text(json.dumps(snaps_move), encoding="utf-8")
    rc, rec7 = _run_cli(["reconcile-history", "--file", str(inv7), "--snapshots-json", str(sf7)], capsys)
    assert rc == 0
    assert rec7["dropout_counts_by_spool"]["bambu_10601"] == 2
    assert "bambu_10601" in rec7["flagged_suspect_low_ids"]


def test_specialty_catalog_traits_and_unsynced_rfid_propagation(tmp_path: Path, capsys) -> None:
    # Verify official Bambu Studio codes & hexes (PLA Glow, PLA Translucent, PLA Silk, PLA Silk+)
    expected = {
        "15500": ("PLA Glow", "#A1FFAC", ["glow", "abrasive"]),
        "13612": ("PLA Translucent", "#009FA1", ["translucent"]),
        "13211": ("PLA Translucent", "#F5B6CD", ["translucent"]),
        "13301": ("PLA Translucent", "#F74E02", ["translucent"]),
        "13510": ("PLA Translucent", "#96D8AF", ["translucent"]),
        "13610": ("PLA Translucent", "#B8CDE9", ["translucent"]),
        "13401": ("PLA Silk", "#E5B03D", ["silk"]),
    }
    for code, (mat, hx, traits) in expected.items():
        rc, res = _run_cli(["catalog", "--search", code], capsys)
        assert rc == 0
        hits = [c for c in res["catalog"] if c["code"] == code]
        assert len(hits) == 1
        assert hits[0]["material"] == mat
        assert hits[0]["hex"] == hx
        assert hits[0]["traits"] == traits

    # Unsynced live RFID PLA Glow slot propagates traits + abrasive material note in palette & plan-swaps
    inv = tmp_path / "spools.json"
    _run_cli(["add", "--file", str(inv), "--code", "10100", "--qty", "1"], capsys)
    ams_file = tmp_path / "ams_glow.json"
    ams_file.write_text(json.dumps({
        "printer": {"model": "P2S", "state": "IDLE"},
        "ams_slots": [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": 700.0, "remain_unknown": False},
            {"slot": 2, "label": "A2", "present": True, "hex": "#A1FFAC", "type": "PLA", "sub_brand": "PLA Glow", "rfid_verified": True, "remain_grams": 900.0, "remain_unknown": False},
        ],
    }), encoding="utf-8")

    rc, pal = _run_cli(["palette", "--file", str(inv), "--ams-status", str(ams_file)], capsys)
    assert rc == 0
    a2_slot = [s for s in pal["loaded_slots"] if s["label"] == "A2"][0]
    assert "glow" in a2_slot["traits"] and "abrasive" in a2_slot["traits"]
    assert any(n["code"] == "abrasive_filament_handling" for n in pal["material_notes"])

    rc, plan = _run_cli(["plan-swaps", "--file", str(inv), "--ams-status", str(ams_file), "--colors", "Jade White,Glow Green"], capsys)
    assert rc == 0
    assert plan["ready_without_swaps"] is True
    assert any(n["code"] == "abrasive_filament_handling" for n in plan["material_notes"])
    assert any("abrasive" in k.get("traits", []) for k in plan["keep_slots"])


def test_recommend_reorder_role_thresholds_and_bulk_bundle(tmp_path: Path, capsys) -> None:
    inv = tmp_path / "reorder_inv.json"
    # Workhorse Jade White at 225g -> above legacy 200g, MUST trigger workhorse 250g recommendation
    _run_cli(["add", "--file", str(inv), "--code", "10100", "--qty", "1", "--remain-grams", "225"], capsys)
    # Accent Red at 175g -> legacy low (<=200g), MUST NOT trigger required accent (<=150g) purchase
    _run_cli(["add", "--file", str(inv), "--code", "10200", "--qty", "1", "--remain-grams", "175"], capsys)
    # Critical Blue at 40g BUT already covered by an ordered spool -> excluded from ALL bundle tiers
    _run_cli(["add", "--file", str(inv), "--code", "10601", "--qty", "1", "--remain-grams", "40"], capsys)
    _run_cli(["add", "--file", str(inv), "--id", "bambu_10601_order_991_1", "--code", "10601", "--qty", "1", "--status", "ordered", "--arrives", "2026-12-20"], capsys)
    # Unknown-weight Pumpkin Orange -> stays in verify_first, NEVER counted toward 4-roll bundle
    _run_cli(["add", "--file", str(inv), "--code", "10301", "--qty", "1"], capsys)

    rc, low_res = _run_cli(["low", "--file", str(inv)], capsys)
    assert rc == 0
    # Legacy low_spools still includes 175g Red
    assert any(s["id"] == "bambu_10200" for s in low_res["low_spools"])

    rc, rec = _run_cli(["recommend-reorder", "--file", str(inv)], capsys)
    assert rc == 0
    req_ids = [r["id"] for r in rec["required_reorders"]]
    assert req_ids == ["bambu_10100"]  # 225g workhorse required; 175g accent NOT required; ordered Blue excluded
    bundle_ids = [b["id"] for b in rec["bulk_bundle_suggestions"]]
    assert "bambu_10100" in bundle_ids
    assert "bambu_10200" in bundle_ids  # 175g single roll under 350g enters as topup
    assert "bambu_10101" in bundle_ids  # missing core workhorse Black suggested as filler
    assert "bambu_10601" not in bundle_ids  # ordered Blue excluded from all tiers
    assert "bambu_10301" not in bundle_ids  # unknown weight stays in verify_first
    assert any(v["id"] == "bambu_10301" and v["action"] == "weigh_or_eyeball" for v in rec["verify_first"])

    # When > 4 required reorders exist, NEVER truncate required purchases to 4
    inv5 = tmp_path / "reorder_five.json"
    for code in ("10100", "10101", "10200", "10300", "10501"):
        _run_cli(["add", "--file", str(inv5), "--code", code, "--qty", "1", "--remain-grams", "50"], capsys)
    rc, rec5 = _run_cli(["recommend-reorder", "--file", str(inv5)], capsys)
    assert rc == 0
    assert len(rec5["required_reorders"]) == 5
    assert rec5["bulk_bundle_roll_count"] == 5


def test_log_usage_gcode_reconciliation_zero_slot_and_only_manual_slots(tmp_path: Path, capsys) -> None:
    mm_per_g = 1000.0 / (3.141592653589793 * (1.75 / 2.0) ** 2 * 1.26)
    gcode = "\n".join([
        "; filament_density: 1.26,1.26,1.26",
        "; filament_diameter: 1.75,1.75,1.75",
        ";VT2 H-1",
        "M83",
        f"G1 X50 E{12.0 * mm_per_g:.4f}",
        "M620 S0A",
        "T0",
        f"G1 X60 E{8.0 * mm_per_g:.4f}",
        "M620 S255",
    ])
    # Slot 3 has used_g="0.00" in XML (promoted by G-code reconciliation) — must keep its #0A2989 hex & material!
    slice_xml = """<config><plate>
      <metadata key="index" value="1" />
      <filament id="1" type="PLA" color="#FFFFFF" used_g="20.00" />
      <filament id="3" type="PLA" color="#0A2989" used_g="0.00" />
    </plate></config>"""
    arch = tmp_path / "hueforge_tile.gcode.3mf"
    with zipfile.ZipFile(arch, "w") as zf:
        zf.writestr("Metadata/slice_info.config", slice_xml)
        zf.writestr("Metadata/plate_1.gcode", gcode)

    inv = tmp_path / "manual_inv.json"
    _run_cli(["add", "--file", str(inv), "--code", "10100", "--qty", "1", "--remain-grams", "500"], capsys)
    _run_cli(["add", "--file", str(inv), "--code", "10601", "--qty", "1", "--remain-grams", "100"], capsys)

    # Slot 1 (White) is RFID-verified live; Slot 3 (Blue) is manual/non-RFID
    ams_file = tmp_path / "ams_mixed.json"
    ams_file.write_text(json.dumps({
        "printer": {"model": "P2S", "state": "FINISH"},
        "ams_slots": [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "remain_grams": 492.0, "remain_unknown": False},
            {"slot": 3, "label": "A3", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": False, "remain_grams": None, "remain_unknown": True},
        ],
    }), encoding="utf-8")

    rc, res = _run_cli([
        "log-usage",
        "--file", str(inv),
        "--from-3mf", str(arch),
        "--ams-status", str(ams_file),
        "--job-key", "job_tile_001",
        "--only-manual-slots",
    ], capsys)
    assert rc == 0
    assert res["gram_source"] == "gcode_reconciled"
    # RFID Slot 1 skipped (no double deduction!), Manual Slot 3 deducted by reconciled 12.0g
    assert len(res["deducted"]) == 1
    assert res["deducted"][0]["spool_id"] == "bambu_10601"
    assert abs(res["deducted"][0]["deducted_grams"] - 12.0) <= 0.05
    assert abs(res["deducted"][0]["remain_grams"] - 88.0) <= 0.05
    assert any(s["slot"] == 1 and s["reason"] == "rfid_tracked_slot" for s in res["skipped"])

    # Re-running with same job_key is idempotent (logged_jobs recorded because only non-retryable RFID slot was skipped)
    rc2, res2 = _run_cli([
        "log-usage",
        "--file", str(inv),
        "--from-3mf", str(arch),
        "--ams-status", str(ams_file),
        "--job-key", "job_tile_001",
        "--only-manual-slots",
    ], capsys)
    assert rc2 == 0
    assert res2["already_logged"] is True

    # Also verify reconcile-history --scan-3mf-dir uses G-code reconciled grams cleanly
    inv_h = tmp_path / "hist_reconcile.json"
    _run_cli(["add", "--file", str(inv_h), "--code", "10100", "--qty", "1", "--remain-grams", "500"], capsys)
    _run_cli(["add", "--file", str(inv_h), "--code", "10601", "--qty", "1", "--remain-grams", "100"], capsys)
    scan_dir = tmp_path / "scan_3mfs"
    scan_dir.mkdir()
    shutil.copyfile(arch, scan_dir / "hueforge_tile.gcode.3mf")
    snaps = tmp_path / "snaps_job.json"
    snaps.write_text(json.dumps({
        "snapshots": [],
        "jobs": [{"job_key": "hist_job_1", "name": "hueforge_tile", "outcome": "FINISH"}],
    }), encoding="utf-8")
    rc3, hres = _run_cli([
        "reconcile-history",
        "--file", str(inv_h),
        "--snapshots-json", str(snaps),
        "--scan-3mf-dir", str(scan_dir),
        "--apply-usage",
    ], capsys)
    assert rc3 == 0
    assert abs(hres["estimated_printed_grams_by_spool"]["bambu_10601"] - 12.0) <= 0.05
    assert abs(hres["estimated_printed_grams_by_spool"]["bambu_10100"] - 8.0) <= 0.05


def test_greptile_regressions_rfid_dropout_deduction_and_mixed_known_unknown_verify_first(tmp_path: Path, capsys) -> None:
    # 1. --only-manual-slots must NOT deduct a spool whose saved remain_source == 'rfid' even after live bay loses RFID
    inv = tmp_path / "rfid_drop_inv.json"
    _run_cli(["add", "--file", str(inv), "--code", "10601", "--qty", "1"], capsys)
    # First sync while RFID is healthy -> sets remain_grams=480, remain_source='rfid' + saves bay_state['A3']
    ams_ok = tmp_path / "ams_ok.json"
    ams_ok.write_text(json.dumps({
        "printer": {"model": "P2S", "state": "IDLE"},
        "ams_slots": [
            {"slot": 3, "label": "A3", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "rfid_verified": True, "rfid_uuid": "UUID_BLUE_1", "remain_grams": 480.0, "remain_unknown": False},
        ],
    }), encoding="utf-8")
    rc, _ = _run_cli(["sync-ams", "--file", str(inv), "--ams-status", str(ams_ok)], capsys)
    assert rc == 0

    # Bay A3 loses RFID reading -> recovered via bay_memory with rfid_verified=False
    ams_lost = tmp_path / "ams_lost.json"
    ams_lost.write_text(json.dumps({
        "printer": {"model": "P2S", "state": "FINISH"},
        "ams_slots": [
            {"slot": 3, "label": "A3", "present": True, "hex": "#000000", "type": "", "state": 9, "rfid_verified": False, "needs_manual_assignment": True},
        ],
    }), encoding="utf-8")
    arch = tmp_path / "job.gcode.3mf"
    with zipfile.ZipFile(arch, "w") as zf:
        zf.writestr("Metadata/slice_info.config", '<config><plate><metadata key="index" value="1" /><filament id="3" type="PLA" color="#0A2989" used_g="20.0" /></plate></config>')

    rc, res = _run_cli([
        "log-usage",
        "--file", str(inv),
        "--from-3mf", str(arch),
        "--ams-status", str(ams_lost),
        "--only-manual-slots",
    ], capsys)
    assert rc == 0
    assert res["deducted"] == []
    assert any(s["slot"] == 3 and s["reason"] == "rfid_tracked_spool" for s in res["skipped"])
    saved = json.loads(inv.read_text(encoding="utf-8"))
    assert saved["spools"][0]["remain_grams"] == 480.0

    # 2. Group with known low weight (100g) + unknown backup record must appear in verify_first (not silently disappear)
    inv_mix = tmp_path / "mixed_unknown.json"
    _run_cli(["add", "--file", str(inv_mix), "--id", "white_known", "--code", "10100", "--qty", "1", "--remain-grams", "100"], capsys)
    _run_cli(["add", "--file", str(inv_mix), "--id", "white_unknown", "--code", "10100", "--qty", "1"], capsys)
    rc, rec = _run_cli(["recommend-reorder", "--file", str(inv_mix)], capsys)
    assert rc == 0
    assert rec["required_reorders"] == []
    assert any(
        v["id"] in ("white_known", "white_unknown")
        and v["action"] == "weigh_or_eyeball"
        and v["reason"] == "low_known_with_unknown_backup"
        and v["total_remain_grams"] == 100.0
        for v in rec["verify_first"]
    )


def test_external_spools_sync_inventory_history_and_plan_swaps(tmp_path: Path, capsys) -> None:
    inv = tmp_path / "ext_inv.json"
    # 1. sync-ams with H2C Ext-L must save and reload cleanly (no SLOT_LABEL_RE SpoolError).
    h2c_status = {
        "printer": {"model": "O1C2", "profile": "h2c"},
        "ams_slots": [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "state": 11, "rfid_verified": True, "remain_grams": 800.0, "remain_unknown": False, "nozzle": "right"},
            {"slot": 9, "label": "Ext-L", "ams_type": "external", "present": True, "hex": "#D4E86A", "type": "PLA", "sub_brand": "", "state": 0, "rfid_verified": False, "remain_grams": None, "remain_unknown": True, "needs_manual_assignment": False, "slot_assignment_source": "manual", "nozzle": "left"},
        ],
    }
    st_file = tmp_path / "h2c_status.json"
    st_file.write_text(json.dumps(h2c_status), encoding="utf-8")
    rc, sync_res = _run_cli(["sync-ams", "--file", str(inv), "--ams-status", str(st_file), "--trust-manual"], capsys)
    assert rc == 0 and sync_res["verdict"] == "OK"
    loaded_data, exists = bambu_spools.load_inventory(inv)
    assert exists and "EXT-L" in loaded_data["bay_state"]

    # pin-slot accepts Ext-L cleanly.
    rc, pin_res = _run_cli(["pin-slot", "--file", str(inv), "--slot", "Ext-L", "--id", "ams_pla_d4e86a"], capsys)
    assert rc == 0 and pin_res["slot"] == "EXT-L"

    # 2. Raw MQTT snapshot parsing in _parse_snapshot_trays extracts vir_slot external spools.
    raw_snap = {
        "observed_at": "2026-12-18T01:00:00Z",
        "job_name": "ext_job",
        "raw": {
            "ams": {"ams": [{"id": "0", "info": "2003", "tray": [{"id": "0", "tray_color": "FFFFFFFF", "tray_type": "PLA", "state": 11, "remain": 80, "tray_weight": "1000"}]}], "tray_exist_bits": "1"},
            "vir_slot": [{"id": "254", "tray_type": "PLA", "tray_color": "D4E86AFF", "remain": -1, "tray_weight": "0"}],
        },
    }
    _, jn, trays = bambu_spools._parse_snapshot_trays(raw_snap)
    assert jn == "ext_job"
    assert any(t["label"] == "EXT-L" and t["slot"] == 5 and t["hex"] == "#D4E86A" for t in trays)

    # 3. reconcile-history uses snapshot slot->label map so A1 external slot 5 deducts EXT, NOT pinned B1.
    inv_hist = tmp_path / "hist_inv.json"
    _run_cli(["add", "--file", str(inv_hist), "--id", "ext_green", "--brand", "Generic", "--material", "PLA", "--name", "Ext Green", "--hex", "#00AE42", "--qty", "1", "--remain-grams", "500"], capsys)
    _run_cli(["add", "--file", str(inv_hist), "--id", "b1_green", "--brand", "Generic", "--material", "PLA", "--name", "B1 Green", "--hex", "#00AE42", "--qty", "1", "--remain-grams", "500"], capsys)
    _run_cli(["pin-slot", "--file", str(inv_hist), "--slot", "B1", "--id", "b1_green"], capsys)
    _run_cli(["pin-slot", "--file", str(inv_hist), "--slot", "Ext", "--id", "ext_green"], capsys)

    scan_dir = tmp_path / "runs"
    scan_dir.mkdir()
    arch = scan_dir / "ext_print.gcode.3mf"
    with zipfile.ZipFile(arch, "w") as zf:
        zf.writestr("Metadata/slice_info.config", '<config><plate><metadata key="index" value="1" /><filament id="5" type="PLA" color="#00AE42" used_g="25.0" /></plate></config>')
    hist_file = tmp_path / "history.json"
    hist_file.write_text(
        json.dumps({
            "snapshots": [
                {
                    "observed_at": "2026-12-18T02:00:00Z",
                    "job_name": "ext_print",
                    "ams_slots": [
                        {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "state": 11},
                        {"slot": 5, "label": "Ext", "present": True, "hex": "#00AE42", "type": "PLA", "state": 0},
                    ],
                }
            ],
            "jobs": [{"job_key": "job_ext_5", "name": "ext_print"}],
        }),
        encoding="utf-8",
    )
    rc, rec_res = _run_cli(
        ["reconcile-history", "--file", str(inv_hist), "--snapshots-json", str(hist_file), "--scan-3mf-dir", str(scan_dir), "--apply-usage"],
        capsys,
    )
    assert rc == 0 and len(rec_res["applied_usage"]) == 1
    assert rec_res["applied_usage"][0]["spool_id"] == "ext_green"
    saved_hist = {sp["id"]: sp["remain_grams"] for sp in json.loads(inv_hist.read_text())["spools"]}
    assert saved_hist["ext_green"] == 475.0 and saved_hist["b1_green"] == 500.0

    # 4. plan-swaps with 5 colors loaded across A1-A4 + Ext under --slots 4 must not report ready_without_swaps=True.
    inv_sw = tmp_path / "swap_ext.json"
    for code in ("10100", "10101", "10200", "10601", "10501"):
        _run_cli(["add", "--file", str(inv_sw), "--code", code, "--qty", "1"], capsys)
    ams_5 = tmp_path / "ams_5.json"
    ams_5.write_text(json.dumps({
        "printer": {"model": "N2S", "profile": "a1"},
        "ams_slots": [
            {"slot": 1, "label": "A1", "present": True, "hex": "#FFFFFF", "type": "PLA", "sub_brand": "PLA Basic", "state": 11, "rfid_verified": True},
            {"slot": 2, "label": "A2", "present": True, "hex": "#000000", "type": "PLA", "sub_brand": "PLA Basic", "state": 11, "rfid_verified": True},
            {"slot": 3, "label": "A3", "present": True, "hex": "#C12E1F", "type": "PLA", "sub_brand": "PLA Basic", "state": 11, "rfid_verified": True},
            {"slot": 4, "label": "A4", "present": True, "hex": "#0A2989", "type": "PLA", "sub_brand": "PLA Basic", "state": 11, "rfid_verified": True},
            {"slot": 5, "label": "Ext", "ams_type": "external", "present": True, "hex": "#00AE42", "type": "PLA", "sub_brand": "PLA Basic", "state": 0, "rfid_verified": False},
        ],
    }), encoding="utf-8")
    rc, sw4 = _run_cli(["plan-swaps", "--file", str(inv_sw), "--ams-status", str(ams_5), "--slots", "4", "--colors", "Jade White,Black,Red,Blue,Bambu Green"], capsys)
    assert rc == 0
    assert sw4["fits_ams_slots"] is False
    assert sw4["can_print_with_owned_spools"] is False
    assert sw4["ready_without_swaps"] is False
    assert len(sw4["overflow_colors"]) == 1
    rc, sw5 = _run_cli(["plan-swaps", "--file", str(inv_sw), "--ams-status", str(ams_5), "--slots", "5", "--colors", "Jade White,Black,Red,Blue,Bambu Green"], capsys)
    assert rc == 0 and sw5["fits_ams_slots"] is True and sw5["ready_without_swaps"] is True

    # 5. reconcile-history keeps ordinary A4 fallback when snapshots only report slots 1-3 (pinned A4 + two same-color spools).
    inv_a4 = tmp_path / "a4_pin_inv.json"
    _run_cli(["add", "--file", str(inv_a4), "--id", "white_1", "--code", "10100", "--qty", "1", "--remain-grams", "500"], capsys)
    _run_cli(["add", "--file", str(inv_a4), "--id", "white_2", "--code", "10100", "--qty", "1", "--remain-grams", "500"], capsys)
    _run_cli(["pin-slot", "--file", str(inv_a4), "--slot", "A4", "--id", "white_2"], capsys)
    scan_a4 = tmp_path / "runs_a4"
    scan_a4.mkdir()
    arch_a4 = scan_a4 / "slot4_print.gcode.3mf"
    with zipfile.ZipFile(arch_a4, "w") as zf:
        zf.writestr("Metadata/slice_info.config", '<config><plate><metadata key="index" value="1" /><filament id="4" type="PLA" color="#FFFFFF" used_g="15.0" /></plate></config>')
    hist_a4 = tmp_path / "hist_a4.json"
    hist_a4.write_text(
        json.dumps({
            "snapshots": [
                {
                    "observed_at": "2026-12-18T03:00:00Z",
                    "job_name": "slot4_print",
                    "ams_slots": [
                        {"slot": 1, "label": "A1", "present": True, "hex": "#000000", "type": "PLA", "state": 11},
                        {"slot": 2, "label": "A2", "present": True, "hex": "#C12E1F", "type": "PLA", "state": 11},
                        {"slot": 3, "label": "A3", "present": True, "hex": "#0A2989", "type": "PLA", "state": 11},
                    ],
                }
            ],
            "jobs": [{"job_key": "job_a4_pin", "name": "slot4_print"}],
        }),
        encoding="utf-8",
    )
    rc, rec_a4 = _run_cli(
        ["reconcile-history", "--file", str(inv_a4), "--snapshots-json", str(hist_a4), "--scan-3mf-dir", str(scan_a4), "--apply-usage"],
        capsys,
    )
    assert rc == 0 and len(rec_a4["applied_usage"]) == 1
    assert rec_a4["applied_usage"][0]["spool_id"] == "white_2"
    saved_a4 = {sp["id"]: sp["remain_grams"] for sp in json.loads(inv_a4.read_text())["spools"]}
    assert saved_a4["white_2"] == 485.0 and saved_a4["white_1"] == 500.0
