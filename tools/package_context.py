#!/usr/bin/env python3
"""Build the standalone Panda Context skill ZIP from a fixed list of public files."""

import argparse
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/panda-context"
FILES = (
    ROOT / "LICENSE",
    SKILL / "SKILL.md",
    ROOT / "scripts/bambu_cad_preview.py",
    ROOT / "scripts/bambu_hardware.py",
    ROOT / "scripts/bambu_measurements.py",
    ROOT / "scripts/bambu_printers.py",
    SKILL / "scripts/check_attachment.py",
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dist/panda-context.zip"))
    output = parser.parse_args().output
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w") as archive:
        for source in FILES:
            relative = source.relative_to(SKILL if source.is_relative_to(SKILL) else ROOT)
            # ZipInfo defaults to a fixed timestamp and stored bytes, independent of zlib.
            info = zipfile.ZipInfo(f"panda-context/{relative.as_posix()}")
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, source.read_bytes())
    print(output)


if __name__ == "__main__":
    main()
