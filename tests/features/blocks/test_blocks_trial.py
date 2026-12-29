from __future__ import annotations

import sys
from pathlib import Path

import pytest

from freppy.author import Toolkit
from freppy.author.plan import Plan, apply_netlist, netlist_design
from freppy.author.schemas import BlockUse, NetlistReply
from freppy.author.symbols import symbol_dirs
from freppy.features.blocks.expand import Expanded, settle
from freppy.features.blocks.library import BlockError, load_blocks
from freppy.features.blocks.parts import real_parts
from freppy.features.blocks.use import Shelf
from freppy.machine import get_machine
from freppy.models import Board, Pad

sys.path.insert(0, str(Path(__file__).parent / "trial"))
from checklist import checked

pytestmark = pytest.mark.skipif(not symbol_dirs(), reason="needs the KiCad libraries")


def part(ref, value, symbol, footprint):
    data = {"ref": ref, "value": value, "role": "", "symbol": symbol, "footprint": footprint}
    one = Expanded(ref="B99", block="x", title="", refs={}, ports={}, nets={}, parts=[data])
    symbol_pins = Toolkit().load_symbol(symbol).pins
    one.unused = [(ref, p.number) for p in symbol_pins]
    return real_parts(one, Toolkit())[0]


def header(ref, n):
    return part(ref, "Conn", f"Connector_Generic:Conn_01x{n:02}",
                f"Connector_PinHeader_2.54mm:PinHeader_1x{n:02}_P2.54mm_Vertical")  # fmt: skip


def made(blocks, parts, nets, open_=()):
    uses = [BlockUse(ref=f"B{n}", block=b, params=[{"name": k, "value": v} for k, v in p.items()])
            for n, (b, p) in enumerate(blocks, 1)]  # fmt: skip
    plan = Shelf(load_blocks()).insert(Plan(title="t", parts=parts), uses, Toolkit(), get_machine("jlcpcb-2layer"))
    reply = NetlistReply.model_validate({
        "nets": [{"name": n, "pins": p} for n, p in nets.items()], "no_connect": list(open_), "values": [],
        "add_parts": [], "remove_parts": [], "notes": [],
    })  # fmt: skip
    done, errors = apply_netlist(plan, reply)
    assert not errors, errors
    return netlist_design(done)


def lamp(n=1):
    led = part(f"D{n}", "Red", "Device:LED", "LED_SMD:LED_0603_1608Metric")
    return [led, part(f"R{n}", "1k", "Device:R", "Resistor_SMD:R_0603_1608Metric")]


def controller_board():
    ios = {f"IO{n}": [f"B3.GPIO{n}", f"J{1 + n // 10}.{n % 10 + 1}"] for n in range(20)}
    design = made(
        [("usb-c-data", {}), ("ldo-3v3-ap2112k", {}), ("rp2040", {})],
        [header("J1", 12), header("J2", 12),
         part("SW1", "RESET", "Switch:SW_Push", "Button_Switch_SMD:SW_SPST_B3U-1000P")],
        ios | {
            "+5V": ["B1.VBUS", "B2.VIN"], "+3V3": ["B2.VOUT", "B3.V3V3", "J1.11", "J2.11"],
            "GND": ["B1.GND", "B2.GND", "B3.GND", "J1.12", "J2.12", "SW1.2"],
            "DP": ["B1.DP", "B3.DP"], "DM": ["B1.DM", "B3.DM"], "RUN": ["B3.RUN", "SW1.1"],
        },
    )  # fmt: skip
    pads = [
        Pad(ref=f"J{1 + k}", number=str(n), x=2 + 17 * k, y=2 + 2.54 * n, width=1, height=1,
            layers=["F.Cu"])
        for k in (0, 1) for n in range(1, 13)
    ]  # fmt: skip
    design.board = Board(outline=[[(0, 0), (21, 0), (21, 40), (0, 40)]], pads=pads)
    return design


def wrong(name, design):
    return {k for k, v in checked(name, design).items() if not v}


def test_the_checklist_accepts_a_right_controller_board_and_finds_planted_faults():
    good = controller_board()
    assert not wrong("pico", good)
    for p in good.parts:
        if p.value == "5.1k":
            p.value = "10k"
        if p.ref == "SW1":
            p.pins[0].net = "+3V3"
    for pad in good.board.pads:
        pad.x = 2 + (pad.x > 5) * 4
    assert wrong("pico", good) == {
        "CC1 and CC2 each with their own 5.1k", "reset button pulls RUN low",
        "the rows sit at opposite sides",
    }  # fmt: skip


def test_the_checklist_reads_the_module_board():
    r = [part(f"R{n}", "4.7k", "Device:R", "Resistor_SMD:R_0603_1608Metric") for n in (2, 3)]
    nets = {
        "+5V": ["B1.VBUS", "B2.VIN"],
        "+3V3": ["B2.VOUT", "B3.V3V3", "J1.1", "R2.1", "R3.1"],
        "GND": ["B1.GND", "B2.GND", "B3.GND", "J1.2", "D1.K"], "DP": ["B1.DP", "B3.DP"],
        "DM": ["B1.DM", "B3.DM"], "SDA": ["B3.IO8", "J1.3", "R2.2"], "SCL": ["B3.IO9", "J1.4", "R3.2"],
        "LED": ["B3.IO4", "R1.1"], "A": ["R1.2", "D1.A"],
    }  # fmt: skip
    blocks = [("usb-c-data", {}), ("ldo-3v3-ap7361c", {"load_a": 0.4}), ("esp32-s3", {})]
    assert not wrong("wireless", made(blocks, [header("J1", 4), *lamp(), *r], nets))


