import shutil

import pytest

from freppy.export import write_kicad_pcb
from freppy.ingest import apply_edits, load
from freppy.models import EditOp


@pytest.fixture
def board(tiny, tmp_path):
    copy = tmp_path / "tiny"
    shutil.copytree(tiny, copy)
    return copy / "tiny.kicad_pcb"


def _change(board, *pairs):
    text = board.read_text()
    for old, new in pairs:
        assert old in text
        text = text.replace(old, new)
    board.write_text(text)
    return load(board)


def _names(board):
    items = (*board.pads, *board.tracks, *board.vias, *board.zones, *board.copper)
    return {i.net for i in items if i.net}


def _disagreements(design):
    return [w for w in design.warnings if "out of step" in w]


def test_names_from_an_older_kicad_follow_the_netlist(board, tmp_path):
    before = load(board)
    after = _change(
        board,
        ('"/OUT{slash}A"', '"Net-(R1-Pad1)"'),
        ('"VCC"', '"Net-(J1-PadB12)"'),
        ('"unconnected-(U1A-+A-Pad3)"', '"Net-(U1-Pad3)"'),
    )
    assert after.board == before.board
    assert (after.parts, after.nets) == (before.parts, before.nets)
    assert _disagreements(after) == _disagreements(before) == []
    # J1 is only on the board, so its pin follows the board net it is on.
    assert after.part("J1").pin("B12").net == "VCC"


def test_swapped_names_are_put_right(board):
    before = load(board)
    after = _change(board, ('"GND"', '"X"'), ('"VCC"', '"GND"'), ('"X"', '"VCC"'))
    assert after.board.pads == before.board.pads and _disagreements(after) == []


def test_a_pin_on_another_net_is_kept_and_reported(board):
    old = '(net 1 "GND") (uuid "00000000-0000-4000-8000-000000000022")'
    new = '(net 4 "/load/MID") (uuid "00000000-0000-4000-8000-000000000022")'
    design = _change(board, ('"/OUT{slash}A"', '"Net-(R1-Pad1)"'), (old, new))
    pad = next(p for p in design.board.pads if (p.ref, p.number) == ("U1", "4"))
    assert (pad.net, design.part("U1").pin("4").net) == ("/load/MID", "GND")
    (warning,) = _disagreements(design)
    assert "U1.4 is on /load/MID on the board but on GND in the schematic" in warning
    assert "U1.1" not in warning and "/OUT/A" in _names(design.board)


def test_a_pin_without_a_net_on_the_board_is_reported(board):
    old = '(net 3 "/OUT{slash}A") (uuid "00000000-0000-4000-8000-000000000028")'
    design = _change(board, (old, '(uuid "00000000-0000-4000-8000-000000000028")'))
    (warning,) = _disagreements(design)
    assert "R1.1 is on no net on the board but on /OUT/A in the schematic" in warning


def test_a_rename_never_merges_two_board_nets(board):
    pad, via = (f'(uuid "00000000-0000-4000-8000-0000000000{n}")' for n in (29, 45))
    design = _change(
        board,
        ('(net 4 "/load/MID") ' + pad, '(net 6 "Net-(R1-Pad2)") ' + pad),
        ('(net 4 "/load/MID")\n', '(net 4 "/load/MID")\n  (net 6 "Net-(R1-Pad2)")\n'),
        ("(net 3) " + via, "(net 4) " + via),
    )
    assert {"/load/MID", "Net-(R1-Pad2)"} <= _names(design.board)
    (warning,) = _disagreements(design)
    assert "board net Net-(R1-Pad2) is /load/MID in the schematic" in warning


def test_a_board_with_old_names_can_be_exported(board, tmp_path):
    design = _change(board, ('"/OUT{slash}A"', '"Net-(R1-Pad1)"'))
    design = apply_edits(design, [EditOp(op="remove_part", ref="R2")])
    write_kicad_pcb(design, tmp_path / "out.kicad_pcb", None)
