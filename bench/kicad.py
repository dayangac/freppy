from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from freppy.ingest import IngestError, run_kicad_cli


class KicadError(RuntimeError):
    pass


def run(args: list[str], out: Path, timeout: float = 600) -> Path:
    """`args` is a kicad-cli command followed by its source file."""
    try:
        return run_kicad_cli(args[:-1], Path(args[-1]), out, timeout)
    except IngestError as exc:
        raise KicadError(str(exc)[-300:]) from exc


@dataclass
class Netlist:
    parts: dict[str, tuple[str, str]]
    pins: dict[tuple[str, str], str]
    names: dict[tuple[str, str], str]

    def net(self, name: str) -> set[tuple[str, str]]:
        return {k for k, v in self.pins.items() if v == name}

    def groups(self) -> dict[tuple[str, str], frozenset[tuple[str, str]]]:
        nets: dict[str, set[tuple[str, str]]] = {}
        for key, name in self.pins.items():
            nets.setdefault(name, set()).add(key)
        return {k: frozenset(nets[v]) for k, v in self.pins.items()}


def read_netlist(xml: Path) -> Netlist:
    tree = ET.parse(xml)
    parts = {
        c.get("ref", ""): (c.findtext("value") or "", c.findtext("footprint") or "")
        for c in tree.iter("comp")
    }
    pins, names = {}, {}
    for net in tree.iter("net"):
        for node in net.iter("node"):
            key = (node.get("ref", ""), node.get("pin", ""))
            pins[key] = net.get("name", "")
            names[key] = node.get("pinfunction") or ""
    return Netlist(parts, pins, names)


def netlist(schematic: Path, workdir: Path) -> Netlist:
    out = workdir / "netlist.xml"
    out.unlink(missing_ok=True)
    return read_netlist(
        run(["sch", "export", "netlist", "--format", "kicadxml", str(schematic)], out)
    )


@dataclass
class NetDiff:
    added: set[str]
    removed: set[str]
    changed: dict[str, tuple[tuple[str, str], tuple[str, str]]]
    moved: set[tuple[str, str]]


def diff(a: Netlist, b: Netlist) -> NetDiff:
    """Compare by connectivity, not by net name, because generated names shift between exports."""
    ga, gb = a.groups(), b.groups()
    both = set(a.parts) & set(b.parts)
    same = set(ga) & set(gb)

    def trim(group: frozenset[tuple[str, str]]) -> set[tuple[str, str]]:
        return {n for n in group if n in same}

    moved = {k for k in same if trim(ga[k]) != trim(gb[k])}
    # A pin that keeps most of its neighbours did not move; its neighbour did.
    moved = {
        k
        for k in moved
        if a.pins[k] != b.pins[k]
        or len(trim(ga[k]) & trim(gb[k])) * 2 < max(len(trim(ga[k])), len(trim(gb[k])))
    }
    return NetDiff(
        added=set(b.parts) - set(a.parts),
        removed=set(a.parts) - set(b.parts),
        changed={r: (a.parts[r], b.parts[r]) for r in both if a.parts[r] != b.parts[r]},
        moved=moved,
    )
