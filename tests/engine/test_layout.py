from pathlib import Path

import pytest
from engine_helpers import World, apply_edits, connect, design, set_value

from freppy.engine import Modules
from freppy.export import ExportError
from freppy.ingest import NEEDS_REFILLING, NEEDS_REROUTING
from freppy.models import (
    Board,
    EditOp,
    Finding,
    Fix,
    Location,
    Machine,
    Node,
    Pad,
    Part,
    RouteResult,
    Track,
    Zone,
)

FAB = Machine(name="m", kind="fab", max_layers=2, min_track=0.1, min_gap=0.1, min_drill=0.2)


def track(net, y):
    return Track(net=net, x1=0, y1=y, x2=1, y2=y, width=0.2, layer="F.Cu")


def routed():
    d = design()
    pads = [
        Pad(ref=p.ref, number=q.number, net=q.net, x=i, y=j, width=1, height=1)
        for i, p in enumerate(d.parts)
        for j, q in enumerate(p.pins)
    ]
    d.board = Board(pads=pads, tracks=[track("VCC", 0), track("GND", 1)])
    return d


class BoardWorld(World):
    """Adds a router that lays one track per net, and a DRC with a scripted answer."""

    def __init__(self, **kw):
        self.violations = lambda d: []
        self.unrouted = []
        self.disturb = False
        self.still_open = []
        self.written, self.asked_nets, self.machines = [], [], []
        self.notes, self.originals = [], []
        super().__init__(**({"design": routed(), "check_fix": connect()} | kw))

    def edits(self, d, edits):
        after = apply_edits(d, edits)
        for e in edits:
            if e.net:
                after.warnings.append(f"{NEEDS_REROUTING} net {e.net}")
        for z in after.board.zones:
            z.filled = {}
            after.warnings.append(f"{NEEDS_REFILLING} net {z.net}")
        for pad in after.board.pads:
            part = after.part(pad.ref)
            pad.net = part.pin(pad.number).net if part else pad.net
        return after

    def route(self, d, machine, *, seed=0, timeout=60, nets=None):
        self.asked_nets.append(nets)
        d = d.model_copy(deep=True)
        d.board.tracks += [track(n, 5) for n in sorted(nets)]
        if self.disturb:
            d.board.tracks = [t for t in d.board.tracks if t.net != "GND"]
        return RouteResult(design=d, complete=not self.unrouted, unrouted=self.unrouted)

    def links(self, d):
        if self.still_open or any(t.y1 == 5 for t in d.board.tracks):
            return self.still_open
        return [("VCC", Node(ref="U1", pin="3"), Node(ref="R1", pin="1"))]

    def write(self, d, path, machine=None):
        path.write_text(d.model_dump_json())
        self.machines.append(machine)
        self.written.append((path.parent.name, d))
        return self.notes

    def patch(self, d, path, original=None, machine=None):
        self.originals.append(original)
        return self.write(d, path, machine)

    def native_checks(self, path):
        if path.name == "board.kicad_pcb":
            return self.violations(self.written[-1][1])
        return super().native_checks(path)

    def filled(self):
        d = self.written[-1][1].model_copy(deep=True)
        for z in d.board.zones:
            z.filled = {"B.Cu": [[(0, 0), (9, 0), (9, 9)]]}
        return d

    def modules(self):
        base = super().modules()._overrides
        return Modules(
            **base
            | {
                "load": lambda p: (
                    self.filled() if Path(p).name == "board.kicad_pcb" else base["load"](p)
                ),
                "unrouted": self.links,
                "native_checks": self.native_checks,
                "apply_edits": self.edits,
                "route": self.route,
                "get_machine": lambda name: FAB,
                "write_kicad_pcb": self.write,
                "fill_zones": lambda a, b: b.write_bytes(a.read_bytes()),
                "patch_kicad_pcb": self.patch,
                "refill_zones": lambda a, b: b.write_bytes(a.read_bytes()),
            }
        )


def violation(title, rule="drc_clearance", severity="error"):
    return Finding(id=title, rule=rule, severity=severity, title=title, detail="",
                   locations=[Location(net="VCC", x=1, y=1)])  # fmt: skip


async def test_repair_reaches_the_copper(bench):
    world = BoardWorld()
    engine, run = await bench.run(world)
    assert (run.status, run.needs_repairs) == ("passed", True)
    assert world.asked_nets == [{"VCC"}]
    assert [name for name, _ in world.written] == ["original", "repaired"]
    board = engine.design(run.id, "repaired").board
    assert {(t.net, t.y1) for t in board.tracks} == {("GND", 1), ("VCC", 0), ("VCC", 5)}
    assert next(p for p in board.pads if p.ref == "U1" and p.number == "3").net == "VCC"
    assert run.repairs[0].reason.startswith("circuit and layout fixed: rerouted VCC")
    assert (bench.root / ".freppy/runs" / run.id / "board/repaired.kicad_pcb").exists()
    text = engine.report(run.id)
    assert "nothing new from the repair (0 before, 0 after)" in text
    assert "ERC was not rerun" in text


