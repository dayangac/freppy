from __future__ import annotations

import sys
from pathlib import Path

import pytest

from freppy.parts.kicad import find_footprint, library_dirs

KICAD = Path("/Applications/KiCad/KiCad.app/Contents")


@pytest.fixture(scope="session")
def library() -> Path:
    if not find_footprint("Package_SO", "SOIC-8_3.9x4.9mm_P1.27mm"):
        pytest.skip("KiCad footprint libraries are not installed")
    return next(p for p in library_dirs() if (p / "Package_SO.pretty").is_dir())


@pytest.fixture(scope="session")
def pcbnew_python() -> str:
    path = KICAD / "Frameworks/Python.framework/Versions/Current/bin/python3"
    if sys.platform != "darwin" or not path.is_file():
        pytest.skip("KiCad's Python is not installed")
    return str(path)
