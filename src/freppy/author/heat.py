from __future__ import annotations

import re

from ..checks.names import is_ground, supply
from ..models import Finding, Model, Severity
from .errors import finding
from .plan import Plan, PlanPart

AMBIENT = 40.0
JUNCTION = 125.0
DATASHEET = "its datasheet"
# Typical junction to ambient figures on small copper, used when the datasheet facts have none.
TYPICAL = {
    r"SOT-?23-[568]": 200, r"SOT-?23|SC-59|TSOT": 250, r"SC-?70|SOT-?323|SOT-?353|SOT-?363": 300,
    r"SOT-?89": 150, r"SOT-?223": 110, r"TO-?252|DPAK": 80, r"TO-?263|D2PAK": 60,
    r"TO-?220": 65, r"TO-?92": 180, r"SOIC-8|SO-8": 130,
}  # fmt: skip
_AMBIENT = re.compile(r"junction.{0,12}ambient|(?:R\s*)?(?:θ|Θ|theta|th).{0,3}j\W?a", re.IGNORECASE)
_JUNCTION = re.compile(r"junction\s+temp|\bT\W?J\b", re.IGNORECASE)
_OUT = re.compile(r"V?_?O(?:UT)?\d?|VOUT\d?|OUTPUT|\+VO|VO", re.IGNORECASE)


class Heat(Model):
    """What a linear regulator turns into heat, and how hot that makes it."""

    ref: str
    volts_in: float | None
    volts_out: float
    amps: float | None = None
    watts: float | None = None
    per_watt: float | None = None
    junction: float | None = None
    limit: float = JUNCTION
    basis: str = ""


def _volts(plan: Plan, net: str) -> float | None:
    """A voltage in the net's name counts before the one the netlist reply stated."""
    return supply(net)[1] or plan.volts.get(net)


def _rails(plan: Plan, part: PlanPart) -> tuple[float | None, float, str] | None:
    """Input volts if known, output volts and output net, if the part drops one rail to another."""
    owner = plan.net_of()
    nets = {n: owner[part.ref, n] for n in part.numbers if (part.ref, n) in owner}
    # A part that also drives an inductor is a switching converter.
    coils = {
        net for p in plan.parts if re.fullmatch(r"L\d+", p.ref)
        for n in p.numbers if (net := owner.get((p.ref, n)))
    }  # fmt: skip
    if coils & set(nets.values()):
        return None
    outs = {
        net for n, net in nets.items()
        if not is_ground(net)
        and (part.pin_types.get(n) == "power_out" or _OUT.fullmatch(part.pin_name(n)))
    }  # fmt: skip
    feeds = {
        net for n, net in nets.items()
        if net not in outs and not is_ground(net) and part.pin_types.get(n) == "power_in"
    }  # fmt: skip
    high = [v for net in feeds if (v := _volts(plan, net))]
    low = [(v, net) for net in sorted(outs) if (v := _volts(plan, net))]
    if not feeds or not low or (high and max(high) <= low[0][0]):
        return None
    return max(high, default=None), low[0][0], low[0][1]


def _resistance(plan: Plan, part: PlanPart) -> tuple[float | None, str]:
    facts = plan.facts.get(part.ref)
    found = [
        v for x in (facts.limits if facts else ())
        if "/W" in x.unit.upper() and _AMBIENT.search(x.parameter)
        for v in (x.max, x.typ, x.min) if v
    ]  # fmt: skip
    if found:
        return max(found), DATASHEET
    for pattern, value in TYPICAL.items():
        if re.search(pattern, part.shape.name, re.IGNORECASE):
            return float(value), f"a typical {part.shape.name.split('_')[0]}, not its datasheet"
    return None, ""


def heat(plan: Plan) -> list[Heat]:
    out = []
    for part in plan.parts:
        rails = _rails(plan, part) if part.ref[0] == "U" else None
        if rails is None:
            continue
        high, low, net = rails
        one = Heat(ref=part.ref, volts_in=high, volts_out=low, amps=plan.currents.get(net))
        facts = plan.facts.get(part.ref)
        tops = [
            x.max for x in (facts.limits if facts else ())
            if x.max and x.max >= 85 and _JUNCTION.search(x.parameter)
        ]  # fmt: skip
        one.limit = min([JUNCTION, *tops])
        one.per_watt, one.basis = _resistance(plan, part)
        if one.amps is not None and high is not None:
            one.watts = round((high - low) * one.amps, 3)
            if one.per_watt:
                one.junction = round(AMBIENT + one.watts * one.per_watt, 1)
        out.append(one)
    return out


def missing_loads(plan: Plan) -> list[str]:
    """Numbers that the netlist reply must still give before the heat can be worked out."""
    owner = plan.net_of()
    errors = []
    for h in heat(plan):
        part = plan.part(h.ref)
        nets = {owner.get((h.ref, n)) for n in part.numbers}
        if h.amps is None:
            outs = [n for n in sorted(nets - {None}) if _volts(plan, n) == h.volts_out]
            errors.append(
                f"currents: give the load current of {' or '.join(outs)}, which {h.ref} supplies"
            )
        if h.volts_in is None:
            errors.append(f"currents: give the volts of the net that feeds {h.ref}")
    return errors


def heat_findings(plan: Plan) -> list[Finding]:
    found = []
    for h in heat(plan):
        given = "its input" if h.volts_in is None else f"{h.volts_in:g} V"
        drop = f"{h.ref} drops {given} to {h.volts_out:g} V"
        if h.junction is None:
            lacks = "its package's thermal resistance"
            if h.watts is None:
                lacks = "its load current" if h.amps is None else "its input voltage"
            found.append(
                finding(
                    "author.heat-unknown", f"The heat in {h.ref} was not worked out",
                    f"{drop}, but {lacks} is not known.", Severity.warning, h.ref, is_gap=True,
                    locations=[{"ref": h.ref}],
                )
            )  # fmt: skip
        elif h.junction > h.limit:
            found.append(
                finding(
                    "author.heat",
                    f"{h.ref} gets too hot: {h.watts:.2f} W in this package",
                    f"{drop} at {h.amps:g} A, which is {h.watts:.2f} W. At {h.per_watt:g} °C/W "
                    f"(from {h.basis}) and {AMBIENT:g} °C around it, its junction reaches "
                    f"{h.junction:.0f} °C; the limit is {h.limit:g} °C. Use a package that sheds "
                    "more heat, a lower input voltage, less load or a switching regulator.",
                    Severity.warning, h.ref, locations=[{"ref": h.ref}],
                )
            )  # fmt: skip
        elif h.basis != DATASHEET:
            found.append(
                finding(
                    "author.heat-typical", f"The heat in {h.ref} was judged with a typical figure",
                    f"{drop} at {h.amps:g} A. With {h.per_watt:g} °C/W, {h.basis}, its junction "
                    f"reaches {h.junction:.0f} °C; the limit is {h.limit:g} °C.",
                    Severity.info, h.ref, is_gap=True, locations=[{"ref": h.ref}],
                )
            )  # fmt: skip
    return found
