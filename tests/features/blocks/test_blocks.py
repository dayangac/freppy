from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import pytest

from freppy.author import Toolkit
from freppy.author.symbols import symbol_dirs
from freppy.features.blocks import check, library
from freppy.features.blocks.expand import expand, plain, settle, shown
from freppy.features.blocks.formulas import FORMULAS, is_standard, nearest
from freppy.features.blocks.library import BlockError, digest, load_blocks
from freppy.features.blocks.model import Block
from freppy.features.blocks.parts import _follow_library

BLOCKS = load_blocks()
needs_kicad = pytest.mark.skipif(not symbol_dirs(), reason="needs the KiCad libraries")


def changed(name: str, change) -> Block:
    data = BLOCKS[name].model_dump(mode="json")
    change(data)
    return Block.model_validate(data)


def refused(name: str, change, words: str) -> None:
    with pytest.raises(ValueError, match=words):
        changed(name, change)


def test_formulas_agree_with_values_worked_out_by_hand():
    run = {n: f.run for n, f in FORMULAS.items()}
    assert run["divider_top"](5, 0.8, 30e3) == pytest.approx(157.5e3)
    assert run["linear_junction"](5, 3.3, 0.25, 184, 40) == pytest.approx(118.2)
    assert run["buck_ripple"](24, 5, 4.7e-6, 1.1e6) == pytest.approx(0.7656, abs=1e-3)
    assert run["crystal_load"](15e-12, 3e-12) == pytest.approx(10.5e-12)


@pytest.mark.parametrize(
    ("value", "series", "want"),
    [(157.5e3, "E96", 158e3), (5130, "E24", 5100), (9.6e-9, "E12", 10e-9), (99.9, "E96", 100)],
)
def test_nearest_standard_value(value, series, want):
    assert nearest(value, series) == pytest.approx(want)


def test_standard_values():
    assert is_standard(5.1e3, "E24") and is_standard(22e-6, "E12")
    assert not is_standard(5.3e3, "E24", "E12")


@pytest.mark.parametrize("text", ["5.1k", "100n", "4.7u", "27", "1M", "15p"])
def test_a_shown_value_reads_back(text):
    assert shown(plain(text)) == text


@pytest.mark.parametrize("name", BLOCKS)
def test_each_block_works_out_in_all_its_cases(name):
    for case in BLOCKS[name].cases:
        placed = expand(BLOCKS[name], "B1", case.params, {"U1", "R1"})
        refs = [p.ref for p in placed.parts]
        assert len(set(refs)) == len(refs) and not {"U1", "R1"} & set(refs)
        assert not any("$" in p.value for p in placed.parts)


@pytest.mark.parametrize("name", BLOCKS)
def test_each_block_passes_the_checks_on_paper(name):
    block = BLOCKS[name]
    for line in (check.check_cover(block), check.check_values(block), check.check_ratings(block)):
        assert line.result == "passed", line.detail


@needs_kicad
@pytest.mark.parametrize("name", BLOCKS)
def test_each_block_fits_the_kicad_libraries(name):
    line = check.check_pins(BLOCKS[name], Toolkit())
    assert line.result == "passed", line.detail


@pytest.mark.parametrize("shield", ["S1", "SH"])
def test_a_block_calls_its_pins_as_the_installed_library_does(shield):
    placed = expand(BLOCKS["usb-c-5v"], "B1", {}, set())
    pins = [SimpleNamespace(number=n) for n in ("A1", "A12", "B1", "B12", shield)]
    _follow_library(placed, SimpleNamespace(load_symbol=lambda _: SimpleNamespace(pins=pins)))
    ground = placed.ports["GND"].pins
    assert ("J1", shield) in ground
    assert len([p for ref, p in ground if p in ("S1", "SH")]) == 1


def test_out_of_range_is_refused_with_the_reason():
    block = BLOCKS["ldo-3v3-ap2112k"]
    with pytest.raises(BlockError, match="vin_v is 12 V, but it must be 3.4 to 6 V"):
        settle(block, {"vin_v": 12})
    with pytest.raises(BlockError, match="too hot"):
        settle(block, {"vin_v": 5, "load_a": 0.5})
    with pytest.raises(BlockError, match="no parameter 'amps'"):
        settle(block, {"amps": 1})


