from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from freppy.models import Cite, Finding, Location, Severity

from .errors import IngestError
from .findings import FindingIds, by_severity
from .hidden import (
    RESTORED,
    UNCOVERED,
    excluded_note,
    off_note,
    restore,
    silenced,
    split,
    uncovered,
)
from .kicad_cli import KicadWorkspace, kicad_workspace
from .kicad_files import KicadProject, unread_sheets
from .mask_zones import name_mask_zones, show_mask_zones
from .netlist import compare_board
from .nets import clean_net, unescape_net
from .reconcile import Comparison, listed

ERC_TIMEOUT = 300
DRC_TIMEOUT = 900

# These depend on the libraries installed on this machine, not on the design.
_LIBRARY_RULES = {
    "lib_symbol_issues",
    "lib_symbol_mismatch",
    "lib_footprint_issues",
    "lib_footprint_mismatch",
    "footprint_link_issues",
    # New in KiCad 11: a text field, such as the maker's number, that only one side has.
    "footprint_symbol_field_mismatch",
}
_ON_LAYER = re.compile(r" on [\w.&*]+(?: - [\w.&*]+)?(?:, .*)?$")
_PAD = re.compile(r"\b[Pp]ad (?P<pin>\S+)?\s*\[(?P<net>.*)\] of (?P<ref>\S+)$")
_SYMBOL_PIN = re.compile(r"^Symbol (?P<ref>\S+) (?:Hidden )?[Pp]in (?P<pin>\S+)")
_OWNER = re.compile(r"^(?:Footprint|Symbol|Missing footprint) (?P<ref>[^\s\[]+)| of (?P<of>\S+)$")
_IN_BRACKETS = re.compile(r"\[(.*)\]")
_BOTH_NETS = re.compile(r"\(nets (.+?) and (.+)\)")
_OTHER_NET = re.compile(r"^Pad (?:net \(|missing net )")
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


def _renamed(report: dict[str, Any], renames: dict[Any, str]) -> dict[str, Any]:
    """The report with the net names that `load` uses; the parity section keeps KiCad's."""

    def new(name: str) -> str:
        return renames.get(unescape_net(name), name)

    def item(found: dict[str, Any]) -> dict[str, Any]:
        text = _IN_BRACKETS.sub(lambda m: f"[{new(m[1])}]", found.get("description", ""))
        return found | {"description": text}

    def violation(found: dict[str, Any]) -> dict[str, Any]:
        title = _BOTH_NETS.sub(
            lambda m: f"(nets {new(m[1])} and {new(m[2])})", found.get("description", "")
        )
        return found | {"description": title, "items": [item(i) for i in found.get("items", [])]}

    sections = ("violations", "unconnected_items")
    return report | {key: [violation(v) for v in report.get(key, [])] for key in sections}


def _net_findings(
    ids: FindingIds, found: Comparison, quotes: dict[tuple[str, str], str], all_match: bool
) -> list[Finding]:
    """One error for each pin on another net, and one note for all names that are only old."""

    def finding(rule: str, severity: Severity, title: str, detail: str, **more: Any) -> Finding:
        return Finding(
            id=more.pop("id", None) or ids.make(rule, title),
            rule=rule,
            severity=severity,
            title=title,
            detail=detail,
            origin="native",
            **more,
        )

    def cites(pins: Any) -> list[Cite]:
        said = dict.fromkeys(quotes[pin] for pin in pins if pin in quotes)
        return [Cite(source="kicad-cli drc", quote=quote) for quote in said]

    findings = [
        finding(
            "parity_net_conflict",
            Severity.error,
            str(pin),
            f"{pin}. One of the two is wrong, so the board does not have the circuit that "
            "was drawn.",
            locations=[
                Location(ref=pin.ref, pin=pin.pin, net=pin.board_net, x=x, y=y) for x, y in pin.pads
            ],
            evidence=cites([(pin.ref, pin.pin)]),
        )
        for pin in found.moved
    ]
    findings += [
        finding(
            "parity_net_conflict",
            Severity.warning,
            str(clash),
            f"{clash}. Updating the board from the schematic would join the two.",
            locations=[Location(ref=r, pin=p, net=clash.board_net) for r, p in clash.pins],
            evidence=cites(clash.pins),
        )
        for clash in found.clashes
    ]
    if found.outdated:
        one = len(found.outdated) == 1
        title = (
            f"{len(found.outdated)} net name{'' if one else 's'} on the board "
            f"{'is' if one else 'are'} out of date"
        )
        names = [f"- {old} is now {new}" for old, new in sorted(found.outdated.items())]
        lines = [
            title + ("; the connections match" if all_match else ""),
            "To renew them, use Tools > Update PCB from Schematic in KiCad's board editor.",
            *listed(names),
        ]
        findings.append(
            finding(
                "parity_net_names",
                Severity.info,
                lines[0],
                "\n".join(lines),
                id=ids.make("parity_net_names"),
            )
        )
    return findings


