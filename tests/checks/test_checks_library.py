import pytest
from checks_helpers import Builder, pin, table

ROWS = [
    ("1", "PA0", ["ADC1_IN0", "TIM2_CH1"]),
    ("2", "PA9/PA11", ["USART1_TX (PA9)"]),
    ("3", "PA10", ["USART1_RX"]),
    ("4", "PB6", ["I2C1_SCL"]),
    ("5", "PB7", ["I2C1_SDA"]),
    ("6", "PB8", ["TIM4_CH3"]),
]


def symbol(name, rows=ROWS):
    pins = "\n".join(
        f'(pin bidirectional line (at 0 0 0) (length 2) (name "{label}") (number "{number}")'
        + "".join(f' (alternate "{x}" bidirectional line)' for x in others)
        + ")"
        for number, label, others in rows
    )
    return f'\t(symbol "{name}"\n(symbol "{name}_1_1"\n{pins}\n)\n)\n'


@pytest.fixture(autouse=True)
def library(tmp_path, monkeypatch):
    text = (
        "(kicad_symbol_lib (version 20241209)\n"
        + symbol("TST32X100RETx")
        + symbol("TST32X200R_C-E_Tx")
    )
    (tmp_path / "MCU_Test.kicad_sym").write_text(text + ")\n")
    monkeypatch.setenv("FREPPY_SYMBOLS", str(tmp_path))


def board(value="TST32X100RETx", rows=ROWS, **kw):
    pins = {f"{number} {name} bidirectional": None for number, name, _ in rows}
    b = Builder().part("U1", value, pins, **kw)
    b.parts[0].pin("6").net = "W"
    return b.part("RV1", "10k", {"1 1": "+3V3", "2 2": "W", "3 3": "GND"}, lib_id="Potentiometer")


def lacks(b, sheets=None):
    return b.run("pin-lacks-function", sheets)


@pytest.mark.parametrize(
    "part",
    [
        {"lib_id": "MCU_Test:TST32X100RETx"},
        {"lib_id": "mine:MCU"},
        {"value": "MCU", "mpn": "TST32X100RET6"},
        {"value": "MCU", "mpn": "TST32X200RCT6TR"},
    ],
)
def test_functions_come_from_the_installed_library(part):
    (found,) = lacks(board(**part))
    assert found.severity == "warning"
    assert "KiCad library symbol MCU_Test:TST32X" in found.detail
    assert "TIM4_CH3" in found.detail


@pytest.mark.parametrize("value", ["TST32X100", "TST32X200RBT6", "MCU"])
def test_another_part_number_is_not_used(value):
    assert lacks(board(value)) == []


def test_pins_must_match_exactly():
    renamed = [("1", "PA1", []), *ROWS[1:]]
    assert lacks(board(rows=renamed)) == []
    assert lacks(board(rows=[*ROWS, ("7", "PB9", [])])) == []


def test_own_alternates_and_datasheets_come_first():
    b = board()
    for p in b.parts[0].pins:
        p.alternates = ["ADC1_IN1"]
    assert lacks(b) == []
    sheet = table(pin("6", "PB8", None, "TIM4_CH3"), pin("1", "PA0", None, "ADC1_IN0"))
    (found,) = lacks(board(), {"U1": sheet})
    assert "datasheet" in found.detail and "library" not in found.detail


def test_library_lists_serve_the_serial_rule():
    b = Builder().part(
        "U1", "TST32X100RETx", {f"{n} {name} bidirectional": None for n, name, _ in ROWS}
    )
    b.parts[0].pin("2").net, b.parts[0].pin("3").net = "A", "B"
    b.part(
        "U2", "MAX485", {"1 RO": "A", "4 DI": "B", "2 RE": "D", "3 DE": "D", "6 A": "X", "7 B": "Y"}
    )
    (found,) = b.run("serial-reversed")
    assert "KiCad library symbol MCU_Test:TST32X100RETx" in found.detail
