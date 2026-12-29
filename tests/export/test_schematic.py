from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from test_export import kicad

from freppy.export import ExportError, patch_kicad_sch, schematic, schematic_steps
from freppy.ingest import apply_edits, load
from freppy.ingest.netlist import read_netlist
from freppy.models import Design, EditOp

ROOT = "10000000-0000-4000-8000-000000000000"
SMALL = "(effects (font (size 1.27 1.27)))"
count = 0


def new_id() -> str:
    global count
    count += 1
    return f'(uuid "20000000-0000-4000-8000-{count:012d}")'


def fields(ref: str, value: str) -> str:
    rows = (("Reference", ref), ("Value", value), ("Footprint", ""), ("Datasheet", ""))
    return "".join(f'\n\t\t(property "{k}" "{v}" (at 0 0 0) {SMALL})' for k, v in rows)


def drawn(
    name: str, ref: str, body: str, pins: list[tuple[str, float, int, float]], mark=""
) -> str:
    kind = "power_in" if mark else "passive"
    tips = "".join(
        f'(pin {kind} line (at 0 {y} {a}) (length {long}) (name "~" {SMALL}) (number "{k}" {SMALL}))'
        for k, y, a, long in pins
    )
    short = name.partition(":")[2]
    return (
        f'\n\t\t(symbol "{name}" {mark} (exclude_from_sim no) (in_bom yes) (on_board yes)'
        f'{fields(ref, short)}\n\t\t\t(symbol "{short}_0_1" {body})(symbol "{short}_1_1" {tips}))'
    )


BOX = (
    "(rectangle (start -1 -2.54) (end 1 2.54) (stroke (width 0) (type default)) (fill (type none)))"
)
FLAT = "(polyline (pts (xy -1 -1) (xy 1 -1)) (stroke (width 0) (type default)) (fill (type none)))"
LIBRARY = (
    drawn("Test:R", "R", BOX, [("1", 3.81, 270, 1.27), ("2", -3.81, 90, 1.27)])
    + drawn("power:GND", "#PWR", FLAT, [("1", 0, 270, 0)], "(power)")
    + drawn("power:+5V", "#PWR", FLAT, [("1", 0, 90, 0)], "(power)")
)


def symbol(name: str, ref: str, x: float, y: float, turn="0)", paths=(f"/{ROOT}",)) -> str:
    refs = [ref] if len(paths) == 1 else [f"{ref}{i}" for i in range(1, len(paths) + 1)]
    uses = "".join(
        f'(path "{p}" (reference "{r}") (unit 1))' for p, r in zip(paths, refs, strict=True)
    )
    value = name.partition(":")[2]
    return (
        f'\n\t(symbol\n\t\t(lib_id "{name}")\n\t\t(at {x} {y} {turn}\n\t\t(unit 1)'
        "\n\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n\t\t(on_board yes)\n\t\t(dnp no)"
        f'\n\t\t{new_id()}{fields(refs[0], value)}\n\t\t(instances (project "t" {uses}))\n\t)'
    )


def wire(*ends: float) -> str:
    a, b, c, d = ends
    line = "(stroke (width 0) (type default))"
    return f"\n\t(wire\n\t\t(pts\n\t\t\t(xy {a} {b}) (xy {c} {d})\n\t\t)\n\t\t{line}\n\t\t{new_id()}\n\t)"


def label(text: str, x: float, y: float) -> str:
    return f'\n\t(label "{text}"\n\t\t(at {x} {y} 0)\n\t\t{SMALL}\n\t\t{new_id()}\n\t)'


def dot(x: float, y: float) -> str:
    return f"\n\t(junction\n\t\t(at {x} {y})\n\t\t(diameter 0)\n\t\t(color 0 0 0 0)\n\t\t{new_id()}\n\t)"


def sheet(body: str, version: int = 20250114, own: str = ROOT) -> str:
    return (
        f'(kicad_sch\n\t(version {version})\n\t(generator "eeschema")\n\t(uuid "{own}")'
        f'\n\t(paper "A4")\n\t(lib_symbols{LIBRARY}\n\t){body}'
        '\n\t(sheet_instances (path "/" (page "1")))\n)\n'
    )


