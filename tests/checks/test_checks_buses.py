import pytest
from checks_helpers import Builder, facts, repair

MCU = {"1 VDD": "+3V3", "2 GND": "GND", "3 PB7": "SDA", "4 PB6": "SCL"}
SENSOR = {"1 VDD": "+3V3", "2 GND": "GND", "3 SDA": "SDA", "4 SCL": "SCL"}


def i2c(sensor=SENSOR, **kw):
    b = Builder().part("U1", "STM32", MCU).part("U2", "TMP102", sensor, **kw)
    return b.two("C1", "100n", "+3V3", "GND")


def test_i2c_without_pullups():
    b = i2c()
    found = b.run("i2c-pullup-missing")
    assert {f.locations[0].net for f in found} == {"SDA", "SCL"}
    # Both fixes can be applied together, so their new parts need different refs.
    assert len({f.fix.edits[0].ref for f in found}) == 2
    for f in found:
        repair(b, f)


def test_i2c_pullups_present():
    b = i2c().two("R1", "4k7", "SDA", "+3V3").two("R2", "4k7", "+3V3", "SCL")
    assert b.run("i2c-pullup-missing") == []


def test_i2c_dnp_pullup_is_reported_without_a_fix():
    b = i2c().two("R1", "4k7", "SDA", "+3V3", dnp=True).two("R2", "4k7", "SCL", "+3V3")
    (found,) = b.run("i2c-pullup-missing")
    assert "R1" in found.detail
    assert found.fix is None


def test_i2c_pullup_beyond_a_level_shifter():
    b = Builder().part("U1", "STM32", MCU)
    b.part("U2", "TMP102", SENSOR | {"3 SDA": "SDA_5V", "4 SCL": "SCL_5V"})
    b.part("U3", "TMP102", SENSOR)
    for n, line in enumerate(("SDA", "SCL"), 1):
        b.part(f"Q{n}", "BSS138", {"1 G": "+3V3", "2 S": line, "3 D": f"{line}_5V"})
        b.two(f"R{n}", "10k", f"{line}_5V", "+5V")
    assert b.run("i2c-pullup-missing") == []


def test_i2c_pullup_behind_series_resistors_or_in_a_network():
    b = Builder().part("U1", "STM32", MCU | {"3 PB7": "MSDA", "4 PB6": "MSCL"})
    b.part("U2", "TMP102", SENSOR).part("U3", "TMP102", SENSOR)
    b.two("R1", "33R", "MSDA", "SDA").two("R2", "33R", "MSCL", "SCL")
    b.two("R3", "4k7", "MSDA", "+3V3").two("R4", "4k7", "MSCL", "+3V3")
    assert b.run("i2c-pullup-missing") == []
    pack = {"1 R1": "SDA", "2 R2": "SCL", "3 R2": "+3V3", "4 R1": "+3V3"}
    assert i2c().part("RN1", "4k7", pack).run("i2c-pullup-missing") == []


def test_i2c_internal_pullup_breakout_and_spi_are_quiet():
    sheet = facts({"3": "SDA", "4": "SCL"}, needs={n: "Has internal pull-up" for n in "34"})
    assert i2c().run("i2c-pullup-missing", {"U2": sheet}) == []
    breakout = Builder().part("U1", "TMP102", SENSOR)
    breakout.part("J1", "Conn", {"1 Pin_1": "SDA", "2 Pin_2": "SCL"})
    assert breakout.run("i2c-pullup-missing") == []
    b = Builder().part("U1", "STM32", MCU | {"5 PA4": "LCD_CS"})
    b.part("U2", "ST7789", SENSOR | {"5 CS": "LCD_CS"})
    assert b.run("i2c-pullup-missing") == []


def uart(a, b, **kw):
    one = {"1 TXD": a[0], "2 RXD": a[1], "3 GND": "GND"}
    two = {"1 TX": b[0], "2 RX": b[1], "3 GND": "GND"}
    return Builder().part("U1", "ESP32", one).part("U2", kw.pop("value", "GPS"), two, **kw)


def test_uart_not_crossed():
    b = uart(("A", "B"), ("A", "B"))
    (found,) = b.run("uart-not-crossed")
    assert found.severity == "error"
    repair(b, found)


@pytest.mark.parametrize("value", ["SN65HVD230", "TJA1051", "SARA-R410M"])
def test_uart_straight_is_right_for_transceivers(value):
    assert uart(("A", "B"), ("A", "B"), value=value).run("uart-not-crossed") == []


