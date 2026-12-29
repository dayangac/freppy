import pytest
from checks_helpers import Builder, facts, limit, pin, repair, table

ABS = limit("Supply voltage VDD", "absolute", pin="VDD", max=3.6)
REC = limit("Supply voltage VDD", "recommended", pin="VDD", min=2.7, max=3.6)


def chip(net, **kw):
    b = Builder().part("U1", "X", {"1 VDD power_in": net, "2 GND": "GND", "3 IO": "SIG"}, **kw)
    return b.two("C1", "100n", net, "GND")


def test_over_absolute_maximum():
    (found,) = chip("+5V").run("supply-voltage-limit", {"U1": facts(limits=[ABS, REC])})
    assert found.severity == "error"
    assert "+5V" in found.title
    assert found.evidence[1].source == "part.pdf"


def test_below_recommended_is_a_warning():
    (found,) = chip("+1V8").run("supply-voltage-limit", {"U1": facts(limits=[ABS, REC])})
    assert found.severity == "warning"


def test_voltage_reaches_the_pin_through_a_ferrite():
    b = chip("Net-(U1-VDD)").two("FB1", "600R", "+5V", "Net-(U1-VDD)")
    (found,) = b.run("supply-voltage-limit", {"U1": facts(limits=[ABS])})
    assert found.confidence < 0.9


@pytest.mark.parametrize(
    "limits",
    [
        [ABS, REC],
        [limit("Input voltage", "absolute", pin="VDD", max=0.3)],
        [limit("IO voltage", "absolute", pin="VDD", max=2, quote="VDD + 0.3 V")],
        [limit("ESD HBM VDD", "absolute", pin="VDD", max=2)],
        [ABS.model_copy(update={"max": 2.0}), ABS],
        [limit("Supply current", "absolute", unit="mA", pin="VDD", max=2)],
    ],
)
def test_limits_that_do_not_apply(limits):
    assert chip("+3V3").run("supply-voltage-limit", {"U1": facts(limits=limits)}) == []


def test_unknown_voltage_is_quiet():
    sheet = {"U1": facts(limits=[ABS])}
    assert chip("VCC").run("supply-voltage-limit", sheet) == []
    # VBUS without a USB connector may be any DC bus.
    assert chip("VBUS").run("supply-voltage-limit", sheet) == []
    # A two-way 0R voltage select has no single answer.
    b = chip("VSEL").two("R1", "0R", "+5V", "VSEL").two("R2", "0R", "+3V3", "VSEL")
    assert b.run("supply-voltage-limit", sheet) == []


def test_vbus_next_to_usb_is_five_volts():
    b = chip("VBUS").part("J1", "USB_C", {"1 VBUS": "VBUS"}, lib_id="Connector:USB_C_Receptacle")
    assert len(b.run("supply-voltage-limit", {"U1": facts(limits=[ABS])})) == 1


def bare(**kw):
    return Builder().part("U1", "X", {"1 VDD power_in": "+3V3", "2 GND": "GND", "3 IO": "S"}, **kw)


def test_decoupling_missing():
    (found,) = bare().run("decoupling-missing")
    assert found.locations[0].net == "+3V3"
    dnp = bare().two("C1", "100n", "+3V3", "GND", dnp=True)
    assert "C1" in dnp.run("decoupling-missing")[0].detail


def test_decoupling_groups_chips_on_one_net():
    b = bare().part("U2", "X", {"1 VDD power_in": "+3V3", "2 GND": "GND", "3 IO": "S"})
    assert len(b.run("decoupling-missing")) == 1


def test_decoupling_near_misses():
    assert chip("+3V3").run("decoupling-missing") == []
    series = Builder().part("U1", "X", {"1 VDD power_in": "V1", "2 GND": "GND", "3 IO": "S"})
    series.two("R1", "2R2", "+3V3", "V1").two("C1", "1u", "+3V3", "GND")
    assert series.run("decoupling-missing") == []
    assert bare(lib_id="RF_Module:ESP32-WROOM-32").run("decoupling-missing") == []


def placed(distance, **kw):
    return (
        chip("+3V3", **kw).pad("U1", "1", 0).pad("C1", "1", distance).pad("C1", "2", distance + 1)
    )


def test_decoupling_far():
    (found,) = placed(30).run("decoupling-far")
    assert found.severity == "info"
    assert "29 mm" in found.detail
    assert placed(4).run("decoupling-far") == []


def test_far_capacitors_give_one_finding_for_the_board():
    b = placed(30).part("U2", "X", {"1 VDD power_in": "+3V3", "2 GND": "GND", "3 IO": "S"})
    (found,) = b.pad("U2", "1", 70).run("decoupling-far")
    assert "2 supply inputs" in found.title
    assert {x.ref for x in found.locations} == {"U1", "U2"}


def far_warning(b, sheet=None):
    (found,) = b.run("decoupling-far", sheet)
    return found.severity == "warning" and found.detail


def test_distance_matters_for_a_reason():
    ask = "Bypass with 100nF placed close to the pin."
    sheet = {"U1": table(pin("1", "VDD", "power", requirement=ask))}
    assert ask in far_warning(placed(30), sheet)
    assert not far_warning(placed(30), {"U1": table(pin("1", "VDD", "power"))})

    buck = {"1 VIN power_in": "+5V", "2 GND": "GND", "3 SW": "LX"}
    b = (
        Builder()
        .part("U1", "BUCK", buck)
        .two("L1", "10uH", "LX", "+3V3")
        .two("C1", "10u", "+5V", "GND")
    )
    assert "switching regulator" in far_warning(b.pad("U1", "1", 0).pad("C1", "1", 30))

    assert "radio" in far_warning(placed(30, lib_id="RF_Transceiver:SX1276"))
    for value, fast in (("48MHz", True), ("8MHz", False)):
        clocked = placed(30).two("Y1", value, "SIG", "XOUT")
        assert bool(far_warning(clocked)) is fast


