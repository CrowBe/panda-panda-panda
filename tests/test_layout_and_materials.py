"""Tests for U6/U7: pure-stdlib 2D auto-arrangement, multi-material per-key presets, orientation scoring, and dual-nozzle swap planning."""

from __future__ import annotations

import argparse
import io
import json
import math
import struct
import sys
import zipfile
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bambu_3mf_pack  # noqa: E402
import bambu_cad_preview  # noqa: E402
import bambu_preflight  # noqa: E402
import bambu_spools  # noqa: E402


def _write_box_stl(path: Path, dx: float, dy: float, dz: float, *, x0: float = 0.0, y0: float = 0.0, z0: float = 0.0) -> Path:
    """Write a watertight binary STL box centered in XY around (x0, y0) sitting on z0."""
    hx, hy = dx * 0.5, dy * 0.5
    v = [
        (x0 - hx, y0 - hy, z0),
        (x0 + hx, y0 - hy, z0),
        (x0 + hx, y0 + hy, z0),
        (x0 - hx, y0 + hy, z0),
        (x0 - hx, y0 - hy, z0 + dz),
        (x0 + hx, y0 - hy, z0 + dz),
        (x0 + hx, y0 + hy, z0 + dz),
        (x0 - hx, y0 + hy, z0 + dz),
    ]
    tris = [
        (0, 2, 1), (0, 3, 2),
        (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4),
        (2, 3, 7), (2, 7, 6),
        (0, 4, 7), (0, 7, 3),
        (1, 2, 6), (1, 6, 5),
    ]
    buf = bytearray(80)
    buf.extend(struct.pack("<I", len(tris)))
    for a, b, c in tris:
        buf.extend(struct.pack("<3f", 0.0, 0.0, 0.0))
        for idx in (a, b, c):
            buf.extend(struct.pack("<3f", *v[idx]))
        buf.extend(struct.pack("<H", 0))
    path.write_bytes(bytes(buf))
    return path


def _write_box_npz(path: Path, dx: float, dy: float, dz: float, tri_colors: List[int]) -> Path:
    """Write a minimal pure-stdlib .npz mesh with `verts`, `faces`, and `tri_colors`."""
    hx, hy = dx * 0.5, dy * 0.5
    verts = [
        (-hx, -hy, 0.0), (hx, -hy, 0.0), (hx, hy, 0.0), (-hx, hy, 0.0),
        (-hx, -hy, dz), (hx, -hy, dz), (hx, hy, dz), (-hx, hy, dz),
    ]
    faces = [
        (0, 2, 1), (0, 3, 2),
        (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4),
        (2, 3, 7), (2, 7, 6),
        (0, 4, 7), (0, 7, 3),
        (1, 2, 6), (1, 6, 5),
    ]

    def _npy_bytes(dtype_str: str, shape: Tuple[int, ...], fmt: str, flat: List[float]) -> bytes:
        hdr = f"{{'descr': '{dtype_str}', 'fortran_order': False, 'shape': {shape}, }}"
        pad = (16 - (len(hdr) + 10 + 1) % 16) % 16
        hdr_bytes = (hdr + " " * pad + "\n").encode("ascii")
        out = io.BytesIO()
        out.write(b"\x93NUMPY\x01\x00")
        out.write(struct.pack("<H", len(hdr_bytes)))
        out.write(hdr_bytes)
        out.write(struct.pack(f"<{len(flat)}{fmt}", *flat))
        return out.getvalue()

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("vertices.npy", _npy_bytes("<f4", (len(verts), 3), "f", [c for p in verts for c in p]))
        zf.writestr("faces.npy", _npy_bytes("<i4", (len(faces), 3), "i", [c for f in faces for c in f]))
        zf.writestr("tri_colors.npy", _npy_bytes("<i4", (len(tri_colors),), "i", tri_colors))
    return path


