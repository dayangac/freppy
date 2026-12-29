import author_fakes as f

from freppy.author import build
from freppy.author.assumed import corrections
from freppy.author.plan import Plan, PlanPart
from freppy.author.schemas import PartNeed
from freppy.models import PartShape
from freppy.review import FakeWorker


def need(ref, value, footprint="R_0603_1608Metric"):
    return PartNeed(ref=ref, role="part", value=value, symbol_queries=["R"], footprint_queries=[footprint])


def plan(*parts, **more):
    made = [
        PlanPart(ref=r, value=v, role="part", source=s, shape=PartShape(name=s, pads=[], source=s))
        for r, v, s in parts
    ]
    return Plan(title="t", parts=made, **more)


SMALL = "Resistor_SMD:R_0603_1608Metric"


def test_a_value_that_changed_later_is_said_beside_the_old_assumption():
    said = corrections(
        ["Bias resistors of 680 ohm pull A up.", "The board has no regulator."],
        [need("R2", "680"), need("R3", "680")],
        plan(("R2", "330", SMALL), ("R3", "330", SMALL)), f.MACHINE,
    )  # fmt: skip
    assert list(said) == [0]
    assert "R2 and R3" in said[0] and "330" in said[0] and "680" in said[0]


def test_another_part_number_and_another_footprint_are_said():
    said = corrections(
        ["Relays are Songle SRD-05VDC-SL-C type.", "The trimmer is a 3296-style type, 100 k."],
        [need("K1", "SRD-05VDC-SL-C", "Relay"), need("RV1", "100k", "Potentiometer_Bourns_3296W_Vertical")],
        plan(("K1", "Schrack RT1", "Relay_THT:RT1"), ("RV1", "100k", "P:Potentiometer_Bourns_3214W_Vertical")),
        f.MACHINE,
    )  # fmt: skip
    assert "Schrack RT1" in said[0] and "3214W" in said[1]


def test_a_track_width_is_never_the_models_to_promise():
    said = corrections(
        ["Contact tracks are drawn about 2 mm wide to carry 3 A."], [],
        plan(currents={"OUT": 3.0}, nets={"OUT": []}), f.MACHINE,
    )  # fmt: skip
    assert "OUT" in said[0] and "2 mm" not in said[0]


def test_what_still_holds_is_left_alone():
    said = corrections(
        ["Pull-ups are 4.7 kΩ 0603.", "A 100 nF capacitor.", "The chip is a MAX3485.", "It is 680 mm away.",
         "Terminals have 5.08 mm pitch."],
        [need("R1", "4.7k"), need("C1", "100nF"), need("U1", "MAX3485", "SO8"), need("R2", "680")],
        plan(("R1", "4.7k", SMALL), ("C1", "100nF", SMALL), ("U1", "MAX3485ESA", "SO8"), ("R2", "330", SMALL)),
        f.MACHINE,
    )  # fmt: skip
    assert said == {}


async def test_the_build_reports_the_change_in_its_findings_and_its_events():
    parts = [f.need("R1", "Lib:R") | {"value": "680"} if p["ref"] == "R1" else p for p in f.SPEC["parts"]]
    spec = f.SPEC | {"parts": parts, "assumptions": ["The LED resistor is 680 ohm", "5 V supply"]}
    worker = FakeWorker(f.replies(spec=spec, netlist=f.netlist(values=[{"ref": "R1", "value": "330"}])))
    events = []
    found = await build(f.SPEC_TEXT, f.MACHINE, worker, toolkit=f.toolkit(), jobs=1, on_event=events.append)
    said = [x for x in found[0].findings if x.rule == "author.assumption"]
    assert not any(x.title == "The LED resistor is 680 ohm" for x in said)
    assert any("330" in x.title and "680 ohm" in x.detail for x in said)
    assert any(x.title == "5 V supply" for x in said)
    [event] = [e for e in events if e["type"] == "assumptions"]
    assert len(event["changed"]) == 1 and "330" in event["changed"][0]
    assert event["assumptions"][1] == "5 V supply" and "330" in event["assumptions"][0]
