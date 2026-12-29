import pytest
from mate_board import HEADER, connector, design, pads, rest
from test_mate_critic import ECHO, QWIIC, SERIAL, ask, chip, part, texts, two, usb

from freppy.features.mate.compare import Bench, fit
from freppy.features.mate.things import UNO_AT, typed
from freppy.features.mate.words import NOT_COMPARED, report
from freppy.models import PartFacts, PinFact

SIDE = ["GND", "+3V3_S", "SDA", "SCL"]
SENSOR = part(
    "U5", "TMP102", "Sensor:TMP102", ("VDD", "+3V3_S", "power_in"), ("GND", "GND", "power_in"),
    ("SDA", "SDA", "bidirectional"), ("SCL", "SCL", "input"),
)  # fmt: skip
OPEN, SHUT = "Jumper:SolderJumper_2_Open", "Jumper:SolderJumper_2_Bridged"


def test_a_chip_that_runs_from_a_net_does_not_feed_it():
    found = ask(SIDE, "qwiic", "qwiic", extra=[SENSOR])
    assert found.state == "unknown"
    assert "what feeds +3V3_S" in texts(found, "open")


@pytest.mark.parametrize(
    ("link", "says"),
    [
        (two("JP1", OPEN, "+3V3_S", "+3V3"), "gets no supply"),
        (two("D1", "Device:D_Schottky", "+3V3", "+3V3_S", ("K", "A"), "1N5819"), "gets no supply"),
        (two("JP1", SHUT, "+3V3_S", "+5V"), "jumper JP1 joins it to +5V"),
        (two("D1", "Device:D", "+3V3_S", "+5V", ("K", "A"), "1N4148"), "+5V"),
    ],
)
def test_the_way_to_the_source_is_followed(link, says):
    found = ask(SIDE, "qwiic", "qwiic", extra=[SENSOR, link])
    assert found.state == "no"
    assert says in texts(found, "bad")


def test_a_closed_way_to_the_right_source_is_good():
    link = two("JP1", SHUT, "+3V3_S", "+3V3")
    assert ask(SIDE, "qwiic", "qwiic", extra=[SENSOR, link]).state == "yes"


def test_a_regulator_of_another_voltage_than_the_name():
    ldo = part("U9", "AMS1117-5.0", "Regulator_Linear:AMS1117-5.0", ("GND", "GND", "power_in"), ("VO", "+3V3", "power_out"), ("VI", "+12V", "power_in"))  # fmt: skip
    found = ask(QWIIC, "qwiic", "qwiic", extra=[ldo, usb("+12V")])
    assert found.state == "no"
    assert "U9 makes 5 V" in texts(found, "bad")


def test_a_regulator_without_an_input():
    def ldo(net):
        return part("U9", "AMS1117-3.3", "Regulator_Linear:AMS1117-3.3", ("GND", "GND", "power_in"), ("VO", "+3V3", "power_out"), ("VI", net, "power_in"))  # fmt: skip

    found = ask(QWIIC, "qwiic", "qwiic", extra=[ldo("VRAW")])
    assert found.state == "unknown"
    assert "what feeds U9" in texts(found, "open")
    blocked = ask(QWIIC, "qwiic", "qwiic", extra=[ldo("VRAW"), two("JP1", OPEN, "VRAW", "+5V")])
    assert blocked.state == "no"
    plain = connector("J8", ["VRAW", "GND"])
    found = ask(QWIIC, "qwiic", "qwiic", extra=[ldo("VRAW"), plain])
    assert found.state == "yes"
    assert "J8" in texts(found, "note")


def test_a_plain_connector_or_a_usb_host_socket_is_no_source():
    other = connector("J8", ["+3V3_S", "GND"])
    assert ask(SIDE, "qwiic", "qwiic", extra=[SENSOR, other]).state == "unknown"
    host = part("J8", "USB_A", "Connector:USB_A", ("VBUS", "+5V_H", "passive"), ("GND", "GND", "passive"))  # fmt: skip
    assert ask(["GND", "+5V_H", "PWM1"], "servo", "ground", extra=[host]).state == "unknown"


def test_a_jumper_that_chooses_between_two_supplies():
    choose = [
        two("JP1", "Jumper:Jumper_2", "VQ", "+3V3"),
        two("JP2", "Jumper:Jumper_2", "VQ", "+5V"),
    ]
    found = ask(["GND", "VQ", "SDA", "SCL"], "qwiic", "qwiic", extra=choose)
    assert found.state == "unknown"
    assert "5 V" in texts(found, "open")


