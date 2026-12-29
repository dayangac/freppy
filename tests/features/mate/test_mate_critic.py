"""Circuits that do not work with the thing, or that nothing shows to work. None may get a plain yes."""

import mate_board
import pytest
from mate_board import HEADER, JST_SH, connector, design, pads, power, rest

from freppy.features.mate.compare import Bench, fit
from freppy.features.mate.things import typed
from freppy.models import Part, Pin

QWIIC = ["GND", "+3V3", "SDA", "SCL"]
VIA = ["GND", "VQ", "SDA", "SCL"]
ECHO = ["+5V", "TRIG", "ECHO", "GND"]
SERIAL = ["GND", None, "+5V", "RX", "TX", None]
OLED = ["+3V3", "GND", "SCL", "SDA"]


def part(ref, value, lib, *pins):
    made = [Pin(number=str(i + 1), name=n, net=x, etype=e) for i, (n, x, e) in enumerate(pins)]
    return Part(ref=ref, value=value, lib_id=lib, pins=made)


def two(ref, lib, a, b, names=("~", "~"), value=""):
    return part(ref, value, lib, (names[0], a, "passive"), (names[1], b, "passive"))


def usb(net="+5V"):
    return part(
        "J1", "USB_C", "Connector:USB_C", ("VBUS", net, "passive"), ("GND", "GND", "passive")
    )


def chip(value, lib, supplies, signals):
    pins = [(n, x, "power_in") for n, x in supplies] + [(n, x, "bidirectional") for n, x in signals]
    return part("U1", value, lib, *pins)


def ask(nets, thing, variant=None, chips=None, extra=(), fed=True, facts=None):
    small = thing == "qwiic"
    parts = [connector("J3", nets, JST_SH if small else HEADER), *(chips or rest()), *extra]
    have = {p.ref for p in parts}
    parts += [p for p in power() if fed and p.ref not in have]
    copper = pads("J3", nets, pitch=1.0 if small else 2.54, smd=small)
    return fit(Bench(design(parts, copper), facts or {}), "J3", thing, variant)


def texts(found, *states):
    return " ".join(r.text for r in found.tried[0].reasons if r.state in states)


PICO = [("GPIO0", "TRIG"), ("GPIO1", "ECHO")]


@pytest.mark.parametrize("wired", ["+3V3", None])
def test_echo_into_a_pico(wired):
    supplies = [("VSYS", "+5V"), ("3V3", wired), ("GND", "GND")]
    pico = chip("RaspberryPi_Pico", "MCU_Module:RaspberryPi_Pico", supplies, PICO)
    found = ask(ECHO, "hcsr04", chips=[pico])
    assert found.state == "no"
    assert "ECHO" in found.headline and "3.3 V" in found.headline


def test_echo_into_a_chip_whose_supply_has_no_number():
    supplies = [("VDD", "VDD_MCU"), ("GND", "GND")]
    esp = chip("ESP32-WROOM-32", "RF_Module:ESP32-WROOM-32", supplies, PICO)
    found = ask(ECHO, "hcsr04", chips=[esp], extra=[usb()])
    assert found.state == "unknown"
    assert "At which voltage U1 runs is not known" in texts(found, "open")


def test_a_module_that_only_gets_3v3_has_a_known_level():
    supplies = [("3V3", "+3V3"), ("GND", "GND"), ("5V", None), ("THERMAL", None)]
    xiao = chip("XIAO", "fab:XIAO", supplies, [("D4", "SDA"), ("D5", "SCL")])
    assert ask(QWIIC, "qwiic", "qwiic", chips=[xiao]).state == "yes"


def test_a_cable_that_gives_5_v_may_send_5_v():
    found = ask(SERIAL, typed("GND, CTS, VCC 5V, TXD, RXD, RTS", gives=True))
    assert found.state == "unknown"
    assert "may give 5 V to U1" in texts(found, "open")


