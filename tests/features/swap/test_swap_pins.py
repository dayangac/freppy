import pytest

from freppy.features.swap.pins import by_job, key_of
from freppy.models import Pin


def pins(*rows, nets=()):
    nets = dict(nets)
    return [Pin(number=n, name=name, etype=e, net=nets.get(n)) for n, name, e in rows]


REG = pins(("1", "GND", "power_in"), ("2", "VO", "power_out"), ("3", "VI", "power_in"),
           nets={"1": "GND", "2": "+3V3", "3": "+5V"})  # fmt: skip
USED = {"GND", "+3V3", "+5V"}


def test_another_pin_order_is_followed_by_name():
    met = by_job(
        REG, pins(("1", "GND", "power_in"), ("2", "VI", "power_in"), ("3", "VO", "power_out")), USED
    )
    assert met.nets == {"1": "GND", "2": "+5V", "3": "+3V3"}
    assert met.whole and not met.faults


def test_a_bar_over_a_name_is_not_ignored():
    assert key_of(Pin(number="1", name="~{EN}")) != key_of(Pin(number="1", name="EN"))
    assert key_of(Pin(number="1", name="~{SHDN}")) == key_of(Pin(number="1", name="EN"))
    assert key_of(Pin(number="4", name="4")) == ""


def test_an_adjust_pin_is_not_ground():
    met = by_job(
        REG, pins(("1", "ADJ", "input"), ("2", "VO", "power_out"), ("3", "VI", "power_in")), USED
    )
    assert met.nets["1"] is None and not met.whole
    assert any(net == "GND" for *_, net in met.faults)


def test_a_new_input_that_nothing_drives_settles_it():
    new = [*REG, Pin(number="4", name="FB", etype="input")]
    met = by_job(REG, new, USED)
    assert [(n, bad) for n, _, bad, _ in met.faults] == [("4", True)]


def test_an_enable_that_was_always_on_may_go():
    old = [*REG, Pin(number="4", name="EN", etype="input", net="+5V")]
    met = by_job(old, REG, USED)
    assert met.whole and met.said and not met.faults
    old[-1] = Pin(number="4", name="EN", etype="input", net="SWITCH")
    met = by_job(old, REG, {*USED, "SWITCH"})
    assert [bad for _, _, bad, _ in met.faults] == [True]


AMP = [
    ("1", "", "output"),
    ("2", "-", "input"),
    ("3", "+", "input"),
    ("5", "+", "input"),
    ("6", "-", "input"),
    ("7", "", "output"),
]


def test_two_halves_of_a_chip_are_not_mixed_up():
    nets = {n: f"N{n}" for n, *_ in AMP}
    old, new, used = pins(*AMP, nets=nets), pins(*AMP), set(nets.values())
    halves = {"1": "1", "2": "1", "3": "1", "5": "2", "6": "2", "7": "2"}
    assert by_job(old, new, used, (halves, halves)).nets == nets
    crossed = halves | {"2": "2", "6": "1"}
    met = by_job(old, new, used, (halves, crossed))
    assert not met.whole and met.faults
    assert not by_job(old, new, used).whole


def test_pins_without_names_never_settle_that_a_job_is_lost():
    met = by_job(REG, [Pin(number=n) for n in "123"], USED)
    assert not met.whole
    assert not any(bad for _, _, bad, _ in met.faults)


@pytest.mark.parametrize("name", ["SO/IO1", "DO/IO1"])
def test_names_that_share_a_part_are_told(name):
    old = pins(("2", "SO/IO1", "output"), nets={"2": "MISO"})
    met = by_job(old, pins(("2", name, "output")), {"MISO"})
    assert met.nets["2"] == "MISO"
    assert bool(met.notes) == (name != "SO/IO1")
