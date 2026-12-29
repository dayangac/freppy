from __future__ import annotations

import asyncio
import hashlib

import pytest
from review_helpers import LDO_PAGES, design, facts_reply, make_pdf, part, pin_row, pins_reply

from freppy.models import Finding, Location
from freppy.review import FakeWorker, facts_findings, facts_notes, fetch, gather_facts
from freppy.review.fetch import keep_pdf
from freppy.review.sources import most_useful_first

SOT = "Package_TO_SOT_SMD:SOT-23-5"


def scripted(pins=None, cost=0.0):
    more = {"requirements": []}
    pins = pins or pins_reply()
    replies = {"pins:": pins, "facts:": facts_reply(limits=[]), "more:": more}
    return FakeWorker(replies, cost_usd=cost)


def chip(ref, names, value="XR3301", **more):
    pins = {str(i): (n, f"N{i}") for i, n in enumerate(names, 1)}
    return part(ref, value, pins, datasheet="ldo.pdf", footprint=SOT, **more)


def claim(ref):
    return Finding(
        id="c", rule="x", severity="error", title="t", detail="", locations=[Location(ref=ref)]
    )


def board(tmp_path, *parts):
    (tmp_path / "ldo.pdf").write_bytes(make_pdf(LDO_PAGES))
    return design(list(parts), str(tmp_path / "b.kicad_sch"))


def test_a_deep_run_reads_regulators_and_bus_parts_first():
    parts = [
        chip("U1", ["VDD", "GND", "TXD", "RXD", "X"]),
        chip("U2", ["VIN", "GND", "EN", "FB"]),
        chip("U3", ["A", "B", "C", "D", "E"]),
        chip("U4", ["A", "B", "C", "D", "E", "F"]),
    ]
    assert [p.ref for p in most_useful_first(parts)] == ["U2", "U1", "U3", "U4"]


async def test_parts_nobody_needs_are_not_read_and_are_named(tmp_path):
    other = chip("U3", ["A", "B", "C", "D", "E"], value="XR9999")
    # A regulator on a bus is not read either if nothing asks about it.
    buck = chip("U4", ["VIN", "GND", "EN", "FB", "SDA"], value="XR8888")
    design_ = board(tmp_path, chip("U1", ["A"] * 5), other, buck)
    worker = scripted()
    facts = await gather_facts(design_, worker, tmp_path / "c", claims=[claim("U1")])
    assert set(facts) == {"U1"}
    assert {c.label.split(":")[1] for c in worker.calls} == {"U1"}
    [note] = [n for n in facts_notes(design_, facts, tmp_path / "c") if "XR9999" in n]
    assert "U4 (XR8888)" in note and "not read, because this was not a deep check" in note
    assert set(await gather_facts(design_, scripted(), tmp_path / "c")) == {"U1", "U3", "U4"}


async def test_nothing_is_read_for_an_empty_list_but_cached_facts_are_used(tmp_path):
    first, second = chip("U1", ["A"] * 5), chip("U2", ["A"] * 5, value="XR3301B")
    both, cache = board(tmp_path, first, second), tmp_path / "c"
    worker = scripted()
    assert await gather_facts(both, worker, cache, claims=[]) == {}
    assert worker.calls == []
    await gather_facts(both, worker, cache, claims=[claim("U1")])
    assert set(await gather_facts(both, FakeWorker(), cache, claims=[])) == {"U1"}


async def test_nothing_is_downloaded_for_a_part_nobody_asks_about(tmp_path, monkeypatch):
    async def refuse(url, **options):
        raise AssertionError(f"downloaded {url}")

    monkeypatch.setattr(fetch, "get", refuse)
    link = {"datasheet": "https://example.com/XR3301.pdf"}
    public = board(tmp_path, chip("U1", ["A"] * 5).model_copy(update=link))
    assert await gather_facts(public, FakeWorker(), tmp_path / "c", claims=[]) == {}
    assert "not a deep check" in facts_notes(public, {}, tmp_path / "c")[0]


async def test_the_budget_stops_new_parts_but_not_cached_ones(tmp_path):
    first, second = chip("U1", ["A"] * 5), chip("U2", ["A"] * 5, value="XR3301B")
    both = board(tmp_path, first, second)
    claims = [claim("U1"), claim("U2")]
    options = {"claims": claims, "budget_usd": 0.2}
    facts = await gather_facts(both, scripted(cost=0.03), tmp_path / "c", **options)
    assert set(facts) == {"U1"}
    notes = facts_notes(both, facts, tmp_path / "c")
    assert any("budget" in n and "Raise the budget" in n for n in notes)
    again = await gather_facts(both, FakeWorker(), tmp_path / "c", claims=claims, budget_usd=0)
    assert set(again) == {"U1"}


