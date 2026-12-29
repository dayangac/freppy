from __future__ import annotations

import difflib
import json
import re
from collections import Counter
from pathlib import Path

import pytest
from test_carry import TEMPLATES, decorated
from test_export import ENABLE_LOW, kicad, place

from freppy.export import ExportError, patch_kicad_pcb, refill_zones
from freppy.export.patch import patch_text
from freppy.export.sexpr import node, nodes, parse
from freppy.export.spans import Edits, parse_spans
from freppy.ingest import apply_edits, load, run_kicad_cli
from freppy.ingest.kicad_board import parse_board
from freppy.ingest.nets import build_nets
from freppy.machine import get_machine
from freppy.models import Design, EditOp, Part, Pin, Placement, Track, Via
from freppy.parts import PartError, load_part
from freppy.parts.kicad import library_dirs

ID = "00000000-0000-4000-8000-0000000000{:02x}"
POUR = f"""	(zone (net 2) (net_name "GND") (layer "F.Cu") (uuid "{ID.format(0x20)}") (name "my \\"pour\\"")
		(hatch edge 0.5)
		(connect_pads (clearance 0.2))
		(min_thickness 0.2)
		(filled_areas_thickness no)
		(fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3))
		(polygon (pts (xy 101 101) (xy 137 101) (xy 137 119) (xy 101 119)))
		(filled_polygon
			(layer "F.Cu")
			(pts
				(xy 101 101) (xy 103 101) (xy 103 103)
			)
		)
	)
"""
# Drawn for the VIN track that ends on pad 1 of J1.
TEARDROP = f"""	(zone (net 4) (net_name "VIN") (layer "F.Cu") (uuid "{ID.format(0x21)}")
		(name "$teardrop_padvia$") (hatch full 0.1) (priority 30000) (attr (teardrop (type padvia)))
		(connect_pads yes (clearance 0)) (min_thickness 0.0254) (filled_areas_thickness no)
		(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))
		(polygon (pts (xy 105.2 109.6) (xy 105.6 109.2) (xy 104.6 107.6) (xy 104 108) (xy 103.6 108.6)))
	)
"""


def read(text: str, name: str = "board", source: str = "none") -> Design:
    board, parts, _ = parse_board(text)
    return Design(
        name=name, format="kicad", source=source, parts=parts, nets=build_nets(parts), board=board
    )


def plain() -> str:
    return ENABLE_LOW.read_text()


def with_items(text: str, *items: str) -> str:
    return text.replace("\t(embedded_fonts no)\n)", "".join(items) + "\t(embedded_fonts no)\n)")


def edited(design: Design, *edits: EditOp) -> Design:
    return apply_edits(design, list(edits))


def connect(ref: str, pin: str, net: str) -> EditOp:
    return EditOp(op="connect", ref=ref, pin=pin, net=net)


def changed(before: str, after: str) -> tuple[list[str], list[str]]:
    """Lines taken out and put in."""
    out, new = [], []
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0):
        if line[:3] not in ("---", "+++", "@@ "):
            (out if line[0] == "-" else new).append(line[1:].strip())
    return out, new


def items(text: str) -> Counter:
    return Counter(json.dumps(x) for x in parse(text)[1:])


def same_copper(a: Design, b: Design) -> bool:
    def rows(d: Design, name: str) -> Counter:
        found = Counter()
        for item in getattr(d.board, name):
            row = item.model_dump(exclude={"filled"})
            if name == "tracks":
                ends = sorted([(row.pop("x1"), row.pop("y1")), (row.pop("x2"), row.pop("y2"))])
                row["ends"] = ends
            found[json.dumps(row)] += 1
        return found

    return all(rows(a, x) == rows(b, x) for x in ("pads", "tracks", "vias", "zones", "copper"))


@pytest.fixture
def source(tmp_path) -> Path:
    path = decorated(tmp_path)
    path.write_text(with_items(path.read_text(), POUR, TEARDROP))
    return path


# No change


def test_no_change_gives_the_same_bytes(source, tmp_path):
    d = load(source)
    assert patch_kicad_pcb(d, tmp_path / "out.kicad_pcb") == []
    assert (tmp_path / "out.kicad_pcb").read_bytes() == source.read_bytes()


