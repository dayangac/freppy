import pytest

from freppy.author.ampacity import thin_copper, unsure_copper, widths_for
from freppy.author.currents import load_nets, read_amps, settle_currents, stated_amps, unplaced
from freppy.author.plan import Plan, PlanPart
from freppy.author.toolkit import Toolkit
from freppy.machine import get_machine
from freppy.models import (
    Board,
    Cite,
    Design,
    Limit,
    Pad,
    Part,
    PartFacts,
    PartShape,
    Pin,
    Severity,
    Track,
)  # fmt: skip

FAB = get_machine("jlcpcb-2layer")


def part(ref, role="", pins=("1", "2"), types=None):
    pads = [Pad(ref="", number=str(n + 1), x=2 * n, y=0, width=1, height=1, layers=["F.Cu"])
            for n in range(len(pins))]  # fmt: skip
    names = {str(n + 1): p for n, p in enumerate(pins)}
    return PlanPart(
        ref=ref, value="", role=role, source="s", shape=PartShape(name="s", source="s", pads=pads, pin_names=names),
        pin_types={n: (types or {}).get(p, "passive") for n, p in names.items()},
    )  # fmt: skip


def motor(limits=(), currents=None):
    chip = part("U1", "motor driver", ("OUT1", "OUT2", "VM", "IN1", "GND"),
                {"OUT1": "power_out", "OUT2": "power_out", "VM": "power_in", "IN1": "input"})  # fmt: skip
    nets = {
        "AOUT1": [("U1", "1"), ("J2", "1")], "AOUT2": [("U1", "2"), ("J2", "2")],
        "VM": [("U1", "3"), ("J1", "1")], "IN1": [("U1", "4"), ("J3", "1")],
        "GND": [("U1", "5"), ("J1", "2"), ("J3", "2")],
    }  # fmt: skip
    facts = {"U1": PartFacts(mpn="X", source="x.pdf", limits=list(limits))}
    parts = [chip, part("J1", "battery"), part("J2", "motor A"), part("J3", "control")]
    return Plan(title="t", parts=parts, nets=nets, currents=currents or {"VM": 2}, facts=facts)


def limit(parameter, amps, page=5, kind="recommended", quote="", unit="A", pin=None):
    return Limit(parameter=parameter, max=amps, unit=unit, kind=kind, pin=pin,
                 cite=Cite(source="x", page=page, quote=quote or parameter))  # fmt: skip


RATED = limit("Continuous RMS output current per bridge", 1.5)


def test_currents_in_a_text_are_read():
    text = "two 6 V DC motors (up to 1 A each), 500 mA for the rest, 3 amps altogether, 50 x 40 mm"
    assert stated_amps(text) == [1, 0.5, 3]
    assert stated_amps("a 12 V heater with 6 W") == [0.5]
    assert stated_amps("a 100nF cap, pin A1, 2 AA cells") == []


def test_outputs_and_supplies_carry_a_load_and_signals_do_not():
    assert load_nets(motor()) == {"AOUT1": [("U1", "1")], "AOUT2": [("U1", "2")], "VM": []}


def test_a_transistor_that_switches_a_load_counts_and_a_level_shifter_does_not():
    q = part("Q1", "", ("G", "S", "D"))
    parts = [
        q,
        part("J1", "output"),
        part("U1", "controller", ("IO", "X"), {"IO": "bidirectional"}),
    ]
    low = {"LOW": [("Q1", "3"), ("J1", "1")]}
    switch = Plan(title="t", parts=parts, nets={**low, "GND": [("Q1", "2"), ("J1", "2")]})
    assert list(load_nets(switch)) == ["LOW"]
    shifter = Plan(title="t", parts=parts, nets={**low, "SDA": [("Q1", "2"), ("U1", "1")]})
    assert load_nets(shifter) == {}


@pytest.mark.parametrize(
    "role", ["RS485 line driver", "display driver", "microcontroller", "clock buffer"]
)
def test_logic_outputs_on_a_header_are_no_load(role):
    chip = part("U1", role, ("TX", "RX"), {"TX": "output", "RX": "input"})
    nets = {"TX": [("U1", "1"), ("J1", "1")], "RX": [("U1", "2"), ("J1", "2")]}
    assert load_nets(Plan(title="t", parts=[chip, part("J1", "serial header")], nets=nets)) == {}


def test_a_stated_current_of_an_output_is_kept():
    plan = settle_currents(motor([RATED], {"VM": 2, "AOUT1": 1, "AOUT2": 1}), "motors, 1 A each")
    assert plan.currents == {"VM": 2, "AOUT1": 1, "AOUT2": 1} and not plan.assumed


def test_a_supply_keeps_the_sum_that_was_worked_out():
    plan = settle_currents(motor(currents={"VM": 2.2}), "two motors, 1 A each")
    assert plan.currents == {"VM": 2.2}


def test_an_output_current_from_memory_gives_way_to_the_datasheet():
    plan = settle_currents(motor([RATED], {"VM": 2, "AOUT1": 0.7}), "a motor board")
    assert plan.currents == {"VM": 2}
    assert {n: (a.amps, a.page) for n, a in plan.assumed.items()} == {
        "AOUT1": (1.5, 5),
        "AOUT2": (1.5, 5),
    }
    assert widths_for(plan, FAB)["AOUT1"] > 0.3 > FAB.min_track