async def test_old_violations_are_not_blamed_on_the_repair(bench):
    _, run = await bench.run(BoardWorld(violations=lambda d: [violation("old")]))
    assert "(1 before, 1 after)" in run.repairs[0].reason


async def test_an_old_violation_that_only_changed_its_net_is_not_new(bench):
    def near(d):
        net = d.part("U1").pin("3").net
        title = f"Clearance violation (netclass '{net}' clearance 0.2500 mm; actual 0.2436 mm)"
        found = violation(title)
        return [found.model_copy(update={"locations": [Location(ref="U1", pin="3", net=net)]})]

    _, run = await bench.run(BoardWorld(violations=near))
    assert "(1 before, 1 after)" in run.repairs[0].reason


async def test_a_lost_connection_on_the_new_net_is_new(bench):
    def lost(d):
        net = d.part("U1").pin("3").net
        found = violation("Missing connection between items", "drc_unconnected_items")
        return [found.model_copy(update={"locations": [Location(ref="U1", pin="3", net=net)]})]

    _, run = await bench.run(BoardWorld(violations=lost))
    assert "new problems: Missing connection" in run.repairs[0].reason


async def test_the_reason_names_what_stopped_the_local_change(bench):
    class Blocked(BoardWorld):
        def route(self, d, machine, **kw):
            if self.asked_nets:
                self.unrouted = [("VCC", Node(ref="U1", pin="3"), Node(ref="R1", pin="1"))]
            return super().route(d, machine, **kw)

    def after(d):
        return [violation("too close")] if any(t.y1 == 5 for t in d.board.tracks) else []

    _, run = await bench.run(Blocked(violations=after))
    local, whole = run.repairs[0].reason.split(" After all copper of VCC was laid anew: ")
    assert "KiCad DRC reports new problems: too close (x1)." in local
    assert "no legal route" in whole


@pytest.mark.parametrize("severity", ["error", "warning"])
async def test_new_violation_keeps_the_repair_out_of_the_layout(bench, severity):
    def after(d):
        old = [violation("old", severity=severity)]
        return old * 2 if any(t.y1 == 5 for t in d.board.tracks) else old

    engine, run = await bench.run(BoardWorld(violations=after))
    assert run.findings[0].status == "fixed"
    assert run.repairs[0].reason.startswith("circuit fixed, layout not updated: KiCad DRC")
    assert "Circuit fixed, layout not updated" in engine.report(run.id)
    assert not (bench.root / ".freppy/runs" / run.id / "board/repaired.kicad_pcb").exists()


@pytest.mark.parametrize(
    ("options", "why"),
    [
        (
            {"unrouted": [("VCC", Node(ref="U1", pin="3"), Node(ref="R1", pin="1"))]},
            "no legal route",
        ),
        ({"disturb": True}, "copper of other nets"),
        (
            {"still_open": [("VCC", Node(ref="U1", pin="3"), Node(ref="R1", pin="1"))]},
            "still not connected",
        ),
        (
            {"violations": lambda d: [violation("KiCad DRC could not run", "drc_not_run")]},
            "could not run",
        ),
    ],
)
async def test_unproven_layouts_are_labelled(bench, options, why):
    engine, run = await bench.run(BoardWorld(**options))
    assert run.repairs[0].outcome == "accepted"
    assert run.repairs[0].reason.startswith("circuit fixed, layout not updated")
    assert why in run.repairs[0].reason
    note = f"{NEEDS_REROUTING} net VCC"
    assert note in engine.design(run.id, "repaired").warnings
    assert f"- {note}" in engine.report(run.id)
    assert not (bench.root / ".freppy/runs" / run.id / "board/repaired.kicad_pcb").exists()


async def test_new_part_stays_in_the_circuit(bench):
    part = Part(ref="C1", value="1uF")
    fix = Fix(summary="x", edits=[*connect().edits, EditOp(op="add_part", ref="C1", part=part)])
    world = BoardWorld(check_fix=fix)
    _, run = await bench.run(world)
    assert "a new part needs a place" in run.repairs[0].reason
    assert not world.written