def odd_files() -> dict[str, bytes]:
    text = with_items(plain(), POUR, TEARDROP)
    flat = re.sub(r"\n\t*", " ", text)
    return {
        "crlf": text.replace("\n", "\r\n").encode(),
        "one line": flat.encode(),
        "blank lines": text.replace("\n\t(", "\n\n   \t(").encode(),
        "no newline at the end": text.rstrip().encode(),
        "not utf-8": text.replace('"my \\"pour\\""', '"caf\xe9"').encode("latin-1"),
        "unknown items": with_items(
            text, '\t(barcode (at 1 2) (text "a (b") (new_thing "x\\\\" |KLUv/aBn\ng== | 0x1F))\n'
        ).encode(),
    }


@pytest.mark.parametrize("name", odd_files())
def test_odd_files_stay_as_they_are_and_can_be_patched(tmp_path, name):
    data = odd_files()[name]
    path = tmp_path / "in.kicad_pcb"
    path.write_bytes(data)
    d = load(path)
    patch_kicad_pcb(d, tmp_path / "same.kicad_pcb")
    assert (tmp_path / "same.kicad_pcb").read_bytes() == data

    patch_kicad_pcb(
        edited(d, EditOp(op="set_value", ref="R1", value='2k "x"')), tmp_path / "v.kicad_pcb"
    )
    want = data.replace(b'"Value" "1k"', b'"Value" "2k \\"x\\""')
    assert want != data and (tmp_path / "v.kicad_pcb").read_bytes() == want

    e = edited(d, connect("U1", "4", "GND"))
    e.board.tracks.append(Track(net="GND", x1=117, y1=111, x2=117, y2=112, width=0.2, layer="F.Cu"))
    patch_kicad_pcb(e, tmp_path / "net.kicad_pcb")
    after = (tmp_path / "net.kicad_pcb").read_bytes()
    assert same_copper(load(tmp_path / "net.kicad_pcb"), e)
    if b"\r\n" in data:
        assert after.count(b"\n") == after.count(b"\r\n")


@pytest.mark.parametrize("name", TEMPLATES)
def test_template_boards_come_out_identical(tmp_path, name):
    folders = [p.parent / "template" / name for p in library_dirs()]
    source = next((b for f in folders for b in f.glob("*.kicad_pcb")), None)
    if source is None:
        pytest.skip("KiCad's templates are not installed")
    patch_kicad_pcb(load(source), tmp_path / "out.kicad_pcb")
    assert (tmp_path / "out.kicad_pcb").read_bytes() == source.read_bytes()


# One kind of change at a time


def test_a_pad_changes_only_its_net_line():
    text = plain()
    d = read(text)
    e = edited(d, connect("U1", "4", "GND"))
    after, notes = patch_text(text, d, e)
    assert notes == []
    assert changed(text, after) == (['(net 5 "unconnected-(U1-NC-Pad4)")'], ['(net 2 "GND")'])
    assert same_copper(read(after), e) and read(after).parts == e.parts


def test_a_new_net_is_declared_once():
    text, name = plain(), 'my "new" net (1)'
    d = read(text)
    e = edited(d, connect("U1", "4", name))
    after, _ = patch_text(text, d, e)
    quoted = 'my \\"new\\" net (1)'
    assert changed(text, after)[1] == [f'(net 6 "{quoted}")'] * 2
    assert read(after).part("U1").pin("4").net == name


def test_a_pin_is_disconnected():
    text = plain()
    d = read(text)
    e = edited(d, EditOp(op="disconnect", ref="J2", pin="1"))
    after, _ = patch_text(text, d, e)
    out, new = changed(text, after)
    assert new == [] and '(net 1 "+3V3")' in out
    assert same_copper(read(after), e)


def test_a_pad_without_a_net_gets_one():
    text = plain().replace('\t\t\t(net 5 "unconnected-(U1-NC-Pad4)")\n', "")
    d = read(text)
    assert d.part("U1").pin("4").net is None
    after, _ = patch_text(text, d, edited(d, connect("U1", "4", "GND")))
    assert changed(text, after) == ([], ['(net 2 "GND")'])


def test_the_mark_for_an_open_pin_goes_with_its_first_connection():
    text = plain().replace(
        '(net 5 "unconnected-(U1-NC-Pad4)")',
        '(net 5 "unconnected-(U1-NC-Pad4)")\n\t\t\t(pintype "passive+no_connect")',
    )
    d = read(text)
    e = edited(d, connect("U1", "4", "GND"))
    after, _ = patch_text(text, d, e)
    assert '(pintype "passive")' in changed(text, after)[1]
    assert read(after).parts == e.parts


