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


def test_radial_magnet_pocket_beveled_profile_and_boss() -> None:
    # Beveled collar (R=23.6 at lower edge Z=-3.1, R=24.6 at top rim Z=+3.1) with inner cavity R=17.45
    cutter, boss, meta = cad_lib.radial_magnet_pocket(
        "6x3",
        outer_radius_mm=(23.6, 24.6),
        inner_radius_mm=17.45,
        extra_depth_mm=0.20,
    )
    assert boss is None
    assert meta["r_outer_min_chord_mm"] == pytest.approx(23.6, abs=0.05)
    assert meta["r_bottom_mm"] == pytest.approx(20.4, abs=0.05)
    assert meta["sagitta_mm"] == pytest.approx(0.20, abs=0.01)
    assert meta["remaining_inner_wall_mm"] >= 1.2

    collar = m3d.Manifold.cylinder(10.0, 23.6, 24.6, 48).translate((0.0, 0.0, -5.0))
    cut_collar = collar - cutter
    assert len(cut_collar.decompose()) == 1
    assert cut_collar.volume() < collar.volume()

    # Tight inner cavity breaches flush depth and MUST raise ValueError
    with pytest.raises(ValueError, match="add_flat_boss=True"):
        cad_lib.radial_magnet_pocket("6x3", outer_radius_mm=(23.6, 24.6), inner_radius_mm=20.0)

    # Raised tangential boss recovers full depth cleanly when unioned BEFORE subtracting cutter
    b_cutter, b_solid, b_meta = cad_lib.radial_magnet_pocket(
        "6x3",
        outer_radius_mm=(23.6, 24.6),
        inner_radius_mm=20.0,
        add_flat_boss=True,
        azimuth_deg=38.0,
    )
    assert b_solid is not None
    assert b_meta["boss_seat_radius_mm"] >= 24.6
    assert b_meta["remaining_inner_wall_mm"] >= 1.2
    bossed = (collar + b_solid) - b_cutter
    assert len(bossed.decompose()) == 1
    assert bossed.volume() > 0

    # Thin shell (outer=25, inner=24, 1.0mm wall < 1.2mm min_inner_wall): boss MUST stay attached to shell (single solid!)
    thin_shell = (
        m3d.Manifold.cylinder(12.0, 25.0, 25.0, 48).translate((0.0, 0.0, -6.0))
        - m3d.Manifold.cylinder(14.0, 24.0, 24.0, 48).translate((0.0, 0.0, -7.0))
    )
    tb_cut, tb_boss, tb_meta = cad_lib.radial_magnet_pocket(
        "6x3", outer_radius_mm=25.0, inner_radius_mm=24.0, add_flat_boss=True
    )
    assert tb_boss is not None
    assert tb_meta["remaining_inner_wall_mm"] >= 1.2
    thin_attached = (thin_shell + tb_boss) - tb_cut
    assert len(thin_attached.decompose()) == 1

    # Impossibly thin wall (0.5mm) cannot anchor safely without detaching or breaching -> ValueError
    with pytest.raises(ValueError, match="attach a raised boss"):
        cad_lib.radial_magnet_pocket("6x3", outer_radius_mm=25.0, inner_radius_mm=24.5, add_flat_boss=True)

    # Piecewise-linear knot profile catches an interior cavity ridge analytically, and unrestricted callables are rejected
    with pytest.raises(ValueError, match="add_flat_boss=True"):
        cad_lib.radial_magnet_pocket(
            "6x3",
            outer_radius_mm=25.0,
            inner_radius_mm=[(-3.1, 17.0), (0.0, 21.5), (3.1, 17.0)],
        )
    with pytest.raises(ValueError, match="Callable radius profiles"):
        cad_lib.radial_magnet_pocket("6x3", outer_radius_mm=lambda z: 25.0)


