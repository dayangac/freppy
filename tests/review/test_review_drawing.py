from __future__ import annotations

import pytest
from pypdf.generic import DictionaryObject, NameObject
from review_helpers import (
    design,
    facts_reply,
    make_pdf,
    part,
    pin_row,
    pins_reply,
    quad_drawing,
    say,
)

from freppy.review import FakeWorker, facts_notes, gather_facts
from freppy.review import drawing as d
from freppy.review.facts import _partly
from freppy.review.fetch import DatasheetError, page_glyphs

NAMES = [f"PB{i} (ADC{i}/OC{i}A)" for i in range(30)] + ["GND", "VCC"]
QFP32 = "Package_QFP:TQFP-32_7x7mm_P0.8mm"


async def read(*drawn: str, pins: int = 32, fitted: str = "QFP") -> dict[int, str]:
    glyphs = await page_glyphs(make_pdf(["\n".join(drawn)]), [1])
    return d.read(glyphs, pins, {fitted})[1]


async def test_names_are_read_by_position_on_all_four_sides():
    assert await read(quad_drawing(NAMES)) == dict(enumerate(NAMES, 1))


async def test_file_order_does_not_matter():
    lines = quad_drawing(NAMES).splitlines()
    assert await read(*reversed(lines)) == dict(enumerate(NAMES, 1))


async def test_two_drawings_that_agree_are_one_pinout():
    other = quad_drawing(NAMES, x=330, y=250, title="32 MLF Top View")
    top = quad_drawing(NAMES, x=150, y=700)
    assert await read(top, other) == dict(enumerate(NAMES, 1))


async def test_the_drawing_of_the_fitted_package_is_used():
    turned = NAMES[8:] + NAMES[:8]
    top = quad_drawing(NAMES, x=150, y=700)
    other = quad_drawing(turned, x=330, y=250, title="32 MLF Top View")
    assert await read(top, other) == dict(enumerate(NAMES, 1))
    assert await read(top, other, fitted="LEADLESS") == dict(enumerate(turned, 1))


async def test_two_pinouts_for_one_package_are_refused():
    turned = NAMES[8:] + NAMES[:8]
    with pytest.raises(ValueError, match="different pinouts"):
        await read(quad_drawing(NAMES, x=150, y=700), quad_drawing(turned, x=330, y=250))


@pytest.mark.parametrize("gone", [5, 20])
async def test_a_second_unreadable_drawing_is_refused(gone):
    broken = quad_drawing(NAMES, x=330, y=250).splitlines()
    broken = [x for x in broken if f"({gone}) Tj" not in x]
    with pytest.raises(ValueError, match="could not be read"):
        await read(quad_drawing(NAMES, x=150, y=700), *broken)


@pytest.mark.parametrize("title", ["", "32 MLF Top View"])
async def test_a_drawing_of_another_or_no_package_is_refused(title):
    with pytest.raises(ValueError, match="no readable drawing"):
        await read(quad_drawing(NAMES, title=title))


async def test_every_number_must_be_there():
    lines = [x for x in quad_drawing(NAMES).splitlines() if "(5) Tj" not in x]
    with pytest.raises(ValueError, match="no readable drawing"):
        await read(*lines)


async def test_clockwise_numbers_are_refused():
    glyphs = await page_glyphs(make_pdf([quad_drawing(NAMES)]), [1])
    mirrored = [[t, 600 - x1, y0, 600 - x0, y1, s] for t, x0, y0, x1, y1, s in glyphs[1]]
    with pytest.raises(ValueError):
        d.read({1: mirrored}, 32, {"QFP"})


async def test_a_pin_with_two_labels_on_its_line_is_left_out():
    found = await read(quad_drawing(NAMES), say(75, 472, "AIN"))
    assert found == {n: t for n, t in enumerate(NAMES, 1) if n != 2}


async def test_overlapping_labels_are_not_guessed():
    found = await read(quad_drawing(NAMES), say(150, 472, "XTAL1"))
    assert not d.split_name(found.get(2, ""))
    assert found[1] == NAMES[0] and found[3] == NAMES[2]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(PCINT19/OC2B/INT1) PD3", ("PD3", "PCINT19/OC2B/INT1")),
        ("PC1 (ADC1/PCINT9)", ("PC1", "ADC1/PCINT9")),
        ("VCC", ("VCC", "")),
        ("XTAL2 XTAL1", None),
        ("PB5 (PCINT5/OC1A/OC4B/ADC", None),
        ("PB1 (A) (B)", None),
        ("(ADC1)", None),
        ("PB\ufffd1", None),
    ],
)
def test_split_name(text, expected):
    assert d.split_name(text) == expected


