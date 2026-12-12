"""Tests for optional cad_lib/ parametric FDM primitives (auto-skips if manifold3d is not installed)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

m3d = pytest.importorskip("manifold3d")
pytest.importorskip("trimesh")
pytest.importorskip("shapely")
pytest.importorskip("PIL")

REPO_ROOT = Path(__file__).resolve().parent.parent
for p in (REPO_ROOT, REPO_ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import bambu_3mf_pack  # noqa: E402
import bambu_cad_preview  # noqa: E402
import bambu_hardware  # noqa: E402
import cad_lib  # noqa: E402


@pytest.mark.parametrize("size", ["6x3", "8x3"])
def test_drawer_matches_magnet_cutters(size: str) -> None:
    spec = bambu_hardware.HARDWARE_CATALOG[f"magnets_{size}"]["cad_spec"]
    for method in ("press", "embed"):
        cutter, meta = cad_lib.magnet_pocket(size, method=method)
        bounds = cutter.bounding_box()
        assert bounds[3] - bounds[0] == pytest.approx(spec["pocket_diameter_mm"])
        assert meta["cavity_height_mm"] == spec["pocket_depth_mm"]
        assert meta["min_surrounding_wall_mm"] == spec["min_wall_mm"]
        if method == "embed":
            assert bounds[2] == pytest.approx(spec["embed_cover_mm"])
            assert bounds[5] == pytest.approx(meta["pause_z_mm"])


def test_counterbore_and_nut_pocket_avoid_hole_ceiling(tmp_path: Path) -> None:
    block = m3d.Manifold.cube((24.0, 24.0, 12.0), center=False).translate((-12.0, -12.0, 0.0))

    # Naive two-cylinder counterbore triggers hole_ceiling warning
    naive_cb = (
        m3d.Manifold.cylinder(4.2, 3.0, 3.0, 36).translate((0, 0, -0.1))
        + m3d.Manifold.cylinder(12.2, 1.7, 1.7, 36).translate((0, 0, -0.1))
    )
    naive_stl = cad_lib.manifold_to_stl(block - naive_cb, tmp_path / "naive_cb.stl")
    naive_rcpt = bambu_cad_preview.inspect_cad(naive_stl, render_png=False, receipt_path=tmp_path / "naive.json")
    assert any(f["rule"] == "hole_ceiling" for f in naive_rcpt["findings"]), naive_rcpt["findings"]

    # Sacrificial-bridge counterbore from cad_lib passes hole_ceiling cleanly AND does not false-trigger pin on M3 bore
    good_cb = cad_lib.fastener_hole("M3", depth=12.0, kind="counterbore")
    good_stl = cad_lib.manifold_to_stl(block - good_cb, tmp_path / "good_cb.stl")
    good_rcpt = bambu_cad_preview.inspect_cad(good_stl, render_png=False, receipt_path=tmp_path / "good.json")
    assert good_rcpt["verdict"] == "PASS"
    assert not any(f["rule"] == "hole_ceiling" for f in good_rcpt["findings"]), good_rcpt["findings"]
    assert not any(f["rule"] == "pin" for f in good_rcpt["findings"]), good_rcpt["findings"]

    # Top-opening blind tray / pocket floor at Z=4mm must NOT false-trigger floating
    tray = (
        m3d.Manifold.cube((30.0, 30.0, 14.0), center=False).translate((-15.0, -15.0, 0.0))
        - m3d.Manifold.cube((22.0, 22.0, 12.0), center=False).translate((-11.0, -11.0, 4.0))
    )
    tray_stl = cad_lib.manifold_to_stl(tray, tmp_path / "tray.stl")
    tray_rcpt = bambu_cad_preview.inspect_cad(tray_stl, render_png=False, receipt_path=tmp_path / "tray.json")
    assert tray_rcpt["verdict"] == "PASS", tray_rcpt
    assert not any(f["rule"] == "floating" for f in tray_rcpt["findings"]), tray_rcpt["findings"]

    # Embedded nut pocket reports pause_z_mm
    nut_cut, meta = cad_lib.nut_pocket("M4", depth=12.0, embed=True)
    assert meta["method"] == "embed"
    assert meta["pause_z_mm"] > 3.0
    assert (block - nut_cut).volume() < block.volume()


def test_horizontal_hole_round_vs_roofed_and_hardware_cutouts(tmp_path: Path) -> None:
    h_small = cad_lib.horizontal_hole(10.0, 20.0)
    bb_small = h_small.bounding_box()
    assert pytest.approx(bb_small[5] - bb_small[2], abs=0.2) == 10.0

    h_big = cad_lib.horizontal_hole(20.0, 20.0)
    bb_big = h_big.bounding_box()
    # Roof crown rises above r=10.0 to ~r/sin(60)=11.55
    assert bb_big[5] > 11.0

    mag_cut, mag_meta = cad_lib.magnet_pocket("6x3", method="embed")
    assert mag_meta["pause_z_mm"] == pytest.approx(3.75, abs=0.05)
    assert mag_cut.volume() > 0

    plaque = m3d.Manifold.cube((40.0, 40.0, 10.0), center=False).translate((-20.0, -20.0, 0.0))
    cut_mx = plaque - cad_lib.mx_switch_cutout(total_depth=10.0)
    cut_kh = plaque - cad_lib.keyhole_hanger()
    assert cut_mx.volume() < plaque.volume()
    assert cut_kh.volume() < plaque.volume()


def test_snap_arm_strain_corbel_and_stand_tilted(tmp_path: Path) -> None:
    arm, catch, report = cad_lib.snap_arm(length=22.0, thickness=2.0, width=6.0, material="petg", often=True)
    assert report["within_repeated_limit"] is True
    assert arm.volume() > 0 and catch.volume() > 0

    with pytest.raises(ValueError, match="strain"):
        cad_lib.snap_arm(length=20.0, thickness=2.0, width=6.0, catch_depth=4.0, material="pla")
    with pytest.raises(ValueError, match="thickness"):
        cad_lib.snap_arm(length=20.0, thickness=0.0, width=6.0, material="pla")

    # High-strain TPU auto-size must stay non-self-intersecting
    tpu_arm, _, _ = cad_lib.snap_arm(length=22.0, thickness=2.0, width=6.0, material="tpu", often=False)
    assert tpu_arm.volume() > 0

    c = cad_lib.corbel(width=20.0, projection=12.0, tip_height=5.0)
    cbb = c.bounding_box()
    assert cbb[0] == pytest.approx(-10.0, abs=0.05) and cbb[3] == pytest.approx(10.0, abs=0.05)
    assert cbb[1] == pytest.approx(0.0, abs=0.05) and cbb[4] == pytest.approx(12.0, abs=0.05)
    assert cbb[2] == pytest.approx(-17.0, abs=0.05) and cbb[5] == pytest.approx(0.0, abs=0.05)

    box = m3d.Manifold.cube((20.0, 20.0, 20.0), center=False)
    tilted_bare = cad_lib.stand_tilted(box, tilt_deg=45.0, axis="x", facet_mm=2.5, add_fins=False)
    # Verify actual horizontal bed-contact flat width matches requested facet_mm (~2.5mm, >= 2.0mm)
    t_mesh = tilted_bare.to_mesh()
    bed_ys = [float(v[1]) for v in t_mesh.vert_properties if float(v[2]) <= 0.05]
    assert (max(bed_ys) - min(bed_ys)) == pytest.approx(2.5, abs=0.05)

    tilted = cad_lib.stand_tilted(box, tilt_deg=45.0, axis="x", facet_mm=2.5, add_fins=True)
    stl = cad_lib.manifold_to_stl(tilted, tmp_path / "tilted.stl")
    rcpt = bambu_cad_preview.inspect_cad(stl, render_png=False, receipt_path=tmp_path / "tilted.json")
    assert rcpt["verdict"] == "PASS", rcpt


def test_grille_text_color_region_and_multicolor_export(tmp_path: Path) -> None:
    lid = m3d.Manifold.cube((60.0, 40.0, 3.0), center=False).translate((-30.0, -20.0, 0.0))
    vented = lid - cad_lib.grille_cutout(50.0, 30.0, 5.0, cell_mm=8.0, web_mm=1.2, shape="hex").translate((0, 0, -1.0))
    assert vented.volume() < lid.volume()

    with pytest.raises(ValueError, match="bottom bed face"):
        cad_lib.render_text_solid("HI", height_mm=10.0, depth_mm=0.8, style="raised", face="bottom")
    with pytest.raises(ValueError, match=">= 0.6mm"):
        cad_lib.render_text_solid("HI", height_mm=10.0, depth_mm=0.3, style="flush", face="top")

    txt = cad_lib.render_text_solid("P2S", height_mm=10.0, depth_mm=0.8, style="raised", face="top")
    assert txt.volume() > 0

    base = m3d.Manifold.cube((30.0, 30.0, 6.0), center=False).translate((-15.0, -15.0, 0.0))
    inlay = m3d.Manifold.cube((12.0, 12.0, 1.0), center=False).translate((-6.0, -6.0, 5.0))
    base_cut, region = cad_lib.apply_color_region(base, inlay)
    assert base_cut.volume() < base.volume()

    manifest = cad_lib.export_multicolor_manifest(
        [("base", base_cut, 3), ("inlay", region, 1)],
        tmp_path / "mc_out",
        object_name="Badge",
        mode="functional",
        pause_z=[3.6],
    )
    packed = tmp_path / "badge.3mf"
    res = bambu_3mf_pack.pack_from_manifest(manifest, packed)
    assert res["verdict"] == "PROCEED"
    assert res["mode"] == "functional"
    assert len(res["pause_layers"]) == 1