async def test_no_layout_after_a_repair_that_stayed_in_the_circuit(bench):
    def bad(d):
        return [] if d.part("R1").value == "1k" else [violation("R1 wrong", "value", "warning")]

    world = BoardWorld(extra_checks=bad, proposals=[set_value("1k")], unrouted=[
        ("VCC", Node(ref="U1", pin="3"), Node(ref="R1", pin="1"))])  # fmt: skip
    engine, run = await bench.run(world)
    assert [a.outcome for a in run.repairs] == ["accepted", "accepted"]
    assert "an earlier repair is not in the layout yet" in run.repairs[1].reason
    repaired = engine.design(run.id, "repaired")
    assert repaired.part("R1").value == "1k"
    assert f"{NEEDS_REROUTING} net VCC" in repaired.warnings


async def test_value_change_needs_no_copper(bench):
    def bad(d):
        return [] if d.part("R1").value == "1k" else [violation("R1 wrong", "value")]

    world = BoardWorld(design=routed(), extra_checks=bad, check_fix=connect())
    world.proposals = [set_value("1k")]
    _, run = await bench.run(world)
    reasons = {a.finding_id: a.reason for a in run.repairs}
    assert "no copper is affected" in reasons["R1-wrong"]


async def test_check_that_fires_on_new_copper_blocks_the_layout(bench):
    def thin(d):
        wrong = any(t.y1 == 5 for t in d.board.tracks)
        return [violation("thin", "track")] if wrong else []

    _, run = await bench.run(BoardWorld(extra_checks=thin))
    assert "the new copper causes: thin" in run.repairs[0].reason


async def test_zones_are_filled_and_project_rules_used(bench):
    board = routed()
    board.board.zones = [Zone(net="GND", layers=["B.Cu"], polygon=[(0, 0), (9, 0), (9, 9)])]
    board.source = str(bench.root / "tiny.kicad_sch")
    own = '{"net_settings": {"classes": [{"name": "Default"}]}}'
    (bench.root / "tiny.kicad_pro").write_text(own)
    (bench.root / "tiny.kicad_dru").write_text("(version 1)")
    engine, run = await bench.run(BoardWorld(design=board))
    assert run.repairs[0].reason.startswith("circuit and layout fixed")
    repaired = engine.design(run.id, "repaired", fills=True)
    assert repaired.warnings == []
    assert repaired.board.zones[0].filled
    assert "still open" not in engine.report(run.id)
    folder = bench.root / ".freppy/runs" / run.id / "board/repaired"
    assert {p.name for p in folder.iterdir()} == {
        "board.kicad_pcb", "board.kicad_pro", "board.kicad_dru"}  # fmt: skip
    assert (folder / "board.kicad_pro").read_text() == own
    # Opened alone, the repaired board must be judged by the same rules.
    assert (folder.parent / "repaired.kicad_pro").read_text() == own
    assert (folder.parent / "repaired.kicad_dru").read_text() == "(version 1)"


async def test_new_library_warning_is_not_hidden(bench):
    odd = violation("odd footprint", "drc_lib_footprint_mismatch", "info")

    def after(d):
        return [odd] if any(t.y1 == 5 for t in d.board.tracks) else []

    _, run = await bench.run(BoardWorld(violations=after))
    assert run.repairs[0].layout == "not_updated"


@pytest.mark.parametrize("text", [None, "{}", "[]", "not json", '{"board": 3}'])
async def test_machine_limits_apply_without_project_rules(bench, text):
    board = routed()
    board.source = str(bench.root / "tiny.kicad_sch")
    if text is not None:
        (bench.root / "tiny.kicad_pro").write_text(text)
    world = BoardWorld(design=board, notes=["U1: drawn as a polygon"])
    engine, run = await bench.run(world)
    assert run.repairs[0].layout == "updated"
    assert world.machines == [FAB, FAB]
    note = "exported board: U1: drawn as a polygon"
    assert engine.design(run.id, "repaired").warnings == [note]
    assert "- U1: drawn as a polygon" in engine.report(run.id)


async def test_fills_stay_out_of_everything_but_their_own_files(bench):
    board = routed()
    points = [(1234.5, 6789.25)] * 3
    zone = Zone(net="GND", layers=["B.Cu"], polygon=[(0, 0), (9, 0), (9, 9)])
    zone.filled = {"B.Cu": [points]}
    board.board.zones = [zone]
    engine, run = await bench.run(BoardWorld(design=board))
    folder = bench.root / ".freppy/runs" / run.id
    holding = {
        p.parent.name for p in folder.rglob("*") if p.is_file() and b"1234.5" in p.read_bytes()
    }
    assert holding <= {"fills", "original", "repaired"}
    assert engine.design(run.id).board.zones[0].filled == {}
    assert engine.design(run.id, fills=True).board.zones[0].filled == {"B.Cu": [points]}
    before = [e.type for e in engine.events(run.id)]
    engine.start(run.id)
    again = await engine.wait(run.id)
    assert again.status == run.status
    assert "reused" in engine.events(run.id)[len(before) + 2].data["summary"]
    assert engine.design(run.id, "repaired", fills=True).board.zones[0].filled


