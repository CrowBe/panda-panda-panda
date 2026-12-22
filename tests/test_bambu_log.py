"""Offline tests for scripts/bambu_log.py (atomic print history, archive SHA verification, outcome stats)."""

from __future__ import annotations

import hashlib
import json
import sys
import threading
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bambu_log  # noqa: E402
import bambu_context  # noqa: E402
import bambu_measurements  # noqa: E402
import bambu_release  # noqa: E402
from test_bambu_release import Device, approve, attempt, candidate, studio  # noqa: E402,F401


def test_track_requires_matching_automated_job(attempt, capsys):
    device = Device()
    approve(attempt, device)
    bambu_release.dispatch(attempt, device)
    assert bambu_log.main(["track", attempt, "--job-id", "other"]) == 2
    assert bambu_log.query_log(bambu_log.default_log_path())["count"] == 0
    capsys.readouterr()
    assert bambu_log.main(["track", attempt, "--job-id", "job-1"]) == 0
    entry = json.loads(capsys.readouterr().out)["entry"]
    assert entry["delivery"] == "confirmed_running" and entry["outcome_source"] == "operator_reported"


def test_operator_tracking_is_idempotent_and_preserves_cancellation(attempt, capsys):
    args = ["track", attempt, "--job-id", "job-7"]
    assert bambu_log.main(args) == 2  # review is not a running print
    job = bambu_release.handoff(attempt, {"magnet": 2})
    assert bambu_log.main(args) == 2  # no final Studio plate
    capsys.readouterr()
    args += ["--final-plate", job["plates"][0]["sliced"]]
    assert bambu_log.main(args) == 0
    entry = json.loads(capsys.readouterr().out)["entry"]
    assert entry["attempt_id"] == attempt and entry["job_id"] == "job-7"
    assert entry["delivery"] == "operator_reported" and entry["outcome"] == "started"
    assert bambu_log.main(["track", attempt, "--job-id", "job-8", *args[-2:]]) == 2
    capsys.readouterr()
    update = ["update-outcome", "--id", entry["id"], "--outcome"]
    assert bambu_log.main(update + ["started", "--progress", "45", "--hms-code", "0700-8006"]) == 0
    paused = json.loads(capsys.readouterr().out)
    assert paused["entry"]["progress_pct"] == 45 and paused["recovery"][0]["runbook_steps"]
    assert bambu_log.main(update + ["canceled"]) == 0
    assert bambu_log.main(args) == 0
    assert bambu_log.main(update + ["success"]) == 2
    path = bambu_log.default_log_path()
    with pytest.raises(bambu_log.LogError):
        bambu_log.record_entry(path, name="duplicate", job_key=entry["job_key"], outcome="success")
    assert bambu_log.query_log(path, outcome="canceled")["count"] == 1
    assert bambu_log.compute_stats(path)["overall_success_rate_pct"] == 0


def test_reconfirming_legacy_spool_label_replaces_only_matching_fit(tmp_path, monkeypatch):
    monkeypatch.setenv("PPP_HOME", str(tmp_path))
    history = tmp_path / "data" / "tolerance_history.json"
    history.parent.mkdir()
    old = dict(printer="a1_mini", material="petg hf", nozzle_mm=0.4, start_mm=0.2,
               measurement_name="clearance", confirmed_mm=0.25)
    history.write_text(json.dumps({"entries": {
        "a1_mini|petg hf|0.40|0.200": old,
        "a1_mini|petg hf|0.60|0.200": dict(old, nozzle_mm=0.6),
    }}))
    assert bambu_measurements.suggest_clearance(0.2, "a1_mini", "petg-hf", 0.4, history)["suggested_mm"] == 0.25
    ledger = tmp_path / "measurements.json"
    bambu_measurements.record_measurement(ledger, "clearance", 0.2, "coupon", provisional=True)
    bambu_measurements.confirm_measurement(ledger, "clearance", 0.3, "a1_mini", "PETG HF", 0.4, history)
    bambu_context.main(["register", "--alias", "desk", "--printer", "a1_mini", "--nozzle", "0.4"])
    fits = bambu_context.snapshot(target="desk", material="petg-hf")["fits"]["entries"]
    assert [fit["confirmed_mm"] for fit in fits] == [0.3]
    assert len(json.loads(history.read_text())["entries"]) == 2
    assert bambu_measurements.suggest_clearance(0.2, "a1_mini", "petg-hf", 0.6, history)["suggested_mm"] == 0.25


