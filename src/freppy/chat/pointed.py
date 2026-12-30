from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..features.source import Source
from ..models import Design, Pad, PartFacts, Run, Target
from . import describe

if TYPE_CHECKING:
    from ..engine import Engine

MOST_PARTS, MOST_NETS = 500, 50
IN_FULL = 3
IN_SHORT = 30
NEAR = 5
PLAIN = re.compile(r"[\w+\-./~#()]{1,40}")
# Looking at another part by mistake harms nobody, so these need no second thought.
LOOKS = ("find", "show", "list", "open")
Name = Annotated[str, Field(min_length=1, max_length=300)]


class Pointed(BaseModel):
    """What the user chose on the board before writing. Names come from a design: untrusted."""

    model_config = ConfigDict(extra="forbid")

    source: Source
    refs: list[Name] = Field([], max_length=MOST_PARTS)
    nets: list[Name] = Field([], max_length=MOST_NETS)
    pin: str | None = Field(None, max_length=80)

    @model_validator(mode="after")
    def _some(self) -> Self:
        if not self.refs and not self.nets:
            raise ValueError("nothing is chosen")
        if self.pin is not None and len(self.refs) != 1:
            raise ValueError("a pin belongs to one part")
        return self

    def target(self) -> Target:
        where = self.source.model_dump(exclude={"version"}, exclude_none=True)
        return Target(tab="board", refs=self.refs, nets=self.nets, **where)


def path_of(engine: Engine, source: Source) -> str | None:
    """The design file behind a source, None for a build; raises if there is no such thing."""
    if source.build_id:
        engine.builds.get(source.build_id, full=False)
        return None
    path = engine.get(source.run_id).design_path if source.run_id else source.design_path
    return engine.resolve_design(path).relative_to(engine.root).as_posix()


@dataclass
class Look:
    """What the pointed names turned out to be on the board."""

    data: dict[str, Any]
    refs: list[str] = field(default_factory=list)
    nets: list[str] = field(default_factory=list)
    near_refs: set[str] = field(default_factory=set)
    near_nets: set[str] = field(default_factory=set)
    # The message itself names a part or net, so pointing decides nothing.
    named: bool = False

    @property
    def label(self) -> str:
        names = self.refs + [f"net {n}" for n in self.nets]
        return ", ".join(names[:8]) + (f" and {len(names) - 8} more" if names[8:] else "")


def look(
    design: Design, pointed: Pointed, text: str, run: Run | None, facts: dict[str, PartFacts]
) -> Look:
    refs = [r for r in dict.fromkeys(pointed.refs) if design.part(r)]
    nets = [n for n in dict.fromkeys(pointed.nets) if design.net(n)]
    parts = [design.part(r) for r in refs]
    data: dict[str, Any] = {}
    if len(refs) <= IN_FULL:
        data["parts"] = [
            describe.part_data(design, r, run, facts) | _place(design, r) for r in refs
        ]
    else:
        data["parts"] = [_short(design, r, run) for r in refs[:IN_SHORT]]
        data["parts_left_out"] = refs[IN_SHORT : IN_SHORT + 200]
        data |= _nets_between(design, refs)
    if pointed.pin is not None and parts and (pin := parts[0].pin(pointed.pin)):
        data["clicked_pin"] = {"number": pin.number, "name": pin.name, "net": pin.net}
    if nets:
        data["nets"] = [describe.net_data(design, n, run) for n in nets[:IN_FULL]]
        data["nets_left_out"] = nets[IN_FULL:]
    if missing := [n for n in [*pointed.refs, *pointed.nets] if n not in refs and n not in nets]:
        data["not_on_this_board"] = missing[:20]
    on = {n.ref for name in nets for n in design.net(name).nodes}
    return Look(
        {k: v for k, v in data.items() if v}, refs, nets, on | set(refs),
        {p.net for part in parts for p in part.pins if p.net} | set(nets), names(text, design),
    )  # fmt: skip


def _short(design: Design, ref: str, run: Run | None) -> dict[str, Any]:
    part = design.part(ref)
    found = describe._findings_on(run, ref=ref)
    return {
        "ref": ref, "value": part.value, "footprint": part.footprint,
        "nets": list(dict.fromkeys(p.net for p in part.pins if p.net))[:12],
    } | ({"findings": found} if found and run else {})  # fmt: skip


def _nets_between(design: Design, refs: list[str]) -> dict[str, list[str]]:
    mine, inside, leaving = set(refs), [], []
    for net in design.nets:
        on = {n.ref for n in net.nodes}
        if on & mine:
            (leaving if on - mine else inside).append(net.name)
    return {"nets_only_between_them": inside[:30], "nets_that_leave_them": leaving[:30]}


def _box(pads: list[Pad]) -> tuple[float, float, float, float]:
    boxes = []
    for p in pads:
        a = math.radians(p.rotation)
        w = abs(p.width * math.cos(a)) + abs(p.height * math.sin(a))
        h = abs(p.width * math.sin(a)) + abs(p.height * math.cos(a))
        boxes.append((p.x - w / 2, p.y - h / 2, p.x + w / 2, p.y + h / 2))
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    return min(x0), min(y0), max(x1), max(y1)


