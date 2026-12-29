from freppy.models import Board, Design, Net, Node, Pad, Part, Pin, Track, Via

EDGE = [(100.0, 50.0), (130.0, 50.0), (130.0, 70.0), (100.0, 70.0)]


def pad(ref, number, net, x, y, size=1.5, layer="F.Cu", drill=None):
    layers = ["F.Cu", "B.Cu"] if drill else [layer]
    shape = "circle" if drill else "rect"
    return Pad(ref=ref, number=number, net=net, x=x, y=y, width=size, height=size,
               shape=shape, layers=layers, drill=drill)  # fmt: skip


def design(pads, tracks=(), vias=(), outline=None, layers=("F.Cu", "B.Cu"), thickness=1.6):
    nets, parts = {}, {}
    for p in pads:
        parts.setdefault(p.ref, []).append(Pin(number=p.number, net=p.net))
        if p.net:
            nets.setdefault(p.net, []).append(Node(ref=p.ref, pin=p.number))
    board = Board(outline=[EDGE] if outline is None else outline, layers=list(layers),
                  pads=list(pads), tracks=list(tracks), vias=list(vias), thickness=thickness)  # fmt: skip
    return Design(
        name="demo", format="kicad", source="demo.kicad_pcb", board=board,
        parts=[Part(ref=r, pins=p) for r, p in parts.items()],
        nets=[Net(name=n, nodes=v) for n, v in nets.items()],
    )  # fmt: skip


def track(net, x1, y1, x2, y2, width=0.5, layer="F.Cu"):
    return Track(net=net, x1=x1, y1=y1, x2=x2, y2=y2, width=width, layer=layer)


def one_sided(gap=0.4):
    """Two tracks `gap` apart, and a pad near the lower left corner that shows the axes."""
    y = 60 + 0.5 + gap
    return design(
        [pad("J1", "1", "A", 104, 60), pad("J1", "2", "A", 126, 60),
         pad("J2", "1", "B", 104, y + 3), pad("J2", "2", "B", 126, y + 3),
         pad("H1", "1", None, 102, 68)],
        [track("A", 104, 60, 126, 60), track("B", 106, y, 124, y),
         track("B", 104, y + 3, 106, y), track("B", 126, y + 3, 124, y)],
    )  # fmt: skip


def two_sided():
    return design(
        [pad("J1", "1", "A", 104, 55, 2, drill=1.0), pad("J1", "2", "B", 104, 60, 2, drill=1.0),
         pad("J2", "1", "A", 126, 65, 2, drill=1.0), pad("J2", "2", "B", 120, 53)],
        [track("A", 104, 55, 112, 55), track("A", 112, 55, 118, 65, layer="B.Cu"),
         track("A", 118, 65, 126, 65, layer="B.Cu"), track("B", 104, 60, 116, 60),
         track("B", 116, 60, 120, 53)],
        [Via(net="A", x=112, y=55, size=1.6, drill=0.8, layers=["F.Cu", "B.Cu"])],
    )  # fmt: skip
