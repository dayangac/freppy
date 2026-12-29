import pytest
from checks_helpers import Builder, pin, repair, table

from freppy.checks.control import control_kind, control_pins


def clock(net, name="OEB", output="CLK", **kw):
    pins = {"1 VDD": "+3V3", "2 GND": "GND", f"7 {name}": net, "9 CLK2": output}
    b = Builder().part("U4", "SI5351C", pins, **kw)
    b.part("U1", "MCU", {"1 IN": "CLK", "2 VDD": "+3V3", "3 GND": "GND"})
    return b.two("C1", "100nF", "+3V3", "GND")


def off(b, facts=None):
    return b.run("control-pin-inactive", facts)


def test_output_enable_on_the_wrong_rail():
    b = clock("+3V3")
    (found,) = off(b)
    assert found.severity == "warning"
    assert "name alone" in found.detail
    assert found.locations[0].pin == "7"
    repair(b, found)
    assert off(clock("GND")) == []


@pytest.mark.parametrize(
    ("name", "rail"),
    [
        ("nOE", "+3V3"), ("OE#", "+3V3"), ("~{OE}", "+3V3"), ("OE_N", "+3V3"), ("EN", "GND"),
        ("ENABLE", "GND"), ("EN_N", "+3V3"), ("/RESET", "GND"), ("~{RESET}", "GND"),
        ("nSHDN", "GND"), ("~{STBY}", "GND"), ("EN/UVLO", "GND"),
    ],
)  # fmt: skip
def test_a_clear_name_is_an_error(name, rail):
    (found,) = off(clock(rail, name))
    assert found.severity == "error"
    assert off(clock("GND" if rail == "+3V3" else "+3V3", name)) == []


@pytest.mark.parametrize("name", ["SHDN", "STBY", "RESET", "CE", "OE", "CS", "EN_B", "ENB", "MODE"])
@pytest.mark.parametrize("rail", ["+3V3", "GND"])
def test_an_unclear_name_proves_nothing(name, rail):
    assert off(clock(rail, name)) == []


@pytest.mark.parametrize("name", ["EN_DITHER", "LDO_EN", "PA3/EN", "~{RESET}/PC6"])
def test_a_feature_or_port_pin_is_left_alone(name):
    assert off(clock("GND", name)) == []


@pytest.mark.parametrize(
    ("name", "rail"), [("OEB", "+3V3"), ("CSB", None), ("RSTB", "GND"), ("SHDNB", "GND")]
)
def test_trailing_b_counts_for_known_stems(name, rail):
    assert [f.severity for f in off(clock(rail, name))] == (["warning"] if rail else [])


def test_oeb_beside_oea_is_the_second_channel():
    b = clock("+3V3")
    b.parts[0].pins.append(b.parts[0].pins[2].model_copy(update={"number": "8", "name": "OEA"}))
    assert off(b) == []


def test_through_a_resistor_and_with_other_parts():
    b = clock("OFF", "EN").two("R1", "10k", "OFF", "GND")
    (found,) = off(b)
    assert found.severity == "warning"
    assert {x.ref for x in found.locations} == {"U4", "R1"}
    b.part("U2", "MCU", {"1 PA0": "OFF"})
    assert off(b) == []


def test_unused_outputs_are_switched_off_on_purpose():
    assert off(clock("+3V3", output=None)) == []
    assert off(clock("+3V3", output="ALONE")) == []


def two_channels(first, second, out1="A", out2="B"):
    pins = {
        "1 EN1": first,
        "2 EN2": second,
        "3 OUT1": out1,
        "4 OUT2": out2,
        "5 VIN": "+5V",
        "6 GND": "GND",
    }
    return Builder().part("U1", "DUAL", pins).part("J1", "Conn", {"1 1": "A", "2 2": "B"})


def test_each_channel_by_itself():
    (found,) = off(two_channels("+5V", "GND"))
    assert found.locations[0].pin == "2"
    assert off(two_channels("+5V", "GND", out2=None)) == []


def test_buffers_that_a_high_level_switches_on():
    b = clock("+3V3", "~{OE}")
    b.parts[0].value = "SN74LVC2G126DCT"
    assert off(b) == []


@pytest.mark.parametrize(
    ("text", "rail"),
    [
        ("Shutdown control. Low = shutdown, high = normal operation.", "GND"),
        ("Active-low shutdown input.", "GND"),
        ("When high, the outputs are disabled. When low, the outputs are enabled.", "+3V3"),
        ("Pull high to enable the device, connect to ground to disable.", "GND"),
        ("Active high shutdown.", "+3V3"),
    ],
)
def test_the_datasheet_settles_an_unclear_name(text, rail):
    sheet = {"U4": table(pin("7", "SHDN", "input", function=text))}
    (found,) = off(clock(rail, "SHDN"), sheet)
    assert found.severity == "error"
    assert "name alone" not in found.detail
    assert off(clock("GND" if rail == "+3V3" else "+3V3", "SHDN"), sheet) == []


def test_the_datasheet_outranks_the_name():
    sheet = {"U4": table(pin("7", "EN", "input", function="Active-low enable input."))}
    assert off(clock("GND", "EN"), sheet) == []
    assert len(off(clock("+3V3", "EN"), sheet)) == 1


def test_chip_select_needs_a_used_spi_bus():
    def flash(select, out="MISO", data="MOSI"):
        pins = {
            "1 ~{CS}": select,
            "2 DO": out,
            "5 DI": data,
            "6 CLK": "SCK",
            "4 GND": "GND",
            "8 VCC": "+3V3",
        }
        b = Builder().part("U2", "W25Q", pins)
        host = {"1 A": "MISO", "2 B": "MOSI", "3 C": "SCK", "4 D": "SDA"}
        return b.part("U1", "MCU", host)

    assert len(off(flash("+3V3"))) == 1
    assert off(flash("GND")) == []
    # A sensor in I2C mode: its data output is the address strap.
    assert off(flash("+3V3", out="GND", data="SDA")) == []


def test_can_standby_is_reported_once():
    pins = {
        "1 TXD": "TX",
        "2 GND": "GND",
        "3 VCC": "+5V",
        "7 CANH": "H",
        "6 CANL": "L",
        "8 ~{STB}": "GND",
    }
    b = Builder().part("U1", "CAN", pins).part("J1", "Conn", {"1 1": "H", "2 2": "L"})
    assert off(b) == []
    assert len(b.run("transceiver-in-standby")) == 1


@pytest.mark.parametrize(
    ("name", "kind", "active"),
    [
        ("OEB", "output_enable", None), ("EN_B", "enable", None), ("EN_N", "enable", "low"),
        ("nOE", "output_enable", "low"), ("EN", "enable", "high"), ("SHDN", "shutdown", None),
        ("/RESET", "reset", "low"), ("CS", "chip_select", None), ("BOOT0", "boot", None),
    ],
)  # fmt: skip
def test_control_kind(name, kind, active):
    assert control_kind(name) == (kind, active)


def test_control_pins_lists_every_tied_pin():
    (found,) = control_pins(clock("+3V3").design())
    assert (found.ref, found.pin, found.rail, found.unsettled) == ("U4", "7", "high", True)
    assert [control_kind(x) for x in ("NC", "ENC", "OUT")] == [None] * 3