# R1.1 +5V, R1.2 to R2.1 and R3.1 (SENSE) over a junction, R2.2 and R3.2 GND, R4 on its own.
def divider() -> str:
    return (
        symbol("Test:R", "R1", 101.6, 50.8)
        + symbol("Test:R", "R2", 101.6, 76.2)
        + symbol("Test:R", "R3", 127, 76.2)
        + symbol("Test:R", "R4", 152.4, 76.2)
        + symbol("power:+5V", "#PWR01", 101.6, 46.99)
        + symbol("power:GND", "#PWR02", 101.6, 80.01)
        + symbol("power:GND", "#PWR03", 127, 80.01)
        + wire(101.6, 54.61, 101.6, 63.5)
        + wire(101.6, 63.5, 101.6, 72.39)
        + wire(101.6, 63.5, 127, 63.5)
        + wire(127, 63.5, 127, 72.39)
        + dot(101.6, 63.5)
        + label("SENSE", 109.22, 63.5)
    )


def project(folder: Path, body: str, **more) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "t.kicad_pro").write_text("{}")
    (folder / "t.kicad_sch").write_text(sheet(body, **more))
    return folder / "t.kicad_sch"


def connect(design: Design, ref: str, pin: str, net: str | None) -> Design:
    op = EditOp(op="connect", ref=ref, pin=pin, net=net)
    if net is None:
        op = EditOp(op="disconnect", ref=ref, pin=pin)
    return apply_edits(design, [op])


def names(path: Path) -> dict:
    shutil.copyfile(path, path.parent / "check.kicad_sch")
    return read_netlist(schematic.KicadProject(path, "t", path, None)).names


@kicad
def test_no_edit_gives_the_same_bytes(tmp_path):
    source = project(tmp_path / "in", divider())
    source.write_bytes(source.read_bytes().replace(b"\n", b"\r\n"))
    made = patch_kicad_sch(load(source), tmp_path / "out")
    assert made.changed == []
    assert (tmp_path / "out/t.kicad_sch").read_bytes() == source.read_bytes()


@kicad
def test_a_pin_moves_to_a_power_net_and_the_rest_stays(tmp_path):
    source = project(tmp_path / "in", divider())
    before = source.read_bytes()
    made = patch_kicad_sch(connect(load(source), "R3", "1", "GND"), tmp_path / "out")
    now = names(made.changed[0])
    assert now["R3", "1"] == "GND"
    assert now["R1", "2"] == now["R2", "1"] == "/SENSE"
    assert source.read_bytes() == before
    text = made.changed[0].read_text()
    # The label holds the wire up to it, so only the part behind it goes.
    assert "(xy 101.6 63.5) (xy 109.22 63.5)" in text
    # The ground symbol would stand on the resistor there.
    assert '(global_label "GND"' in text


@kicad
def test_a_power_symbol_of_the_sheet_is_copied_where_it_fits(tmp_path):
    source = project(tmp_path / "in", divider())
    made = patch_kicad_sch(connect(load(source), "R4", "2", "GND"), tmp_path / "out")
    text = made.changed[0].read_text()
    assert text.count('(lib_id "power:GND")') == 3 and "global_label" not in text
    assert '(reference "#PWR004")' in text
    assert names(made.changed[0])["R4", "2"] == "GND"


@kicad
def test_a_rail_on_the_pin_is_exchanged_for_a_label(tmp_path):
    source = project(tmp_path / "in", divider())
    made = patch_kicad_sch(connect(load(source), "R2", "2", "/SENSE"), tmp_path / "out")
    text = made.changed[0].read_text()
    assert names(made.changed[0])["R2", "2"] == "/SENSE"
    assert "#PWR02" not in text and text.count('(label "SENSE"') == 2


