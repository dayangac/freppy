import json

import pytest

from freppy.features.diff.compare import compare
from freppy.features.diff.settings import read_settings
from freppy.features.diff.sources import compare_findings
from freppy.ingest.kicad_board import parse_board
from freppy.ingest.nets import build_nets
from freppy.models import Design, Finding, Location


def pad(number, net, x, angle=0, layers='"F.Cu"'):
    return (
        f'(pad "{number}" smd rect (at {x} 0 {angle}) (size 1 1) (layers {layers}) (net "{net}"))'
    )


def part(ref, x, y, nets, value="10k", angle=0, uuid=None):
    pads = "".join(pad(i + 1, n, i * 2, angle) for i, n in enumerate(nets))
    ident = f'(uuid "{uuid}")' if uuid else ""
    return (
        f'(footprint "R:0603" (layer "F.Cu") {ident} (at {x} {y} {angle}) '
        f'(property "Reference" "{ref}") (property "Value" "{value}") {pads})'
    )


def track(net, x1, y1, x2, y2, width=0.25, layer="F.Cu"):
    return f'(segment (start {x1} {y1}) (end {x2} {y2}) (width {width}) (layer "{layer}") (net "{net}"))'


def edge(w=30, h=20, x=0, y=0):
    return f'(gr_rect (start {x} {y}) (end {x + w} {y + h}) (layer "Edge.Cuts"))'


BASE = [
    part("R1", 5, 5, ["VCC", "SDA"]),
    part("R2", 5, 10, ["VCC", "SCL"], "4k7"),
    part("U1", 15, 5, ["SDA", "SCL", "GND"], "MCU"),
    track("VCC", 5, 5, 5, 10),
    track("SDA", 7, 5, 15, 5),
    '(via (at 9 9) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND"))',
    edge(),
]


def board(*items, layers=""):
    text = "\n".join(items)
    return (
        f'(kicad_pcb (version 20250901) (general (thickness 1.6)) (layers (0 "F.Cu" signal) {layers}'
        f'(2 "B.Cu" signal)) {text})'
    )


def design(text):
    found, parts, _ = parse_board(text)
    return Design(
        name="d", format="kicad", source="", parts=parts, nets=build_nets(parts), board=found
    )


def changes(new, old=None):
    found, _ = compare(design(board(*(old or BASE))), design(board(*new)))
    return found.changes


def seen(found):
    return {(c.kind, " ".join(c.what), c.name) for c in found}


def swap(i, item):
    return [*BASE[:i], item, *BASE[i + 1 :]]


@pytest.mark.parametrize(
    ("new", "wanted"),
    [
        (BASE, set()),
        (swap(0, part("R1", 6, 5, ["VCC", "SDA"])), {("part", "moved", "R1")}),
        (swap(0, part("R1", 5, 5, ["VCC", "SDA"], angle=90)), {("part", "turned", "R1")}),
        (swap(1, part("R2", 5, 10, ["VCC", "SCL"], "10k")), {("part", "changed", "R2")}),
        (swap(1, part("R7", 5, 10, ["VCC", "SCL"], "4k7")), {("part", "renamed", "R7")}),
        ([*BASE, part("R9", 20, 15, ["VCC", "SDA"])], {("part", "added", "R9")}),
        (BASE[1:], {("part", "removed", "R1")}),
        (swap(1, part("R2", 5, 10, ["VCC", "GND"], "4k7")), {("net", "rewired", "GND")}),
        (swap(3, track("VCC", 5, 5, 5, 9)), {("copper", "removed", "VCC")}),
        (swap(3, track("VCC", 5, 5, 5, 10, 0.5)), {("copper", "width", "VCC")}),
        (swap(3, track("GND", 5, 5, 5, 10)), {("copper", "net", "GND")}),
        (swap(5, ""), {("copper", "via removed", "GND")}),
        (swap(6, edge(40)), {("edge", "changed", "Board edge")}),
    ],
)
def test_each_edit_is_named_and_nothing_else(new, wanted):
    assert seen(changes(new)) == wanted


def test_a_track_cut_in_two_or_drawn_backwards_is_no_change():
    halves = [track("VCC", 5, 8, 5, 5), track("VCC", 5, 8, 5, 10)]
    assert changes([*swap(3, ""), *halves]) == []


def test_a_new_net_name_is_a_rename_for_its_copper_too():
    new = [item.replace('"SDA"', '"DATA"') for item in BASE]
    assert [(c.what, c.was, c.name) for c in changes(new)] == [(["renamed"], "SDA", "DATA")]


def test_nets_that_swap_names_are_renamed_not_rewired():
    new = [
        i.replace('"SDA"', '"x"').replace('"SCL"', '"SDA"').replace('"x"', '"SCL"') for i in BASE
    ]
    assert seen(changes(new)) == {("net", "renamed", "SDA"), ("net", "renamed", "SCL")}


def test_names_that_kicad_invents_do_not_count():
    old = [i.replace('"SDA"', '"Net-(R1-Pad2)"') for i in BASE]
    new = [i.replace('"SDA"', '"Net-(U1-Pad1)"') for i in BASE]
    assert changes(new, old) == []


