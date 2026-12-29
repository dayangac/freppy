from __future__ import annotations

import re

from .entries import Saved
from .judge import judge
from .model import GROUPS, Sheet
from .words import basis, expected, number, spot


def _md(text: str | None) -> str:
    """Design text must not become markup, links or a new line."""
    text = re.sub(r"\s+", " ", text or "")
    return re.sub(r"([\\`*_\[\]<>|#~!])", r"\\\1", text)


def markdown(sheet: Sheet, saved: Saved) -> str:
    out = [f"# First test of {_md(sheet.name)}", ""]
    for hazard in sheet.hazards:
        out += [f"> **{_md(hazard.title)}.** {_md(hazard.text)}", ""]
    for group, title in GROUPS.items():
        steps = [s for s in sheet.steps if s.group == group]
        if not steps:
            continue
        out += [f"## {title}", ""]
        for step in steps:
            entry = saved.entries.get(step.id)
            out.append(f"- [{'x' if entry and entry.done else ' '}] **{_md(step.title)}**")
            out.append(f"  - {_md(step.do)}")
            out += [f"  - {_md(spot(p))}" for p in step.places]
            if step.more_places:
                out.append(f"  - and {step.more_places} more places")
            if step.black:
                out.append(f"  - Black probe: {_md(spot(step.black))}")
            if step.expect:
                out.append(f"  - Expected: {_md(expected(step.expect))}")
            out.append(f"  - Known: {basis(step)}. {_md(step.why)}".rstrip())
            if step.expect:
                if entry and entry.value is not None:
                    verdict = judge(step, entry.value)
                    out.append(
                        f"  - Measured: {number(entry.value, step.expect.unit)}. {_md(verdict.text)}"
                    )
                    out += [f"    - {_md(x.text)}" for x in verdict.look]
                else:
                    out.append("  - Measured: ______")
        out.append("")
    for chip in sheet.controllers:
        out += [f"## Pins of {_md(chip.ref)} {_md(chip.value)}", "", _md(chip.marks), ""]
        out += [
            "| Pin | Name | Net | Connected to | Direction | Careful |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for r in chip.rows:
            way = "not known" if r.direction == "unknown" else f"{r.direction} ({r.direction_from})"
            cells = (
                r.number,
                r.name,
                r.net or "not connected",
                ", ".join(r.on),
                way,
                f"{r.reserved} ({r.reserved_from})" if r.reserved else "",
            )
            out.append("| " + " | ".join(_md(x) for x in cells) + " |")
        out.append("")
        if chip.left:
            out += ["Left out of the files for the firmware:", ""]
            out += [
                f"- Pin {x.number} ({_md(x.name)}), {_md(x.net)}: {_md(x.why)}" for x in chip.left
            ]
            out.append("")
    if sheet.missing:
        out += ["## Not known", "", *(f"- {_md(x)}" for x in sheet.missing), ""]
    return "\n".join(out)
