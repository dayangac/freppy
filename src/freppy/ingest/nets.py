from __future__ import annotations

import re
from collections.abc import Iterable

from freppy.models import Net, Node, Part, Pin

_NAMES = {
    "dblquote": '"',
    "quote": "'",
    "lt": "<",
    "gt": ">",
    "backslash": "\\",
    "slash": "/",
    "bar": "|",
    "comma": ",",
    "colon": ":",
    "space": " ",
    "dollar": "$",
    "brace": "{",
}
_ESCAPED = re.compile(r"(?<![~_^$])\{(" + "|".join(_NAMES) + r")\}")


def unescape_net(name: str | None) -> str | None:
    return _ESCAPED.sub(lambda m: _NAMES[m[1]], name) if name else None


def clean_net(name: str | None) -> str | None:
    """A pin's net. KiCad invents an "unconnected-(...)" net for pins that have none."""
    return None if not name or name.startswith("unconnected-(") else unescape_net(name)


def split_etype(pintype: str | None) -> tuple[str, bool]:
    """KiCad's pin type, and whether the pin is meant to stay unconnected."""
    base, _, flag = (pintype or "unspecified").partition("+")
    return base, "no_connect" in (base, flag)


def pin_order(number: str) -> list[tuple[int, int | str]]:
    return [(0, int(t)) if t.isdecimal() else (1, t) for t in re.findall(r"\d+|\D+", number)]


def build_nets(parts: list[Part]) -> list[Net]:
    nets: dict[str, Net] = {}
    for part in parts:
        for pin in part.pins:
            if pin.net:
                nets.setdefault(pin.net, Net(name=pin.net, nodes=[])).nodes.append(
                    Node(ref=part.ref, pin=pin.number)
                )
    return [nets[name] for name in sorted(nets)]


def take_numbers_off(pins: Iterable[Pin]) -> None:
    """Since version 10 KiCad joins the number to the names of a part's pins, as in SDA_5."""
    named = [p for p in pins if p.name]
    # A plug that KiCad 9 saved has plain names like Pin_1.
    if all(p.name.endswith(f"_{p.number}") and p.name != f"Pin_{p.number}" for p in named):
        for pin in named:
            pin.name = pin.name.removesuffix(f"_{pin.number}")
