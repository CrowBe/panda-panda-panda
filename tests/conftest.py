"""Suite-wide pytest fixtures for environment isolation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bambu_printers  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_panda_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure local developer PANDA_PRINTER / PANDA_NOZZLE exports never leak into offline tests."""
    monkeypatch.delenv(bambu_printers.PRINTER_ENV_VAR, raising=False)
    monkeypatch.delenv(bambu_printers.NOZZLE_ENV_VAR, raising=False)
