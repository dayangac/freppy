import pytest

from freppy.ingest import NEEDS_REFILLING, NEEDS_REROUTING, apply_edits
from freppy.ingest.nets import build_nets
from freppy.models import Board, Copper, Design, EditOp, Pad, Part, Pin, Track, Via, Zone


@pytest.fixture
def design() -> Design:
    parts = [
        Part(ref="U1", value="MCU", footprint="QFN", pins=[
            Pin(number="1", net="VCC"),
            Pin(number="2", net="GND"),
            Pin(number="3", etype="input", no_connect=True),
        ]),
        Part(ref="R1", value="10k", pins=[Pin(number="1", net="VCC"), Pin(number="2", net="SDA")]),
    ]  # fmt: skip
    pads = [Pad(ref="U1", number=n, net=net, x=0, y=0, width=1, height=1)
            for n, net in (("1", "VCC"), ("2", "GND"), ("3", None))]  # fmt: skip
    return Design(name="d", format="kicad", source="d", parts=parts, nets=build_nets(parts),
                  board=Board(pads=pads))  # fmt: skip


def _consistent(design: Design) -> bool:
    from_pins = {(p.ref, pin.number, pin.net) for p in design.parts for pin in p.pins if pin.net}
    from_nets = [(x.ref, x.pin, n.name) for n in design.nets for x in n.nodes]
    return len(from_nets) == len(from_pins) and set(from_nets) == from_pins


def test_connect_moves_the_pin_and_leaves_the_input_alone(design):
    before = design.model_copy(deep=True)
    result = apply_edits(design, [EditOp(op="connect", ref="U1", pin="3", net="NEW"),
                                  EditOp(op="connect", ref="R1", pin="2", net="GND")])  # fmt: skip
    assert design == before
    assert _consistent(result)
    assert not result.part("U1").pin("3").no_connect
    assert result.net("SDA") is None
    assert {n.ref for n in result.net("GND").nodes} == {"U1", "R1"}
    assert result.board.pads[2].net == "NEW"


def test_disconnect(design):
    result = apply_edits(design, [EditOp(op="disconnect", ref="U1", pin="2")])
    assert result.part("U1").pin("2").net is None
    assert result.net("GND") is None
    assert _consistent(result)


def test_add_and_remove_parts(design):
    cap = Part(
        ref="C1", value="100nF", pins=[Pin(number="1", net="VCC"), Pin(number="2", net="GND")]
    )
    added = apply_edits(design, [EditOp(op="add_part", ref="C1", part=cap)])
    assert _consistent(added) and len(added.net("VCC").nodes) == 3
    assert added.part("C1") is not cap
    removed = apply_edits(added, [EditOp(op="remove_part", ref="U1")])
    assert _consistent(removed) and removed.board.pads == []


def test_value_and_footprint(design):
    result = apply_edits(design, [EditOp(op="set_value", ref="R1", value="4.7k"),
                                  EditOp(op="set_footprint", ref="U1", footprint="QFP")])  # fmt: skip
    assert result.part("R1").value == "4.7k"
    assert result.part("U1").footprint == "QFP"
    assert result.board.pads == []


@pytest.mark.parametrize(
    "edit",
    [
        {"op": "connect", "ref": "U9", "pin": "1", "net": "A"},
        {"op": "connect", "ref": "U1", "pin": "9", "net": "A"},
        {"op": "connect", "ref": "U1", "pin": "1"},
        {"op": "connect", "ref": "U1", "pin": "1", "net": "VCC"},
        {"op": "disconnect", "ref": "U1", "pin": "3"},
        {"op": "disconnect", "ref": "U1", "pin": "1", "net": "GND"},
        {"op": "set_value", "ref": "R1"},
        {"op": "set_footprint", "ref": "R9", "footprint": "X"},
        {"op": "add_part", "ref": "R1", "part": {"ref": "R1"}},
        {"op": "add_part", "ref": "R2", "part": {"ref": "R3"}},
        {"op": "add_part", "ref": "R2"},
        {"op": "add_part", "ref": "R2", "part": {"ref": "R2", "pins": [{"number": "1"}] * 2}},
        {"op": "remove_part", "ref": "R9"},
    ],
)
def test_impossible_edits_raise(design, edit):
    with pytest.raises(ValueError):
        apply_edits(design, [EditOp(**edit)])


