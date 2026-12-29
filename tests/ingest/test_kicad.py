import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from freppy.ingest import (
    IngestError,
    KicadCliMissing,
    find_designs,
    load,
    native_checks,
    run_kicad_cli,
)
from freppy.ingest.kicad_cli import kicad_version
from freppy.ingest.kicad_files import project_files
from freppy.ingest.kicad_schematic import parse_netlist
from freppy.ingest.native import convert_drc, convert_erc

from .conftest import FIXTURES


def _digest(folder: Path) -> dict[str, str]:
    files = (p for p in folder.rglob("*") if p.is_file())
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def test_schematic_and_board_are_merged(tiny):
    design = load(tiny)
    assert [p.ref for p in design.parts] == ["R1", "R2", "U1", "J1"]
    amp = design.part("U1")
    assert (amp.mpn, amp.datasheet) == ("LM358DR", "https://example.com/lm358.pdf")
    assert (amp.lib_id, amp.placement.rotation) == ("Amp:DUAL", 90)
    assert [p.number for p in amp.pins] == list("12345678")
    assert design.part("R2").dnp and not design.part("R1").dnp
    assert design.part("R2").placement is None
    assert design.board is not None


def test_connectivity_crosses_sheets_and_power_symbols(tiny):
    design = load(tiny)
    nodes = {n.name: {(x.ref, x.pin) for x in n.nodes} for n in design.nets}
    assert nodes == {
        "/OUT/A": {("U1", "1"), ("U1", "2"), ("R1", "1")},
        "/load/MID": {("R1", "2"), ("R2", "1")},
        "GND": {("R2", "2"), ("U1", "4"), ("J1", "A1")},
        "VCC": {("U1", "8"), ("J1", "B12")},
    }


def test_no_connect_and_unplaced_unit_pins_have_no_net(tiny):
    amp = load(tiny).part("U1")
    assert (amp.pin("3").net, amp.pin("3").etype, amp.pin("3").no_connect) == (None, "input", True)
    assert not amp.pin("6").no_connect
    assert (amp.pin("6").net, amp.pin("6").name, amp.pin("6").etype) == (None, "-B", "input")


@pytest.mark.parametrize("name", ["tiny.kicad_pro", "tiny.kicad_sch", "tiny.kicad_pcb"])
def test_any_project_file_loads_the_same_design(tiny, name):
    assert load(tiny / name).parts == load(tiny).parts


def test_source_folder_is_untouched(tiny, tmp_path):
    copy = tmp_path / "tiny"
    shutil.copytree(tiny, copy)
    before = _digest(copy)
    load(copy)
    native_checks(copy)
    assert _digest(copy) == before


def test_native_findings(tiny):
    first, second = native_checks(tiny), native_checks(tiny)
    assert {f.id for f in first} == {f.id for f in second}
    assert len({f.id for f in first}) == len(first)
    assert {f.origin for f in first} == {"native"}
    power = [f for f in first if f.rule == "erc_power_pin_not_driven"]
    assert ("U1", "8") in {(loc.ref, loc.pin) for f in power for loc in f.locations}
    assert any(f.rule == "parity_missing_footprint" and f.locations[0].ref == "R2" for f in first)
    assert all(f.severity == "info" for f in first if "_lib_" in f.rule)


def test_unreadable_design_is_reported_not_hidden(tiny, tmp_path):
    (tmp_path / "bad.kicad_sch").write_text("(kicad_sch (version 20231120) (bogus")
    with pytest.raises(IngestError, match="bad.kicad_sch"):
        load(tmp_path)
    assert [f.rule for f in native_checks(tmp_path)] == ["erc_not_run"]


def test_board_loads_with_a_warning_when_the_schematic_is_unreadable(tiny, tmp_path):
    shutil.copy(tiny / "tiny.kicad_pcb", tmp_path / "bad.kicad_pcb")
    (tmp_path / "bad.kicad_sch").write_text("(kicad_sch (version 20231120) (bogus")
    design = load(tmp_path)
    assert len(design.parts) == 3 and design.nets
    assert "schematic could not be read" in design.warnings[0]


def test_missing_kicad_is_not_mistaken_for_a_bad_schematic(tmp_path, monkeypatch):
    shutil.copytree(FIXTURES / "tiny", tmp_path / "tiny")
    monkeypatch.setenv("KICAD_CLI", str(tmp_path / "missing"))
    with pytest.raises(KicadCliMissing):
        load(tmp_path / "tiny")


