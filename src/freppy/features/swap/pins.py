from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from ...checks import names
from ...models import Pin

_SAME = [
    ("VCC", "VDD", "V+", "VS", "VS+", "VCC+", "VDD+"),
    ("GND", "VSS", "0V"),
    ("IN", "VIN", "VI", "INPUT"),
    ("OUT", "VOUT", "VO", "OUTPUT"),
    ("ADJ", "ADJUST", "VADJ"),
    ("A", "ANODE"), ("K", "CATHODE"),
    ("G", "GATE"), ("S", "SOURCE"), ("D", "DRAIN"),
    ("B", "BASE"), ("C", "COLLECTOR"), ("E", "EMITTER"),
    ("EN", "ENABLE", "CE", "!SHDN", "!SHUTDOWN", "!DIS"),
    ("!CS", "!SS", "!CE"), ("!RESET", "!RST", "!MR"),
    ("!WP", "!W"), ("NC", "DNC", "N/C"),
]  # fmt: skip
_ONE = {word: group[0] for group in _SAME for word in group}
_NUMBERED = re.compile(r"PIN_?\d+|P\d+")


def words_of(name: str) -> list[str]:
    """The jobs that a pin name lists. A bar over a name turns its meaning round, so it stays."""
    text = re.sub(r"~\{([^}]*)\}", r"!\1", name.replace("{slash}", "/")).upper().strip()
    text = re.sub(r"^~(?=\w)", "!", text)
    if text in {"", "!", "~", "N/C"}:
        return ["NC"] if text == "N/C" else []
    found = []
    for part in re.split(r"[/\s,()|]+", text):
        if not part or part == "!":
            continue
        word = "!" + part[:-1] if len(part) > 1 and part.endswith("#") else part
        found.append(_ONE.get(word, word))
    return list(dict.fromkeys(found))


def key_of(pin: Pin) -> str:
    """One name for the job of a pin; empty if its name says none, as with a plain number."""
    if pin.etype == "no_connect":
        return "NC"
    found = words_of(pin.name)
    if not found or pin.name.strip() == pin.number or _NUMBERED.fullmatch(pin.name.strip().upper()):
        return ""
    return "/".join(found)


@dataclass
class Meeting:
    """Which net each pin of the new part gets, and why that is right or cannot be said."""

    nets: dict[str, str | None] = field(default_factory=dict)
    old: dict[str, Pin] = field(default_factory=dict)
    why: dict[str, str] = field(default_factory=dict)
    # New pin or, for a job that is lost, nothing; the words; whether it settles the answer.
    faults: list[tuple[str, str, bool, str | None]] = field(default_factory=list)
    notes: list[tuple[str, str]] = field(default_factory=list)
    said: list[str] = field(default_factory=list)
    whole: bool = True


def shown(pin: Pin) -> str:
    return f"pin {pin.number} ({pin.name})" if pin.name.strip("~ ") else f"pin {pin.number}"


def either_way(old: list[Pin], new: list[Pin]) -> Meeting:
    """Two pins that are alike."""
    found = Meeting()
    for a, b in zip(old, new, strict=True):
        found.nets[b.number], found.old[b.number] = a.net, a
        found.why[b.number] = "both ways round are right"
    return found


def by_number(old: list[Pin], new: list[Pin], why: str) -> Meeting:
    found, have = Meeting(), {p.number: p for p in old}
    for pin in new:
        if pin.number in have:
            found.nets[pin.number], found.old[pin.number] = have[pin.number].net, have[pin.number]
            found.why[pin.number] = why
        else:
            found.nets[pin.number] = None
            found.faults.append((pin.number, f"The old part has no pin {pin.number}.", False, None))
    for pin in old:
        if pin.number not in found.nets and pin.net:
            found.whole = False
            text = f"The new part has no pin {pin.number}, which is on {pin.net}."
            found.faults.append(("", text, True, pin.net))
    return found