@pytest.mark.parametrize("candidate,label,other", [
    ("pla", "PLA", "PETG"), ("petg-hf", "PETG HF", "PETG"), ("pla-matte", "PLA Matte", "PLA"),
], indirect=["candidate"])
def test_finished_attempt_fit_and_fix_reach_only_matching_brief(attempt, label, other, tmp_path, capsys):
    job = bambu_release.handoff(attempt, {"magnet": 2})
    archive = job["plates"][0]["sliced"]
    assert bambu_log.main(["track", attempt, "--job-id", "job-9", "--final-plate", archive]) == 0
    entry_id = json.loads(capsys.readouterr().out)["entry"]["id"]
    ledger = tmp_path / "measurements.json"
    bambu_measurements.record_measurement(ledger, "clearance", 0.2, "private", provisional=True)
    fit = ["confirm-fit", "--id", entry_id, "--measurements", str(ledger), "--name", "clearance", "--chosen-mm", "0.3"]
    assert bambu_log.main(fit) == 2
    for _ in range(2):
        assert bambu_log.main(["update-outcome", "--id", entry_id, "--outcome", "success", "--fix", "added brim"]) == 0
    assert bambu_log.compute_stats(bambu_log.default_log_path())["total_weight_g"] == 3.03
    assert bambu_log.main(fit + ["--material", other]) == 2
    assert bambu_log.main(fit if label == "PLA" else fit + ["--material", label]) == 0
    history = tmp_path / "data" / "tolerance_history.json"
    suggestion = bambu_measurements.suggest_clearance(0.2, "a1_mini", label, history_path=history)
    assert suggestion["suggested_mm"] == 0.3
    for name, printer in (("desk", "a1_mini"), ("large", "p2s")):
        assert bambu_context.main(["register", "--alias", name, "--printer", printer, "--nozzle", "0.4"]) == 0
    assert bambu_context.main(["register", "--alias", "unknown-nozzle", "--printer", "a1_mini"]) == 0
    capsys.readouterr()
    for target, material in (("desk", label), ("desk", label.replace(" ", "-")), ("desk", other),
                             ("large", label), ("unknown-nozzle", label)):
        assert bambu_context.main(["brief", "--target", target, "--material", material, "--include", "history", "--json"]) == 0
        brief = json.loads(capsys.readouterr().out)
        if target == "desk" and material != other:
            assert brief["fits"][0]["confirmed_mm"] == 0.3 and brief["fixes"] == ["Added brim"]
        else:
            assert brief["fits"] == brief["fixes"] == []


