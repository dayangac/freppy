import pytest
from checks_helpers import Builder, pin, table

MCU = table(
    pin("1", "PA0", "bidirectional", "ADC_IN0", "TIM2_CH1"),
    pin("2", "PB6", "bidirectional", "I2C1_SCL", "USART1_TX"),
    pin("3", "PA11", "bidirectional", "CAN_RX", "USB_DM"),
    pin("4", "PF0", "bidirectional", "OSC_IN"),
)


def run(b, sheet=MCU, **others):
    return b.run("pin-lacks-function", {"U1": sheet, **others})


def mcu(net, number="2", name="PB6", value="STM32F072"):
    return Builder().part("U1", value, {f"{number} {name}": net, "1 PA0": None})


def pot(b):
    pins = {"1 1": "+3V3", "2 2": "W", "3 3": "GND"}
    return b.part("RV1", "10k", pins, lib_id="Device:R_Potentiometer")


def test_potentiometer_on_a_digital_pin():
    (found,) = run(pot(mcu("W")))
    assert found.title == "U1 pin 2 (PB6) has no analog input function"
    assert "I2C1_SCL, USART1_TX" in found.detail
    assert "Free pins with that function: 1 (PA0)" in found.detail
    assert sum(c.source == "part.pdf" for c in found.evidence) == 2


def test_potentiometer_on_an_analog_pin_or_behind_a_filter():
    b = pot(Builder().part("U1", "STM32", {"1 PA0": "W"}))
    assert run(b) == []
    b = pot(mcu("F")).two("R1", "1k", "W", "F").two("C1", "100nF", "F", "GND")
    assert len(run(b)) == 1


def test_no_evidence_no_finding():
    b = pot(mcu("W"))
    # A net name alone is not a need.
    assert run(mcu("ADC_IN")) == []
    assert run(b, table(pin("2", "PB6"), pin("1", "PA0", None, "ADC_IN0"))) == []
    # No pin lists an analog function, so the table is incomplete.
    assert run(b, table(pin("2", "PB6", None, "I2C1_SCL"))) == []
    uncited = pin("2", "PB6", None, "I2C1_SCL")
    uncited.cite = None
    assert run(b, table(uncited, pin("1", "PA0", None, "ADC_IN0"))) == []


def test_battery_divider_but_not_a_vbus_detect():
    def divider(rail):
        return mcu("D").two("R1", "100k", rail, "D").two("R2", "100k", "D", "GND")

    (found,) = run(divider("VBAT"))
    assert found.severity == "warning"
    assert run(divider("VBUS")) == []


def test_analog_sensor_output():
    b = mcu("S").part("U2", "TMP36", {"2 VOUT": "S"})
    sensor = table(pin("2", "VOUT", "output", function="Analog output, 10 mV/C"))
    assert len(run(b, U2=sensor)) == 1
    digital = table(pin("2", "VOUT", "output", function="Push-pull output"))
    assert run(b, U2=digital) == []


def test_can_transceiver_and_usb():
    can = {"1 TXD": "T", "6 CANL": "L", "7 CANH": "H"}
    assert "no CAN" in run(mcu("T").part("U2", "TJA1051", can))[0].title
    usb = mcu("DP").part("J1", "USB", {"3 D+": "DP"}, lib_id="Connector:USB_B")
    assert "no USB" in run(usb)[0].title
    # ESP32 routes CAN through its GPIO matrix, which its pin table does not list per pin.
    assert run(mcu("T", value="ESP32-S3").part("U2", "TJA1051", can)) == []


def test_crystal_and_oscillator():
    b = mcu("X").two("Y1", "8MHz", "X", "X2", lib_id="Device:Crystal")
    assert "no oscillator" in run(b)[0].title


def test_led_data_needs_a_pulse_output():
    led = {"4 DIN": "L", "1 VDD": "+5V"}
    (found,) = run(mcu("L").part("D1", "WS2812B", led, lib_id="LED:WS2812B"))
    assert found.severity == "warning"
    ok = Builder().part("U1", "STM32", {"1 PA0": "L"}).part("D1", "WS2812B", led)
    assert run(ok) == []


@pytest.mark.parametrize("printed", ["TIM1_CH1", "TI M1_CH1", "TIM 1_CH1"])
def test_stray_space_in_a_function_name(printed):
    b = Builder().part("U1", "STM32", {"1 PA8": "LED", "2 PA9": None, "3 VDD": "+3V3"})
    b.part("D1", "WS2812B", {"1 VDD": "+5V", "3 VSS": "GND", "4 DIN": "LED"})
    sheet = table(pin("1", "PA8", None, printed), pin("2", "PA9", None, "TIM1_CH2"))
    assert b.run("pin-lacks-function", {"U1": sheet}) == []


def test_partly_verified_table_gives_at_most_a_warning():
    b = Builder().part("U1", "STM32", {"1 PA0": None, "2 PB6": "TEMP"})
    b.part("RV1", "10k", {"1 A": "+3V3", "2 W": "TEMP", "3 B": "GND"}, lib_id="Potentiometer")
    (found,) = b.run("pin-lacks-function", {"U1": MCU})
    assert found.severity == "error"
    partly = MCU.model_copy(update={"partly_verified": True})
    (found,) = b.run("pin-lacks-function", {"U1": partly})
    assert found.severity == "warning"
    assert "partly verified" in found.detail
