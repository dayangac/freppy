from __future__ import annotations

from .model import Made, Result

ANSWER = {"yes": "No fault found", "no": "Does not fit", "unknown": "Cannot be known"}
CLEAR = "No fault found."
NOT_COMPARED = "Not compared: height, heat, noise and what the firmware expects. Prices and stock are not known here."


def said(found: Result) -> str:
    more = "" if found.headline == CLEAR else f" {found.headline}"
    return f"{found.new} for {found.ref} ({found.old}): {ANSWER[found.state].lower()}.{more}"


def report(found: Result) -> str:
    lines = [f"{found.ref}: {found.old} -> {found.new}", f"{ANSWER[found.state]}."]
    order = {"bad": 0, "open": 1, "note": 2, "good": 3}
    marks = {"bad": "wrong", "open": "open", "note": "note", "good": "ok"}
    for r in sorted(found.reasons, key=lambda r: order[r.state]):
        ask = (
            f' Settle it with --{"old-" if r.ask_old else ""}facts, such as "{r.ask}".'
            if r.ask
            else ""
        )
        lines.append(f"  {marks[r.state]:<6}{r.text}{ask}")
    for p in found.pairs:
        name = f"{p.number} {p.name}".strip()
        state = {"yes": p.why, "no": "wrong", "unknown": "not known"}[p.state]
        lines.append(f"  pin {name} on {p.net or 'no net'}: {state}")
    if found.same_pads is not None:
        lines.append(
            "Same pads: the tracks stay."
            if found.same_pads
            else "Other pads or pins: the tracks are laid again."
        )
    if found.state != "no":
        lines.append(found.not_compared)
    return "\n".join(lines)


def made_text(made: Made) -> str:
    where = f"version {made.build_id}" if made.build_id else f"a copy, {made.path}"
    lines = [f"Saved as {where}. Tracks {made.tracks}.", *made.notes]
    lines += [f"KiCad finds: {x}" for x in made.kicad_new]
    return "\n".join(lines)
