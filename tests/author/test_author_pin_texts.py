import math

import pytest

from freppy.author.labels import label, printed
from freppy.author.plan import Plan
from freppy.author.toolkit import place_pads
from freppy.export import write_kicad_pcb
from freppy.features.edit.frames import frames_of
from freppy.machine import get_machine
from freppy.models import Board, Design, Pad, Part, PartShape, Placement

MACHINE = get_machine("generic-fab")
RELAY = {"1": "K1_COM", "2": "K1_NO", "3": "K1_NC"}


def header(nets, pitch=5.08, rows=1, symbol="Connector:Screw_Terminal_01x03", ref="J1"):
    pads = [
        Pad(ref=ref, number=n, x=i // rows * pitch, y=i % rows * pitch, width=1.7, height=1.7,
            shape="circle", drill=1, layers=["*.Cu"])
        for i, n in enumerate(nets)
    ]  # fmt: skip
    x, y = pads[-1].x + 1.8, pads[-1].y + 1.8
    shape = PartShape(name="x", source="x", pads=pads, courtyard=[(-1.8, -1.8), (x, -1.8), (x, y), (-1.8, y)])
    part = {"ref": ref, "value": "", "source": "x", "symbol": symbol, "shape": shape}
    owned = {}
    for n, net in nets.items():
        owned.setdefault(net, []).append((ref, n))
    return Plan(title="t", parts=[part], nets=owned)


def board(plan, at, width=40, height=30):
    pads = place_pads(plan.parts[0], at, plan.net_of())
    part = Part(ref=plan.parts[0].ref, placement=at)
    edge = [[(0, 0), (width, 0), (width, height), (0, height)]]
    return Design(name="t", format="kicad", source="author", parts=[part],
                  board=Board(outline=edge, layers=["F.Cu", "B.Cu"], pads=pads))  # fmt: skip


def test_the_names_are_those_a_person_reads():
    def names(nets, **more):
        plan = header(dict(zip("123456", nets, strict=False)), **more)
        return list(printed(plan, plan.parts[0]).values())

    assert names(RELAY.values()) == ["COM", "NO", "NC"]
    assert names(["GND", "RS485_A", "RS485_B"]) == ["GND", "A", "B"]
    assert names(["+3V3", "GND", "TX", "RX", "DIR"]) == ["+3V3", "GND", "TX", "RX", "DIR"]
    assert names(["GND", "MIC_P"]) == ["GND", "MIC_P"]
    assert names(["GND", "A"], ref="JP1") == []
    assert names(["GND", "A"], symbol="Connector:USB_C_Receptacle") == []


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("pitch", [5.08, 2.54])
def test_every_name_stands_nearest_to_its_own_pin(rotation, pitch):
    plan = header(RELAY, pitch)
    design = board(plan, Placement(x=18, y=15, rotation=rotation))
    done, hidden, lost = label(plan, design, MACHINE)
    marks = done.part("J1").marks
    assert [m.text for m in marks] == ["COM", "NO", "NC"] and not lost and not hidden
    for number, mark in zip(RELAY, marks, strict=True):
        near = min(design.board.pads, key=lambda p: math.dist((p.x, p.y), (mark.x, mark.y)))
        assert near.number == number and mark.size >= 1


def test_both_rows_of_a_double_header_are_named():
    nets = dict(zip("123456", ["A1", "B1", "A2", "B2", "A3", "B3"], strict=True))
    plan = header(nets, 2.54, rows=2, symbol="Connector_Generic:Conn_02x03_Odd_Even")
    marks = label(plan, board(plan, Placement(x=15, y=15)), MACHINE)[0].part("J1").marks
    assert {m.text for m in marks if m.y < 15} == {"A1", "A2", "A3"}
    assert {m.text for m in marks if m.y > 15} == {"B1", "B2", "B3"}


def test_names_without_room_are_told():
    plan = header(RELAY)
    done, _, lost = label(plan, board(plan, Placement(x=2, y=2), 14.2, 4), MACHINE)
    assert done.part("J1").marks == [] and lost == {"J1": ["1 (COM)", "2 (NO)", "3 (NC)"]}


def test_the_names_reach_the_board_file_and_move_with_the_part(tmp_path):
    plan = header(RELAY)
    done = label(plan, board(plan, Placement(x=15, y=15)), MACHINE)[0]
    write_kicad_pcb(done, tmp_path / "x.kicad_pcb")
    text = (tmp_path / "x.kicad_pcb").read_text()
    assert all(text.count(f'(fp_text user "{w}"') == 1 for w in ("COM", "NO", "NC"))
    frame = frames_of(done, lambda _: None)["J1"]
    moved = frame.marks_at(Placement(x=20, y=17))
    assert [(round(m.x - o.x, 3), round(m.y - o.y, 3)) for m, o in zip(moved, frame.marks, strict=True)] == [(5, 2)] * 3
