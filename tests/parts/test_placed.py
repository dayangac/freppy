from __future__ import annotations

import pytest

from freppy.models import Board, Design, Pad, Part, Pin, Placement
from freppy.parts import PartError, load_part
from freppy.parts.placed import shape_of


def design(side="top", rotation=90.0):
    pads = [
        Pad(ref="U1", number="1", net="A", x=10, y=22, width=1, height=0.5, rotation=rotation,
            layers=["F.Cu" if side == "top" else "B.Cu"]),
        Pad(ref="U1", number="2", x=10, y=18, width=1, height=0.5, rotation=rotation,
            layers=["F.Cu" if side == "top" else "B.Cu"]),
        Pad(ref="R1", number="1", x=0, y=0, width=1, height=1, layers=["F.Cu"]),
    ]  # fmt: skip
    part = Part(ref="U1", mpn="X1", pins=[Pin(number="1", name="VCC"), Pin(number="2")],
                placement=Placement(x=10, y=20, rotation=rotation, side=side))  # fmt: skip
    return Design(name="d", format="kicad", source="d", parts=[part], board=Board(pads=pads))


def test_part_returns_to_its_own_frame():
    part = shape_of(design(), "U1", "s")
    assert [(p.number, p.x, p.y, p.rotation) for p in part.pads] == [("1", -2, 0, 0), ("2", 2, 0, 0)]
    assert part.pin_names == {"1": "VCC"} and part.mpn == "X1"
    assert part.pads[0].net is None


def test_bottom_part_is_mirrored_to_the_front():
    d = design("bottom", 0.0)
    d.board.pads[0].polygons = [[(0, 0), (1, 0), (1, 1)]]
    part = shape_of(d, "U1", "s")
    assert (part.pads[0].x, part.pads[0].y) == (0, -2)
    assert part.pads[0].polygons == [[(0, 0), (1, 0), (1, -1)]]
    assert part.pads[0].layers == ["F.Cu"]
    assert any("mirrored" in w for w in part.warnings)


def test_component_must_be_named_and_exist():
    with pytest.raises(PartError, match="choose one"):
        shape_of(design(), None, "s")
    with pytest.raises(PartError, match="no component"):
        shape_of(design(), "U9", "s")


def test_circuit_json_component(tmp_path):
    path = tmp_path / "circuit.json"
    path.write_text(
        """[
      {"type": "source_component", "source_component_id": "s1", "name": "R1",
       "ftype": "simple_resistor"},
      {"type": "source_port", "source_port_id": "p1", "source_component_id": "s1",
       "pin_number": 1, "name": "pin1"},
      {"type": "pcb_component", "pcb_component_id": "c1", "source_component_id": "s1",
       "center": {"x": 5, "y": 3}, "rotation": 90, "layer": "top", "width": 1, "height": 1},
      {"type": "pcb_port", "pcb_port_id": "q1", "source_port_id": "p1", "pcb_component_id": "c1",
       "x": 5, "y": 4, "layers": ["top"]},
      {"type": "pcb_smtpad", "pcb_smtpad_id": "a1", "pcb_component_id": "c1", "pcb_port_id": "q1",
       "shape": "rect", "x": 5, "y": 4, "width": 0.5, "height": 0.8, "layer": "top"},
      {"type": "pcb_board", "center": {"x": 0, "y": 0}, "width": 20, "height": 20}
    ]"""
    )
    part = load_part(f"{path}#R1")
    [p] = part.pads
    # The pad sits 1 mm above the centre of a part turned a quarter counter-clockwise.
    assert (p.number, p.x, p.y) == ("1", 1, 0)
    assert (p.width, p.height, p.rotation) == (0.5, 0.8, 270)
