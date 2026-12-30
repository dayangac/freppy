from __future__ import annotations

from ...models import Location
from .. import spacing
from ..circuit import Circuit
from ..registry import Hit, rule


def _listed(items: list[str], most: int = 8) -> str:
    more = f" and {len(items) - most} more" if len(items) > most else ""
    return ", ".join(items[:most]) + more


@rule("voltage-spacing", "Copper closer than the voltage between two nets asks for", "warning", {"board"})
def voltage_spacing(c: Circuit):
    known = spacing.levels(c)
    for t in spacing.tight_places(c.design, known)[0]:
        a, b = t.nets
        peak = " peak" if known[a].ac or known[b].ac else ""
        own = t.shapes[0].ref and t.shapes[0].ref == t.shapes[1].ref
        places = f" {t.count} places like this; the worst is shown." if t.count > 1 else ""
        yield Hit(
            title=f"{a} and {b} are {t.gap:.2f} mm apart, {t.wanted:g} mm wanted for {t.volts:.0f} V",
            detail=f"{t.shapes[0].label} and {t.shapes[1].label} on {', '.join(t.layers)}, with "
            f"{t.volts:.0f} V{peak} between them. The IPC-2221 table, as commonly printed, asks for {t.wanted:g} mm on "
            f"{spacing.COLUMN[t.column]}. Solder mask is not counted as a coating. The table is about "
            "function, not about the safety of people."
            + (f" The footprint of {t.shapes[0].ref} sets this distance." if own else "") + places,
            locations=t.places(),
            evidence=[c.cite_net(a), c.cite_net(b)],
            confidence=0.9,
        )  # fmt: skip


@rule("mains-not-checked", "Mains voltage, which freppy cannot check", "warning")
def mains_not_checked(c: Circuit):
    nets = sorted(spacing.mains_nets(spacing.levels(c)))
    if nets:
        yield Hit(
            title="freppy cannot check this: mains voltage is on this board",
            detail=f"{_listed(nets)} look like mains. The distances through air and along the board, "
            "and the insulation between mains and low voltage, follow from the safety standard of the "
            "product. freppy does not know it, so wide gaps prove nothing here. Have an expert check it.",
            locations=[Location(net=n) for n in nets],
            evidence=[c.cite_net(n) for n in nets[:4]],
            confidence=0.9,
        )


@rule("voltage-not-known", "Gaps beside a high voltage that were not checked", "info", {"board"})
def voltage_not_known(c: Circuit):
    known = spacing.levels(c)
    _, unknown, unfilled = spacing.tight_places(c.design, known)
    text = []
    if unknown:
        text.append(f"The voltage of {_listed(unknown)} is not known.")
    if unfilled:
        text.append(f"The copper area on {_listed(unfilled)} is not filled.")
    if text:
        nets = {n.name for n in c.design.nets} | set(c.net_names)
        yield Hit(
            title=f"Not checked, {text[0][0].lower()}{text[0][1:-1]}",
            detail=" ".join(text) + " The gap to a high voltage beside it was not judged.",
            locations=[Location(net=n) for n in [*unknown, *unfilled] if n in nets],
            evidence=[],
            confidence=0.9,
            is_gap=True,
        )