def test_tracks_and_vias_come_and_go():
    text = plain()
    d = read(text)
    e = d.model_copy(deep=True)
    gone, via = e.board.tracks.pop(3), e.board.vias.pop(0)
    e.board.tracks.append(Track(net="VIN", x1=101, y1=101, x2=102, y2=101, width=0.3, layer="B.Cu"))
    e.board.vias.append(Via(net="GND", x=103, y=103, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"]))
    after, notes = patch_text(text, d, e)
    assert notes == [] and same_copper(read(after), e)
    before, now = items(text), items(after)
    out, new = [json.loads(x) for x in before - now], [json.loads(x) for x in now - before]
    assert sorted(x[0] for x in out) == sorted(x[0] for x in new) == ["segment", "via"]
    seg = next(x for x in out if x[0] == "segment")
    assert [float(v) for v in node(seg, "start")[1:]] == [gone.x1, gone.y1]
    assert [float(v) for v in node(next(nodes(out, "via")), "at")[1:]] == [via.x, via.y]
    # Lines of other items keep their order too.
    a, b = changed(text, after)
    assert len(a) == len(b) == 16


ARC = f"""	(arc (start 110 104) (mid 112 106) (end 114 104) (width 0.2) (layer "F.Cu") (net 4)
		(uuid "{ID.format(0x30)}"))
	(group "bend" (uuid "{ID.format(0x31)}") (members "{ID.format(0x30)}" "{ID.format(0xFF)}"))
"""


def test_an_arc_stays_an_arc_unless_a_piece_of_it_goes():
    text = with_items(plain(), ARC)
    d = read(text)
    pieces = [i for i, t in enumerate(d.board.tracks) if t.y1 >= 104 and t.y2 >= 104 and t.width == 0.2
              and t.net == "VIN"]  # fmt: skip
    assert len(pieces) > 4
    e = d.model_copy(deep=True)
    del e.board.tracks[pieces[0]]
    after, _ = patch_text(text, d, e)
    assert "(arc " not in after and same_copper(read(after), e)
    [group] = nodes(parse(after), "group")
    assert len(node(group, "members")) == 1 + len(pieces) - 1 + 1

    e = d.model_copy(deep=True)
    e.board.tracks = [t for i, t in enumerate(e.board.tracks) if i not in pieces]
    after, _ = patch_text(text, d, e)
    [group] = nodes(parse(after), "group")
    assert node(group, "members")[1:] == [ID.format(0xFF)]
    assert "(arc" not in after


def test_a_group_goes_with_its_last_member():
    only = ARC.replace(f' "{ID.format(0xFF)}"', "")
    text = with_items(plain(), only)
    d = read(text)
    e = d.model_copy(deep=True)
    e.board.tracks = d.board.tracks[: len(read(plain()).board.tracks)]
    after, _ = patch_text(text, d, e)
    assert after == plain()


def test_a_value_changes_in_its_own_line_only(source):
    text = source.read_text()
    d = read(text)
    after, _ = patch_text(text, d, edited(d, EditOp(op="set_value", ref="R1", value="4k7")))
    assert changed(text, after) == (['(property "Value" "1k"'], ['(property "Value" "4k7"'])


@pytest.fixture(scope="module")
def shape():
    try:
        return load_part("Capacitor_SMD:C_0805_2012Metric")
    except PartError:
        pytest.skip("KiCad's libraries are not installed")


def cap(ref: str, at: Placement) -> Part:
    pins = [Pin(number="1", net="VIN"), Pin(number="2", net="GND")]
    return Part(
        ref=ref, value="10uF", footprint="Capacitor_SMD:C_0805_2012Metric", pins=pins, placement=at
    )


def test_a_part_is_added_and_nothing_else_moves(shape):
    text = plain()
    d = read(text)
    e = d.model_copy(deep=True)
    part = cap("C9", Placement(x=108, y=115, rotation=90))
    e.parts.append(part)
    e.nets = build_nets(e.parts)
    e.board.pads += place(shape, "C9", part.placement, {"1": "VIN", "2": "GND"})
    after, notes = patch_text(text, d, e)
    assert notes == []
    [made] = [json.loads(x) for x in items(after) - items(text)]
    assert not items(text) - items(after) and changed(text, after)[0] == []
    assert made[0] == "footprint" and any("F.SilkS" in str(x) for x in made)
    assert read(after).part("C9").pin("1").net == "VIN"


def test_a_footprint_is_replaced_and_keeps_its_links(shape):
    text = plain()
    d = read(text)
    old = next(f for f in nodes(parse(text), "footprint") if '"C1"' in json.dumps(f))
    e = edited(d, EditOp(op="set_footprint", ref="C1", footprint="Capacitor_SMD:C_0805_2012Metric"))
    with pytest.raises(ExportError, match="C1 needs a place and pads"):
        patch_text(text, d, e)
    e.board.pads += place(shape, "C1", e.part("C1").placement, {"1": "VIN", "2": "GND"})
    after, notes = patch_text(text, d, e)
    assert notes == []
    [made] = [json.loads(x) for x in items(after) - items(text)]
    assert made[1].endswith("C_0805_2012Metric")
    for name in ("uuid", "path", "sheetname", "sheetfile"):
        assert node(made, name) == node(old, name)
    assert {p[1] for p in nodes(old, "property")} <= {p[1] for p in nodes(made, "property")}


def test_a_footprint_that_no_library_has_is_refused(shape):
    d = read(plain())
    e = d.model_copy(deep=True)
    part = cap("C9", Placement(x=108, y=115))
    part.footprint = "Nowhere:C_0805"
    e.parts.append(part)
    e.board.pads += place(shape, "C9", part.placement, {"1": "VIN", "2": "GND"})
    with pytest.raises(ExportError, match="was not found"):
        patch_text(plain(), d, e)


# Zones, teardrops, groups


def test_a_pour_loses_its_fill_only_when_an_edit_comes_near(source):
    text = source.read_text()
    d = read(text)
    e = edited(d, connect("U1", "4", "GND"))
    after, notes = patch_text(text, d, e)
    assert notes == []
    out, new = changed(text, after)
    assert new == ['(net 2 "GND")'] and "(filled_polygon" in out and len(out) == 7

    far = POUR.replace("xy 1", "xy 3").replace("GND", "far")
    text = with_items(plain(), far.replace("(net 2)", "(net 3)").replace('"far"', '"LED_A"'))
    d = read(text)
    after, _ = patch_text(text, d, edited(d, connect("U1", "4", "GND")))
    assert len(changed(text, after)[0]) == 1


def test_a_fill_given_with_the_design_is_written(source):
    text = source.read_text()
    d = read(text)
    e = d.model_copy(deep=True)
    pour = next(z for z in e.board.zones if z.net == "GND")
    pour.filled = {"F.Cu": [[(110, 110), (112, 110), (112, 112)]]}
    after, _ = patch_text(text, d, e)
    out, new = changed(text, after)
    assert out == ["(xy 101 101) (xy 103 101) (xy 103 103)"]
    assert new == ["(xy 110 110) (xy 112 110) (xy 112 112)"]
    assert next(z for z in read(after).board.zones if z.net == "GND").filled == pour.filled


def test_a_teardrop_goes_with_its_track(source):
    text = source.read_text()
    d = read(text)
    e = d.model_copy(deep=True)
    e.board.tracks = [t for t in e.board.tracks if (t.x2, t.y2) != (104, 108)]
    after, notes = patch_text(text, d, e)
    assert "teardrop" not in "".join(changed(text, after)[1]) and "$teardrop" not in after
    assert len(notes) == 1 and "teardrop" in notes[0]
    e = d.model_copy(deep=True)
    e.board.tracks = [t for t in e.board.tracks if t.net != "LED_A"]
    after, notes = patch_text(text, d, e)
    assert "$teardrop" in after and notes == []


def test_only_the_gone_track_leaves_its_group(source):
    text = source.read_text()
    d = read(text)
    first = node(node(parse(text), "segment"), "uuid")[1]
    e = d.model_copy(deep=True)
    del e.board.tracks[0]
    after, _ = patch_text(text, d, e)
    a = {g[1]: node(g, "members")[1:] for g in nodes(parse(text), "group")}
    b = {g[1]: node(g, "members")[1:] for g in nodes(parse(after), "group")}
    assert a["logo"] != b["logo"] == [m for m in a["logo"] if m != first]
    assert a["outer"] == b["outer"] and a["lost"] == b["lost"]


# Names and versions


def test_the_file_keeps_its_own_net_names():
    text = plain().replace('"LED_A"', '"Net-(D1{slash}A)"')
    d = read(text)
    assert d.part("R1").pin("2").net == "Net-(D1/A)"
    ours = d.model_copy(deep=True)
    for item in (*ours.board.pads, *ours.board.tracks, *(p for x in ours.parts for p in x.pins)):
        item.net = "LED" if item.net == "Net-(D1/A)" else item.net
    ours.nets = build_nets(ours.parts)
    after, _ = patch_text(text, ours, edited(ours, connect("U1", "4", "LED")))
    assert changed(text, after)[1] == ['(net 3 "Net-(D1{slash}A)")']


def test_a_name_that_means_two_nets_is_refused():
    text = plain()
    d = read(text)
    for pin in (p for x in d.parts for p in x.pins):
        pin.net = {"VIN": "+3V3", "+3V3": "VIN"}.get(pin.net, pin.net)
    d.nets = build_nets(d.parts)
    with pytest.raises(ExportError, match="another net on the board"):
        patch_text(text, d, edited(d, connect("U1", "4", "VIN")))


def as_kicad_10(text: str) -> str:
    text = text.replace("(version 20241229)", "(version 20260206)", 1)
    names = dict(re.findall(r'\n\t\(net (\d+) "([^"]*)"\)', text))
    text = re.sub(r'\n\t\(net \d+ "[^"]*"\)', "", text)
    text = re.sub(r'\(net \d+ ("[^"]*")\)', r"(net \1)", text)
    text = re.sub(r'\(net (\d+)\) \(net_name "[^"]*"\)', lambda m: f'(net "{names[m[1]]}")', text)
    return re.sub(r"\(net (\d+)\)", lambda m: f'(net "{names[m[1]]}")', text)


def as_kicad_11(text: str) -> str:
    text = as_kicad_10(text).replace("(version 20260206)", "(version 20261031)", 1)
    return re.sub(
        r"(\n\t\t)\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)(?=\n\t\t\((?:descr|tags|property))",
        lambda m: f"{m[1]}(transform (translate {m[2]} {m[3]}) (rotate {m[4] or 0}) (scale 1 1))",
        text,
    )


def test_a_kicad_11_board_keeps_its_form_when_it_is_changed(source):
    text = as_kicad_11(with_items(plain(), POUR))
    assert text.count("(transform") == len(read(plain()).parts)
    d = read(text)
    assert [p.placement for p in d.parts] == [p.placement for p in read(plain()).parts]
    e = edited(d, connect("U1", "4", "a new net"), EditOp(op="set_value", ref="R1", value="2k"))
    after, _ = patch_text(text, d, e)
    assert same_copper(read(after), e) and '(net "a new net")' in after
    assert after.count("(transform") == text.count("(transform")


def test_kicad_10_files_get_nets_by_name(source):
    text = as_kicad_10(with_items(plain(), POUR))
    d = read(text)
    assert d.nets == read(plain()).nets
    e = edited(d, connect("U1", "4", "a new net"), EditOp(op="set_value", ref="R1", value="2k"))
    e.board.tracks.append(Track(net="VIN", x1=101, y1=101, x2=102, y2=101, width=0.3, layer="B.Cu"))
    after, _ = patch_text(text, d, e)
    new = changed(text, after)[1]
    assert '(net "a new net")' in new and '(net "VIN")' in new
    assert not re.search(r"\(net \d", after) and same_copper(read(after), e)


@pytest.mark.parametrize(
    ("number", "reason"), [("20271031", "newer than 11"), ("20171130", "older than 6")]
)
def test_other_versions_are_refused(tmp_path, number, reason):
    path = tmp_path / "in.kicad_pcb"
    path.write_text(plain().replace("20241229", number, 1))
    with pytest.raises(ExportError, match=reason):
        patch_kicad_pcb(load(path), tmp_path / "out.kicad_pcb")
    assert not (tmp_path / "out.kicad_pcb").exists()


def test_files_from_before_kicad_8_get_their_own_kind_of_id():
    text = plain().replace("20241229", "20221018", 1).replace("(uuid ", "(tstamp ")
    d = read(text)
    e = d.model_copy(deep=True)
    e.board.tracks[0] = e.board.tracks[0].model_copy(update={"width": 0.4})
    after, _ = patch_text(text, d, e)
    assert "(uuid" not in after and same_copper(read(after), e)


# Refusals


def refused(text: str, change, match: str) -> None:
    d = read(text)
    e = d.model_copy(deep=True)
    change(e)
    with pytest.raises(ExportError, match=match):
        patch_text(text, d, e)


def drop_track(e: Design) -> None:
    del e.board.tracks[0]


def test_locked_and_tuned_copper_is_refused():
    text = plain()
    first = re.search(r"\n\t\(segment\n.*?\n\t\)", text, re.DOTALL)[0]
    locked = text.replace(first, first.replace("(net 1)", "(locked yes)\n\t\t(net 1)"), 1)
    refused(locked, drop_track, "is locked")
    d = read(locked)
    assert patch_text(locked, d, edited(d, EditOp(op="set_value", ref="R1", value="2k")))[0]
    own = re.search(r'\(uuid "([^"]+)"', first)[1]
    tuned = with_items(text, f'\t(generated (uuid "{ID.format(0x40)}") (members "{own}"))\n')
    refused(tuned, drop_track, "length-tuning")


def test_what_cannot_be_patched_is_refused():
    text = with_items(plain(), POUR)

    def shift(e):
        e.board.pads[0].x += 1

    def outline(e):
        e.board.outline[0][0] = (99, 99)

    def zone(e):
        e.board.zones[0].polygon[0] = (102, 102)

    def field(e):
        e.parts[0].mpn = "ABC"

    def unplaced(e):
        e.parts[0].pins[0].net = "VIN"

    refused(text, shift, "moved or changed pads")
    refused(text, outline, "outline")
    refused(text, zone, "changed zone")
    refused(text, lambda e: e.board.zones.append(e.board.zones[0]), "new zone")
    refused(text, lambda e: e.parts.pop(), "removing")
    refused(text, field, "mpn")
    refused(text, unplaced, "its pad is not")


def test_a_source_that_changed_meanwhile_is_refused(tmp_path):
    path = tmp_path / "in.kicad_pcb"
    path.write_text(plain())
    d = load(path)
    path.write_text(plain().replace("(at 127 107)", "(at 128 107)"))
    with pytest.raises(ExportError, match="has changed since"):
        patch_kicad_pcb(d, tmp_path / "out.kicad_pcb", original=d)


def test_a_file_is_never_replaced(tmp_path):
    d = load(ENABLE_LOW)
    with pytest.raises(FileExistsError):
        patch_kicad_pcb(d, ENABLE_LOW)
    out = tmp_path / "out.kicad_pcb"
    out.with_suffix(".kicad_pro").write_text("{}")
    with pytest.raises(FileExistsError):
        patch_kicad_pcb(d, out, machine=get_machine("generic-fab"))
    assert not out.exists()


# The text layer


def test_a_missing_bracket_that_kicad_writes_is_understood():
    root = parse_spans("(a (teardrops (curved_edges no)filter_ratio 0.9) (enabled yes)) (b))")
    assert node(root, "b") == ["b"] and node(root, "teardrops")[2] == ["filter_ratio", "0.9"]


def test_overlapping_edits_are_refused():
    edits = Edits("(a (b) (c))")
    edits.replace((3, 10), "x")
    edits.replace((4, 5), "y")
    with pytest.raises(ExportError, match="same place"):
        edits.apply()


# KiCad's own view


def drc(path: Path) -> Counter:
    out = run_kicad_cli(["pcb", "drc", "--format", "json", "--severity-all"], path,
                        path.with_suffix(".drc.json"))  # fmt: skip
    found = json.loads(out.read_text())
    return Counter(
        (v["type"], *sorted(i["description"] for i in v["items"]))
        for kind in ("violations", "unconnected_items")
        for v in found[kind]
    )


@kicad
def test_kicad_finds_only_what_the_edit_explains(source, tmp_path):
    source.with_suffix(".kicad_dru").write_text(
        '(version 1)\n(rule "wide" (constraint track_width (min 0.1mm)))\n'
    )
    d = load(source)
    raw, out, base = (tmp_path / f"{x}.kicad_pcb" for x in ("raw", "out", "base"))
    source.with_name("bare.kicad_pcb").write_text(
        re.sub(r"\n\t\t\(filled_polygon.*?\n\t\t\)", "", source.read_text(), flags=re.DOTALL)
    )
    refill_zones(source.with_name("bare.kicad_pcb"), base)
    e = edited(d, connect("U1", "4", "GND"), EditOp(op="set_value", ref="R1", value="2k"))
    assert patch_kicad_pcb(e, raw, original=d) == []
    refill_zones(raw, out)
    new = drc(out) - drc(base)
    assert all("U1" in str(k) for k in new)
    found = load(out)
    assert found.parts == e.parts and same_copper(found, e)
    pour = next(z for z in found.board.zones if z.net == "GND")
    assert sum(len(p) for p in pour.filled["F.Cu"]) > 100


@kicad
@pytest.mark.parametrize("saved_as", ["20240108", "20241229"])
def test_kicad_accepts_a_new_and_a_replaced_footprint(shape, tmp_path, saved_as):
    source, out = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    source.write_text(plain().replace("20241229", saved_as, 1))
    d = load(source)
    e = edited(d, EditOp(op="set_footprint", ref="C1", footprint="Capacitor_SMD:C_0805_2012Metric"))
    part = cap("C9", Placement(x=108, y=115, rotation=90, side="bottom"))
    e.parts.append(part)
    e.nets = build_nets(e.parts)
    nets = {"1": "VIN", "2": "GND"}
    e.board.pads += place(shape, "C9", part.placement, nets)
    e.board.pads += place(shape, "C1", e.part("C1").placement, nets)
    assert patch_kicad_pcb(e, out, original=d) == []
    new = drc(out) - drc(source)
    assert all(re.search(r"\bC[19]\b", str(k)) for k in new)
    assert not any(k[0].startswith("lib_") for k in new)


@kicad
def test_refilling_leaves_all_other_text_alone(source, tmp_path):
    text = source.read_text()
    text = re.sub(r"\n\t\t\(filled_polygon.*?\n\t\t\)", "", text, flags=re.DOTALL)
    text = text.replace("\t\t(filled_areas_thickness no)\n", "", 1)
    raw, out = tmp_path / "raw.kicad_pcb", tmp_path / "out.kicad_pcb"
    raw.write_text(text)
    refill_zones(raw, out)
    gone, new = changed(text, out.read_text())
    assert gone == [] and {x.split(" ")[0] for x in new} <= {
        "(filled_polygon", "(layer", "(pts", "(xy", ")", "(filled_areas_thickness", "(island"
    }  # fmt: skip
    again = tmp_path / "again.kicad_pcb"
    refill_zones(out, again)
    assert again.read_bytes() == out.read_bytes()


def test_a_teardrop_that_kicad_draws_anew_is_filled_to_its_outline(tmp_path, monkeypatch):
    bare = re.sub(r"\n\t\t\(filled_polygon.*?\n\t\t\)", "", POUR, flags=re.DOTALL)
    path, out = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    path.write_text(with_items(plain(), bare, TEARDROP))
    monkeypatch.setattr("freppy.export.fill._major", lambda: 11)
    made = with_items(plain(), POUR)
    monkeypatch.setattr("freppy.export.fill.fill_zones", lambda _, target: target.write_text(made))
    refill_zones(path, out)
    drop = next(z for z in load(out).board.zones if z.net == "VIN")
    [copper] = drop.filled["F.Cu"]
    assert sorted(copper) == sorted(drop.polygon) and len(copper) == 5
    monkeypatch.setattr(
        "freppy.export.fill.fill_zones", lambda _, target: target.write_text(plain())
    )
    with pytest.raises(ExportError, match="does not match"):
        refill_zones(path, tmp_path / "other.kicad_pcb")


def test_a_kicad_10_pour_cannot_be_filled_by_kicad_9(tmp_path, monkeypatch):
    text = as_kicad_10(
        with_items(plain(), re.sub(r"\n\t\t\(filled_polygon.*?\n\t\t\)", "", POUR, flags=re.DOTALL))
    )
    path = tmp_path / "in.kicad_pcb"
    path.write_text(text)
    monkeypatch.setattr("freppy.export.fill._major", lambda: 9)
    with pytest.raises(ExportError, match="newer KiCad than the installed"):
        refill_zones(path, tmp_path / "out.kicad_pcb")
    assert not (tmp_path / "out.kicad_pcb").exists()


def test_a_via_through_all_layers_is_one_via_however_its_span_is_written():
    from freppy.export.patch import _via_key

    via = Via(net="A", x=1, y=2, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"])
    whole = via.model_copy(update={"layers": ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]})
    blind = via.model_copy(update={"layers": ["F.Cu", "In1.Cu"]})
    assert _via_key(via) == _via_key(whole) == _via_key(via.model_copy(update={"layers": ["*.Cu"]}))
    assert _via_key(blind) != _via_key(via)
