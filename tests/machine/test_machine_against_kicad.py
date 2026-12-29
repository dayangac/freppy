import json
import math
import random
import re
from pathlib import Path

import pytest

from freppy.export import write_kicad_pcb
from freppy.ingest import load, run_kicad_cli
from freppy.machine import check_machine, get_machine
from freppy.models import Board, Design, Machine, Pad, Part, Pin, Placement, Track, Via

APP = Path("/Applications/KiCad/KiCad.app/Contents")
LIBRARY = APP / "SharedSupport/footprints"
pytestmark = pytest.mark.skipif(
    not (APP / "MacOS/kicad-cli").is_file() or not LIBRARY.is_dir(), reason="KiCad is not installed"
)
COPPER = ("clearance", "shorting_items", "hole_clearance")


def drc(path: Path) -> list[dict]:
    args = ["pcb", "drc", "--format", "json", "--severity-all", "--all-track-errors"]
    report = json.loads(run_kicad_cli(args, path, path.with_suffix(".json")).read_text())
    return [v for v in report["violations"] if v["type"] in COPPER]


def pairs_by_a_hole(seed: int) -> Design:
    """A grid of drilled items, each with one piece of foreign copper at a random distance."""
    r = random.Random(seed)
    board = Board(outline=[[(0, 0), (70, 0), (70, 70), (0, 70)]], layers=["F.Cu", "B.Cu"])
    near, drilled = [], []
    for cell in range(100):
        x, y = 5 + 6.5 * (cell % 10), 5 + 6.5 * (cell // 10)
        a = math.radians(r.uniform(0, 360))
        hole = {"ref": f"H{cell}", "x": x, "y": y, "rotation": r.choice([0, 30, 90])}
        kind = r.choice(["round", "slot", "bare", "via"])
        if kind == "via":
            board.vias.append(
                Via(net=f"H{cell}", x=x, y=y, size=1.2, drill=1, layers=["F.Cu", "B.Cu"])
            )
        elif kind == "bare":
            drilled.append(
                Pad(**hole, number="", width=1, height=1, drill=1, plated=False, shape="circle",
                    layers=["*.Cu", "*.Mask"])
            )  # fmt: skip
        else:
            long = 1.0 if kind == "round" else 2.0
            drilled.append(
                Pad(**hole, number="1", net=f"H{cell}", width=1.2, height=long + 0.2, drill=1,
                    drill_height=long, shape="oval", layers=["*.Cu", "*.Mask"])
            )  # fmt: skip
        away = r.uniform(0.8, 1.3) + (0.5 if kind == "slot" else 0)
        cx, cy, net = x + away * math.cos(a), y + away * math.sin(a), f"C{cell}"
        # Beside a bare hole KiCad measures from the hole of a via, not from its copper.
        copper = r.choice(["track", "pad"] if kind == "bare" else ["track", "pad", "via"])
        if copper == "track":
            dx, dy = -1.5 * math.sin(a), 1.5 * math.cos(a)
            board.tracks.append(
                Track(net=net, x1=cx - dx, y1=cy - dy, x2=cx + dx, y2=cy + dy, width=0.2,
                      layer=r.choice(["F.Cu", "B.Cu"]))
            )  # fmt: skip
        elif copper == "pad":
            near.append(
                Pad(ref=f"C{cell}", number="1", net=net, x=cx, y=cy, width=0.4, height=0.8,
                    rotation=r.choice([0, 45, 90]), layers=["F.Cu"])
            )  # fmt: skip
        else:
            board.vias.append(Via(net=net, x=cx, y=cy, size=0.4, drill=0.2, layers=["F.Cu", "B.Cu"]))
    # KiCad 9 misses a drilled pad that it meets before the other pad.
    board.pads = near + drilled
    parts = [
        Part(ref=p.ref, placement=Placement(x=p.x, y=p.y),
             pins=[Pin(number=p.number, net=p.net)] if p.number else [])
        for p in board.pads
    ]  # fmt: skip
    return Design(name="t", format="kicad", source="t", parts=parts, board=board)


def cells(texts) -> frozenset[str]:
    return frozenset(re.findall(r"\b[HC]\d+\b", " ".join(texts)))


def distance(text: str) -> float:
    found = re.search(r"(?:actual|is) ([\d.]+) mm", text)
    return float(found[1]) if found else 0


@pytest.mark.parametrize("seed", [1, 2])
def test_distances_to_holes_are_those_of_kicad(tmp_path, seed):
    machine = Machine(
        name="m", kind="fab", max_layers=2, min_track=0.1, min_gap=0.001, min_drill=0.1,
        min_hole_gap=0.5,
    )  # fmt: skip
    design = pairs_by_a_hole(seed)
    write_kicad_pcb(design, tmp_path / "b.kicad_pcb", machine)
    found = check_machine(design, machine)
    # KiCad gives a loose via the net of any pad it lies on, so touching pairs are left out.
    touching = {cells([f.title]) for f in found if f.rule == "machine.gap"}
    theirs, ours = {}, {}
    for v in drc(tmp_path / "b.kicad_pcb"):
        key = cells(i["description"] for i in v["items"])
        if key not in touching:
            gap = distance(v["description"])
            theirs[key] = min(gap, theirs.get(key, 9))
    for f in found:
        key = cells([f.title])
        if f.rule == "machine.hole_gap" and key not in touching:
            gap = distance(f.detail)
            ours[key] = min(gap, ours.get(key, 9))
    assert len(ours) > 20
    assert ours == pytest.approx(theirs, abs=2e-4)


def test_the_slack_is_that_of_kicad(tmp_path):
    machine = get_machine("oshpark-4layer").model_copy(update={"max_layers": 2})

    def tracks(gap):
        x = 10 + 0.2 + gap
        lines = [Track(net=n, x1=a, y1=5, x2=a, y2=15, width=0.2, layer="F.Cu")
                 for n, a in (("A", 10), ("B", x))]  # fmt: skip
        board = Board(outline=[[(0, 0), (20, 0), (20, 20), (0, 20)]], layers=["F.Cu", "B.Cu"])
        board.tracks = lines
        design = Design(name="t", format="kicad", source="t", board=board)
        path = tmp_path / f"{gap}.kicad_pcb"
        write_kicad_pcb(design, path, machine)
        return len(drc(path)), len(check_machine(design, machine))

    assert machine.min_gap == 0.127
    # KiCad's router leaves gaps that are short by exactly this much.
    assert tracks(0.1265) == (0, 0)
    assert tracks(0.1263) == (1, 1)


def on_a_board(footprint: Path) -> str:
    """The footprint as NT1 with a net of its own on every pad number."""
    text = footprint.read_text(encoding="utf-8")
    out, nets, last = [], {}, 0
    for m in re.finditer(r'\n\t\(pad "([^"]+)".*?\n(?=\t\))', text, re.DOTALL):
        number = nets.setdefault(m[1], len(nets) + 1)
        out += [text[last : m.end()], f'\t\t(net {number} "N{m[1]}")\n']
        last = m.end()
    body = "".join([*out, text[last:]]).replace('"REF**"', '"NT1"')
    body = body[body.index("\n") :].rstrip()
    names = " ".join(f'(net {i} "N{n}")' for n, i in nets.items())
    return (
        '(kicad_pcb (version 20241229) (generator "t") (layers (0 "F.Cu" signal) (2 "B.Cu" signal)'
        ' (1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user)) (net 0 "") '
        f'{names} (footprint "t:t" (at 50 50) {body})'
    )


@pytest.mark.parametrize(
    "name",
    [
        "NetTie.pretty/NetTie-2_THT_Pad0.3mm",
        "NetTie.pretty/NetTie-4_SMD_Pad0.5mm",
        "Package_SON.pretty/ST_PowerFLAT_HV-8_5x6mm",
        "Package_DFN_QFN.pretty/Vishay_PowerPAK_MLP44-24L",
        "Package_DFN_QFN.pretty/EPC_QFN-13-3EP_3.5x5mm_P0.5mm",
    ],
)
def test_pads_that_a_library_part_joins_are_no_fault(tmp_path, name):
    footprint = LIBRARY / f"{name}.kicad_mod"
    if not footprint.is_file():
        pytest.skip("not in this KiCad library")
    path = tmp_path / "b.kicad_pcb"
    path.write_text(on_a_board(footprint))
    design = load(path)
    assert design.parts[0].joined
    assert len({p.net for p in design.board.pads if p.net}) > 1
    machine = get_machine("jlcpcb-2layer")
    rules = {"min_clearance": machine.min_gap, "min_hole_clearance": machine.min_hole_gap}
    classes = [{"name": "Default", "priority": 2147483647, "clearance": machine.min_gap}]
    path.with_suffix(".kicad_pro").write_text(
        json.dumps({"board": {"design_settings": {"rules": rules}}, "meta": {"version": 3},
                    "net_settings": {"classes": classes, "meta": {"version": 4}}})
    )  # fmt: skip
    assert drc(path) == []
    assert [f for f in check_machine(design, machine) if "gap" in f.rule] == []