@pytest.mark.parametrize(("thing", "variant"), [("oled", "i2c"), ("bme280", "four")])
def test_pull_ups_above_the_supply_of_the_thing(thing, variant):
    chips = rest()
    for pull in chips[1:]:
        pull.pins[1].net = "+5V"
    found = ask(OLED, thing, variant, chips=chips)
    assert found.state == "unknown"
    assert "R1 pulls SCL up to +5V" in texts(found, "open")


@pytest.mark.parametrize(
    "between",
    [
        two("JP1", "Jumper:SolderJumper_2_Open", "VQ", "+3V3"),
        two("D1", "Device:D_Schottky", "+3V3", "VQ", ("K", "A"), "1N5819"),
    ],
)
def test_a_supply_that_never_arrives(between):
    found = ask(VIA, "qwiic", "qwiic", extra=[between])
    assert found.state == "no"
    assert "gets no supply" in found.headline and between.ref in found.headline


@pytest.mark.parametrize(
    ("between", "says"),
    [
        (two("D1", "Device:D", "VQ", "+3V3", ("K", "A"), "1N4148"), "takes some of the 3.3 V"),
        (two("SW1", "Switch:SW_SPST", "VQ", "+3V3"), "only while switch SW1 is on"),
    ],
)
def test_a_supply_with_a_condition_is_a_note(between, says):
    found = ask(VIA, "qwiic", "qwiic", extra=[between])
    assert found.state == "yes"
    assert says in texts(found, "note")


@pytest.mark.parametrize("ground", ["GND_ISO", "AGND"])
def test_a_ground_that_the_chip_does_not_share(ground):
    nets = [ground, *QWIIC[1:]]
    found = ask(nets, "qwiic", "qwiic")
    assert found.state == "unknown"
    assert f"J3 pin 1 is {ground}" in texts(found, "open")
    tie = two("NT1", "Device:NetTie_2", ground, "GND")
    assert ask(nets, "qwiic", "qwiic", extra=[tie]).state == "yes"


def test_a_job_known_only_from_the_net_name_is_said(monkeypatch):
    monkeypatch.setattr("freppy.features.mate.compare.listed", lambda *_: [])
    monkeypatch.setitem(mate_board.SIGNALS, "PB6", "SDA")
    monkeypatch.setitem(mate_board.SIGNALS, "PB7", "SCL")
    found = ask(QWIIC, "qwiic", "qwiic", chips=rest())
    assert "Only the name of the net SDA" in texts(found, "note")


def test_a_supply_that_nothing_feeds_is_not_a_fit():
    nets = ["GND", "+5V", "PWM1"]
    found = ask(nets, "servo", "ground", fed=False)
    assert found.state == "unknown"
    assert "what feeds +5V" in found.headline
    assert ask(nets, "servo", "ground", extra=[usb()]).state == "yes"


def test_every_pin_of_a_fit_has_its_reason():
    found = ask(QWIIC, "qwiic", "qwiic")
    assert found.state == "yes"
    assert all(p.why for p in found.tried[0].pairs)


def test_a_pin_without_a_reason_is_named(monkeypatch):
    from freppy.features.mate.compare import Held

    monkeypatch.setattr(Held, "levels", lambda *_: None)
    found = ask(QWIIC, "qwiic", "qwiic")
    assert found.state == "unknown"
    assert "level of pin 3 (SDA)" in texts(found, "open")


def test_supply_only_on_a_chip_pin_with_an_unnamed_net():
    maker = part("U2", "X", "x:X", ("VDD", "Net-(U2-VDD)", "power_in"), ("GND", "GND", "power_in"))
    nets = ["GND", "Net-(U2-VDD)", "SDA", "SCL"]
    thing = typed("GND, VCC 3.3V, SDA, SCL", gives=True)
    assert ask(nets, thing, extra=[maker]).state == "unknown"


def test_a_cable_that_feeds_a_net_with_a_usb_plug_is_said():
    thing = typed("GND, CTS, VCC 5V, TXD, RXD, RTS", gives=True)
    found = ask(SERIAL, thing, chips=rest("+5V"), extra=[usb()])
    assert found.state == "yes"
    assert "Both J1 and pin 3 feed +5V" in texts(found, "note")
