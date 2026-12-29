from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as ET

from ...models import Finding, Severity
from ..diff.words import finding_line, number
from .model import Checked, Item, Report

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
_LEVEL = {Severity.error: "error", Severity.warning: "warning", Severity.info: "note"}
_RANK = {Severity.error: 0, Severity.warning: 1, Severity.info: 2}
MOST_LISTED = 50
# A comment on GitHub holds 65536 characters.
MOST_MARKDOWN = 60_000


def clean(text: object, most: int = 1000) -> str:
    """Names in a design are untrusted: no control, direction or unpaired characters."""
    kept = "".join(
        " " if unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") else c
        for c in str(text)
    )
    short = re.sub(r"\s+", " ", kept).strip()
    return short if len(short) <= most else short[: most - 3] + "..."


def console(line: str) -> str:
    """A line that a build server cannot take for one of its commands."""
    indent = "  " if line.startswith("  ") else ""
    text = clean(line).replace("##[", "# #[").replace("##vso", "# #vso")
    return indent + re.sub(r"^::", ": :", text)


def _sorted(items: list[Item]) -> list[Item]:
    return sorted(items, key=lambda i: _RANK[i.finding.severity])


def _state(design: Checked) -> dict[str, int]:
    return {s: sum(i.state == s for i in design.items) for s in ("new", "known", "accepted")}


def verdict(report: Report) -> str:
    if report.failing:
        return f"Failed: {number(report.failing, 'new finding')}"
    if report.broken:
        return "Not complete: some checks did not run"
    gone = f"; gone since the base: {len(report.deleted)}" if report.deleted else ""
    return f"Passed: {number(len(report.designs), 'design')}{gone}"


def _counts(design: Checked, base: str | None) -> str:
    n = _state(design)
    parts = [f"{n['new']} new"]
    if base:
        parts += [f"{n['known']} known", f"{len(design.gone)} gone"]
    return ", ".join([*parts, f"{n['accepted']} accepted"])


def text(report: Report) -> list[str]:
    out: list[str] = []
    for d in report.designs:
        out.append(f"{d.design}: {_counts(d, report.base)} ({d.seconds:.1f} s)")
        out += [
            f"  {'FAIL' if report.fails(i) else 'new'} {finding_line(i.finding)} "
            f"[{i.finding.id}] {i.file}:{i.line}"
            for i in _sorted(d.items)
            if i.state == "new"
        ]
        out += [f"  not checked: {p}" for p in d.problems]
        out += [f"  note: {n}" for n in d.notes]
        out += [f"  no longer needed in the baseline: {a.title} [{a.id}]" for a in d.unused]
    out += [f"note: {n}" for n in report.notes]
    return [console(line) for line in [*out, verdict(report)]]


def as_json(report: Report) -> str:
    data = report.model_dump(mode="json", exclude_none=True)
    data |= {"failing": report.failing, "exit_code": report.exit_code}
    return json.dumps(data, indent=2) + "\n"


def junit(report: Report) -> str:
    """One suite per design, one case per finding. Only what fails is a failure."""
    root = ET.Element("testsuites")
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    for n, d in enumerate(report.designs):
        fails = [i for i in _sorted(d.items) if report.fails(i)]
        rest = [i for i in _sorted(d.items) if not report.fails(i)]
        whole = not fails and not d.problems
        suite = ET.SubElement(
            root, "testsuite", name=clean(d.design) or "design", package="freppy", id=str(n),
            timestamp=stamp, hostname="localhost", time=f"{d.seconds:.3f}", errors=str(len(d.problems)),
            failures=str(len(fails)), tests=str(len(d.items) + len(d.problems) + whole),
        )  # fmt: skip
        ET.SubElement(suite, "properties")

        def case(name: str, kind: str, suite: ET.Element = suite, d: Checked = d) -> ET.Element:
            return ET.SubElement(
                suite, "testcase", name=clean(name) or "finding", classname=clean(f"{d.design}.{kind}"),
                time="0",
            )  # fmt: skip

        for i in fails:
            f = i.finding
            node = ET.SubElement(
                case(f"{finding_line(f)} [{f.id}]", f.rule), "failure",
                message=clean(f.title), type=clean(f.rule),
            )  # fmt: skip
            node.text = clean(f"{f.detail} ({i.file}:{i.line})", 4000)
        for i in rest:
            why = {"accepted": f"accepted: {i.reason}", "known": f"known at {report.base}"}
            node = case(f"{finding_line(i.finding)} [{i.finding.id}]", i.finding.rule)
            message = why.get(i.state, f"{i.finding.severity} does not fail")
            ET.SubElement(node, "skipped", message=clean(message))
        for p in d.problems:
            ET.SubElement(case(p, "not_run"), "error", message=clean(p), type="not_run")
        if whole:
            case("no new findings", "result")
        ET.SubElement(suite, "system-out")
        ET.SubElement(suite, "system-err")
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _logical(f: Finding) -> list[dict]:
    named = dict.fromkeys(
        clean(f"{x.ref}.{x.pin}" if x.ref and x.pin else x.ref or x.net or "") for x in f.locations
    )
    return [{"fullyQualifiedName": n} for n in list(named)[:20] if n]


