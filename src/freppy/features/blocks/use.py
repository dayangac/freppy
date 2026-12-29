from __future__ import annotations

import re

from ...author.blocks import PlacedBlock
from ...author.plan import Plan
from ...author.schemas import BlockUse
from ...author.toolkit import Toolkit
from ...checks.names import is_ground, supply
from ...models import Machine
from .expand import Expanded, expand
from .library import BlockError, find_block, get_block, load_blocks, status_of
from .model import Block
from .parts import real_parts

HEAD = """Ready blocks. Each is a finished circuit whose parts, values and connections were checked \
against the makers' documents:

{list}

- When a block does a job this board needs and its ranges fit, use it: name it in `blocks` as B1, B2 \
and so on, and set its parameters to this board's numbers. Then do not list its parts in `parts`.
- Leave blocks empty when none fits. Never bend the description to fit a block: a part, connector or \
voltage that the description names comes first.
- Count the current of the whole board when you set load_a."""


class Shelf:
    """The blocks that a build may use, as `build(blocks=...)` takes them."""

    def __init__(self, blocks: dict[str, Block] | None = None, toolkit: Toolkit | None = None):
        """Without `blocks` these are the ones that passed every check, not the drafts."""
        if blocks is None:
            blocks = {n: b for n, b in load_blocks().items() if status_of(b) != "draft"}
        self.blocks = blocks
        self.toolkit = toolkit or Toolkit()

    def offered(self, machine: Machine) -> dict[str, Block]:
        """Blocks whose parts this machine can make."""
        found = {}
        for name, block in self.blocks.items():
            try:
                real_parts(expand(block, "B1", {}, set()), self.toolkit, machine)
            except BlockError:
                continue
            found[name] = block
        return found

    def prompt(self, machine: Machine) -> str:
        offered = self.blocks = self.offered(machine)
        return HEAD.format(list="\n".join(map(listed, offered.values()))) if offered else ""

    def check(self, uses: list[BlockUse]) -> list[str]:
        errors, seen = [], set()
        for use in uses:
            if use.ref in seen:
                errors.append(f"blocks: {use.ref} is used twice")
            seen.add(use.ref)
            try:
                self._expand(use, set())
            except BlockError as e:
                errors.append(f"blocks: {use.ref}: {e}")
        return errors

    def insert(
        self, plan: Plan, uses: list[BlockUse], toolkit: Toolkit, machine: Machine
    ) -> Plan:
        parts, blocks = list(plan.parts), list(plan.blocks)
        for use in uses:
            placed = self._expand(use, {p.ref for p in parts})
            parts += real_parts(placed, toolkit, machine)
            blocks.append(PlacedBlock(**{n: getattr(placed, n) for n in PlacedBlock.model_fields}))
        return plan.model_copy(update={"parts": parts, "blocks": blocks})

    def settle(self, plan: Plan) -> tuple[Plan, list[str]]:
        """The plan with the currents and voltages of its blocks, and what does not fit them."""
        return settle_nets(plan)

    def _expand(self, use: BlockUse, taken: set[str]) -> Expanded:
        block = find_block(self.blocks, use.block)
        return expand(block, use.ref, {p.name: p.value for p in use.params}, taken)


def chosen(names: list[str]) -> Shelf | None:
    """The blocks a person allowed for a build: none, `all` checked ones, or those named."""
    if not names:
        return None
    if names == ["all"]:
        return Shelf()
    found = [get_block(n) for n in names]
    if drafts := [b.id for b in found if status_of(b) == "draft"]:
        raise BlockError(f"{', '.join(drafts)}: a draft that did not pass its checks is not used")
    return Shelf({b.id: b for b in found})


