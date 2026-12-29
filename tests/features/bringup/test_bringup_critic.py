import asyncio
import subprocess
from pathlib import Path

import pytest
from bringup_board import chip, design, limit, part, two

from freppy.features.bringup.headers import make
from freppy.features.bringup.sheet import make_sheet
from freppy.models import PartFacts

IN = part("J1", "12V IN", {"1": ("Pin_1", "+12V"), "2": ("Pin_2", "GND")}, "Connector:Conn_01x02")


def facts(volts, name="Reference voltage"):
    return {"U2": PartFacts(mpn="X", source="ds.pdf", limits=[limit(name, volts, volts)])}


def supply(net, *parts, known=None):
    steps = make_sheet(design(*parts), known or {}).steps
    return next((s for s in steps if s.id == f"supplies:{net}"), None)


def adjustable(value="LM317", **more):
    pins = {"1": ("ADJ", "MID"), "2": ("VO", "VOUT", "power_out"), "3": ("VI", "+12V", "power_in")}
    return part("U2", value, pins | more)


def divider(top, bottom):
    return two("R1", top, "VOUT", "MID"), two("R2", bottom, "MID", "GND")


@pytest.mark.parametrize(
    ("value", "top", "bottom", "volts"), [("LM317", "240", "720", 5.0), ("NAMELESS", "240", "390", 3.28)]
)  # fmt: skip
def test_reference_between_output_and_adjust_pin(value, top, bottom, volts):
    step = supply("VOUT", IN, adjustable(value), *divider(top, bottom), known=facts(1.25))
    assert step.expect.value == pytest.approx(volts, abs=0.01)
    assert "between VO and ADJ" in step.why


def test_reference_against_ground():
    pins = {
        "1": ("FB", "MID"), "2": ("OUT", "VOUT", "power_out"), "3": ("IN", "+12V", "power_in"),
        "4": ("GND", "GND", "power_in"),
    }  # fmt: skip
    step = supply("VOUT", IN, part("U2", "X", pins), *divider("30k", "10k"), known=facts(0.8))
    assert step.expect.value == pytest.approx(3.2)


@pytest.mark.parametrize(
    ("device", "volts"),
    [
        # A ground pin next to ADJ, or a pin that nobody can place: either reference is possible.
        (adjustable(**{"4": ("EN", "+12V")}), 1.25),
        (adjustable(**{"4": ("PAD", "GND")}), 1.25),
        (adjustable("LM337"), 1.25),
        (part("U2", "X", {"1": ("FB", "MID"), "2": ("OUT", "VOUT", "power_out"), "3": ("IN", "+12V", "power_in")}), 0.8),
    ],
)  # fmt: skip
def test_an_uncertain_reference_gives_no_voltage(device, volts):
    step = supply("VOUT", IN, device, *divider("240", "720"), known=facts(volts))
    assert step.expect.value is None
    assert "not certain" in step.why


@pytest.mark.parametrize(
    ("value", "volts"),
    [
        ("LT3045 20V 500mA", None), ("TPS7A 5.5V", None), ("LP5996-3.3/1.8", None), ("LDO 6V-3V3", None), ("LDO-20V-ADJ", None),
        ("AMS1117-3.3", 3.3), ("AP2112K-3.3TRG1", 3.3), ("MIC5205-3.3V/150mA", 3.3), ("LM7805", 5.0),
    ],
)  # fmt: skip
def test_a_rating_is_not_an_output_voltage(value, volts):
    pins = {"1": ("GND", "GND", "power_in"), "2": ("OUT", "VREG", "power_out"), "3": ("IN", "+12V", "power_in")}  # fmt: skip
    assert supply("VREG", IN, part("U2", value, pins)).expect.value == volts


@pytest.mark.parametrize("net", ["3V3_FB", "5V_EN", "3V3_PG", "24V_MON", "VFB_5V", "12V_SENSE"])
def test_a_signal_named_after_a_supply_is_no_supply(net):
    far = two("R1", "31.6k", "+3V3", net), two("R2", "10k", net, "GND")
    assert supply(net, chip(), *far) is None
    assert supply("+3V3", chip(), *far).expect.value == 3.3