def _make_sliced_3mf(path: Path) -> str:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "Metadata/project_settings.config",
            json.dumps(
                {
                    "printer_model": "Bambu Lab P1S",
                    "printer_settings_id": "Bambu Lab P1S 0.4 nozzle",
                    "print_settings_id": "0.20mm Standard @BBL X1C",
                    "nozzle_diameter": ["0.4"],
                    "filament_type": ["PETG", "PETG"],
                }
            ),
        )
        zf.writestr(
            "Metadata/slice_info.config",
            (
                '<config><plate>'
                '<metadata key="index" value="1"/>'
                '<metadata key="prediction" value="3600"/>'
                '<metadata key="weight" value="42.5"/>'
                '<object identify_id="100" name="bracket" skipped="false"/>'
                '</plate></config>'
            ),
        )
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_record_from_3mf_verdict_and_idempotency(tmp_path: Path) -> None:
    log_file = tmp_path / "print_log.json"
    arch = tmp_path / "bracket.gcode.3mf"
    sha = _make_sliced_3mf(arch)

    verdict_file = tmp_path / "slice-gate-verdict.json"
    verdict_file.write_text(
        json.dumps(
            {
                "verdict": "PROCEED",
                "exported_3mf_path": str(arch),
                "exported_3mf_sha256": sha,
                "slice_summary": {"prediction_seconds": 3600, "weight_g": 42.5, "object_count": 1},
                "plate_objects": [{"identify_id": 100, "name": "bracket", "skipped": False}],
                "waste_and_cost": {"estimated_filament_cost_usd": 0.95, "waste_ratio_pct": 12.4},
            }
        ),
        encoding="utf-8",
    )

    res1 = bambu_log.record_entry(
        log_file,
        from_3mf=arch,
        slice_verdict=verdict_file,
        job_key="job_bracket_01",
        notes="first run",
    )
    assert res1["verdict"] == "OK" and res1["action"] == "created"
    entry = res1["entry"]
    assert entry["printer"] == "p1s"
    assert entry["preset"] == "0.20mm Standard @BBL X1C"
    assert entry["materials"] == ["PETG"]
    assert entry["weight_g"] == 42.5
    assert entry["estimated_cost_usd"] == 0.95
    assert entry["waste_ratio_pct"] == 12.4

    # Re-recording with same job_key updates idempotently without duplicate rows
    res2 = bambu_log.record_entry(
        log_file,
        from_3mf=arch,
        slice_verdict=verdict_file,
        job_key="job_bracket_01",
        notes="updated note",
    )
    assert res2["action"] == "updated"
    q = bambu_log.query_log(log_file)
    assert q["count"] == 1
    assert q["entries"][0]["notes"] == "updated note"


def test_record_rejects_blocked_or_mismatched_verdict(tmp_path: Path) -> None:
    log_file = tmp_path / "print_log.json"
    arch = tmp_path / "bracket.gcode.3mf"
    _make_sliced_3mf(arch)

    bad_verdict = tmp_path / "blocked.json"
    bad_verdict.write_text(json.dumps({"verdict": "BLOCKED"}), encoding="utf-8")
    with pytest.raises(bambu_log.LogError, match="Refusing to log failed/blocked"):
        bambu_log.record_entry(log_file, from_3mf=arch, slice_verdict=bad_verdict)

    stale_verdict = tmp_path / "stale.json"
    stale_verdict.write_text(
        json.dumps({"verdict": "PROCEED", "exported_3mf_sha256": "deadbeef" * 8}),
        encoding="utf-8",
    )
    with pytest.raises(bambu_log.LogError, match="SHA-256 mismatch"):
        bambu_log.record_entry(log_file, from_3mf=arch, slice_verdict=stale_verdict)

    unidentified_verdict = tmp_path / "no_id.json"
    unidentified_verdict.write_text(json.dumps({"verdict": "PROCEED"}), encoding="utf-8")
    with pytest.raises(bambu_log.LogError, match="lacks exported_3mf_sha256"):
        bambu_log.record_entry(log_file, from_3mf=arch, slice_verdict=unidentified_verdict)

    with pytest.raises(bambu_log.LogError, match="Invalid weight_g"):
        bambu_log.record_entry(log_file, name="bad_weight", weight_g=-5.0)


def test_update_outcome_query_and_stats(tmp_path: Path) -> None:
    log_file = tmp_path / "print_log.json"
    r1 = bambu_log.record_entry(log_file, name="vase", printer="p1s", material="PETG", weight_g=50.0, prediction_seconds=3600)
    r2 = bambu_log.record_entry(log_file, name="clip", printer="p1s", material="PETG", weight_g=10.0, prediction_seconds=900, outcome="success")

    upd = bambu_log.update_outcome(
        log_file,
        entry_id=r1["entry"]["id"],
        outcome="failed",
        failure_mode="adhesion_lift",
        hms_codes=["0700-8006"],
        fix_applied="5mm outer brim",
    )
    assert upd["entry"]["outcome"] == "failed"
    assert upd["entry"]["hms_codes"] == ["0700-8006"]

    q = bambu_log.query_log(log_file, printer="p1s", outcome="failed")
    assert q["count"] == 1 and q["entries"][0]["id"] == r1["entry"]["id"]

    st = bambu_log.compute_stats(log_file)
    assert st["total_prints"] == 2
    assert st["overall_success_rate_pct"] == 50.0
    assert st["by_printer"]["p1s"]["success_rate_pct"] == 50.0
    assert st["failure_modes"]["adhesion_lift"]["fixes"] == ["5mm outer brim"]
    assert r2["entry"]["id"] != r1["entry"]["id"]