def by_job(
    old: list[Pin],
    new: list[Pin],
    used: set[str],
    units: tuple[dict, dict] | None = None,
    twins: bool = False,
) -> Meeting:
    """Match pins by what they do. `used` holds the nets that lead on to other parts."""
    found = Meeting()
    mine, theirs = defaultdict(list), defaultdict(list)
    for pin in old:
        mine[key_of(pin)].append(pin)
    for pin in new:
        theirs[key_of(pin)].append(pin)
    # Words such as SO/IO1 and DO/IO1 share one job; only a match that is the only one counts.
    for key in [k for k in theirs if k and k != "NC" and k not in mine]:
        close = [
            k for k in mine if k and k not in theirs and set(k.split("/")) & set(key.split("/"))
        ]
        back = [
            k
            for k in theirs
            if len(close) == 1 and k not in mine and set(k.split("/")) & set(close[0].split("/"))
        ]
        if len(close) == 1 and len(back) == 1:
            mine[key] = mine.pop(close[0])
            for pin in theirs[key]:
                found.notes.append(
                    (
                        pin.number,
                        f"{shown(mine[key][0])} and {shown(pin)} share only a part of their names.",
                    )
                )
    lost: list[Pin] = []
    left: list[Pin] = []
    unclear = False
    for key in dict.fromkeys([*mine, *theirs]):
        a, b = mine.get(key, []), theirs.get(key, [])
        if key == "NC":
            for pin in b:
                found.nets[pin.number], found.why[pin.number] = None, "not used by the part"
            continue
        nets = {p.net for p in a}
        if key and a and b and len(nets) == 1:
            for pin in b:
                twin = next((p for p in a if p.number == pin.number), a[0])
                found.nets[pin.number], found.old[pin.number] = a[0].net, twin
                found.why[pin.number] = f"does the job of {shown(twin)}"
        elif not key and twins and len(a) == len(b) == 2:
            for twin, pin in zip(a, b, strict=True):
                found.nets[pin.number], found.old[pin.number] = twin.net, twin
                found.why[pin.number] = "both ways round are right"
        elif a and b and _alike(a, b, units):
            have = {p.number: p for p in a}
            for pin in b:
                twin = have[pin.number]
                found.nets[pin.number], found.old[pin.number] = twin.net, twin
                found.why[pin.number] = "same number, name and kind"
        elif a and b:
            found.whole = False
            unclear = True
            for pin in b:
                text = f"Several pins are called {pin.name or 'nothing'}. Which one does what cannot be told."
                found.faults.append((pin.number, text, False, None))
        else:
            lost += a
            left += b
    for pin in left:
        found.nets[pin.number] = None
        if pin.etype in {"output", "open_collector", "open_emitter", "tri_state"}:
            found.why[pin.number] = "an output that may stay open"
        elif pin.etype in {"input", "power_in"}:
            text = f"Its {shown(pin)} is an input that the old part does not have. Nothing would drive it."
            found.whole = False
            found.faults.append((pin.number, text, not lost and not unclear, None))
        else:
            text = f"Nothing says what its {shown(pin)} does here. The old part has no such pin."
            found.faults.append((pin.number, text, False, None))
    fed = {p.net for p in old if key_of(p) == "IN" and p.net}
    for pin in lost:
        if not pin.net or pin.net not in used:
            continue
        if key_of(pin) == "EN" and pin.net in fed:
            found.said.append(
                f"{shown(pin)} only kept the old part on. The new one has no such pin and is always on."
            )
            continue
        found.whole = False
        text = f"No pin of the new part does the job of {shown(pin)} on {pin.net}."
        found.faults.append(("", text, not left and not unclear, pin.net))
    return found


def _alike(a: list[Pin], b: list[Pin], units: tuple[dict, dict] | None) -> bool:
    mine, theirs = ({p.number: (p.name.strip("~ "), p.etype) for p in x} for x in (a, b))
    if mine != theirs:
        return False
    if units is None:
        return False
    groups = [
        Counter(frozenset(n for n, u in x.items() if u == k) for k in set(x.values()))
        for x in units
    ]
    return groups[0] == groups[1]


def is_supply(pin: Pin) -> bool:
    return (
        pin.etype == "power_in"
        and not names.is_ground_pin(pin.name)
        or names.is_power_pin(pin.name)
    )
