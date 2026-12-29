from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest
from test_export import ENABLE_LOW, drc, kicad, kicad_python

from freppy.export import write_kicad_pcb
from freppy.export.sexpr import node, nodes, parse
from freppy.ingest import load
from freppy.parts.kicad import library_dirs

DRAWN = ("gr_line", "gr_arc", "gr_rect", "gr_circle", "gr_poly", "gr_curve")
PIXEL = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
EXTRA = """
	(gr_text "Rev \\"B\\"" (at 125 104 0) (layer "F.SilkS") (uuid "00000000-0000-4000-8000-000000000001")
		(effects (font (size 1 1) (thickness 0.15))))
	(gr_line (start 120 103) (end 122 103) (stroke (width 0.2) (type solid)) (layer "F.Cu") (net NET)
		(uuid "00000000-0000-4000-8000-000000000002"))
	(gr_line (start 120 112) (end 122 112) (stroke (width 0.2) (type solid)) (layer "User.3")
		(uuid "00000000-0000-4000-8000-000000000003"))
	(image (at 130 100) (layer "Dwgs.User") (scale 1) (data "PIXEL")
		(uuid "00000000-0000-4000-8000-000000000004"))
	(zone (net 0) (net_name "") (layers "F.Cu") (uuid "00000000-0000-4000-8000-000000000005")
		(hatch edge 0.5) (connect_pads (clearance 0)) (min_thickness 0.25)
		(keepout (tracks allowed) (vias allowed) (pads allowed) (copperpour not_allowed)
			(footprints allowed))
		(polygon (pts (xy 120 102) (xy 122 102) (xy 122 104))))
	(group "logo" (uuid "00000000-0000-4000-8000-000000000006")
		(members "00000000-0000-4000-8000-000000000001" "FOOTPRINT" "SEGMENT"
			"00000000-0000-4000-8000-0000000000ff"))
	(group "outer" (uuid "00000000-0000-4000-8000-000000000007")
		(members "00000000-0000-4000-8000-000000000006" "00000000-0000-4000-8000-000000000003"))
	(group "lost" (uuid "00000000-0000-4000-8000-000000000008")
		(members "00000000-0000-4000-8000-0000000000ff"))
"""
READ = """
import json, sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
print("@@" + json.dumps({
    "title": b.GetTitleBlock().GetTitle(),
    "kinds": sorted(type(d).__name__ + ":" + b.GetStandardLayerName(d.GetLayer()) for d in b.GetDrawings()),
    "nets": [d.GetNetname() for d in b.GetDrawings() if d.IsOnCopperLayer()],
    "groups": {g.GetName(): len(list(g.GetItems())) for g in b.Groups()},
}))
"""


def tops(path: Path) -> Counter:
    """Top-level items by kind, without the outline and what only counts nets."""
    found = Counter()
    for item in parse(path.read_text())[1:]:
        if item[0] in DRAWN and node(item, "layer")[1] == "Edge.Cuts":
            continue
        found[item[0]] += item[0] != "net"
    return +found


def decorated(folder: Path) -> Path:
    text = ENABLE_LOW.read_text()
    root = parse(text)
    gnd = next(i[1] for i in nodes(root, "net") if i[2] == "GND")
    extra = EXTRA.replace("NET", gnd).replace("PIXEL", PIXEL)
    extra = extra.replace("FOOTPRINT", node(node(root, "footprint"), "uuid")[1])
    extra = extra.replace("SEGMENT", node(node(root, "segment"), "uuid")[1])
    text = text.replace('(paper "A4")', '(paper "A3")\n\t(title_block (title "Low, \\"EN\\""))')
    text = text.replace('\t(embedded_fonts no)\n)', extra + "\t(embedded_fonts no)\n)")
    if '"User.3"' not in text.split("(setup")[0]:
        text = text.replace('(layers\n', '(layers\n\t\t(43 "User.3" user "Notes")\n', 1)
    path = folder / "source.kicad_pcb"
    path.write_text(text)
    return path


def read(path: Path) -> dict:
    return json.loads(kicad_python(READ, path).stdout.split("@@")[1])


