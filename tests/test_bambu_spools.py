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
