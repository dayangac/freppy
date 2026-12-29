from __future__ import annotations

from pathlib import Path

import pytest

from freppy.features.convert.model import Component, Mark
from freppy.models import Pad, PartShape
from freppy.parts.kicad import library_dirs

FILES = Path(__file__).parent / "files"
SMD = ["F.Cu", "F.Mask", "F.Paste"]


def circle(r, n=48):
    import math

    return [
        (r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)) for i in range(n)
    ]


def every_kind() -> Component:
    """One part with each kind of pad that freppy knows, and nothing symmetric."""
    pads = [
        Pad(ref="", number="1", x=-4, y=-3, width=1.5, height=0.8, layers=SMD),
        Pad(ref="", number="2", x=-2, y=-3, width=1.5, height=0.8, rotation=30, corner=0.2,
            shape="roundrect", layers=SMD),
        Pad(ref="", number="3", x=0, y=-3, width=1.6, height=0.8, rotation=90, corner=0.4,
            shape="oval", layers=SMD),
        Pad(ref="", number="4", x=2, y=-3, width=1, height=1, corner=0.5, shape="circle",
            layers=["B.Cu", "B.Mask", "B.Paste"]),
        Pad(ref="", number="A5", x=4, y=-3, width=1.6, height=1.6, shape="custom", layers=SMD,
            polygons=[[(-0.8, -0.8), (0.8, -0.8), (0.8, 0), (0, 0), (0, 0.8), (-0.8, 0.8)]]),
        Pad(ref="", number="6", x=-4, y=2, width=1.7, height=1.7, corner=0.85, shape="circle",
            layers=["*.Cu", "*.Mask"], drill=1),
        Pad(ref="", number="7", x=-1, y=2, width=3, height=1.6, corner=0.8, shape="oval",
            rotation=20, layers=["*.Cu", "*.Mask"], drill=2, drill_height=0.8),
        Pad(ref="", number="8", x=2, y=2, width=2, height=1.6, layers=["*.Cu", "*.Mask"], drill=0.8,
            drill_offset=(-0.4, 0)),
        Pad(ref="", number="", x=5, y=2, width=1.2, height=1.2, corner=0.6, shape="circle",
            layers=["*.Mask"], drill=1.2, plated=False),
        Pad(ref="", number="9", x=8, y=0, width=3, height=3, shape="custom", layers=SMD,
            polygons=[*_ring()]),
    ]  # fmt: skip
    yard = [(-6, -5), (10, -5), (10, 4), (-6, 4)]
    shape = PartShape(name="every/kind 1.0", pads=pads, courtyard=yard, source="made up",
                      pin_names={"1": "VCC", "A5": 'odd "name" */ </script>'})  # fmt: skip
    return Component(shape=shape, description="made up */ for tests",
                     marks=[Mark(points=[(-5.5, -4.5), (9.5, -4.5)], width=0.2)])  # fmt: skip


def _ring():
    from freppy.parts import outline as o

    return o.ring((0, 0), 1.2, 0.6)


@pytest.fixture
def part():
    return every_kind()


@pytest.fixture(scope="session")
def library():
    found = [p for p in library_dirs() if (p / "Package_SO.pretty").is_dir()]
    return found[0] if found else pytest.skip("no KiCad footprints on this machine")


@pytest.fixture(scope="session")
def kicad():
    from freppy.export.fill import _python

    try:
        return _python()
    except Exception:  # noqa: BLE001
        pytest.skip("KiCad is not installed")


@pytest.fixture(scope="session")
def kicad_11():
    from freppy.ingest.kicad_cli import major

    try:
        found = major()
    except Exception:  # noqa: BLE001
        found = 0
    if found < 11:
        pytest.skip("needs KiCad 11")