def test_flat_inlay_pocket_on_tapered_cylinder_and_bezel() -> None:
    # Reproduces King Crunch v3 tapered stalk (R=20.8 -> 19.5) with inner cavity R=12.93: flush recess breaches cavity!
    with pytest.raises(ValueError, match="with_bezel=True"):
        cad_lib.flat_inlay_pocket_on_cylinder(
            width_mm=24.8,
            height_mm=17.8,
            tile_thickness_mm=2.6,
            outer_radius_mm=(20.8, 19.5),
            inner_radius_mm=12.93,
        )

    # Narrower tile fits flush without bezel on solid stalk
    narrow_cut, narrow_bez, narrow_meta = cad_lib.flat_inlay_pocket_on_cylinder(
        width_mm=14.0,
        height_mm=12.0,
        tile_thickness_mm=2.0,
        outer_radius_mm=(20.8, 19.5),
        inner_radius_mm=12.93,
    )
    assert narrow_bez is None
    assert narrow_meta["y_back_mm"] <= narrow_meta["y_chord_min_mm"] - 2.2 + 1e-6
    assert narrow_meta["remaining_inner_wall_mm"] >= 1.2

    # Wide tile with bezel unions cleanly before subtraction and keeps >= 1.2mm wall to inner cavity
    bez_cut, bez_solid, bez_meta = cad_lib.flat_inlay_pocket_on_cylinder(
        width_mm=24.8,
        height_mm=17.8,
        tile_thickness_mm=2.6,
        outer_radius_mm=(20.8, 19.5),
        inner_radius_mm=12.93,
        with_bezel=True,
    )
    assert bez_solid is not None
    assert bez_meta["remaining_inner_wall_mm"] >= 1.2
    stalk = (
        m3d.Manifold.cylinder(26.0, 20.8, 19.5, 48).translate((0.0, 0.0, -13.0))
        - m3d.Manifold.cylinder(28.0, 12.93, 12.93, 48).translate((0.0, 0.0, -14.0))
    )
    res = (stalk + bez_solid) - bez_cut
    assert len(res.decompose()) == 1
    assert res.volume() > 0


@pytest.mark.parametrize(
    ("face_dir", "expected_key", "key_probe_xyz", "opposite_probe_xyz"),
    [
        ("-Y", "-X", (-17.0, 0.0, 10.5), (17.0, 0.0, 10.5)),
        ("+Y", "+X", (17.0, 0.0, 10.5), (-17.0, 0.0, 10.5)),
        ("+X", "-Y", (0.0, -17.0, 10.5), (0.0, 17.0, 10.5)),
        ("-X", "+Y", (0.0, 17.0, 10.5), (0.0, -17.0, 10.5)),
    ],
)
def test_windup_walker_cavity_all_four_directions_ribs_and_roof(
    face_dir: str,
    expected_key: str,
    key_probe_xyz: tuple[float, float, float],
    opposite_probe_xyz: tuple[float, float, float],
) -> None:
    import math

    cav, meta = cad_lib.windup_walker_cavity(
        face_dir=face_dir,
        radial_clearance_mm=0.25,
        rib_count=6,
        rib_interference_mm=0.15,
        roof_mode="stepped_ring",
    )
    assert meta["key_axis"] == expected_key
    assert meta["top_contact_z_mm"] == pytest.approx(36.75, abs=1e-6)
    assert meta["rib_projection_mm"] == pytest.approx(0.40, abs=1e-6)
    assert meta["requires_bridge_coupon_check"] is False

    shell = m3d.Manifold.cylinder(48.0, 20.0, 18.0, 48) - cav
    assert len(shell.decompose()) == 1

    # Keyway opens cleanly through expected forward-walking side and stays solid on opposite side
    probe_open = m3d.Manifold.cube((2.0, 2.0, 2.0), center=True).translate(key_probe_xyz)
    probe_solid = m3d.Manifold.cube((2.0, 2.0, 2.0), center=True).translate(opposite_probe_xyz)
    assert (shell ^ probe_open).volume() == 0.0
    assert (shell ^ probe_solid).volume() > 7.5

    # Cross-section at Z=25mm verifies true 0.15mm radial rib interference (0.40mm inward from cleared wall)
    sl = shell.slice(25.0)
    inner_rs = [
        math.hypot(x, y)
        for poly in sl.to_polygons()
        if max(math.hypot(x, y) for x, y in poly) < 15.0
        for x, y in poly
    ]
    assert inner_rs
    assert min(inner_rs) == pytest.approx(11.767, abs=0.05)
    assert max(inner_rs) == pytest.approx(12.167, abs=0.05)


def test_export_multicolor_manifest_printer_aware(tmp_path: Path) -> None:
    import json

    box = m3d.Manifold.cube((20.0, 20.0, 10.0), center=True).translate((0.0, 0.0, 5.0))
    man_path = cad_lib.export_multicolor_manifest(
        [("body", box, 1)],
        tmp_path,
        object_name="MiniPart",
        printer="a1_mini",
    )
    data = json.loads(man_path.read_text(encoding="utf-8"))
    assert data["printer"] == "a1_mini"
    assert data["preset"] == "0.24mm Draft @BBL A1M"
    assert data["objects"][0]["transform"] == "1 0 0 0 1 0 0 0 1 90.0 90.0 0.0"


