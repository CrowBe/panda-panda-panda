"""Exercise the upload archive, not the checkout's Python import path."""

import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def package(directory):
    subprocess.run([sys.executable, "-IS", ROOT / "tools/package_context.py"], cwd=directory, check=True)
    return directory / "dist/panda-context.zip"


def test_reproducible_skill_contains_only_offline_files(tmp_path, monkeypatch):
    monkeypatch.setenv("PPP_HOME", str(tmp_path))
    (tmp_path / "hardware_inventory.json").write_text('{"notes":"private drawer"}')
    archive = package(tmp_path)
    first = archive.read_bytes()
    (tmp_path / "hardware_inventory.json").unlink()
    assert package(tmp_path).read_bytes() == first
    with zipfile.ZipFile(archive) as upload:
        assert sorted(upload.namelist()) == [
            "panda-context/LICENSE",
            "panda-context/SKILL.md",
            "panda-context/scripts/bambu_cad_preview.py",
            "panda-context/scripts/bambu_hardware.py",
            "panda-context/scripts/bambu_measurements.py",
            "panda-context/scripts/bambu_printers.py",
            "panda-context/scripts/check_attachment.py",
        ]
        assert all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in upload.infolist())
        skill = upload.read("panda-context/SKILL.md").decode()
        assert skill.startswith("---\nname: panda-context\ndescription:")
        assert "check_attachment.py" in skill
        assert "#FF9016" not in skill and "#FFFDD0" not in skill


@pytest.fixture
def checker(tmp_path, monkeypatch):
    monkeypatch.setenv("PPP_HOME", str(tmp_path / "workshop"))
    monkeypatch.setenv("PANDA_PRINTER", "p2s")
    context = [sys.executable, ROOT / "scripts/bambu_context.py"]
    subprocess.run(context + ["register", "--alias", "mini", "--printer", "a1_mini", "--nozzle", "0.4"],
                   check=True, capture_output=True)
    brief = subprocess.check_output(context + ["brief", "--target", "mini", "--material", "PLA", "--json"])
    (tmp_path / "brief.json").write_bytes(brief)
    with zipfile.ZipFile(package(tmp_path)) as upload:
        upload.extractall(tmp_path)

    # A closed tetrahedron wider than the mini but within the default printer's volume.
    vertices = ["0 0 0", "200 0 0", "0 30 0", "0 0 30"]
    lines = ["solid part"]
    for face in [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]:
        lines.extend(["facet normal 0 0 0", "outer loop"])
        lines.extend("vertex " + vertices[i] for i in face)
        lines.extend(["endloop", "endfacet"])
    (tmp_path / "part.stl").write_text("\n".join(lines + ["endsolid part"]))

    def check(*args):
        return subprocess.run([
            sys.executable, "-ESB", "panda-context/scripts/check_attachment.py",
            "--nozzle", "0.4", "--material", "PLA", *args,
        ], cwd=tmp_path, env={"PATH": "", "HOME": str(tmp_path), "PANDA_PRINTER": "p2s"},
            text=True, capture_output=True)

    return check


def test_attachment_uses_reviewed_mini_brief(checker, tmp_path):
    args = ["--printer", "a1_mini", "--brief", "brief.json", "--confirm-mm", "--input", "part.stl"]
    result = checker(*args)
    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)
    assert report["verdict"] == "BLOCKED"
    assert report["bed_mm"] == [180, 180, 180]
    assert report["size_mm"] == [200, 30, 30]
    assert any(f["rule"] == "build_volume" and f["severity"] == "fail" for f in report["findings"])
    assert str(tmp_path) not in result.stdout
    assert not (tmp_path / "cad-preview-receipt.json").exists()

    # A separately confirmed manual brief can select a different target.
    manual = checker("--printer", "p2s", "--confirm-mm", "--input", "part.stl")
    assert manual.returncode == 0, manual.stderr
    assert json.loads(manual.stdout)["verdict"] == "PASS"


@pytest.mark.parametrize("name,key", [("PETG HF", "petg-hf"), ("PLA Basic", "pla"), ("PLA Matte", "pla-matte")])
def test_attachment_matches_catalog_material_without_losing_variant(checker, tmp_path, name, key):
    brief = subprocess.check_output([sys.executable, ROOT / "scripts/bambu_context.py", "brief",
                                     "--target", "mini", "--material", name, "--json"])
    assert json.loads(brief)["material"] == name
    (tmp_path / "brief.json").write_bytes(brief)
    args = ["--printer", "a1_mini", "--brief", "brief.json", "--confirm-mm", "--input", "part.stl"]
    result = checker(*args, "--material", key)
    assert result.returncode == 1, result.stderr
    assert json.loads(result.stdout)["material"] == key
    assert checker(*args, "--material", "pla-silk").returncode == 2


def test_attachment_requires_current_target_and_confirmed_scale(checker, tmp_path):
    mini = ["--printer", "a1_mini", "--brief", "brief.json"]
    for args, reason in [
        (["--input", "part.stl", "--confirm-mm"], "--printer"),
        ([*mini, "--input", "part.stl"], "--confirm-mm"),
        (["--printer", "p2s", "--brief", "brief.json", "--confirm-mm", "--input", "part.stl"], "brief"),
        ([*mini, "--confirm-mm", "--input", "unavailable.stl"], "download"),
        ([*mini, "--confirm-mm", "--input", "brief.json"], "download"),
    ]:
        result = checker(*args)
        assert result.returncode == 2 and not result.stdout
        assert reason in result.stderr.splitlines()[-1].lower()
    (tmp_path / "part.stl").write_text("not a mesh")
    invalid = checker(*mini, "--confirm-mm", "--input", "part.stl")
    assert invalid.returncode == 2 and not invalid.stdout and "download" in invalid.stderr.lower()
