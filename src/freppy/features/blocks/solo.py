from __future__ import annotations

from ...author.plan import Plan
from ...author.saved import SavedPlan
from ...author.schemas import Idea
from ...author.toolkit import Toolkit
from ...models import Machine, Outline
from .expand import Expanded, expand
from .model import Block, Case
from .parts import real_parts

ROW = 8


def _header(ref: str, pins: int, toolkit: Toolkit):
    """A plain pin row that stands in for the rest of the board."""
    placed = Expanded(
        ref="B99", block="header", title="", refs={}, ports={}, nets={},
        unused=[(ref, str(n + 1)) for n in range(pins)],
        parts=[{
            "ref": ref, "value": f"Conn_01x{pins:02}", "role": "connections",
            "symbol": f"Connector_Generic:Conn_01x{pins:02}",
            "footprint": f"Connector_PinHeader_2.54mm:PinHeader_1x{pins:02}_P2.54mm_Vertical",
        }],
    )  # fmt: skip
    return real_parts(placed, toolkit)[0]


def wired(placed: Expanded, ports: set[str]) -> tuple[dict[str, list], list]:
    """The nets of a block that stands alone, named after its ports, and its open pins."""
    nets = {n: list(p) for n, p in placed.nets.items()}
    unused = list(placed.unused)
    for name, port in placed.ports.items():
        if port.optional and name not in ports:
            if port.otherwise:
                target = port.otherwise if port.otherwise in placed.ports else f"{placed.ref}_{port.otherwise}"
                nets.setdefault(target, []).extend(port.pins)
            else:
                unused += port.pins
        else:
            nets.setdefault(name, []).extend(port.pins)
    return nets, unused


BOARD_NAMES = {"VBUS": "+5V", "V3V3": "+3V3"}


def solo_plan(block: Block, case: Case, machine: Machine, toolkit: Toolkit) -> SavedPlan:
    """A small board with this block and pin rows on its ports, as `relayout` takes it."""
    placed = expand(block, "B1", case.params, set())
    parts = real_parts(placed, toolkit, machine)
    nets, unused = wired(placed, set(case.ports))
    open_ports = [n for n in placed.ports if n in nets]
    power = [n for n in open_ports if placed.ports[n].kind != "signal"]
    order = [*power, *(n for n in open_ports if n not in power)]
    if len(order) % ROW == 1:
        order.append("GND")
    start = 1 + sum(p.ref[0] == "J" for p in parts)
    for k in range(0, len(order), ROW):
        row = order[k : k + ROW]
        ref = f"J{start + k // ROW}"
        parts.append(_header(ref, len(row), toolkit))
        for n, name in enumerate(row, 1):
            nets[name].append((ref, str(n)))
    names = {n: _board_name(n, placed) for n in nets}
    plan = Plan(
        title=f"{block.id} alone",
        parts=parts,
        nets={names[n]: pins for n, pins in nets.items()},
        no_connect=unused,
        facts=placed.facts,
        currents={names[n]: a for n, a in placed.amps.items() if a},
        volts={
            names[n]: p.high for n, p in placed.ports.items()
            if n in nets and p.high and p.kind in ("supplies", "takes")
        },
    )  # fmt: skip
    if "vin_v" in placed.params:
        plan.volts["VIN"] = placed.params["vin_v"]
    edge = "bottom" if any(r.kind == "edge" for r in placed.rules) else "left"
    rows = [p.ref for p in parts if p.value.startswith("Conn_01x")]
    rules = [
        *(r.model_copy(update={"must": True}) for r in placed.rules),
        *({"kind": "edge", "items": [r], "edge": edge, "distance": 1} for r in rows),
        *(
            {"kind": "edge", "items": [p.ref], "edge": "right", "distance": 0}
            for p in parts if p.mouth and p.mouth.side and not _held(p.ref, placed)
        ),
    ]  # fmt: skip
    idea = Idea(name="alone", rationale="The block and its ports.", rules=rules)
    return SavedPlan(plan=plan, ideas=[idea], findings=[], outline=Outline(), layers=2)


def _held(ref: str, placed: Expanded) -> bool:
    return any(r.kind in ("edge", "corner") and ref in r.items for r in placed.rules)


def _board_name(net: str, placed: Expanded) -> str:
    if net == "VOUT":
        return "+5V" if (placed.ports[net].low or 0) > 4 else "+3V3"
    return BOARD_NAMES.get(net, net)

