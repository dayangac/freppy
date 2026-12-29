from __future__ import annotations

from renaming import assert_names_do_not_matter

from freppy.checks import run_checks
from freppy.ingest import apply_edits
from freppy.models import (
    Board,
    Cite,
    Design,
    Finding,
    Limit,
    Net,
    Node,
    Pad,
    Part,
    PartFacts,
    Pin,
    PinFact,
    Track,
    Zone,
)

LIBS = {"R": "Device:R", "C": "Device:C", "L": "Device:L", "FB": "Device:FerriteBead"}


class Builder:
    def __init__(self, format: str = "kicad") -> None:
        self.format = format
        self.parts: list[Part] = []
        self.pads: list[Pad] = []
        self.tracks: list[Track] = []
        self.zones: list[Zone] = []

    def two(self, ref: str, value: str, a: str | None, b: str | None, **kw) -> Builder:
        kw.setdefault("lib_id", LIBS.get(ref.rstrip("0123456789")))
        pins = [Pin(number="1", net=a, etype="passive"), Pin(number="2", net=b, etype="passive")]
        self.parts.append(Part(ref=ref, value=value, pins=pins, **kw))
        return self

    def part(self, ref: str, value: str, pins: dict[str, str | None], **kw) -> Builder:
        """Pins are written "number name" or "number name etype"."""
        made = []
        for key, net in pins.items():
            number, name, etype = (*key.split(" "), "unspecified")[:3]
            made.append(Pin(number=number, name=name, net=net, etype=etype))
        self.parts.append(Part(ref=ref, value=value, pins=made, **kw))
        return self

    def pad(self, ref: str, number: str, x: float, y: float = 0, size: float = 1) -> Builder:
        part = next(p for p in self.parts if p.ref == ref)
        pin = part.pin(number)
        net = pin.net if pin else None
        self.pads.append(
            Pad(ref=ref, number=number, net=net, x=x, y=y, width=size, height=size, layers=["F.Cu"])
        )
        return self

    def track(self, net: str, width: float, x1: float = 0, x2: float = 10) -> Builder:
        self.tracks.append(Track(net=net, x1=x1, y1=0, x2=x2, y2=0, width=width, layer="F.Cu"))
        return self

    def zone(self, net: str) -> Builder:
        self.zones.append(Zone(net=net, layers=["F.Cu"], polygon=[(0, 0), (9, 0), (9, 9)]))
        return self

    def design(self) -> Design:
        nets: dict[str, list[Node]] = {}
        for part in self.parts:
            for pin in part.pins:
                if pin.net:
                    nets.setdefault(pin.net, []).append(Node(ref=part.ref, pin=pin.number))
        board = Board(pads=self.pads, tracks=self.tracks, zones=self.zones)
        return Design(
            name="test",
            format=self.format,
            source="test.kicad_pro",
            parts=self.parts,
            nets=[Net(name=n, nodes=nodes) for n, nodes in nets.items()],
            board=board if self.pads or self.tracks else None,
        )

    def run(self, rule: str, facts: dict[str, PartFacts] | None = None) -> list[Finding]:
        findings = run_checks(self.design(), facts or {})
        assert_names_do_not_matter(self.design(), facts)
        assert not [f for f in findings if f.rule == "check-failed"]
        return [f for f in findings if f.rule == rule]


def cite(quote: str = "table 5") -> Cite:
    return Cite(source="part.pdf", page=4, quote=quote)


def facts(
    pins: dict[str, str] | None = None,
    limits: list[Limit] | None = None,
    needs: dict[str, str] | None = None,
    package: str | None = None,
) -> PartFacts:
    needs = needs or {}
    return PartFacts(
        mpn="PART",
        package=package,
        source="part.pdf",
        pins=[
            PinFact(number=n, name=name, requirement=needs.get(n, ""), cite=cite())
            for n, name in (pins or {}).items()
        ],
        limits=limits or [],
    )


def pin(number: str, name: str, direction: str | None = None, *alternates: str, **kw) -> PinFact:
    kw.setdefault("cite", cite(f"{number} {name}"))
    return PinFact(number=number, name=name, direction=direction, alternates=alternates, **kw)


def table(*pins: PinFact, package: str | None = None, mpn: str = "PART") -> PartFacts:
    return PartFacts(mpn=mpn, package=package, source="part.pdf", pins=list(pins))


def limit(parameter: str, kind: str, unit: str = "V", quote: str = "table 5", **kw) -> Limit:
    return Limit(parameter=parameter, kind=kind, unit=unit, cite=cite(quote), **kw)


def repair(builder: Builder, finding: Finding, sheets: dict[str, PartFacts] | None = None) -> None:
    """Apply the fix; the finding must go and nothing else may appear."""
    design = builder.design()
    before = {f.id for f in run_checks(design, sheets or {})}
    after = {f.id for f in run_checks(apply_edits(design, finding.fix.edits), sheets or {})}
    assert finding.id in before
    assert finding.id not in after
    assert after <= before
