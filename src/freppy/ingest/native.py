from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from freppy.models import Cite, Finding, Location, Severity

from .errors import IngestError
from .findings import FindingIds, by_severity
from .kicad_cli import KicadWorkspace, kicad_workspace
from .kicad_files import KicadProject
from .nets import clean_net

ERC_TIMEOUT = 300
DRC_TIMEOUT = 900

# These depend on the libraries installed on this machine, not on the design.
_LIBRARY_RULES = {
    "lib_symbol_issues",
    "lib_symbol_mismatch",
    "lib_footprint_issues",
    "lib_footprint_mismatch",
    "footprint_link_issues",
}
_ON_LAYER = re.compile(r" on [\w.&*]+(?: - [\w.&*]+)?(?:, .*)?$")
_PAD = re.compile(r"\b[Pp]ad (?P<pin>\S+)?\s*\[(?P<net>.*)\] of (?P<ref>\S+)$")
_SYMBOL_PIN = re.compile(r"^Symbol (?P<ref>\S+) (?:Hidden )?[Pp]in (?P<pin>\S+)")
_OWNER = re.compile(r"^(?:Footprint|Symbol|Missing footprint) (?P<ref>[^\s\[]+)| of (?P<of>\S+)$")
_NET = re.compile(r"^(?:Track|Via|Zone|Arc|.*?[Vv]ia|.*?[Zz]one)\b.*?\[(?P<net>.*)\]")


def _location(item: dict[str, Any], on_board: bool) -> Location:
    text = item.get("description", "")
    where: dict[str, Any] = {}
    core = _ON_LAYER.sub("", text)
    if found := _SYMBOL_PIN.match(text):
        where = {"ref": found["ref"], "pin": found["pin"]}
    elif found := _PAD.search(core):
        where = {"ref": found["ref"], "pin": found["pin"], "net": _net(found["net"])}
    elif on_board and (found := _NET.match(core)):
        where = {"net": _net(found["net"])}
    elif found := _OWNER.search(core):
        where = {"ref": found["ref"] or found["of"]}
    # Schematic positions are sheet coordinates, so only board positions are kept.
    if on_board and (pos := item.get("pos")):
        where |= {"x": pos.get("x"), "y": pos.get("y")}
    return Location(**where)


def _net(name: str) -> str | None:
    return None if name == "<no net>" else clean_net(name)


def _identity(item: dict[str, Any]) -> str:
    pos = item.get("pos") or {}
    return f"{item.get('description', '')}@{pos.get('x')},{pos.get('y')}"


def _finding(
    ids: FindingIds, tool: str, violation: dict[str, Any], on_board: bool, sheet: str = ""
) -> Finding:
    kind = violation.get("type", "unknown")
    rule = f"{tool}_{kind}"
    title = violation.get("description") or kind.replace("_", " ")
    items = violation.get("items", [])
    severity = Severity.error if violation.get("severity") == "error" else Severity.warning
    if kind in _LIBRARY_RULES:
        severity = Severity.info
    lines = [title, *(f"- {item.get('description', '')}" for item in items)]
    if sheet:
        lines.append(f"Sheet: {sheet}")
    locations = [_location(item, on_board) for item in items or [{"description": title}]]
    identity = sorted(_identity(item) for item in items)
    if kind == "unconnected_items":
        # KiCad names a different pair of items for the same gap from run to run.
        identity = sorted({loc.net or "" for loc in locations})
    elif kind == "multiple_net_names":
        # Any of several equal labels may be named; the title already holds both names.
        identity = []
    return Finding(
        id=ids.make(rule, sheet, title, *identity),
        rule=rule,
        severity=severity,
        title=title,
        detail="\n".join(lines),
        locations=[loc for loc in locations if loc.model_dump(exclude_none=True)],
        evidence=[Cite(source=f"kicad-cli {'erc' if tool == 'erc' else 'drc'}", quote=title)],
        origin="native",
    )


def convert_erc(report: dict[str, Any], ids: FindingIds | None = None) -> list[Finding]:
    ids = ids or FindingIds()
    return [
        _finding(ids, "erc", violation, on_board=False, sheet=sheet.get("path", ""))
        for sheet in report.get("sheets", [])
        for violation in sheet.get("violations", [])
    ]


def convert_drc(report: dict[str, Any], ids: FindingIds | None = None) -> list[Finding]:
    ids = ids or FindingIds()
    return [
        _finding(ids, tool, violation, on_board=True)
        for key, tool in (
            ("violations", "drc"),
            ("unconnected_items", "drc"),
            ("schematic_parity", "parity"),
        )
        for violation in report.get(key, [])
    ]


def _not_run(ids: FindingIds, tool: str, error: IngestError) -> Finding:
    return Finding(
        id=ids.make(f"{tool}_not_run"),
        rule=f"{tool}_not_run",
        severity=Severity.warning,
        title=f"KiCad {tool.upper()} could not run",
        detail=str(error),
        origin="native",
    )


def _report(workspace: KicadWorkspace, command: list[str], source: Path, timeout: float) -> Any:
    args = [*command, "--format", "json", "--severity-error", "--severity-warning"]
    return json.loads(
        workspace.run(args, source, f"{command[1]}.json", timeout).read_text(encoding="utf-8")
    )


def kicad_checks(project: KicadProject) -> list[Finding]:
    jobs = []
    if project.schematic:
        jobs.append(("erc", ["sch", "erc"], project.schematic, ERC_TIMEOUT, convert_erc))
    if project.board:
        command = ["pcb", "drc", *(["--schematic-parity"] if project.schematic else [])]
        jobs.append(("drc", command, project.board, DRC_TIMEOUT, convert_drc))

    ids = FindingIds()
    findings: list[Finding] = []
    with kicad_workspace(project.source) as workspace, ThreadPoolExecutor(2) as pool:
        running = [pool.submit(_report, workspace, *job[1:4]) for job in jobs]
        for (tool, *_, convert), report in zip(jobs, running, strict=True):
            try:
                findings += convert(report.result(), ids)
            except IngestError as error:
                findings.append(_not_run(ids, tool, error))
    return by_severity(findings)
