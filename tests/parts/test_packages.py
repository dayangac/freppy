from __future__ import annotations

import pytest

from freppy.parts import PartError, load_part
from freppy.parts.packages import ball_position, generate, header_rows, parse_package

SOIC = {"pitch": 1.27, "pad_length": 1.95, "pad_width": 0.6, "pad_span": 4.95,
        "body_length": 4.9, "body_width": 3.9}  # fmt: skip
QFN = {"pitch": 0.5, "pad_length": 0.875, "pad_width": 0.25, "pad_span": 4.875, "body_length": 5,
       "body_width": 5, "thermal_width": 3.45, "thermal_length": 3.45}  # fmt: skip


def make(package, dims, count=None, balls=()):
    parsed = parse_package(package)
    return generate(parsed, dims, count or parsed.pins, list(balls))


@pytest.mark.parametrize(
    ("package", "source", "body"),
    [
        ("SOT-23", "Package_TO_SOT_SMD:SOT-23", (2.9, 1.3)),
        ("SOT-23-5", "Package_TO_SOT_SMD:SOT-23-5", (2.9, 1.6)),
        ("SOT-363", "Package_TO_SOT_SMD:SOT-363_SC-70-6", (2, 1.25)),
        ("SOT-223", "Package_TO_SOT_SMD:SOT-223", (6.5, 3.5)),
        ("SOIC-8", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", (4.9, 3.9)),
        ("HTSSOP-16-1EP", "Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3x3mm", (5, 4.4)),
        ("LQFP-48", "Package_QFP:LQFP-48_7x7mm_P0.5mm", (7, 7)),
        ("QFN-32-1EP", "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm", (5, 5)),
        ("DFN-8-1EP", "Package_DFN_QFN:DFN-8-1EP_3x3mm_P0.65mm_EP1.7x2.05mm", (3, 3)),
        ("0402", "Resistor_SMD:R_0402_1005Metric", (1, 0.5)),
        ("PinHeader 2x05", "Connector_PinHeader_2.54mm:PinHeader_2x05_P2.54mm_Vertical", None),
        ("BGA-256", "Package_BGA:BGA-256_14.0x14.0mm_Layout16x16_P0.8mm_Ball0.45mm_Pad0.32mm_NSMD",
         (14, 14)),
    ],
)  # fmt: skip
def test_generators_reproduce_library_footprints(library, package, source, body):
    parsed = parse_package(package)
    want = {
        p.number: p for p in load_part(source).pads
        if p.number and any(n.endswith(".Cu") for n in p.layers)
    }
    n = parsed.pins
    if parsed.family == "bga":
        one = want["A1"]
        dims = {"pitch": want["A2"].x - one.x, "pad_diameter": one.width}
    elif parsed.family == "header":
        one = want["1"]
        dims = {"pitch": want["2"].x - one.x, "pad_diameter": one.width, "drill": one.drill}
        assert header_rows(parsed) == 2
    else:
        one = want["1"]
        opposite = n // 2 + 1 if parsed.family in ("qfn", "qfp") else n
        dims = {"pad_length": one.width, "pad_width": one.height,
                "pad_span": want[str(opposite)].x - one.x}  # fmt: skip
        if parsed.family != "chip":
            dims["pitch"] = want["2"].y - one.y
        if parsed.family == "sot223":
            dims |= {"tab_length": want["4"].width, "tab_width": want["4"].height}
        elif pad := want.get(str(n + 1)):
            dims |= {"thermal_width": pad.width, "thermal_length": pad.height}
    if body:
        dims |= {"body_length": body[0], "body_width": body[1]}
    made = generate(parsed, dims, n, list(want))
    assert {p.number for p in made} == set(want)
    for p in made:
        w = want[p.number]
        assert (p.x, p.y, p.width, p.height) == pytest.approx((w.x, w.y, w.width, w.height), abs=0.002)


def test_spans_may_be_given_three_ways():
    base = {k: v for k, v in SOIC.items() if k != "pad_span"}
    want = make("SOIC-8", SOIC)
    assert make("SOIC-8", base | {"pad_span_outer": 6.9}) == want
    assert make("SOIC-8", base | {"pad_span_inner": 3.0}) == want
    with pytest.raises(PartError, match="disagree"):
        make("SOIC-8", SOIC | {"pad_span_outer": 5.4})
    with pytest.raises(PartError, match="missing dimensions: pad_span"):
        make("SOIC-8", base)


@pytest.mark.parametrize(
    ("package", "dims", "reason"),
    [
        ("SOIC-8", {k: v for k, v in SOIC.items() if k != "pitch"}, "missing dimensions: pitch"),
        ("SOIC-8", SOIC | {"pitch": 0.05}, "outside"),
        ("SOIC-8", SOIC | {"pad_width": 1.25}, "apart"),
        ("SOIC-16", SOIC, "longer than"),
        ("SOIC-8", SOIC | {"pad_span": 2.3}, "does not match"),
        ("SOIC-8", SOIC | {"pad_span": 25.0}, "does not match"),
        ("SOIC-7", SOIC, "even pin count"),
        ("QFN-30", QFN, "multiple of 4"),
        ("QFN-32", QFN | {"thermal_width": 4.5}, "apart"),
        ("QFN-32", QFN | {"body_length": 6}, "not square"),
        ("QFN-32-1EP", {k: v for k, v in QFN.items() if "thermal" not in k}, "thermal_length"),
        ("SOT-23", {"pitch": 0.95, "pad_length": 1.3, "pad_width": 0.6, "pad_span": 2.0,
                    "body_length": 2.9, "body_width": 1.3}, "half pitch"),
        ("Header 1x04", {"pitch": 2.54, "pad_diameter": 1.0, "drill": 1.0}, "no copper"),
    ],
)  # fmt: skip
def test_inconsistent_dimensions_are_refused(package, dims, reason):
    with pytest.raises(PartError, match=reason):
        make(package, dims)


@pytest.mark.parametrize("name", ["TO-220", "", "SOT-23-4", "weird", "SOICX8"])
def test_unsupported_packages(name):
    with pytest.raises(PartError):
        parse_package(name)


def test_ball_names():
    assert ball_position("A1") == (0, 0)
    assert ball_position("J3") == (8, 2)
    assert ball_position("AA10") == (20, 9)
    assert ball_position("I1") is None and ball_position("7") is None


def test_bga_leaves_out_missing_balls():
    dims = {"pitch": 0.8, "pad_diameter": 0.4, "body_length": 3, "body_width": 3}
    pads = make("BGA-8", dims, balls=["A1", "A2", "A3", "B1", "B3", "C1", "C2", "C3"])
    at = {p.number: (p.x, p.y) for p in pads}
    assert at["A1"] == (-0.8, -0.8) and at["C3"] == (0.8, 0.8) and "B2" not in at