def test_a_board_with_a_finished_check(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[2] / "engine"))
    monkeypatch.setenv("FREPPY_CACHE", str(tmp_path / "shared"))
    from engine_helpers import World

    from freppy.engine import Engine
    from freppy.features.bringup.known import design_and_facts
    from freppy.features.source import Source
    from freppy.models import RunConfig

    (tmp_path / "tiny.kicad_sch").write_text("(kicad_sch)")

    async def go():
        engine = Engine(tmp_path, World().modules())
        run = engine.create_run("tiny.kicad_sch", RunConfig(require_approval=False))
        engine.start(run.id)
        done = await engine.wait(run.id)
        assert done.status in {"passed", "failed"}
        return engine.facts(run.id), await design_and_facts(
            engine, Source(design_path="tiny.kicad_sch")
        )

    stored, (_, found) = asyncio.run(go())
    assert stored
    assert set(stored) <= set(found)


def pico():
    names = {
        "GPIO0": "A", "GPIO1": "B", "GPIO2": "C", "GPIO26_ADC0": "VSENSE_BAT", "GPIO28_ADC2": "3V3_ADC",
        "RUN": "NRESET", "QSPI_IO0": "FLASH_D0", "TP7": "ODD", "GPIO5": "+3V3",
    }  # fmt: skip
    pins = {str(i): (k, n, "bidirectional") for i, (k, n) in enumerate(names.items(), 1)}
    return make_sheet(design(part("U1", "RaspberryPi_Pico", pins)), {}).controllers


def test_pin_names_with_a_second_function():
    text = make("arduino", pico(), "b")
    assert "BOARD_VSENSE_BAT = 26;" in text
    # An ADC input is a signal, also if its net has a voltage in its name.
    assert "= 28;" in text


@pytest.mark.parametrize("kind", ["c", "arduino", "micropython", "csv"])
def test_pins_that_are_left_out_are_listed(kind):
    text = make(kind, pico(), "b")
    for net in ("NRESET", "FLASH_D0", "ODD", "+3V3"):
        assert net in text
    assert "left out" in text.lower()


def test_every_wired_pin_is_named_or_listed():
    names = ["PA1", "PC14-OSC32_IN", "PC13/TAMPER", "PB3_SWO", "BOOT0", "VREF+", "NRST", "PA2"]
    pins = {str(i): (n, f"NET{i}", "bidirectional") for i, n in enumerate(names, 1)}
    chips = make_sheet(design(part("U1", "STM32F103C8T6", pins)), {}).controllers
    left = {x.net for x in chips[0].left}
    named = {r.net for r in chips[0].rows if r.label}
    assert named | left == {f"NET{i}" for i in range(1, 9)}
    assert {"NET1", "NET2", "NET3", "NET4", "NET8"} <= named
    assert all(x.why for x in chips[0].left)


def test_the_header_with_left_out_pins_compiles(tmp_path):
    (tmp_path / "p.h").write_text(make("c", pico(), "b"))
    (tmp_path / "m.c").write_text(
        '#include "p.h"\nint main(void) { return BOARD_VSENSE_BAT_GPIO - 26; }\n'
    )
    subprocess.run(
        ["cc", "-Wall", "-Wextra", "-Werror", "m.c", "-o", "m"], cwd=tmp_path, check=True
    )
    assert subprocess.run([tmp_path / "m"], check=False).returncode == 0
    compile(make("micropython", pico(), "b"), "pins.py", "exec")


@pytest.mark.parametrize(("bottom", "volts"), [("5k", "27.3 V"), ("2.41k", "13.8 V")])
def test_a_linear_regulator_gives_no_more_than_it_gets(bottom, volts):
    step = supply("VOUT", IN, adjustable(), *divider("240", bottom), known=facts(1.25))
    assert step.expect.value is None
    assert step.known == "unknown"
    for said in (volts, "R1 (240)", f"R2 ({bottom})", "12 V"):
        assert said in step.why