@kicad
def test_a_disconnected_pin_gets_a_no_connect(tmp_path):
    source = project(tmp_path / "in", divider())
    made = patch_kicad_sch(connect(load(source), "R3", "2", None), tmp_path / "out")
    assert "(no_connect" in made.changed[0].read_text()
    assert names(made.changed[0])["R3", "2"].startswith("unconnected-(")


@kicad
@pytest.mark.parametrize(
    "turn", ["90)", "180)", "270)", "90) (mirror x)", "270) (mirror x)", "0) (mirror y)"]
)
def test_turned_symbols_are_cut_at_the_right_pin(tmp_path, turn):
    source = project(tmp_path / "in", divider() + symbol("Test:R", "R5", 200, 100, turn))
    design = load(source)
    for pin in "12":
        made = patch_kicad_sch(connect(design, "R5", pin, "GND"), tmp_path / pin)
        assert names(made.changed[0])["R5", pin] == "GND"


@kicad
def test_value_and_footprint_change_only_their_text(tmp_path):
    source = project(tmp_path / "in", divider())
    design = load(source)
    edited = design.model_copy(deep=True)
    part = next(p for p in edited.parts if p.ref == "R4")
    part.value, part.footprint = '4k7 "1%"', "Resistor_SMD:R_0603_1608Metric"
    made = patch_kicad_sch(edited, tmp_path / "out", original=design)
    a, b = source.read_text().splitlines(), made.changed[0].read_text().splitlines()
    assert len(a) == len(b) and sum(x != y for x, y in zip(a, b, strict=True)) == 2
    assert next(p for p in load(made.changed[0]).parts if p.ref == "R4").value == '4k7 "1%"'


@kicad
def test_kicad_6_keeps_values_and_references_in_the_main_sheet(tmp_path):
    body = symbol("Test:R", "R4", 152.4, 76.2)
    own = re.search(r'\(uuid "([^"]*)"\)', body)[1]
    body = re.sub(r"\n\t\t\(instances .*", "", body).replace('"R4"', '"R?"')
    source = project(tmp_path / "in", body, version=20211123)
    row = f'(path "/{own}" (reference "R4") (unit 1) (value "R") (footprint ""))'
    text = re.sub(r'\(uuid "([^"]*)"\)', r"(uuid \1)", source.read_text())
    text = text.replace("\n\t(sheet_instances", f"\n\t(symbol_instances {row})\n\t(sheet_instances")
    source.write_text(text)
    design = load(source)
    edited = connect(design, "R4", "1", "NEW")
    next(p for p in edited.parts if p.ref == "R4").value = "10k"
    made = patch_kicad_sch(edited, tmp_path / "out", original=design)
    assert next(p for p in load(made.changed[0]).parts if p.ref == "R4").value == "10k"
    assert names(made.changed[0])["R4", "1"] == "NEW"


@kicad
def test_a_sheet_that_is_used_twice_is_refused(tmp_path):
    ids = ["30000000-0000-4000-8000-000000000001", "30000000-0000-4000-8000-000000000002"]
    uses = "".join(
        f'\n\t(sheet (at {20 + 40 * i} 100) (size 20 20) (uuid "{x}")'
        f'\n\t\t(property "Sheetname" "s{i}" (at 0 0 0) {SMALL})'
        f'\n\t\t(property "Sheetfile" "sub.kicad_sch" (at 0 0 0) {SMALL})'
        f'\n\t\t(instances (project "t" (path "/{ROOT}" (page "{i + 2}")))))'
        for i, x in enumerate(ids)
    )
    source = project(tmp_path / "in", divider() + uses)
    paths = tuple(f"/{ROOT}/{x}" for x in ids)
    below = symbol("Test:R", "R9", 101.6, 50.8, paths=paths)
    (source.parent / "sub.kicad_sch").write_text(sheet(below, own=ids[0].replace("3", "4", 1)))
    design = load(source)
    with pytest.raises(ExportError, match=r"R92 is on sub.kicad_sch, which is used 2 times"):
        patch_kicad_sch(connect(design, "R92", "1", "GND"), tmp_path / "out")
    assert not (tmp_path / "out").exists()
    made = patch_kicad_sch(connect(design, "R3", "1", "GND"), tmp_path / "out")
    assert [p.name for p in made.changed] == ["t.kicad_sch"] and len(made.files) == 2


