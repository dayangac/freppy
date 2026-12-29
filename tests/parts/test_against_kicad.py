from __future__ import annotations

import json
import subprocess

import numpy as np
import pytest

from freppy.frep import Polygon, Union
from freppy.ingest import kicad_environment
from freppy.ingest.pad_shapes import read_pad
from freppy.ingest.sexpr import children, parse
from freppy.parts import to_field
from freppy.parts.kicad import load_file, pad_loops
from freppy.parts.outline import box, turn

# These libraries hold every pad shape the installation has.
LIBRARIES = [
    "Battery", "Fiducial", "Inductor_SMD", "Module", "NetTie", "Package_TO_SOT_SMD", "RF_Antenna",
    "RF_Module", "Connector_USB", "Button_Switch_SMD", "Potentiometer_SMD",
]  # fmt: skip

ORACLE = """
import json, os, random, sys
import pcbnew
plug = pcbnew.PCB_IO_MGR.PluginFind(pcbnew.PCB_IO_MGR.KICAD_SEXP)
random.seed(1)
with open(sys.argv[1], "w") as out:
    for library in sys.argv[2:]:
        for name in sorted(n[:-10] for n in os.listdir(library) if n.endswith(".kicad_mod")):
            pads = []
            for p in plug.FootprintLoad(library, name, False).Pads():
                copper = list(p.GetLayerSet().CuStack())
                layer = copper[0] if copper else pcbnew.F_Cu
                poly = p.GetEffectivePolygon(layer, pcbnew.ERROR_INSIDE)
                b, d, at = poly.BBox(), p.GetDrillSize(), p.GetPosition()
                points = []
                for _ in range(12):
                    q = pcbnew.VECTOR2I(random.randint(b.GetX(), b.GetRight()),
                                        random.randint(b.GetY(), b.GetBottom()))
                    if not poly.CollideEdge(q, None, 10000):
                        points.append([q.x / 1e6, q.y / 1e6, poly.Contains(q)])
                pads.append({
                    "number": p.GetNumber(), "copper": bool(copper), "points": points,
                    "box": [v / 1e6 for v in (b.GetX(), b.GetY(), b.GetRight(), b.GetBottom())],
                    "drill": [d.x / 1e6, d.y / 1e6], "at": [at.x / 1e6, at.y / 1e6],
                    "plated": p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH,
                })
            out.write(json.dumps([library, name, pads]) + "\\n")
"""


def test_pads_match_kicads_own_geometry(library, pcbnew_python, tmp_path):
    out = tmp_path / "oracle.jsonl"
    folders = [str(library / f"{n}.pretty") for n in LIBRARIES]
    with kicad_environment() as env:
        subprocess.run(
            [pcbnew_python, "-c", ORACLE, str(out), *folders],
            check=True, capture_output=True, env=env,
        )  # fmt: skip
    count, shapes = 0, set()
    for line in out.read_text().splitlines():
        folder, name, wanted = json.loads(line)
        found = load_file(library / folder / f"{name}.kicad_mod")
        assert len(found.pads) == len(wanted), name
        for p, w in zip(found.pads, wanted, strict=True):
            where = f"{name} pad {p.number}"
            loops = pad_loops(p)
            assert p.number == w["number"], where
            assert np.allclose(box([q for x in loops for q in x]), w["box"], atol=0.006), where
            assert np.allclose(
                [p.drill or 0, p.drill_height or p.drill or 0], w["drill"], atol=1e-5
            ), where
            if p.drill:
                dx, dy = turn(*p.drill_offset, p.rotation)
                assert np.allclose([p.x + dx, p.y + dy], w["at"], atol=1e-5), where
            assert p.plated == w["plated"], where
            assert any(n.endswith(".Cu") for n in p.layers) == w["copper"], where
            if w["points"]:
                x, y, inside = np.array(w["points"], float).T
                field = Union(tuple(Polygon((tuple(q),)) for q in loops))
                assert np.array_equal(field.distance(x, y) < 0, inside > 0), where
            count += 1
            shapes.add(p.shape)
    assert count > 5000
    assert shapes == {"rect", "roundrect", "circle", "oval", "custom", "trapezoid"}


def test_field_agrees_with_the_pad_outlines(library):
    """`to_field` draws rounded pads directly; the outlines are what KiCad was compared with."""
    for name in ("Module.pretty/RaspberryPi_Pico_Common_Unspecified",
                 "Package_TO_SOT_SMD.pretty/SOT-23",
                 "Connector_USB.pretty/USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal",
                 "RF_Antenna.pretty/Pulse_W3011"):  # fmt: skip
        part = load_file(library / f"{name}.kicad_mod")
        front = [p for p in part.pads if {"F.Cu", "*.Cu", "F&B.Cu"} & set(p.layers)]
        front = [p for p in front if p.plated or max(p.width, p.height) > p.drill + 1e-6]
        field = to_field(part, "F.Cu")
        outlines = Union(tuple(Polygon((tuple(q),)) for p in front for q in pad_loops(p)))
        x0, y0, x1, y1 = field.bounds()
        x, y = np.meshgrid(np.linspace(x0 - 1, x1 + 1, 150), np.linspace(y0 - 1, y1 + 1, 150))
        a, b = field.distance(x, y), outlines.distance(x, y)
        outside = (a > 0) & (b > 0)
        assert np.abs(a - b)[outside].max() < 0.006, name
        assert not ((a > 0.006) & (b < 0) | (b > 0.006) & (a < 0)).any(), name


@pytest.mark.parametrize("name", ["SOT-23", "SOT-223"])
def test_field_tags(library, name):
    from freppy.parts import load_part

    part = load_part(f"Package_TO_SOT_SMD:{name}")
    field = to_field(part)
    for p in part.pads:
        _, who = field.owner(p.x, p.y)
        tag = field.leaves[int(who)].tag
        assert (tag.ref, tag.pin, tag.layer) == (name, p.number, "F.Cu")


def _off(points, loop) -> float:
    """How far the corners of one outline lie from another one."""
    p, a = np.array(points)[:, None], np.array(loop)
    b = np.roll(a, -1, 0) - a
    t = np.clip(((p - a) * b).sum(2) / np.maximum((b * b).sum(1), 1e-18), 0, 1)
    return float(np.hypot(*(p - a - t[..., None] * b).transpose(2, 0, 1)).min(1).max())


def test_board_and_library_readers_agree(library):
    """Boards and libraries have a pad reader each; they must give the same copper."""
    count, outlines = 0, 0
    for folder in LIBRARIES:
        for path in sorted((library / f"{folder}.pretty").glob("*.kicad_mod")):
            mine = load_file(path).pads
            root = parse(path.read_text(encoding="utf-8"))
            theirs = [p for p in map(read_pad, children(root, "pad")) if p]
            assert len(mine) == len(theirs), path.name
            for a, b in zip(mine, theirs, strict=True):
                where = f"{path.stem} pad {a.number}"
                same = {"polygons", "x", "y", "corner", "drill_offset"}
                assert a.model_dump(exclude=same) == b.model_dump(exclude=same), where
                numbers = [(p.x, p.y, p.corner, *p.drill_offset) for p in (a, b)]
                assert np.allclose(*numbers, atol=1e-5), where
                assert len(a.polygons) == len(b.polygons), where
                for one, two in zip(a.polygons, b.polygons, strict=True):
                    assert max(_off(one, two), _off(two, one)) < 0.003, where
                    outlines += 1
                count += 1
    assert count > 5000 and outlines > 100
