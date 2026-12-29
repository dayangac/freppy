import pytest
from checks_helpers import Builder, pin, repair, table

F4 = {
    "PA0": ["ADC1_IN0", "TIM2_CH1", "UART4_TX", "USART2_CTS"],
    "PA1": ["ADC1_IN1", "TIM2_CH2", "UART4_RX", "USART2_RTS"],
    "PA2": ["ADC1_IN2", "USART2_TX"],
    "PA3": ["ADC1_IN3", "USART2_RX"],
    "PA5": ["ADC1_IN5", "SPI1_SCK"],
    "PA6": ["SPI1_MISO", "TIM3_CH1"],
    "PA7": ["SPI1_MOSI", "TIM3_CH2"],
    "PA13": ["SYS_JTMS-SWDIO"],
    "PA14": ["SYS_JTCK-SWCLK"],
    "PB6": ["I2C1_SCL", "TIM4_CH1"],
    "PB7": ["I2C1_SDA", "TIM4_CH2"],
    "PB10": ["USART3_TX", "I2C2_SCL"],
    "PB11": ["USART3_RX", "I2C2_SDA"],
    "PC0": ["ADC1_IN10"],
    "PC1": ["ADC1_IN11"],
}


def mcu(value="STM32F446RETx", lists=F4, **nets):
    pins = {f"{i} {name} bidirectional": nets.get(name) for i, name in enumerate(lists, 1)}
    b = Builder().part("U1", value, pins)
    for p in b.parts[0].pins:
        p.alternates = lists[p.name]
    return b


def wrong(b):
    return b.run("net-function-mismatch")


def named(finding):
    return {x.net for x in finding.locations}


def test_uart_net_on_a_pin_without_it():
    (found,) = wrong(mcu(PA1="/MCU/UART2.TX", PA3="/MCU/UART2.RX"))
    assert found.severity == "warning"
    assert "UART TX" in found.title and "PA1" in found.title
    assert "PA2" in found.detail
    assert named(found) == {"/MCU/UART2.TX"}


@pytest.mark.parametrize(
    "nets",
    [
        {"PA2": "UART2_TX", "PA3": "UART2_RX"},
        {"PA2": "/GPS_RX", "PA3": "/GPS_TX"},
        # Named from the far end, or numbered by the designer.
        {"PA2": "GPS_UART_RX", "PA3": "GPS_UART_TX"},
        {"PB10": "UART1_TX", "PB11": "UART1_RX"},
        {"PA5": "SPI_SCK", "PA6": "SPI_MISO", "PA7": "SPI_MOSI"},
        {"PA5": "SPI2_SCK", "PA6": "SPI2_MISO", "PA7": "SPI2_MOSI"},
        {"PA13": "SWDIO", "PA14": "SWCLK"},
        {"PA13": "/SWD.DIO", "PA14": "/SWD.CLK"},
        {"PC0": "QSPI_SCK", "PC1": "MUSIC1_SDA"},
        # A bus driven by software, with no peripheral number.
        {"PC0": "I2C_SDA", "PC1": "I2C_SCL"},
    ],
)
def test_names_that_agree_or_prove_nothing(nets):
    assert wrong(mcu(**nets)) == []


def test_exchanged_i2c_lines_give_one_finding():
    (found,) = wrong(mcu(PB6="/I2C.SDA", PB7="/I2C.SCL"))
    assert named(found) == {"/I2C.SDA", "/I2C.SCL"}


def test_numbered_bus_on_plain_pins():
    (found,) = wrong(mcu(PC0="I2C1_SDA", PC1="I2C1_SCL"))
    assert "software" in found.detail


def test_spi_lines_exchanged():
    (found,) = wrong(mcu(PA5="SPI1_SCK", PA6="SPI1_MOSI", PA7="SPI1_MISO"))
    assert named(found) == {"SPI1_MOSI", "SPI1_MISO"}


def test_debug_lines():
    assert len(wrong(mcu(PA13="SWCLK", PA14="SWDIO"))) == 1
    assert len(wrong(mcu(PC0="SWDIO"))) == 1
    # A debug probe drives another chip's port and has its own.
    assert wrong(mcu(PC0="TARGET_SWDIO", PA13="SWDIO")) == []


def test_only_a_complete_list_counts():
    b = mcu(PA1="UART2_TX", PA3="UART2_RX")
    for p in b.parts[0].pins[4:]:
        p.alternates = []
    assert wrong(b) == []
    few = {k: v for k, v in F4.items() if k in {"PA0", "PA1", "PC0", "PC1", "PB6"}}
    assert wrong(mcu(lists=few, PC0="SPI1_SCK")) == []


