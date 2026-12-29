from __future__ import annotations

from pathlib import Path

import pytest

from freppy.models import Design, Net, Node, Part, Pin

FIXTURES = Path(__file__).parent / "fixtures"


def night() -> Design:
    """A light sensor with a comparator: 13 parts, one of them with three units."""
    return Design.model_validate_json((FIXTURES / "night.json").read_text())


def design(*parts: Part, name: str = "test") -> Design:
    nets: dict[str, list[Node]] = {}
    for part in parts:
        for pin in part.pins:
            if pin.net:
                nets.setdefault(pin.net, []).append(Node(ref=part.ref, pin=pin.number))
    return Design(name=name, format="kicad", source="", parts=list(parts),
                  nets=[Net(name=k, nodes=v) for k, v in nets.items()])  # fmt: skip


def two(ref: str, value: str, a: str | None, b: str | None, **more) -> Part:
    return Part(ref=ref, value=value, **more, pins=[
        Pin(number="1", etype="passive", net=a), Pin(number="2", etype="passive", net=b)])  # fmt: skip


def plug(ref: str, *nets: str | None) -> Part:
    return Part(ref=ref, value="Header", pins=[
        Pin(number=str(i), name=f"Pin_{i}", etype="passive", net=n)
        for i, n in enumerate(nets, 1)])  # fmt: skip


def chip(ref: str, *pins: tuple[str, str, str | None], value: str = "XY123") -> Part:
    """A part that no library knows."""
    return Part(ref=ref, value=value, pins=[
        Pin(number=str(i), name=name, etype=etype, net=net)
        for i, (name, etype, net) in enumerate(pins, 1)])  # fmt: skip


@pytest.fixture(scope="session")
def night_project():
    from freppy.features.schematic.project import make_project

    return make_project(night(), FIXTURES / "night.kicad_pcb", name="night")
