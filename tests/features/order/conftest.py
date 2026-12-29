from __future__ import annotations

from itertools import pairwise

import pytest

from freppy.engine import Engine
from freppy.features.order.board import of_file
from freppy.features.order.service import Desk
from freppy.models import Board, Design, Net, Node, Pad, Part, Pin, Placement, Track, Via, Zone


def pad(ref, number, net, x, y, w=0.8, h=0.9, **more):
    return Pad(ref=ref, number=number, net=net, x=x, y=y, width=w, height=h,
               layers=more.pop("layers", ["F.Cu", "F.Mask", "F.Paste"]), **more)  # fmt: skip


def hole(ref, number, net, x, y, drill=1.0, **more):
    layers = more.pop("layers", ["*.Cu", "*.Mask"])
    return pad(ref, number, net, x, y, 1.7, 1.7, shape="circle", drill=drill,
               layers=layers, **more)  # fmt: skip


def path(net, *points):
    return [Track(net=net, x1=a[0], y1=a[1], x2=b[0], y2=b[1], width=0.3, layer="F.Cu")
            for a, b in pairwise(points)]  # fmt: skip


def small_board(layers: int = 2) -> Design:
    """Two resistors, a three-pin part and a header, not symmetric in any direction."""
    copper = ["F.Cu", *(["In1.Cu", "In2.Cu"] if layers == 4 else []), "B.Cu"]
    pads = [
        pad("R1", "1", "VIN", 4, 5), pad("R1", "2", "OUT", 5.6, 5),
        pad("R2", "1", "OUT", 9, 5, corner=0.2), pad("R2", "2", "GND", 10.6, 5, corner=0.2),
        pad("Q1", "1", "OUT", 14, 4, rotation=30), pad("Q1", "2", "GND", 14, 6),
        pad("Q1", "3", "VIN", 16, 5, 1.4, 0.7, shape="oval"),
        hole("J1", "1", "VIN", 4, 10), hole("J1", "2", "GND", 6.54, 10),
    ]  # fmt: skip
    nodes: dict[str, list[Node]] = {}
    for p in pads:
        nodes.setdefault(p.net, []).append(Node(ref=p.ref, pin=p.number))

    def part(ref, value, x, y, **more):
        pins = [Pin(number=p.number, net=p.net) for p in pads if p.ref == ref]
        return Part(ref=ref, value=value, pins=pins, placement=Placement(x=x, y=y), **more)

    back = "B.Cu" if layers > 1 else "F.Cu"
    tracks = [
        Track(net="VIN", x1=4, y1=5, x2=4, y2=10, width=0.4, layer="F.Cu"),
        Track(net="OUT", x1=5.6, y1=5, x2=9, y2=5, width=0.3, layer="F.Cu"),
        Track(net="GND", x1=10.6, y1=5, x2=10.6, y2=8, width=0.3, layer="F.Cu"),
        *path("VIN", (4, 5), (4, 2), (16, 2), (16, 5)),
        *path("OUT", (9, 5), (9, 3), (14, 3), (14, 4)),
        *path("GND", (14, 6), (14, 8), (10.6, 8)),
        Track(net="GND", x1=10.6, y1=8, x2=6.54, y2=10, width=0.3, layer=back),
    ]
    zones = [Zone(net="GND", layers=[n], polygon=[(1, 1), (19, 1), (19, 11), (1, 11)])
             for n in ({1: [], 2: ["B.Cu"], 4: ["In1.Cu", "B.Cu"]}[layers])]  # fmt: skip
    if layers == 4:
        zones.append(
            Zone(net="VIN", layers=["In2.Cu"], polygon=[(1, 1), (12, 1), (12, 11), (1, 11)])
        )
    return Design(
        name="small board",
        format="tscircuit",
        source="",
        parts=[
            part("R1", "10k", 4.8, 5, fields={"LCSC": "C25804"}), part("R2", "1k", 9.8, 5, mpn="RC1"),
            part("Q1", "=1+1", 15, 5), part("J1", "Header", 4, 10),
        ],
        nets=[Net(name=n, nodes=found) for n, found in nodes.items()],
        board=Board(
            outline=[[(0, 0), (20, 0), (20, 12), (0, 12)]], layers=copper, pads=pads,
            tracks=tracks, zones=zones,
            vias=[Via(net="GND", x=10.6, y=8, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"])]
            if layers > 1 else [],
        ),
    )  # fmt: skip


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path / "order")


@pytest.fixture
def origin_of(tmp_path):
    def make(layers=2, design=None, **more):
        origin = of_file(Engine(tmp_path), tmp_path / "x.json", design or small_board(layers))
        origin.layers = layers
        for name, value in more.items():
            setattr(origin, name, value)
        return origin

    return make