def test_gridfinity_baseplate_and_bin_dimensions_and_watertight(tmp_path: Path) -> None:
    bp = cad_lib.gridfinity_baseplate(2, 1, magnet_holes=True)
    assert len(bp.decompose()) == 1
    bb = bp.bounding_box()
    assert (bb[3] - bb[0]) == pytest.approx(84.0, abs=0.05)
    assert (bb[4] - bb[1]) == pytest.approx(42.0, abs=0.05)
    assert bb[2] == pytest.approx(0.0, abs=1e-4)

    gf_bin = cad_lib.gridfinity_bin(2, 1, 3, stackable_lip=True, magnet_holes=True)
    assert len(gf_bin.decompose()) == 1
    bbb = gf_bin.bounding_box()
    assert (bbb[3] - bbb[0]) == pytest.approx(83.5, abs=0.05)
    assert (bbb[4] - bbb[1]) == pytest.approx(41.5, abs=0.05)
    assert (bbb[5] - bbb[2]) == pytest.approx(25.4, abs=0.05)

    bin_stl = tmp_path / "gf_bin.stl"
    cad_lib.manifold_to_stl(gf_bin, bin_stl)
    rcpt = bambu_cad_preview.inspect_cad(bin_stl, render_png=False, receipt_path=tmp_path / "bin_rcpt.json")
    assert rcpt["verdict"] == "PASS", rcpt["blockers"]


def test_multiboard_snap_and_tile_mount_watertight(tmp_path: Path) -> None:
    snap = cad_lib.multiboard_snap(clearance=0.15, flush=True)
    assert len(snap.decompose()) == 1
    sbb = snap.bounding_box()
    assert (sbb[5] - sbb[2]) == pytest.approx(6.4, abs=0.05)

    mount = cad_lib.multiboard_tile_mount(cols=2, rows=1)
    assert len(mount.decompose()) == 1
    mbb = mount.bounding_box()
    assert (mbb[3] - mbb[0]) == pytest.approx(50.0, abs=0.05)
    assert (mbb[4] - mbb[1]) == pytest.approx(25.0, abs=0.05)

    mount_stl = tmp_path / "mb_mount.stl"
    cad_lib.manifold_to_stl(mount, mount_stl)
    rcpt = bambu_cad_preview.inspect_cad(mount_stl, render_png=False, receipt_path=tmp_path / "mb_rcpt.json")
    assert rcpt["verdict"] == "PASS", rcpt["blockers"]


def test_scaled_with_preserved_hardware_nonuniform_z_and_pause_height() -> None:
    uncut = m3d.Manifold.cube((40.0, 40.0, 20.0), center=False).translate((-20.0, -20.0, 0.0))
    mag_cut, mag_meta = cad_lib.magnet_pocket("6x3", method="embed", embed_cover_mm=0.60)
    # Place magnet feature at anchor (10, 0, 5) on uncut body; non-uniform scale (1.5, 1.25, 2.0)
    scaled, pauses = cad_lib.scaled_with_preserved_hardware(
        uncut,
        (1.5, 1.25, 2.0),
        [{"cutter": mag_cut, "anchor": (10.0, 0.0, 5.0), "meta": mag_meta}],
    )
    bb = scaled.bounding_box()
    assert (bb[3] - bb[0]) == pytest.approx(60.0, abs=0.05)
    assert (bb[4] - bb[1]) == pytest.approx(50.0, abs=0.05)
    assert (bb[5] - bb[2]) == pytest.approx(40.0, abs=0.05)

    # Anchor z=5.0 scaled by 2.0 -> 10.0mm; unscaled embed cavity pause_z_mm=3.75 -> updated pause at 13.75mm
    assert pauses == [pytest.approx(13.75, abs=1e-3)]

    # Verify exact 1:1 unscaled cavity volume was subtracted (60*50*40 - pi*3.1^2*3.15)
    expected_cut_vol = mag_cut.volume()
    assert (60.0 * 50.0 * 40.0 - scaled.volume()) == pytest.approx(expected_cut_vol, rel=0.01)

    # Verify cavity sits at scaled X=15mm, Z in [10.60..13.75], NOT stretched to 6.30mm height
    probe_inside = m3d.Manifold.cube((2.0, 2.0, 1.0), center=True).translate((15.0, 0.0, 12.0))
    probe_above = m3d.Manifold.cube((2.0, 2.0, 1.0), center=True).translate((15.0, 0.0, 15.0))
    assert (scaled ^ probe_inside).volume() == 0.0
    assert (scaled ^ probe_above).volume() == pytest.approx(4.0, abs=0.05)

