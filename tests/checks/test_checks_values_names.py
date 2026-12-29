import pytest

from freppy.checks import names, values


@pytest.mark.parametrize(
    ("text", "ohms"),
    [
        ("4k7", 4700), ("4.7k", 4700), ("10K", 10e3), ("100", 100), ("100R", 100), ("4R7", 4.7),
        ("0R", 0), ("1M5", 1.5e6), ("10 kΩ", 10e3), ("10k 1%", 10e3), ("5.1k/0402", 5100),
        ("R010", 0.01), ("10m", 0.01), ("22 ohm", 22),
        ("DNP", None), ("R_1206", None), ("", None), ("100nF", None),
    ],
)  # fmt: skip
def test_resistance(text, ohms):
    assert values.resistance(text) == (None if ohms is None else pytest.approx(ohms))


@pytest.mark.parametrize(
    ("text", "farads"),
    [
        ("100n", 100e-9), ("0.1uF", 100e-9), ("4u7", 4.7e-6), ("22pF", 22e-12), ("2n2", 2.2e-9),
        ("10uF/25V", 10e-6), ("1µF", 1e-6), ("1 uF", 1e-6), ("104", None), ("0.1", None),
        ("C_1206", None),
    ],
)  # fmt: skip
def test_capacitance(text, farads):
    assert values.capacitance(text) == (None if farads is None else pytest.approx(farads))


def test_inductance_and_units():
    assert values.inductance("4u7H") == pytest.approx(4.7e-6)
    assert values.in_unit(3300, "mV", "V") == pytest.approx(3.3)
    assert values.in_unit(3, "A", "V") is None


@pytest.mark.parametrize(
    ("net", "volts"),
    [
        ("+3V3", 3.3), ("3.3V", 3.3), ("/power/+5V", 5), ("VCC_1V8", 1.8), ("-12V", -12),
        ("VDD3V3", 3.3), ("PWR_5V", 5), ("+3.3VA", 3.3), ("P3V3", 3.3), ("+3V3_MCU", 3.3),
        ("VCC", None), ("+BATT", None), ("BATT+", None), ("BAT+", None), ("V3_3", 3.3), ("V5", 5), ("V3V3", 3.3),
    ],
)  # fmt: skip
def test_supply_names(net, volts):
    assert names.supply(net) == (True, volts)


@pytest.mark.parametrize(
    "net",
    [
        "5V_EN", "3V3_PG", "SDA_3V3", "LED_5V", "VDD_SENSE", "GND", "Net-(U1-VDD)", "USB_D+",
        "D3", "A", "VREF", "5V_FB", "V1", "V2",
    ],
)  # fmt: skip
def test_not_supply_names(net):
    assert names.supply(net)[0] is False


def test_grounds():
    assert all(map(names.is_ground, ["GND", "/x/AGND", "PWR_GND", "VSS", "GNDA", "GND1"]))
    assert not any(map(names.is_ground, ["GND_SENSE", "GNDDET", "Net-(J1-GND)", "VCC", None]))


def test_differential_inputs_are_not_supplies():
    assert names.supply("VIN+") == (False, None)
    assert names.supply("BAT-") == (False, None)
