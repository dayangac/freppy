import json
import shutil

import pytest

from freppy.ingest import load, native_checks, netlist
from freppy.ingest.kicad_cli import KicadWorkspace

OLD_NAMES = [
    ('"/OUT{slash}A"', '"Net-(R1-Pad1)"'),
    ('"unconnected-(U1A-+A-Pad3)"', '"Net-(U1-Pad3)"'),
]
U1_4 = '(uuid "00000000-0000-4000-8000-000000000022")'
MOVED = [(f'(net 1 "GND") {U1_4}', f'(net 4 "/load/MID") {U1_4}')]
MISMATCH = "U1.4 is on /load/MID on the board but on GND in the schematic"


@pytest.fixture
def project(tiny, tmp_path):
    copy = tmp_path / "tiny"
    shutil.copytree(tiny, copy)
    netlist.forget()

    def change(*pairs):
        board = copy / "tiny.kicad_pcb"
        text = board.read_text()
        for old, new in pairs:
            assert old in text
            text = text.replace(old, new)
        board.write_text(text)
        return board

    return change


@pytest.fixture
def exports(monkeypatch):
    seen, run = [], KicadWorkspace.run

    def counted(self, command, *args):
        seen.append(command[:3])
        return run(self, command, *args)

    monkeypatch.setattr(KicadWorkspace, "run", counted)
    return lambda: seen.count(["sch", "export", "netlist"])


def _parity(findings, rule="parity_net_conflict"):
    return [f for f in findings if f.rule == rule]


def test_old_names_become_one_info_finding(project):
    board = project(*OLD_NAMES)
    found = native_checks(board)
    assert _parity(found) == []
    (info,) = _parity(found, "parity_net_names")
    assert (info.severity, info.origin) == ("info", "native")
    assert info.title == "2 net names on the board are out of date; the connections match"
    assert "Update PCB from Schematic" in info.detail
    assert "Net-(R1-Pad1) is now /OUT/A" in info.detail
    assert {f.id for f in found} == {f.id for f in native_checks(board)}


def test_findings_use_the_names_the_design_uses(project):
    board = project(*OLD_NAMES)
    design = load(board)
    found = [f for f in native_checks(board) if f.rule.startswith("drc_")]
    nets = {loc.net for f in found for loc in f.locations if loc.net}
    assert "/OUT/A" in nets and nets <= {n.name for n in design.nets}
    assert not any("Net-(R1-Pad1)" in f.title + f.detail for f in found)


def test_a_real_mismatch_is_one_error_with_both_nets(project):
    found = native_checks(project(*OLD_NAMES, *MOVED))
    (error,) = _parity(found)
    assert (error.severity, error.title) == ("error", MISMATCH)
    assert [(x.ref, x.pin, x.net) for x in error.locations] == [("U1", "4", "/load/MID")]
    assert "doesn't match net given by schematic (GND)" in error.evidence[0].quote
    (info,) = _parity(found, "parity_net_names")
    assert info.title == "2 net names on the board are out of date"


def test_a_mismatch_kicad_is_told_to_ignore_is_still_reported(project):
    board = project(*MOVED)
    rules = {"board": {"design_settings": {"rule_severities": {"net_conflict": "ignore"}}}}
    board.with_suffix(".kicad_pro").write_text(json.dumps(rules | {"meta": {"version": 3}}))
    (error,) = _parity(native_checks(board))
    assert (error.severity, error.title) == ("error", MISMATCH)
    assert (error.locations[0].x, error.locations[0].y) == (111, 98)


def test_a_pin_missing_its_net_is_an_error(project):
    pad = '(uuid "00000000-0000-4000-8000-000000000028")'
    (error,) = _parity(native_checks(project((f'(net 3 "/OUT{{slash}}A") {pad}', pad))))
    assert error.severity == "error"
    assert error.title == "R1.1 is on no net on the board but on /OUT/A in the schematic"


def test_two_pads_of_one_pin_on_different_nets(project):
    second = '(pad "4" smd rect (at 9 9 90) (size 1 0.5) (layers "F.Cu") (net 4 "/load/MID"))'
    board = project(('(pad "4" smd', f'{second}\n    (pad "4" smd'))
    (error,) = _parity(native_checks(board))
    assert error.title == MISMATCH
    assert any(MISMATCH in w for w in load(board).warnings)


def test_pads_and_pins_without_a_partner_stay_as_kicad_reports_them(project):
    found = _parity(native_checks(project(('(pad "8" smd', '(pad "99" smd'))))
    # KiCad 9 ends these with a full stop, KiCad 11 does not.
    assert {(f.severity, f.title.rstrip(".")) for f in found} == {
        ("warning", "No corresponding pin found in schematic"),
        ("warning", "No pad found for pin 8 (VCC) in schematic"),
    }


def test_kicads_suffix_on_unconnected_pads_is_not_an_old_name(project):
    name = "unconnected-(U1A-+A-Pad3)"
    found = native_checks(project((f'"{name}"', f'"{name}_1"')))
    assert _parity(found) == _parity(found, "parity_net_names") == []


def test_a_name_used_by_another_board_net_is_reported_once(project):
    board = project(*OLD_NAMES[:1])
    text = board.read_text()
    start = text.index('"J1"')
    first = text.index("(net ", start)
    end = text.index(")", first) + 1
    board.write_text(text[:first] + '(net 9 "/OUT{slash}A")' + text[end:])
    (clash,) = _parity(native_checks(board))
    assert clash.severity == "warning"
    assert clash.title.startswith("board net Net-(R1-Pad1) is /OUT/A in the schematic")
    assert {(x.ref, x.pin) for x in clash.locations} == {("U1", "1"), ("U1", "2"), ("R1", "1")}


@pytest.mark.parametrize("order", [(load, native_checks), (native_checks, load)])
def test_one_netlist_export_serves_both_calls(project, exports, order):
    board = project(*OLD_NAMES)
    for call in order:
        call(board)
    assert exports() == 1


def test_the_netlist_is_read_again_only_when_the_schematic_changes(project, exports):
    board = project()
    load(board)
    project(*MOVED)
    assert any(MISMATCH in w for w in load(board).warnings)
    assert [f.title for f in _parity(native_checks(board))] == [MISMATCH]
    assert exports() == 1
    sheet = board.with_suffix(".kicad_sch")
    sheet.write_text(sheet.read_text().replace('"LM358"', '"LM2904"'))
    assert load(board).part("U1").value == "LM2904"
    assert exports() == 2


def test_an_unreadable_schematic_leaves_kicads_findings_alone(project, monkeypatch):
    board = project()
    board.with_suffix(".kicad_sch").write_text("(kicad_sch (version 20231120) (bogus")
    assert "erc_not_run" in {f.rule for f in native_checks(board)}
