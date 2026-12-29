from __future__ import annotations

import copy
import math

import author_fakes as f
import pytest

from freppy.author import build
from freppy.author.edge import size_of, with_edge
from freppy.author.errors import finding
from freppy.author.explore import Variant
from freppy.author.heat import heat, heat_findings, missing_loads
from freppy.author.labels import label
from freppy.author.mouth import Mouth, find_mouth, read_mouth
from freppy.author.plan import Plan, PlanPart, check_mouths, netlist_design, with_demands
from freppy.author.pour import pour
from freppy.author.raster import area_of, cut_out
from freppy.author.schemas import Demand, Dimension, Idea, LayoutReply, PartNeed, Rule
from freppy.author.sizes import forgotten, is_upper_limit, mismatch
from freppy.author.symbols import symbol_dirs
from freppy.author.tabs import stated_area, tab_findings, tab_pin
from freppy.author.toolkit import program_data
from freppy.export import ExportError
from freppy.frep import BoardProgram
from freppy.interfaces import WorkerError
from freppy.models import (
    Board,
    Cite,
    Limit,
    Outline,
    Pad,
    PartFacts,
    PartShape,
    PinFact,
    Placement,
    Severity,
    Track,
    Zone,
)  # fmt: skip
from freppy.review import FakeWorker

needs_kicad = pytest.mark.skipif(not symbol_dirs(), reason="KiCad libraries are not installed")


async def go(worker, text=f.SPEC_TEXT, *, tools=None, **options):
    events = []
    options.setdefault("jobs", 0)
    found = await build(text, f.MACHINE, worker, on_event=events.append,
                        toolkit=tools or f.toolkit(), **options)  # fmt: skip
    return found, events


def prompts_for(worker, step):
    return [c.prompt for c in worker.calls if c.label == f"author.{step}"]


def retries(events):
    return [e["errors"] for e in events if e["type"] == "retry"]


# Datasheet facts

CITE = Cite(source="x.pdf", page=4, quote="Input common-mode voltage 0 to 3.5 V")
FACTS = PartFacts(
    mpn="MCU", source="x.pdf",
    limits=[Limit(parameter="Input common-mode voltage", pin="2", max=3.5, unit="V",
                  kind="recommended", cite=CITE)],
    requirements=[PinFact(number="1", name="VCC", requirement="Needs 100 nF close to the pin")],
)  # fmt: skip


async def test_facts_reach_the_writer_the_reviewer_and_the_checks(tmp_path):
    seen, checked = [], []

    async def gather(design, worker, cache):
        seen.append([p.ref for p in design.parts])
        await worker.run("pages", {}, label="facts:U1")
        return {"U1": FACTS}

    def check(design, facts):
        checked.append(facts)
        return []

    worker = FakeWorker(f.placed_replies() | {"facts:U1": {}}, cost_usd=0.01)
    tools = f.toolkit(gather_facts=gather, circuit_check=check)
    found, events = await go(worker, tools=tools, cache=tmp_path)
    assert found[0].legal and len(seen) == 1
    for step in ("netlist", "refute"):
        prompt = prompts_for(worker, step)[0]
        assert "U1.2 (PA6): Input common-mode voltage: max 3.5 V (recommended)" in prompt
        assert "Needs 100 nF close to the pin" in prompt
    # The first check judges the netlist, the others each finished board.
    assert len(checked) > 1 and all(c == {"U1": FACTS} for c in checked)
    labels = [c.label for c in worker.calls]
    assert labels.index("facts:U1") < labels.index("author.netlist")
    assert events[-1]["usage"]["cost_usd"] == pytest.approx(0.06)
    assert next(e for e in events if e["type"] == "facts")["parts"][0]["limits"] == 1


async def test_facts_are_read_again_only_for_changed_parts(tmp_path):
    seen = []

    async def gather(design, worker, cache):
        seen.append(sorted(p.ref for p in design.parts))
        return {}

    asks = f.netlist(add_parts=[f.need("R2", "Lib:R")])
    nets = {**f.NETS, "SDA": ["U1.SDA", "R2.1"], "VCC": [*f.NETS["VCC"], "R2.2"]}
    worker = FakeWorker(f.replies(
        parts=[f.picks(["U1", "C1", "R1", "D1", "J1"]), f.picks(["R2"])],
        netlist=[asks, f.netlist(nets, no_connect=[])],
    ))  # fmt: skip
    found, _ = await go(worker, tools=f.toolkit(gather_facts=gather), cache=tmp_path)
    assert found[0].legal
    assert [len(refs) for refs in seen] == [5, 6]