def test_auto_arrange_clears_cutter_zone_prime_tower_and_preserves_metadata(tmp_path: Path) -> None:
    npz = _write_box_npz(tmp_path / "painted.npz", 28.0, 22.0, 10.0, [0] * 6 + [1] * 6)
    stl = _write_box_stl(tmp_path / "part_b.stl", 30.0, 24.0, 12.0)

    # Place both overlapping at the X1C cutter corner (5, 5) with a 90-deg Z rotation on part_b and a pause layer
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "printer": "x1c",
                "objects": [
                    {"name": "painted_hero", "transform": "1 0 0 0 1 0 0 0 1 5 5 0.5", "parts": [{"name": "painted_hero", "source": str(npz), "extruder": 1}]},
                    {"name": "rotated_clip", "transform": "0 -1 0 1 0 0 0 0 1 5 5 1.0", "parts": [{"name": "rotated_clip", "source": str(stl), "extruder": 2}]},
                ],
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "arranged.3mf"
    res = bambu_3mf_pack.pack_from_manifest(manifest, out, auto_arrange=True, pause_z=[6.4])
    assert res["verdict"] == "PROCEED"
    assert res["auto_arranged"] is True
    assert [p["name"] for p in res["layout_placements"]] == ["painted_hero", "rotated_clip"]

    audit = bambu_3mf_pack.audit_3mf(out)
    assert audit["verdict"] == "PROCEED", audit["errors"]
    assert audit["has_paint_color"] is True

    # Verify original rotation, Z offset, paint_color, and pause_z metadata were preserved verbatim
    with zipfile.ZipFile(out, "r") as zf:
        assert "Metadata/custom_gcode_per_layer.xml" in zf.namelist()
        assert 'top_z="6.400"' in zf.read("Metadata/custom_gcode_per_layer.xml").decode("utf-8")
        root_xml = zf.read("3D/3dmodel.model").decode("utf-8")
        assert "0 -1 0 1 0 0 0 0 1 " in root_xml
        assert ' 0.5"' in root_xml
        assert ' 1.0"' in root_xml


def test_auto_layout_existing_3mf_is_atomic_and_preserves_target_on_failure(tmp_path: Path) -> None:
    stl = _write_box_stl(tmp_path / "block.stl", 40.0, 40.0, 10.0)
    manifest = tmp_path / "overlap.json"
    manifest.write_text(
        json.dumps(
            {
                "printer": "p1s",
                "objects": [
                    {"name": "a", "transform": "1 0 0 0 1 0 0 0 1 100 100 0", "parts": [{"name": "a", "source": str(stl), "extruder": 1}]},
                    {"name": "b", "transform": "1 0 0 0 1 0 0 0 1 100 100 0", "parts": [{"name": "b", "source": str(stl), "extruder": 2}]},
                ],
            }
        ),
        encoding="utf-8",
    )
    src = tmp_path / "overlapping.3mf"
    bambu_3mf_pack.pack_from_manifest(manifest, src)
    assert bambu_3mf_pack.audit_3mf(src)["verdict"] == "BLOCKED"

    dst = tmp_path / "laid_out.3mf"
    res = bambu_3mf_pack.auto_layout_3mf(src, dst)
    assert res["verdict"] == "PROCEED"
    assert res["audit_verdict"] == "PROCEED"
    assert bambu_3mf_pack.audit_3mf(dst)["verdict"] == "PROCEED"

    # Existing destination file must remain untouched when auto_layout fails (e.g. oversized for a1_mini)
    big_stl = _write_box_stl(tmp_path / "huge.stl", 200.0, 200.0, 10.0)
    big_man = tmp_path / "big.json"
    big_man.write_text(
        json.dumps({"printer": "p2s", "objects": [{"name": "huge", "parts": [{"name": "huge", "source": str(big_stl), "extruder": 1}]}]}),
        encoding="utf-8",
    )
    big_src = tmp_path / "big.3mf"
    bambu_3mf_pack.pack_from_manifest(big_man, big_src)
    sentinel = tmp_path / "sentinel.3mf"
    sentinel.write_bytes(b"ORIGINAL-CONTENT")
    with pytest.raises(bambu_3mf_pack.AutoArrangeError) as exc_info:
        bambu_3mf_pack.auto_layout_3mf(big_src, sentinel, printer="a1_mini")
    assert exc_info.value.oversized_objects
    assert not exc_info.value.multi_plate_split
    assert sentinel.read_bytes() == b"ORIGINAL-CONTENT"