def settle_nets(plan: Plan) -> tuple[Plan, list[str]]:
    owner, errors = plan.net_of(), []
    amps, volts = dict(plan.currents), dict(plan.volts)
    joined = [
        (block, name, port, net)
        for block in plan.blocks for name, port in block.ports.items()
        if (net := owner.get(port.pins[0]))
    ]  # fmt: skip
    for block in plan.blocks:
        for name, most in block.amps.items():
            net = owner.get(block.ports[name].pins[0]) if name in block.ports else name
            if net:
                amps[net] = max(amps.get(net, 0), most)
    for net in {net for *_, net in joined}:
        here = [(f"{b.ref}.{n}", b, p) for b, n, p, x in joined if x == net]
        gives = [x for x in here if x[2].kind == "supplies"]
        takes = [x for x in here if x[2].kind == "takes"]
        grounds = [x for x in here if x[2].kind == "ground"]
        if grounds and (gives or takes or not is_ground(net)):
            errors.append(f"net {net}: {grounds[0][0]} is ground, so its net must be GND")
            continue
        if len(gives) > 1:
            names = " and ".join(x[0] for x in gives)
            errors.append(f"net {net}: {names} both feed it; give each its own net")
            continue
        drawn = max(plan.currents.get(net, 0), sum(p.amps or 0 for _, _, p in takes))
        amps[net] = max(amps.get(net, 0), drawn)
        for name, block, port in gives:
            if port.amps and drawn > port.amps * 1.001:
                errors.append(
                    f"net {net} needs {drawn:g} A, but {name} is set for {port.amps:g} A. Send "
                    f"{block.ref} again in `blocks` with a higher load_a, or choose another supply"
                )
            peak = sum(p.peak or p.amps or 0 for _, _, p in takes)
            if port.peak and peak > port.peak * 1.001:
                errors.append(
                    f"net {net} needs {peak:g} A for a moment, but {name} can give {port.peak:g} A"
                )
            stated = supply(net)[1]
            if stated and not port.low * 0.98 <= stated <= port.high * 1.02:
                errors.append(f"net {net}: {name} gives {port.low:g} to {port.high:g} V")
            volts.setdefault(net, port.high)
        low, high = _range(net, gives, plan)
        for name, block, port in takes:
            if low is None or port.low is None:
                continue
            if low < port.low * 0.999 or high > port.high * 1.001:
                errors.append(
                    f"net {net} is at {_ends(low, high)}, but {name} takes {port.low:g} to "
                    f"{port.high:g} V"
                )
            told = block.params.get("vin_v")
            known = supply(net)[1] or plan.volts.get(net)
            if told and known and known > told * 1.01:
                errors.append(
                    f"net {net} is at up to {known:g} V, but {block.ref} was set for vin_v {told:g}. "
                    f"Send {block.ref} again in `blocks` with vin_v {known:g}"
                )
    return plan.model_copy(update={"currents": amps, "volts": volts}), errors


def _range(net: str, gives: list, plan: Plan) -> tuple[float | None, float | None]:
    if gives:
        return gives[0][2].low, gives[0][2].high
    known = supply(net)[1] or plan.volts.get(net)
    return known, known


def _ends(low: float, high: float) -> str:
    return f"{low:g} V" if low == high else f"{low:g} to {high:g} V"


def listed(block: Block) -> str:
    """One block as the model sees it: what it does, its ports and what can be set."""
    params = "; ".join(
        f"{n} = {p.about}, {p.low:g} to {p.high:g} {p.unit}, normally {p.default:g}"
        for n, p in block.params.items()
    )
    must = [_port(n, p) for n, p in block.ports.items() if not p.optional]
    may = _short([n for n, p in block.ports.items() if p.optional])
    lines = [f"* {block.id}: {block.about}", f"  ports to join: {', '.join(must)}"]
    if may:
        lines.append(f"  ports that may stay open: {', '.join(may)}")
    if params:
        lines.append(f"  parameters: {params}")
    return "\n".join([*lines, *(f"  {n}" for n in block.needs)])


def _port(name: str, port) -> str:
    if port.kind == "ground" or port.low is None:
        return name
    word = "gives" if port.kind == "supplies" else "takes"
    more = f" {port.amps:g} A" if port.kind == "takes" and isinstance(port.amps, float) else ""
    return f"{name} ({word} {port.low:g} to {port.high:g} V{more})"


def _short(names: list[str]) -> list[str]:
    """`GPIO0, GPIO1, GPIO2` as `GPIO0 to GPIO2`."""
    runs: list[list[str]] = []
    for name in names:
        head, digits = re.fullmatch(r"(.*?)(\d*)", name).groups()
        last = runs[-1][-1] if runs else ""
        if digits and int(digits) and last == f"{head}{int(digits) - 1}":
            runs[-1].append(name)
        else:
            runs.append([name])
    return [r[0] if len(r) == 1 else f"{r[0]} to {r[-1]}" for r in runs]