async def test_money_goes_to_the_most_useful_part_even_if_it_starts_late(tmp_path, monkeypatch):
    from freppy.review import facts as module

    real = module.find_sheet

    async def slow(part, *rest):
        await asyncio.sleep(0.2 if part.ref == "U1" else 0)
        return await real(part, *rest)

    monkeypatch.setattr(module, "find_sheet", slow)
    both = board(tmp_path, chip("U1", ["A"] * 5), chip("U2", ["A"] * 5, value="XR3301B"))
    claims = [claim("U1"), claim("U2")]
    facts = await gather_facts(both, scripted(), tmp_path / "c", claims=claims, budget_usd=0.2)
    assert set(facts) == {"U1"}


async def test_only_public_downloads_go_to_the_shared_folder(tmp_path):
    url = "https://example.com/XR3301.pdf"
    cache, shared = tmp_path / "cache", tmp_path / "shared"
    keep_pdf(url, make_pdf(LDO_PAGES), shared)
    assert (shared / "pdf" / f"{hashlib.sha256(url.encode()).hexdigest()}.pdf").is_file()
    public = chip("U1", ["A"] * 5).model_copy(update={"datasheet": url})
    await gather_facts(board(tmp_path, public), scripted(), cache, shared=shared)
    assert list((shared / "facts").iterdir()) and list((shared / "text").iterdir())
    assert {p.name for p in cache.iterdir()} == {"notes"}
    before = sorted(shared.rglob("*"))
    local = chip("U2", ["A"] * 5)
    await gather_facts(board(tmp_path, local), scripted(), cache, shared=shared)
    assert sorted(shared.rglob("*")) == before
    assert {p.name for p in cache.iterdir()} == {"notes", "facts", "text"}


CONFLICT = {"suffix": "RHB", "ordered": "VQFN-32", "page": 1, "quote": "XR900RHB VQFN (32) 5 mm"}


async def conflicts(tmp_path, footprint="Package_QFP:TQFP-32_5x5mm", **change):
    (tmp_path / "x.pdf").write_bytes(make_pdf([["XR900 converter", CONFLICT["quote"]]]))
    u5 = part("U5", "XR900RHB", {"1": ("A", None), "2": ("B", None)}, datasheet="x.pdf")
    u5.footprint = footprint
    d = design([u5], str(tmp_path / "b.x"))
    reply = pins_reply(certain=False, package=None, rows=[], conflict=CONFLICT | change)
    await gather_facts(d, scripted(reply), tmp_path / "c")
    return facts_findings(d, tmp_path / "c")


async def test_a_package_the_part_number_contradicts_is_a_finding(tmp_path):
    [found] = await conflicts(tmp_path)
    assert (found.rule, found.origin, found.severity) == ("review.footprint", "review", "error")
    assert "VQFN-32" in found.title and "TQFP-32" in found.title
    assert (found.evidence[1].page, found.evidence[1].source) == (1, "x.pdf")


async def test_a_cached_package_conflict_is_found_again_without_a_claim(tmp_path):
    [found] = await conflicts(tmp_path)
    u5 = part("U5", "XR900RHB", {"1": ("A", None), "2": ("B", None)}, datasheet="x.pdf")
    u5.footprint = "Package_QFP:TQFP-32_5x5mm"
    d = design([u5], str(tmp_path / "b.x"))
    await gather_facts(d, FakeWorker(), tmp_path / "c", claims=[])
    assert [f.id for f in facts_findings(d, tmp_path / "c")] == [found.id]


@pytest.mark.parametrize(
    "change",
    [
        {"footprint": "Package_DFN_QFN:QFN-32-1EP_5x5mm"},
        {"suffix": "PBS"},
        {"quote": "XR900RHB LQFP"},
        {"ordered": "unknown"},
    ],
)
async def test_an_unsupported_package_conflict_is_no_finding(tmp_path, change):
    assert await conflicts(tmp_path, **change) == []


async def test_two_columns_keep_the_pins_on_which_they_agree(tmp_path):
    lines = ["XR3301 in SOT-23-5, variants A and N", "1 1 VIN S", "2 2 GND S", "3 4 EN I"]
    lines += ["4 3 NC -", "5 5 VOUT S"]
    (tmp_path / "ldo.pdf").write_bytes(make_pdf([lines]))
    d = design([chip("U1", ["A"] * 5)], str(tmp_path / "b.x"))
    rows = [pin_row(x[0], x.split()[2], x) for x in (lines[1], lines[2], lines[5])]
    # The second column says 4, so this row is not agreed whatever the reply says.
    rows.append(pin_row("3", "EN", lines[3]))
    reply = pins_reply(package="SOT-23-5 A and N", rows=rows, unsettled=["4"])
    facts = await gather_facts(d, scripted(reply), tmp_path / "c")
    assert [p.number for p in facts["U1"].pins] == ["1", "2", "5"]
    assert any("pin 3, 4 not checked" in n for n in facts_notes(d, facts, tmp_path / "c"))