async def test_missing_facts_are_reported_as_gaps(tmp_path):
    tools = f.toolkit(facts_notes=lambda *_: ["U1 (MCU): no datasheet facts"])
    found, _ = await go(FakeWorker(f.replies()), tools=tools, cache=tmp_path)
    gap = next(x for x in found[0].findings if x.rule == "author.no-facts")
    assert found[0].legal and gap.is_gap and "U1 (MCU)" in gap.detail


async def test_the_budget_also_covers_datasheet_calls(tmp_path):
    async def gather(design, worker, cache):
        for _ in range(50):
            await worker.run("pages", {}, label="facts:U1")

    worker = FakeWorker(f.replies() | {"facts:U1": {}})
    found, _ = await go(worker, tools=f.toolkit(gather_facts=gather), max_calls=6, cache=tmp_path)
    assert found[0].findings[0].rule == "author.budget" and len(worker.calls) == 6


def pin_range(pin="U1.PA6", low=0, high=5, **more):
    return {"pin": pin, "low": low, "high": high, "when": "The trimmer is at its end.",
            "allowed_low": 0, "allowed_high": 3.5, "kind": "operating",
            "fact": "Input common-mode voltage 0 to V+ - 1.5 V"} | more  # fmt: skip


async def facts_for_u1(design, worker, cache):
    return {"U1": FACTS}


async def test_a_pin_outside_its_datasheet_range_goes_back_and_then_stays_as_a_warning(tmp_path):
    worker = FakeWorker(f.replies(refute={"objections": [], "ranges": [pin_range()]}))
    tools = f.toolkit(gather_facts=facts_for_u1)
    found, _ = await go(worker, tools=tools, cache=tmp_path)
    assert "0 to 5 V on it; allowed is 0 to 3.5 V" in prompts_for(worker, "netlist")[1]
    said = next(x for x in found[0].findings if x.rule == "author.pin-range")
    assert found[0].legal and said.severity == "warning" and said.locations[0].pin == "2"
    assert said.evidence[0].source == "x.pdf"

    worker = FakeWorker(
        f.replies(refute={"objections": [], "ranges": [pin_range(kind="absolute")]})
    )
    found, _ = await go(worker, tools=tools, cache=tmp_path)
    assert not found[0].legal


async def test_ranges_inside_the_limits_or_without_facts_are_silent(tmp_path):
    fine = [pin_range(high=3.5), pin_range("U1.VCC", high=5, allowed_high=None)]
    for ranges, gather in ((fine, facts_for_u1), ([pin_range()], f.no_facts)):
        worker = FakeWorker(f.replies(refute={"objections": [], "ranges": ranges}))
        found, _ = await go(worker, tools=f.toolkit(gather_facts=gather), cache=tmp_path)
        assert not any(x.rule == "author.pin-range" for x in found[0].findings)
        assert len(prompts_for(worker, "netlist")) == 1


async def test_a_forgotten_current_gives_one_more_try_and_no_stop(monkeypatch):
    monkeypatch.setattr("freppy.author.circuit.unplaced", lambda plan, text: ["LED"])
    worker = FakeWorker(f.replies())
    found, _ = await go(worker)
    asked = prompts_for(worker, "netlist")
    assert len(asked) == 2 and "no current is given for LED" in asked[1]
    assert found[0].legal and not any(x.rule == "author.forgotten-current" for x in found[0].findings)


# Sizes


@pytest.mark.parametrize(
    ("text", "limit"),
    [
        ("a board no larger than 40x35 mm", True), ("at most 40x35 mm", True),
        ("40x35 mm max", True), ("must fit in 40x35 mm", True), ("40x35 mm or smaller", True),
        ("a 40x35 mm board", False), ("runs up to 5 V. Size 40x35 mm", False),
        ("40x35 mm with a header", False),
    ],
)  # fmt: skip
def test_upper_limits_are_told_from_exact_sizes(text, limit):
    at = text.index("40x35 mm")
    assert is_upper_limit(text, at, at + 8) is limit


LIMITED = "MCU blinky with a power header, no larger than 30x20 mm"


async def test_a_limit_called_exact_is_sent_back_and_the_board_shrinks():
    limited = f.SPEC | {"size_is": "at most"}
    worker = FakeWorker(f.replies(spec=[f.SPEC, limited]))
    found, events = await go(worker, LIMITED, candidates=48)
    assert "gives this size as a limit" in retries(events)[0][0]
    boxes = [size_of(c.design.board.outline[0]) for c in found]
    assert all(w <= 30 and h <= 20 for w, h in boxes)
    assert found[0].metrics["area_mm2"] < 500


async def test_an_exact_size_stays():
    found, _ = await go(FakeWorker(f.replies()), candidates=16)
    assert {size_of(c.design.board.outline[0]) for c in found} == {(30, 20)}


