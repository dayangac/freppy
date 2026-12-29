from __future__ import annotations

from html import escape
from typing import Literal

from ...models import Design
from .entries import Saved
from .geometry import loops_of, on_copper, side_of
from .judge import judge
from .model import GROUPS, Place, Sheet, Step
from .words import basis, expected, number, spot

Paper = Literal["A4", "Letter"]
SIZES = {"A4": "210mm 297mm", "Letter": "8.5in 11in"}
_STYLE = """
@page { size: %s; margin: 14mm 13mm; }
* { box-sizing: border-box; }
html { background: #fff; color: #000; font: 9.5pt/1.35 Helvetica, Arial, sans-serif; }
body { max-width: 184mm; margin: 0 auto; }
h1 { font-size: 16pt; margin: 0 0 2mm; } h2 { font-size: 12pt; margin: 6mm 0 1mm; border-bottom: 1pt solid #000; break-after: avoid; }
p { margin: 0.6mm 0; } ul { margin: 0.6mm 0; padding-left: 4.5mm; }
.head { display: flex; gap: 8mm; } .head span { flex: 1; border-bottom: 0.5pt solid #000; padding-top: 5mm; }
.warn { border: 1.5pt solid #000; padding: 1.5mm 2.5mm; margin: 2mm 0; break-inside: avoid; }
.step { display: grid; grid-template-columns: 5mm 1fr 52mm; gap: 2.5mm; padding: 2mm 0; border-bottom: 0.4pt solid #888; break-inside: avoid; }
.box { width: 4mm; height: 4mm; border: 1pt solid #000; text-align: center; font-size: 9pt; line-height: 3.4mm; }
.step h3 { font-size: 10pt; margin: 0; overflow-wrap: anywhere; } .danger h3::before { content: "DANGER  "; }
.small { font-size: 8pt; } .step div { min-width: 0; overflow-wrap: anywhere; }
.read { border: 0.8pt solid #000; padding: 1mm 1.5mm; margin-top: 1mm; }
svg.pic { width: 52mm; height: 34mm; border: 0.4pt solid #888; display: block; }
table { border-collapse: collapse; width: 100%%; font-size: 7.8pt; } td, th { border: 0.4pt solid #888; padding: 0.6mm 1mm; text-align: left; vertical-align: top; overflow-wrap: anywhere; }
tr { break-inside: avoid; } thead { display: table-header-group; }
"""


def _path(points) -> str:
    return "M" + "L".join(f"{x:.2f} {y:.2f}" for x, y in points) + "Z"


def _symbols(design: Design) -> str:
    """Each side of the board once; every picture is a cut-out of one of them."""
    board = design.board
    edge = " ".join(_path(loop) for loop in board.outline if len(loop) > 2)
    out = []
    for side in ("top", "bottom"):
        pads = [
            _path(loop)
            for p in board.pads
            if on_copper(p) and side_of(p) in {side, "both"}
            for loop in loops_of(p)
        ]
        out.append(
            f'<g id="{side}"><path d="{edge}" fill="none" stroke="#000" stroke-width=".2"/>'
            f'<path d="{" ".join(pads)}" fill="#bbb" stroke="#555" stroke-width=".04"/></g>'
        )
    return f'<svg width="0" height="0" style="position:absolute"><defs>{"".join(out)}</defs></svg>'


def picture(places: list[Place], black: Place | None) -> str:
    """A cut-out with numbered marks. The bottom is drawn as seen from below."""
    known = [p for p in places if p.x is not None]
    if not known:
        return "<div></div>"
    side = "bottom" if known[0].side == "bottom" else "top"
    marks = [
        (p, str(i + 1) if len(places) > 1 else "")
        for i, p in enumerate(places)
        if p.x is not None and p.side in {side, "both"}
    ]
    if black and black.x is not None and black.side in {side, "both"}:
        marks.append((black, "GND"))
    turn = -1 if side == "bottom" else 1
    xs, ys = [p.x * turn for p, _ in marks], [p.y for p, _ in marks]
    wide = max((max(xs) - min(xs)) * 1.2 + 9, ((max(ys) - min(ys)) * 1.2 + 9) * 52 / 34, 15.6)
    tall = wide * 34 / 52
    left, top = (max(xs) + min(xs) - wide) / 2, (max(ys) + min(ys) - tall) / 2
    r = wide / 34
    out = [
        f'<svg class="pic" viewBox="{left:.2f} {top:.2f} {wide:.2f} {tall:.2f}" role="img" aria-label="{side} side">'
    ]
    out.append(f'<g transform="scale({turn} 1)"><use href="#{side}"/></g>')
    for p, name in marks:
        x, y = p.x * turn, p.y
        out.append(
            f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r:.2f}" fill="none" stroke="#000" stroke-width="{r / 3:.3f}"/>'
        )
        if name:
            style = f'font-size="{r * 2:.2f}" font-weight="700" stroke="#fff" stroke-width="{r / 2:.2f}" paint-order="stroke"'
            out.append(f'<text x="{x + r * 1.2:.2f}" y="{y - r * 0.8:.2f}" {style}>{name}</text>')
    out.append(
        f'<text x="{left + wide * 0.02:.2f}" y="{top + tall * 0.97:.2f}" font-size="{r * 1.5:.2f}">{side} side</text></svg>'
    )
    return "".join(out)


