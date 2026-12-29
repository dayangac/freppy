import math

import pytest

from bench.placement import strip
from freppy.frep import solve_report
from freppy.ingest import load
from tests.frep import compare
from tests.frep.compare import METHODS, Journal, _table, judge, read_case, shrink, write_board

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
    theirs = {(p.ref.removeprefix(compare.MARK), p.number): p for p in saved.board.pads}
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
    # One or two more legal boards do not spoil a pass on area, and do not pass on their own.
    assert _table(easy + hard[:2])["passes"]
    close = [result("e", (5, 5, 5), (0.58, 0.6, 0.7))]
    assert not _table(close + hard[:2])["passes"]
    assert _table([result("e", (5, 5, 5), (0.54, 0.6, 0.7))])["passes"]
    worse = [result("w", (2, 3, 1), (None, 0.9, None))]
    assert not _table(easy + worse)["passes"]


def test_a_pad_named_like_a_part_is_not_that_part(tmp_path):
    path = tmp_path / "board.kicad_pcb"
    parts = [("J1", 11, 18, 90, False), ("R1", 20, 20, 0, False), ("R2", 30, 20, 0, False)]
    board = text(parts).replace("(at 1.2 0.3 0)", "(at -0.9 0.3 0)").replace('pad "1"', 'pad "F2"')
    path.write_text(strip(board.replace('"A"', '"F0"')))
    case = read_case("t", path)
    program = shrink(case, 1)
    design = solve_report(program, seed=1, seconds=0.01).design
    for part, x in zip(design.parts[1:], (20, 32), strict=True):
        part.placement.x, part.placement.y, part.placement.rotation = x, 20, 0
    assert judge(case, program, design, tmp_path, True) == []


@pytest.fixture
def quick(monkeypatch):
    """A stand-in for the solver and KiCad that is legal down to 80% of the area."""
    calls = []

    def attempt(case, area, method, seed, seconds):
        calls.append((round(area, 4), method, seed))
        if len(calls) == quick.stop:
            raise KeyboardInterrupt
        return {"board": case.name, "area": round(area, 4), "method": method, "seed": seed,
                "legal": area > 0.8, "claimed": True, "call": len(calls)}  # fmt: skip

    quick = type("Quick", (), {"calls": calls, "stop": 0})
    monkeypatch.setattr(compare, "attempt", attempt)
    return quick


def test_an_interrupted_run_continues_where_it_stopped(case, quick, tmp_path):
    whole = compare.ladder((case, 5, 30, 0.1, tmp_path / "whole.jsonl"))
    order, path = list(quick.calls), tmp_path / "t.jsonl"
    assert whole["smallest"] == dict.fromkeys(METHODS, 0.95**4)
    quick.calls.clear()
    quick.stop = 20
    with pytest.raises(KeyboardInterrupt):
        compare.ladder((case, 5, 30, 0.1, path))
    before = path.read_text()
    assert before.count("\n") == 19
    path.write_text(before + '{"board": "t", "ar')
    quick.calls.clear()
    quick.stop = 0
    again = compare.ladder((case, 5, 30, 0.1, path))
    assert quick.calls == order[19:]
    assert path.read_text().startswith(before)
    assert again["smallest"] == whole["smallest"]
    assert [(r["area"], r["method"], r["seed"]) for r in again["rows"]] == order
    quick.calls.clear()
    assert compare.ladder((case, 5, 30, 0.1, path)) == again
    assert not quick.calls


def test_a_journal_belongs_to_one_set_of_files_and_settings(tmp_path):
    def opened(seeds):
        with Journal(tmp_path / "j", {"seeds": seeds}):
            return True

    with Journal(tmp_path / "j", {"seeds": 5}), pytest.raises(SystemExit, match="another run"):
        opened(5)
    assert opened(5)
    with pytest.raises(SystemExit, match="seeds"):
        opened(3)


def test_a_judge_that_keeps_failing_is_a_crash_of_that_attempt(case, monkeypatch):
    tries = []

    def broken(*args):
        tries.append(1)
        if len(tries) < works:
            raise RuntimeError("kicad-cli failed")
        return []

    monkeypatch.setattr(compare, "judge", broken)
    works = 9
    row = compare.attempt(case, 1.0, "shapes", 0, 5)
    assert not row["legal"] and "kicad-cli failed" in row["crash"] and len(tries) == 3
    tries.clear()
    works = 2
    row = compare.attempt(case, 1.0, "shapes", 0, 5)
    assert row["legal"] and "crash" not in row
