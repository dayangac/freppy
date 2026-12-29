import pytest
from pydantic import ValidationError

from freppy.models import Design, Finding, Net, Node, Pad, Part, Pin


def design():
    return Design(
        name="d", format="kicad", source="d.kicad_sch",
        parts=[Part(ref="R1", pins=[Pin(number="1", net="VCC")])],
        nets=[Net(name="VCC", nodes=[Node(ref="R1", pin="1")])],
    )


def test_round_trip():
    d = design()
    assert Design.model_validate_json(d.model_dump_json()) == d


def test_lookup():
    d = design()
    assert d.part("R1").pin("1").net == "VCC"
    assert d.part("R9") is None
    assert d.net("VCC").nodes[0].ref == "R1"


def test_rejects_unknown_fields_and_bad_confidence():
    with pytest.raises(ValidationError):
        Part(ref="R1", colour="red")
    with pytest.raises(ValidationError):
        Finding(id="1", rule="r", severity="error", title="t", detail="d", confidence=2)


def test_simple_pad_keeps_defaults():
    p = Pad(ref="R1", number="1", x=0, y=0, width=1, height=1)
    assert p.plated and p.polygons == [] and p.drill_offset == (0, 0)
    assert Pad.model_validate_json(p.model_dump_json()) == p