def _compared(
    report: dict[str, Any], found: Comparison, ids: FindingIds
) -> tuple[dict[str, Any], list[Finding]]:
    """KiCad compares names only, so its net conflicts give way to a comparison of the pins."""
    kept, quotes = [], {}
    conflicts = 0
    for violation in report.get("schematic_parity", []):
        title = violation.get("description", "")
        if violation.get("type") == "net_conflict":
            pins = {
                (p.ref, p.pin) for i in violation.get("items", []) for p in [_location(i, True)]
            }
            if _OTHER_NET.match(title) and pins and pins <= found.pins:
                quotes |= dict.fromkeys(pins, title)
                continue
            conflicts += 1
        kept.append(violation)
    all_match = not (found.moved or found.clashes or conflicts)
    report = _renamed(report, found.renames) | {"schematic_parity": kept}
    return report, _net_findings(ids, found, quotes, all_match)


def _not_run(ids: FindingIds, tool: str, error: IngestError) -> Finding:
    return Finding(
        id=ids.make(f"{tool}_not_run"),
        rule=f"{tool}_not_run",
        severity=Severity.warning,
        title=f"KiCad {tool.upper()} could not run",
        detail=str(error),
        origin="native",
    )


def _sheet_not_read(ids: FindingIds, name: str, parent: str) -> Finding:
    return Finding(
        id=ids.make("erc_not_run", name),
        rule="erc_not_run",
        severity=Severity.warning,
        title=f"The sheet {name} was not read",
        detail=f"{parent} names the sheet file {name}, but it is missing or not a KiCad schematic. "
        "Nothing on that sheet was checked, and its parts are not in the design.",
        origin="native",
    )


def _report(workspace: KicadWorkspace, command: list[str], source: Path, timeout: float) -> Any:
    shown = ["--severity-error", "--severity-warning", "--severity-exclusions"]
    args = [*command, "--format", "json", *shown]
    return json.loads(
        workspace.run(args, source, f"{command[1]}.json", timeout).read_text(encoding="utf-8")
    )


def _without_excluded(result: dict[str, Any]) -> tuple[dict[str, Any], list[dict]]:
    if "sheets" not in result:
        return split(result, ("violations", "unconnected_items", "schematic_parity"))
    sheets = [split(sheet, ("violations",)) for sheet in result["sheets"]]
    return result | {"sheets": [s for s, _ in sheets]}, [v for _, hidden in sheets for v in hidden]


def _restored(finding: Finding, rules: set[str]) -> Finding:
    if finding.rule.removeprefix("drc_") not in rules:
        return finding
    return finding.model_copy(update={"detail": f"{finding.detail}\n{RESTORED}"})


def _without_rules_file(board: Path) -> dict[str, Any]:
    """KiCad's DRC as if the project had no rules file."""
    with kicad_workspace(board) as workspace:
        copy = workspace.copy_of(board)
        restore(copy.with_suffix(".kicad_pro"))
        copy.with_suffix(".kicad_dru").unlink(missing_ok=True)
        return _report(workspace, ["pcb", "drc"], board, DRC_TIMEOUT)


def kicad_checks(project: KicadProject) -> list[Finding]:
    jobs = []
    if project.schematic:
        jobs.append(("erc", ["sch", "erc"], project.schematic, ERC_TIMEOUT, convert_erc))
    if project.board:
        command = ["pcb", "drc", *(["--schematic-parity"] if project.schematic else [])]
        jobs.append(("drc", command, project.board, DRC_TIMEOUT, convert_drc))

    ids = FindingIds()
    unread = unread_sheets(project.schematic) if project.schematic else []
    findings = [_sheet_not_read(ids, *sheet) for sheet in unread]
    with kicad_workspace(project.source) as workspace, ThreadPoolExecutor(3) as pool:
        base = workspace.copy_of(project.source)
        restored, off = restore(base.with_suffix(".kicad_pro"))
        quiet = silenced(base.with_suffix(".kicad_dru"))
        mask = show_mask_zones(workspace.copy_of(project.board)) if project.board else {}
        both = project.schematic and project.board
        comparing = pool.submit(compare_board, project) if both else None
        running = [pool.submit(_report, workspace, *job[1:4]) for job in jobs]
        bare = pool.submit(_without_rules_file, project.board) if quiet and project.board else None
        try:
            compared = comparing.result() if comparing else None
        except IngestError:
            # ERC or DRC reports the same unreadable file below.
            compared = None
        for (tool, *_, convert), report in zip(jobs, running, strict=True):
            try:
                result = report.result()
            except IngestError as error:
                findings.append(_not_run(ids, tool, error))
                result = {}
            if tool == "drc":
                result = name_mask_zones(result, mask)
            if tool == "drc" and bare and result:
                try:
                    found = {"violations": uncovered(result, bare.result())}
                except IngestError as error:
                    findings.append(_not_run(ids, tool, error))
                    found = {}
                findings += [
                    f.model_copy(update={"detail": f"{f.detail}\n{UNCOVERED}"})
                    for f in convert(found, ids)
                ]
            result, hidden = _without_excluded(result)
            notes = (
                off_note(ids, tool, off.get(tool, []), quiet and tool == "drc"),
                excluded_note(ids, tool, hidden),
            )
            findings += [note for note in notes if note]
            if tool == "drc" and compared:
                result, nets = _compared(result, compared, ids)
                findings += nets
            findings += [_restored(f, restored) for f in convert(result, ids)]
    return by_severity(findings)
