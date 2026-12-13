"""Unit tests for pure-stdlib bambu_spools.py filament shelf inventory & swap planner."""

from __future__ import annotations

import json
import sys
import threading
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
