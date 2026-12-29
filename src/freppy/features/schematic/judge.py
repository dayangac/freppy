from __future__ import annotations

import json
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ...ingest import run_kicad_cli
from ...ingest.nets import unescape_net
from ...models import Design
from .sheet import Schematic, escape

Pin = tuple[str, str]
# These say something about the circuit; every other message is about how it was drawn.
CIRCUIT_RULES = {"power_pin_not_driven", "pin_not_driven", "pin_to_pin"}


@dataclass
class Verdict:
    """What KiCad says about a drawing. `problems` are faults of the drawing, never of the circuit."""

    problems: list[str] = field(default_factory=list)
    circuit: list[str] = field(default_factory=list)
    pins: int = 0
    names: dict[Pin, str] = field(default_factory=dict)
    paths: dict[str, list[str]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.problems


def write_files(schematic: Schematic, folder: Path) -> Path:
    """The sheets and their own symbols. Returns the root sheet."""
    folder.mkdir(parents=True, exist_ok=True)
    # KiCad reads the symbol table only beside a project file.
    project = {f"{schematic.name}.kicad_pro": "{}\n"}
    for name, text in {**schematic.files, **support_files(schematic), **project}.items():
        with (folder / name).open("x", encoding="utf-8", newline="\n") as f:
            f.write(text)
    return folder / next(iter(schematic.files))


def support_files(schematic: Schematic) -> dict[str, str]:
    if schematic.library is None:
        return {}
    table = (
        "(sym_lib_table\n\t(version 7)\n"
        '\t(lib (name "freppy")(type "KiCad")(uri "${KIPRJMOD}/freppy.kicad_sym")(options "")'
        '(descr "Symbols made for this board"))\n)\n'
    )
    return {"freppy.kicad_sym": schematic.library, "sym-lib-table": table}


def netlist(root: Path) -> tuple[dict[Pin, str], dict[str, list[str]]]:
    """KiCad's net name for each pin, and the path of each part through the sheets."""
    with tempfile.TemporaryDirectory(prefix="freppy-") as temp:
        xml = run_kicad_cli(
            ["sch", "export", "netlist", "--format", "kicadxml"], root, Path(temp) / "netlist.xml"
        ).read_bytes()
    tree = ET.fromstring(xml)
    names = {
        (node.get("ref", ""), node.get("pin", "")): net.get("name", "")
        for net in tree.iterfind("nets/net")
        for node in net.iterfind("node")
    }
    paths = {}
    for comp in tree.iterfind("components/comp"):
        sheet = comp.find("sheetpath")
        above = sheet.get("tstamps", "/") if sheet is not None else "/"
        # A part with several units lists the id of each unit.
        paths[comp.get("ref", "")] = [above + t for t in (comp.findtext("tstamps") or "").split()]
    return names, paths


def compare(design: Design, schematic: Schematic, names: dict[Pin, str]) -> list[str]:
    """Every pin whose connections in the drawing differ from the design."""
    wanted = {(p.ref, q.number): q.net for p in design.parts for q in p.pins}
    problems = []
    for pin in sorted(wanted.keys() - names.keys()):
        problems.append(f"{pin[0]}.{pin[1]} is not in the drawing")
    for pin in sorted(names.keys() - wanted.keys()):
        problems.append(f"{pin[0]}.{pin[1]} is only in the drawing")
    ours = _groups(design)
    theirs: dict[str, set[Pin]] = defaultdict(set)
    for pin, name in names.items():
        theirs[name].add(pin)
    for net, pins in sorted(ours.items()):
        found = {names[p] for p in pins if p in names}
        if len(found) != 1 or theirs[next(iter(found))] != pins:
            problems.append(f"net {net} is not one net with the same pins in the drawing")
        elif net in schematic.names:
            wanted_name, name = unescape_net(schematic.names[net]), found.pop()
            if unescape_net(name) != wanted_name:
                problems.append(f"net {net} is called {name}, not {wanted_name}")
    for pin, net in sorted(wanted.items()):
        if net is None and pin in names and len(theirs[names[pin]]) > 1:
            problems.append(f"{pin[0]}.{pin[1]} is open in the design and connected in the drawing")
    return problems


def board_names(design: Design, schematic: Schematic, names: dict[Pin, str]) -> dict[Pin, str]:
    """The names as a board spells them: KiCad's netlist writes a slash plainly, a board does not."""
    nets = {(p.ref, q.number): q.net for p in design.parts for q in p.pins}
    return {
        pin: schematic.names.get(nets.get(pin) or "")
        or (escape(name) if name.startswith("unconnected-(") else name)
        for pin, name in names.items()
    }


def erc(root: Path) -> list[dict]:
    with tempfile.TemporaryDirectory(prefix="freppy-") as temp:
        report = run_kicad_cli(
            ["sch", "erc", "--format", "json", "--severity-error", "--severity-warning"],
            root, Path(temp) / "erc.json",
        )  # fmt: skip
        found = json.loads(report.read_text(encoding="utf-8"))
    return [v for sheet in found.get("sheets", []) for v in sheet.get("violations", [])]


def said(violation: dict) -> str:
    items = "; ".join(i.get("description", "") for i in violation.get("items", []))
    return f"{violation.get('type')}: {violation.get('description')} ({items})"


def _groups(design: Design) -> dict[str, set[Pin]]:
    found: dict[str, set[Pin]] = defaultdict(set)
    for part in design.parts:
        for pin in part.pins:
            if pin.net is not None:
                found[pin.net].add((part.ref, pin.number))
    return found


def _lonely(violation: dict, alone: set[str]) -> bool:
    """A label on a net that has one pin in the design as well."""
    if violation.get("type") not in ("label_dangling", "isolated_pin_label", "single_global_label"):
        return False
    texts = [i.get("description", "") for i in violation.get("items", [])]
    return bool(texts) and all(any(f"'{name}'" in t for name in alone) for t in texts)


def judge(design: Design, schematic: Schematic, root: Path) -> Verdict:
    """Let KiCad read the sheets and compare its netlist with the design."""
    names, paths = netlist(root)
    circuit = schematic.circuit
    verdict = Verdict(compare(design, schematic, names), pins=len(names), names=names, paths=paths)
    alone = {escape(circuit.shown[net]) for net, pins in _groups(design).items() if len(pins) == 1}
    for violation in erc(root):
        # Which footprint libraries are installed says nothing about this drawing.
        if violation.get("type") == "footprint_link_issues":
            continue
        about_circuit = violation.get("type") in CIRCUIT_RULES or _lonely(violation, alone)
        (verdict.circuit if about_circuit else verdict.problems).append(said(violation))
    return verdict


__all__ = [
    "Verdict", "board_names", "compare", "erc", "escape", "judge", "netlist", "said", "support_files",
    "unescape_net", "write_files",
]  # fmt: skip