def two_pads(pitch, drill=None, **more):
    pads = [Pad(ref="", number=n, x=x, y=0, width=1.6, height=1.6, drill=drill,
                layers=["*.Cu" if drill else "F.Cu"]) for n, x in (("1", 0), ("2", pitch))]  # fmt: skip
    r = more.pop("reach", 1)
    court = [(-r, -r), (pitch + r, -r), (pitch + r, r), (-r, r)]
    shape = PartShape(name=more.pop("name", "part"), source="s", pads=pads, courtyard=court)
    return PlanPart(**({"ref": "R1", "value": "", "source": "s", "shape": shape} | more))


def test_footprint_must_agree_with_stated_sizes():
    lead = [Dimension(kind="pitch", mm=5)]
    assert mismatch(two_pads(5.08), lead) == ""
    assert mismatch(two_pads(3.4), lead) == (
        "its pads are 3.4 mm apart, not 5 mm as stated"
    )
    hole = [Dimension(kind="hole", mm=3.2)]
    assert mismatch(two_pads(8, 3.2), hole) == ""
    assert "its holes are 2.2 mm" in mismatch(two_pads(8, 2.2), hole)
    assert "smaller than the 12 mm" in mismatch(two_pads(5), [Dimension(kind="body", mm=12)])


def test_a_stated_spacing_must_belong_to_a_part():
    need = PartNeed.model_validate(f.need("R1", "LDR"))
    for text in ("an LDR with 5 mm lead spacing", "an LDR, 5mm pitch", "leads at a pitch of 5 mm"):
        assert "Add it as a pitch" in forgotten(text, [need])[0]
        good = need.model_copy(update={"dimensions": [Dimension(kind="pitch", mm=5)]})
        assert not forgotten(text, [good])
    assert not forgotten("a 5 mm LED on a 30 mm board", [need])


async def test_a_wrong_footprint_is_sent_back():
    spec = copy.deepcopy(f.SPEC)
    spec["parts"][2] |= {"dimensions": [{"kind": "pitch", "mm": 0.35}],
                         "footprint_queries": ["Fp:2"]}  # fmt: skip
    worker = FakeWorker(f.replies(spec=spec))
    found, events = await go(worker, f"{f.SPEC_TEXT}, R1 with 0.35 mm pitch")
    assert "its pads are 1.5 mm apart, not 0.35 mm as stated" in retries(events)[0][0]
    assert "pads 1.5 mm apart" in prompts_for(worker, "parts")[0]
    assert found[0].design is None and len(retries(events)) == 6

    # A size that was only assumed is questioned once, then reported.
    worker = FakeWorker(f.replies(spec=spec))
    found, events = await go(worker)
    assert "0.35 mm (assumed)" in prompts_for(worker, "parts")[0]
    assert found[0].legal and len(retries(events)) == 1
    assert any(x.rule == "author.assumed-size" for x in found[0].findings)


# Placement that follows from the function

APART = "Keep U1 away from D1, or it sees its light"


async def test_functional_placement_becomes_rules_and_is_measured():
    programs = []

    def record(program):
        programs.append(program)
        return f.solve(program)

    layout = f.LAYOUT | {
        "demands": [{"number": 1, "rules": [f.rule("apart", "U1", "D1", distance=8)], "unmet": ""}]
    }
    worker = FakeWorker(f.replies(spec=f.SPEC | {"functional": [APART]}, layout=layout))
    found, _ = await go(worker, candidates=12, tools=f.toolkit(solve=record))
    assert {"one", "baseline"} == {c.note for c in found}
    for program in programs:
        rule = next(c for c in program["constraints"] if c["kind"] == "keep_apart")
        assert (rule["a"], rule["b"], rule["distance"]) == ("U1", "D1", 8)
    assert any(x.rule == "author.placement-wish" and APART in x.title for x in found[0].findings)
    assert f"(assumed) {APART}" in prompts_for(worker, "layout")[0]


def test_only_the_description_can_ask_for_two_pins_of_one_chip():
    near = [Rule(kind="near", items=["C1.1", "U1.8"]), Rule(kind="near", items=["C1.2", "U1.4"])]
    asked = [Demand(number=1, rules=near, unmet="")]
    idea = Idea(name="i", rationale="", rules=[Rule(kind="edge", items=["J1"], edge="left")])
    stated = with_demands(idea, asked, stated=1).rules
    assert [r.kind for r in stated] == ["near", "near", "edge"] and stated[1].must
    guessed = with_demands(idea, asked, stated=0).rules
    assert [r.items for r in guessed] == [["C1.1", "U1.8"], ["J1"]] and not guessed[0].must


