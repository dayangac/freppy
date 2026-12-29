from __future__ import annotations

import re

from freppy.checks import run_checks
from freppy.models import Design, PartFacts

_RAIL = re.compile(r"[AD]?GND|\+?\d+(?:\.\d+)?V\d*|VCC|VDD|VBUS")


def _ref(form: str):
    def rename(ref: str) -> str:
        match = re.fullmatch(r"([A-Z]+)(\d+)", ref)
        if not match:
            return ref
        return form.format(letters=match[1], number=match[2], high=100 + int(match[2]))

    return rename


def _is_auto(net: str) -> bool:
    return net.startswith(("Net-(", "unconnected-("))


def _wrapped(net: str) -> str:
    return net if net.startswith("unconnected-(") else f"<{net}>"


def _leaf_wrapped(net: str) -> str:
    head, slash, tail = net.rpartition("/")
    return net if _is_auto(net) else f"{head}{slash}[{tail}]"


def _on_sheet(net: str) -> str:
    return net if _is_auto(net) else f"/power/{net}"


def _numbered(net: str) -> str:
    head, slash, tail = net.rpartition("/")
    return f"{head}{slash}{tail}_1" if _RAIL.fullmatch(tail) else net


REFS = {
    "U_MCU_1": _ref("{letters}_MCU_{number}"),
    "U1A": _ref("{letters}{number}A"),
    "MCU-U1": _ref("MCU-{letters}{number}"),
    "U100_1": _ref("{letters}{high}_1"),
}
NETS = {
    "<GND>": _wrapped,
    "/power/[GND]": _leaf_wrapped,
    "/power/GND": _on_sheet,
    "GND_1": _numbered,
}


def renamed(design: Design, facts: dict[str, PartFacts], ref=str, net=str):
    """The same circuit under other names, and its datasheet facts."""
    design = design.model_copy(deep=True)
    for part in design.parts:
        part.ref = ref(part.ref)
        for pin in part.pins:
            pin.net = net(pin.net) if pin.net else pin.net
    for item in design.nets:
        item.name = net(item.name)
        for node in item.nodes:
            node.ref = ref(node.ref)
    if board := design.board:
        for pad in board.pads:
            pad.ref = ref(pad.ref)
        for item in [*board.pads, *board.tracks, *board.vias, *board.zones, *board.copper]:
            item.net = net(item.net) if item.net else item.net
    return design, {ref(key): value for key, value in facts.items()}


def _summary(design: Design, facts: dict[str, PartFacts], ref=str, net=str) -> list[tuple]:
    """What was found, with the places given in renamed form."""
    return sorted(
        (
            f.rule,
            f.severity.value,
            f.confidence,
            f.is_gap,
            sorted(
                (ref(x.ref or ""), x.pin or "", net(x.net) if x.net else "") for x in f.locations
            ),
            sorted((e.op, e.value or "") for e in f.fix.edits) if f.fix else [],
        )
        for f in run_checks(design, facts)
    )


def assert_names_do_not_matter(design: Design, facts: dict[str, PartFacts] | None = None) -> None:
    facts = facts or {}
    forms = [(name, {"ref": rename}) for name, rename in REFS.items()]
    nested = any("/" in n.name for n in design.nets)
    forms += [
        (name, {"net": rename})
        for name, rename in NETS.items()
        # On a design with sheets, another prefix can change which nets share a sheet.
        if not (nested and rename is _on_sheet)
    ]
    for name, how in forms:
        expected = _summary(design, facts, **how)
        found = _summary(*renamed(design, facts, **how))
        assert found == expected, f"findings change when names look like {name}"
