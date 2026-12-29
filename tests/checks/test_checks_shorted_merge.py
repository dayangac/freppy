import pytest
from checks_helpers import Builder

from freppy.checks import RULES, fault_key, run_checks, same_fault
from freppy.checks.merge import _KINDS
from freppy.models import Finding, Location

LED = {"lib_id": "Device:LED"}


def shorted(ref, value, **kw):
    return Builder().two(ref, value, "+3V3", "+3V3", **kw).run("shorted-part")


@pytest.mark.parametrize(
    ("ref", "value"), [("R1", "10k"), ("C1", "100nF"), ("L1", "10uH"), ("D1", "1N5819")]
)
def test_shorted_part(ref, value):
    (found,) = shorted(ref, value)
    assert found.severity == "error"
    assert {x.pin for x in found.locations} == {"1", "2"}
    assert found.fix is None


def test_resistor_without_a_value_is_only_a_warning():
    (found,) = shorted("R1", "R_1206")
    assert found.severity == "warning"
    assert "set its value to 0R" in found.detail


@pytest.mark.parametrize(
    ("ref", "value", "kw"),
    [
        ("R1", "0R", {}),
        ("R1", "0_Ohm", {}),
        ("R1", "10k", {"dnp": True}),
        ("NT1", "NetTie", {"lib_id": "Device:NetTie_2"}),
        ("JP1", "Bridged", {"lib_id": "Jumper:SolderJumper_2_Bridged"}),
        ("R1", "x", {"lib_id": "Jumper:SolderJumper_2_Open"}),
        ("TP1", "TP", {}),
        ("H1", "MountingHole", {}),
        ("J1", "Conn_01x02", {}),
    ],
)
def test_deliberate_links(ref, value, kw):
    assert shorted(ref, value, **kw) == []


def test_unconnected_part_and_normal_part_are_quiet():
    assert Builder().two("R1", "10k", None, None).run("shorted-part") == []
    assert Builder().two("R1", "10k", "A", "B").run("shorted-part") == []


def led_beside_bypassed(resistor="R_1206"):
    b = Builder().part("D1", "LED", {"1 K": "+3V3", "2 A": "GND"}, **LED)
    return b.two("R1", resistor, "+3V3", "+3V3")


def test_bypassed_led_resistor_blocks_the_combined_fix():
    b = led_beside_bypassed()
    (part,) = b.run("shorted-part")
    assert part.severity == "error"
    assert "D1" in part.detail
    (led,) = b.run("polarity-reversed")
    assert led.fix is None
    assert "R1" in led.detail


def test_zero_ohm_link_does_not_block_the_fix():
    (led,) = led_beside_bypassed("0R").run("polarity-reversed")
    assert led.fix is not None


def test_bypassed_resistor_also_blocks_the_series_fix():
    b = Builder().part("D1", "LED", {"1 K": "GND", "2 A": "+3V3"}, **LED)
    assert b.run("led-no-resistor")[0].fix
    b.two("R1", "330R", "+3V3", "+3V3")
    assert b.run("led-no-resistor")[0].fix is None


def claim(rule, *places, origin="review"):
    where = [Location(ref=r, pin=p, net=n) for r, p, n in places]
    return Finding(
        id=rule, rule=rule, severity="error", title="t", detail="d", locations=where, origin=origin
    )


def test_every_rule_has_a_kind():
    run_checks(Builder().design(), {})
    assert set(RULES) <= set(_KINDS)


def test_same_fault_across_origins():
    ours = claim("i2c-pullup-missing", ("U1", "3", "/mcu/SDA"), ("U2", "5", "/mcu/SDA"))
    model = claim("review.pull_resistor", ("U2", "5", "/mcu/SDA"))
    other = claim("kicad-happy/PR-001", ("U2", None, None), (None, None, "SDA"), origin="external")
    assert same_fault(ours, model)
    assert same_fault(ours, other)
    assert same_fault(model, other)
    assert fault_key(ours).nets == {"SDA"}


def test_different_faults_stay_apart():
    cc1 = claim("usb-c-cc", ("J1", "A5", "CC1"))
    assert not same_fault(cc1, claim("review.pull_resistor", ("J1", "B5", "CC2")))
    assert not same_fault(cc1, claim("review.pull_resistor", ("J1", "B5", None)))
    assert not same_fault(cc1, claim("review.decoupling", ("J1", "A5", "CC1")))
    assert not same_fault(cc1, claim("review.pull_resistor", ("J2", "A5", "CC1")))


def slide(a, b, c, ref="SW1", **kw):
    return Builder().part(ref, "SPDT", {"1 A": a, "2 B": b, "3 C": c}, **kw)


def test_switch_with_common_and_throw_on_one_supply():
    (found,) = slide("+5V", "+5V", None).run("shorted-part")
    assert found.severity == "error"
    assert "can never open" in found.detail
    assert "same power label +5V" in found.detail
    assert {x.pin for x in found.locations} == {"1", "2"}


def test_switch_on_a_signal_is_a_warning():
    (found,) = slide("MODE", "MODE", None).run("shorted-part")
    assert found.severity == "warning"


def test_switches_that_work_or_have_only_shell_tabs_wired():
    assert slide("+5V", "VSW", None).run("shorted-part") == []
    assert slide("+5V", None, None).run("shorted-part") == []
    assert slide("+5V", "OUT", "+5V").run("shorted-part") == []
    assert slide("GND", "GND", None).run("shorted-part") == []
    assert slide("+5V", "+5V", None, dnp=True).run("shorted-part") == []
    # Only a switch may have open pins and still count.
    assert slide("+5V", "+5V", None, ref="D1").run("shorted-part") == []


def test_bypassed_parts_on_one_net_are_one_finding():
    b = slide("+5V", "+5V", None).two("D2", "1N5819", "+5V", "+5V").two("R9", "1k", "SIG", "SIG")
    together, alone = sorted(b.run("shorted-part"), key=lambda f: f.title)
    assert together.title == "D2 and SW1 have both sides on +5V"
    assert {x.ref for x in together.locations} == {"D2", "SW1"}
    assert "both sides of D2 and SW1" in together.detail
    assert alone.title == "R9 has both sides on SIG"


def test_unlabelled_net_and_capacitor_get_no_label_guess():
    b = Builder().two("D2", "1N5819", "Net-(D2-A)", "Net-(D2-A)").two("C1", "1uF", "+5V", "+5V")
    assert all("Likely cause" not in f.detail for f in b.run("shorted-part"))