@kicad
def test_a_label_that_does_not_fit_is_refused(tmp_path):
    walls = "".join(wire(140 + i, 60, 140 + i, 95) for i in range(26) if i != 12)
    source = project(tmp_path / "in", divider() + walls)
    with pytest.raises(ExportError, match="no free room"):
        patch_kicad_sch(connect(load(source), "R4", "1", "/SENSE"), tmp_path / "out")


@kicad
def test_a_pin_in_the_middle_of_its_net_is_refused(tmp_path):
    more = wire(127, 72.39, 132, 72.39) + wire(132, 72.39, 132, 60) + label("FAR", 132, 60)
    source = project(tmp_path / "in", divider() + more)
    with pytest.raises(ExportError, match="middle of its net"):
        patch_kicad_sch(connect(load(source), "R3", "1", "GND"), tmp_path / "out")


@kicad
def test_nothing_is_written_when_kicad_reads_another_change(tmp_path, monkeypatch):
    source = project(tmp_path / "in", divider())
    real = schematic._netlist

    def wrong(*args):
        found = real(*args)
        found.names["R1", "2"] = "GND"
        return found

    monkeypatch.setattr(schematic, "_netlist", wrong)
    with pytest.raises(ExportError, match=r"reads the changed schematic differently.*R1\.2"):
        patch_kicad_sch(connect(load(source), "R3", "1", "GND"), tmp_path / "out")
    assert not (tmp_path / "out").exists()


@kicad
def test_existing_files_are_never_replaced(tmp_path):
    source = project(tmp_path / "in", divider())
    with pytest.raises(FileExistsError):
        patch_kicad_sch(connect(load(source), "R3", "1", "GND"), source.parent)


@kicad
def test_a_newer_format_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(schematic, "major", lambda: 9)
    source = project(tmp_path / "in", divider())
    design = load(source)
    source.write_text(re.sub(r"version \d+", "version 20260306", source.read_text()))
    with pytest.raises(ExportError, match="KiCad 6 to 9 only"):
        patch_kicad_sch(connect(design, "R3", "1", "GND"), tmp_path / "out", original=design)


@kicad
def test_steps_for_the_user(tmp_path):
    design = load(project(tmp_path / "in", divider()))
    edited = connect(connect(design, "R3", "1", "GND"), "R4", "1", "GND")
    edited = connect(edited, "R3", "2", None)
    next(p for p in edited.parts if p.ref == "R2").value = "10k"
    assert schematic_steps(design, design) == []
    assert schematic_steps(design, edited) == [
        'In the schematic, set the value of R2 to "10k"',
        "In the schematic, disconnect R3 pin 1 from /SENSE and connect it to GND",
        "In the schematic, disconnect R3 pin 2 from GND",
        "In the schematic, connect R4 pin 1 to GND",
    ]


@kicad
def test_new_erc_lists_only_what_the_patch_added(tmp_path):
    source = project(tmp_path / "in", divider())
    design = load(source)
    patch_kicad_sch(design, tmp_path / "same")
    assert schematic.new_erc(source, tmp_path / "same") == []
    patch_kicad_sch(connect(design, "R3", "2", "LONELY"), tmp_path / "out")
    [new] = schematic.new_erc(source, tmp_path / "out")
    # KiCad 11 calls it by another name.
    assert new.rule in ("erc_global_label_dangling", "erc_isolated_pin_label")


@kicad
def test_a_net_that_only_the_board_has_is_refused(tmp_path):
    design = load(project(tmp_path / "in", divider()))
    design.nets.append(design.nets[0].model_copy(update={"name": "BOARD_ONLY"}))
    with pytest.raises(ExportError, match="the schematic has no net BOARD_ONLY"):
        patch_kicad_sch(connect(design, "R4", "1", "BOARD_ONLY"), tmp_path / "out", design)