@pytest.mark.parametrize(
    ("kept", "partly"), [(40, False), (36, False), (35, True), (30, True), (29, None)]
)
def test_failed_row_limits(kept, partly):
    if partly is None:
        with pytest.raises(ValueError, match="only 29 of 40"):
            _partly(kept, 40)
    else:
        assert _partly(kept, 40) is partly


def _board(tmp_path, pdf: bytes, footprint: str, pins: dict):
    (tmp_path / "x.pdf").write_bytes(pdf)
    chip = part("U1", "XR900", pins, mpn="XR900", datasheet="x.pdf", footprint=footprint)
    return design([chip], source=str(tmp_path / "board.kicad_sch"))


async def test_drawing_replaces_a_missing_table_without_a_second_call(tmp_path):
    cut = [n if i != 6 else "PB6 (ADC6" for i, n in enumerate(NAMES)]
    cover = ["XR900 controller", "Pin Configurations"]
    pins = {str(n): (f"P{n}", None) for n in range(1, 33)}
    board = _board(tmp_path, make_pdf([cover, quad_drawing(cut)]), QFP32, pins)
    unsure = pins_reply(certain=False, package=None, rows=[], why="Only a drawing.")
    worker = FakeWorker({"pins:": unsure, "facts:": facts_reply(limits=[])})
    facts = await gather_facts(board, worker, tmp_path / "cache")
    found = {p.number: p for p in facts["U1"].pins}
    assert len(found) == 31 and "7" not in found and not facts["U1"].partly_verified
    assert (found["1"].name, found["1"].function) == ("PB0", "ADC0/OC0A")
    assert not found["1"].alternates
    assert (found["1"].cite.page, found["1"].cite.quote) == (2, NAMES[0])
    assert facts["U1"].package == "TQFP-32"
    assert any("pin 7 not checked" in n for n in facts_notes(board, facts, tmp_path / "cache"))


async def test_partly_verified_table_is_marked_and_lists_what_failed(tmp_path):
    lines = ["XR900 converter, SOIC-8", *(f"{n} SIG{n} Signal {n}" for n in range(1, 9))]
    rows = [pin_row(str(n), f"SIG{n}", f"{n} SIG{n} Signal {n}") for n in range(1, 8)]
    rows.append(pin_row("8", "OTHER", "8 OTHER Something else"))
    pins = {str(n): (f"SIG{n}", None) for n in range(1, 9)}
    board = _board(tmp_path, make_pdf([lines]), "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", pins)
    reply = pins_reply(package="SOIC-8", rows=rows)
    worker = FakeWorker({"pins:": reply, "facts:": facts_reply(limits=[])})
    facts = await gather_facts(board, worker, tmp_path / "cache")
    assert facts["U1"].partly_verified and len(facts["U1"].pins) == 7
    assert any("pin 8 not checked" in n for n in facts_notes(board, facts, tmp_path / "cache"))
    assert any("only partly verified" in n for n in facts_notes(board, facts, tmp_path / "cache"))
    again = await gather_facts(board, FakeWorker({}), tmp_path / "cache")
    assert again["U1"].partly_verified


async def test_a_page_that_fails_is_an_error():
    with pytest.raises(DatasheetError):
        await page_glyphs(make_pdf(["BT /F9 7 Tf (1) Tj ET"]), [1])


def test_pypdf_still_has_the_private_font_class():
    advice = "pypdf changed its private Font class: pinout drawings can no longer be read. "
    advice += "Adapt src/freppy/review/glyphs.py or pin the older pypdf."
    try:
        from pypdf.generic._font import Font
    except ImportError:
        pytest.fail(advice)
    font = DictionaryObject()
    for key, value in {"Type": "Font", "Subtype": "Type1", "BaseFont": "Helvetica"}.items():
        font[NameObject(f"/{key}")] = NameObject(f"/{value}")
    try:
        read = Font.from_font_resource(font)
        codes = list(read.decode(b"A1"))
        text = "".join("".join(read.get_unicode_characters(c)) for c in codes)
        width = read.get_advance(codes[0], font_size=10, horizontal_scaling=1.0)
    except (AttributeError, TypeError) as e:
        pytest.fail(f"{advice} ({e})")
    assert (text, width) == ("A1", pytest.approx(6670)), advice