async def test_project_libraries_go_beside_the_board(bench):
    board = routed()
    board.source = str(bench.root / "tiny.kicad_sch")
    (bench.root / "tiny.kicad_pro").write_text("{}")
    (bench.root / "fp-lib-table").write_text(
        '(fp_lib_table (lib (name "Mine")(type "KiCad")(uri "${KIPRJMOD}/Mine.pretty")))'
    )
    (bench.root / "Mine.pretty").mkdir()
    (bench.root / "Mine.pretty/R.kicad_mod").write_text("(footprint R)")
    _, run = await bench.run(BoardWorld(design=board))
    folder = bench.root / ".freppy/runs" / run.id / "board/repaired"
    assert (folder / "fp-lib-table").is_file()
    assert (folder / "Mine.pretty/R.kicad_mod").is_file()


FOOTPRINT = """(footprint "Q" (property "Reference" "U1" (layer "F.SilkS"))
  (property "Datasheet" "x" (layer "F.Fab") (hide yes))
  {drawn} (pad "1" smd rect (layers "F.Cu")))"""


async def test_report_says_what_the_repaired_board_lost(bench):
    board = routed()
    board.source = str(bench.root / "tiny.kicad_sch")
    drawn = '(fp_line (layer "F.SilkS")) (fp_text user "*" (layer "F.SilkS"))'
    source = f"(kicad_pcb {FOOTPRINT.format(drawn=drawn)} (dimension (layer \"Dwgs.User\"))"
    source += ' (gr_rect (layer "Edge.Cuts")))'
    (bench.root / "tiny.kicad_pcb").write_text(source)

    class Plain(BoardWorld):
        def write(self, d, path, machine=None):
            notes = super().write(d, path, machine)
            path.write_text(f"(kicad_pcb {FOOTPRINT.format(drawn='')})")
            return notes

    engine, run = await bench.run(Plain(design=board))
    assert run.repairs[0].layout == "updated"
    text = engine.report(run.id)
    assert "a copy of your board file with only the repairs in it" in text
    assert "The schematic was not changed" in text
    assert "Update PCB from Schematic" in text
    assert "- lost: 2 drawings or texts of U1 on F.SilkS" in text
    assert "- lost: 1 dimension" in text
    assert "Datasheet" not in text
    # The outline is drawn anew with other shapes.
    assert "Edge.Cuts" not in text


async def test_only_the_edits_go_into_the_users_board(bench):
    world = BoardWorld()
    _, run = await bench.run(world)
    assert run.repairs[0].layout == "updated"
    assert len(world.originals) == 2
    assert all(d.part("U1").pin("3").net is None for d in world.originals)


async def test_a_board_that_is_not_from_kicad_is_written_anew(bench):
    board = routed()
    board.format = "tscircuit"
    world = BoardWorld(design=board)
    engine, run = await bench.run(world)
    assert run.repairs[0].layout == "updated"
    assert world.originals == []
    assert "a new board file made from your design" in engine.report(run.id)


async def test_what_cannot_be_patched_is_not_carried(bench):
    class Locked(BoardWorld):
        def patch(self, d, path, original=None, machine=None):
            if d.part("U1").pin("3").net:
                raise ExportError("the track at (1, 2) is locked")
            return super().patch(d, path, original, machine)

    _, run = await bench.run(Locked())
    assert run.repairs[0].layout == "not_updated"
    assert "layout not updated: the track at (1, 2) is locked" in run.repairs[0].reason
    assert "ExportError" not in run.repairs[0].reason


@pytest.mark.parametrize("carried", [True, False])
async def test_zones_are_matched_by_place(bench, carried):
    def zone(net, x):
        return Zone(net=net, layers=["B.Cu"], polygon=[(x, 0), (x + 1, 0), (x, 1)])

    board = routed()
    board.board.zones = [zone("VCC", 0), zone("GND", 5)]

    class Teardrop(BoardWorld):
        def filled(self):
            d = super().filled()
            # The teardrop is gone, and the board file has its own name for the net.
            d.board.zones = [d.board.zones[-1].model_copy(update={"net": "/GND"})]
            if not carried:
                d.board.zones[0].polygon = [(7, 0), (8, 0), (7, 1)]
            return d

    engine, run = await bench.run(Teardrop(design=board))
    if not carried:
        assert "the refilled zones do not match the board" in run.repairs[0].reason
        return
    assert run.repairs[0].layout == "updated"
    zones = engine.design(run.id, "repaired", fills=True).board.zones
    assert [(z.net, bool(z.filled)) for z in zones] == [("GND", True)]
