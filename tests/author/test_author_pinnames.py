import author_fakes as f
import pytest

from freppy.author import build
from freppy.author.build import _doubts
from freppy.author.circuit import _take, swapped_contacts
from freppy.author.pinnames import pin_names
from freppy.author.plan import Plan, describe
from freppy.author.schemas import PartNeed, Pick
from freppy.author.symbols import SymbolHit, load_symbol, sources
from freppy.author.toolkit import Toolkit
from freppy.machine import get_machine
from freppy.models import Cite, PartFacts
from freppy.review import FakeWorker

OMRON = "Relay_THT:Relay_SPDT_Omron-G5LE-1"
# The nets of a board that was built and called passed although NO and NC were swapped.
BUILT = {"K1_COM": "1", "K1_NC": "3", "K1_NO": "4", "+5V": "5", "COIL1": "2"}


def relay(symbol="Relay:G5LE-1", footprint=OMRON):
    need = PartNeed(ref="K1", role="relay", value="G5LE-1", symbol_queries=["x"], footprint_queries=[])
    pick = Pick(ref="K1", symbol=0, footprint=0, reason="", symbol_queries=[], footprint_queries=[])
    hit = SymbolHit(source=symbol, name=symbol, description="")
    part, problem, _ = _take(Toolkit(), get_machine("generic-fab"), need, pick, [hit], [(footprint, {})])
    assert part, problem
    return part


def wired(nets, part=None):
    return Plan(title="t", parts=[part or relay()], nets={n: [("K1", p)] for n, p in nets.items()})


def test_the_drawing_names_the_contacts_of_the_relay():
    names, unknown = pin_names("Relay:G5LE-1")
    assert (names["1"], names["3"], names["4"]) == ("COM", "NO", "NC") and unknown == []
    assert names["2"].startswith("COIL") and names["5"].startswith("COIL")
    assert describe(wired(BUILT))["parts"][0]["pins"]["4"].startswith("NC")


NAMED = [
    ("Relay_SPDT", {"11": "COM", "12": "NC", "14": "NO"}),
    ("FINDER-32.21-x000", {"11": "COM", "12": "NC", "14": "NO"}),
    ("FINDER-34.51", {"11": "COM", "12": "NC", "14": "NO"}),
    ("FINDER-40.11", {"11": "COM", "12": "NC", "14": "NO"}),
    ("Relay_DPDT", {"11": "COM1", "12": "NC1", "14": "NO1", "21": "COM2", "22": "NC2", "24": "NO2"}),
    ("FINDER-30.22", {"11": "COM1", "12": "NC1", "14": "NO1", "21": "COM2", "22": "NC2", "24": "NO2"}),
    ("FINDER-40.52", {"11": "COM1", "12": "NC1", "14": "NO1", "21": "COM2", "22": "NC2", "24": "NO2"}),
    ("RT42xAxx", {"11": "COM1", "12": "NC1", "14": "NO1", "21": "COM2", "22": "NC2", "24": "NO2"}),
    ("RT42xxxx", {"11": "COM1", "12": "NC1", "14": "NO1", "21": "COM2", "22": "NC2", "24": "NO2"}),
]


def test_no_relay_with_standard_numbers_gets_a_wrong_name_from_a_drawing():
    right = 0
    for source in sources():
        truth = {p: n for p, n in pin_names(source)[0].items()} if source.startswith("Relay:") else {}
        if "A1" in truth:
            drawn, _ = pin_names(source, by_drawing_only=True)
            assert drawn == {} or drawn == truth, source
            right += bool(drawn)
    assert right >= 10


@pytest.mark.parametrize(("name", "truth"), NAMED)
def test_a_relay_with_standard_numbers_is_read_right_from_the_drawing_of_the_others(name, truth):
    drawn, _ = pin_names(f"Relay:{name}", by_drawing_only=True)
    assert {n: drawn.get(n) for n in truth} == truth


