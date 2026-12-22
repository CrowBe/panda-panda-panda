#!/usr/bin/env python3
"""Pure-stdlib queryable local print history, outcome tracker, and failure-pattern memory."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bambu_hms  # noqa: E402
import bambu_measurements  # noqa: E402
import bambu_preflight  # noqa: E402
import bambu_printers  # noqa: E402
import bambu_release  # noqa: E402


VALID_OUTCOMES = ("started", "success", "failed", "canceled", "skipped_objects")
_PAINT_ATTR_RE = re.compile(r'paint_color="([^"]+)"')
_PAINT_CODE_TO_SLOT = {code: slot for slot, code in bambu_printers.SLOT_TO_PAINT_CODE.items()}


class LogError(ValueError):
    """Raised on print-log validation, schema, or verdict-integrity errors."""


def default_log_path() -> Path:
    base = Path(os.environ.get("PPP_HOME") or (Path.home() / ".panda-panda-panda"))
    return base / "print_log.json"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


@contextmanager
def _log_lock(log_path: Path) -> Iterator[None]:
    """Serialize read-modify-write updates with a cross-platform sidecar lock."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = log_path.with_name(f"{log_path.name}.lock")
    with lock_path.open("a+b") as lock_fh:
        if os.name == "nt":
            import msvcrt

            lock_fh.seek(0)
            msvcrt.locking(lock_fh.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_fh.seek(0)
                msvcrt.locking(lock_fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".print_log_", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, indent=2) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp_path), str(path))
    except Exception:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def _empty_store() -> Dict[str, Any]:
    return {
        "schema_version": "1.0",
        "updated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "entries": [],
    }