def test_a_block_with_a_mistake_is_not_read():
    refused("usb-c-5v", lambda d: d["nets"]["CC1"].append("R2.1"), "R2.1 is used 2 times")
    refused("usb-c-5v", lambda d: d["nets"]["CC1"].append("R9.1"), "there is no part R9")
    refused("buck-5v", lambda d: d["calcs"]["ripple"].update(formula="eval"), "no formula 'eval'")
    refused("buck-5v", lambda d: d["amps"].update(SW="$nothing"), "nothing is neither")


def test_the_checks_find_planted_faults():
    def odd(d):
        d["parts"]["R1"]["value"] = "5.3k"

    def weak(d):
        d["parts"]["C1"]["ratings"][0]["most"] = 25

    def unsaid(d):
        d["facts"] = [f for f in d["facts"] if "R4" not in f["about"]]

    assert "5.3k is not a standard" in check.check_values(changed("usb-c-5v", odd)).detail
    assert "C1 takes 25" in check.check_ratings(changed("buck-5v", weak)).detail
    assert "why R4" in check.check_cover(changed("rp2040", unsaid)).detail


@needs_kicad
def test_a_wrong_pin_or_an_open_pin_is_found():
    def swapped(d):
        d["nets"]["GND"].remove("U1.2")
        d["nets"]["GND"].append("U1.9")

    detail = check.check_pins(changed("ldo-3v3-ap2112k", swapped), Toolkit()).detail
    assert "lacks pins 9" in detail
    detail = check.check_pins(
        changed("ldo-3v3-ap2112k", lambda d: d.pop("unused")), Toolkit()
    ).detail
    assert "leaves out pins 4" in detail


@pytest.fixture
def sheets(monkeypatch):
    pages: dict[int, str] = {}

    async def load(url, roots, cache):
        return b"%PDF-"

    async def texts(content, cache):
        return pages

    monkeypatch.setattr(check, "load_pdf", load)
    monkeypatch.setattr(check, "page_texts", texts)
    return pages


def test_a_quote_must_stand_on_its_page(sheets, tmp_path):
    block = BLOCKS["ldo-3v3-ap2112k"]
    for fact in block.facts:
        sheets[fact.page] = f"{sheets.get(fact.page, '')}\n{fact.quote}"
    assert asyncio.run(check.check_quotes(block, tmp_path)).result == "passed"
    sheets[3] = sheets[3].replace("6.0", "16.0")
    line = asyncio.run(check.check_quotes(block, tmp_path))
    assert line.result == "failed" and "page 3" in line.detail


def test_a_number_that_its_quote_lacks_is_found(sheets, tmp_path):
    def bigger(d):
        d["facts"][0]["limit"]["high"] = 7.0

    block = changed("ldo-3v3-ap2112k", bigger)
    for fact in block.facts:
        sheets[fact.page] = f"{sheets.get(fact.page, '')}\n{fact.quote}"
    assert "7 is not in its quote" in asyncio.run(check.check_quotes(block, tmp_path)).detail


def test_the_status_falls_back_to_draft_when_a_block_changes(monkeypatch, tmp_path):
    monkeypatch.setattr(library, "RECORDS", tmp_path)
    monkeypatch.setattr(check, "RECORDS", tmp_path)
    block = BLOCKS["usb-c-5v"]
    line = library.CheckLine(check="pins", result="passed")
    record = library.Record(digest=digest(block), lines=[line], person="read by a person")
    assert library.status_of(block) == "draft"
    (tmp_path / f"{block.id}.json").write_text(record.model_dump_json())
    assert library.status_of(block) == "checked by a person"
    check.save_record(block, library.Record(digest=digest(block), lines=[line]))
    assert library.status_of(block) == "checked by a person"
    other = changed("usb-c-5v", lambda d: d["parts"]["R1"].update(value="5.6k"))
    assert library.status_of(other) == "draft"
    check.save_record(other, library.Record(digest=digest(other), lines=[line]))
    assert library.status_of(other) == "checked by code"
    line.result = "not checked"
    check.save_record(other, library.Record(digest=digest(other), lines=[line]))
    assert library.status_of(other) == "draft"


def test_block_files_hold_no_code_and_no_foreign_drawing():
    for path in library.DATA.glob("*.json"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\b(import|eval|lambda|__)\b", text)
