from __future__ import annotations

import re

from ...models import EditOp, Fix
from .. import names
from ..circuit import Circuit, at
from ..registry import Hit, rule


def _normal(net: str) -> str:
    text = names.leaf(net).upper()
    text = re.sub(r"(\d+)\.(\d+)V", r"\1V\2", text)
    text = re.sub(r"(?<=\w)[_\-. ]+(?=\w)", "", text)
    return text.removeprefix("+")


def _one_slip(a: str, b: str) -> bool:
    """One interior letter added, dropped or two swapped. Ends and digits carry meaning."""
    if len(a) == len(b):
        diff = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
        if len(diff) != 2 or diff[1] != diff[0] + 1:
            return False
        i, j = diff
        return a[i] == b[j] and a[j] == b[i] and (a[i] + a[j]).isalpha()
    short, long = sorted((a, b), key=len)
    if len(long) - len(short) != 1:
        return False
    return any(
        long[i].isalpha() and long[:i] + long[i + 1 :] == short for i in range(1, len(long) - 1)
    )


def _slipped(a: str, b: str) -> bool:
    split = re.compile(r"[_\-. ]+")
    left, right = split.split(names.leaf(a).upper()), split.split(names.leaf(b).upper())
    if len(left) != len(right):
        return False
    diff = [(x, y) for x, y in zip(left, right, strict=True) if x != y]
    return len(diff) == 1 and min(map(len, diff[0])) >= 4 and _one_slip(*diff[0])


@rule("net-name-typo", "Single-pin net looks like a misspelt net name", "warning")
def net_name_typo(c: Circuit):
    named = [n for n in c.net_names if not names.is_auto(n) and not names.is_unconnected(n)]
    shared = [n for n in named if len(c.on_with_dnp(n)) > 1]
    for net in named:
        ends = c.on_with_dnp(net)
        if len(ends) != 1 or c.kind(ends[0][0]) in {"TP", "H"}:
            continue
        path = net.rpartition("/")[0]
        near = [n for n in shared if n.rpartition("/")[0] in {path, ""} or not path]
        tail = net.rpartition("/")[2]
        same = [n for n in near if _normal(n) == _normal(net) and n.rpartition("/")[2] != tail]
        close = same or [n for n in near if _slipped(net, n)]
        if len(close) != 1:
            continue
        target, (part, pin) = close[0], ends[0]
        yield Hit(
            title=f"Net {net} has one pin and looks like {target}",
            detail=(
                f"Only {part.ref} pin {pin.number} is on {net}, while {target} joins "
                f"{len(c.on_with_dnp(target))} pins. If the names were meant to match, this pin "
                "is not connected."
            ),
            locations=[at(part, pin, net)],
            evidence=[c.cite_net(net), c.cite_net(target)],
            confidence=0.85 if same else 0.7,
            fix=Fix(
                summary=f"Move {part.ref} pin {pin.number} to {target}",
                edits=[EditOp(op="connect", ref=part.ref, pin=pin.number, net=target)],
            )
            if same
            else None,
        )