def load_log(path: Path) -> Tuple[Dict[str, Any], bool]:
    if not path.is_file():
        return _empty_store(), False
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LogError(f"Malformed print log JSON at {path}: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("entries"), list):
        raise LogError(f"Invalid print log schema at {path}: expected top-level 'entries' list.")
    return raw, True


def _extract_3mf_summary(path: Path, plate_index: Optional[int] = None) -> Dict[str, Any]:
    if not path.is_file():
        raise LogError(f"3MF file not found: {path}")
    out: Dict[str, Any] = {
        "archive_path": str(path.resolve()),
        "archive_sha256": _sha256_file(path),
        "name": path.name.removesuffix(".gcode.3mf").removesuffix(".3mf"),
    }
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            proj_ftypes: List[str] = []
            if "Metadata/project_settings.config" in names:
                proj = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))
                profile = bambu_printers.printer_from_project(proj)
                if profile is not None:
                    out["printer"] = profile.key
                nz = bambu_printers.project_nozzle(proj)
                if nz is not None:
                    out["nozzle_mm"] = nz
                if proj.get("print_settings_id"):
                    out["preset"] = str(proj["print_settings_id"])
                ftypes = proj.get("filament_type")
                if isinstance(ftypes, list):
                    proj_ftypes = [str(t).strip().upper() for t in ftypes]

            used_materials: List[str] = []
            has_plate_filament_telemetry = False
            if "Metadata/slice_info.config" in names:
                root = ET.fromstring(zf.read("Metadata/slice_info.config").decode("utf-8"))
                try:
                    plate, _ = bambu_preflight._select_plate_from_xml(root, plate_index=plate_index)
                except ValueError:
                    plate = None
                if plate is not None:
                    for meta in plate.findall("metadata"):
                        k = meta.attrib.get("key")
                        v = meta.attrib.get("value")
                        if k == "prediction" and v is not None:
                            try:
                                out["prediction_seconds"] = int(round(float(v)))
                            except ValueError:
                                pass
                        elif k == "weight" and v is not None:
                            try:
                                out["weight_g"] = round(float(v), 2)
                            except ValueError:
                                pass
                    objs = plate.findall("object")
                    if objs:
                        out["object_count"] = len(objs)
                    # Only record materials actually used by the selected plate (never unused configured slots).
                    filament_els = plate.findall("filament")
                    if filament_els:
                        has_plate_filament_telemetry = True
                    for fel in filament_els:
                        try:
                            ug = float(fel.attrib.get("used_g", "0"))
                            used_m = float(fel.attrib.get("used_m", "0"))
                        except ValueError:
                            ug, used_m = 0.0, 0.0
                        if ug <= 0.0 and used_m <= 0.0:
                            continue
                        ftype = str(fel.attrib.get("type") or "").strip().upper()
                        if not ftype:
                            try:
                                fid = int(fel.attrib.get("id", "0"))
                                if 1 <= fid <= len(proj_ftypes):
                                    ftype = proj_ftypes[fid - 1]
                            except ValueError:
                                ftype = ""
                        if ftype:
                            used_materials.append(ftype)
            if not has_plate_filament_telemetry and "Metadata/model_settings.config" in names and proj_ftypes:
                # Unsliced .3mf (or slice_info without <filament> tags): collect both model_settings extruders
                # and any filament slots referenced by paint_color attributes in .model XMLs.
                try:
                    mroot = ET.fromstring(zf.read("Metadata/model_settings.config").decode("utf-8"))
                    used_slots: List[int] = []
                    for meta in mroot.iter("metadata"):
                        if meta.attrib.get("key") == "extruder":
                            val = str(meta.attrib.get("value") or "").strip()
                            if val.isdigit():
                                used_slots.append(int(val))
                    unmapped_paint = False
                    for member in names:
                        if not member.endswith(".model"):
                            continue
                        with zf.open(member, "r") as mfh:
                            for raw_line in mfh:
                                if b'paint_color="' not in raw_line:
                                    continue
                                line_txt = raw_line.decode("utf-8", errors="ignore")
                                for code in _PAINT_ATTR_RE.findall(line_txt):
                                    slot = _PAINT_CODE_TO_SLOT.get(code)
                                    if slot is not None:
                                        used_slots.append(slot)
                                    elif code.strip():
                                        unmapped_paint = True
                    if unmapped_paint:
                        # Complex subdivided brush paint_color token: do not drop painted slots.
                        used_materials.extend(m for m in proj_ftypes if m)
                        has_plate_filament_telemetry = True
                    elif used_slots:
                        has_plate_filament_telemetry = True
                        for slot_id in sorted(set(used_slots)):
                            if 1 <= slot_id <= len(proj_ftypes) and proj_ftypes[slot_id - 1]:
                                used_materials.append(proj_ftypes[slot_id - 1])
                except ET.ParseError:
                    pass

            if used_materials:
                out["materials"] = sorted(set(used_materials))
            elif proj_ftypes and not has_plate_filament_telemetry:
                out["materials"] = sorted({m for m in proj_ftypes if m})
    except (zipfile.BadZipFile, OSError, json.JSONDecodeError, ET.ParseError, UnicodeDecodeError) as exc:
        raise LogError(f"Failed to read metadata from {path}: {exc}") from exc
    return out


