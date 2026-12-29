from __future__ import annotations

import math
import re
from typing import Literal

import numpy as np
from pydantic import Field

from ...author.symbols import Symbol
from ...models import Model, Pad
from .lands import bare, covered, hole_of, land_of, natural, pad_regions, sides_of
from .model import Component

# Pads that hold a part or carry its heat often have no pin in the symbol.
MECHANICAL = re.compile(r"(MP|EP|SH|S|G|TAB|PAD|MH|H|M|NC)\d*", re.IGNORECASE)
_PLUS = {"A", "+", "ANODE", "P", "PLUS", "POS"}
_MINUS = {"K", "C", "-", "CATHODE", "KATHODE", "N", "MINUS", "NEG"}


class Check(Model):
    """One thing that people get wrong with parts. `fault` is sure, `look` is for a person."""

    id: str
    state: Literal["ok", "look", "fault"]
    title: str
    detail: str = ""
    pads: list[str] = Field(default_factory=list)


def _names(numbers) -> str:
    rows = sorted(set(numbers), key=natural)
    return ", ".join(rows[:12]) + (f" and {len(rows) - 12} more" if len(rows) > 12 else "")


def _count(n: int, word: str, does: str = "") -> str:
    """`1 pin has no pad`, `2 pins have no pad`."""
    verb = {"have": "has", "are": "is"}.get(does.split(" ")[0], "") if n == 1 else ""
    tail = f"{verb} {does.partition(' ')[2]}" if verb else does
    return f"{n} {word}{'' if n == 1 else 's'} {tail}".strip()


def _courtyard(part: Component) -> Check:
    said = " ".join(part.shape.warnings)
    if "no courtyard" in said:
        return Check(id="courtyard", state="look", title="No courtyard in the source",
                     detail="The pads plus 0.25 mm are used. The body may be larger.")  # fmt: skip
    if "convex hull" in said:
        return Check(id="courtyard", state="look", title="The courtyard is not one closed outline")
    return Check(id="courtyard", state="ok", title="Courtyard is there")


def _has(layers: list[str], kind: str) -> bool:
    return any(n.endswith(f".{kind}") for n in layers)


def _openings(part: Component) -> list[Check]:
    if not part.openings:
        return [Check(id="openings", state="look", title="Mask and paste are not in the source",
                      detail="Openings as large as the pads are written.")]  # fmt: skip
    pads = part.shape.pads
    out = []
    for kind, word in (("Mask", "solder mask opening"), ("Paste", "solder paste")):
        openings = [p for p in pads if _has(p.layers, kind)]
        missing = []
        for pad in pads:
            if bare(pad) or not land_of(pad).sides or _has(pad.layers, kind):
                continue
            if kind == "Paste" and pad.drill:
                continue
            # A large pad often gets its paste as several smaller openings, and a via in a pad
            # lies in the opening of that pad.
            inside = [(q.x, q.y) for q in openings if q is not pad]
            around = [q for q in openings if q.number == pad.number and q is not pad]
            if inside and covered(pad_regions(pad), np.array(inside)).any():
                continue
            if any(covered(pad_regions(q), np.array([(pad.x, pad.y)]))[0] for q in around):
                continue
            missing.append(pad.number or "(no number)")
        if missing:
            out.append(Check(
                id=kind.lower(), state="look", title=_count(len(missing), "pad", f"without {word}"),
                pads=sorted(set(missing), key=natural),
            ))  # fmt: skip
        else:
            out.append(Check(id=kind.lower(), state="ok", title=f"Every pad has its {word}"))
    return out


def turns(pads: list[Pad]) -> int:
    """1 when the numbers go around counter-clockwise as seen, -1 clockwise, 0 when they do neither."""
    by: dict[int, list[Pad]] = {}
    for pad in pads:
        if pad.number.isdigit():
            by.setdefault(int(pad.number), []).append(pad)
    numbers = sorted(by)
    if len(numbers) < 6 or numbers != list(range(1, len(numbers) + 1)):
        return 0
    spots = [
        (sum(p.x for p in by[n]) / len(by[n]), sum(p.y for p in by[n]) / len(by[n]))
        for n in numbers
    ]
    middle = (sum(x for x, _ in spots) / len(spots), sum(y for _, y in spots) / len(spots))
    reach = max(math.dist(middle, s) for s in spots)
    # One row has no direction. The narrow side of the cloud is its smaller spread.
    if (
        np.linalg.svd(np.array(spots) - middle, compute_uv=False)[1]
        < 0.05 * reach * len(spots) ** 0.5
    ):
        return 0
    ring = [s for s in spots if math.dist(middle, s) > 0.2 * reach]
    if len(ring) < len(spots) - 1:
        return 0
    angles = [math.atan2(-(y - middle[1]), x - middle[0]) for x, y in ring]
    steps = [(b - a + math.pi) % (2 * math.pi) - math.pi
             for a, b in zip(angles, angles[1:] + angles[:1], strict=True)]  # fmt: skip
    total = round(sum(steps) / (2 * math.pi))
    if abs(total) != 1:
        return 0
    against = sum(1 for s in steps if s * total < -1e-9)
    return total if not against else 0