def test_run_kicad_cli_writes_files_and_folders_and_spares_the_source(tiny, tmp_path):
    copy = tmp_path / "tiny"
    shutil.copytree(tiny, copy)
    before = _digest(copy)
    board = copy / "tiny.kicad_pcb"
    report = run_kicad_cli(["pcb", "drc", "--format", "json"], board, tmp_path / "out" / "drc.json")
    assert json.loads(report.read_text())["violations"] is not None
    drills = run_kicad_cli(["pcb", "export", "drill"], board, tmp_path / "drills")
    assert list(drills.glob("*.drl"))
    assert _digest(copy) == before
    with pytest.raises(IngestError):
        run_kicad_cli(["pcb", "nonsense"], board, tmp_path / "x")


def test_board_alone_needs_no_kicad_cli(tmp_path, monkeypatch):
    shutil.copy(FIXTURES / "tiny" / "tiny.kicad_pcb", tmp_path / "solo.kicad_pcb")
    monkeypatch.setenv("KICAD_CLI", str(tmp_path / "missing"))
    design = load(tmp_path)
    assert len(design.parts) == 3
    assert {n.name for n in design.nets} == {"GND", "VCC", "/OUT/A", "/load/MID"}


def test_missing_kicad_cli_is_clear(monkeypatch, tmp_path):
    monkeypatch.setenv("KICAD_CLI", str(tmp_path / "missing"))
    with pytest.raises(KicadCliMissing, match="does not exist"):
        load(FIXTURES / "tiny")


def test_paths_without_a_design_raise(tmp_path):
    with pytest.raises(IngestError, match="does not exist"):
        load(tmp_path / "nope")
    with pytest.raises(IngestError, match="no design"):
        load(tmp_path)


def test_sheets_and_libraries_outside_the_project_are_copied_but_not_links(tmp_path):
    project, shared = tmp_path / "board", tmp_path / "shared"
    project.mkdir()
    shared.mkdir()
    (project / "a.kicad_sch").write_text(
        '(kicad_sch (sheet (property "Sheetfile" "../shared/s.kicad_sch"))'
        ' (sheet (property "Sheetfile" "../shared/secret.kicad_sch")))'
    )
    (project / "sym-lib-table").write_text(
        '(sym_lib_table (lib (name "x")(uri "${KIPRJMOD}/../shared/x.kicad_sym")))'
    )
    (shared / "s.kicad_sch").write_text("(kicad_sch)")
    (shared / "x.kicad_sym").write_text("(kicad_symbol_lib)")
    (shared / "secret.kicad_sch").write_text("password")
    os.symlink("/etc/hosts", project / "x.kicad_wks")
    names = {p.name for p in project_files(project / "a.kicad_sch")}
    assert names == {"a.kicad_sch", "s.kicad_sch", "x.kicad_sym", "sym-lib-table"}


def test_find_designs(tmp_path):
    shutil.copytree(FIXTURES / "tiny", tmp_path / "tiny")
    for folder in ("tiny/tiny-backups", ".hidden", "node_modules/x"):
        shutil.copytree(FIXTURES / "tiny", tmp_path / folder)
    (tmp_path / "led").mkdir()
    (tmp_path / "led" / "circuit.json").write_text("[]")
    shutil.copy(FIXTURES / "tiny" / "tiny.kicad_pcb", tmp_path / "solo.kicad_pcb")
    found = [(d["name"], d["format"]) for d in find_designs(tmp_path)]
    assert found == [("solo", "kicad"), ("led", "tscircuit"), ("tiny", "kicad")]


def test_find_designs_skips_sub_sheets_without_a_project(tmp_path):
    (tmp_path / "top.kicad_sch").write_text(
        '(kicad_sch (sheet (property "Sheetfile" "child.kicad_sch")))'
    )
    (tmp_path / "child.kicad_sch").write_text("(kicad_sch)")
    assert [d["name"] for d in find_designs(tmp_path)] == ["top"]


def test_find_designs_skips_sub_sheets_in_other_folders(tmp_path):
    (tmp_path / "top.kicad_pro").write_text("{}")
    (tmp_path / "top.kicad_sch").write_text(
        '(kicad_sch (sheet (property "Sheetfile" "sheets/child.kicad_sch")))'
    )
    (tmp_path / "sheets").mkdir()
    (tmp_path / "sheets" / "child.kicad_sch").write_text("(kicad_sch)")
    assert [d["name"] for d in find_designs(tmp_path)] == ["top"]


