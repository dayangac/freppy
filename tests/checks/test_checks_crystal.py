import pytest
from checks_helpers import Builder, facts

from freppy.author.plan import Plan, netlist_design
from freppy.author.schemas import BlockUse
from freppy.author.symbols import symbol_dirs
from freppy.author.toolkit import Toolkit
from freppy.checks import run_checks
from freppy.features.blocks.library import load_blocks
from freppy.features.blocks.use import Shelf
from freppy.machine import get_machine

FOUR = "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm"
CHIP = {"1 OSC_IN": "XI", "2 OSC_OUT": "XO", "3 GND": "GND"}


def board(crystal, chip=None, format="kicad", value="8MHz", ref="Y1", **kw):
    if format == "kicad":
        kw = {"footprint": FOUR, "lib_id": "Device:Crystal"} | kw
    b = Builder(format).part("U1", "STM32F103", chip or CHIP).part(ref, value, crystal, **kw)
    nets = {n for n in crystal.values() if n and n != "GND"}
    for k, net in enumerate(sorted(nets), 1):
        b.two(f"C{k}", "18pF", net, "GND")
    if format == "tscircuit":
        for n, (x, y) in {"1": (0, 0), "2": (2, 0), "3": (2, 2), "4": (0, 2)}.items():
            b.pad(ref, n, x, y)
    return b


def found(b, facts=None):
    return [f for name in ("crystal-pads", "crystal-pin-grounded") for f in b.run(name, facts)]


RIGHT = {"1 1": "XI", "2 2": "GND", "3 3": "XO", "4 4": "GND"}
TWO = {"1 1": "XI", "2 2": "XO"}
NEAR = {"1 1": "XI", "2 2": "XO", "3 3": "GND", "4 4": "GND"}
GROUNDED = {"1 OSC_IN": "XI", "2 OSC_OUT": "GND", "3 GND": "GND"}


@pytest.mark.parametrize("format", ["kicad", "tscircuit"])
def test_the_four_circuits(format):
    assert found(board(RIGHT, format=format)) == []
    for wiring in (TWO, NEAR):
        [one] = found(board(wiring, format=format))
        assert one.rule == "crystal-pads" and one.severity == "warning"
    [one] = found(board({**RIGHT, "3 3": "GND"}, GROUNDED, format=format))
    assert one.rule == "crystal-pin-grounded" and one.severity == "error"
    assert "U1" in one.title


def test_a_known_pin_order_wins():
    corner = {"1 1": "XI", "2 2": "GND", "3 3": "GND", "4 4": "XO"}
    assert len(found(board(corner))) == 1
    assert found(board(corner, lib_id="Device:Crystal_GND23")) == []
    assert found(board(RIGHT, lib_id="Device:Crystal_GND24")) == []
    assert len(found(board(NEAR, lib_id="Device:Crystal_GND24"))) == 1
    named = {"1 1": "XI", "2 G": "GND", "3 G": "GND", "4 4": "XO"}
    assert found(board(named, lib_id=None)) == []
    sheet = {"Y1": facts({"1": "XTAL1", "2": "XTAL2", "3": "GND", "4": "GND"})}
    assert found(board(NEAR), sheet) == []
    assert len(found(board(RIGHT), sheet)) == 1


@pytest.mark.parametrize(
    "b",
    [
        board(TWO, footprint="Crystal:Crystal_SMD_3215-2Pin_3.2x1.5mm"),
        board(TWO, footprint="Crystal:Crystal_HC49-4H_Vertical"),
        board({"1 1": "XI", "3 3": "XO"}),
        board({"1 EN": "XI", "2 GND": "GND", "3 OUT": "XO", "4 VDD": "+3V3"}, value="Oscillator 8MHz"),
        board({"1 1": "XI", "2 2": "+3V3", "3 3": "GND", "4 4": "GND"}),
        board(NEAR, value="Terminal", ref="X1", footprint="TerminalBlock:TB_1x04", lib_id="Connector:TB"),
    ],
)  # fmt: skip
def test_other_parts_are_left_alone(b):
    assert [f for f in found(b) if f.rule == "crystal-pads"] == []


def test_a_grounded_clock_pin_without_its_own_crystal_is_silent():
    external = Builder().part("U1", "STM32", GROUNDED)
    external.part("X1", "8MHz", {"1 EN": "+3V3", "2 GND": "GND", "3 OUT": "XI", "4 VDD": "+3V3"})
    assert found(external) == []
    # The slow crystal is fitted and the fast oscillator is not used.
    chip = {"1 OSC_IN": "GND", "2 OSC_OUT": "GND", "3 PC14/OSC32_IN": "XI", "4 PC15/OSC32_OUT": "XO"}
    assert found(board(RIGHT, chip)) == []
    assert found(board(RIGHT, {"1 IN": "XI", "2 OUT": "GND", "3 A": "XO"})) == []


@pytest.mark.parametrize(
    ("one", "other"),
    [("XTAL1/PB6", "XTAL2/PB7"), ("XIN", "XOUT"), ("XI", "XO"), ("XTAL_P", "XTAL_N"), ("XIN32", "XOUT32"),
     ("OSC1/CLKI", "OSC2/CLKO"), ("PC14/OSC32_IN", "PC15/OSC32_OUT"), ("XC1", "XC2")],
)  # fmt: skip
def test_the_names_of_an_oscillator_pair(one, other):
    crystal = {**RIGHT, "3 3": "GND"}
    for a, b in ((one, other), (other, one)):
        chip = {f"1 {a}": "XI", f"2 {b}": "GND", "3 GND": "GND"}
        assert [f.rule for f in found(board(crystal, chip))] == ["crystal-pin-grounded"]


@pytest.mark.skipif(not symbol_dirs(), reason="needs the KiCad libraries")
def test_the_rp2040_block_grounds_the_lid():
    use = BlockUse(ref="B1", block="rp2040")
    design = netlist_design(Shelf(load_blocks()).insert(Plan(title="t", parts=[]), [use], Toolkit(), get_machine("jlcpcb-2layer")))
    assert [p.lib_id for p in design.parts if "Crystal" in (p.lib_id or "")] == ["Device:Crystal_GND24"]
    assert not [f for f in run_checks(design, {}) if f.rule.startswith("crystal-p")]


def port_chip(nets, functions):
    b = board(RIGHT)
    for pin, net in zip(b.parts[0].pins, nets, strict=True):
        pin.net = net
    for pin, name, other in zip(b.parts[0].pins, ("PC14", "PC15", "PF1"), functions, strict=True):
        pin.name, pin.alternates = name, other
    return b


def test_an_oscillator_known_only_by_the_functions_of_its_pins():
    functions = (["RCC_OSC32_IN"], ["ADC1_EXTI15", "RCC_OSC32_OUT"], ["RCC_OSC_OUT"])
    [one] = found(port_chip(("XI", "GND", "XO"), functions))
    assert one.rule == "crystal-pin-grounded" and "PC15" in one.title
    assert found(port_chip(("XI", "XO", "GND"), functions)) == []


def test_a_pin_shared_by_two_oscillators_is_silent_when_the_crystal_has_its_pair():
    functions = (["RCC_OSC32_IN", "RCC_OSC_IN"], ["RCC_OSC32_OUT"], ["RCC_OSC_OUT"])
    assert found(port_chip(("XI", "XO", "GND"), functions)) == []