@pytest.fixture
def routed(design) -> Design:
    def track(net, x1, x2, layer="F.Cu", y=0.0):
        return Track(net=net, x1=x1, y1=y, x2=x2, y2=y, width=0.2, layer=layer)

    def via(x):
        return Via(net="VCC", x=x, y=0, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"])

    pads = [
        Pad(ref=ref, number="1", net="VCC", x=x, y=0, width=1, height=1, layers=["F.Cu", "F.Mask"])
        for ref, x in (("U1", 0), ("R1", 10))
    ]
    design.board = Board(
        pads=pads,
        tracks=[
            track("VCC", 0, 5),
            track("VCC", 5, 10),
            track("VCC", -5, 5, "B.Cu"),
            track("VCC", -5, 5, y=3),
            track("GND", -5, 5),
        ],
        vias=[via(0.7), via(5)],
    )
    return design


@pytest.mark.parametrize("op, net", [("disconnect", None), ("connect", "NEW")])
def test_moving_a_pin_lifts_the_copper_that_joined_it_to_the_old_net(routed, op, net):
    before = routed.model_copy(deep=True)
    result = apply_edits(routed, [EditOp(op=op, ref="U1", pin="1", net=net)])
    assert routed == before
    assert result.board.tracks == before.board.tracks[1:]
    assert result.board.vias == before.board.vias[1:]
    expected = [f"{NEEDS_REROUTING} net {n}" for n in ("NEW", "VCC") if n in (net, "VCC")]
    assert result.warnings == expected


def test_only_edits_that_affect_a_routed_board_ask_for_rerouting(routed):
    value = EditOp(op="set_value", ref="R1", value="1k")
    assert apply_edits(routed, [value]).warnings == []
    gone = apply_edits(routed, [EditOp(op="remove_part", ref="R1")])
    assert gone.warnings == [f"{NEEDS_REROUTING} part R1 was removed"]
    routed.board = Board(pads=routed.board.pads)
    assert apply_edits(routed, [EditOp(op="disconnect", ref="U1", pin="1")]).warnings == []


def _zone(net, x, layer="F.Cu", **more) -> Zone:
    square = [(x - 2, -2), (x + 2, -2), (x + 2, 2), (x - 2, 2)]
    return Zone(net=net, layers=[layer], polygon=square, filled={layer: [square]}, **more)


@pytest.mark.parametrize(
    "edit",
    [
        EditOp(op="connect", ref="U1", pin="1", net="NEW"),
        EditOp(op="set_footprint", ref="U1", footprint="X"),
        EditOp(op="remove_part", ref="U1"),
    ],
)
def test_edits_clear_the_fills_they_make_stale(routed, edit):
    routed.board.zones = [
        _zone("VCC", 50, "B.Cu"),
        _zone("GND", 0),
        _zone("GND", 0, "B.Cu"),
        _zone("SDA", 20),
        _zone(None, 0, keepout=True),
    ]
    before = routed.model_copy(deep=True)
    result = apply_edits(routed, [edit])
    assert routed == before
    assert [bool(z.filled) for z in result.board.zones] == [False, False, True, True, True]
    assert [w for w in result.warnings if w.startswith(NEEDS_REFILLING)] == [
        f"{NEEDS_REFILLING} net VCC",
        f"{NEEDS_REFILLING} net GND",
    ]


def test_a_value_change_keeps_fills(routed):
    routed.board.zones = [_zone("VCC", 0)]
    result = apply_edits(routed, [EditOp(op="set_value", ref="U1", value="X")])
    assert result.board.zones[0].filled and result.warnings == []


def test_drawn_copper_follows_its_part_and_net(routed):
    def square(ref, net, x, layer="F.Cu"):
        points = [(x - 2, -2), (x + 2, -2), (x + 2, 2), (x - 2, 2)]
        return Copper(ref=ref, net=net, layer=layer, polygon=points)

    routed.part("U1").joined = [["1", "2"]]
    routed.board.copper = [
        square("U1", None, 0),
        square("", "VCC", 0),
        square("", "VCC", 0, "B.Cu"),
        square("", "VCC", 20),
        square("", "GND", 0),
    ]
    before = routed.model_copy(deep=True)
    moved = apply_edits(routed, [EditOp(op="connect", ref="U1", pin="1", net="NEW")])
    assert moved.board.copper == [c for i, c in enumerate(before.board.copper) if i != 1]
    assert moved.part("U1").joined == [["1", "2"]]
    for edit in (
        EditOp(op="set_footprint", ref="U1", footprint="X"),
        EditOp(op="remove_part", ref="U1"),
    ):
        changed = apply_edits(routed, [edit])
        assert changed.board.copper == before.board.copper[1:]
        assert not (changed.part("U1") and changed.part("U1").joined)
    assert routed == before
