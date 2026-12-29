from __future__ import annotations

import io
import json
import re
import zipfile

import pytest

from freppy.author.symbols import symbol_dirs
from freppy.engine.modules import Modules
from freppy.export import write_kicad_pcb
from freppy.export.sexpr import Raw, dump, node, nodes, parse
from freppy.features.schematic.judge import judge, write_files
from freppy.features.schematic.library import drawing_of
from freppy.features.schematic.measure import measure
from freppy.features.schematic.project import make_project, moved, unlinked
from freppy.features.schematic.sheet import draw
from freppy.models import Board, Design, Pad, Pin, Placement

from .conftest import FIXTURES, chip, design, night, plug, two

pytestmark = [
    pytest.mark.skipif(not Modules().kicad(), reason="KiCad is not installed"),
    pytest.mark.skipif(not symbol_dirs(), reason="KiCad libraries are not installed"),
]


def check(made, tmp_path, **more):
    schematic = draw(made, **more)
    root = write_files(schematic, tmp_path / "sheets")
    return schematic, root, judge(made, schematic, root)


def changed(root, change):
    tree = parse(root.read_text())
    change(tree)
    root.write_text(dump(tree))


def symbol(tree, ref):
    return next(
        s for s in nodes(tree, "symbol")
        if any(p[1] == "Reference" and p[2] == ref for p in nodes(s, "property"))
    )  # fmt: skip


def test_kicad_reads_the_same_netlist_and_finds_no_fault(tmp_path):
    schematic, _, verdict = check(night(), tmp_path)
    assert verdict.ok, verdict.problems
    assert verdict.pins == sum(len(p.pins) for p in night().parts)
    assert not schematic.own_symbols


def test_the_same_design_gives_the_same_files():
    assert draw(night()).files == draw(night()).files


def test_the_board_belongs_to_the_sheet(night_project):
    assert night_project.ok, night_project.parity + night_project.changed
    names = {".kicad_pro", ".kicad_sch", ".kicad_pcb"}
    pack = zipfile.ZipFile(io.BytesIO(night_project.zipped()))
    assert {n for n in names if f"night/night{n}" in pack.namelist()} == names
    rules = json.loads(night_project.files["night.kicad_pro"])
    before = json.loads((FIXTURES / "night.kicad_pro").read_text())
    assert rules["board"] == before["board"]
    assert night_project.zipped() == night_project.zipped()


def test_a_project_is_never_written_over_another(night_project, tmp_path):
    night_project.write(tmp_path / "out")
    with pytest.raises(FileExistsError):
        night_project.write(tmp_path / "out")


def test_the_judge_sees_a_lost_wire(tmp_path):
    made = design(chip("U1", ("A", "output", "N"), ("G", "power_in", "GND")),
                  two("R1", "1k", "N", "GND"))  # fmt: skip
    schematic, root, verdict = check(made, tmp_path)
    assert not verdict.problems
    changed(root, lambda t: [t.remove(x) for x in list(nodes(t, "wire", "label"))])
    assert judge(made, schematic, root).problems


def test_the_judge_sees_a_swapped_name(tmp_path):
    made = design(plug("J1", "A", "B"), plug("J2", "A", "B"))
    schematic, root, verdict = check(made, tmp_path)
    assert verdict.ok, verdict.problems

    def swap(tree):
        labels = [x for x in nodes(tree, "global_label", "label") if x[1] in ("A", "B")]
        labels[0][1] = "B" if labels[0][1] == "A" else "A"

    changed(root, swap)
    assert any("net" in p for p in judge(made, schematic, root).problems)


def test_the_board_check_sees_lost_links_and_moved_copper(night_project, tmp_path):
    text = night_project.files["night.kicad_pcb"]
    assert not unlinked(text, night_project.verdict)
    tree = parse(text)
    first = next(nodes(tree, "footprint"))
    node(first, "path")[1] = "/00000000-0000-0000-0000-000000000000"
    assert len(unlinked(dump(tree), night_project.verdict)) == 1
    start = node(next(nodes(tree, "segment")), "start")
    start[1] = Raw(str(float(start[1]) + 0.5))
    (tmp_path / "b.kicad_pcb").write_text(dump(tree))
    assert moved(FIXTURES / "night.kicad_pcb", tmp_path / "b.kicad_pcb") == [
        "the tracks of the board changed"
    ]


def test_a_slash_in_a_name_keeps_the_board_linked(tmp_path):
    made = Design.model_validate_json(
        night().model_dump_json().replace("LIGHT_SENSE", "LIGHT/SENSE")
    )
    board = (FIXTURES / "night.kicad_pcb").read_text().replace("LIGHT_SENSE", "LIGHT/SENSE")
    (tmp_path / "b.kicad_pcb").write_text(board)
    project = make_project(made, tmp_path / "b.kicad_pcb")
    assert project.ok, project.verdict.problems + project.parity + project.changed


def test_a_wire_link_of_a_one_layer_board_keeps_its_place(tmp_path):
    link = two("W1", "wire link", "GND", "GND")
    made = design(link, plug("J1", "GND", "A"), plug("J2", "GND", "A"))
    spots = {"W1": 5, "J1": 15, "J2": 25}
    made.board = Board(
        outline=[[(0, 0), (30, 0), (30, 20), (0, 20)]],
        layers=["F.Cu", "B.Cu"],
        pads=[
            Pad(ref=p.ref, number=q.number, net=q.net, x=spots[p.ref], y=5 + 5 * int(q.number),
                width=1.7, height=1.7, shape="circle", drill=1, layers=["*.Cu", "*.Mask"])
            for p in made.parts for q in p.pins
        ],
    )  # fmt: skip
    for part in made.parts:
        part.placement = Placement(x=spots[part.ref], y=10)
        part.fields = {}
    write_kicad_pcb(made, tmp_path / "b.kicad_pcb")
    project = make_project(made, tmp_path / "b.kicad_pcb")
    assert project.ok, project.verdict.problems + project.parity + project.changed
    assert not [c for c in project.verdict.circuit if "footprint_link" not in c]
    assert not project.schematic.own_symbols