def test_parts_that_route_any_function_are_left_alone():
    assert wrong(mcu(value="ESP32-S3", PC0="I2C1_SDA", PC1="I2C1_SCL")) == []


def can(high, low, names=("CANH", "CANL"), value="TJA1051", ref="U1", **kw):
    return Builder().part(ref, value, {f"7 {names[0]}": high, f"6 {names[1]}": low}, **kw)


def crossed(b):
    return b.run("pair-crossed")


@pytest.mark.parametrize(
    ("high", "low"),
    [("/CANL2", "/CANH2"), ("/CAN_S_L", "/CAN_S_H"), ("CAN_LO", "CAN_HI"), ("CAN1-", "CAN1+")],
)
def test_can_pair_crossed(high, low):
    b = can(high, low)
    (found,) = crossed(b)
    assert found.severity == "error"
    assert "crossed" in found.title
    assert {x.pin for x in found.locations} == {"6", "7"}
    repair(b, found)
    assert crossed(can(low, high)) == []


def test_each_channel_is_checked_by_itself():
    pins = {"13 CANH1": "/CANH1", "12 CANL1": "/CANL1", "10 CANH2": "/CANL2", "9 CANL2": "/CANH2"}
    (found,) = crossed(Builder().part("U3", "TCAN1046", pins))
    assert {x.pin for x in found.locations} == {"9", "10"}


@pytest.mark.parametrize(
    ("high", "low"),
    [("CANL", None), ("CANL", "BUS_B"), ("CAN_A", "CAN_B"), ("Net-(U1-CANL)", "Net-(U1-CANH)")],
)
def test_both_nets_must_name_the_polarity(high, low):
    assert crossed(can(high, low)) == []


@pytest.mark.parametrize(
    ("pins", "nets"),
    [
        (("D+", "D-"), ("USB_D-", "USB_D+")),
        (("USB_DP", "USB_DM"), ("/USB_D_N", "/USB_D_P")),
        (("TXP", "TXN"), ("ETH_TX_N", "ETH_TX_P")),
        (("CLK_P", "CLK_N"), ("LVDS_CLKN", "LVDS_CLKP")),
        (("TX0+", "TX0-"), ("HDMI_TX0-", "HDMI_TX0+")),
        (("DP1", "DM1"), ("HUB_DM1", "HUB_DP1")),
    ],
)
def test_other_pairs(pins, nets):
    (found,) = crossed(can(*nets, names=pins, value="PHY"))
    assert found.severity == "warning"
    assert crossed(can(*reversed(nets), names=pins, value="PHY")) == []


def test_rs485_and_amplifier_inputs_are_left_alone():
    assert crossed(can("RS485_B", "RS485_A", names=("A", "B"))) == []
    amp = can("SENSE-", "SENSE+", names=("IN+", "IN-"), lib_id="Amplifier_Operational:X")
    assert crossed(amp) == []
    assert crossed(can("SENSE-", "SENSE+", names=("+", "-"), value="LM358")) == []


def test_only_the_names_are_exchanged():
    b = can("CANL", "CANH").part("J1", "Conn", {"1 CANH": "CANL", "2 CANL": "CANH"})
    assert crossed(b) == []
    b = can("CANL", "CANH").part("J1", "Conn", {"1 CANH": "CANH", "2 CANL": "CANL"})
    assert len(crossed(b)) == 1


def test_usb_swap_is_reported_once():
    b = can("USB_D-", "USB_D+", names=("D+", "D-"), value="CP2102")
    b.part("J1", "USB_B", {"3 D+": "USB_D+", "2 D-": "USB_D-"}, lib_id="Connector:USB_B")
    assert len(b.run("usb-data-swapped")) == 1
    assert crossed(b) == []


def test_stray_space_in_a_datasheet_name():
    b = mcu(PB6="I2C1_SCL", PB7="I2C1_SDA")
    rows = [
        pin(p.number, p.name, None, *(a.replace("I2C1", "I2 C1") for a in p.alternates))
        for p in b.parts[0].pins
    ]
    assert b.run("net-function-mismatch", {"U1": table(*rows)}) == []
    b = mcu(PC0="I2C1_SCL", PB7="I2C1_SDA")
    (found,) = b.run("net-function-mismatch", {"U1": table(*rows)})
    assert found.severity == "warning"
    assert "datasheet" in found.detail
