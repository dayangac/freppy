from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_export import ENABLE_LOW, kicad, kicad_python

from freppy.export import fill_zones, write_kicad_pcb
from freppy.export.sexpr import node, nodes, parse
from freppy.ingest import load
from freppy.models import Zone

ZONE = """
	(zone (net {net}) (net_name "{name}") (layer "F.Cu") (uuid "00000000-0000-4000-8000-00000000000{i}")
		(name "pour {i}") (hatch full 0.7) (priority {i})
		(connect_pads (clearance {gap})) (min_thickness 0.35) (filled_areas_thickness no)
		(fill yes (thermal_gap 0.6) (thermal_bridge_width 0.7) (island_removal_mode 2)
			(island_area_min 5))
		(polygon (pts {pts})))
"""
COPPER = """
import json, sys, pcbnew
fills = []
for path in sys.argv[1:]:
    board = pcbnew.LoadBoard(path)
    fills.append({z.GetZoneName() or z.GetNetname(): pcbnew.SHAPE_POLY_SET(
        z.GetFilledPolysList(pcbnew.F_Cu)) for z in board.Zones()})
out = {}
for name in fills[0]:
    a, b = fills[0][name], fills[1].get(name, pcbnew.SHAPE_POLY_SET())
    odd = pcbnew.SHAPE_POLY_SET(a)
    odd.BooleanXor(b)
    out[name] = [a.Area() / 1e12, b.Area() / 1e12, odd.Area() / 1e12]
print("@@" + json.dumps(out))
"""


def box(x1, y1, x2, y2) -> str:
    return f"(xy {x1} {y1}) (xy {x2} {y1}) (xy {x2} {y2}) (xy {x1} {y2})"


@pytest.fixture
def overlapping(tmp_path) -> Path:
    """A big low-priority pour and a small one of another net on top of it."""
    text = ENABLE_LOW.read_text()
    root = parse(text)
    nets = {i[2]: i[1] for i in nodes(root, "net")}
    [edge] = nodes(root, "gr_rect")
    (x1, y1), (x2, y2) = (map(float, node(edge, k)[1:3]) for k in ("start", "end"))
    middle = (x1 + x2) / 2
    zones = ZONE.format(net=nets["GND"], name="GND", i=1, gap=0.5,
                        pts=box(x1 + 1, y1 + 1, x2 - 1, y2 - 1))  # fmt: skip
    zones += ZONE.format(net=nets["VIN"], name="VIN", i=2, gap=0.8,
                         pts=box(x1 + 2, y1 + 2, middle, y2 - 2))  # fmt: skip
    path = tmp_path / "source.kicad_pcb"
    path.write_text(text.replace("\t(embedded_fonts no)\n)", zones + "\t(embedded_fonts no)\n)"))
    return path


def compare(a: Path, b: Path) -> dict:
    filled = []
    for path in (a, b):
        filled.append(path.with_name(path.stem + "-filled.kicad_pcb"))
        fill_zones(path, filled[-1])
    return json.loads(kicad_python(COPPER, *filled).stdout.split("@@")[1])


def settings(path: Path) -> list:
    skip = ("net", "net_name", "polygon")
    return [
        [i for i in z if not isinstance(i, list) or i[0] not in skip]
        for z in nodes(parse(path.read_text()), "zone")
    ]


@kicad
def test_overlapping_zones_refill_to_the_same_copper(overlapping, tmp_path):
    out = tmp_path / "out.kicad_pcb"
    assert write_kicad_pcb(load(overlapping), out) == []
    copper = compare(overlapping, out)
    assert set(copper) == {"pour 1", "pour 2"}
    for source, exported, odd in copper.values():
        assert source > 20
        assert abs(source - exported) < 1e-6 and odd < 1e-6


@kicad
def test_a_saved_fill_is_never_copied(overlapping, tmp_path):
    fill_zones(overlapping, tmp_path / "filled.kicad_pcb")
    d = load(tmp_path / "filled.kicad_pcb")
    assert all(z.filled for z in d.board.zones)
    write_kicad_pcb(d, tmp_path / "out.kicad_pcb")
    assert "filled_polygon" not in (tmp_path / "out.kicad_pcb").read_text()


def test_settings_survive_a_new_net_name_and_a_new_outline(overlapping, tmp_path):
    d = load(overlapping)
    want = settings(overlapping)
    for item in (*d.nets, *d.board.pads, *d.board.tracks, *d.board.vias, *d.board.zones):
        key = "name" if item in d.nets else "net"
        if getattr(item, key) == "VIN":
            setattr(item, key, "5V")
    write_notes = write_kicad_pcb(d, tmp_path / "a.kicad_pcb")
    assert settings(tmp_path / "a.kicad_pcb") == want
    assert [n for n in write_notes if "was on VIN" in n and "5V" in n]
    assert {z.net for z in load(tmp_path / "a.kicad_pcb").board.zones} == {"GND", "5V"}

    d = load(overlapping)
    d.board.zones[1].polygon[0] = tuple(v + 0.5 for v in d.board.zones[1].polygon[0])
    notes = write_kicad_pcb(d, tmp_path / "b.kicad_pcb")
    assert settings(tmp_path / "b.kicad_pcb") == want
    assert any("another outline" in n for n in notes)
    assert load(tmp_path / "b.kicad_pcb").board.zones[1].polygon == d.board.zones[1].polygon


def test_an_unclear_match_gets_fixed_settings_and_a_note(overlapping, tmp_path):
    d = load(overlapping)
    first = d.board.zones[1]
    moved = [[(x + s, y + s) for x, y in first.polygon] for s in (0.3, 0.6)]
    d.board.zones[1:] = [Zone(net="VIN", layers=["F.Cu"], polygon=p) for p in moved]
    notes = write_kicad_pcb(d, tmp_path / "out.kicad_pcb")
    assert sum("fixed settings" in n for n in notes) == 2
    names = [node(z, "name") for z in nodes(parse((tmp_path / "out.kicad_pcb").read_text()), "zone")]
    assert [bool(n) for n in names] == [True, False, False]


def test_solid_zones_have_no_spokes(overlapping, tmp_path):
    d = load(overlapping)
    d.board.zones[0].solid = True
    d.board.zones.append(Zone(net="LED_A", layers=["B.Cu"], polygon=[(101, 101), (103, 101), (103, 103)], solid=True))
    write_kicad_pcb(d, tmp_path / "out.kicad_pcb")
    found = nodes(parse((tmp_path / "out.kicad_pcb").read_text()), "zone")
    pads = [node(z, "connect_pads") for z in found]
    assert [p[1] == "yes" for p in pads] == [True, False, True]
    assert node(pads[0], "clearance")[1] == "0.5"
    again = load(tmp_path / "out.kicad_pcb")
    assert [z.solid for z in again.board.zones] == [True, False, True]
    again.board.zones[0].solid = False
    write_kicad_pcb(again, tmp_path / "third.kicad_pcb")
    assert not load(tmp_path / "third.kicad_pcb").board.zones[0].solid