def sarif(report: Report) -> str:
    rules: dict[str, int] = {}
    results = []
    for d in report.designs:
        for i in _sorted(d.items):
            f = i.finding
            rule = clean(f.rule)
            at = rules.setdefault(rule, len(rules))
            place: dict = {
                "physicalLocation": {
                    "artifactLocation": {"uri": quote(i.file, safe="/"), "uriBaseId": "SRCROOT"},
                    "region": {"startLine": i.line},
                }
            }
            if logical := _logical(f):
                place["logicalLocations"] = logical
            key = hashlib.sha256(f"{d.design}\0{f.rule}\0{f.id}".encode()).hexdigest()
            result = {
                "ruleId": rule, "ruleIndex": at, "level": _LEVEL[f.severity],
                "message": {"text": clean(f"{finding_line(f)}. {f.detail}", 4000)},
                "locations": [place], "partialFingerprints": {"freppyFinding/v1": key},
            }  # fmt: skip
            if report.base:
                result["baselineState"] = "unchanged" if i.state == "known" else "new"
            result["suppressions"] = (
                [{"kind": "external", "justification": clean(i.reason)}]
                if i.state == "accepted"
                else []
            )
            results.append(result)
    problems = [
        {"level": "error", "message": {"text": clean(f"{d.design}: {p}")}}
        for d in report.designs
        for p in d.problems
    ] + [{"level": "note", "message": {"text": clean(n)}} for n in report.notes]
    run = {
        "tool": {
            "driver": {
                "name": "freppy",
                "version": report.version,
                "rules": [
                    {"id": r, "shortDescription": {"text": r.replace("_", " ") or "finding"}}
                    for r in rules
                ],
            }
        },
        "invocations": [
            {"executionSuccessful": not report.broken, "toolExecutionNotifications": problems}
        ],
        "columnKind": "unicodeCodePoints",
        "results": results,
    }
    return json.dumps({"$schema": SARIF_SCHEMA, "version": "2.1.0", "runs": [run]}, indent=2) + "\n"


def _code(text: object, most: int = 300) -> str:
    """Untrusted text in markdown: entities cannot open a link, a tag, a table cell or a mention."""
    short = re.sub(r"(@|://|(?i:www)(?=\.))", "\\1\u2060", clean(text, most))
    body = re.sub(r"[^A-Za-z0-9 \u0080-\U0010ffff]", lambda m: f"&#{ord(m[0])};", short)
    return f"<code>{body}</code>" if body else ""


def _table(items: list[Item]) -> list[str]:
    rows = [
        f"| {i.finding.severity} | {_code(finding_line(i.finding).partition(' ')[2])} | "
        f"{_code(f'{i.file}:{i.line}')} | {_code(i.finding.id)} |"
        for i in items[:MOST_LISTED]
    ]
    more = (
        [f"\n{len(items) - MOST_LISTED} more are not listed."] if len(items) > MOST_LISTED else []
    )
    return ["| Severity | Finding | Place | Id |", "| --- | --- | --- | --- |", *rows, *more]


def _folded(title: str, lines: list[str]) -> list[str]:
    return ["", f"<details><summary>{title}</summary>", "", *lines, "", "</details>"]


def markdown(report: Report) -> str:
    """A summary for a pull request, short enough for a comment."""
    out = [f"## {verdict(report)}"]
    if report.base:
        out += ["", f"Compared with {_code(report.base)}."]
    for d in report.designs:
        fails = [i for i in _sorted(d.items) if report.fails(i)]
        milder = [i for i in _sorted(d.items) if i.state == "new" and not report.fails(i)]
        out += ["", f"### {_code(d.design)}", "", _counts(d, report.base)]
        out += [f"\nNot checked: {_code(p)}" for p in d.problems]
        out += [f"\nNote: {_code(n)}" for n in d.notes]
        if fails:
            out += ["", *_table(fails)]
        if milder:
            out += _folded(f"{number(len(milder), 'new finding')} below the limit", _table(milder))
        if d.changes:
            lines = [f"- {_code(c)}" for c in d.changes]
            out += _folded(number(len(lines), "change"), lines)
        if d.gone:
            lines = [f"- {_code(finding_line(f))}" for f in d.gone[:MOST_LISTED]]
            out += _folded(number(len(d.gone), "finding") + " gone", lines)
    out += [f"\nNote: {_code(n)}" for n in report.notes]
    whole = "\n".join(out) + "\n"
    if len(whole) <= MOST_MARKDOWN:
        return whole
    cut = whole[: MOST_MARKDOWN - 200].rpartition("\n")[0]
    closing = "\n\n</details>" if cut.count("<details>") > cut.count("</details>") else ""
    return (
        cut + closing + "\n\nThe rest is cut off here. The full list is in the output of the job.\n"
    )


def _is_json(text: str) -> bool:
    try:
        return {"designs", "failing", "exit_code"} <= set(json.loads(text))
    except (ValueError, TypeError, RecursionError):
        return False


_OURS = {
    as_json: _is_json,
    junit: lambda t: "<testsuites" in t[:200] and (' package="freppy"' in t or "<testsuite " not in t),
    sarif: lambda t: re.search(r'"driver": \{\s*"name": "freppy"', t) is not None,
    markdown: lambda t: re.match(r"## (?:Failed: \d|Not complete: |Passed: \d)", t) is not None,
}


_STREAM = re.compile(r"/dev/(?:null|stdout|stderr|fd/\d+)")


def may_replace(path: Path, make: Callable[[Report], str]) -> bool:
    """Whether `path` is free, empty or an earlier report of the same kind.

    Through a link only an earlier report may be replaced, and nothing may be made.
    """
    if _STREAM.fullmatch(str(path)):
        return True
    if not path.is_file():
        return not path.is_symlink()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return _OURS[make](text) if text else not path.is_symlink()