def test_auto_arrange_distinguishes_multi_plate_overflow_and_respects_dual_nozzle_shared_reach(tmp_path: Path) -> None:
    # 6 boxes of 90x90mm individually fit on A1 mini (180x180mm), but cannot all fit on one plate -> multi_plate_split
    box90 = _write_box_stl(tmp_path / "b90.stl", 80.0, 80.0, 10.0)
    man = tmp_path / "overflow.json"
    man.write_text(
        json.dumps(
            {
                "printer": "a1_mini",
                "objects": [
                    {"name": f"tile_{i}", "parts": [{"name": f"tile_{i}", "source": str(box90), "extruder": 1}]}
                    for i in range(6)
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(bambu_3mf_pack.AutoArrangeError) as exc_info:
        bambu_3mf_pack.pack_from_manifest(man, tmp_path / "overflow.3mf", auto_arrange=True)
    assert not exc_info.value.oversized_objects
    assert len(exc_info.value.multi_plate_split) >= 2
    all_names = [n for p in exc_info.value.multi_plate_split for n in p["objects"]]
    assert sorted(all_names) == [f"tile_{i}" for i in range(6)]

    # Dual-nozzle H2D Pro with mixed nozzles must stay inside shared reach X=[25..325]
    small = _write_box_stl(tmp_path / "small.stl", 24.0, 24.0, 8.0)
    h2dp_man = tmp_path / "h2dp.json"
    h2dp_man.write_text(
        json.dumps(
            {
                "printer": "h2d_pro",
                "objects": [
                    {"name": "right_part", "transform": "1 0 0 0 1 0 0 0 1 5 5 0", "parts": [{"name": "right_part", "source": str(small), "extruder": 1}]},
                    {"name": "left_part", "transform": "1 0 0 0 1 0 0 0 1 5 5 0", "parts": [{"name": "left_part", "source": str(small), "extruder": 5}]},
                ],
            }
        ),
        encoding="utf-8",
    )
    h2dp_out = tmp_path / "h2dp.3mf"
    res = bambu_3mf_pack.pack_from_manifest(h2dp_man, h2dp_out, filament_nozzles="1:R,5:L", auto_arrange=True)
    for pl in res["layout_placements"]:
        assert pl["x_min"] >= 25.0 and pl["x_max"] <= 325.0
    assert bambu_3mf_pack.audit_3mf(h2dp_out)["verdict"] == "PROCEED"


@pytest.mark.parametrize(
    ("printer", "expected_stride"),
    [("p2s", 1), ("p1s", 2), ("h2d_pro", 2), ("h2s", 3), ("h2d", 3)],
)
def test_material_presets_honor_per_key_strides_and_safety_gates(tmp_path: Path, printer: str, expected_stride: int) -> None:
    stl = _write_box_stl(tmp_path / "cube.stl", 20.0, 20.0, 10.0)
    man = tmp_path / "mat.json"
    man.write_text(
        json.dumps({"printer": printer, "objects": [{"name": "cube", "parts": [{"name": "cube", "source": str(stl), "extruder": 1}]}]}),
        encoding="utf-8",
    )
    out = tmp_path / f"{printer}_petg.3mf"
    bambu_3mf_pack.pack_from_manifest(man, out, material="petg-hf")
    with zipfile.ZipFile(out, "r") as zf:
        proj = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))
    n_fil = len(proj["filament_colour"])
    assert len(proj["filament_type"]) == n_fil
    assert len(proj["nozzle_temperature"]) == n_fil * expected_stride
    assert all(t == "PETG" for t in proj["filament_type"])
    assert all(t == "245" for t in proj["nozzle_temperature"])
    assert all(t == "70" for t in proj["textured_plate_temp"])
    assert all("Bambu PETG HF" in s for s in proj["filament_settings_id"])

    # Preserving existing pp option still works
    out_pp = tmp_path / f"{printer}_pp.3mf"
    bambu_3mf_pack.pack_from_manifest(man, out_pp, material="pp")
    with zipfile.ZipFile(out_pp, "r") as zf:
        proj_pp = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))
    assert proj_pp["filament_type"][0] == "PP"


