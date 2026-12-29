import pytest
from checks_helpers import Builder, facts, limit, repair


def crystal(c1="18pF", c2="18pF", value="16MHz", **kw):
    b = Builder().part("U1", "STM32", {"1 OSC_IN": "XI", "2 OSC_OUT": "XO", "3 GND": "GND"})
    b.two("Y1", value, "XI", "XO", lib_id="Device:Crystal", **kw)
    if c1:
        b.two("C1", c1, "XI", "GND")
    if c2:
        b.two("C2", c2, "GND", "XO")
    return b


CL = {"Y1": facts(limits=[limit("Load capacitance", "typical", unit="pF", typ=18)])}


def test_crystal_faults():
    assert "only one side" in crystal(c2=None).run("crystal-load")[0].title
    assert crystal(None, None).run("crystal-load")[0].severity == "info"
    assert crystal("100nF", "100nF").run("crystal-load")[0].severity == "error"
    assert "differ" in crystal("10pF", "22pF").run("crystal-load")[0].title
    (found,) = crystal("8pF", "8pF").run("crystal-load", CL)
    assert found.evidence[-1].source == "part.pdf"
    assert len(crystal("8pF", "8pF", "16MHz 18pF").run("crystal-load")) == 1


def test_crystal_quiet_cases():
    assert crystal("27pF", "27pF").run("crystal-load", CL) == []
    assert crystal("18pF", "22pF").run("crystal-load") == []
    assert crystal(None, None, "32.768kHz").run("crystal-load") == []
    internal = facts({"1": "OSC_IN"}, needs={"1": "Integrated load capacitors, 8 pF"})
    assert crystal(None, None).run("crystal-load", {"U1": internal}) == []


def test_crystal_with_series_resistor_and_active_oscillator():
    b = Builder().part("U1", "RP2040", {"1 XIN": "XI", "2 XOUT": "XO", "3 GND": "GND"})
    b.two("Y1", "12MHz", "XI", "X2", lib_id="Device:Crystal").two("R1", "1k", "XO", "X2")
    b.two("C1", "15pF", "XI", "GND").two("C2", "15pF", "X2", "GND")
    assert b.run("crystal-load") == []
    osc = {"1 EN": "EN", "2 GND": "GND", "3 OUT": "CLK", "4 VDD": "+3V3"}
    assert Builder().part("X1", "25MHz", osc).run("crystal-load") == []


def led(a, k, value="LED", **kw):
    return Builder().part("D1", value, {"1 K": k, "2 A": a}, lib_id="Device:LED", **kw)


def test_led_without_resistor():
    assert len(led("+3V3", "GND").run("led-no-resistor")) == 1
    gpio = led("+3V3", "LED1").part("U1", "STM32F103", {"5 PA5": "LED1"})
    assert len(gpio.run("led-no-resistor")) == 1
    fet = led("+5V", "SW").part("Q1", "2N7002", {"1 G": "PWM", "2 S": "GND", "3 D": "SW"})
    assert len(fet.run("led-no-resistor")) == 1


def test_led_quiet_cases():
    ok = led("N", "GND").two("R1", "1k", "+3V3", "N")
    assert ok.run("led-no-resistor") == []
    driver = led("+5V", "OUT0").part("U1", "TLC5940", {"5 OUT0": "OUT0"})
    assert driver.run("led-no-resistor") == []
    assert led("VLED", "GND").run("led-no-resistor") == []
    assert led("+5V", "GND", "LED 5V").run("led-no-resistor") == []
    assert led("+3V3", "GND", dnp=True).run("led-no-resistor") == []
    sink = led("+5V", "SW").part("Q1", "2N7002", {"1 G": "PWM", "2 S": "ISENSE", "3 D": "SW"})
    sink.two("R1", "10R", "ISENSE", "GND")
    assert sink.run("led-no-resistor") == []


def test_led_reversed():
    b = led("GND", "N").two("R1", "1k", "N", "+3V3")
    (found,) = b.run("polarity-reversed")
    repair(b, found)
    gpio = led("GND", "N").two("R1", "1k", "N", "IO").part("U1", "X", {"1 IO": "IO"})
    assert len(gpio.run("polarity-reversed")) == 1


def test_led_right_way_and_negative_rail_are_quiet():
    assert led("+3V3", "N").two("R1", "1k", "N", "GND").run("polarity-reversed") == []
    assert led("GND", "N").two("R1", "1k", "N", "-12V").run("polarity-reversed") == []
    assert led("GND", None).run("polarity-reversed") == []


@pytest.mark.parametrize(("a", "k", "count"), [("+5V", "GND", 1), ("GND", "+5V", 0)])
def test_clamp_diode_direction(a, k, count):
    b = Builder().part("D1", "SMAJ5.0A", {"1 K": k, "2 A": a}, lib_id="Diode:SMAJ5.0A")
    assert len(b.run("polarity-reversed")) == count


@pytest.mark.parametrize(
    ("plus", "minus", "count"),
    [("GND", "+12V", 1), ("+12V", "GND", 0), ("GND", "-12V", 0)],
)
def test_polarised_capacitor(plus, minus, count):
    b = Builder().two("C1", "100uF", plus, minus, lib_id="Device:C_Polarized")
    assert len(b.run("polarity-reversed")) == count


def test_plain_capacitor_has_no_polarity():
    assert Builder().two("C1", "1uF", "GND", "+12V").run("polarity-reversed") == []


def test_crystal_fixes():
    b = crystal(c2=None)
    (found,) = b.run("crystal-load")
    assert found.fix.edits[0].value == "18pF"
    repair(b, found)
    for start in ("8pF", "47pF"):
        b = crystal(start, start)
        repair(b, b.run("crystal-load", CL)[0], CL)
    assert crystal(None, None).run("crystal-load")[0].fix is None


def test_led_resistor_fix():
    b = led("+3V3", "GND")
    repair(b, b.run("led-no-resistor")[0])
    high = led("LED1", "GND").part("U1", "STM32", {"1 VDD": "+3V3", "2 GND": "GND", "3 P": "LED1"})
    high.two("C1", "100nF", "+3V3", "GND")
    repair(high, high.run("led-no-resistor")[0])
    # Behind a transistor it may be a power LED, so the current is unknown.
    fet = led("+5V", "SW").part("Q1", "2N7002", {"1 G": "PWM", "2 S": "GND", "3 D": "SW"})
    assert fet.run("led-no-resistor")[0].fix is None


def test_reversed_led_across_the_supply_also_gets_a_resistor():
    b = led("GND", "+3V3")
    (found,) = b.run("polarity-reversed")
    assert [e.op for e in found.fix.edits].count("add_part") == 1
    repair(b, found)
    # Pull-ups elsewhere on the rail do not limit this LED.
    b.two("R1", "10k", "+3V3", "SDA").part("U1", "X", {"1 IO": "SDA"})
    repair(b, b.run("polarity-reversed")[0])


def test_rail_too_low_to_overload_an_led():
    # 1.8 V barely reaches the forward voltage of any visible LED.
    assert led("+1V8", "GND").run("led-no-resistor") == []
    linked = led("A", "GND", "Yellow").two("R1", "0R", "+1V8", "A")
    assert linked.run("led-no-resistor") == []
    linked.parts[-1].pins[0].net = "+3V3"
    assert len(linked.run("led-no-resistor")) == 1
