from __future__ import annotations

import json
import math

import author_fakes as f
import pytest

from freppy.author import build, relayout
from freppy.author.circuit import _named
from freppy.author.edge import (
    area_of,
    body,
    centred,
    corner_depth,
    depth,
    fit,
    loop_of,
    outline_problem,
    size_of,
    with_edge,
)
from freppy.author.explore import first_size
from freppy.author.labels import _on_board
from freppy.author.mouth import read_mouth
from freppy.author.plan import Plan, PlanPart, netlist_design, size_problem
from freppy.author.pour import copper_room
from freppy.author.saved import read_plan
from freppy.author.schemas import Idea, PartNeed, Rule
from freppy.author.toolkit import edge_room
from freppy.frep import BoardProgram, solve
from freppy.machine import edge_limit, get_machine
from freppy.models import Board, Design, Outline, Part, PartShape, Placement, Severity
from freppy.review import FakeWorker
from freppy.route.router import _rules

ELL = [(0, 0), (40, 0), (40, 15), (20, 15), (20, 30), (0, 30)]
ROUND = Outline(shape="circle", width=30)


async def go(text=f.SPEC_TEXT, *, replies=None, tools=None, **options):
    events = []
    options.setdefault("jobs", 0)
    worker = FakeWorker(replies or f.replies())
    found = await build(text, f.MACHINE, worker, on_event=events.append,
                        toolkit=tools or f.toolkit(), **options)  # fmt: skip
    return found, events


def of(events, kind):
    return [e for e in events if e["type"] == kind]


FREE = f.SPEC | {"width": 0, "height": 0}
FREE_TEXT = "MCU blinky with a power header"


async def plan_of(**options):
    plans = []
    await go(on_plan=plans.append, **options)
    return json.loads(json.dumps(plans[-1]))


# The shapes


def test_an_exact_outline_starts_at_zero_and_keeps_its_size():
    assert size_of(loop_of(Outline(shape="rect", width=30, height=20))) == (30, 20)
    assert loop_of(Outline(shape="rect", width=3, height=2, corner=0)) == [(0, 0), (3, 0), (3, 2), (0, 2)]
    circle = loop_of(ROUND)
    assert size_of(circle) == pytest.approx((30, 30), abs=0.01)
    assert all(math.dist(p, (15, 15)) == pytest.approx(15, abs=1e-3) for p in circle)
    moved = Outline(shape="polygon", points=[(x + 5, y - 7) for x, y in ELL])
    assert loop_of(moved) == ELL


@pytest.mark.parametrize(
    ("points", "said"),
    [
        ([(0, 0), (10, 10), (10, 0), (0, 10)], "crosses"),
        ([(0, 0), (10, 0), (20, 0)], "no area"),
        ([(0, 0), (float("inf"), 0), (0, 10)], "finite"),
        (ELL, ""),
    ],
)
def test_a_polygon_that_cannot_be_a_board_is_named(points, said):
    problem = outline_problem(Outline(shape="polygon", points=points))
    assert said in problem and bool(said) == bool(problem)


def test_how_far_in_a_part_finds_room_on_a_curved_edge():
    assert depth(loop_of(ROUND), "left", 10) == pytest.approx(15 - math.sqrt(15**2 - 5**2), abs=0.15)
    assert depth(ELL, "right", 10) == 0
    assert depth(ELL, "right", 20) == pytest.approx(20, abs=0.15)


def test_the_corner_of_a_round_board_lies_further_in():
    assert corner_depth(loop_of(ROUND), "top-right") == pytest.approx(15 * (1 - 0.5**0.5), abs=0.15)
    assert corner_depth(ELL, "top-left") == 0
    assert corner_depth(ELL, "bottom-right") == pytest.approx(15, abs=0.15)


@pytest.mark.parametrize(("spot", "inside"), [((2, 2, 6, 4), True), ((18, 13, 24, 17), False),
                                             ((22, 18, 26, 20), False), ((39, 2, 41, 4), False)])