def test_a_module_that_makes_its_own_3v3():
    xiao = chip("XIAO", "fab:Module_XIAO", [("3V3", "+3V3"), ("GND", "GND"), ("5V", None)], [("D4", "SDA"), ("D5", "SCL")])  # fmt: skip
    found = ask(QWIIC, "qwiic", "qwiic", chips=[xiao], fed=False)
    assert found.state == "yes"
    assert "U1" in texts(found, "note")


def tolerance(text, function="GPIO"):
    pin = next(p for p in rest()[0].pins if p.net == "ECHO")
    fact = PinFact(number=pin.number, name=pin.name, function=function, requirement=text)
    return {"U1": PartFacts(mpn="X", source="x", pins=[fact])}


@pytest.mark.parametrize(
    "text",
    [
        "This pin is not 5 V tolerant", "Not 5V-tolerant when used as ADC input", "No 5 V tolerance", "non-5V tolerant",
        "5 V tolerant if VDD is present", "5 V tolerant except in analog mode", "5V tolerant only as input", "5 V tolerant unless the pull-up is on",
        "5 V tolerant while VDD is on", "PA9 is 5 V tolerant", "pin 7 is 5 V tolerant", "The other pins are 5 V tolerant",
        "5 V tolerant. This does not hold for the ADC.", "3.5 V tolerant", "15 V tolerant", "isn't 5 V tolerant",
    ],
)  # fmt: skip
def test_a_limited_tolerance_is_none(text):
    assert ask(ECHO, "hcsr04", facts=tolerance(text)).state != "yes"


@pytest.mark.parametrize(
    "text", ["5 V tolerant", "PA10 is 5 V tolerant", "5V-tolerant I/O", "Tolerates 5 V"]
)
def test_a_plain_tolerance_counts(text):
    assert ask(ECHO, "hcsr04", facts=tolerance(text)).state == "yes"


def test_five_volt_tolerant_is_not_twelve_volt_tolerant():
    thing = typed("VCC 5V, TRIG, ECHO 12V, GND")
    assert ask(ECHO, thing, facts=tolerance("5 V tolerant")).state != "yes"


NETS = {
    "power": [None, None, None, "+3V3", "+5V", "GND", "GND", None], "analog": ["AIN0", None, None, None, "SDA", "SCL"],
    "high": [None, None, None, "GND", *[None] * 6], "low": [None] * 8,
}  # fmt: skip


def shield(ask_for, move=None, mirror=False, only=tuple(NETS)):
    adc = part(
        "U1", "ADS1115", "Analog_ADC:ADS1115", ("VDD", "+5V", "power_in"), ("GND", "GND", "power_in"),
        ("SDA", "SDA", "bidirectional"), ("SCL", "SCL", "input"), ("AIN0", "AIN0", "input"),
    )  # fmt: skip
    parts, copper = [adc], []
    for name in only:
        x, y = UNO_AT[name]
        dx, dy = (move or {}).get(name, (0, 0))
        x, y = x + dx, y + dy
        parts.append(connector(f"J_{name}", NETS[name]))
        copper += pads(
            f"J_{name}",
            NETS[name],
            at=(100 + (-x if mirror else x), 50 + y),
            angle=180 if mirror else 0,
        )
    return fit(Bench(design(parts, copper), {}), f"J_{ask_for}", "uno")


@pytest.mark.parametrize("name", list(NETS))
def test_every_socket_of_a_shield_has_its_place(name):
    right = shield(name)
    assert right.state == "yes"
    assert "only the pins of" in texts(right, "note")
    assert shield(name, mirror=True).state == "no"
    for moved in NETS:
        assert shield(name, {moved: (5.08, 0)}).state == "no"
    assert shield(name, {"low": (0, -5.08), "high": (0, -5.08)}).state == "no"


def test_a_missing_socket_is_not_known():
    found = shield("power", only=("power", "analog", "high"))
    assert found.state == "unknown"
    assert "digital, 8 pins" in found.headline
    assert shield("power", only=("power",)).state == "unknown"