@kicad
def test_unmodelled_items_are_carried(tmp_path):
    source, out = decorated(tmp_path), tmp_path / "out.kicad_pcb"
    notes = write_kicad_pcb(load(source), out)
    want = tops(source)
    want["group"] -= 1
    assert tops(out) == want
    before, after = read(source), read(out)
    assert after["title"] == 'Low, "EN"' and node(parse(out.read_text()), "paper")[1] == "A3"
    kinds = [k for k in before["kinds"] if not k.endswith("Edge.Cuts")]
    assert [k for k in after["kinds"] if not k.endswith("Edge.Cuts")] == kinds
    assert after["nets"] == before["nets"] == ["GND"]
    assert after["groups"] == {"logo": 3, "outer": 2}
    assert any("copper" in n and "gr_line" in n for n in notes)
    assert any("group" in n for n in notes)
    assert any("rule area" in n for n in notes)


def test_a_net_that_is_gone_is_dropped_from_copper(tmp_path):
    d = load(decorated(tmp_path))
    for net in d.nets:
        net.name = "0V" if net.name == "GND" else net.name
    for item in (*d.board.pads, *d.board.tracks, *d.board.vias, *d.board.zones):
        item.net = "0V" if item.net == "GND" else item.net
    notes = write_kicad_pcb(d, tmp_path / "out.kicad_pcb")
    root = parse((tmp_path / "out.kicad_pcb").read_text())
    [line] = [i for i in nodes(root, "gr_line") if node(i, "layer")[1] == "F.Cu"]
    assert node(line, "net") is None
    assert any("GND" in n for n in notes)


def test_ids_stay_unique_when_an_export_is_exported_again(tmp_path):
    d = load(decorated(tmp_path))
    for name in ("a", "b", "c"):
        path = tmp_path / f"{name}.kicad_pcb"
        write_kicad_pcb(d, path)
        ids = []

        def collect(tree, ids=ids):
            for item in tree:
                if isinstance(item, list):
                    ids += item[1:] if item[0] == "uuid" else []
                    collect(item)

        collect(parse(path.read_text()))
        assert len(ids) == len(set(ids))
        name = d.name
        d = load(path)
        d.name = name


def test_an_unreadable_source_is_reported(tmp_path):
    source = decorated(tmp_path)
    d = load(source)
    source.write_text(source.read_text().replace("20241229", "20211014", 1))
    notes = write_kicad_pcb(d, tmp_path / "a.kicad_pcb")
    assert any("drawings" in n and "source.kicad_pcb" in n for n in notes)
    source.unlink()
    notes = write_kicad_pcb(d, tmp_path / "b.kicad_pcb")
    assert any("drawings" in n and "source.kicad_pcb" in n for n in notes)


def stack(path: Path) -> tuple:
    root = parse(path.read_text())
    rows = [r[1:3] for r in node(root, "layers")[1:] if r[1].endswith(".Cu")]
    return rows, node(node(root, "setup"), "stackup"), node(node(root, "general"), "thickness")


# Arduino_Uno lists all 32 copper layers on the pads of a 2-layer board.
TEMPLATES = ["Arduino_Uno", "API_Series-500", "Arduino_Micro", "EuroCard160mmX100mm", "Edgeberry_Cartridge"]


@kicad
@pytest.mark.parametrize("name", TEMPLATES)
def test_template_boards_keep_their_items(tmp_path, name):
    folders = [p.parent / "template" / name for p in library_dirs()]
    source = next((b for f in folders for b in f.glob("*.kicad_pcb")), None)
    if source is None:
        pytest.skip("KiCad's templates are not installed")
    out = tmp_path / "out.kicad_pcb"
    write_kicad_pcb(load(source), out)
    assert tops(out) == tops(source)
    assert stack(out) == stack(source)
    a, b = read(source), read(out)
    a, b = ([k for k in x["kinds"] if not k.endswith("Edge.Cuts")] for x in (a, b))
    assert a == b
    assert drc(out, tmp_path)


def test_pads_naming_absent_layers_do_not_grow_the_stack(tmp_path):
    d = load(ENABLE_LOW)
    for pad in d.board.pads:
        if pad.drill:
            pad.layers = [*pad.layers, "In1.Cu", "In30.Cu"]
    for source in (d.source, "none"):
        d.source = source
        out = tmp_path / f"{len(source)}.kicad_pcb"
        notes = write_kicad_pcb(d, out)
        rows = [r[1] for r in node(parse(out.read_text()), "layers")[1:]]
        assert [r for r in rows if r.endswith(".Cu")] == ["F.Cu", "B.Cu"]
        assert not any("stackup" in n for n in notes)
        assert load(out).board.layers == ["F.Cu", "B.Cu"]