def test_concurrent_record_preserves_every_entry(tmp_path: Path) -> None:
    log_file = tmp_path / "concurrent.json"
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            bambu_log.record_entry(log_file, name=f"part_{idx}", printer="x1c", material="PLA", weight_g=10.0)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert bambu_log.query_log(log_file, limit=50)["count"] == 8


def test_greptile_pr22_nozzle_preservation_used_materials_and_hash_only_verdicts(tmp_path: Path) -> None:
    log_file = tmp_path / "print_log.json"

    # 1. Re-recording by job_key without --nozzle must preserve existing 0.6 nozzle
    bambu_log.record_entry(log_file, name="hook", printer="p1s", nozzle_mm="0.6", job_key="job_nozzle", notes="v1")
    upd = bambu_log.record_entry(log_file, name="hook", job_key="job_nozzle", notes="v2")
    assert upd["action"] == "updated"
    assert upd["entry"]["nozzle_mm"] == "0.6"
    assert upd["entry"]["notes"] == "v2"

    # 2. Only materials actually used on the selected plate enter history (not unused configured PETG slot)
    arch = tmp_path / "pla_only_in_dual_project.gcode.3mf"
    proj = {
        "printer_model": "Bambu Lab P1S",
        "nozzle_diameter": ["0.4"],
        "print_settings_id": "0.20mm Standard @BBL X1C",
        "filament_type": ["PLA", "PETG"],
    }
    slice_info = (
        '<config><plate>'
        '<metadata key="index" value="1"/>'
        '<metadata key="prediction" value="1200"/>'
        '<metadata key="weight" value="18.0"/>'
        '<filament id="1" type="PLA" used_g="18.0"/>'
        '<filament id="2" type="PETG" used_g="0.0"/>'
        '</plate></config>'
    )
    with zipfile.ZipFile(arch, "w") as zf:
        zf.writestr("Metadata/project_settings.config", json.dumps(proj))
        zf.writestr("Metadata/slice_info.config", slice_info)

    rec = bambu_log.record_entry(log_file, from_3mf=arch)
    assert rec["entry"]["materials"] == ["PLA"]

    # 3. Unsliced .3mf with extruder=1 (PLA) and paint_color="8" (slot 2 = PETG) must include both PLA and PETG
    painted_arch = tmp_path / "painted_unsliced.3mf"
    with zipfile.ZipFile(painted_arch, "w") as zf:
        zf.writestr(
            "Metadata/project_settings.config",
            json.dumps(
                {
                    "printer_model": "Bambu Lab P1S",
                    "nozzle_diameter": ["0.4"],
                    "filament_type": ["PLA", "PETG", "ABS"],
                }
            ),
        )
        zf.writestr(
            "Metadata/model_settings.config",
            '<config><object id="1"><metadata key="extruder" value="1"/></object></config>',
        )
        zf.writestr(
            "3D/Objects/object_1.model",
            '<model><resources><object id="1"><mesh><triangles>'
            '<triangle v1="0" v2="1" v3="2" paint_color="8"/>'
            '</triangles></mesh></object></resources></model>',
        )
    rec_painted = bambu_log.record_entry(log_file, from_3mf=painted_arch)
    assert rec_painted["entry"]["materials"] == ["PETG", "PLA"]

    # 4. Path-only verdict without content SHA-256 hash must be rejected
    path_only_verdict = tmp_path / "path_only.json"
    path_only_verdict.write_text(
        json.dumps({"verdict": "PROCEED", "exported_3mf_path": str(arch.resolve())}),
        encoding="utf-8",
    )
    with pytest.raises(bambu_log.LogError, match="lacks exported_3mf_sha256/input_sha256"):
        bambu_log.record_entry(log_file, from_3mf=arch, slice_verdict=path_only_verdict)
