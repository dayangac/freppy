import pytest
from checks_helpers import Builder, pin, repair, table

# Alternates as the KiCad STM32G0B1 symbol lists them.
G0 = {
    "PA1": ["ADC1_IN1", "I2C1_SMBA", "SPI1_SCK", "TIM2_CH2", "USART2_RTS"],
    "PA8": ["RCC_MCO", "TIM1_CH1", "SPI2_NSS"],
    "PB3": ["SPI1_SCK", "TIM2_CH2", "USART1_RTS", "I2C2_SCL"],
    "PB8": ["FDCAN1_RX", "I2C1_SCL", "TIM4_CH3", "USART3_TX", "USART6_TX"],
    "PB9": ["FDCAN1_TX", "I2C1_SDA", "TIM4_CH4", "USART3_RX", "USART6_RX"],
    "PC4": ["FDCAN1_TX", "USART1_TX", "ADC1_IN17"],
    "PC5": ["FDCAN1_RX", "USART1_RX", "ADC1_IN18"],
}


def mcu(b, ref="U1", value="STM32G0B1RCT6", alternates=True, **nets):
    b.part(ref, value, {f"{n} {name}": nets.get(name) for n, name in enumerate(G0, 1)})
    for p in b.parts[-1].pins:
        p.alternates = list(G0[p.name]) if alternates else []
    return b


def can(b, tx, rx, ref="U2", **kw):
    # Some libraries type TXD as an output, which is wrong for a transceiver.
    pins = {"1 TXD output": tx, "4 RXD input": rx, "6 CANL": "L", "7 CANH": "H"}
    return b.part(ref, "TCAN1046", pins, **kw)


def test_can_swapped_from_symbols_alone():
    b = can(mcu(Builder(), PB8="CRX", PB9="CTX"), "CRX", "CTX")
    (found,) = b.run("serial-reversed")
    assert found.severity == "error"
    assert found.confidence == 0.8
    assert "symbol" in found.detail
    repair(b, found)


def test_can_wired_right_with_wrong_symbol_types():
    b = can(mcu(Builder(), PB8="CRX", PB9="CTX"), "CTX", "CRX")
    assert b.run("serial-reversed") == []


def as_printed(b, swapped):
    """KiCad prints the chosen alternate as the pin name, and some names carry a note."""
    b = mcu(b, PB8="CRX", PB9="CTX")
    rx, tx = (next(p for p in b.parts[0].pins if p.name == name) for name in ("PB8", "PB9"))
    rx.name, tx.name = "FDCAN1_RX (PA11)", "FDCAN1_TX"
    rx.alternates[0] = "FDCAN1_RX (PA11)"
    b.parts[0].pins[0].name = "~{RESET}"
    return can(b, "CRX", "CTX") if swapped else can(b, "CTX", "CRX")


def test_chosen_alternates_and_notes_in_pin_names():
    (found,) = as_printed(Builder(), swapped=True).run("serial-reversed")
    assert {x.pin for x in found.locations if x.ref == "U1"} == {"4", "5"}
    wired = as_printed(Builder(), swapped=False)
    assert wired.run("serial-reversed") == wired.run("pin-lacks-function") == []


def test_two_swapped_channels_are_one_finding():
    b = mcu(Builder(), PB8="R1", PB9="T1", PC5="R2", PC4="T2")
    pins = {
        "1 TXD1 output": "R1",
        "4 RXD1 input": "T1",
        "6 TXD2 output": "R2",
        "7 RXD2 input": "T2",
    }
    b.part("U3", "TCAN1046", {**pins, "12 CANL1": "L", "13 CANH1": "H"})
    (found,) = b.run("serial-reversed")
    assert {x.pin for x in found.locations if x.ref == "U3"} == {"1", "4", "6", "7"}
    repair(b, found)


def test_only_the_swapped_channel_is_named():
    b = mcu(Builder(), PB8="R1", PB9="T1", PC5="R2", PC4="T2")
    pins = {
        "1 TXD1 output": "T1",
        "4 RXD1 input": "R1",
        "6 TXD2 output": "R2",
        "7 RXD2 input": "T2",
    }
    b.part("U3", "TCAN1046", {**pins, "12 CANL1": "L", "13 CANH1": "H"})
    (found,) = b.run("serial-reversed")
    assert {x.pin for x in found.locations if x.ref == "U3"} == {"6", "7"}