def test_abrasive_02mm_blocked_and_open_frame_enclosure_warned(tmp_path: Path) -> None:
    stl = _write_box_stl(tmp_path / "clip.stl", 20.0, 20.0, 10.0)
    man_h2c = tmp_path / "h2c_02.json"
    man_h2c.write_text(
        json.dumps({"printer": "h2c", "nozzle": "0.2", "objects": [{"name": "clip", "parts": [{"name": "clip", "source": str(stl), "extruder": 1}]}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Abrasive fiber/filled filament.*0.2 mm nozzle"):
        bambu_3mf_pack.pack_from_manifest(man_h2c, tmp_path / "blocked.3mf", material="pla-cf")

    # Open-frame A1 mini + ABS emits explicit enclosure warning in both pack notes and audit warnings
    man_a1m = tmp_path / "a1m_abs.json"
    man_a1m.write_text(
        json.dumps({"printer": "a1_mini", "objects": [{"name": "clip", "parts": [{"name": "clip", "source": str(stl), "extruder": 1}]}]}),
        encoding="utf-8",
    )
    out_abs = tmp_path / "a1m_abs.3mf"
    packed = bambu_3mf_pack.pack_from_manifest(man_a1m, out_abs, material="abs")
    assert any("open-frame" in n.lower() for n in packed["notes"])
    audit = bambu_3mf_pack.audit_3mf(out_abs)
    assert any("open-frame" in w.lower() for w in audit["warnings"])


def test_orientation_scorer_ranks_flat_orientation_and_checks_printer_volume(tmp_path: Path) -> None:
    # Tall skinny 10x10x195mm bar: standing upright exceeds A1 mini Z=180mm and is unstable; laying flat on X/Y fits P2S cleanly
    bar = _write_box_stl(tmp_path / "bar.stl", 10.0, 10.0, 195.0)
    res_p2s = bambu_cad_preview.score_orientations(bar, printer="p2s")
    assert res_p2s["verdict"] == "OK"
    best = res_p2s["recommended"]
    assert best["fits_build_volume"] is True
    assert best["size_mm"][2] == pytest.approx(10.0, abs=0.1)
    assert best["overhang_mm2"] == pytest.approx(0.0, abs=0.1)

    # Rotation matrix must be right-handed orthonormal (det == +1)
    m = best["rotation_matrix_3x3"]
    det = (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )
    assert det == pytest.approx(1.0, abs=1e-4)

    # On A1 mini (180mm), 195mm bar cannot fit in any axis-aligned orientation
    res_a1m = bambu_cad_preview.score_orientations(bar, printer="a1_mini")
    assert res_a1m["recommended"]["fits_build_volume"] is False


def test_spools_expanded_catalog_and_h2c_dual_nozzle_swap_planning(tmp_path: Path) -> None:
    # Verify official engineering catalog additions
    for code in ("14100", "32101", "31100", "40101", "45101", "51100", "53101", "65104"):
        assert f"bambu_{code}" in bambu_spools.SPOOL_CATALOG

    # Build an H2C live status: AMS A (right/Vortek: A1-A4) + AMS B (left/fixed: B1-B4)
    # Put TPU for AMS in B1 (left nozzle - UNPRINTABLE on H2C left!) and PLA White in A1.
    def _tray(idx: int, color: str, ftype: str, sub: str) -> Dict[str, object]:
        return {
            "id": str(idx),
            "tray_color": color,
            "tray_type": ftype,
            "tray_sub_brands": sub,
            "state": 11,
            "remain": 80,
            "tray_weight": "1000",
            "tag_uid": f"TAG{idx:04d}AABBCCDD",
        }

    raw_h2c = {
        "state": "IDLE",
        "printer": {"model": "O1C2"},
        "ams": {
            "ams": {
                "ams": [
                    {
                        "id": "0",
                        "info": "2003",
                        "tray": [
                            _tray(0, "FFFFFFFF", "PLA", "PLA Basic"),
                            _tray(1, "C12E1FFF", "PLA", "PLA Basic"),
                            _tray(2, "00000000", "", ""),
                            _tray(3, "00000000", "", ""),
                        ],
                    },
                    {
                        "id": "1",
                        "info": "2103",
                        "tray": [
                            _tray(0, "000000FF", "TPU-AMS", "TPU for AMS"),
                            _tray(1, "00000000", "", ""),
                            _tray(2, "00000000", "", ""),
                            _tray(3, "00000000", "", ""),
                        ],
                    },
                ],
                "tray_exist_bits": "13",
                "tray_is_bbl_bits": "13",
            }
        },
    }
    norm_status = bambu_preflight.normalize_printer_status(raw_h2c)
    status_path = tmp_path / "h2c_status.json"
    status_path.write_text(json.dumps(norm_status), encoding="utf-8")

    inv_path = tmp_path / "spools.json"
    inv_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "spools": [
                    {
                        "id": "bambu_10100",
                        "code": "10100",
                        "brand": "Bambu Lab",
                        "material": "PLA Basic",
                        "name": "Jade White",
                        "hex": "#FFFFFF",
                        "color_family": "white",
                        "status": "on_hand",
                        "qty": 1,
                    },
                    {
                        "id": "bambu_53101",
                        "code": "53101",
                        "brand": "Bambu Lab",
                        "material": "TPU for AMS",
                        "name": "TPU for AMS Black",
                        "hex": "#000000",
                        "color_family": "black",
                        "status": "on_hand",
                        "qty": 1,
                    },
                    {
                        "id": "custom_ppa",
                        "code": None,
                        "brand": "Bambu Lab",
                        "material": "PPA-CF",
                        "name": "PPA-CF Gray",
                        "hex": "#333333",
                        "color_family": "gray",
                        "status": "on_hand",
                        "qty": 1,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    ns = argparse.Namespace(
        file=str(inv_path),
        ams_status=str(status_path),
        live=False,
        host=None,
        printer="h2c",
        slots=None,
        colors="Jade White,TPU for AMS Black,PPA-CF Gray",
    )
    plan = bambu_spools.cmd_plan_swaps(ns)
    assert plan["verdict"] == "OK"
    assert plan["can_print_with_owned_spools"] is True
    # Jade White kept on right nozzle A1
    assert any(k["slot"] == "A1" and k["nozzle"] == "right" for k in plan["keep_slots"])
    # TPU for AMS CANNOT stay in left-nozzle B1; must be moved to a right-nozzle bay (A3/A4) with warning
    tpu_swap = [s for s in plan["swaps"] if s["load_spool_id"] == "bambu_53101"]
    assert len(tpu_swap) == 1 and tpu_swap[0]["nozzle"] == "right"
    assert any("TPU for AMS" in w and "B1" in w for w in plan["nozzle_warnings"])
    # PPA-CF CANNOT go on H2C right Vortek nozzle; must be assigned to a left-nozzle bay (B*)
    ppa_swap = [s for s in plan["swaps"] if s["load_spool_id"] == "custom_ppa"]
    assert len(ppa_swap) == 1 and ppa_swap[0]["nozzle"] == "left"


def test_greptile_pr23_abs_cooling_stale_slice_strip_and_exact_transform_preservation(tmp_path: Path) -> None:
    stl = _write_box_stl(tmp_path / "part.stl", 25.0, 25.0, 10.0)
    # 1. ABS preset must update cooling speeds (not keep PLA 100/100/70), while preserving explicit overrides
    man = tmp_path / "abs.json"
    man.write_text(
        json.dumps(
            {
                "printer": "p2s",
                "project_overrides": {"overhang_fan_speed": ["95", "95", "95", "95"]},
                "objects": [
                    {
                        "name": "rot_part",
                        "transform": "0.70710678 -0.70710678 0 0.70710678 0.70710678 0 0 0 1 10 10 0.123456",
                        "parts": [{"name": "rot_part", "source": str(stl), "extruder": 1}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    packed_3mf = tmp_path / "abs.3mf"
    bambu_3mf_pack.pack_from_manifest(man, packed_3mf, material="abs", auto_arrange=True)
    with zipfile.ZipFile(packed_3mf, "r") as zf:
        proj = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8"))
        root_xml = zf.read("3D/3dmodel.model").decode("utf-8")
    assert all(v == "10" for v in proj["fan_min_speed"])
    assert all(v == "60" for v in proj["fan_max_speed"])
    assert all(v == "0" for v in proj["additional_cooling_fan_speed"])
    assert all(v == "0" for v in proj["optional_cooling_fan_speed"])
    assert all(v == "3" for v in proj["close_fan_the_first_x_layers"])
    # Explicit override preserved
    assert proj["overhang_fan_speed"] == ["95", "95", "95", "95"]
    # High-precision rotation and Z tokens preserved verbatim (no rounding)
    assert "0.70710678 -0.70710678 0 0.70710678 0.70710678 0 0 0 1 " in root_xml
    assert ' 0.123456"' in root_xml

    # 2. auto-layout must strip stale generated slice outputs so old toolpaths never survive layout changes
    sliced_in = tmp_path / "stale_sliced.gcode.3mf"
    with zipfile.ZipFile(packed_3mf, "r") as zin, zipfile.ZipFile(sliced_in, "w") as zout:
        for info in zin.infolist():
            zout.writestr(info, zin.read(info.filename))
        zout.writestr("Metadata/plate_1.gcode", "; stale gcode\nG1 X1 Y1 E1\n")
        zout.writestr("Metadata/slice_info.config", "<config><plate/></config>")
        zout.writestr("Metadata/plate_1.json", '{"bbox_objects": []}')
        zout.writestr("Metadata/plate_1.png", b"\x89PNG\r\n\x1a\n")

    relaid = tmp_path / "relaid.3mf"
    res = bambu_3mf_pack.auto_layout_3mf(sliced_in, relaid)
    assert res["verdict"] == "PROCEED"
    assert set(res["stripped_stale_slice_files"]) == {
        "Metadata/plate_1.gcode",
        "Metadata/slice_info.config",
        "Metadata/plate_1.json",
        "Metadata/plate_1.png",
    }
    with zipfile.ZipFile(relaid, "r") as zf:
        names = set(zf.namelist())
        assert "Metadata/plate_1.gcode" not in names
        assert "Metadata/slice_info.config" not in names
        assert ' 0.123456"' in zf.read("3D/3dmodel.model").decode("utf-8")


def test_greptile_pr23_h2c_relocates_kept_pla_to_free_right_bay_for_tpu(tmp_path: Path) -> None:
    def _tray(idx: int, color: str, ftype: str, sub: str) -> Dict[str, object]:
        return {
            "id": str(idx),
            "tray_color": color,
            "tray_type": ftype,
            "tray_sub_brands": sub,
            "state": 11,
            "remain": 80,
            "tray_weight": "1000",
            "tag_uid": f"TAG{idx:04d}CCDDEEFF",
        }

    # All 4 right bays (A1..A4) hold 4 requested PLA spools; B1 (left) holds requested TPU-AMS; B2..B4 are empty.
    raw_h2c = {
        "state": "IDLE",
        "printer": {"model": "O1C2"},
        "ams": {
            "ams": {
                "ams": [
                    {
                        "id": "0",
                        "info": "2003",
                        "tray": [
                            _tray(0, "FFFFFFFF", "PLA", "PLA Basic"),
                            _tray(1, "C12E1FFF", "PLA", "PLA Basic"),
                            _tray(2, "0A2989FF", "PLA", "PLA Basic"),
                            _tray(3, "F4EE2AFF", "PLA", "PLA Basic"),
                        ],
                    },
                    {
                        "id": "1",
                        "info": "2103",
                        "tray": [
                            _tray(0, "000000FF", "TPU-AMS", "TPU for AMS"),
                            _tray(1, "00000000", "", ""),
                            _tray(2, "00000000", "", ""),
                            _tray(3, "00000000", "", ""),
                        ],
                    },
                ],
                "tray_exist_bits": "1f",
                "tray_is_bbl_bits": "1f",
            }
        },
    }
    status_path = tmp_path / "h2c_full_right.json"
    status_path.write_text(json.dumps(bambu_preflight.normalize_printer_status(raw_h2c)), encoding="utf-8")

    inv_path = tmp_path / "spools.json"
    inv_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "spools": [
                    {"id": "bambu_10100", "code": "10100", "brand": "Bambu Lab", "material": "PLA Basic", "name": "Jade White", "hex": "#FFFFFF", "color_family": "white", "status": "on_hand", "qty": 1},
                    {"id": "bambu_10200", "code": "10200", "brand": "Bambu Lab", "material": "PLA Basic", "name": "Red", "hex": "#C12E1F", "color_family": "red", "status": "on_hand", "qty": 1},
                    {"id": "bambu_10601", "code": "10601", "brand": "Bambu Lab", "material": "PLA Basic", "name": "Blue", "hex": "#0A2989", "color_family": "blue", "status": "on_hand", "qty": 1},
                    {"id": "bambu_10400", "code": "10400", "brand": "Bambu Lab", "material": "PLA Basic", "name": "Yellow", "hex": "#F4EE2A", "color_family": "yellow", "status": "on_hand", "qty": 1},
                    {"id": "bambu_53101", "code": "53101", "brand": "Bambu Lab", "material": "TPU for AMS", "name": "TPU for AMS Black", "hex": "#000000", "color_family": "black", "status": "on_hand", "qty": 1},
                ],
            }
        ),
        encoding="utf-8",
    )

    ns = argparse.Namespace(
        file=str(inv_path),
        ams_status=str(status_path),
        live=False,
        host=None,
        printer="h2c",
        slots=None,
        colors="Jade White,Red,Blue,Yellow,TPU for AMS Black",
    )
    plan = bambu_spools.cmd_plan_swaps(ns)
    assert plan["verdict"] == "OK"
    assert plan["can_print_with_owned_spools"] is True
    assert plan["overflow_colors"] == []
    # TPU for AMS lands on a right-nozzle bay, and one PLA spool relocates to a left-nozzle bay
    tpu_swaps = [s for s in plan["swaps"] if s["load_spool_id"] == "bambu_53101"]
    assert len(tpu_swaps) == 1 and tpu_swaps[0]["nozzle"] == "right"
    assert len(plan["keep_slots"]) == 3
    assert len(plan["swaps"]) == 2


def test_greptile_pr23_orient_rejects_unresolved_refs_and_applies_z90_for_swapped_fit(tmp_path: Path) -> None:
    # 1. Flat 315 x 335 x 5 mm part on H2S (340 x 320 mm bed): only fits after +90 deg Z rotation!
    plate_stl = _write_box_stl(tmp_path / "wide_y.stl", 315.0, 335.0, 5.0)
    res = bambu_cad_preview.score_orientations(plate_stl, printer="h2s")
    best = res["recommended"]
    assert best["fits_build_volume"] is True
    assert best["size_mm"][0] == pytest.approx(335.0, abs=0.1)
    assert best["size_mm"][1] == pytest.approx(315.0, abs=0.1)
    assert best["size_mm"][2] == pytest.approx(5.0, abs=0.1)
    # Applying returned matrix to corner (315/2, 335/2, 0) must rotate Y into X (335mm along X, 315mm along Y)
    m = best["rotation_matrix_3x3"]
    rx = abs(m[0][0] * 315.0) + abs(m[0][1] * 335.0)
    ry = abs(m[1][0] * 315.0) + abs(m[1][1] * 335.0)
    assert rx <= 340.0 + 0.1 and ry <= 320.0 + 0.1

    # 2. 3MF with one valid mesh and one missing component must raise ValueError (not return verdict='OK')
    broken_3mf = tmp_path / "broken_ref.3mf"
    with zipfile.ZipFile(broken_3mf, "w") as zf:
        zf.writestr(
            "3D/3dmodel.model",
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">\n'
            '  <resources>\n'
            '    <object id="1" type="model"><mesh><vertices>'
            '<vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="0"/>'
            '</vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>\n'
            '    <object id="2" type="model"><components>'
            '<component p:path="/3D/Objects/missing.model" objectid="99"/>'
            '</components></object>\n'
            '  </resources>\n'
            '  <build><item objectid="1"/><item objectid="2"/></build>\n'
            '</model>\n',
        )
    with pytest.raises(ValueError, match="Unresolved 3MF references"):
        bambu_cad_preview.score_orientations(broken_3mf)