async def test_an_assumed_placement_does_not_condemn_the_board():
    worker = FakeWorker(
        f.replies(spec=f.SPEC | {"functional": [APART]}, layout=WorkerError("offline"))
    )
    found, _ = await go(worker)
    lost = next(x for x in found[0].findings if x.rule == "author.unmet-demand")
    assert found[0].legal and lost.severity == "warning"


async def test_a_distance_wider_than_the_board_is_sent_back():
    layout = f.LAYOUT | {
        "ideas": [f.idea("wide", f.rule("apart", "U1", "D1", distance=60))]
    }
    _, events = await go(FakeWorker(
        f.placed_replies(layout=[f.PLACED_LAYOUT | {"ideas": layout["ideas"]}, f.PLACED_LAYOUT])
    ))
    assert "60 mm does not fit on a board of 30 x 20 mm" in retries(events)[0][0]


# Connectors


def footprint(*lines):
    return "(footprint x " + " ".join(lines) + ")"


PADS = [f'(pad "{n}" smd rect (at {n} 0) (size 0.6 1) (layers "F.Cu"))' for n in (1, 2, 3)]
BODY = '(fp_rect (start 0 -1) (end 4 6) (layer "F.Fab"))'


def test_the_mouth_is_read_from_the_footprint():
    drawn = '(fp_line (start -2 4.5) (end 6 4.5) (layer "Dwgs.User"))'
    note = '(fp_text user "PCB Edge" (at 2 4) (layer "Dwgs.User"))'
    marked = read_mouth(footprint(*PADS, BODY, drawn, note), "USB")
    assert (marked.side, marked.line) == ("bottom", 4.5)
    body = read_mouth(footprint(*PADS, BODY), "USB")
    assert (body.side, body.line) == ("bottom", 6)
    assert read_mouth(footprint(*PADS, BODY), "PinHeader_1x03_Vertical").side is None
    square = '(fp_rect (start 0 -2) (end 4 2) (layer "F.Fab"))'
    assert read_mouth(footprint(*PADS, square), "Odd") is None


@needs_kicad
def test_mouths_of_common_connectors():
    usb = find_mouth("Connector_USB:USB_C_Receptacle_GCT_USB4125-xx-x_6P_TopMnt_Horizontal")
    assert (usb.side, usb.line) == ("bottom", 3.4) and "drawn" in usb.how
    assert find_mouth("Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12").side == "bottom"
    assert find_mouth("Connector_JST:JST_PH_S2B-PH-K_1x02_P2.00mm_Horizontal").side == "bottom"
    header = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"
    assert find_mouth(header).side is None


@pytest.mark.parametrize("edge", ["left", "right", "top", "bottom"])
@pytest.mark.parametrize("side", ["left", "right", "top", "bottom"])
@pytest.mark.parametrize("back", [False, True])
def test_the_mouth_ends_up_at_the_board_edge(side, edge, back):
    from freppy.frep import BoardProgram, solve

    line = {"left": -3, "right": 8, "top": -3, "bottom": 3}[side]
    part = two_pads(5, ref="J1", reach=4, mouth=Mouth(side=side, line=line, how=""))
    square = Outline(shape="rect", width=30, height=30, corner=0)
    plan = with_edge(Plan(title="t", parts=[part]), square)
    rules = [Rule(kind="edge", items=["J1"], edge=edge)]
    rules += [Rule(kind="bottom", items=["J1"])] if back else []
    data = program_data(plan, Idea(name="i", rationale="", rules=rules),
                        Variant(width=30, height=30), f.MACHINE)  # fmt: skip
    at = solve(BoardProgram.model_validate(data)).part("J1").placement
    assert (at.side == "bottom") is back
    x, y = {"left": (line - 2.5, 0), "right": (line - 2.5, 0)}.get(side, (0, line))
    y = -y if back else y
    a = math.radians(at.rotation)
    x, y = at.x + x * math.cos(a) + y * math.sin(a), at.y + y * math.cos(a) - x * math.sin(a)
    reached = {"left": x, "right": 30 - x, "top": y, "bottom": 30 - y}[edge]
    assert -0.01 <= reached <= 0.11


def test_a_sideways_connector_needs_an_edge():
    loose = LayoutReply.model_validate(f.LAYOUT)
    assert check_mouths(["J1"], loose) == []
    assert "J2 opens sideways" in check_mouths(["J2"], loose)[0]


async def test_an_unknown_direction_is_a_warning():
    found, _ = await go(FakeWorker(f.replies()))
    said = next(x for x in found[0].findings if x.rule == "author.connector-direction")
    assert said.severity == "warning" and "J1" in said.title
    tools = f.toolkit(find_mouth=lambda _: Mouth(side=None, how="name"))
    found, _ = await go(FakeWorker(f.replies()), tools=tools)
    assert not any(x.rule == "author.connector-direction" for x in found[0].findings)


# Heat


