#!/usr/bin/env python3
"""Bambu Studio CLI slice gate with CAD receipt SHA-256 verification and AMS runway check."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import bambu_preflight  # noqa: E402


DEFAULT_BAMBU_STUDIO_BIN = Path("/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")
BENIGN_SUCCESS_STRINGS = frozenset({"success", "success.", "ok", "ok."})


def _extract_slice_info_metrics(exported_3mf: Path, plate_index: Optional[int] = None) -> Dict[str, Any]:
    """Parse prediction_seconds and weight_g from Metadata/slice_info.config inside a sliced .gcode.3mf."""
    if not exported_3mf.is_file():
        return {}
    try:
        with zipfile.ZipFile(exported_3mf, "r") as zf:
            if "Metadata/slice_info.config" not in set(zf.namelist()):
                return {}
            root = ET.fromstring(zf.read("Metadata/slice_info.config").decode("utf-8"))
    except (zipfile.BadZipFile, OSError, ET.ParseError, UnicodeDecodeError):
        return {}

    metrics: Dict[str, Any] = {}
    try:
        plate, _ = bambu_preflight._select_plate_from_xml(root, plate_index=plate_index)
    except ValueError:
        return metrics
    for meta in plate.findall("metadata"):
        key = meta.attrib.get("key")
        val = meta.attrib.get("value")
        if key == "prediction" and val is not None:
            try:
                metrics["prediction_seconds"] = int(round(float(val)))
            except ValueError:
                pass
        elif key == "weight" and val is not None:
            try:
                metrics["weight_g"] = round(float(val), 2)
            except ValueError:
                pass
    return metrics


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def detect_3mf_color_profile(path: Path) -> Dict[str, Any]:
    """Detect whether a .3mf uses paint_color triangles or multiple extruders."""
    has_paint_color = False
    extruders = set()
    with zipfile.ZipFile(path, "r") as zf:
        for name in zf.namelist():
            if name.endswith(".model"):
                text = zf.read(name).decode("utf-8", errors="replace")
                if 'paint_color="' in text:
                    has_paint_color = True
            elif name == "Metadata/model_settings.config":
                try:
                    root = ET.fromstring(zf.read(name))
                    for meta in root.iter("metadata"):
                        if meta.attrib.get("key") == "extruder":
                            val = meta.attrib.get("value", "").strip()
                            if val.isdigit():
                                extruders.add(int(val))
                except ET.ParseError:
                    pass
    is_multicolor = has_paint_color or len(extruders) > 1
    return {
        "has_paint_color": has_paint_color,
        "extruders": sorted(extruders),
        "is_multicolor": is_multicolor,
    }


def normalize_export_filename(export_name: Optional[str], input_path: Path) -> str:
    """Return a bare relative .gcode.3mf filename (never an absolute path) for Bambu Studio CLI --export-3mf."""
    raw = (export_name or f"{input_path.stem}.gcode.3mf").strip()
    if not raw:
        raise ValueError("Export filename cannot be empty.")
    # Strip any directory components so Bambu Studio CLI never double-joins outputdir + absolute path.
    bare = Path(raw.replace("\\", "/")).name
    if not bare or bare in (".", "..") or "/" in bare or "\\" in bare:
        raise ValueError(f"Invalid --export-3mf filename {export_name!r}; must resolve to a bare relative filename.")
    if not bare.endswith(".3mf"):
        bare = f"{bare}.gcode.3mf"
    return bare


def verify_cad_receipt(
    input_path: Path,
    input_sha256: str,
    color_profile: Dict[str, Any],
    receipt_path: Optional[Path],
    skip_cad_receipt: bool,
    allow_no_png_ci: bool,
) -> Tuple[List[str], List[str], Dict[str, Any]]:
    """Enforce SHA-256-matched cad-preview-receipt.json fail-closed on multi-color plates."""
    blockers: List[str] = []
    warnings: List[str] = []
    info: Dict[str, Any] = {
        "required": True,
        "skipped": False,
        "verified": False,
        "receipt_path": None,
    }

    if skip_cad_receipt:
        if color_profile["is_multicolor"]:
            blockers.append(
                "--skip-cad-receipt is disallowed for multi-color or paint_color .3mf plates. "
                "Run bambu_cad_preview.py inspect on the packed .3mf first."
            )
            return blockers, warnings, info
        info["required"] = False
        info["skipped"] = True
        warnings.append("CAD preview receipt explicitly skipped via --skip-cad-receipt on single-color part.")
        return blockers, warnings, info

    candidate = receipt_path
    if candidate is None:
        auto_candidate = input_path.with_name("cad-preview-receipt.json")
        if auto_candidate.is_file():
            candidate = auto_candidate

    if candidate is None or not candidate.is_file():
        blockers.append(
            "Missing cad-preview-receipt.json. Run scripts/bambu_cad_preview.py inspect "
            f"--input {input_path.name} before slicing."
        )
        return blockers, warnings, info

    info["receipt_path"] = str(candidate.resolve())
    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
    except Exception as exc:
        blockers.append(f"Failed to parse CAD preview receipt {candidate}: {exc}")
        return blockers, warnings, info

    if data.get("verdict") != "PASS":
        blockers.append(f"CAD preview receipt verdict is {data.get('verdict')!r} (expected 'PASS').")
    if data.get("input_sha256") != input_sha256:
        blockers.append(
            "CAD preview receipt SHA-256 mismatch (stale receipt after .3mf edit). "
            f"Expected {input_sha256[:12]}..., receipt has {str(data.get('input_sha256', ''))[:12]}...."
        )
    if not data.get("timestamp"):
        blockers.append("CAD preview receipt missing UTC timestamp.")

    png_ok = bool(data.get("png_generated"))
    if not png_ok:
        if allow_no_png_ci:
            warnings.append("CAD preview receipt has png_generated=false (permitted via --allow-no-png-ci).")
        else:
            blockers.append(
                "CAD preview receipt has png_generated=false. Render the 4-angle turnaround PNG "
                "(or pass --allow-no-png-ci in headless CI)."
            )

    info["verified"] = len(blockers) == 0
    info["receipt_timestamp"] = data.get("timestamp")
    info["png_generated"] = png_ok
    info["png_path"] = data.get("png_path")
    return blockers, warnings, info


def extract_plate_preview(
    exported_3mf: Path,
    out_dir: Path,
    plate_index: int = 1,
) -> Tuple[Optional[Path], Optional[str]]:
    """Extract Metadata/plate_<plate_index>.png from a sliced .gcode.3mf archive, returning (path, error)."""
    if not exported_3mf.is_file():
        return None, f"Exported sliced archive missing at {exported_3mf}"
    member = f"Metadata/plate_{plate_index}.png"
    try:
        with zipfile.ZipFile(exported_3mf, "r") as zf:
            if member not in zf.namelist():
                return None, f"Exported sliced archive {exported_3mf.name} is missing {member}"
            data = zf.read(member)
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                return None, f"{member} in {exported_3mf.name} is not a valid PNG"
            dst = out_dir / f"plate_{plate_index}.png"
            dst.write_bytes(data)
            return dst, None
    except zipfile.BadZipFile:
        return None, f"Exported sliced archive {exported_3mf.name} is corrupt (not a valid ZIP/.3mf)"


def run_slice_gate(
    input_path: Path,
    output_dir: Path,
    export_name: Optional[str] = None,
    bambu_studio_bin: Optional[Path] = None,
    cad_receipt: Optional[Path] = None,
    skip_cad_receipt: bool = False,
    allow_no_png_ci: bool = False,
    check_runway: bool = False,
    status_file: Optional[str] = None,
    bambu_cli: Optional[str] = None,
    host: Optional[str] = None,
    runway_margin: float = bambu_preflight.DEFAULT_RUNWAY_MARGIN,
    mock_result_json: Optional[Path] = None,
    verdict_out: Optional[Path] = None,
    timeout: int = 300,
    plate_index: Optional[int] = None,
) -> Dict[str, Any]:
    if not input_path.is_file():
        raise FileNotFoundError(f"Input .3mf file not found: {input_path}")

    output_dir.mkdir(parents=True, exist_ok=True)
    input_sha256 = sha256_file(input_path)
    color_profile = detect_3mf_color_profile(input_path)
    export_rel = normalize_export_filename(export_name, input_path)

    blockers: List[str] = []
    warnings: List[str] = []

    rcpt_blockers, rcpt_warnings, rcpt_info = verify_cad_receipt(
        input_path=input_path,
        input_sha256=input_sha256,
        color_profile=color_profile,
        receipt_path=cad_receipt,
        skip_cad_receipt=skip_cad_receipt,
        allow_no_png_ci=allow_no_png_ci,
    )
    blockers.extend(rcpt_blockers)
    warnings.extend(rcpt_warnings)

    cli_command: Optional[List[str]] = None
    cli_returncode: Optional[int] = None
    result_json_path: Path
    exported_3mf = output_dir / export_rel

    input_resolved = input_path.resolve()
    exported_resolved = exported_3mf.resolve()
    if exported_resolved == input_resolved:
        raise ValueError(
            f"Export path {exported_3mf} resolves to the input file {input_path}. "
            "Use a separate --outputdir or distinct --export-name (e.g. <name>.gcode.3mf)."
        )

    # Clear stale preview/slice outputs only after verifying none alias the source input.
    for stale_png in output_dir.glob("plate_*.png"):
        if stale_png.is_file() and stale_png.resolve() != input_resolved:
            stale_png.unlink()
    slice_started_at: Optional[float] = None
    if mock_result_json is None:
        for stale_gc in output_dir.glob("plate_*.gcode"):
            if stale_gc.is_file() and stale_gc.resolve() != input_resolved:
                stale_gc.unlink()
        for stale in (output_dir / "result.json", exported_3mf):
            if stale.exists() and stale.resolve() != input_resolved:
                stale.unlink()

    if mock_result_json is not None:
        result_json_path = mock_result_json
        cli_command = [
            str(bambu_studio_bin or DEFAULT_BAMBU_STUDIO_BIN),
            "--slice",
            "0",
            "--outputdir",
            str(output_dir.resolve()),
            "--export-3mf",
            export_rel,
            str(input_path.resolve()),
        ]
        cli_returncode = 0
    else:
        studio_bin = bambu_studio_bin or DEFAULT_BAMBU_STUDIO_BIN
        if not (studio_bin.is_file() and os.access(str(studio_bin), os.X_OK)):
            blockers.append(
                f"Bambu Studio CLI not found or not executable at {studio_bin}. "
                "Install Bambu Studio or pass --bambu-studio <path>."
            )
            result_json_path = output_dir / "result.json"
        else:
            cli_command = [
                str(studio_bin),
                "--slice",
                "0",
                "--outputdir",
                str(output_dir.resolve()),
                "--export-3mf",
                export_rel,
                str(input_path.resolve()),
            ]
            # Safety guard: --export-3mf must strictly be a bare relative filename.
            assert "/" not in export_rel and "\\" not in export_rel
            slice_started_at = time.time()
            proc = subprocess.run(
                cli_command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            cli_returncode = proc.returncode
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
                blockers.append(f"Bambu Studio CLI exited with code {proc.returncode}: {detail[:300]}")
            result_json_path = output_dir / "result.json"

    resolved_plate = plate_index if plate_index is not None else 1
    slice_summary: Dict[str, Any] = {}
    if result_json_path.is_file():
        res_data = json.loads(result_json_path.read_text(encoding="utf-8"))
        rc_val = int(res_data.get("return_code", -1))
        warn_msg = str(res_data.get("warning_message") or "").strip()
        err_msg = str(res_data.get("error_string") or "").strip()

        if rc_val != 0:
            blockers.append(f"Bambu Studio result.json return_code={rc_val} (expected 0). error_string={err_msg!r}")
        if warn_msg:
            blockers.append(f"Bambu Studio emitted slice warning: {warn_msg}")
        if err_msg and not (rc_val == 0 and err_msg.lower() in BENIGN_SUCCESS_STRINGS):
            blockers.append(f"Bambu Studio emitted slice error: {err_msg}")

        plate0: Dict[str, Any] = {}
        try:
            plate0, resolved_plate = bambu_preflight._select_plate_from_json(res_data, plate_index=plate_index)
        except ValueError as exc:
            if res_data.get("sliced_plates"):
                blockers.append(str(exc))
        si_metrics = _extract_slice_info_metrics(exported_3mf, plate_index=resolved_plate)
        pred_sec = plate0.get("prediction")
        if pred_sec is None:
            pred_sec = si_metrics.get("prediction_seconds")
        weight_val = plate0.get("weight")
        if weight_val is None:
            weight_val = si_metrics.get("weight_g")
        slice_summary = {
            "return_code": rc_val,
            "warning_message": warn_msg,
            "error_string": err_msg,
            "plate_index": resolved_plate,
            "prediction_seconds": pred_sec,
            "weight_g": weight_val,
            "filaments": plate0.get("filaments") or [],
        }
    elif mock_result_json is not None or cli_returncode == 0:
        blockers.append(f"Expected Bambu Studio result.json not found at {result_json_path}")

    # Only accept a loose sibling plate_<N>.gcode if it was produced by this live slice run
    # (prevents stale leftover G-code files from contaminating reconciliation).
    verified_sibling_gcode: Optional[Path] = None
    if slice_started_at is not None:
        cand_gcode = output_dir / f"plate_{resolved_plate}.gcode"
        if cand_gcode.is_file():
            try:
                if cand_gcode.stat().st_mtime >= slice_started_at - 1.0:
                    verified_sibling_gcode = cand_gcode
            except OSError:
                verified_sibling_gcode = None

    reconciled_grams: Optional[bambu_preflight.ReconciledSlotGrams] = None
    if result_json_path.is_file() and slice_summary.get("filaments"):
        try:
            reconciled_grams = bambu_preflight.extract_reconciled_slot_grams(
                result_json_path,
                gcode_3mf=exported_3mf if exported_3mf.is_file() else None,
                plate_index=resolved_plate,
                sibling_gcode=verified_sibling_gcode,
            )
            slice_summary["gram_source"] = reconciled_grams.source
            slice_summary["reconciled_filament_grams"] = {str(k): v for k, v in reconciled_grams.grams.items()}
            if reconciled_grams.gcode_grams:
                slice_summary["gcode_filament_grams"] = {str(k): v for k, v in reconciled_grams.gcode_grams.items()}
            warnings.extend(reconciled_grams.warnings)
        except Exception:
            reconciled_grams = None

    plate_preview, preview_err = extract_plate_preview(exported_3mf, output_dir, plate_index=resolved_plate)
    if preview_err:
        blockers.append(preview_err)

    runway_report: Optional[Dict[str, Any]] = None
    if (check_runway or status_file) and result_json_path.is_file():
        try:
            if reconciled_grams is None:
                reconciled_grams = bambu_preflight.extract_reconciled_slot_grams(
                    result_json_path,
                    gcode_3mf=exported_3mf if exported_3mf.is_file() else None,
                    plate_index=resolved_plate,
                    sibling_gcode=verified_sibling_gcode,
                )
                slice_summary["gram_source"] = reconciled_grams.source
                slice_summary["reconciled_filament_grams"] = {str(k): v for k, v in reconciled_grams.grams.items()}
                if reconciled_grams.gcode_grams:
                    slice_summary["gcode_filament_grams"] = {str(k): v for k, v in reconciled_grams.gcode_grams.items()}
                warnings.extend(reconciled_grams.warnings)
            required_g = reconciled_grams.grams
            packed_printer, packed_nozzles = bambu_preflight.plate_nozzle_info(input_path, plate_index=resolved_plate)
            sliced_printer, sliced_nozzles = bambu_preflight.plate_nozzle_info(exported_3mf, plate_index=resolved_plate)
            status = bambu_preflight.fetch_status(
                printer=sliced_printer or packed_printer,
                cli_override=bambu_cli,
                host_override=host,
                status_file=status_file,
            )
            runway_report = bambu_preflight.evaluate_runway(
                required_g,
                status,
                margin=runway_margin,
                printer=sliced_printer or packed_printer,
                filament_nozzles={**packed_nozzles, **sliced_nozzles},
            )
            if runway_report["verdict"] == "BLOCKED":
                blockers.extend(runway_report["blockers"])
            elif runway_report["verdict"] == "UNKNOWN_RUNWAY":
                warnings.extend(runway_report["warnings"])
        except Exception as exc:
            blockers.append(f"AMS runway check failed: {exc}")

    verdict = "PROCEED" if not blockers else "BLOCKED"
    report = {
        "schema_version": "1.0",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": verdict,
        "input_path": str(input_path.resolve()),
        "input_sha256": input_sha256,
        "color_profile": color_profile,
        "export_3mf_arg": export_rel,
        "exported_3mf_path": str(exported_3mf.resolve()) if exported_3mf.is_file() else None,
        "plate_preview_png": str(plate_preview.resolve()) if plate_preview else None,
        "cli_command": cli_command,
        "cli_returncode": cli_returncode,
        "cad_receipt": rcpt_info,
        "slice_summary": slice_summary,
        "runway": runway_report,
        "blockers": blockers,
        "warnings": warnings,
    }

    target_verdict = verdict_out or (output_dir / "slice-gate-verdict.json")
    target_verdict.parent.mkdir(parents=True, exist_ok=True)
    target_verdict.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    report["verdict_path"] = str(target_verdict.resolve())
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Bambu Studio CLI slice gate with CAD receipt and AMS runway enforcement.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_slice = sub.add_parser("slice", help="Run Bambu Studio CLI slice, verify zero warnings, receipt SHA-256, and runway.")
    p_slice.add_argument("--input", required=True, help="Path to packed .3mf file.")
    p_slice.add_argument("--outputdir", required=True, help="Output directory for slice artifacts and verdict JSON.")
    p_slice.add_argument("--export-name", default=None, help="Bare relative .gcode.3mf filename for --export-3mf.")
    p_slice.add_argument("--bambu-studio", default=None, help="Override path to BambuStudio CLI binary.")
    p_slice.add_argument("--cad-receipt", default=None, help="Path to cad-preview-receipt.json (auto-discovered beside input if omitted).")
    p_slice.add_argument("--skip-cad-receipt", action="store_true", help="Opt out of CAD receipt (allowed ONLY for single-color parts).")
    p_slice.add_argument("--allow-no-png-ci", action="store_true", help="Allow png_generated=false in CAD receipt for headless CI.")
    p_slice.add_argument("--check-runway", action="store_true", help="Cross-check required filament grams against live AMS status.")
    p_slice.add_argument("--status-file", default=None, help="Saved printer status JSON for AMS runway check.")
    p_slice.add_argument("--bambu-cli", default=None, help="Explicit path to bambu CLI binary.")
    p_slice.add_argument("--host", default=None, help="Optional LAN host override for live AMS runway check.")
    p_slice.add_argument("--runway-margin", type=float, default=bambu_preflight.DEFAULT_RUNWAY_MARGIN, help="Safety buffer fraction (default 0.15).")
    p_slice.add_argument("--mock-result-json", default=None, help="Pre-generated Bambu Studio result.json for offline CI/testing.")
    p_slice.add_argument("--verdict-out", default=None, help="Explicit output path for slice-gate-verdict.json.")
    p_slice.add_argument("--timeout", type=int, default=300, help="Subprocess timeout in seconds (default 300).")
    p_slice.add_argument("--plate", type=int, default=None, help="Explicit 1-based plate index (required for multi-plate archives).")

    args = parser.parse_args(argv)
    try:
        if args.command == "slice":
            report = run_slice_gate(
                input_path=Path(args.input),
                output_dir=Path(args.outputdir),
                export_name=args.export_name,
                bambu_studio_bin=Path(args.bambu_studio) if args.bambu_studio else None,
                cad_receipt=Path(args.cad_receipt) if args.cad_receipt else None,
                skip_cad_receipt=args.skip_cad_receipt,
                allow_no_png_ci=args.allow_no_png_ci,
                check_runway=args.check_runway,
                status_file=args.status_file,
                bambu_cli=args.bambu_cli,
                host=args.host,
                runway_margin=args.runway_margin,
                mock_result_json=Path(args.mock_result_json) if args.mock_result_json else None,
                verdict_out=Path(args.verdict_out) if args.verdict_out else None,
                timeout=args.timeout,
                plate_index=args.plate,
            )
            print(json.dumps(report, indent=2))
            return 0 if report["verdict"] == "PROCEED" else 2
    except Exception as exc:
        print(json.dumps({"verdict": "BLOCKED", "error": str(exc)}, indent=2))
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
