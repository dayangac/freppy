import math

import pytest

from bench.placement import strip
from freppy.frep import solve_report
from freppy.ingest import load
from tests.frep.compare import METHODS, _table, read_case, shrink, write_board

PART = """(footprint "p" (layer "{layer}") (at {x} {y} {turn})
  (property "Reference" "{ref}" (at 0 0) (layer "F.SilkS"))
  (fp_rect (start -2 -1) (end 2 1) (stroke (width 0.05) (type solid)) (fill none) (layer "{yard}"))
  (pad "1" smd rect (at -1.2 0.3 {pad}) (size 1 0.6) (layers "{layer}") (net 1 "A"))
  (pad "2" smd rect (at 1.2 0.3 {pad}) (size 1 0.6) (layers "{layer}") (net 2 "B")))"""


def text(parts):
    body = [
        PART.format(
            ref=ref, x=x, y=y, turn=turn, pad=turn,
            layer="B.Cu" if back else "F.Cu", yard="B.CrtYd" if back else "F.CrtYd",
        )
        for ref, x, y, turn, back in parts
    ]  # fmt: skip
    return "\n".join([
        '(kicad_pcb (version 20241229) (generator "test") (layers (0 "F.Cu" signal)',
        '(2 "B.Cu" signal) (25 "Edge.Cuts" user) (31 "F.CrtYd" user) (29 "B.CrtYd" user))',
        '(net 0 "") (net 1 "A") (net 2 "B")',
        '(gr_rect (start 10 10) (end 40 30) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))',
        *body, '(segment (start 12 12) (end 14 12) (width 0.2) (layer "F.Cu") (net 1)))',
    ])  # fmt: skip


@pytest.fixture
def case(tmp_path):
    path = tmp_path / "board.kicad_pcb"
    parts = [("J1", 11, 18, 90, False), ("R1", 20, 20, 0, False), ("R2", 30, 20, 45, True)]
    path.write_text(strip(text(parts)))
    return read_case("t", path)


def test_only_what_the_strip_moved_is_movable(case):
    assert case.fixed == ["F0"]
    fixed = [c for c in case.program["constraints"] if c["kind"] == "fixed"]
    assert fixed == [{"kind": "fixed", "part": "F0", "x": 11, "y": 18, "rotation": 90}]
    assert case.program["nets"] == {"A": ["F0.0", "F1.0", "F2.0"], "B": ["F0.1", "F1.1", "F2.1"]}


def test_shrinking_keeps_a_fixed_part_on_its_edge(case):
    small = shrink(case, 0.25)
    (x0, y0), (x1, y1) = min(small.outline), max(small.outline)
    assert (x1 - x0, y1 - y0) == pytest.approx((15, 10))
    fixed = next(c for c in small.constraints if c.kind == "fixed")
    assert fixed.x == pytest.approx(11)
    assert (fixed.y - y0 - 2) / (10 - 4) == pytest.approx((18 - 10 - 2) / (20 - 4))


@pytest.mark.parametrize("area", [1, 0.6])
def test_the_written_board_has_the_solved_placement(case, area, tmp_path):
    program = shrink(case, area)
    result = solve_report(program, seed=1)
    assert result.ok
    path = tmp_path / "out.kicad_pcb"
    write_board(case, program, result.design, path, area == 1)
    saved = load(path)
    assert not saved.board.tracks
    size = [max(v) - min(v) for v in zip(*saved.board.outline[0], strict=True)]
    assert size == pytest.approx([30 * math.sqrt(area), 20 * math.sqrt(area)], abs=1e-4)
    theirs = {(p.ref, p.number): p for p in saved.board.pads}
    for ours in result.design.board.pads:
        p = theirs[ours.ref, str(int(ours.number) + 1)]
        assert (p.x, p.y) == pytest.approx((ours.x, ours.y), abs=1e-4)
        assert math.sin(math.radians(p.rotation - ours.rotation)) == pytest.approx(0, abs=1e-6)
        assert p.layers == ours.layers


def result(name, legal, smallest):
    rows = [
        {"board": name, "area": 1, "method": m, "seed": s, "legal": s < n, "claimed": s < n}
        for m, n in zip(METHODS, legal, strict=True)
        for s in range(5)
    ]
    return {"board": name, "smallest": dict(zip(METHODS, smallest, strict=True)), "rows": rows}


def test_pass_mark():
    easy = [result(f"e{n}", (5, 5, 5), (0.5, 0.6, 0.7)) for n in range(4)]
    table = _table(easy)
    assert table["better_box_method"] == "boxes"
    assert table["passes"] and table["less_area"] == pytest.approx(1 / 6, abs=1e-4)
    assert not _table([result("e", (5, 5, 5), (0.55, 0.6, 0.7))])["passes"]
    # Three legal seeds of five make a board legal; two do not.
    hard = [result(f"h{n}", (3, 2, 1), (0.9, None, None)) for n in range(3)]
    table = _table(easy + hard)
    assert table["extra_legal"] == 3 and table["solved_by_all"] == 4 and table["passes"]
    # Two more boards miss the mark even with a smaller area, as the rule asks for the same number.
    assert not _table(easy + hard[:2])["passes"]
