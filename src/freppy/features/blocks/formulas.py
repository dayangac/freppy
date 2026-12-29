from __future__ import annotations

import math
from collections.abc import Callable
from typing import NamedTuple


class Formula(NamedTuple):
    args: tuple[str, ...]
    run: Callable[..., float]
    text: str


def _ripple(vin, vout, henry, hertz):
    return vout * (vin - vout) / (vin * henry * hertz)


FORMULAS: dict[str, Formula] = {
    "divider_top": Formula(
        ("vout", "vref", "bottom"), lambda vout, vref, bottom: bottom * (vout / vref - 1),
        "bottom * (vout / vref - 1)",
    ),
    "divider_vout": Formula(
        ("vref", "top", "bottom"), lambda vref, top, bottom: vref * (1 + top / bottom),
        "vref * (1 + top / bottom)",
    ),
    "set_resistor": Formula(
        ("constant", "amps"), lambda constant, amps: constant / amps, "constant / amps"
    ),
    "led_resistor": Formula(
        ("supply", "drop", "amps"), lambda supply, drop, amps: (supply - drop) / amps,
        "(supply - drop) / amps",
    ),
    "ohm_amps": Formula(("volts", "ohms"), lambda volts, ohms: volts / ohms, "volts / ohms"),
    "ohm_watts": Formula(
        ("volts", "ohms"), lambda volts, ohms: volts**2 / ohms, "volts^2 / ohms"
    ),
    "loss_watts": Formula(
        ("amps", "ohms"), lambda amps, ohms: amps**2 * ohms, "amps^2 * ohms"
    ),
    "linear_junction": Formula(
        ("vin", "vout", "amps", "per_watt", "around"),
        lambda vin, vout, amps, per_watt, around: around + max(0, vin - vout) * amps * per_watt,
        "around + (vin - vout) * amps * per_watt",
    ),
    "lowest_input": Formula(("vout", "dropout"), lambda vout, dropout: vout + dropout, "vout + dropout"),
    "buck_input_amps": Formula(
        ("vin", "vout", "amps", "efficiency"),
        lambda vin, vout, amps, efficiency: vout * amps / (vin * efficiency),
        "vout * amps / (vin * efficiency)",
    ),
    "buck_ripple": Formula(
        ("vin", "vout", "henry", "hertz"), _ripple, "vout * (vin - vout) / (vin * henry * hertz)"
    ),
    "peak_amps": Formula(("amps", "ripple"), lambda amps, ripple: amps + ripple / 2, "amps + ripple / 2"),
    "crystal_load": Formula(
        ("each", "stray"), lambda each, stray: each / 2 + stray, "each / 2 + stray"
    ),
    "product": Formula(("a", "b"), lambda a, b: a * b, "a * b"),
    "sum": Formula(("a", "b"), lambda a, b: a + b, "a + b"),
}  # fmt: skip

E24 = (10, 11, 12, 13, 15, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 43, 47, 51, 56, 62, 68, 75, 82, 91)
E12 = (10, 12, 15, 18, 22, 27, 33, 39, 47, 56, 68, 82)
E96 = tuple(round(100 * 10 ** (n / 96)) for n in range(96))


def nearest(value: float, series: str) -> float:
    """The closest standard value by ratio."""
    steps = {"E12": E12, "E24": E24, "E96": E96}[series]
    if not value > 0 or not math.isfinite(value):
        raise ValueError(f"{value} has no standard value")
    width = 100 if series == "E96" else 10
    decade = 10 ** math.floor(math.log10(value)) / width
    options = [s * decade for s in steps] + [steps[0] * decade * 10]
    return float(f"{min(options, key=lambda o: abs(math.log(o / value))):.6g}")


def is_standard(value: float, *series: str) -> bool:
    return any(abs(nearest(value, s) / value - 1) < 1e-4 for s in series)