def _mirrored(part: Component) -> list[Check]:
    way = turns([p for p in part.shape.pads if land_of(p).sides])
    if way == 0:
        return []
    if way > 0:
        return [Check(id="mirrored", state="ok", title="Pins count counter-clockwise from above")]
    if part.shape.pads and all(sides_of(p.layers) == {"B"} for p in part.shape.pads):
        return []
    return [Check(
        id="mirrored", state="look", title="Pins count clockwise from above",
        detail="Chips count the other way. This is right for some connectors and wrong for a "
               "footprint that was drawn from below.",
    )]  # fmt: skip


def _pole(name: str) -> str:
    word = name.strip().upper()
    return "plus" if word in _PLUS else "minus" if word in _MINUS else ""


def _poles(part: Component) -> dict[str, str]:
    """Which pad is plus and which is minus, as far as the footprint itself says it."""
    shape = part.shape
    out = {}
    for number in {p.number for p in shape.pads if p.number}:
        if pole := _pole(shape.pin_names.get(number, "")) or _pole(number):
            out[number] = pole
    if out:
        return out
    # In KiCad's libraries pad 1 of a diode is the cathode, and pad 1 of a capacitor is plus.
    if part.origin == "KiCad library" and {p.number for p in shape.pads if p.number} == {"1", "2"}:
        library = shape.source.partition(":")[0]
        if library.startswith(("Diode_", "LED_")) and re.match(r"(D|LED)_", shape.name):
            return {"1": "minus", "2": "plus"}
        if library.startswith("Capacitor_") and shape.name.startswith("CP_"):
            return {"1": "plus", "2": "minus"}
    return out


def against_symbol(part: Component, symbol: Symbol) -> list[Check]:
    pads = {p.number for p in part.shape.pads if p.number}
    pins = {p.number: p.name for p in symbol.pins}
    homeless = sorted(set(pins) - pads, key=natural)
    extra = sorted((n for n in pads - set(pins) if not MECHANICAL.fullmatch(n)), key=natural)
    out = []
    if homeless:
        out.append(
            Check(
                id="pins",
                state="fault",
                title=_count(len(homeless), "pin", "have no pad"),
                detail=f"Pins {_names(homeless)} of {symbol.name}.",
                pads=homeless,
            )
        )
    if extra:
        out.append(Check(
            id="pads", state="look", title=_count(len(extra), "pad", "have no pin"),
            detail=f"Pads {_names(extra)}. The symbol has {len(pins)} pins, the part {len(pads)} "
                   "numbered pads.", pads=extra))  # fmt: skip
    if not homeless and not extra:
        out.append(Check(id="pins", state="ok", title=f"All {len(pins)} pins have a pad"))
    said = _poles(part)
    swapped = [n for n, pole in said.items() if (p := _pole(pins.get(n, ""))) and p != pole]
    if swapped:
        out.append(Check(
            id="polarity", state="fault", title="Plus and minus are swapped",
            detail="; ".join(f"pad {n} is {said[n]}, pin {n} is {pins[n]}"
                             for n in sorted(swapped, key=natural)), pads=sorted(swapped),
        ))  # fmt: skip
    elif said and any(_pole(pins.get(n, "")) for n in said):
        out.append(Check(id="polarity", state="ok", title="Plus and minus agree"))
    names = {k: v for k, v in part.shape.pin_names.items() if not _pole(v)}
    other = [n for n, name in names.items()
             if pins.get(n) and _word(name) not in _words(pins[n]) and not _pole(pins[n])]  # fmt: skip
    if other:
        first = min(other, key=natural)
        out.append(Check(
            id="names", state="look", title=_count(len(other), "pin", "have another name"),
            detail=f"Pad {first} is {names[first]} here and {pins[first]} in the symbol.",
            pads=sorted(other, key=natural)))  # fmt: skip
    return out


def _word(text: str) -> str:
    return re.sub(r"[^a-z0-9+-]", "", text.lower())


def _words(text: str) -> set[str]:
    return {_word(t) for t in [text, *re.split(r"[/,\s()]+", text)]}


def _same_place(part: Component) -> list[Check]:
    seen: dict[tuple[float, float], str] = {}
    twice = []
    for pad in part.shape.pads:
        hole = hole_of(pad)
        if hole is None:
            continue
        key = (round(hole.x, 2), round(hole.y, 2))
        if key in seen:
            twice.append(pad.number or "(no number)")
        seen[key] = pad.number
    if not twice:
        return []
    return [Check(id="holes", state="look", title=_count(len(twice), "hole", "are drilled twice"),
                  pads=twice)]  # fmt: skip


def check(part: Component, symbol: Symbol | None = None) -> list[Check]:
    out = against_symbol(part, symbol) if symbol else []
    out += [*_mirrored(part), _courtyard(part), *_openings(part), *_same_place(part)]
    return sorted(out, key=lambda c: ("fault", "look", "ok").index(c.state))