def test_uart_swap_from_symbols_is_a_warning_without_a_fix():
    b = mcu(Builder(), PC4="A", PC5="B")
    b.part("U2", "MAX3485", {"1 RO": "A", "4 DI": "B", "2 ~{RE}": "E", "3 DE": "E", "6 A": "P"})
    (found,) = b.run("serial-reversed")
    assert found.severity == "warning"
    assert found.fix is None


def test_symbols_prove_no_swap():
    # No alternates, a routable controller, and a peer that is not a known transceiver.
    b = can(mcu(Builder(), alternates=False, PB8="CRX", PB9="CTX"), "CRX", "CTX")
    assert b.run("serial-reversed") == []
    b = can(mcu(Builder(), value="ESP32-S3", PB8="CRX", PB9="CTX"), "CRX", "CTX")
    assert b.run("serial-reversed") == []
    b = mcu(Builder(), PC4="A", PC5="B")
    b.part("U2", "SENSOR", {"1 TX output": "A", "2 RX input": "B"})
    assert b.run("serial-reversed") == []


def test_wrong_symbol_types_do_not_mislead_the_datasheet_path():
    sheet = table(pin("4", "PB8", None, "FDCAN1_RX"), pin("5", "PB9", None, "FDCAN1_TX"))
    b = can(mcu(Builder(), alternates=False, PB8="CRX", PB9="CTX"), "CTX", "CRX")
    assert b.run("serial-reversed", {"U1": sheet}) == []


def test_missing_function_from_symbols_is_a_warning():
    b = mcu(Builder(), PB3="W")
    b.part("RV1", "10k", {"1 A": "+3V3", "2 W": "W", "3 B": "GND"}, lib_id="Potentiometer")
    (found,) = b.run("pin-lacks-function")
    assert found.severity == "warning"
    assert "symbol" in found.detail
    b = mcu(Builder(), PA1="W")
    b.part("RV1", "10k", {"1 A": "+3V3", "2 W": "W", "3 B": "GND"}, lib_id="Potentiometer")
    assert b.run("pin-lacks-function") == []


def test_sparse_alternates_prove_nothing():
    b = mcu(Builder(), PB3="W")
    for p in b.parts[0].pins:
        p.alternates = p.alternates if p.name in {"PB3", "PA1"} else []
    b.part("RV1", "10k", {"1 A": "+3V3", "2 W": "W", "3 B": "GND"}, lib_id="Potentiometer")
    assert b.run("pin-lacks-function") == []


SO, LQFP, QFN = (
    "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
    "Package_QFP:LQFP-32_5x5mm_P0.5mm",
    "Package_DFN_QFN:VQFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm",
)


def package(mpn, footprint, value="CHIP"):
    b = Builder().part("U1", value, {"1 A": "X", "2 B": "Y"}, footprint=footprint, mpn=mpn)
    return b.run("package-mismatch")


@pytest.mark.parametrize(
    ("mpn", "footprint"),
    [
        ("ADS124S08IRHBR", LQFP),
        ("TPS54331DR", "Package_SO:MSOP-8_3x3mm_P0.65mm"),
        ("LM358DR", "Package_DIP:DIP-8_W7.62mm"),
        ("STM32G0B1RCT6", "Package_QFP:LQFP-48_7x7mm_P0.5mm"),
        ("STM32F042K6U6", "Package_QFP:LQFP-32_7x7mm_P0.8mm"),
        ("STM32F042K6Tx", "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm"),
        ("ATMEGA328P-MU", "Package_QFP:TQFP-32_7x7mm_P0.8mm"),
        ("MCP2515-I/ST", "Package_SO:SOIC-18W_7.5x11.6mm_P1.27mm"),
        ("AD8232ACPZ-R7", "Package_SO:SOIC-20W_7.5x12.8mm_P1.27mm"),
        ("IS25LP064A-JBLE", SO),
        ("W25Q32JVSSIQ", SO),
        ("GD25Q64CSIG", SO),
        ("W25Q80DVSNIG", "Package_SO:SOIC-8_5.23x5.23mm_P1.27mm"),
    ],
)
def test_part_number_contradicts_the_footprint(mpn, footprint):
    (found,) = package(mpn, footprint)
    assert found.severity == "error"
    assert mpn in found.detail
    assert found.fix is None


