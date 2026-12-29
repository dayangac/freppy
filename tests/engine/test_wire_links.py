import pytest

from freppy.engine.builds import Builder
from freppy.engine.modules import Modules
from freppy.machine import get_machine
from freppy.models import (
    Board,
    Candidate,
    Design,
    Finding,
    Location,
    Net,
    Node,
    Pad,
    Part,
    Pin,
    Placement,
)
from freppy.route import route

MILL = get_machine("mill-1-64")


def link(ref, net):
    pins = [Pin(number=n, net=net) for n in "12"]
    return Part(ref=ref, value="wire link", pins=pins, joined=[["1", "2"]])


def gap(id_, net):
    return Finding(
        id=id_, rule="drc_unconnected_items", severity="error", title="Missing connection",
        detail="", locations=[Location(net=net)] * 2,
    )  # fmt: skip


def design(*parts):
    return Design(name="d", source="", format="kicad", parts=list(parts), nets=[])


async def judged(tmp_path, monkeypatch, board, *findings):
    monkeypatch.setattr(
        "freppy.engine.builds.export_and_check", lambda *_, **__: (list(findings), [])
    )
    builder = Builder.__new__(Builder)
    builder.modules = Modules()
    found = Candidate(id="c", legal=True, score=1, design=board, step="done")
    return await builder._drc(found, tmp_path / "b.kicad_pcb", MILL)


async def test_each_wire_link_explains_one_gap_of_its_net(tmp_path, monkeypatch):
    board = design(link("W1", "A"), link("W2", "A"), link("W3", "B"))
    problems, left = await judged(
        tmp_path, monkeypatch, board, gap("1", "A"), gap("2", "A"), gap("3", "B")
    )
    assert problems == [] and left == []


async def test_a_gap_that_no_link_closes_stays(tmp_path, monkeypatch):
    board = design(link("W1", "A"), Part(ref="R1", value="0R", pins=[Pin(number="1", net="C")]))
    problems, left = await judged(
        tmp_path, monkeypatch, board, gap("1", "A"), gap("2", "A"), gap("3", "C")
    )
    assert len(problems) == 2 and [f.id for f in left] == ["2", "3"]


def crossing(count=4):
    """Two headers wired in opposite order, so that one layer needs wire links."""
    parts, pads, nodes = [], [], {}
    for ref, x in (("J1", 3), ("J2", 17)):
        pins = []
        for i in range(count):
            net = f"N{i if ref == 'J1' else count - 1 - i}"
            pad = Pad(ref=ref, number=str(i + 1), net=net, x=x, y=6.19 + 2.54 * i, width=1.7, height=1.7,
                      shape="circle", layers=["F.Cu", "B.Cu"], drill=1.0)  # fmt: skip
            pads.append(pad)
            pins.append(Pin(number=pad.number, net=net))
            nodes.setdefault(net, []).append(Node(ref=ref, pin=pad.number))
        parts.append(Part(ref=ref, value="header", pins=pins, placement=Placement(x=x, y=10)))
    outline = [(0, 0), (20, 0), (20, 20), (0, 20)]
    return Design(
        name="crossing", source="", format="kicad", parts=parts,
        nets=[Net(name=n, nodes=found) for n, found in nodes.items()],
        board=Board(layers=["F.Cu", "B.Cu"], outline=[outline], pads=pads),
    )  # fmt: skip


@pytest.mark.skipif(not Modules().kicad(), reason="needs KiCad")
async def test_kicad_accepts_a_board_with_wire_links(tmp_path):
    result = route(crossing(), MILL, jumpers=True)
    links = [p for p in result.design.parts if p.value == "wire link"]
    assert result.complete and links
    builder = Builder.__new__(Builder)
    builder.modules = Modules()
    found = Candidate(id="c", legal=True, score=1, design=result.design, step="done")
    problems, _ = await builder._drc(found, tmp_path / "b.kicad_pcb", MILL)
    assert problems == []
    result.design.parts = [p for p in result.design.parts if p is not links[0]]
    problems, _ = await builder._drc(found, tmp_path / "less.kicad_pcb", MILL)
    assert len(problems) == 1
