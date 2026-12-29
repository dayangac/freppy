from __future__ import annotations

import re

from .model import Hazard
from .wiring import Wiring

# Above 60 V DC a voltage no longer counts as safe to touch (ES1 in IEC 62368-1).
SAFE_VOLTS = 60.0
_MAINS_PART = re.compile(
    r"\bIRM-?\d|HLK-|mains|\b(?:230|240|120|115|110)\s?V(?:AC)?\b|AC[/-]DC|TRIAC|Schuko|IEC_?60320|C14",
    re.IGNORECASE,
)
_COIN = re.compile(
    r"\b[CBL]R(?:1220|1225|1616|1620|1632|2016|2025|2032|2430|2450|2477)\b", re.IGNORECASE
)
_CELL = re.compile(
    r"li-?po|li-?ion|lithium|18650|21700|14500|26650|LiFePO|\b[1-6]S\b(?=.*batt)", re.IGNORECASE
)
_CHARGER = re.compile(
    r"MCP7383|MCP73871|TP40[5-9]\d|BQ2\d{3}|LTC40\d\d|LTC41\d\d|MAX1555|STC4054|IP5306|ETA\d{4}",
    re.IGNORECASE,
)
_DRIVER = re.compile(
    r"^Driver_Motor|\bDRV8\d|\bL29[38]|A4988|TMC\d{4}|TB6612|VNH\d|BTS79", re.IGNORECASE
)
_WATTS = re.compile(r"\b(\d+(?:\.\d+)?)\s?W\b|\b(\d+)R\d*[_ ](\d+)W", re.IGNORECASE)


def _said(part) -> str:
    return f"{part.value} {part.mpn or ''} {part.lib_id or ''} {part.footprint or ''}"


def dangerous(w: Wiring) -> set[str]:
    """Nets that are on mains, or above the voltage that is safe to touch."""
    found = {n for n in w.c.net_names if w.ac(n)}
    found |= {r.net for r in w.rails if r.volts is not None and abs(r.volts) > SAFE_VOLTS}
    # What is joined to mains without a transformer is mains too.
    for part in w.c.parts:
        nets = {n for p in part.pins if (n := w.c.net(part, p))}
        if w.c.kind(part) in {"D", "F", "FB", "L"} and nets & {n for n in found if w.ac(n)}:
            found |= {n for n in nets if not (w.low(n) and n in _safe_grounds(w))}
    return found


def _safe_grounds(w: Wiring) -> set[str]:
    return {
        r.ground for r in w.rails if r.ground and r.volts is not None and abs(r.volts) <= SAFE_VOLTS
    }


def hazards(w: Wiring) -> list[Hazard]:
    found = []
    nets = sorted(n for n in w.c.net_names if w.ac(n))
    parts = sorted(p.ref for p in w.c.parts if _MAINS_PART.search(_said(p)))
    touching = sorted({p.ref for n in nets for p, _ in w.c.on(n)})
    if nets or parts:
        found.append(
            Hazard(
                kind="mains",
                title="Mains voltage",
                text="This board looks made for mains. Touching it while it is plugged in can kill. If you "
                "have not worked on mains before, stop here and ask someone who has. Never touch the "
                "board, never clip a probe on, and never connect a grounded scope while it is plugged in.",
                refs=sorted({*touching, *parts}), nets=nets,
            )
        )  # fmt: skip
    high = [r for r in w.rails if r.volts is not None and abs(r.volts) > SAFE_VOLTS]
    if high:
        said = ", ".join(f"{r.net} ({r.volts:g} V)" for r in high)
        found.append(
            Hazard(
                kind="voltage",
                title="Dangerous voltage",
                text=f"{said}: above {SAFE_VOLTS:g} V, where a shock can injure or kill. Capacitors keep "
                "this voltage after the plug is out. Measure that it has gone before you touch anything.",
                refs=sorted({p.ref for r in high for p, _ in w.c.on(r.net)})[:20],
                nets=[r.net for r in high],
            )
        )  # fmt: skip
    if high or nets:
        lows = sorted(n for n in w.c.net_names if w.low(n))
        if len(lows) > 1:
            found.append(
                Hazard(
                    kind="grounds",
                    title="Separate grounds",
                    text=f"{' and '.join(lows)} are different nets here. Do not join them with a probe, a "
                    "scope or a USB cable: one of them can be at mains voltage.",
                    nets=lows,
                )
            )  # fmt: skip
    coins = [p for p in w.c.parts if _COIN.search(_said(p))]
    cells = [p for p in w.c.parts if p not in coins and _CELL.search(_said(p))]
    chargers = [p for p in w.c.parts if _CHARGER.search(_said(p))]
    if cells or chargers:
        found.append(
            Hazard(
                kind="lithium",
                title="Lithium battery",
                text="A lithium cell burns when it is shorted, connected the wrong way round or charged "
                "wrongly. Leave the cell off and do the first tests from a supply with a current limit. "
                "Check plus and minus of the cell's plug against the board, because plugs are not wired alike.",
                refs=sorted(p.ref for p in {x.ref: x for x in [*cells, *chargers]}.values()),
            )
        )  # fmt: skip
    if coins:
        found.append(
            Hazard(
                kind="lithium",
                title="Coin cell",
                text=f"{', '.join(p.ref for p in coins)}: a lithium coin cell must not be charged or "
                "shorted. Leave it out until the supplies are right. Keep it away from children.",
                refs=[p.ref for p in coins],
            )
        )  # fmt: skip
    packs = [r for r in w.rails if r.volts in {3.7, 7.4, 11.1, 14.8, 22.2}]
    if packs and not cells and not chargers:
        r = packs[0]
        found.append(
            Hazard(
                kind="lithium",
                title="Maybe a lithium battery",
                text=f"{r.net} is {r.volts:g} V, the usual voltage of {round(r.volts / 3.7)} lithium "
                f"cell{'s in series' if r.volts > 4 else ''}. The circuit does not say what is connected. If "
                "it is a battery, do the first tests from a supply with a current limit instead.",
                nets=[r.net],
            )
        )  # fmt: skip
    found += _hot(w)
    return found


def _hot(w: Wiring) -> list[Hazard]:
    lines, refs = [], []
    for feed in w.feeds:
        high, low = w.level(feed.source), w.level(feed.net)
        if not feed.dissipates or high is None or low is None or high - low <= 0.5:
            continue
        drop = high - low
        lib = w.c.design.part(feed.ref).lib_id or ""
        if lib.startswith("Regulator_Switching"):
            continue
        sure = "" if lib.startswith("Regulator_Linear") else ", if it is a linear regulator"
        lines.append(
            f"{feed.ref} turns {high:g} V into {low:g} V and makes {drop * 100:.0f} mW of heat for "
            f"each 100 mA{sure}."
        )
        refs.append(feed.ref)
    for part in w.c.parts:
        if (
            part.ref not in refs
            and _DRIVER.search(f"{part.value} {part.mpn or ''}")
            or (part.lib_id or "").startswith("Driver_Motor")
        ):
            lines.append(f"{part.ref} ({part.value}) drives a load and gets hot with it.")
            refs.append(part.ref)
        elif (
            w.c.kind(part) == "R" and (m := _WATTS.search(part.value)) and float(m[1] or m[3]) >= 1
        ):
            lines.append(f"{part.ref} ({part.value}) is a power resistor.")
            refs.append(part.ref)
    if not lines:
        return []
    return [
        Hazard(
            kind="hot",
            title="Parts that can get hot",
            text=" ".join(lines) + " Do not test with a finger.",
            refs=refs,
        )
    ]
