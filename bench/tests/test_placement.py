import json

from bench import placement
from bench.sexp import parse
from freppy.models import Board, Design


def part(ref, x, shape="fp_rect"):
    return (
        f'(footprint "L:F" (at {x} 5 90) (property "Reference" "{ref}") '
        f'({shape} (start 0 0) (end 1 1) (layer "F.CrtYd")) (pad "1" smd rect (at 0 0)))'
    )


BOARD = f"""(kicad_pcb (version 20240108)
  (gr_rect (start 0 0) (end 30 20) (layer "Edge.Cuts"))
  {part("R1", 1)} {part("J1", 2)} {part("U1", 3)} {part("FID1", 4)}
  (segment (start 1 1) (end 2 2)) (via (at 1 1)) (zone (net 1)))"""


def design(outline):
    return Design(name="d", format="kicad", source="s", board=Board(outline=[outline]))


def test_strip_moves_all_but_connectors_and_drops_copper():
    root = parse(placement.strip(BOARD))
    where = {placement._reference(f): placement._at_text(f) for f in root.children("footprint")}
    assert where == {"R1": "80 0 90", "J1": "2 5 90", "U1": "120 0 90", "FID1": "4 5 90"}
    assert not list(root.children("segment", "via", "zone"))
    assert list(root.children("gr_rect"))


def test_fiducials_are_not_parts():
    assert set(placement.parts(parse(BOARD))) == {"R1", "J1", "U1"}


def test_awkward_outline_or_round_parts():
    square = placement.parts(parse(BOARD))
    box = [(0, 0), (30, 0), (30, 20), (0, 20)]
    assert not placement.awkward(design(box), square)
    assert placement.awkward(design([(0, 0), (30, 0), (0, 20)]), square)
    round_part = placement.parts(parse(f"(kicad_pcb {part('C1', 1, 'fp_circle')})"))
    assert placement.awkward(design(box), round_part)


def test_a_withdrawn_board_is_replaced_by_the_next_one(tmp_path, monkeypatch):
    def row(name):
        return {"repo": f"https://github.com/{name}/x", "board": "b"}

    old = {
        "test": [row(f"t{n}") for n in range(placement.TEST - 1)],
        "practice": [row(f"p{n}") for n in range(placement.PRACTICE)],
        "withdrawn": [row("gone")],
        "log": [["seen/x", "b", "format"]],
    }
    listed = tmp_path / "placement.json"
    listed.write_text(json.dumps(old))
    monkeypatch.setattr(placement, "LISTED", listed)
    names = ["gone/y", "seen/x", "next/x", "later/x"]
    found = [{"full_name": n, "license": {"spdx_id": "MIT"}} for n in names]
    monkeypatch.setattr(placement, "pool", lambda pages: found if pages == (1,) else [])
    monkeypatch.setattr(placement, "repo_dir", lambda url: tmp_path)
    monkeypatch.setattr(placement, "_git", lambda args, repo: BOARD.encode())
    monkeypatch.setattr(placement, "_boards", lambda clone, commit: [("b", "blob")])
    monkeypatch.setattr(placement, "reject", lambda path: "")
    monkeypatch.setattr(placement, "load", lambda path: None)
    monkeypatch.setattr(placement, "awkward", lambda *a: False)
    placement.choose()
    new = json.loads(listed.read_text())
    assert new["test"][:-1] == old["test"]
    assert new["test"][-1]["repo"] == "https://github.com/next/x"
    assert (new["practice"], new["withdrawn"]) == (old["practice"], old["withdrawn"])