def _validate_and_load_verdict(verdict_path: Path, expected_3mf: Optional[Path] = None) -> Dict[str, Any]:
    if not verdict_path.is_file():
        raise LogError(f"Slice verdict JSON not found: {verdict_path}")
    try:
        data = json.loads(verdict_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LogError(f"Malformed slice verdict JSON at {verdict_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise LogError(f"Invalid slice verdict object at {verdict_path}")
    if data.get("verdict") != "PROCEED":
        raise LogError(
            f"Refusing to log failed/blocked slice verdict ({data.get('verdict')!r}) from {verdict_path.name}. "
            "Fix slice blockers before recording a print."
        )
    if expected_3mf is not None:
        actual_sha = _sha256_file(expected_3mf)
        recorded_exported_sha = data.get("exported_3mf_sha256")
        recorded_input_sha = data.get("input_sha256")
        if recorded_exported_sha:
            if actual_sha != recorded_exported_sha and actual_sha != recorded_input_sha:
                raise LogError(
                    f"Archive SHA-256 mismatch between {expected_3mf.name} ({actual_sha[:12]}...) "
                    f"and slice verdict {verdict_path.name} ({str(recorded_exported_sha)[:12]}...)."
                )
        elif recorded_input_sha:
            if actual_sha != recorded_input_sha:
                raise LogError(
                    f"Archive SHA-256 mismatch between {expected_3mf.name} ({actual_sha[:12]}...) "
                    f"and slice verdict input_sha256 ({str(recorded_input_sha)[:12]}...)."
                )
        else:
            raise LogError(
                f"Slice verdict {verdict_path.name} lacks exported_3mf_sha256/input_sha256 content hash "
                "and cannot verify archive identity against --from-3mf."
            )
    return data


def attempt_plate(attempt_id: str, final_plate: Optional[Path]) -> Tuple[dict, dict]:
    """Resolve the selected project, never the first plate by default or a job name."""
    job = bambu_release.load_attempt(attempt_id)
    plate = job["plates"][job["plate_id"] - 1]
    if job["state"] == "manual":
        if not final_plate:
            raise LogError("Review guide expired at handoff. Supply the operator's --final-plate.")
        # A Studio re-slice provides no fresh geometry or slice-gate verdict.
        checked = bambu_release.check_final_plate(attempt_id, final_plate)
        return job, dict(checked, packed=plate["packed"])
    if final_plate or job["state"] not in ("review", "approved", "running"):
        raise LogError(f"No matching plate for attempt in state {job['state']}")
    return job, plate


def record_entry(
    log_path: Path,
    *,
    name: Optional[str] = None,
    printer: Optional[str] = None,
    nozzle_mm: Optional[str] = None,
    preset: Optional[str] = None,
    material: Optional[str] = None,
    weight_g: Optional[float] = None,
    prediction_seconds: Optional[int] = None,
    cost_usd: Optional[float] = None,
    waste_ratio_pct: Optional[float] = None,
    outcome: str = "started",
    hardware: Optional[Sequence[str]] = None,
    notes: str = "",
    job_key: Optional[str] = None,
    from_3mf: Optional[Path] = None,
    slice_verdict: Optional[Path] = None,
    attempt_id: Optional[str] = None,
    job_id: Optional[str] = None,
    final_plate: Optional[Path] = None,
) -> Dict[str, Any]:
    """Create or idempotently update (when --job-key matches) a print log entry."""
    if outcome not in VALID_OUTCOMES:
        raise LogError(f"Invalid outcome {outcome!r}; expected one of {VALID_OUTCOMES}")

    tracking = {}
    if attempt_id is not None:
        job, plate = attempt_plate(attempt_id, final_plate)
        job_id = (job_id or "").strip()
        if not job_id or job["state"] not in ("running", "manual") or job.get("job_id", job_id) != job_id:
            raise LogError("Need a matching running job ID or operator-identified Studio job")
        job_key = "panda-" + hashlib.sha256(json.dumps([job["device"], job_id]).encode()).hexdigest()
        tracking = dict(attempt_id=attempt_id, candidate_id=job["candidate_id"], plate_id=job["plate_id"],
                        job_id=job_id, delivery="operator_reported" if final_plate else "confirmed_running",
                        outcome_source="operator_reported")
        name = ", ".join(plate["instances"].values())
        printer, nozzle_mm = job["printer"], str(job["nozzle_mm"])
        material = ",".join(sorted({s["material"] for s in plate["slot_map"]}))
        hardware = [op["name"] for op in plate["inserts"]]
        from_3mf = Path(plate["sliced"])
        cost_usd = plate["waste_and_cost"].get("estimated_filament_cost_usd")
        waste_ratio_pct = plate["waste_and_cost"].get("waste_ratio_pct")

    for label, num in (
        ("weight_g", weight_g),
        ("prediction_seconds", prediction_seconds),
        ("cost_usd", cost_usd),
        ("waste_ratio_pct", waste_ratio_pct),
    ):
        if num is not None and (not math.isfinite(float(num)) or float(num) < 0.0):
            raise LogError(f"Invalid {label}={num!r}; expected a finite non-negative number.")

    verdict_data: Dict[str, Any] = _validate_and_load_verdict(slice_verdict, expected_3mf=from_3mf) if slice_verdict else {}
    slice_summary = verdict_data.get("slice_summary") or {}
    verdict_plate = slice_summary.get("plate_index") if isinstance(slice_summary.get("plate_index"), int) else None
    meta_3mf: Dict[str, Any] = _extract_3mf_summary(from_3mf, plate_index=verdict_plate) if from_3mf else {}
    if tracking and meta_3mf["archive_sha256"] != plate["sliced_sha256"]:
        raise LogError("Final plate changed while tracking the job")
    waste_cost = verdict_data.get("waste_and_cost") or {}

    fallback_verdict_name = ""
    if verdict_data.get("input_name"):
        fallback_verdict_name = str(verdict_data["input_name"]).removesuffix(".gcode.3mf").removesuffix(".3mf")
    resolved_name = str(name or meta_3mf.get("name") or fallback_verdict_name).strip()
    if not resolved_name:
        raise LogError("Provide --name or --from-3mf to identify the print.")

    resolved_printer = str(printer or meta_3mf.get("printer") or "").strip().lower() or None
    if resolved_printer:
        resolved_printer = bambu_printers.get_printer(resolved_printer).key

    explicit_nozzle: Optional[str] = None
    if nozzle_mm is not None and str(nozzle_mm).strip():
        explicit_nozzle = str(nozzle_mm).strip()
    elif meta_3mf.get("nozzle_mm") is not None:
        explicit_nozzle = str(meta_3mf["nozzle_mm"]).strip()
    resolved_preset = str(preset or meta_3mf.get("preset") or "").strip() or None
    resolved_materials: List[str] = []
    if material:
        resolved_materials = [m.strip().upper() for m in material.split(",") if m.strip()]
    elif meta_3mf.get("materials"):
        resolved_materials = list(meta_3mf["materials"])

    resolved_weight = weight_g if weight_g is not None else (slice_summary.get("weight_g") if slice_summary.get("weight_g") is not None else meta_3mf.get("weight_g"))
    resolved_secs = prediction_seconds if prediction_seconds is not None else (slice_summary.get("prediction_seconds") if slice_summary.get("prediction_seconds") is not None else meta_3mf.get("prediction_seconds"))
    resolved_cost = cost_usd if cost_usd is not None else waste_cost.get("estimated_filament_cost_usd")
    resolved_waste = waste_ratio_pct if waste_ratio_pct is not None else waste_cost.get("waste_ratio_pct")

    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _log_lock(log_path):
        store, _ = load_log(log_path)
        entries: List[Dict[str, Any]] = store["entries"]
        existing: Optional[Dict[str, Any]] = None
        if job_key:
            for item in entries:
                if tracking and item.get("attempt_id") == attempt_id and item.get("job_key") != job_key:
                    raise LogError("Attempt already linked to another job")
                if item.get("job_key") == job_key:
                    existing = item
                    break

        if existing is not None:
            if tracking or existing.get("attempt_id"):
                if (not tracking or existing.get("attempt_id") != attempt_id or
                        existing.get("archive_sha256") != plate["sliced_sha256"]):
                    raise LogError("Job already recorded; cannot replace its attempt or plate")
                return {"verdict": "OK", "action": "unchanged", "log_path": str(log_path), "entry": existing}
            if existing["outcome"] == "canceled" and outcome not in ("started", "canceled"):
                raise LogError("Canceled job is closed; use a new job key for a retry")
            existing.update(
                {
                    "name": resolved_name,
                    "printer": resolved_printer or existing.get("printer"),
                    "nozzle_mm": explicit_nozzle or existing.get("nozzle_mm") or "0.4",
                    "preset": resolved_preset or existing.get("preset"),
                    "materials": resolved_materials or existing.get("materials") or [],
                    "weight_g": round(float(resolved_weight), 2) if resolved_weight is not None else existing.get("weight_g"),
                    "prediction_seconds": int(resolved_secs) if resolved_secs is not None else existing.get("prediction_seconds"),
                    "estimated_cost_usd": round(float(resolved_cost), 2) if resolved_cost is not None else existing.get("estimated_cost_usd"),
                    "waste_ratio_pct": round(float(resolved_waste), 1) if resolved_waste is not None else existing.get("waste_ratio_pct"),
                    "object_count": slice_summary.get("object_count") or meta_3mf.get("object_count") or existing.get("object_count"),
                    "plate_objects": verdict_data.get("plate_objects") or existing.get("plate_objects") or [],
                    "archive_path": meta_3mf.get("archive_path") or verdict_data.get("exported_3mf_path") or existing.get("archive_path"),
                    "archive_sha256": meta_3mf.get("archive_sha256") or verdict_data.get("exported_3mf_sha256") or existing.get("archive_sha256"),
                    "hardware": sorted(set(list(existing.get("hardware") or []) + [h.strip() for h in (hardware or []) if h.strip()])),
                    "updated_at": now_iso,
                }
            )
            if outcome != "started":
                existing["outcome"] = outcome
            if notes:
                existing["notes"] = notes
            action = "updated"
            record = existing
        else:
            record = {
                **tracking,
                "id": f"prt_{uuid.uuid4().hex[:10]}",
                "job_key": job_key,
                "created_at": now_iso,
                "updated_at": now_iso,
                "name": resolved_name,
                "printer": resolved_printer,
                "nozzle_mm": explicit_nozzle or "0.4",
                "preset": resolved_preset,
                "materials": resolved_materials,
                "weight_g": round(float(resolved_weight), 2) if resolved_weight is not None else None,
                "prediction_seconds": int(resolved_secs) if resolved_secs is not None else None,
                "estimated_cost_usd": round(float(resolved_cost), 2) if resolved_cost is not None else None,
                "waste_ratio_pct": round(float(resolved_waste), 1) if resolved_waste is not None else None,
                "object_count": slice_summary.get("object_count") or meta_3mf.get("object_count"),
                "plate_objects": verdict_data.get("plate_objects") or [],
                "archive_path": meta_3mf.get("archive_path") or verdict_data.get("exported_3mf_path"),
                "archive_sha256": meta_3mf.get("archive_sha256") or verdict_data.get("exported_3mf_sha256"),
                "hardware": sorted({h.strip() for h in (hardware or []) if h.strip()}),
                "outcome": outcome,
                "failure_mode": None,
                "hms_codes": [],
                "fix_applied": None,
                "notes": notes,
            }
            entries.append(record)
            action = "created"

        store["updated_at"] = now_iso
        _atomic_write_json(log_path, store)
    return {"verdict": "OK", "action": action, "log_path": str(log_path), "entry": record}


def update_outcome(
    log_path: Path,
    *,
    entry_id: str,
    outcome: str,
    failure_mode: Optional[str] = None,
    hms_codes: Optional[Sequence[str]] = None,
    fix_applied: Optional[str] = None,
    notes: Optional[str] = None,
    progress_pct: Optional[int] = None,
) -> Dict[str, Any]:
    if outcome not in VALID_OUTCOMES:
        raise LogError(f"Invalid outcome {outcome!r}; expected one of {VALID_OUTCOMES}")
    if progress_pct is not None and not 0 <= progress_pct <= 100:
        raise LogError("Expected progress from 0 to 100 percent")

    decoded_codes: List[str] = []
    recovery = []
    for tok in hms_codes or []:
        t = str(tok).strip()
        if not t:
            continue
        try:
            alert = bambu_hms.decode_code(t)
            decoded_codes.append(alert["code"])
            recovery.append(alert)
        except ValueError:
            decoded_codes.append(t)

    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _log_lock(log_path):
        store, exists = load_log(log_path)
        if not exists:
            raise LogError(f"Print log not found at {log_path}")
        target: Optional[Dict[str, Any]] = None
        for item in store["entries"]:
            if item.get("id") == entry_id or (item.get("job_key") and item.get("job_key") == entry_id):
                target = item
                break
        if target is None:
            raise LogError(f"Print log entry {entry_id!r} not found.")
        if target["outcome"] not in ("started", outcome) and (target.get("attempt_id") or target["outcome"] == "canceled"):
            raise LogError("Job already closed. Record a new job for a retry.")
        if progress_pct is not None or outcome == "success":
            target["progress_pct"] = 100 if outcome == "success" else progress_pct
        target["outcome"] = outcome
        target["updated_at"] = now_iso
        if failure_mode is not None:
            target["failure_mode"] = failure_mode.strip() or None
        if decoded_codes:
            existing_codes = list(target.get("hms_codes") or [])
            for c in decoded_codes:
                if c not in existing_codes:
                    existing_codes.append(c)
            target["hms_codes"] = existing_codes
        if fix_applied is not None:
            target["fix_applied"] = fix_applied.strip() or None
        if notes is not None:
            target["notes"] = notes.strip()
        store["updated_at"] = now_iso
        _atomic_write_json(log_path, store)
    return {"verdict": "OK", "log_path": str(log_path), "entry": target, "recovery": recovery}


def confirm_fit(log_path: Path, entry_id: str, ledger: Path, name: str, chosen_mm: float,
                material: Optional[str]) -> dict:
    """Record an operator's fit test with the actual plate's printer, nozzle and material."""
    store, _ = load_log(log_path)
    entry = next((e for e in store["entries"] if e["id"] == entry_id), None)
    if not entry or not entry.get("attempt_id") or entry["outcome"] != "success":
        raise LogError("Identify a completed, successful attempt before confirming physical fit")
    materials = [bambu_measurements.material_key(m) for m in entry["materials"]]
    selected = bambu_measurements.material_key(material) if material else materials[0] if len(materials) == 1 else None
    if selected not in materials or not math.isfinite(chosen_mm):
        raise LogError("Choose a measured value and one --material from this plate")
    return bambu_measurements.confirm_measurement(
        ledger, name, chosen_mm, entry["printer"], selected, float(entry["nozzle_mm"]),
        default_log_path().parent / "data" / "tolerance_history.json")


def query_log(
    log_path: Path,
    *,
    printer: Optional[str] = None,
    material: Optional[str] = None,
    outcome: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 25,
) -> Dict[str, Any]:
    store, exists = load_log(log_path)
    entries = list(store["entries"])
    if printer:
        pkey = bambu_printers.get_printer(printer).key
        entries = [e for e in entries if (e.get("printer") or "").lower() == pkey]
    if material:
        mat_q = bambu_measurements.material_key(material)
        entries = [e for e in entries if any(mat_q in bambu_measurements.material_key(str(m))
                                             for m in (e.get("materials") or []))]
    if outcome:
        out_q = outcome.strip().lower()
        entries = [e for e in entries if (e.get("outcome") or "").lower() == out_q]
    if search:
        sq = search.strip().lower()
        entries = [
            e for e in entries
            if sq in str(e.get("name") or "").lower()
            or sq in str(e.get("notes") or "").lower()
            or sq in str(e.get("failure_mode") or "").lower()
            or sq in str(e.get("fix_applied") or "").lower()
        ]
    entries.sort(key=lambda e: str(e.get("created_at") or ""), reverse=True)
    if limit > 0:
        entries = entries[:limit]
    return {
        "verdict": "OK",
        "log_path": str(log_path),
        "exists": exists,
        "count": len(entries),
        "entries": entries,
    }


def compute_stats(log_path: Path) -> Dict[str, Any]:
    store, exists = load_log(log_path)
    entries = store["entries"]
    completed = [e for e in entries if e.get("outcome") in ("success", "failed", "canceled", "skipped_objects")]
    successes = [e for e in completed if e.get("outcome") in ("success", "skipped_objects")]

    total_grams = round(sum(float(e["weight_g"]) for e in entries if isinstance(e.get("weight_g"), (int, float))), 2)
    total_hours = round(sum(float(e["prediction_seconds"]) for e in entries if isinstance(e.get("prediction_seconds"), (int, float))) / 3600.0, 2)
    total_cost = round(sum(float(e["estimated_cost_usd"]) for e in entries if isinstance(e.get("estimated_cost_usd"), (int, float))), 2)

    by_printer: Dict[str, Dict[str, Any]] = {}
    by_material: Dict[str, Dict[str, Any]] = {}
    failure_modes: Dict[str, Dict[str, Any]] = {}

    for e in entries:
        pk = str(e.get("printer") or "unknown")
        p_bucket = by_printer.setdefault(pk, {"total": 0, "completed": 0, "success": 0, "failed": 0, "grams": 0.0})
        p_bucket["total"] += 1
        if isinstance(e.get("weight_g"), (int, float)):
            p_bucket["grams"] = round(p_bucket["grams"] + float(e["weight_g"]), 2)
        oc = e.get("outcome")
        if oc in ("success", "failed", "canceled", "skipped_objects"):
            p_bucket["completed"] += 1
            if oc in ("success", "skipped_objects"):
                p_bucket["success"] += 1
            elif oc == "failed":
                p_bucket["failed"] += 1

        for mat in (e.get("materials") or ["UNKNOWN"]):
            mk = str(mat).upper()
            m_bucket = by_material.setdefault(mk, {"total": 0, "completed": 0, "success": 0, "failed": 0})
            m_bucket["total"] += 1
            if oc in ("success", "failed", "canceled", "skipped_objects"):
                m_bucket["completed"] += 1
                if oc in ("success", "skipped_objects"):
                    m_bucket["success"] += 1
                elif oc == "failed":
                    m_bucket["failed"] += 1

        fm = e.get("failure_mode")
        if fm:
            f_bucket = failure_modes.setdefault(str(fm), {"count": 0, "fixes": []})
            f_bucket["count"] += 1
            if e.get("fix_applied") and e["fix_applied"] not in f_bucket["fixes"]:
                f_bucket["fixes"].append(e["fix_applied"])

    for bucket in list(by_printer.values()) + list(by_material.values()):
        bucket["success_rate_pct"] = (
            round((bucket["success"] / bucket["completed"]) * 100.0, 1) if bucket["completed"] else None
        )

    return {
        "verdict": "OK",
        "log_path": str(log_path),
        "exists": exists,
        "total_prints": len(entries),
        "completed_prints": len(completed),
        "overall_success_rate_pct": round((len(successes) / len(completed)) * 100.0, 1) if completed else None,
        "total_weight_g": total_grams,
        "total_estimated_hours": total_hours,
        "total_estimated_cost_usd": total_cost,
        "by_printer": by_printer,
        "by_material": by_material,
        "failure_modes": failure_modes,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Queryable local print history and failure-pattern memory.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_rec = sub.add_parser("record", help="Record a new print (or update idempotently by --job-key).")
    p_rec.add_argument("--file", default=None, help="Custom print_log.json path.")
    p_rec.add_argument("--name", default=None, help="Print job name (optional when --from-3mf is passed).")
    p_rec.add_argument("--printer", default=None, help="Printer profile key.")
    p_rec.add_argument("--nozzle", default=None, help="Nozzle diameter in mm.")
    p_rec.add_argument("--preset", default=None, help="Process preset name.")
    p_rec.add_argument("--material", default=None, help="Comma-separated filament material(s).")
    p_rec.add_argument("--weight-g", type=float, default=None, help="Filament weight in grams.")
    p_rec.add_argument("--seconds", type=int, default=None, help="Estimated print time in seconds.")
    p_rec.add_argument("--cost-usd", type=float, default=None, help="Estimated filament cost in USD.")
    p_rec.add_argument("--waste-ratio-pct", type=float, default=None, help="Purge + prime tower waste percentage.")
    p_rec.add_argument("--outcome", default="started", choices=VALID_OUTCOMES)
    p_rec.add_argument("--hardware", action="append", default=[], help="Hardware IDs used (repeatable).")
    p_rec.add_argument("--notes", default="", help="Free-text notes.")
    p_rec.add_argument("--job-key", default=None, help="Optional idempotency key.")
    p_rec.add_argument("--from-3mf", default=None, help="Auto-extract metadata from a .3mf or .gcode.3mf archive.")
    p_rec.add_argument("--slice-verdict", default=None, help="Verified PROCEED slice-gate-verdict.json to import metrics from.")

    track = sub.add_parser("track", help="Link the selected attempt to an observed job. Never sends or polls.")
    track.add_argument("attempt_id")
    track.add_argument("--job-id", required=True)
    track.add_argument("--final-plate", type=Path, help="Required for manual Studio handoff.")

    fit = sub.add_parser("confirm-fit", help="Record a physical fit test from a successful tracked print.")
    fit.add_argument("--id", required=True, help="Print entry ID.")
    fit.add_argument("--measurements", required=True, type=Path)
    fit.add_argument("--name", required=True)
    fit.add_argument("--chosen-mm", required=True, type=float)
    fit.add_argument("--material", help="Required if multiple materials were used.")

    p_upd = sub.add_parser("update-outcome", help="Update a recorded print's outcome, failure mode, HMS codes, and verified fix.")
    p_upd.add_argument("--file", default=None, help="Custom print_log.json path.")
    p_upd.add_argument("--id", required=True, help="Print entry ID or job_key.")
    p_upd.add_argument("--outcome", required=True, choices=VALID_OUTCOMES)
    p_upd.add_argument("--progress", type=int, help="Operator-observed percent complete; not proof of success.")
    p_upd.add_argument("--failure-mode", default=None, help="Failure category (e.g. adhesion_lift, ams_tangle, stringing).")
    p_upd.add_argument("--hms-code", action="append", default=[], help="Associated HMS or print_error code (repeatable).")
    p_upd.add_argument("--fix", default=None, help="Verified fix that resolved the issue.")
    p_upd.add_argument("--notes", default=None, help="Updated notes.")

    p_q = sub.add_parser("query", help="Filter local print history by printer, material, outcome, or text.")
    p_q.add_argument("--file", default=None, help="Custom print_log.json path.")
    p_q.add_argument("--printer", default=None, help="Filter by printer key.")
    p_q.add_argument("--material", default=None, help="Filter by filament material.")
    p_q.add_argument("--outcome", default=None, choices=VALID_OUTCOMES)
    p_q.add_argument("--search", default=None, help="Case-insensitive text filter across name, notes, failure_mode, and fix.")
    p_q.add_argument("--limit", type=int, default=25, help="Maximum entries to return (default 25).")

    p_st = sub.add_parser("stats", help="Summarize print success rates, totals, and recurring failure fixes.")
    p_st.add_argument("--file", default=None, help="Custom print_log.json path.")

    args = parser.parse_args(argv)
    log_path = Path(args.file).expanduser() if getattr(args, "file", None) else default_log_path()
    try:
        if args.command == "record":
            res = record_entry(
                log_path,
                name=args.name,
                printer=args.printer,
                nozzle_mm=args.nozzle,
                preset=args.preset,
                material=args.material,
                weight_g=args.weight_g,
                prediction_seconds=args.seconds,
                cost_usd=args.cost_usd,
                waste_ratio_pct=args.waste_ratio_pct,
                outcome=args.outcome,
                hardware=args.hardware,
                notes=args.notes,
                job_key=args.job_key,
                from_3mf=Path(args.from_3mf) if args.from_3mf else None,
                slice_verdict=Path(args.slice_verdict) if args.slice_verdict else None,
            )
        elif args.command == "track":
            res = record_entry(log_path, attempt_id=args.attempt_id, job_id=args.job_id, final_plate=args.final_plate)
        elif args.command == "confirm-fit":
            res = confirm_fit(log_path, args.id, args.measurements, args.name, args.chosen_mm, args.material)
        elif args.command == "update-outcome":
            res = update_outcome(
                log_path,
                entry_id=args.id,
                outcome=args.outcome,
                progress_pct=args.progress,
                failure_mode=args.failure_mode,
                hms_codes=args.hms_code,
                fix_applied=args.fix,
                notes=args.notes,
            )
        elif args.command == "query":
            res = query_log(
                log_path,
                printer=args.printer,
                material=args.material,
                outcome=args.outcome,
                search=args.search,
                limit=args.limit,
            )
        elif args.command == "stats":
            res = compute_stats(log_path)
        else:
            return 1
        print(json.dumps(res, indent=2))
        return 0
    except (ValueError, OSError, KeyError, TypeError, ET.ParseError, zipfile.BadZipFile) as exc:
        print(json.dumps({"verdict": "ERROR", "error": str(exc)}, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