def _step(step: Step, saved: Saved, drawn: bool) -> str:
    entry = saved.entries.get(step.id)
    out = [
        f'<section class="step{" danger" if step.danger else ""}"><div class="box">{"x" if entry and entry.done else ""}</div><div>'
    ]
    out.append(f"<h3>{escape(step.title)}</h3><p>{escape(step.do)}</p>")
    if len(step.places) == 1:
        out.append(
            f"<p>{'Red probe' if step.black else 'Place'}: <b>{escape(spot(step.places[0]))}</b></p>"
        )
    elif step.places:
        out.append(
            "<ol class='small'>"
            + "".join(f"<li>{escape(spot(p))}</li>" for p in step.places)
            + "</ol>"
        )
    if step.more_places:
        out.append(f"<p>And {step.more_places} more places.</p>")
    if step.black:
        out.append(f"<p>Black probe: <b>{escape(spot(step.black))}</b></p>")
    out.append(
        f'<p class="small">Known {escape(basis(step))}. {escape(step.why)}</p>'.replace(
            "Known not known", "Not known"
        )
    )
    if step.expect:
        value = ""
        if entry and entry.value is not None:
            verdict = judge(step, entry.value)
            value = f"<b>{escape(number(entry.value, step.expect.unit))}</b> {escape(verdict.text)}"
        out.append(
            f'<div class="read">Expected: <b>{escape(expected(step.expect))}</b><br>Measured: {value or "____________ " + step.expect.unit}</div>'
        )
        for when, title in (("low", "Too low"), ("high", "Too high")):
            said = [x.text for x in step.look if x.when == when]
            if said:
                out.append(f'<p class="small">{title}, look at: {escape("; ".join(said))}.</p>')
    out.append(
        "</div>" + (picture(step.places, step.black) if drawn else "<div></div>") + "</section>"
    )
    return "".join(out)


def page(sheet: Sheet, design: Design, saved: Saved, paper: Paper = "A4") -> str:
    drawn = design.board is not None
    out = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">",
        f"<title>First test of {escape(sheet.name)}</title><style>{_STYLE % SIZES[paper]}</style></head><body>",
        _symbols(design) if drawn else "",
        f"<h1>First test of {escape(sheet.name)}</h1>",
        '<div class="head"><span>Board number</span><span>Date</span><span>Name</span></div>',
    ]
    for hazard in sheet.hazards:
        out.append(f'<div class="warn"><b>{escape(hazard.title)}.</b> {escape(hazard.text)}</div>')
    for group, title in GROUPS.items():
        steps = [s for s in sheet.steps if s.group == group]
        if steps:
            out.append(f"<h2>{title}</h2>" + "".join(_step(s, saved, drawn) for s in steps))
    for chip in sheet.controllers:
        out.append(
            f"<h2>Pins of {escape(chip.ref)} {escape(chip.value)}</h2><p>{escape(chip.marks)}</p>"
        )
        out.append(
            "<table><thead><tr><th>Pin</th><th>Name</th><th>Net</th><th>Connected to</th><th>Direction</th><th>Careful</th></tr></thead><tbody>"
        )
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
            out.append("<tr>" + "".join(f"<td>{escape(x)}</td>" for x in cells) + "</tr>")
        out.append("</tbody></table>")
        if chip.left:
            lines = [f"Pin {x.number} ({x.name}), {x.net}: {x.why}" for x in chip.left]
            out.append("<p>Left out of the files for the firmware:</p><ul>")
            out += [f"<li>{escape(x)}</li>" for x in lines]
            out.append("</ul>")
    if sheet.missing:
        out.append(
            "<h2>Not known</h2><ul>"
            + "".join(f"<li>{escape(x)}</li>" for x in sheet.missing)
            + "</ul>"
        )
    out.append("</body></html>")
    return "".join(out)