def regulator(amps=0.5, name="SOT-223-3_TabPin2", facts=None):
    pads = [Pad(ref="", number=str(n), x=2.0 * n, y=0, width=1, height=1, layers=["F.Cu"])
            for n in (1, 2, 3)]  # fmt: skip
    shape = PartShape(name=name, source="s", pads=pads,
                      pin_names={"1": "GND", "2": "VO", "3": "VI"})  # fmt: skip
    part = PlanPart(ref="U1", value="LDO", source="s", shape=shape,
                    pin_types={"1": "power_in", "2": "power_out", "3": "power_in"})  # fmt: skip
    return Plan(
        title="t", parts=[part], facts=facts or {},
        nets={"GND": [("U1", "1")], "+3V3": [("U1", "2")], "+5V": [("U1", "3")]},
        currents={} if amps is None else {"+3V3": amps},
    )  # fmt: skip


def test_heat_in_a_linear_regulator_is_computed():
    one = heat(regulator())[0]
    assert one.watts == pytest.approx(0.85) and one.junction == pytest.approx(133.5)
    said = heat_findings(regulator())[0]
    assert said.rule == "author.heat" and said.severity == "warning"
    assert "0.85 W" in said.title and "not its datasheet" in said.detail
    assert not [x for x in heat_findings(regulator(0.05)) if x.severity == "warning"]


def test_heat_prefers_the_datasheet_and_admits_what_it_lacks():
    limit = Limit(parameter="Thermal resistance, junction to ambient", typ=46, unit="°C/W",
                  kind="typical")  # fmt: skip
    facts = {"U1": PartFacts(mpn="LDO", source="x", limits=[limit])}
    one = heat(regulator(facts=facts))[0]
    assert (one.per_watt, one.basis) == (46, "its datasheet")
    assert heat_findings(regulator(facts=facts)) == []
    for plan in (regulator(None), regulator(name="ODD-9")):
        said = heat_findings(plan)[0]
        assert said.is_gap and said.rule == "author.heat-unknown" and said.severity == "warning"


def test_the_writer_must_give_what_the_heat_needs():
    assert missing_loads(regulator()) == []
    said = missing_loads(regulator(None))
    assert said == ["currents: give the load current of +3V3, which U1 supplies"]
    plan = regulator()
    plan.nets["VIN"] = plan.nets.pop("+5V")
    assert missing_loads(plan) == ["currents: give the volts of the net that feeds U1"]


def test_a_typical_thermal_figure_is_never_silent():
    said = heat_findings(regulator(0.05))
    assert [x.rule for x in said] == ["author.heat-typical"]
    assert said[0].is_gap and said[0].severity == "info"
    assert "110" in said[0].detail and "not its datasheet" in said[0].detail


async def test_what_the_writer_cannot_change_gives_no_second_round():
    def check(design, facts):
        return [finding("x", "Not checked", severity=Severity.warning, is_gap=True)]

    worker = FakeWorker(f.placed_replies())
    found, _ = await go(worker, tools=f.toolkit(circuit_check=check))
    assert found[0].legal and len(prompts_for(worker, "netlist")) == 1


def test_an_input_net_without_a_voltage_in_its_name():
    plan = regulator(0.15)
    plan.nets["VIN"] = plan.nets.pop("+5V")
    assert "its input voltage is not known" in heat_findings(plan)[0].detail
    plan.volts = {"VIN": 12}
    assert heat(plan)[0].watts == pytest.approx(1.305)


def test_a_part_without_a_named_output_rail_is_not_a_regulator():
    plan = regulator()
    plan.nets["OUT"] = plan.nets.pop("+3V3")
    assert heat(plan) == []


def test_a_switching_converter_is_not_a_linear_regulator():
    plan = regulator()
    plan.parts.append(two_pads(2, ref="L1"))
    plan.nets["+3V3"].append(("L1", "1"))
    assert heat(plan) == []


# Labels and ground areas


def placed_board(plan, places, width=20, height=10):
    from freppy.author.toolkit import place_pads

    owner = plan.net_of()
    design = netlist_design(plan)
    pads = []
    for part in design.parts:
        part.placement = places[part.ref]
        pads += place_pads(plan.part(part.ref), part.placement, owner)
    outline = [[(0, 0), (width, 0), (width, height), (0, height)]]
    design.board = Board(outline=outline, layers=["F.Cu", "B.Cu"], pads=pads)
    return design


def pair():
    parts = [two_pads(2, ref="R1"), two_pads(2, ref="R2")]
    nets = {"GND": [("R1", "1"), ("R2", "1")], "A": [("R1", "2"), ("R2", "2")]}
    return Plan(title="t", parts=parts, nets=nets)