def test_labels_stay_on_a_concave_board(spot, inside):
    assert _on_board(spot, ELL) is inside


# The edge that fits


async def test_a_board_without_a_size_hugs_its_parts():
    tools = f.toolkit(solve=lambda data: solve(BoardProgram.model_validate(data)))
    found, events = await go(FREE_TEXT, replies=f.replies(spec=FREE), candidates=8, tools=tools)
    assert found[0].legal
    assert of(events, "board")[0]["outline"]["shape"] == "fit"
    plan = read_plan(await plan_of(text=FREE_TEXT, replies=f.replies(spec=FREE)), f.MACHINE).plan
    for c in (c for c in found if c.legal):
        xs, ys = zip(*c.design.board.outline[0], strict=True)
        boxes = [body(p, c.design.part(p.ref).placement) for p in plan.parts]
        gaps = (min(b[0] for b in boxes) - min(xs), min(b[1] for b in boxes) - min(ys),
                max(xs) - max(b[2] for b in boxes), max(ys) - max(b[3] for b in boxes))  # fmt: skip
        assert min(gaps) >= 1 - 1e-3 and max(gaps) <= 1.4
        assert c.metrics["area_mm2"] == pytest.approx(area_of(c.design.board.outline[0]))


async def test_large_corners_keep_the_margin():
    saved = await plan_of(text=FREE_TEXT, replies=f.replies(spec=FREE))
    want = Outline(corner=6, margin=1)
    found = await relayout(saved, f.MACHINE, outline=want, jobs=0, toolkit=f.toolkit())
    design = found[0].design
    plan = read_plan(saved, f.MACHINE).plan
    loop = design.board.outline[0]
    for part in plan.parts:
        x0, y0, x1, y1 = body(part, design.part(part.ref).placement)
        for spot in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
            assert _distance(spot, loop) >= 0.98


