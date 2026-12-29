import pytest
from test_mate_critic import ECHO, ask, chip, part, texts

from freppy.features.mate.things import typed
from freppy.models import Pin

SERIAL = "GND, VCC 3.3V, TXD 3.3V, RXD 3.3V"
NETS = ["GND", "+3V3", "RX", "TX"]
SUPPLY = [("VDD", "+3V3"), ("GND", "GND")]


def mcu(first, second, listed=True, nets=("RX", "TX"), lib="fab:X"):
    """`first` is the chip pin on the net RX."""
    made = chip(
        "STM32X", lib, SUPPLY, [(first, nets[0]), (second, nets[1]), ("PB0", None), ("PB1", None)]
    )
    names = {
        "PA9": ["USART1_TX", "TIM1_CH2"],
        "PA10": ["USART1_RX"],
        "PC1": ["LPUART1_TX", "LPUART2_RX"],
    }
    for pin in made.pins:
        pin.alternates = names.get(pin.name, []) if listed else []
    return [made]


def other(value, *pins):
    return part("U7", value, "x:X", ("VCC", "+3V3", "power_in"), ("GND", "GND", "power_in"), *pins)


def test_the_functions_of_the_pin_decide_who_sends():
    assert ask(NETS, typed(SERIAL), chips=mcu("PA10", "PA9")).state == "yes"
    wrong = ask(NETS, typed(SERIAL), chips=mcu("PA9", "PA10"))
    assert wrong.state == "no"
    assert "U1 pin 3 (PA9)" in wrong.headline and "Both send" in wrong.headline


def test_the_net_may_be_named_from_the_side_of_the_thing():
    nets = ["GND", "+3V3", "TX", "RX"]
    good = ask(nets, typed(SERIAL), chips=mcu("PA9", "PA10"))
    assert good.state == "yes"


@pytest.mark.parametrize("chips", [mcu("PA10", "PA9", listed=False), mcu("PC1", "PC1")])
def test_the_name_of_the_net_does_not_say_who_sends(chips):
    for nets in (NETS, ["GND", "+3V3", "TX", "RX"]):
        found = ask(nets, typed(SERIAL), chips=chips)
        assert found.state == "unknown"
        assert "does not say who sends. Compare it with the pin table of U1." in found.headline


def test_the_library_symbol_is_asked_by_the_name_of_the_pin():
    lib = "MCU_ST_STM32F1:STM32F103C8Tx"
    chips = mcu("PA9", "PA10", listed=False, lib=lib)
    from freppy.features.mate.compare import listed

    if not listed(chips[0], chips[0].pins[2]):
        pytest.skip("the KiCad library is not installed")
    assert ask(NETS, typed(SERIAL), chips=chips).state == "no"
    assert ask(NETS, typed(SERIAL), chips=mcu("PA10", "PA9", listed=False, lib=lib)).state == "yes"


def test_a_second_sender_on_the_line():
    usb = other("CH340C", ("TXD", "RX", "output"), ("RXD", "TX", "input"))
    found = ask(NETS, typed(SERIAL), chips=[*mcu("PA10", "PA9"), usb])
    assert found.state == "no"
    assert "U7" in found.headline


def test_the_drawn_direction_of_a_plain_chip_counts():
    reads = other("ISO7721", ("INA", "RX", "input"), ("OUTB", "TX", "output"))
    assert ask(NETS, typed(SERIAL), chips=[reads]).state == "yes"
    sends = other("ISO7721", ("OUTB", "RX", "output"), ("INA", "TX", "input"))
    assert ask(NETS, typed(SERIAL), chips=[sends]).state == "no"
    odd = other("X", ("TXD", "RX", "input"), ("RXD", "TX", "output"))
    assert ask(NETS, typed(SERIAL), chips=[odd]).state == "unknown"


@pytest.mark.parametrize(
    ("its", "same", "other_way"), [("DIN", "input", "output"), ("SDO", "output", "input")]
)
def test_data_in_and_data_out(its, same, other_way):
    nets = ["GND", "+3V3", "DOUT"]
    thing = typed(f"GND, VCC 3.3V, {its} 3.3V")
    unknown = ask(nets, thing, chips=mcu("PB5", "PB6", listed=False, nets=("DOUT", "X")))
    assert unknown.state == "unknown"
    assert "The name DOUT does not say who sends" in unknown.headline
    assert ask(nets, thing, chips=[other("X", ("A", "DOUT", same))]).state == "no"
    assert ask(nets, thing, chips=[other("X", ("A", "DOUT", other_way))]).state == "yes"


def test_data_in_on_a_free_pin_of_a_controller():
    chips = mcu("PB5", "PB6", listed=False, nets=("LEDS", "X"))
    assert (
        ask(["GND", "+3V3", "LEDS"], typed("GND, VCC 3.3V, DIN 3.3V"), chips=chips).state == "yes"
    )


def test_flow_control_is_named_from_either_side_too():
    chips = mcu("PA10", "PA9")
    chips[0].pins.append(Pin(number="20", name="PA11", net="RTS", etype="bidirectional"))
    thing = typed(f"{SERIAL}, RTS 3.3V")
    found = ask([*NETS, "RTS"], thing, chips=chips)
    assert found.state == "unknown"
    assert "The name RTS does not say who sends" in found.headline
    chips[0].pins[-1].alternates = ["USART1_CTS"]
    assert ask([*NETS, "RTS"], thing, chips=chips).state == "yes"
    chips[0].pins[-1].alternates = ["USART1_RTS"]
    assert ask([*NETS, "RTS"], thing, chips=chips).state == "no"


def test_trig_and_echo_need_a_name():
    from mate_board import rest

    nets = ["+5V", "Net-(U1-PA9)", "Net-(U1-PA10)", "GND"]
    chips = rest("+5V")
    for pin in chips[0].pins:
        pin.net = {"TRIG": nets[1], "ECHO": nets[2]}.get(pin.net, pin.net)
    found = ask(nets, "hcsr04", chips=chips)
    assert found.state == "unknown"
    assert "TRIG" in found.headline and "firmware" in found.headline
    named = ask(ECHO, "hcsr04", chips=rest("+5V"))
    assert named.state == "yes"
    assert "Only the name of the net TRIG" in texts(named, "note")


def test_usb_lines_name_the_line_itself():
    thing = typed("VCC 5V, D-, D+, GND")
    chips = [
        chip(
            "STM32X",
            "fab:X",
            [("VDD", "+3V3"), ("GND", "GND")],
            [("PA11", "USB_D-"), ("PA12", "USB_D+")],
        )
    ]
    nets = ["+5V", "USB_D-", "USB_D+", "GND"]
    assert "does not say who sends" not in texts(ask(nets, thing, chips=chips), "open")
    chips[0].pins[2].alternates, chips[0].pins[3].alternates = ["USB_DP"], ["USB_DM"]
    assert ask(nets, thing, chips=chips).state == "no"