TERMINAL = "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal"


def test_a_block_that_gives_too_little_current_does_not_pass():
    ends = [part(f"J{n}", "x", "Connector_Generic:Conn_01x02", TERMINAL) for n in (1, 2)]
    design = made([("buck-5v", {"vin_v": 24, "load_a": 1.5})], ends, {
        "+24V": ["B1.VIN", "J1.1"], "+5V": ["B1.VOUT", "J2.1"], "GND": ["B1.GND", "J1.2", "J2.2"],
    })  # fmt: skip
    # The chip itself may give 2 A, so only the block's own range speaks against it.
    assert not wrong("cabinet", design)
    with pytest.raises(BlockError, match=r"0.001 to 1.5 A"):
        settle(load_blocks()["buck-5v"], {"vin_v": 24, "load_a": 2})


def test_a_car_needs_more_than_a_clean_12_v():
    r = [part(f"R{n}", "4.7k", "Device:R", "Resistor_SMD:R_0603_1608Metric") for n in (2, 3)]
    ends = [part("J1", "x", "Connector_Generic:Conn_01x02", TERMINAL), header("J2", 4), header("J3", 3)]
    nets = {
        "+12V": ["B1.VIN", "J1.1"], "+3V3": ["B1.VOUT", "J2.1", "R1.1", "R2.1", "R3.1"],
        "GND": ["B1.GND", "J1.2", "J2.2", "D1.K", "J3.3"], "SDA": ["J2.3", "R2.2", "J3.1"],
        "SCL": ["J2.4", "R3.2", "J3.2"], "A": ["R1.2", "D1.A"],
    }  # fmt: skip
    bare = made([("buck-3v3", {"vin_v": 15})], [*ends, *lamp(), *r], nets)
    assert wrong("car", bare) == {"surges of a car stay below what the regulator takes"}
    tvs = part("D2", "SMBJ18A", "Device:D_TVS", "Diode_SMD:D_SMB")
    nets = nets | {"+12V": [*nets["+12V"], "D2.1"], "GND": [*nets["GND"], "D2.2"]}
    assert not wrong("car", made([("buck-3v3", {"vin_v": 15})], [*ends, tvs, *lamp(), *r], nets))


def test_the_checklist_reads_a_charger_drawn_by_hand():
    r = "Resistor_SMD:R_0603_1608Metric"
    c = "Capacitor_SMD:C_0805_2012Metric"
    parts = [
        part("U1", "MCP73831-2-OT", "Battery_Management:MCP73831-2-OT", "Package_TO_SOT_SMD:SOT-23-5"),
        part("U2", "AP2112K-3.3", "Regulator_Linear:AP2112K-3.3", "Package_TO_SOT_SMD:SOT-23-5"),
        part("J1", "USB", "Connector:USB_C_Receptacle_USB2.0_16P",
             "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"),
        part("J2", "Battery", "Connector_Generic:Conn_01x02",
             "Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical"),
        header("J3", 2),
        part("SW1", "SPDT", "Switch:SW_SPDT", "Button_Switch_THT:SW_Slide_SPDT_Angled_CK_OS102011MA1Q"),
        part("D1", "Red", "Device:LED", "LED_SMD:LED_0603_1608Metric"),
        *(part(f"R{n}", v, "Device:R", r) for n, v in enumerate(("5.1k", "5.1k", "2k", "1k"), 1)),
        *(part(f"C{n}", v, "Device:C", c) for n, v in enumerate(("4.7uF", "4.7uF", "1uF", "1uF"), 1)),
    ]  # fmt: skip
    design = made([], parts, {
        "VBUS": ["J1.VBUS", "U1.4", "C1.1", "D1.A"], "CC1": ["J1.CC1", "R1.1"],
        "CC2": ["J1.CC2", "R2.1"], "PROG": ["U1.PROG", "R3.1"], "K": ["D1.K", "R4.1"],
        "STAT": ["U1.STAT", "R4.2"], "BAT": ["U1.3", "C2.1", "J2.1", "SW1.2"],
        "SWB": ["SW1.1", "SW1.3", "U2.VIN", "U2.EN", "C3.1"], "+3V3": ["U2.VOUT", "C4.1", "J3.1"],
        "GND": ["J1.GND", "J1.SHIELD", "U1.2", "U2.GND", "R1.2", "R2.2", "R3.2", "C1.2", "C2.2",
                "C3.2", "C4.2", "J2.2", "J3.2"],
    }, open_=["J1.D+", "J1.D-", "J1.SBU1", "J1.SBU2", "U2.NC"])  # fmt: skip
    design.board = Board(outline=[[(0, 0), (40, 0), (40, 25), (0, 25)]])
    assert all(checked("lipo", design).values()), checked("lipo", design)


def test_parts_of_a_block_name_their_library_symbol():
    assert part("R1", "1k", "Device:R", "Resistor_SMD:R_0603_1608Metric").symbol == "Device:R"
    assert all(p.lib_id and ":" in p.lib_id for p in controller_board().parts)
