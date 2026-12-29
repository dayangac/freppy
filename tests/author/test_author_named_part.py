import author_fakes as f
import pytest

from freppy.author import build
from freppy.author.circuit import missing_named
from freppy.author.schemas import PartNeed
from freppy.author.toolkit import Toolkit
from freppy.review import FakeWorker


def need(value, ref="U2", role="light sensor", queries=None):
    return PartNeed(ref=ref, role=role, value=value, symbol_queries=queries or [value], footprint_queries=[])


async def test_a_chip_that_the_user_named_and_the_library_lacks_stops_before_more_money_is_spent():
    parts = [*f.SPEC["parts"], f.need("U2", "XY1750FVI", "light sensor")]
    worker = FakeWorker(f.replies(spec=f.SPEC | {"parts": parts}))
    text = f"{f.SPEC_TEXT}, with an XY1750 light sensor"
    found = await build(text, f.MACHINE, worker, toolkit=f.toolkit(), jobs=1)
    assert not found[0].legal and [c.label for c in worker.calls] == ["author.spec"]
    [said] = [x for x in found[0].findings if x.rule == "author.parts"]
    assert "XY1750FVI" in said.title and "or similar" in said.detail


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("XY1750FVI", "a board with a light sensor"),
        ("XY1750FVI", "an XY1750 or a similar light sensor"),
        ("XY1750FVI", "a light sensor such as the XY1750"),
        ("XY1750FVI", "I would like something like an XY1750"),
        ("74HC595", "eight LEDs on a 74HC595"),
        ("SN74HC595N", "eight LEDs on an SN74HC595N"),
        ("LM35DZ", "a thermometer with an LM35DZ"),
        ("LM358N", "an LM358N as buffer"),
        ("CD4017BE", "a running light with a CD4017BE"),
        ("MAX3485ESA", "a MAX3485 for RS-485"),
        ("ATtiny85-20P", "There is an ATtiny85"),
    ],
)
def test_what_the_library_has_or_the_user_left_open_does_not_stop(value, text):
    assert missing_named(Toolkit(), [need(value)], text) is None


def test_a_module_on_a_header_needs_no_library_part():
    module = need("XY1750", queries=["Conn_01x05"])
    assert missing_named(Toolkit(), [module], "an XY1750 module on a header") is None


def test_the_real_library_lacks_this_sensor_and_the_reason_names_others():
    gone = missing_named(Toolkit(), [need("BH1750FVI", role="ambient light sensor")], "a BH1750 light sensor")
    assert gone.rule == "author.parts" and "BH1750FVI" in gone.title and "Sensor" not in gone.title
    assert "for example" in gone.detail