def _place(design: Design, ref: str) -> dict[str, Any]:
    """How far the pads of a part are from the edge and from the parts around it."""
    pads: dict[str, list[Pad]] = {}
    for p in design.board.pads if design.board else []:
        pads.setdefault(p.ref, []).append(p)
    if ref not in pads:
        return {}
    x0, y0, x1, y1 = _box(pads.pop(ref))
    near = []
    for other, own in pads.items():
        a0, b0, a1, b1 = _box(own)
        gap = math.hypot(max(a0 - x1, x0 - a1, 0), max(b0 - y1, y0 - b1, 0))
        near.append((round(gap, 1), other))
    out: dict[str, Any] = {
        "nearest_parts": [
            {"ref": r, "value": p.value if (p := design.part(r)) else "", "mm_between_pads": gap}
            for gap, r in sorted(near)[:NEAR]
        ]
    }
    if points := [q for ring in design.board.outline for q in ring]:
        xs, ys = zip(*points, strict=True)
        out["mm_from_this_part_to_each_board_edge"] = {
            "left": round(x0 - min(xs), 1), "right": round(max(xs) - x1, 1),
            "top": round(y0 - min(ys), 1), "bottom": round(max(ys) - y1, 1),
        }  # fmt: skip
    return out


def _found(text: str, design: Design) -> dict[str, int]:
    """The parts and nets of the design in a message, with the place of the first mention."""
    wanted = {p.ref: p.ref for p in design.parts}
    for net in design.nets:
        wanted.setdefault(net.name, net.name)
        wanted.setdefault(net.name.rsplit("/", 1)[-1], net.name)
    wanted.pop("", None)
    low, found = text.lower(), {}
    for name, full in wanted.items():
        # A net called IN must not be found in "put this in the corner".
        loose = any(c.isdigit() for c in name)
        if (name.lower() in low) if loose else (name in text):
            flags = re.IGNORECASE if loose else 0
            if hit := re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, flags):
                found[full] = min(hit.start(), found.get(full, hit.start()))
    return found


def names(text: str, design: Design) -> bool:
    """Whether a message names a part or net of the design itself."""
    return bool(_found(text, design))


def named(text: str, design: Design) -> list[str]:
    """The named parts and nets in the order of the message. "A" and "7" are mostly plain words."""
    found = _found(text, design)
    plain = {n for n in found if n.isdigit() or len(n) == 1}
    return sorted(found.keys() - plain, key=lambda n: (found[n], n))


def about_named(
    design: Design, every: list[str], run: Run | None, facts: dict[str, PartFacts]
) -> dict[str, Any]:
    data: dict[str, Any] = {"parts": [], "nets": [], "in_short": []}
    for name in every[:IN_FULL]:
        if design.part(name):
            data["parts"].append(
                describe.part_data(design, name, run, facts) | _place(design, name)
            )
        else:
            data["nets"].append(describe.net_data(design, name, run))
    for name in every[IN_FULL : IN_FULL + IN_SHORT]:
        if design.part(name):
            data["in_short"].append(_short(design, name, run))
        else:
            on = list(dict.fromkeys(n.ref for n in design.net(name).nodes))
            data["in_short"].append({"net": name, "parts": on[:12], "parts_in_total": len(on)})
    data["left_out"] = every[IN_FULL + IN_SHORT :][:200]
    return {k: v for k, v in data.items() if v}


def fill(name: str, form: type[BaseModel], args: dict[str, Any], seen: Look) -> dict[str, Any]:
    """The arguments that the model left out, taken from what is chosen. A null is an answer."""
    if seen.named or name in ("find", "show"):
        return {}
    one_ref = seen.refs[0] if len(seen.refs) == 1 else None
    one_net = seen.nets[0] if len(seen.nets) == 1 else None
    given = {"ref": one_ref, "parts": seen.refs, "net": one_net, "nets": seen.nets}
    return {
        k: v for k, v in given.items()
        if v and k in form.model_fields and (k not in args or args[k] == [])
    }  # fmt: skip


def strays(name: str, args: dict[str, Any], seen: Look) -> list[str]:
    """Names in the arguments that have nothing to do with what the user chose."""
    if seen.named or not seen.label or name.startswith(LOOKS):
        return []

    def listed(key: str) -> list[str]:
        value = args.get(key)
        return [v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str)]

    refs, nets = listed("ref") + listed("parts"), listed("net") + listed("nets")
    return [r for r in refs if r not in seen.near_refs] + [
        n for n in nets if n not in seen.near_nets
    ]


def plain_names(target: Target) -> list[str]:
    """Names for a reader who must not see text from a design: anything that is no mere name goes."""
    every = [*target.refs, *target.nets][:20]
    return [n if PLAIN.fullmatch(n) else "a part or net" for n in every]