@pytest.mark.parametrize(
    ("source", "names"),
    [
        ("Relay:SANYOU_SRD_Form_C", {"1": "COM", "3": "NO", "4": "NC"}),
        ("74xx:74LS00", {"1": "IN1_A", "3": "OUT_A", "8": "OUT_C"}),
        ("Amplifier_Operational:LM358", {"1": "OUT_A", "7": "OUT_B"}),
        ("Device:R_Potentiometer", {"2": "WIPER"}),
        ("Device:Crystal_GND24", {"1": "X1", "3": "X2"}),
        ("Diode_Bridge:DF005S", {"3": "AC1", "4": "AC2"}),
        ("Switch:SW_SPDT", {"2": "COM"}),
        ("Switch:SW_SP3T", {"3": "COM", "4": "THROW4"}),
    ],
)
def test_what_the_symbol_itself_proves_is_named(source, names):
    found, unknown = pin_names(source)
    assert {n: found.get(n) for n in names} == names and unknown == []


@pytest.mark.parametrize(
    ("source", "unknown"),
    [
        ("Isolator:PC817", ["1", "2", "3", "4"]),
        ("74xx:7454", None),
        ("Analog_Switch:CD4066BE", None),
        ("Filter:Choke_CommonMode_FerriteCore_1234", ["1", "2", "3", "4"]),
    ],
)
def test_what_nothing_proves_stays_unknown(source, unknown):
    found = pin_names(source)[1]
    assert sorted(found) == unknown if unknown else found


@pytest.mark.parametrize("source", ["Connector:Conn_01x04_Pin", "Connector_Generic:Conn_01x04", "Device:R",
                                    "MCU_Microchip_ATtiny:ATtiny85-20P", "Lib:MCU"])  # fmt: skip
def test_connectors_and_named_parts_are_never_unknown(source):
    assert pin_names(source)[1] == []


def test_swapped_contacts_send_the_netlist_back():
    [no, nc] = sorted(swapped_contacts(wired(BUILT)), key=lambda x: x.title, reverse=True)
    assert no.severity == "error" and "K1.4" in no.title and "NC" in no.title and "K1.3" in nc.title
    assert swapped_contacts(wired(BUILT | {"K1_NC": "4", "K1_NO": "3"})) == []


def test_a_contact_that_feeds_another_relay_is_no_swap():
    plan = wired(BUILT | {"K1_NC": "4", "K1_NO": "3"})
    other = relay().model_copy(update={"ref": "K2"})
    nets = plan.nets | {"K1_NO": [("K1", "3"), ("K2", "1")]}
    assert swapped_contacts(plan.model_copy(update={"parts": [*plan.parts, other], "nets": nets})) == []


def test_unknown_pins_are_a_warning_unless_the_datasheet_names_them():
    part = relay().model_copy(update={"unnamed": ["3", "4"]})
    [said] = _doubts(wired(BUILT, part))
    assert said.rule == "author.unnamed-pins" and said.severity == "warning"
    assert "3 and 4 of K1" in said.title
    cite = Cite(source="x", page=1, quote="q")
    fact = PartFacts(mpn="X", source="x", pins=[{"number": n, "name": "N", "function": "", "cite": cite} for n in "34"])
    assert _doubts(wired(BUILT, part).model_copy(update={"facts": {"K1": fact}})) == []


def led_unnamed(source):
    return ({}, ["1", "2"]) if source == "Lib:LED" else ({}, [])


async def test_a_part_with_named_pins_is_asked_for_once_and_then_the_choice_stands():
    tools = f.toolkit(pin_names=led_unnamed)
    worker = FakeWorker(f.replies())
    found = await build(f.SPEC_TEXT, f.MACHINE, worker, toolkit=tools, jobs=1)
    asked = [c.prompt for c in worker.calls if c.label == "author.parts"]
    assert len(asked) == 2 and "does not say what its pins 1 and 2 are" in asked[1]
    assert "pins 1 and 2 have no known function" in asked[0]
    assert found[0].legal and any(x.rule == "author.unnamed-pins" for x in found[0].findings)


def test_the_symbol_still_loads_as_before():
    assert {p.number for p in load_symbol("Relay:G5LE-1").pins} == set("12345")
