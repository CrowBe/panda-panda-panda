"""Standalone hygiene & contract tests for Panda Panda Panda."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = [
    REPO_ROOT / "scripts" / "bambu_context.py",
    REPO_ROOT / "scripts" / "bambu_import.py",
    REPO_ROOT / "scripts" / "bambu_prepare.py",
    REPO_ROOT / "scripts" / "bambu_projects.py",
    REPO_ROOT / "scripts" / "bambu_release.py",
    REPO_ROOT / "scripts" / "bambu_preflight.py",
    REPO_ROOT / "scripts" / "bambu_3mf_pack.py",
    REPO_ROOT / "scripts" / "bambu_cad_preview.py",
    REPO_ROOT / "scripts" / "bambu_slice_gate.py",
    REPO_ROOT / "scripts" / "bambu_measurements.py",
    REPO_ROOT / "scripts" / "bambu_fit_test.py",
    REPO_ROOT / "scripts" / "bambu_viewer.py",
    REPO_ROOT / "scripts" / "bambu_guide.py",
    REPO_ROOT / "scripts" / "bambu_printers.py",
    REPO_ROOT / "scripts" / "bambu_hardware.py",
    REPO_ROOT / "scripts" / "bambu_spools.py",
    REPO_ROOT / "scripts" / "bambu_hms.py",
    REPO_ROOT / "scripts" / "bambu_log.py",
]


def test_core_scripts_are_pure_stdlib() -> None:
    allowed_local = {p.stem for p in SCRIPTS}
    stdlib = set(sys.stdlib_module_names)
    for script in SCRIPTS:
        tree = ast.parse(script.read_text(encoding="utf-8"), filename=str(script))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    assert top in stdlib or top in allowed_local, f"{script.name} imports non-stdlib {top!r}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".", 1)[0]
                assert top in stdlib or top in allowed_local, f"{script.name} imports non-stdlib {top!r}"


def test_p2s_template_valid_json() -> None:
    tpl = json.loads((REPO_ROOT / "data" / "bambu_p2s_project_settings_template.json").read_text(encoding="utf-8"))
    assert tpl["printer_settings_id"] == "Bambu Lab P2S 0.4 nozzle"
    assert len(tpl["filament_colour"]) == 4


def test_h2d_template_valid_json_and_dual_nozzle_shape() -> None:
    tpl = json.loads((REPO_ROOT / "data" / "bambu_h2d_project_settings_template.json").read_text(encoding="utf-8"))
    p2s = json.loads((REPO_ROOT / "data" / "bambu_p2s_project_settings_template.json").read_text(encoding="utf-8"))
    assert tpl["printer_settings_id"] == "Bambu Lab H2D 0.4 nozzle"
    assert tpl["printer_model"] == "Bambu Lab H2D"
    # Same settings as the P2S template, plus the per-filament value counts Bambu Studio writes for
    # multi-variant filaments and the per-preset delta block the packer strips out.
    assert set(tpl) - set(p2s) == {"_panda_preset_overrides", "filament_dev_value_count"}
    for entry in tpl["filament_dev_value_count"]:
        key, counts = entry.split(":")
        assert sum(int(c) for c in counts.split(",")) == len(tpl[key])
        assert len(counts.split(",")) == len(tpl["filament_colour"])
    assert set(p2s) - set(tpl) == set()

    filaments = len(tpl["filament_colour"])
    assert filaments == 8
    assert tpl["nozzle_diameter"] == ["0.4", "0.4"]
    assert tpl["extruder_printable_area"] == ["0x0,325x0,325x320,0x320", "25x0,350x0,350x320,25x320"]
    assert tpl["extruder_printable_height"] == ["320", "325"]
    assert len(tpl["flush_volumes_matrix"]) == filaments * filaments * 2
    assert len(tpl["flush_multiplier"]) == 2
    assert len(tpl["filament_map"]) == filaments
    assert len(tpl["filament_settings_id"]) == filaments
    # Filament settings are stored once per filament and nozzle variant, indexed by filament_self_index.
    variants = len(tpl["filament_self_index"]) // filaments
    assert tpl["filament_self_index"] == [str(i + 1) for i in range(filaments) for _ in range(variants)]
    assert len(tpl["filament_extruder_variant"]) == len(tpl["filament_self_index"])
    assert len(tpl["nozzle_temperature"]) == len(tpl["filament_self_index"])
    # Process and printer settings carry one value per nozzle variant.
    assert len(tpl["print_extruder_id"]) == len(tpl["print_extruder_variant"]) == len(tpl["outer_wall_speed"])
    assert len(tpl["printer_extruder_id"]) == len(tpl["printer_extruder_variant"]) == len(tpl["retraction_length"])
    # The real H2D machine G-code, not the generic base-profile fallback.
    assert "machine: H2D" in tpl["machine_start_gcode"]
    assert "H2D" in tpl["change_filament_gcode"].splitlines()[0]

    overrides = tpl["_panda_preset_overrides"]
    assert "0.08mm Extra Fine @BBL H2D" in overrides
    assert overrides["0.08mm Extra Fine @BBL H2D"]["layer_height"] == "0.08"
    for delta in overrides.values():
        assert set(delta) <= set(tpl)
        assert "print_settings_id" not in delta


def test_zero_hardcoded_private_lan_ips_or_serials() -> None:
    forbidden = [
        re.compile(r"\b192\.168\.\d+\.\d+\b"),
        re.compile(r"\b10\.\d+\.\d+\.\d+\b"),
        re.compile(r"\b22E[0-9A-Z]{10,}\b"),
    ]
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file() or {".git", "__pycache__", "node_modules"}.intersection(path.parts) or any(p.startswith(".venv") for p in path.parts):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pat in forbidden:
            assert not pat.search(text), f"Sensitive pattern {pat.pattern!r} found in {path}"


def test_install_sh_syntax() -> None:
    proc = subprocess.run(["bash", "-n", str(REPO_ROOT / "install.sh")], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def test_readme_guide_gifs_valid_gif89a() -> None:
    for name in (
        "boop-clicker-demo.gif",
        "doghouse-stopmotion-guide.gif",
        "bcst-assembly-guide.gif",
        "disconnect-supports-guide.gif",
    ):
        p = REPO_ROOT / "assets" / name
        assert p.is_file(), f"Missing asset: {p}"
        raw = p.read_bytes()
        assert raw[:6] == b"GIF89a", f"{name} is not a GIF89a animation"
        assert len(raw) > 1024, f"{name} unexpectedly tiny"


def test_readme_hardware_visuals_valid_jpeg() -> None:
    for name in (
        "1-magnets.jpg",
        "2-nfc-tags.jpg",
        "3-bearings-608.jpg",
        "4-led-pucks.jpg",
        "5-windup-springs.jpg",
    ):
        p = REPO_ROOT / "assets" / "hardware" / name
        assert p.is_file(), f"Missing hardware asset: {p}"
        raw = p.read_bytes()
        assert raw[:3] == b"\xff\xd8\xff", f"{name} is not a JPEG image"
        assert len(raw) > 1024, f"{name} unexpectedly tiny"
