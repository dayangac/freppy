import pytest
from review_helpers import LDO_PAGES, design, make_pdf, part

from freppy.checks.control import control_kind, control_pins
from freppy.review import FakeWorker, gather_facts, review


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("OEB", ("output_enable", None)),
        ("~{OE}", ("output_enable", "low")),
        ("OE#", ("output_enable", "low")),
        ("EN", ("enable", "high")),
        ("EN/UVLO", ("enable", "high")),
        ("ENB", ("enable", None)),
        ("nSHDN", ("shutdown", "low")),
        ("SHDN", ("shutdown", None)),
        ("~{RST}", ("reset", "low")),
        ("NRST", ("reset", "low")),
        ("RESET_N", ("reset", "low")),
        ("STBY", ("standby", None)),
        ("MODE", ("mode", None)),
        ("BOOT0", ("boot", None)),
        ("~{CS}/SHDN", ("chip_select", "low")),
        ("CSB", ("chip_select", None)),
        ("DBYP", None),
        ("V_{DD}", None),
        ("SCL", None),
        ("GND", None),
        ("OPEN", None),
    ],
)
def test_what_a_pin_name_settles(name, expected):
    assert control_kind(name) == expected


def clock_board(source="/nowhere/b.kicad_sch", oeb="+3.3V", **more):
    pins = {
        "1": ("VDD", "+3.3V"),
        "2": ("OEB", oeb),
        "3": ("~{RST}", "Net-(R1-Pad1)"),
        "4": ("GND", "GND"),
        "5": ("CLK0", "/XCLK"),
    }
    more = {"datasheet": "clk.pdf", "footprint": "Package_TO_SOT_SMD:SOT-23-5"} | more
    return design([part("U4", "XR3301", pins, **more)], source)


def test_only_pins_straight_on_a_rail_are_listed():
    [found] = control_pins(clock_board())
    assert (found.ref, found.pin, found.name, found.net) == ("U4", "2", "OEB", "+3.3V")
    assert (found.kind, found.rail, found.active) == ("output_enable", "high", None)
    assert control_pins(clock_board(oeb="GND"))[0].rail == "low"
    assert control_pins(clock_board(oeb="/OE_CTRL")) == []
    assert control_pins(clock_board(dnp=True)) == []


async def test_the_review_is_given_the_list_and_the_file(tmp_path):
    (tmp_path / "clk.pdf").write_bytes(make_pdf(LDO_PAGES))
    worker = FakeWorker([{"findings": []}, {"findings": []}])
    await review(clock_board(str(tmp_path / "b.kicad_sch")), {}, worker, cache=tmp_path / "c")
    prompt = worker.calls[0].prompt
    assert "U4.2 OEB -> +3.3V: output enable, active level not in the name, see U4.txt" in prompt
    await review(clock_board(oeb=None), {}, worker, cache=tmp_path / "c")
    assert "Control pins" not in worker.calls[1].prompt


async def test_a_chip_with_an_unsettled_control_pin_is_read_without_a_claim(tmp_path):
    (tmp_path / "clk.pdf").write_bytes(make_pdf(LDO_PAGES))
    worker = FakeWorker()
    await gather_facts(clock_board(str(tmp_path / "b.x")), worker, tmp_path / "c", claims=[])
    assert {c.label for c in worker.calls} == {"pins:U4", "facts:U4"}
    settled = clock_board(str(tmp_path / "b.x"))
    settled.parts[0].pins[1].name = "~{OE}"
    worker = FakeWorker()
    await gather_facts(settled, worker, tmp_path / "c", claims=[])
    assert worker.calls == []


async def test_few_chips_are_read_for_their_control_pins(tmp_path):
    (tmp_path / "clk.pdf").write_bytes(make_pdf(LDO_PAGES))
    board = clock_board(str(tmp_path / "b.x"))
    first = board.parts[0]
    board.parts = [
        first.model_copy(update={"ref": f"U{i}", "value": f"XR3301{c}"}, deep=True)
        for i, c in enumerate("ABCDE", 1)
    ]
    worker = FakeWorker()
    await gather_facts(board, worker, tmp_path / "c", claims=[])
    assert {c.label for c in worker.calls if c.label.startswith("pins")} == {"pins:U1", "pins:U2"}
