from __future__ import annotations

from ...models import Machine
from .model import Cause, Offer, Report

PRICE = {"again": 0, "move": 1, "swap": 2, "arrange": 3, "larger": 6, "thinner": 9, "layer": 20}
LINK = 4.0
HELD = 4.0


def going(dx: float, dy: float) -> str:
    ways = []
    if abs(dx) > 0.02:
        ways.append(f"{abs(dx):.3g} mm {'right' if dx > 0 else 'left'}")
    if abs(dy) > 0.02:
        ways.append(f"{abs(dy):.3g} mm {'down' if dy > 0 else 'up'}")
    return " and ".join(ways)


def step(ref: str, change: tuple[float, float, float]) -> str:
    dx, dy, turn = change
    if turn and not going(dx, dy):
        return f"Turn {ref} by {min(turn, 360 - turn):g}°"
    if turn:
        return f"Move {ref} {going(dx, dy)} and turn it by {min(turn, 360 - turn):g}°"
    return f"Move {ref} {going(dx, dy)}"


def links_text(count: int) -> str:
    return "1 wire link to solder" if count == 1 else f"{count} wire links to solder"


def layers_text(more: Machine) -> str:
    return {2: "a second copper layer"}.get(more.max_layers, f"{more.max_layers} copper layers")


def cause_lines(cause: Cause) -> list[str]:
    where = f" (at {cause.x:.1f}, {cause.y:.1f})" if cause.x is not None else ""
    return [f"{cause.title}{where}", *([f"  {cause.detail}"] if cause.detail else [])]


def offer_line(offer: Offer) -> str:
    cost = "; ".join(offer.costs) or "costs nothing"
    lost = f". Gives up: {'; '.join(offer.gives_up)}" if offer.gives_up else ""
    return f"{offer.title} ({cost}){lost}"


def report_lines(report: Report) -> list[str]:
    lines = [line for cause in report.causes for line in cause_lines(cause)]
    if not report.causes:
        lines.append("Nothing stands in the way of this board: no connection is open")
    for n, offer in enumerate(report.offers, 1):
        lines.append(f"{n}. works: {offer_line(offer)}")
    if report.done and not report.offers and report.tried:
        lines.append(f"None of {sum(report.tried.values())} changes that were tried gave a board that passes")
    return lines + [f"note: {n}" for n in report.notes]