def test_the_drop_from_the_datasheet_counts():
    known = facts(1.25)
    known["U2"].limits.append(limit("Dropout voltage", None, 2.0))
    # 10.6 V is less than the input, but not by 2 V.
    step = supply("VOUT", IN, adjustable(), *divider("240", "1.8k"), known=known)
    assert step.expect.value is None
    assert "R2 (1.8k)" in step.why


def test_the_input_behind_a_diode_is_known():
    device = adjustable(**{"3": ("VI", "RAW", "power_in")})
    diode = part("D1", "SS14", {"1": ("K", "RAW"), "2": ("A", "+12V")}, "Device:D_Schottky")
    step = supply("VOUT", IN, diode, device, *divider("240", "5k"), known=facts(1.25))
    assert step.expect.value is None


def test_a_switching_regulator_may_step_up():
    pins = {
        "1": ("FB", "MID"), "2": ("SW", "SW", "output"), "3": ("VIN", "+12V", "power_in"),
        "4": ("GND", "GND", "power_in"),
    }  # fmt: skip
    coil = two("L1", "10u", "SW", "VOUT", lib="Device:L")
    step = supply(
        "VOUT", IN, part("U2", "X", pins), coil, *divider("290k", "10k"), known=facts(0.8)
    )
    assert step.expect.value == pytest.approx(24)


@pytest.mark.parametrize(
    ("value", "volts"),
    [
        ("MP2307-23V", None), ("MP1584-28V", None), ("NAMELESS-3.3", None), ("AMS1117-15V", None), ("TPS7805", None),
        ("LM2596S-5.0", 5.0), ("LM2576-12", 12.0), ("LP2985-3.3", 3.3), ("R-78E5.0-0.5", 5.0), ("MIC5504-1.8YM5", 1.8),
        ("OKI-78SR-5_1.5-W36H-C", 5.0), ("L7812CV", 12.0),
    ],
)  # fmt: skip
def test_a_suffix_counts_only_in_a_known_family(value, volts):
    pins = {"1": ("GND", "GND", "power_in"), "2": ("OUT", "VREG", "power_out"), "3": ("IN", "+24V", "power_in")}  # fmt: skip
    assert supply("VREG", part("U2", value, pins)).expect.value == volts


@pytest.mark.parametrize(
    "net", ["5V_USB_DET", "12V_FAN_PWM", "5V_TOL_RX", "3V3_LEVEL", "5V_USB_DETECT", "12V_TACH"]
)
def test_a_signal_with_a_voltage_in_its_name(net):
    assert supply(net, chip(PA1=net), two("R1", "10k", net, "GND")) is None


@pytest.mark.parametrize("net", ["5V_USB", "12V_FAN", "3V3_MCU", "+5V_SW"])
def test_a_named_part_of_a_supply_stays_one(net):
    load = part("J2", "LOAD", {"1": ("Pin_1", net), "2": ("Pin_2", "GND")}, "Connector:Conn_01x02")
    assert supply(net, load, two("C1", "10u", net, "GND")).expect.value is not None


@pytest.mark.parametrize("kind", ["c", "arduino", "micropython", "csv"])
def test_several_ports_on_one_package_pin_are_named(kind):
    names = {"PB7/PB8/PB9/PC14": "LED", "PA0/PA1/PA2/PF2": "ADC", "PA8/PB0": "PWM", "PA13": "SWDIO"}
    pins = {str(i): (k, n, "bidirectional") for i, (k, n) in enumerate(names.items(), 1)}
    chips = make_sheet(design(part("U1", "STM32G030J6M6", pins)), {}).controllers
    assert chips[0].rows[-1].also == ["PB8", "PB9", "PC14"]
    assert "also PB8, PB9, PC14" in make(kind, chips, "b")


def test_a_fixed_regulator_without_enough_input():
    pins = {"1": ("GND", "GND", "power_in"), "2": ("OUT", "VREG", "power_out"), "3": ("IN", "+12V", "power_in")}  # fmt: skip
    step = supply("VREG", IN, part("U2", "LM7812", pins))
    assert step.expect.value is None
    assert step.why.startswith("LM7812 is a fixed 12 V regulator, but U2 is a linear regulator")