def test_netlist_parsing_without_kicad():
    parts = parse_netlist("""<export><components>
      <comp ref="U1"><value>MCU</value><datasheet>~</datasheet>
        <fields><field name="MPN">STM32</field></fields>
        <libsource lib="mcu" part="S"/><property name="dnp"/></comp></components>
      <libparts><libpart lib="mcu" part="S"><pins><pin num="A1" name="VDD" type="power_in"/>
        <pin num="A10" name="X" type="input"/><pin num="A2" name="PA0" type="bidirectional"/></pins>
      </libpart></libparts>
      <nets><net code="1" name="+3V3"><node ref="U1" pin="A1" pinfunction="VDD" pintype="power_in"/></net>
      </nets></export>""")
    part = parts[0]
    assert (part.mpn, part.dnp, part.datasheet, part.lib_id) == ("STM32", True, None, "mcu:S")
    assert [(p.number, p.net) for p in part.pins] == [("A1", "+3V3"), ("A2", None), ("A10", None)]


def _violation(kind, *items, severity="error"):
    return {
        "type": kind,
        "severity": severity,
        "description": kind,
        "items": [{"description": d, "pos": {"x": 1, "y": 2}, "uuid": "u"} for d in items],
    }


def test_drc_locations():
    report = {
        "violations": [
            _violation(
                "clearance",
                "Pad A1 [Net-(U1-B[0])] of U1 on F.Cu",
                "Track [GND] on B.Cu, length 0.2800 mm",
            ),
            _violation("lib_footprint_issues", "Footprint J3", severity="warning"),
            _violation(
                "shorting_items", "Pad 3 [<no net>] of U2 on F.Cu", "Via [GND] on F.Cu - B.Cu"
            ),
        ],
        "unconnected_items": [
            _violation("unconnected_items", "Zone [GND] on F.Cu", "PTH pad 1 [GND] of J1")
        ],
        "schematic_parity": [],
    }
    found = convert_drc(report)
    where = [[(loc.ref, loc.pin, loc.net) for loc in f.locations] for f in found]
    assert where == [
        [("U1", "A1", "Net-(U1-B[0])"), (None, None, "GND")],
        [("J3", None, None)],
        [("U2", "3", None), (None, None, "GND")],
        [(None, None, "GND"), ("J1", "1", "GND")],
    ]
    assert found[0].locations[0].x == 1
    assert found[1].severity == "info"


def test_unconnected_item_id_ignores_which_pair_kicad_names():
    def ids(*items):
        report = {"unconnected_items": [_violation("unconnected_items", *items)]}
        return [f.id for f in convert_drc(report)]

    assert ids("Pad 1 [A] of R1 on F.Cu", "Pad 2 [A] of R2 on F.Cu") == ids(
        "Via [A] on F.Cu - B.Cu"
    )


def test_double_net_name_id_ignores_which_label_kicad_names():
    violation = _violation("multiple_net_names", "Label 'A'", "Label 'B'")
    moved = _violation("multiple_net_names", "Label 'A'", "Label 'B'")
    moved["items"][0]["pos"] = {"x": 7, "y": 7}
    ids = [
        convert_erc({"sheets": [{"path": "/", "violations": [v]}]})[0].id
        for v in (violation, moved)
    ]
    assert ids[0] == ids[1]


def test_erc_drops_sheet_coordinates():
    violation = _violation("pin_not_connected", "Symbol U1 Pin 3 [GND, Power input, Line]")
    found = convert_erc({"sheets": [{"path": "/", "violations": [violation, violation]}]})
    loc = found[0].locations[0]
    assert (loc.ref, loc.pin, loc.x) == ("U1", "3", None)
    assert found[0].id != found[1].id


def test_kicad_version_is_cached_but_failures_are_not(tmp_path):
    cli = tmp_path / "kicad-cli"
    cli.write_text("#!/bin/sh\nexit 1\n")
    cli.chmod(0o755)
    with pytest.raises(IngestError, match="does not run"):
        kicad_version(cli)
    log = tmp_path / "log"
    cli.write_text(f'#!/bin/sh\necho x >> "{log}"\necho 9.0.7\n')
    assert [kicad_version(cli), kicad_version(cli)] == ["9.0.7", "9.0.7"]
    assert log.read_text().count("x") == 1