@pytest.mark.parametrize(
    ("mpn", "footprint"),
    [
        ("ADS124S08IRHBR", QFN),
        ("ADS124S08IPBSR", LQFP),
        ("LM339BIPWR", "Package_SO:TSSOP-14_4.4x5mm_P0.65mm"),
        ("TPS16630PWPR", "Package_SO:HTSSOP-20-1EP_4.4x6.5mm_P0.65mm_EP3.4x6.5mm"),
        ("TPS54331DR", SO),
        # DGK is sold as VSSOP and drawn as TSSOP or MSOP.
        ("INA219AIDGKR", "Package_SO:TSSOP-8_3x3mm_P0.65mm"),
        ("SN74LVC1G08DCKR", "Package_TO_SOT_SMD:SOT-353_SC-70-5"),
        ("STM32G0B1RCT6", "Package_QFP:LQFP-64_10x10mm_P0.5mm"),
        ("STM32F042K6U6", "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm"),
        ("MCP3422A1T-E/SN", SO),
        ("ATTINY85-20SU", "Package_SO:SOIC-8W_5.3x5.3mm_P1.27mm"),
        ("IS25LP064A-JBLE", "Package_SO:SOIC-8_5.23x5.23mm_P1.27mm"),
        ("W25Q80DVSNIG", SO),
        # Unknown maker code, unknown outline, or no order code at all.
        ("TCAN1046AVDYYRQ1", "Custom:SOT23_DYY_TEX"),
        ("ADS124S08IRHBR", "Custom:MY_ADC"),
        ("LM358D", "Package_DIP:DIP-8_W7.62mm"),
        ("ST490ABDR", "Package_DIP:DIP-8_W7.62mm"),
        ("LM358", "Package_DIP:DIP-8_W7.62mm"),
        # DAD, RHD and DT end in letters that look like the plain D of an SOIC.
        ("TPA3116D2DADR", "Package_SO:HTSSOP-32-1EP_6.1x11mm_P0.65mm_EP5.2x11mm"),
        ("TPS65010RHDR", QFN),
        ("LM317MDT", "Package_TO_SOT_SMD:TO-252-3_TabPin2"),
        ("SOIC-LOOKALIKE", "SnapEDA:SOIC127P600X175-8N"),
        ("ADXL345BCCZ", "Package_LGA:LGA-14_3x5mm_P0.8mm"),
        (None, LQFP),
    ],
)
def test_package_that_fits_or_is_unknown(mpn, footprint):
    assert package(mpn, footprint) == []


def test_package_from_the_value_and_disagreeing_numbers():
    (found,) = package(None, LQFP, value="ADS124S08IRHBR")
    assert found.severity == "error"
    # The value fits the footprint, so only the order code may be out of date.
    (found,) = package("ADS124S08IRHBR", LQFP, value="ADS124S08IPBSR")
    assert found.severity == "warning"


def test_pin_count_comes_from_the_pads_when_the_name_has_none():
    b = Builder().part("U1", "X", {"1 A": "N"}, mpn="STM32G0B1RCT6", footprint="Lib:LQFP_custom")
    for number in range(1, 49):
        b.pad("U1", str(number), number)
    assert len(b.run("package-mismatch")) == 1


def chip(b, vdd="+3V3", **pins):
    nets = {"1 VDD power_in": vdd, "2 GND power_in": "GND"}
    for n, (name, net) in enumerate(pins.items(), 3):
        nets[f"{n} {name} bidirectional"] = net
    return b.part("U1", "MCU", nets)


def sensor(supply="+5V", cap="100n", series="2k", vdd="+3V3"):
    b = chip(Builder(), vdd, PA1="A1")
    b.part("J1", "Sensor", {"1 P1": "GND", "2 P2": "SIG", "3 P3": supply})
    b.two("R1", series, "SIG", "A1")
    return b.two("C1", cap, "A1", "GND") if cap else b


