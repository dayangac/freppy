from __future__ import annotations

import time

import pytest

from freppy.parts import load_part, search_parts


@pytest.mark.parametrize(
    ("query", "want"),
    [
        ("SOT-23", "Package_TO_SOT_SMD:SOT-23"),
        ("0402 resistor", "Resistor_SMD:R_0402_1005Metric"),
        ("LQFP-48 7x7", "Package_QFP:LQFP-48_7x7mm_P0.5mm"),
        ("pin header 1x04 2.54", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"),
        ("attiny412", "legacy:ATtiny412"),
    ],
)
def test_best_match(library, query, want):
    hits = search_parts(query, 5)
    assert hits[0].source == want
    assert load_part(want).pads


def test_later_searches_are_fast(library):
    search_parts("warm up")
    start = time.perf_counter()
    search_parts("usb c receptacle 16 pin", 20)
    assert time.perf_counter() - start < 1


def test_limits():
    assert search_parts("", 5) == []
    assert search_parts("()*[", 5) == []
    assert search_parts("resistor", 0) == []
    assert len(search_parts("header", 3)) == 3


def test_legacy_parts_are_found_without_kicad(monkeypatch):
    monkeypatch.setattr("freppy.parts.library.library_dirs", list)
    assert search_parts("hall")[0].source == "legacy:Hall_SOT23"