def test_uart_crossed_or_half_named_is_quiet():
    assert uart(("A", "B"), ("B", "A")).run("uart-not-crossed") == []
    assert uart(("A", "B"), ("A", None)).run("uart-not-crossed") == []


def usb(dp, dm, series=False):
    pins = {"A6 D+": "DP", "A7 D-": "DM", "B6 D+": "DP", "B7 D-": "DM", "A1 GND": "GND"}
    b = Builder().part("J1", "USB_C", pins, lib_id="Connector:USB_C_Receptacle_USB2.0")
    return b.part("U1", "RP2040", {"1 USB_DP": dp, "2 USB_DM": dm, "3 GND": "GND"})


def test_usb_swapped():
    b = usb("DM", "DP")
    (found,) = b.run("usb-data-swapped")
    repair(b, found)


def test_usb_swapped_behind_series_resistors():
    b = usb("P", "M").two("R1", "27R", "DM", "P").two("R2", "27R", "DP", "M")
    assert len(b.run("usb-data-swapped")) == 1


def test_usb_straight_and_shorted_charger_are_quiet():
    assert usb("DP", "DM").run("usb-data-swapped") == []
    b = Builder().part("J1", "USB_C", {"A6 D+": "D", "A7 D-": "D"}, lib_id="Connector:USB_C")
    b.part("U1", "CHG", {"1 DP": "D", "2 DM": "D"})
    assert b.run("usb-data-swapped") == []


def type_c(cc1="CC1", cc2="CC2", lib="Connector:USB_C_Receptacle"):
    pins = {"A5 CC1": cc1, "B5 CC2": cc2, "A1 GND": "GND", "A4 VBUS": "VBUS"}
    return Builder().part("J1", "USB_C", pins, lib_id=lib)


def test_cc_missing_shared_and_wrong():
    assert len(type_c(None, None).run("usb-c-cc")) == 2
    shared = type_c("CC", "CC").two("R1", "5.1k", "CC", "GND")
    assert "tied together" in shared.run("usb-c-cc")[0].title
    wrong = type_c().two("R1", "5.1k", "CC1", "GND").two("R2", "51k", "CC2", "GND")
    (found,) = wrong.run("usb-c-cc")
    assert found.fix.edits[0].op == "set_value"
    repair(wrong, found)


def test_cc_one_side_missing_has_a_fix():
    b = type_c().two("R1", "5.1k", "CC1", "GND")
    (found,) = b.run("usb-c-cc")
    assert "CC2" in found.title
    repair(b, found)


def test_cc_quiet_cases():
    good = type_c().two("R1", "5k1", "CC1", "GND").two("R2", "5.1k", "CC2", "GND")
    assert good.run("usb-c-cc") == []
    managed = type_c().part("U1", "FUSB302", {"1 CC1": "CC1", "2 CC2": "CC2"})
    assert managed.run("usb-c-cc") == []
    source = type_c().two("R1", "56k", "CC1", "+5V").two("R2", "56k", "CC2", "+5V")
    assert source.run("usb-c-cc") == []
    assert type_c(lib="Connector:USB_C_Plug").run("usb-c-cc") == []


def test_cc_with_only_esd_protection_is_still_missing():
    b = type_c().part("U1", "TPD4E05", {"1 IO1": "CC1", "2 IO2": "CC2", "3 GND": "GND"})
    assert len(b.run("usb-c-cc")) == 2


def test_cc_shared_and_unwired_fixes():
    shared = type_c("CC", "CC").two("R1", "5.1k", "CC", "GND")
    repair(shared, shared.run("usb-c-cc")[0])
    sink = type_c(None, None).part("U1", "LDO", {"1 VIN": "VBUS", "2 GND": "GND"})
    sink.two("C1", "10uF", "VBUS", "GND")
    found = sink.run("usb-c-cc")
    assert len(found) == 2
    for f in found:
        repair(sink, f)


def test_cc_without_proof_of_a_sink_has_no_fix():
    assert all(f.fix is None for f in type_c(None, None).run("usb-c-cc"))
    source = type_c(None, None).part("U1", "TPS2051", {"1 OUT power_out": "VBUS", "2 IN": "+5V"})
    assert all(f.fix is None for f in source.run("usb-c-cc"))
    unfitted = type_c().two("R1", "5.1k", "CC1", "GND").two("R2", "5.1k", "CC2", "GND", dnp=True)
    assert unfitted.run("usb-c-cc")[0].fix is None