def test_a_raspberry_pi_hole_off_its_place():
    from mate_board import board
    from test_mate import PI_NETS

    from freppy.features.mate.place import moved
    from freppy.features.mate.things import PI_HOLES
    from freppy.models import Pad

    def held(off):
        made = board(PI_NETS, rows=2, side="bottom")
        for i, spot in enumerate(PI_HOLES):
            x, y = moved(spot, (20, 20), (1, 0))
            made.board.pads.append(
                Pad(ref=f"H{i}", number="", x=x + off * (i == 1), y=y, width=2.7, height=2.7, drill=2.7, plated=False)
            )  # fmt: skip
        return fit(Bench(made, {}), "J3", "pi")

    assert held(0).state == "yes"
    assert held(2).state == "no"
    bare = fit(Bench(board(PI_NETS, rows=2, side="bottom"), {}), "J3", "pi")
    assert "mounting holes" in texts(bare, "note")


def test_the_answer_promises_nothing(monkeypatch):
    monkeypatch.setattr("freppy.features.mate.compare.listed", lambda *_: [])
    found = ask(QWIIC, "qwiic", "qwiic")
    assert found.headline == "No fault found."
    lines = report(found).splitlines()
    assert "no fault found" in lines[0].lower()
    assert "it fits" not in report(found).lower()
    text = "\n".join(lines)
    assert (
        NOT_COMPARED == "Not compared: height, outline, current. Try it with a current limit first."
    )
    for pair in found.tried[0].pairs:
        assert pair.why and any(pair.net in x and pair.why in x for x in lines)
    assert text.index("Only the name of the net") < text.index("J3.1") < text.index(NOT_COMPARED)
    assert found.tried[0].not_compared == NOT_COMPARED
    wrong = ask(["+3V3", "GND", "SDA", "SCL"], "qwiic", "qwiic")
    assert NOT_COMPARED not in report(wrong)


def test_a_signal_behind_a_part_that_is_not_followed():
    shifter = part("Q1", "BSS138", "Transistor_FET:BSS138", ("G", "+3V3", "input"), ("S", "SDA", "passive"), ("D", "SDA_H", "passive"))  # fmt: skip
    nets = [None, None, "SDA_H", None, "SCL", "GND", *[None] * 34]
    parts = [connector("J3", nets, HEADER), *rest(), shifter]
    found = fit(
        Bench(design(parts, pads("J3", nets, rows=2, side="bottom")), {}),
        "J3",
        "pi",
        None,
        "bottom",
    )
    assert found.state == "unknown"
    assert "Q1" in texts(found, "open")


def test_an_order_without_a_ground():
    found = ask(["+3V3", "SDA", "SCL"], typed("VCC 3.3V, SDA, SCL"))
    assert found.state == "unknown"
    assert "ground" in texts(found, "open")


def test_what_is_missing_on_the_board_is_a_note():
    found = ask(QWIIC, "qwiic", "qwiic", chips=rest()[:1])
    assert "pull-up" in texts(found, "note")
    nets = ["+5V", "Net-(U1-PA9)", "Net-(U1-PA10)", "GND"]
    chips = rest()
    for pin in chips[0].pins:
        pin.net = {"TRIG": nets[1], "ECHO": nets[2]}.get(pin.net, pin.net)
    found = ask(nets, "hcsr04", chips=chips, facts=tolerance("5 V tolerant"))
    assert found.state != "yes" or "firmware" in texts(found, "note")


def test_two_voltages_of_one_thing():
    thing = typed("GND, 3V3, VCC 5V, TXD, RXD, NC", gives=True)
    found = ask(["GND", None, "+5V", "RX", "TX", None], thing)
    assert found.state == "unknown"
    assert len(SERIAL) == len(found.tried[0].pairs)


@pytest.mark.parametrize("far", ["GND", "+3V3"])
def test_a_signal_joined_to_a_supply_or_ground(far):
    link = two("R9", "Device:R", "SDA", far, value="0")
    found = ask(QWIIC, "qwiic", "qwiic", extra=[link])
    assert found.state == "no"
    assert "R9" in texts(found, "bad")


def test_a_diode_whose_direction_is_not_drawn():
    diode = two("D1", "Device:D", "VQ", "+3V3")
    found = ask(["GND", "VQ", "SDA", "SCL"], "qwiic", "qwiic", extra=[diode])
    assert found.state == "unknown"
    assert "D1" in texts(found, "open")