def test_labels_sit_in_free_spots():
    plan = pair()
    design = placed_board(plan, {"R1": Placement(x=4, y=5), "R2": Placement(x=12, y=5)})
    done, hidden, _ = label(plan, design, f.MACHINE)
    assert not hidden
    for part in done.parts:
        spot = part.label
        assert spot.size >= 0.8 and 0 < spot.x < 20 and 0 < spot.y < 10
        for pad in design.board.pads:
            assert abs(pad.x - spot.x) > 1.5 or abs(pad.y - spot.y) > 1.2


def test_labels_sit_nearer_to_their_own_part_than_to_another():
    parts = [two_pads(2, ref=f"R{n}") for n in range(1, 5)]
    plan = Plan(title="t", parts=parts, nets=pair().nets)
    places = {f"R{n}": Placement(x=4 + 6 * ((n - 1) % 2), y=4 + 2.6 * (n > 2)) for n in range(1, 5)}
    done, hidden, _ = label(plan, placed_board(plan, places, 16, 11), f.MACHINE)
    assert not hidden
    middle = {p.ref: (p.placement.x + 1, p.placement.y) for p in done.parts}
    for part in done.parts:
        spot = (part.label.x, part.label.y)
        assert min(middle, key=lambda r: math.dist(middle[r], spot)) == part.ref


def test_a_label_without_room_is_hidden():
    plan = pair()
    places = {"R1": Placement(x=1.1, y=1.1), "R2": Placement(x=5.2, y=1.1)}
    done, hidden, _ = label(plan, placed_board(plan, places, 8.4, 2.2), f.MACHINE)
    assert hidden == ["R1", "R2"] and all(p.label.hidden for p in done.parts)


def test_labels_keep_to_the_makers_smallest_text():
    machine = f.MACHINE.model_copy(update={"min_text": 1.2, "min_text_width": 0.2})
    plan = pair()
    design = placed_board(plan, {"R1": Placement(x=4, y=5), "R2": Placement(x=12, y=5)})
    done, *_ = label(plan, design, machine)
    assert all(p.label.size == 1.2 and p.label.thickness == 0.2 for p in done.parts)


def test_ground_areas_are_joined_by_vias_clear_of_other_copper():
    plan = pair()
    design = placed_board(plan, {"R1": Placement(x=5, y=8), "R2": Placement(x=15, y=8)}, 24, 16)
    done, _ = pour(plan, design, f.MACHINE)
    zone = done.board.zones[0]
    assert zone.net == "GND" and zone.layers == ["F.Cu", "B.Cu"]
    assert min(x for x, _ in zone.polygon) >= 0.2
    assert len(done.board.vias) >= 2 and not design.board.vias
    for via in done.board.vias:
        for pad in design.board.pads:
            assert math.dist((via.x, via.y), (pad.x, pad.y)) > via.size / 2 + 0.8


def test_no_area_on_a_layer_where_a_ground_pad_would_hang_on_one_spoke():
    plan = pair()
    design = placed_board(plan, {"R1": Placement(x=5, y=8), "R2": Placement(x=15, y=8)}, 24, 16)
    # Tracks above and below and its own second pad leave R1.1 only the way to the left.
    design.board.tracks = [
        Track(net="A", x1=4, y1=y, x2=7, y2=y, width=0.2, layer="F.Cu") for y in (6.9, 9.1)
    ]
    assert pour(plan, design, f.MACHINE)[0] is design


# Copper around heat tabs


@pytest.mark.parametrize(
    ("cuts", "sizes"),
    [
        ([], [(4, 100)]),
        ([(4, 4, 6, 6)], [(10, 96)]),
        ([(4, -1, 6, 3)], [(8, 94)]),
        ([(-1, -1, 3, 3)], [(6, 91)]),
        ([(4, -1, 6, 11)], [(4, 40), (4, 40)]),
        ([(-1, -1, 11, 11)], []),
        ([(1, 1, 2, 2), (5, 5, 8, 9)], [(16, 87)]),
        ([(0, 0, 5, 5), (5, 5, 10, 10)], [(4, 25), (4, 25)]),
    ],
)
def test_a_rectangle_is_cut_out_of_the_ground_area(cuts, sizes):
    found = cut_out((0, 0, 10, 10), cuts)
    assert sorted((len(p), area_of(p)) for p in found) == sizes


@pytest.mark.parametrize(
    ("text", "area"),
    [
        ("Solder the tab to 1 square inch of copper", 645.16),
        ("Use at least 100 mm² copper at the tab", 100),
        ("Use a 2.5 cm2 copper area", 250),
        ("PCB mounted on 0.2\" x 0.2\" (5.0 mm x 5.0 mm) copper pad areas", 25.8064),
        ("Heat sink the tab with a 15 x 20 mm copper area", 300),
        ("Place 10 mm from the antenna", None),
        ("Connect the thermal pad to GND", None),
    ],
)
def test_the_copper_area_a_datasheet_asks_for(text, area):
    need = PinFact(number="", name="", requirement=text)
    found = stated_area(PartFacts(mpn="x", source="x", requirements=[need]))
    assert (found and found[0]) == (area and pytest.approx(area))