def test_sensor_on_a_higher_supply_reaches_an_adc_pin():
    (found,) = sensor().run("signal-above-supply")
    assert found.severity == "warning"
    assert found.fix is None
    assert {x.ref for x in found.locations} == {"U1", "J1", "R1"}
    assert "5 V" in found.title
    assert "3.3 V" in found.title


def test_several_sensors_into_one_chip_are_one_finding():
    b = chip(Builder(), PA1="A1", PA2="A2")
    for n in "12":
        b.part(f"J{n}", "Sensor", {"1 P1": "GND", "2 P2": f"S{n}", "3 P3": "+5V"})
        b.two(f"R{n}", "2k", f"S{n}", f"A{n}").two(f"C{n}", "100n", f"A{n}", "GND")
    (found,) = b.run("signal-above-supply")
    assert {x.pin for x in found.locations if x.ref == "U1"} == {"3", "4"}


def test_sensor_signals_that_are_safe_or_unclear():
    rule = "signal-above-supply"
    assert sensor(supply="+3V3").run(rule) == []
    assert sensor(vdd="+5V").run(rule) == []
    assert sensor(vdd="VCC").run(rule) == []
    # Without a filter the net may be an output of the chip, such as a servo or LED strip.
    assert sensor(cap=None).run(rule) == []
    # A divider, a clamp, and a resistor large enough to limit the current.
    assert sensor().two("R2", "3k3", "A1", "GND").run(rule) == []
    assert sensor().part("D1", "BAT54S", {"1 A": "GND", "2 K": "+3V3", "3 M": "A1"}).run(rule) == []
    assert sensor(series="100k").run(rule) == []


def test_weak_divider_still_lets_the_signal_through():
    assert len(sensor().two("R2", "100k", "A1", "GND").run("signal-above-supply")) == 1


def test_connector_with_both_supplies_or_usb_is_quiet():
    b = sensor()
    b.parts[1].pins.append(b.parts[1].pins[2].model_copy(update={"number": "4", "net": "+3V3"}))
    assert b.run("signal-above-supply") == []
    b = sensor()
    b.parts[1].lib_id = "Connector:USB_B_Micro"
    assert b.run("signal-above-supply") == []


def test_potentiometer_across_the_higher_supply():
    b = chip(Builder(), PA1="W")
    b.part("RV1", "10k", {"1 A": "+5V", "2 W": "W", "3 B": "GND"}, lib_id="Device:R_Potentiometer")
    assert len(b.run("signal-above-supply")) == 1


def driver(out="1 DOUT output", supply="+5V", sink="MCU", extra=None, **kw):
    b = chip(Builder(), PA1="N")
    b.parts[0].value = sink
    pins = {out: "N", "2 VCC power_in": supply, "3 GND power_in": "GND", **(extra or {})}
    return b.part("U2", "SENSOR", pins, **kw)


def test_output_of_a_chip_on_the_higher_supply():
    (found,) = driver().run("signal-above-supply")
    assert {x.ref for x in found.locations} == {"U1", "U2"}


def test_chip_outputs_that_are_safe_or_unclear():
    rule = "signal-above-supply"
    assert driver(supply="+3V3").run(rule) == []
    # Two supplies or an I/O supply pin: a level shifter or a part with its own logic level.
    assert driver(extra={"4 VCCB power_in": "+3V3"}).run(rule) == []
    assert driver(extra={"4 VIO power_in": "VIO_NET"}).run(rule) == []
    assert driver(extra={"4 3V3OUT power_out": "X"}).run(rule) == []
    # Open-drain by type or by usual name, or pulled up to the lower supply.
    assert driver(out="1 OUT open_collector").run(rule) == []
    assert driver(out="1 ~{INT} output").run(rule) == []
    assert driver().two("R1", "10k", "N", "+3V3").run(rule) == []
    # Inputs that accept more than their supply.
    assert driver(sink="74LVC245").run(rule) == []
    assert driver(sink="STM32F103C8T6").run(rule) == []
    # Comparators and current monitors take inputs above their supply.
    assert driver(sink="LM393").run(rule) == []
    assert driver(sink="INA219AIDGKR").run(rule) == []