def test_equal_parts_that_trade_places():
    old = [part("C1", 5, 5, ["A", "B"]), part("C2", 9, 5, ["A", "B"]), edge()]
    new = [part("C1", 9, 5, ["A", "B"]), part("C2", 5, 5, ["A", "B"]), edge()]
    assert {" ".join(c.what) for c in changes(new, old)} == {"renamed"}
    # One of them moved on; the other only took its place.
    new = [part("C1", 9, 5, ["A", "B"]), part("C2", 20, 5, ["A", "B"]), edge()]
    assert {" ".join(c.what) for c in changes(new, old)} == {"moved"}


def test_ids_in_the_file_settle_which_part_it_is(tmp_path):
    def saved(name, *items):
        path = tmp_path / name
        path.write_text(board(*items, edge()))
        return design(path.read_text()), read_settings(path)[0]

    a, old = saved("a.kicad_pcb", part("C1", 5, 5, ["A", "B"], uuid="u1"),
                   part("C2", 9, 5, ["A", "B"], uuid="u2"))  # fmt: skip
    b, new = saved("b.kicad_pcb", part("C1", 9, 5, ["A", "B"], uuid="u1"),
                   part("C2", 5, 5, ["A", "B"], uuid="u2"))  # fmt: skip
    found, _ = compare(a, b, old, new)
    assert seen(found.changes) == {("part", "moved", "C1"), ("part", "moved", "C2")}


def test_a_board_moved_on_its_sheet_is_one_change():
    new = [
        part("R1", 105, 5, ["VCC", "SDA"]),
        part("R2", 105, 10, ["VCC", "SCL"], "4k7"),
        part("U1", 115, 5, ["SDA", "SCL", "GND"], "MCU"),
        track("VCC", 105, 5, 105, 10),
        track("SDA", 107, 5, 115, 5),
        '(via (at 109 9) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND"))',
        edge(x=100),
    ]
    found, _ = compare(design(board(*BASE)), design(board(*new)))
    assert seen(found.changes) == {("board", "moved", "Whole board")}
    assert found.shift == (100, 0)


def test_layers_the_board_does_not_have_are_no_other_pads():
    old = design(board(part("R1", 5, 5, ["A"]).replace('"F.Cu")', '"F.Cu" "In1.Cu")'), edge()))
    new = design(board(part("R1", 5, 5, ["A"]), edge()))
    assert compare(old, new)[0].changes == []


def zone(settings="", net="GND"):
    points = "(xy 1 1) (xy 9 1) (xy 9 9) (xy 1 9)"
    return f'(zone (net "{net}") (layer "F.Cu") (uuid "z") {settings} (polygon (pts {points})))'


def test_zone_settings_and_project_rules(tmp_path):
    old, new = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    old.write_text(board(*BASE, zone()))
    new.write_text(board(*BASE, zone("(connect_pads (clearance 0.5))")))
    # A save writes out the usual values; that is no decision of anybody.
    old.with_suffix(".kicad_pro").write_text("{}")
    new.with_suffix(".kicad_pro").write_text(
        '{"board": {"design_settings": {"rules": {"min_clearance": 0.0, "min_track_width": 0.2},'
        '"rule_severities": {"clearance": "error", "track_width": "ignore"}}}}'
    )
    found, _ = compare(
        design(old.read_text()), design(new.read_text()),
        read_settings(old)[0], read_settings(new)[0],
    )  # fmt: skip
    assert seen(found.changes) == {
        ("copper", "zone changed", "GND"),
        ("rule", "changed", "rule min track width"),
        ("rule", "changed", "severity track width"),
    }


def finding(id, rule="r", severity="error", **where):
    places = [Location(**where)] if where else []
    return Finding(id=id, rule=rule, severity=severity, title=id, detail="", locations=places)


def test_a_finding_follows_its_part_and_its_net():
    new = [i.replace('"SDA"', '"DATA"').replace('"R2"', '"R7"') for i in BASE]
    _, comparer = compare(design(board(*BASE)), design(board(*new)))
    old = [finding("a", ref="R2", pin="1", x=1, y=1), finding("b", net="SDA")]
    now = [finding("c", ref="R7", pin="1", x=8, y=1), finding("d", net="DATA")]
    got = compare_findings(old, now, comparer)
    assert (got.new, got.gone, len(got.same)) == ([], [], 2)


def test_findings_are_counted_one_by_one():
    old = [finding("a", x=1, y=1)]
    now = [finding("b", x=1.5, y=1), finding("c", x=1, y=1.2), finding("d", x=30, y=1)]
    got = compare_findings(old, now)
    assert [f.id for f in got.same] == ["c"]
    assert [f.id for f in got.new] == ["b", "d"]


def test_a_finding_that_got_worse_is_new():
    got = compare_findings([finding("a", severity="warning")], [finding("a")])
    assert [f.id for f in got.new] == ["a"]
    assert not got.gone and not got.same


def test_a_check_that_kicad_renamed_is_not_a_change(tmp_path):
    def rules(name, severities):
        path = tmp_path / f"{name}.kicad_pro"
        path.write_text(json.dumps({"board": {"design_settings": {"rule_severities": severities}}}))
        return read_settings(path)[0].rules

    old = rules("old", {"hole_near_hole": "error"})
    assert old == rules("new", {"hole_to_hole": "error"})
    both = {"hole_near_hole": "ignore", "hole_to_hole": "error"}
    assert rules("both", both)["severity hole_to_hole"] == "error"


def test_a_very_short_piece_is_not_called_zero():
    found = changes([*BASE, track("A", 0, 0, 0.014, 0)])
    assert [c.lines for c in found] == [["less than 0.1 mm of track added"]]