def tabbed(facts=None, amps=0.5, **more):
    """A regulator whose output tab is 4 x 4 mm, above three small pins."""
    pads = [Pad(ref="", number=n, x=x, y=y, width=w, height=w, layers=["F.Cu"])
            for n, x, y, w in (("1", -2.3, 5, 1), ("2", 0, 5, 1), ("3", 2.3, 5, 1), ("2", 0, 0, 4))]  # fmt: skip
    plan = regulator(amps, facts=facts)
    outline = [(-3, -2.2), (3, -2.2), (3, 5.7), (-3, 5.7)]
    plan.parts[0].shape.pads, plan.parts[0].shape.courtyard = pads, outline
    plan.parts.append(two_pads(2, ref="C1"))
    plan.nets["GND"].append(("C1", "1"))
    plan.nets["+3V3"].append(("C1", "2"))
    return plan.model_copy(update=more)


SPOTS = {"U1": Placement(x=15, y=10), "C1": Placement(x=25, y=15)}


def test_the_tab_gets_an_area_on_its_own_net_and_ground_keeps_clear_of_it():
    plan = tabbed()
    assert tab_pin(plan.parts[0]) == "2" and tab_pin(plan.parts[1]) is None
    done, tabs = pour(plan, placed_board(plan, SPOTS, 30, 20), f.MACHINE)
    tab, *ground = done.board.zones
    assert (tab.net, tab.layers, tab.solid) == ("+3V3", ["F.Cu"], True)
    assert not any(z.solid for z in ground)
    assert 100 <= tabs[0].copper < 200 and tabs[0].matters
    xs, ys = [x for x, _ in tab.polygon], [y for _, y in tab.polygon]
    assert min(xs) <= 13 and max(xs) >= 17 and min(ys) <= 8 and max(ys) >= 12
    assert {(z.net, *z.layers) for z in ground} == {("GND", "F.Cu"), ("GND", "B.Cu")}
    front = next(z for z in ground if z.layers == ["F.Cu"])
    corners = [p for p in front.polygon if min(xs) - 1 < p[0] < max(xs) + 1]
    assert corners
    for x, y in corners:
        assert not (min(xs) - 0.19 < x < max(xs) + 0.19 and min(ys) - 0.19 < y < max(ys) + 0.19)
    said = tab_findings(tabs)[0]
    assert said.severity == "info" and "assumed" in said.detail


def test_a_tab_without_the_copper_its_datasheet_asks_for_is_a_warning():
    need = PinFact(number="2", name="tab", requirement="Use 1000 mm² of copper at the tab")
    plan = tabbed({"U1": PartFacts(mpn="x", source="x", requirements=[need])})
    _, tabs = pour(plan, placed_board(plan, SPOTS, 30, 20), f.MACHINE)
    said = tab_findings(tabs)[0]
    assert said.severity == "warning" and "less than the 1000 mm² asked for" in said.title
    assert not said.is_gap and "Use 1000 mm²" in said.detail


@pytest.mark.parametrize(
    ("kind", "pours", "nets"),
    [
        ("fab", "unstated", {"GND", "+3V3"}), ("fab", "not wanted", set()),
        ("mill", "unstated", {"+3V3"}), ("mill", "wanted", {"GND", "+3V3"}),
    ],
)  # fmt: skip
def test_ground_areas_are_for_fabs_unless_the_description_says_otherwise(kind, pours, nets):
    plan = tabbed(pours=pours)
    changes = {"kind": kind} | ({"max_layers": 1, "plated_holes": False} if kind == "mill" else {})
    machine = f.MACHINE.model_copy(update=changes)
    design = placed_board(plan, SPOTS, 30, 20)
    design.board.tracks = [Track(net="GND", x1=20, y1=17, x2=24, y2=17, width=0.2, layer="F.Cu")]
    done, _ = pour(plan, design, machine)
    assert {z.net for z in done.board.zones} == nets
    assert not done.board.vias or kind == "fab"


def test_a_hot_tab_without_copper_costs_score():
    from freppy.author.score import score, why_worse

    good = {"wire_mm": 10, "vias": 0, "area_mm2": 600, "slack": 1, "tab_copper": 1.0}
    bad = good | {"tab_copper": 0.5}
    plan = tabbed()
    assert score(plan, good) == score(plan, {k: v for k, v in good.items() if k != "tab_copper"})
    assert score(plan, good) - score(plan, bad) == pytest.approx(5)
    assert why_worse(plan, bad, good) == (
        "Less copper on a heat tab: 50% against 100% of what it needs"
    )


