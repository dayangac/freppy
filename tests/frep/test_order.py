import pytest

from freppy.frep import BoardProgram, solve


def program(along="row", seed=0, turn=None):
    pads = [{"pin": "1", "x": -1.27, "y": 0, "width": 1.5, "height": 1.5},
            {"pin": "2", "x": 1.27, "y": 0, "width": 1.5, "height": 1.5}]  # fmt: skip
    refs = [f"D{n}" for n in range(1, 7)]
    parts = [{"ref": r, "pads": pads, "body": (4.6, 4)} for r in refs]
    if turn:
        parts[2]["rotations"] = [turn]
    # The nets pull the parts into another order than the one asked for.
    nets = {f"N{n}": [f"{a}.2", f"{b}.1"] for n, (a, b) in enumerate(zip(refs[::2], refs[1::2][::-1], strict=True))}
    size = {"width": 45, "height": 15} if along == "row" else {"width": 15, "height": 45}
    return BoardProgram.model_validate({
        "outline": size, "parts": parts, "nets": nets, "seed": seed, "starts": 8,
        "constraints": [{"kind": "align", "parts": refs, "along": along, "ordered": True}],
    })  # fmt: skip


@pytest.mark.parametrize("along", ["row", "column"])
@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("turn", [None, 90])
def test_an_ordered_row_reads_as_it_was_listed(along, seed, turn):
    design = solve(program(along, seed, turn))
    at = [design.part(f"D{n}").placement for n in range(1, 7)]
    line = [p.x if along == "row" else p.y for p in at]
    assert line == sorted(line) and len(set(line)) == 6
    assert len({p.y if along == "row" else p.x for p in at}) == 1
