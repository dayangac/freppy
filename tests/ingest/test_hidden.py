import json

import pytest

from freppy.ingest import native_checks, run_kicad_cli

BOARD = """(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))
(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
(net 0 "") (net 1 "A") (net 2 "B")
{parts}
(gr_rect (start 0 0) (end 30 20) (stroke (width 0.1) (type default)) (fill no) (layer "Edge.Cuts")))
"""
PART = """(footprint "R" (layer "F.Cu") (at {x} 10) (property "Reference" "{ref}" (at 0 0) (layer "F.Fab"))
(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net {net}) (uuid "00000000-0000-0000-0000-0000000000{ref}")))"""


def parts(*rows):
    return "\n".join(PART.format(x=x, ref=ref.replace("R", "a"), net=net) for ref, x, net in rows)


OPEN = parts(("R1", 5, '1 "A"'), ("R2", 15, '1 "A"'))
SHORT = parts(("R1", 5, '1 "A"'), ("R2", 5.5, '2 "B"'))


@pytest.fixture
def project(tmp_path):
    def write(content, severities=None, rules=None, **settings):
        design = {"rule_severities": severities or {}, **settings}
        board = tmp_path / "b.kicad_pcb"
        board.write_text(BOARD.format(parts=content))
        board.with_suffix(".kicad_pro").write_text(
            json.dumps({"board": {"design_settings": design}, "meta": {"version": 3}})
        )
        if rules:
            board.with_suffix(".kicad_dru").write_text(rules)
        return board

    return write


def errors(found):
    return {f.rule for f in found if f.severity == "error"}


@pytest.mark.parametrize(
    ("content", "rules", "expected"),
    [
        (OPEN, ["unconnected_items"], "drc_unconnected_items"),
        (SHORT, ["shorting_items", "clearance"], "drc_shorting_items"),
    ],
)
def test_a_muted_rule_cannot_hide_a_dead_board(project, content, rules, expected):
    assert expected in errors(native_checks(project(content)))
    board = project(content, dict.fromkeys(rules, "ignore"))
    before = board.with_suffix(".kicad_pro").read_bytes()
    found = native_checks(board)
    assert expected in errors(found)
    detail = next(f.detail for f in found if f.rule == expected)
    assert "tells KiCad to ignore this rule" in detail
    assert board.with_suffix(".kicad_pro").read_bytes() == before


def test_the_other_rules_that_are_off_are_named(project):
    board = project(
        parts(("R1", 5, '1 "A"')), {"courtyards_overlap": "ignore", "text_height": "ignore"}
    )
    (note,) = [f for f in native_checks(board) if f.rule == "drc_rules_off"]
    assert note.severity == "info" and "courtyards overlap" in note.detail
    assert "text height" not in note.detail


def test_a_rules_file_that_silences_is_named(project):
    rules = "(version 1)\n(rule quiet (severity ignore) (constraint clearance (min 1mm)))\n"
    found = native_checks(project(parts(("R1", 5, '1 "A"')), rules=rules))
    assert "own rules file" in next(f.detail for f in found if f.rule == "drc_rules_off")


def test_an_ordinary_project_gets_no_note(project):
    found = native_checks(
        project(parts(("R1", 5, '1 "A"')), {"clearance": "error", "missing_courtyard": "ignore"})
    )
    assert not {f.rule for f in found} & {"drc_rules_off", "drc_excluded"}


@pytest.mark.parametrize(
    "text", ["", "[]", '{"board": 3}', '{"board": {"design_settings": {"rule_severities": 1}}}']
)
def test_a_strange_project_file_does_not_stop_the_check(project, text):
    board = project(OPEN)
    board.with_suffix(".kicad_pro").write_text(text)
    assert isinstance(native_checks(board), list)


def test_what_someone_excluded_by_hand_is_listed(project):
    pads = [f"00000000-0000-0000-0000-0000000000a{n}" for n in (1, 2)]
    # KiCad finds an exclusion by the place of its marker, which KiCad 11 states in its report.
    board = project(SHORT)
    out = run_kicad_cli(["pcb", "drc", "--format", "json"], board, board.with_name("drc.json"))
    short = next(v for v in json.loads(out.read_text())["violations"] if v["type"] == "shorting_items")
    spot = short.get("pos", {"x": 5, "y": 10.5})
    at = f"{round(spot['x'] * 1e6)}|{round(spot['y'] * 1e6)}"
    exclusions = [[f"shorting_items|{at}|{a}|{b}", "wanted"] for a, b in (pads, pads[::-1])]
    found = native_checks(project(SHORT, drc_exclusions=exclusions, meta={"version": 2}))
    (note,) = [f for f in found if f.rule == "drc_excluded"]
    assert note.title == "1 KiCad DRC finding is excluded by hand"
    assert "Items shorting two nets" in note.detail
    assert "drc_shorting_items" not in {f.rule for f in found}


@pytest.mark.parametrize("change", ["// see http\n{}", "{}/* end */", "\ufeff{}", "{},"])
def test_a_project_file_that_only_kicad_reads_hides_nothing(project, change):
    board = project(OPEN, {"unconnected_items": "ignore"})
    settings = board.with_suffix(".kicad_pro")
    settings.write_text(change.replace("{}", settings.read_text()), encoding="utf-8")
    before = settings.read_bytes()
    assert "drc_unconnected_items" in errors(native_checks(board))
    assert settings.read_bytes() == before


NEAR = parts(("R1", 5, '1 "A"'), ("R2", 6.01, '2 "B"'))


@pytest.mark.parametrize("least", ["-1mm", "0mm"])
def test_a_rules_file_cannot_hide_a_short(project, least):
    rules = f"(version 1)\n(rule a (constraint clearance (min {least})))\n"
    found = native_checks(project(SHORT, rules=rules))
    assert "drc_shorting_items" in errors(found)
    detail = next(f.detail for f in found if f.rule == "drc_shorting_items")
    assert "rules file hides this" in detail


def test_a_rules_file_that_allows_no_gap_is_named(project):
    rules = "(version 1)\n(rule a (constraint clearance (min 0mm)))\n"
    found = native_checks(project(NEAR, rules=rules))
    assert "own rules file" in next(f.detail for f in found if f.rule == "drc_rules_off")


def test_an_ordinary_rules_file_gets_no_note(project):
    rules = "(version 1)\n(rule a (constraint clearance (min 0.3mm)))\n"
    found = native_checks(project(parts(("R1", 5, '1 "A"')), rules=rules))
    assert "drc_rules_off" not in {f.rule for f in found}