def _distance(p, loop):
    best = math.inf
    for (ax, ay), (bx, by) in zip(loop, [*loop[1:], loop[0]], strict=True):
        dx, dy = bx - ax, by - ay
        t = min(1, max(0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.dist(p, (ax + t * dx, ay + t * dy)))
    return best


async def test_an_edge_already_tight_does_not_move():
    saved = await plan_of(text=FREE_TEXT, replies=f.replies(spec=FREE))
    found = await relayout(saved, f.MACHINE, jobs=0, toolkit=f.toolkit())
    plan = with_edge(read_plan(saved, f.MACHINE).plan, Outline())
    again = fit(plan, found[0].design, {}, 0.3)
    assert size_of(again.board.outline[0]) == pytest.approx(size_of(found[0].design.board.outline[0]))


# Who decides


async def test_the_choice_wins_over_the_description_and_says_so():
    found, events = await go(outline=ROUND, layers=1)
    board = of(events, "board")[0]
    assert (board["outline"]["shape"], board["layers"]) == ("circle", 1)
    said = [x.title for x in found[0].findings if x.rule == "author.assumption"]
    assert any("circle of 30 mm" in t and "30 x 20 mm" in t for t in said)
    assert size_of(found[0].design.board.outline[0]) == pytest.approx((30, 30), abs=0.01)


async def test_a_choice_that_agrees_is_no_conflict():
    same = Outline(shape="rect", width=30, height=20)
    found, _ = await go(outline=same, layers=2)
    assert not [x for x in found[0].findings if "as chosen" in x.title]


async def test_the_description_can_ask_for_a_round_board_and_layers():
    spec = f.SPEC | {"width": 20, "height": 20, "round": True, "layers": 1}
    _, events = await go("Round MCU blinky, 20 mm, one layer", replies=f.replies(spec=spec))
    board = of(events, "board")[0]
    assert (board["outline"]["shape"], board["outline"]["width"], board["layers"]) == ("circle", 20, 1)


async def test_a_layer_count_the_maker_lacks_ends_before_any_model_call():
    worker = FakeWorker(f.replies())
    found = await build(f.SPEC_TEXT, f.MACHINE, worker, jobs=0, toolkit=f.toolkit(), layers=4)
    assert found[0].findings[0].rule == "author.impossible" and not worker.calls


async def test_parts_that_do_not_fit_end_before_the_search():
    found, events = await go(outline=Outline(shape="circle", width=3))
    assert "circle of 3 x 3 mm" in found[0].findings[0].detail
    assert not of(events, "candidate")


async def test_the_area_of_the_shape_counts_not_its_box():
    plan = read_plan(await plan_of(), f.MACHINE).plan
    thin = [(0, 0), (30, 0), (30, 0.1), (0.1, 0.1), (0.1, 30), (0, 30)]
    assert "polygon" in size_problem(with_edge(plan, Outline(shape="polygon", points=thin)), f.MACHINE)


# Laying out again


async def test_relayout_gives_the_same_boards_without_a_model():
    plans = []
    found, _ = await go(candidates=8, on_plan=plans.append)
    events = []
    again = await relayout(json.loads(json.dumps(plans[0])), f.MACHINE, candidates=8, jobs=0,
                           toolkit=f.toolkit(), on_event=events.append)  # fmt: skip
    assert [c.score for c in again] == [c.score for c in found]
    assert [c.design for c in again] == [c.design for c in found]
    kinds = [e["type"] for e in events]
    assert kinds[0] == "build_started" and kinds[-1] == "build_finished"
    assert "model_started" not in kinds and events[-1]["usage"]["calls"] == 0


async def test_relayout_carries_what_stands_against_the_circuit():
    objection = {"severity": "error", "claim": "D1 is reversed", "requirement": "LED blinks",
                 "pins": ["D1.1"], "nets": []}  # fmt: skip
    saved = await plan_of(replies=f.replies(refute={"objections": [objection]}))
    again = await relayout(saved, f.MACHINE, outline=ROUND, jobs=0, toolkit=f.toolkit())
    assert not again[0].legal
    assert any(x.severity == Severity.error and "D1" in x.title for x in again[0].findings)


def _broken():
    def parts(d):
        return d["plan"]["parts"]

    yield "not an object", lambda d: [d]
    yield "version", lambda d: d | {"version": 2}
    yield "extra", lambda d: d | {"run": "rm -rf"}
    yield "path", lambda d: parts(d)[0].update(source="../../etc/passwd") or d
    yield "twice", lambda d: parts(d).append(parts(d)[0]) or d
    yield "ref", lambda d: parts(d)[0].update(ref="U1); (evil") or d
    yield "unknown pin", lambda d: d["plan"]["nets"]["GND"].append(["U1", "99"]) or d
    yield "net name", lambda d: d["plan"]["nets"].update({'a" (x': []}) or d
    yield "huge", lambda d: parts(d)[0]["shape"]["pads"][0].update(x=1e300) or d
    yield "rule", lambda d: d["ideas"][0]["rules"].append(f.rule("edge", "Z9", edge="left")) or d
    yield "no ideas", lambda d: d | {"ideas": []}


@pytest.mark.parametrize(("name", "change"), list(_broken()), ids=lambda x: x if isinstance(x, str) else "")
async def test_a_saved_plan_is_not_trusted(name, change):
    saved = await plan_of()
    with pytest.raises(ValueError, match=r"plan|not a library footprint"):
        await relayout(change(saved), f.MACHINE, jobs=0, toolkit=f.toolkit())


@pytest.mark.parametrize("outline", [ROUND, Outline(shape="polygon", points=ELL)])
async def test_the_solver_keeps_parts_inside_the_shape(outline):
    from freppy.author.explore import Variant
    from freppy.author.toolkit import program_data

    saved = read_plan(await plan_of(), f.MACHINE)
    plan = with_edge(saved.plan, outline)
    variant = Variant(width=plan.width, height=plan.height)
    data = program_data(plan, saved.ideas[0], variant, f.MACHINE)
    design = solve(BoardProgram.model_validate(data))
    loop = design.board.outline[0]
    for part in plan.parts:
        # The solver works with body centres, so its own pads tell where a part is.
        pads = [p for p in design.board.pads if p.ref == part.ref]
        assert all(_on_board((p.x - 0.01, p.y - 0.01, p.x + 0.01, p.y + 0.01), loop) for p in pads)


# Parts that the live boards got wrong


def test_the_wire_side_of_a_screw_terminal_faces_out():
    name = "TerminalBlock_Phoenix_MKDS-1,5-2_1x02_P5.00mm_Horizontal"
    lines = [((-2.5, -5.2), (7.5, -5.2)), ((-2.5, 4.6), (7.5, 4.6))]
    drawn = "".join(f'(fp_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (layer "F.Fab"))' for a, b in lines)
    pads = "".join(f'(pad "{n}" thru_hole circle (at {x} 0) (size 2.6 2.6) (layers "*.Cu"))'
                   for n, x in ((1, 0), (2, 5)))  # fmt: skip
    mouth = read_mouth(f'(footprint "{name}" {drawn}{pads})', name)
    assert (mouth.side, mouth.line) == ("bottom", 4.6)
    assert read_mouth(f'(footprint "Other" {drawn}{pads})', "Other") is None


@pytest.mark.parametrize(("value", "named"), [("MCP73831T-2ACI/OT", True), ("SS-12D00", False),
                                              ("Slide", True), ("Conn_01x02", True)])  # fmt: skip
def test_a_part_number_the_description_does_not_give_is_marked(value, named):
    need = PartNeed.model_validate(f.need("U1", value))
    assert _named("charger (MCP73831) with a slide switch", need) is named


async def test_another_part_may_stand_in_for_an_assumed_one():
    replies = f.replies()
    replies["author.parts"]["picks"][0]["value"] = "MCU-B"
    plans = []
    await go(replies=replies, on_plan=plans.append)
    assert plans[-1]["plan"]["parts"][0]["value"] == "MCU-B"


# The first size


def roomy(rules, **plan):
    sizes = {"U1": 4, "D1": 3, "R1": 2, "J1": 6}
    parts = [
        PlanPart(ref=r, value="", role="", source="s", shape=PartShape(
            name="s", source="s", pads=[], courtyard=[(0, 0), (s, 0), (s, 2), (0, 2)]))
        for r, s in sizes.items()
    ]  # fmt: skip
    return Plan(title="t", parts=parts, **plan), Idea(name="i", rationale="", rules=rules)


@pytest.mark.parametrize(("rules", "least"), [
    ([Rule(kind="apart", items=["U1", "D1"], distance=25, must=True)], (31, 0)),
    ([Rule(kind="fixed", items=["U1"], x=40, y=30)], (41, 31)),
    ([Rule(kind="edge", items=["U1", "J1", "D1"], edge="top", must=True)], (0, 0)),
])  # fmt: skip
def test_the_first_size_leaves_room_for_the_rules(rules, least):
    plan, idea = roomy(rules)
    w, h = first_size(plan, idea)
    if rules[0].kind == "fixed":
        assert w >= least[0] and h >= least[1]
    assert max(w, h) >= least[0]
    if rules[0].kind == "edge":
        assert w >= 6


def test_the_first_size_never_passes_the_limit():
    plan, idea = roomy([Rule(kind="apart", items=["U1", "D1"], distance=25, must=True)],
                       width=20, height=15, size_limit=True)  # fmt: skip
    w, h = first_size(plan, idea)
    assert w <= 20 and h <= 15


async def test_a_board_that_is_too_small_grows_until_it_works():
    def solve_large(data):
        size = data["outline"]
        if size["width"] * size["height"] < 900:
            raise f.NoPlace(data)
        return f.solve(data)

    tools = f.toolkit(solve=solve_large)
    found, _ = await go(FREE_TEXT, replies=f.replies(spec=FREE), tools=tools, candidates=64)
    assert found[0].legal


async def test_a_size_that_never_fits_stops_early_and_names_one_that_does():
    def solve_free(data):
        if isinstance(data["outline"], dict):
            return f.solve(data)
        raise f.NoPlace(data)

    found, events = await go(tools=f.toolkit(solve=solve_free), candidates=400)
    assert not found[0].legal and len(of(events, "candidate")) <= 40
    said = next(x for x in found[0].findings if x.rule == "author.no-room")
    assert "30 x 20 mm" in said.title and "With a free edge" in said.detail


# The group on a board that is larger than it needs to be


def placed_at(outline, spots, size=4):
    shape = PartShape(name="s", source="s", pads=[], courtyard=[(0, 0), (size, 0), (size, size), (0, size)])
    parts = [PlanPart(ref=r, value="", role="", source="s", shape=shape) for r in spots]
    plan = with_edge(Plan(title="t", parts=parts), outline)
    design = Design(name="t", format="kicad", source="t", nets=[], board=Board(outline=[loop_of(outline)]),
                    parts=[Part(ref=r, value="", placement=Placement(x=x, y=y)) for r, (x, y) in spots.items()])  # fmt: skip
    return plan, design


@pytest.mark.parametrize(("held", "middle"), [((), (20, 10)), (("left",), (6, 10)), (("top",), (20, 3))])
def test_the_group_is_centred_unless_a_rule_holds_it(held, middle):
    plan, design = placed_at(Outline(shape="rect", width=40, height=20), {"U1": (1, 1), "U2": (7, 1)})
    moved = centred(plan, design, set(held), 0.3)
    a, b = (moved.part(r).placement for r in ("U1", "U2"))
    assert (b.x - a.x, b.y - a.y) == pytest.approx((6, 0))
    assert ((a.x + b.x + 4) / 2, a.y + 2) == pytest.approx(middle)


def test_the_group_stays_inside_a_concave_board():
    plan, design = placed_at(Outline(shape="polygon", points=ELL), {"U1": (1, 1), "U2": (6, 1)})
    moved = centred(plan, design, set(), 0.3)
    for part in plan.parts:
        assert _on_board(body(part, moved.part(part.ref).placement), ELL)
    assert min(moved.part(r).placement.x for r in ("U1", "U2")) > 3


def test_a_group_at_the_edge_is_still_centred_along_it():
    plan, design = placed_at(Outline(shape="rect", width=40, height=20), {"U1": (0, 1), "U2": (6, 1)})
    moved = centred(plan, design, {"left"}, 0.3)
    assert (moved.part("U1").placement.x, moved.part("U1").placement.y) == pytest.approx((0, 8))


def test_search_router_and_copper_areas_keep_the_same_room_on_a_mill():
    mill = get_machine("mill-1-64")
    assert edge_room(mill) == copper_room(mill) == edge_limit(mill) == 0.5
    assert all(r.edge >= 0.5 for r in _rules(mill))


async def test_a_built_part_names_its_library_symbol():
    saved = await plan_of()
    plan = read_plan(saved, f.MACHINE).plan
    assert {p.ref: p.symbol for p in plan.parts}["R1"] == "Lib:R"
    assert netlist_design(plan).part("U1").lib_id == "Lib:MCU"
    found = await relayout(saved, f.MACHINE, toolkit=f.toolkit(), jobs=0)
    assert found[0].design.part("R1").lib_id == "Lib:R"


async def test_a_plan_saved_before_symbols_were_kept_still_loads():
    saved = await plan_of()
    for part in saved["plan"]["parts"]:
        del part["symbol"]
    assert netlist_design(read_plan(saved, f.MACHINE).plan).part("R1").lib_id is None