# The filled board


async def test_the_best_board_is_filled_and_judged_again(monkeypatch):
    area = Zone(net="GND", layers=["F.Cu"], polygon=[(1, 1), (5, 1), (5, 5)])

    def poured(plan, design, machine):
        board = design.board.model_copy(update={"zones": [area]})
        return design.model_copy(update={"board": board}), []

    monkeypatch.setattr("freppy.author.evaluate.pour", poured)
    calls = []

    def fill(design, machine):
        calls.append(design)
        zones = [z.model_copy(update={"filled": {"F.Cu": [[(0, 0), (1, 0), (0, 1)]]}})
                 for z in design.board.zones]  # fmt: skip
        return design.model_copy(update={"board": design.board.model_copy(update={"zones": zones})})

    def check(design, machine):
        bad = len(calls) == 1 and any(z.filled for z in design.board.zones)
        return [finding("frep_clearance", "Too close")] if bad else []

    tools = f.toolkit(fill=fill, field_check=check)
    found, events = await go(FakeWorker(f.replies()), tools=tools, candidates=8)
    assert len(calls) == 2
    assert found[0].legal and all(z.filled for z in found[0].design.board.zones)
    lost = next(c for c in found if "filled" in c.lost_because)
    assert not lost.legal and "Too close" in lost.lost_because
    assert events[-1]["best"] == found[0].id


async def test_a_ground_area_that_was_asked_for_and_left_out_is_said(monkeypatch):
    monkeypatch.setattr("freppy.author.evaluate.pour", lambda plan, design, machine: (design, []))
    wanted = f.SPEC | {"pours": "wanted"}
    found, _ = await go(FakeWorker(f.replies(spec=wanted)))
    assert any(x.rule == "author.unmet-demand" and "ground area" in x.title for x in found[0].findings)
    found, _ = await go(FakeWorker(f.replies()))
    assert not any(x.rule == "author.unmet-demand" for x in found[0].findings)


async def test_without_kicad_the_unfilled_areas_are_a_gap():
    def fill(design, machine):
        raise ExportError("filling zones needs an installed KiCad")

    tools = f.toolkit(fill=fill)
    found, _ = await go(FakeWorker(f.replies()), tools=tools)
    said = next(x for x in found[0].findings if x.rule == "author.unfilled")
    assert found[0].legal and said.is_gap


# Silkscreen


def test_labels_keep_off_the_silkscreen():
    from freppy.export import Silk

    plan = pair()
    design = placed_board(plan, {"R1": Placement(x=4, y=5), "R2": Placement(x=12, y=5)})
    free = label(plan, design, f.MACHINE)[0].part("R1").label
    line = ((free.x - 2, free.y - 2), (free.x + 2, free.y + 2))
    silk = [Silk("R1", "F.SilkS", 0.12, line)]
    moved = label(plan, design, f.MACHINE, silk)[0].part("R1").label
    assert (moved.x, moved.y) != (free.x, free.y)
    back = [Silk("R1", "B.SilkS", 0.12, line)]
    assert label(plan, design, f.MACHINE, back)[0].part("R1").label == free


def test_the_solver_gets_the_true_shape_of_every_pad():
    loop = [(-0.5, -0.5), (0.5, -0.5), (0, 0.5)]
    pads = [
        Pad(ref="", number="1", x=0, y=0, width=1, height=1, shape="custom", polygons=[loop],
            layers=["F.Cu"]),
        Pad(ref="", number="2", x=3, y=0, width=2, height=1, shape="oval", drill=1.2,
            drill_height=0.6, drill_offset=(0.2, 0), layers=["*.Cu"]),
        Pad(ref="", number="", x=6, y=0, width=1, height=1, shape="circle", drill=1, plated=False,
            layers=["*.Cu"]),
    ]  # fmt: skip
    outline = [(-1, -1), (7, -1), (7, 1), (-1, 1)]
    shape = PartShape(name="n", source="s", pads=pads, courtyard=outline)
    plan = Plan(title="t", parts=[PlanPart(ref="J1", value="", source="s", shape=shape)])
    data = program_data(plan, Idea(name="i", rationale="", rules=[]), Variant(width=20, height=20),
                        f.MACHINE)  # fmt: skip
    one, two, three = data["parts"][0]["pads"]
    assert one["shape"] == "custom" and one["polygons"] == [loop]
    assert (two["drill"], two["drill_height"], two["drill_offset"]) == (1.2, 0.6, (0.2, 0))
    assert three["pin"] == "" and not three["plated"]
    BoardProgram.model_validate(data)