def test_a_changed_value_breaks_parity(tmp_path):
    made = night()
    made.parts[0].value = "something else"
    assert make_project(made, FIXTURES / "night.kicad_pcb").parity


def test_open_pins_get_a_mark(tmp_path):
    made = design(
        chip("U1", ("A", "output", "N"), ("B", "input", None)), two("R1", "1k", "N", None)
    )
    _, root, verdict = check(made, tmp_path)
    assert verdict.ok, verdict.problems
    assert len(list(nodes(parse(root.read_text()), "no_connect"))) == 2


def test_strange_names_survive(tmp_path):
    names = ["A/B", 'say "hi"', "~{RST}", "3,3 V", "a\\b", "Ü"]
    made = design(plug("J1", *names), plug("J2", *names))
    _, _, verdict = check(made, tmp_path)
    assert not [p for p in verdict.problems if "net" in p or "drawing" in p], verdict.problems


def test_a_part_that_no_library_knows_gets_a_box(tmp_path):
    made = design(chip("U1", ("IN", "input", "X"), ("OUT", "output", "Y"), ("GND", "power_in", "GND")),
                  plug("J1", "X", "Y", "GND"))  # fmt: skip
    schematic, _, verdict = check(made, tmp_path)
    assert schematic.own_symbols == ["U1"]
    assert "freppy.kicad_sym" in [p.name for p in (tmp_path / "sheets").iterdir()]
    assert verdict.ok, verdict.problems


def test_a_pad_that_the_symbol_lacks_is_added(tmp_path):
    part = two("R1", "1k", "A", "B")
    part.pins.append(Pin(number="3", net="GND"))
    made = design(part, plug("J1", "A", "B", "GND"))
    _, _, verdict = check(made, tmp_path)
    assert verdict.ok, verdict.problems


def test_a_large_circuit_gets_several_sheets(tmp_path):
    parts = []
    for i in range(1, 17):
        pins = [(f"P{k}", "bidirectional", f"N{i + k // 20}_{k % 20}") for k in range(40)]
        parts.append(chip(f"U{i}", *pins, ("VCC", "power_in", "+5V"), ("GND", "power_in", "GND")))
        parts.append(two(f"C{i}", "100nF", "+5V", "GND"))
    made = design(*parts, name="large")
    schematic, root, verdict = check(made, tmp_path)
    assert len(schematic.pages) > 1
    assert verdict.ok, verdict.problems[:5]
    assert verdict.pins == sum(len(p.pins) for p in parts)
    # The links of the board name the sheet that KiCad finds the part on.
    assert all(schematic.links[r][0] in paths for r, paths in verdict.paths.items())
    for file in list(schematic.files)[1:]:
        found = measure(root.parent / file)
        assert (found.overlaps, found.wires_over, found.off_grid) == (0, 0, 0)


def test_the_night_light_reads_well(tmp_path):
    _, root, _ = check(night(), tmp_path)
    found = measure(root)
    assert (found.overlaps, found.wires_over, found.off_grid) == (0, 0, 0)
    assert found.upright == 1 and found.flow == 1 and found.wired >= 0.8


def test_the_numbers_can_fail(tmp_path):
    _, root, _ = check(night(), tmp_path)
    good = root.read_text()

    def after(change):
        root.write_text(good)
        changed(root, change)
        return measure(root)

    def onto(tree):
        node(symbol(tree, "Q1"), "at")[1:3] = node(symbol(tree, "R1"), "at")[1:3]

    def nudge(tree):
        at = node(symbol(tree, "R1"), "at")
        at[1] = Raw(str(float(at[1]) + 0.3))

    def tip(tree):
        for s in nodes(tree, "symbol"):
            if str(node(s, "lib_id")[1]).startswith("power:"):
                node(s, "at")[3] = Raw("180")

    def strike(tree):
        flat = next(
            p for w in nodes(tree, "wire") for p in [node(w, "pts")]
            if p[1][2] == p[2][2] and abs(float(p[1][1]) - float(p[2][1])) > 3
        )  # fmt: skip
        x, y = (float(flat[1][1]) + float(flat[2][1])) / 2 + 0.1, float(flat[1][2])
        tree.append([Raw("wire"), [Raw("pts"), [Raw("xy"), x, y - 40], [Raw("xy"), x, y + 40]]])

    assert after(onto).overlaps > 0
    assert after(nudge).off_grid == 2
    assert after(tip).upright == 0
    struck = after(strike)
    assert struck.wires_over > 0 and struck.crossings > 0


def test_library_symbols_are_embedded_whole():
    text = draw(night()).text
    used = set(re.findall(r'\(lib_id "([^"]+)"\)', text))
    held = {s[1] for s in nodes(node(parse(text), "lib_symbols"), "symbol")}
    assert used == held and "(extends" not in text
    part = next(p for p in night().parts if p.ref == "U1")
    assert drawing_of(part).lib_id == "Amplifier_Operational:LM358"


def test_an_empty_board_says_so(tmp_path):
    schematic = draw(design(name="nothing"))
    assert parse(schematic.text)[0] == "kicad_sch"
