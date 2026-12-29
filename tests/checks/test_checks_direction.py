from checks_helpers import Builder, pin, repair, table

MCU = table(
    pin("1", "PA12", "bidirectional", "CAN_TX", "TIM1_ETR"),
    pin("2", "PA11", "bidirectional", "CAN_RX", "TIM1_CH4"),
    pin("3", "GP0", "bidirectional", "UART0 TX", "SPI0 RX"),
    pin("4", "GP1", "bidirectional", "UART0 RX", "SPI0 CSn"),
)
CAN = table(pin("1", "TXD", "input"), pin("4", "RXD", "output"), pin("6", "CANL"), pin("7", "CANH"))
MCU_PINS = ["1 PA12", "2 PA11", "3 GP0", "4 GP1"]


def can(tx, rx, value="TJA1051", sheet=CAN):
    b = Builder().part("U1", "STM32", dict(zip(MCU_PINS[:2], ("CTX", "CRX"), strict=True)))
    b.part("U2", value, {"1 TXD": tx, "4 RXD": rx, "6 CANL": "L", "7 CANH": "H"})
    return b, {"U1": MCU, "U2": sheet}


def test_can_swapped_at_the_controller():
    b, sheets = can("CRX", "CTX")
    (found,) = b.run("serial-reversed", sheets)
    assert found.title == "CAN TX and RX are swapped between U1 and U2"
    assert found.confidence == 0.9
    repair(b, found, sheets)


def test_can_wired_straight_is_right():
    b, sheets = can("CTX", "CRX")
    for rule in ("serial-reversed", "uart-not-crossed", "output-contention", "input-undriven"):
        assert b.run(rule, sheets) == [], rule


def rs485(di, ro):
    b = Builder().part("U1", "Pico", dict(zip(MCU_PINS[2:], ("LTX", "LRX"), strict=True)))
    b.part("U7", "SparkFun RS-485", {"2 RX-I": di, "3 TX-O": ro, "4 RTS": "RTS"})
    return b, {"U1": MCU, "U7": table(pin("2", "RX-I", "input"), pin("3", "TX-O", "output"))}


def test_uart_tx_on_a_breakout_output():
    b, sheets = rs485("LRX", "LTX")
    (found,) = b.run("serial-reversed", sheets)
    repair(b, found, sheets)
    b, sheets = rs485("LTX", "LRX")
    assert b.run("serial-reversed", sheets) == []


def test_serial_reversed_needs_a_cited_table_and_serial_names():
    b, sheets = rs485("LRX", "LTX")
    assert b.run("serial-reversed", {"U7": sheets["U7"]}) == []
    # The same pins used as plain GPIO for a sensor.
    b = Builder().part("U1", "Pico", {"3 GP0": "INT", "4 GP1": "EN"})
    b.part("U2", "SENSOR", {"1 INT": "INT", "2 EN": "EN"})
    sensor = table(pin("1", "INT", "output"), pin("2", "EN", "input"))
    assert b.run("serial-reversed", {"U1": MCU, "U2": sensor}) == []


def test_pins_that_offer_both_directions_are_quiet():
    both = table(
        pin("3", "GP0", None, "UART0 TX", "UART1 RX"), pin("4", "GP1", None, "UART0 RX", "UART1 TX")
    )
    b, sheets = rs485("LRX", "LTX")
    assert b.run("serial-reversed", {**sheets, "U1": both}) == []


def test_named_uart_pair_is_reported_once():
    b = Builder().part("U1", "ESP", {"1 TXD": "A", "2 RXD": "B"})
    b.part("U2", "GPS", {"1 TXD": "A", "2 RXD": "B"})
    gps = table(pin("1", "TXD", "output"), pin("2", "RXD", "input"))
    sheets = {"U1": gps, "U2": gps}
    assert len(b.run("uart-not-crossed", sheets)) == 1
    for rule in ("serial-reversed", "output-contention", "input-undriven"):
        assert b.run(rule, sheets) == [], rule


def tied(function="", direction="output", name="Y", extra=None, series=False):
    b = (
        Builder()
        .part("U1", "A", {"1 Y": "N"})
        .part("U2", "B", {f"1 {name}": "M" if series else "N"})
    )
    if series:
        b.two("R1", "100R", "N", "M")
    if extra:
        b.parts[1].pins.append(b.parts[0].pins[0].model_copy(update=extra))
    sheets = {
        "U1": table(pin("1", "Y", "output")),
        "U2": table(pin("1", name, direction, function=function)),
    }
    return b.run("output-contention", sheets)


def test_two_outputs_tied():
    (found,) = tied()
    assert len(found.locations) == 2
    assert found.confidence == 0.85


def test_outputs_that_can_share_a_net():
    assert tied("Open-drain output") == []
    assert tied("Tri-state data output") == []
    assert tied("Goes to high impedance when disabled") == []
    assert tied(direction="bidirectional") == []
    assert tied(name="MISO") == []
    assert tied(name="ALERT") == []
    assert tied(extra={"number": "9", "name": "~{OE}", "net": "OE"}) == []
    assert tied(series=True) == []


def test_symbol_types_alone_are_left_to_kicad():
    b = Builder().part("U1", "A", {"1 Y output": "N"}).part("U2", "B", {"1 Y output": "N"})
    assert b.run("output-contention", {"U9": MCU}) == []


def inputs(function=""):
    b = Builder().part("U1", "A", {"1 A": "N"}).part("U2", "B", {"1 B": "N"})
    sheets = {
        "U1": table(pin("1", "A", "input")),
        "U2": table(pin("1", "B", "input", function=function)),
    }
    return b, sheets


def test_input_net_without_a_driver():
    b, sheets = inputs()
    b.two("C1", "10pF", "N", "GND")
    assert len(b.run("input-undriven", sheets)) == 1


def test_inputs_with_a_possible_driver_are_quiet():
    b, sheets = inputs()
    b.part("J1", "Conn", {"1 Pin_1": "N"})
    assert b.run("input-undriven", sheets) == []
    b, sheets = inputs()
    b.two("R1", "10k", "N", "+3V3")
    assert b.run("input-undriven", sheets) == []
    b, sheets = inputs()
    b.two("C1", "100nF", "N", "AUDIO")
    assert b.run("input-undriven", sheets) == []
    b, sheets = inputs("Enable, internal pull-up")
    assert b.run("input-undriven", sheets) == []
    b, sheets = inputs()
    b.part("U3", "MCU", {"1 PA0": "N"})
    assert b.run("input-undriven", sheets) == []


def test_partly_verified_controller_table_only_warns_and_offers_no_fix():
    b, sheets = can("CRX", "CTX")
    sheets["U1"] = MCU.model_copy(update={"partly_verified": True})
    (found,) = b.run("serial-reversed", sheets)
    assert found.severity == "warning"
    assert "partly verified" in found.detail
    assert found.fix is None
    # The claim about missing functions is made from the controller's table only.
    sheets = {"U1": MCU, "U2": CAN.model_copy(update={"partly_verified": True})}
    (found,) = b.run("serial-reversed", sheets)
    assert found.severity == "error"