def test_rarely_switching_parts_need_no_capacitor_badly():
    pins = {"1 IN": "BTN", "2 GND": "GND", "4 ~{OUT}": "ON", "6 VCC power_in": "+5V"}
    b = Builder().part("U1", "MAX", pins)
    (found,) = b.run("decoupling-missing")
    assert found.severity == "info"
    ask = {"U1": table(pin("6", "VCC", "power", requirement="Bypass with a 100nF capacitor."))}
    assert b.run("decoupling-missing", ask)[0].severity == "warning"
    b.part("U2", "X", {"1 VDD power_in": "+5V", "2 GND": "GND", "3 SCL": "S"})
    assert b.run("decoupling-missing")[0].severity == "warning"


def test_decoupling_far_uses_nearest_and_skips_unplaced():
    near = placed(30).two("C2", "100n", "+3V3", "GND")
    assert near.run("decoupling-far") == []
    near.pad("C2", "1", 3)
    assert near.run("decoupling-far") == []


VREF = limit("Feedback voltage", "typical", typ=0.8)


def divider(top, bottom, rail="+3V3"):
    b = Builder().part("U1", "BUCK", {"1 VIN": "+12V", "2 GND": "GND", "3 FB": "FB"})
    return b.two("R1", top, rail, "FB").two("R2", bottom, "FB", "GND")


def test_feedback_divider_wrong():
    (found,) = divider("52.3k", "10k").run("feedback-divider", {"U1": facts(limits=[VREF])})
    assert "4.98 V, not 3.3 V" in found.title
    assert found.severity == "error"


def test_feedback_divider_quiet_cases():
    sheet = {"U1": facts(limits=[VREF])}
    assert divider("31.6k", "10k").run("feedback-divider", sheet) == []
    assert divider("52.3k", "10k").run("feedback-divider") == []
    assert divider("52.3k", "10k", "VOUT").run("feedback-divider", sheet) == []
    # A second lower resistor changes the ratio, so the simple formula must not be used.
    two = divider("52.3k", "10k").two("R3", "10k", "FB", "GND")
    assert two.run("feedback-divider", sheet) == []
    unfitted = divider("31.6k", "10k").two("R3", "1k", "FB", "GND", dnp=True)
    assert unfitted.run("feedback-divider", sheet) == []


def test_three_terminal_regulator_uses_its_own_formula():
    sheet = {"U1": facts(limits=[limit("Reference voltage", "typical", typ=1.25)])}

    def lm317(to_ground):
        b = Builder().part("U1", "LM317", {"1 ADJ": "ADJ", "2 VOUT": "+5V", "3 VIN": "+12V"})
        return b.two("R1", "240R", "+5V", "ADJ").two("R2", to_ground, "ADJ", "GND")

    assert lm317("720R").run("feedback-divider", sheet) == []
    assert len(lm317("390R").run("feedback-divider", sheet)) == 1


def fused(width, value="3A"):
    b = Builder().two("F1", value, "VRAW", "+12V", lib_id="Device:Fuse")
    return b.pad("F1", "1", 0).track("VRAW", width)


def test_track_too_thin():
    (found,) = fused(0.2).run("track-too-thin")
    assert "3 A" in found.title


def test_track_quiet_cases():
    assert fused(2).run("track-too-thin") == []
    assert fused(0.2, "Fuse").run("track-too-thin") == []
    assert fused(0.2).zone("VRAW").run("track-too-thin") == []
    # A narrow sense tap beside a wide track is fine.
    assert fused(0.2).track("VRAW", 2).run("track-too-thin") == []


def test_decoupling_fix():
    b = bare()
    repair(b, b.run("decoupling-missing")[0])
    dnp = bare().two("C1", "100n", "+3V3", "GND", dnp=True)
    assert dnp.run("decoupling-missing")[0].fix is None


@pytest.mark.parametrize(("top", "bottom"), [("52.3k", "10k"), ("10k", "31.6k")])
def test_feedback_divider_fix(top, bottom):
    sheet = {"U1": facts(limits=[VREF])}
    b = divider(top, bottom)
    repair(b, b.run("feedback-divider", sheet)[0], sheet)


def test_custom_pad_distance_uses_its_outline():
    b = placed(30)
    assert len(b.run("decoupling-far")) == 1
    b.pads[0].polygons = [[(-1, -1), (25, -1), (25, 1), (-1, 1)]]
    assert b.run("decoupling-far") == []
    b.pads[0].rotation = 180
    assert len(b.run("decoupling-far")) == 1


def test_paste_apertures_are_not_pads():
    b = placed(30).pad("C1", "1", 1)
    assert b.run("decoupling-far") == []
    b.pads[-1].layers = ["F.Paste"]
    assert len(b.run("decoupling-far")) == 1


def test_through_hole_chips_allow_a_longer_distance():
    def dip(distance):
        b = placed(distance)
        b.pads[0].drill = 0.8
        return b.run("decoupling-far")

    assert dip(20) == []
    assert len(dip(40)) == 1


def test_memory_module_sockets_carry_their_own_capacitors():
    for footprint in ("footprints:sim72", "Socket:SODIMM-200"):
        b = placed(40)
        b.parts[0].footprint = footprint
        assert b.run("decoupling-far") == []