@pytest.mark.parametrize(
    "bad",
    [
        limit("Peak output current", 2), limit("Output current", 4, kind="absolute"),
        limit("Overcurrent protection trip level", 3.3), limit("Output current", 1.5, page=None),
        limit("Output short-circuit current", 3), limit("Operating supply current", 0.003),
        limit("Motor output current", 2, quote="2-A Peak per H-Bridge"), limit("Output current", 9, pin="3"),
        limit("Output current", 9, unit="V"),
    ],
)  # fmt: skip
def test_no_other_figure_is_taken(bad):
    plan = settle_currents(motor([bad]), "a motor board")
    assert not plan.assumed
    both = settle_currents(motor([bad, RATED]), "a motor board")
    assert both.assumed["AOUT1"].amps == 1.5


def board(plan, width):
    pads, tracks, xs = [], [], {"J1": 2, "J2": 28, "J3": 2, "U1": 15}
    for n, (net, pins) in enumerate(plan.nets.items()):
        y = 2 + 2 * n
        pads += [Pad(ref=r, number=p, net=net, x=xs[r], y=y, width=1.2, height=1.2, layers=["F.Cu"])
                 for r, p in pins]  # fmt: skip
        ends = [xs[r] for r, _ in pins]
        tracks.append(Track(net=net, x1=min(ends), y1=y, x2=max(ends), y2=y, layer="F.Cu",
                            width=width if "OUT" in net else 1.0))  # fmt: skip
    parts = [Part(ref=p.ref, value="", pins=[Pin(number=a.number, net=a.net) for a in pads if a.ref == p.ref])
             for p in plan.parts]  # fmt: skip
    outline = [[(0, 0), (30, 0), (30, 14), (0, 14)]]
    return Design(name="t", format="kicad", source="t", parts=parts,
                  board=Board(outline=outline, pads=pads, tracks=tracks))  # fmt: skip


def said(plan, width):
    return unsure_copper(plan, board(plan, width), FAB, Toolkit())


def test_an_unnamed_current_is_a_warning_with_the_width_and_a_better_one():
    plan = settle_currents(motor(), "a motor board")
    [found] = [x for x in said(plan, 0.2) if "OUT" in x.title]
    assert found.rule == "author.unknown-current" and found.severity == Severity.warning
    assert found.title.startswith(
        "Nobody said how much current AOUT1 and AOUT2 carry; their tracks are 0.20 mm"
    )
    assert "good for 1.0 A" in found.title and "For 2 A they need 0.51 mm" in found.detail


@pytest.mark.parametrize(("width", "words"), [(0.2, "That needs"), (0.5, "are at least")])
def test_an_assumed_current_names_its_page_and_never_fails_the_board(width, words):
    plan = settle_currents(motor([RATED]), "a motor board")
    [found] = [x for x in said(plan, width) if "OUT" in x.title]
    assert found.rule == "author.assumed-current" and found.severity == Severity.warning
    assert "1.5 A assumed" in found.title and "page 5" in found.detail and words in found.detail
    assert not thin_copper(plan, board(plan, width), FAB, Toolkit())


def test_nothing_is_said_when_the_current_is_known_or_the_copper_is_plenty():
    assert said(motor(currents={"VM": 2, "AOUT1": 1, "AOUT2": 1}), 0.2) == []
    assert not [x for x in said(settle_currents(motor(), ""), 2.0) if "OUT" in x.title]


def test_outputs_without_the_stated_current_are_found():
    text = "motors with 1 A each"
    assert unplaced(motor(), text) == ["AOUT1", "AOUT2"]
    assert unplaced(motor(currents={"VM": 2, "AOUT1": 1, "AOUT2": 1}), text) == []
    assert unplaced(motor(), "a motor board") == []


SHEET = {
    1: "- 1.5-A RMS, 2-A Peak per H-Bridge\n- 3-A RMS output current with outputs in parallel",
    2: "Corrected output current to 1.7-A RMS from 700-mA RMS ........ 8",
    5: "Peak output current 2 A\nIOUT RTY package continuous RMS or DC output current per bridge(2) 1.8 A",
    8: "voltage from 2.7 to 10.8 V and can provide an output current up to 1.5-A RMS.\nnext 9 A",
    16: "IOUT(RMS) is the RMS output current being applied to the motor (3)",
}


def test_the_text_of_the_datasheet_gives_the_current_of_the_right_package():
    assert [(a, n) for a, n, _ in [read_amps(SHEET, "DRV8833PWP")]] == [(1.5, 8)]
    assert read_amps(SHEET, "DRV8833RTY")[:2] == (1.8, 5)
    assert read_amps({1: "Output current limit 4 A", 2: "RMS output noise 50 uV"}, "X") is None


def test_a_cited_fact_wins_over_the_text_and_the_text_over_nothing():
    text = settle_currents(motor(), "a motor board", {"U1": SHEET}).assumed["AOUT1"]
    assert (text.amps, text.page) == (1.5, 8) and "1.5-A RMS" in text.quote
    fact = settle_currents(motor([limit("Continuous output current", 1.2)]), "", {"U1": SHEET})
    assert fact.assumed["AOUT1"].amps == 1.2


def test_a_supply_whose_loads_nobody_stated_is_named_but_stays_wide():
    plan = settle_currents(motor(currents={"VM": 2}), "a motor board")
    assert plan.currents == {"VM": 2} and plan.unsaid == ["VM"]
    assert any("VM" in x.title for x in said(plan, 0.2))
    assert settle_currents(motor(currents={"VM": 2, "AOUT1": 1, "AOUT2": 1}), "1 A each").unsaid == []
