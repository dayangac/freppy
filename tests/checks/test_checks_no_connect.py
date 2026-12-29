from checks_helpers import Builder, pin, table

from freppy.models import Pad

MARK = "marked no-connect"


def mark(b, ref, number):
    next(p for p in b.parts if p.ref == ref).pin(number).no_connect = True
    return b


def chip(vdd, etype="power_in"):
    b = Builder().part("U1", "CHIP", {"1 VDD": vdd, "2 GND": "GND", "3 IO": "X"})
    b.parts[0].pin("1").etype = etype
    return b.part("J1", "Conn", {"1 A": "+3V3", "2 B": "GND"})


def test_open_marked_supply_pin_needs_no_capacitor():
    assert mark(chip(None), "U1", "1").run("decoupling-missing") == []


def test_marked_supply_pin_that_is_wired_still_needs_a_capacitor():
    (found,) = mark(chip("+3V3"), "U1", "1").run("decoupling-missing")
    assert MARK in found.detail
    (plain,) = chip("+3V3").run("decoupling-missing")
    assert MARK not in plain.detail


def outputs(second):
    b = Builder().part("U1", "A", {"1 Y": "N", "2 GND": "GND"})
    b.part("U2", "B", {"1 Y": second, "2 GND": "GND"})
    sheet = table(pin("1", "Y", "output"))
    return mark(b, "U2", "1"), {"U1": sheet, "U2": sheet}


def test_marked_output_contends_only_when_wired():
    b, sheets = outputs("N")
    (found,) = b.run("output-contention", sheets)
    assert MARK in found.detail
    b, sheets = outputs(None)
    assert b.run("output-contention", sheets) == []


def test_mark_does_not_hide_a_pin_the_datasheet_needs():
    b = Builder().part("U1", "A", {"1 EN": None, "2 VDD": None, "3 GND": "GND"})
    sheets = {
        "U1": table(
            pin("1", "EN", "input", requirement="Do not leave floating."), pin("2", "VDD", "power")
        )
    }
    assert all(MARK not in f.detail for f in b.run("required-level-floating", sheets))
    found = mark(mark(b, "U1", "1"), "U1", "2").run("required-level-floating", sheets)
    assert len(found) == 2
    assert all(MARK in f.detail for f in found)


def test_mark_agrees_with_a_pin_that_may_float():
    b = Builder().part("U1", "A", {"1 NC": None, "3 GND": "GND"})
    sheets = {"U1": table(pin("1", "NC", "passive", requirement="Leave open if not used."))}
    assert mark(b, "U1", "1").run("required-level-floating", sheets) == []


def test_track_ending_on_the_far_end_of_a_custom_pad():
    b = Builder().two("F1", "3A", "IN", "OUT").part("J1", "Conn", {"1 A": "IN", "2 B": "OUT"})
    b.pads.append(Pad(ref="F1", number="1", net="IN", x=0, y=0, width=1, height=1, layers=["F.Cu"]))
    for _ in range(12):
        b.track("IN", 0.3, x1=4, x2=10)
    assert len(b.run("track-too-thin")) == 1
    b.pads[-1].polygons = [[(-1, -1), (5, -1), (5, 1), (-1, 1)]]
    assert b.run("track-too-thin") == []
