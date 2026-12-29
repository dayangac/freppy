from __future__ import annotations

import json
import math
import re
import tempfile
import time
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from ...author.blocks import inside
from ...author.circuit import touching_pads
from ...author.labels import label
from ...author.plan import Plan, PlanPart
from ...author.saved import read_plan
from ...author.toolkit import place_pads
from ...export.source import board_path
from ...export.spans import Edits, Span, parse_spans
from ...models import Candidate, Design, Pad, Part, Placement
from ..edit.clean import rated
from ..edit.context import Context
from ..edit.judge import Verdict, judge
from ..edit.ops import Move
from ..edit.perform import Done, _cleared, _finish, placed
from ..edit.router import desk_of
from ..edit.save import _before, _key, kicad_fill, save_copy
from ..edit.session import Session
from ..edit.state import State
from ..source import Source
from .compare import Swap, swapped
from .model import Made, Result

if TYPE_CHECKING:
    from ...engine import Engine

PATIENCE = 2.0
# Pads that differ by less than this are the same pads.
SAME_MM = 0.01


class NoRoom(ValueError):
    """The part would fit the circuit, but no finished board came out of it."""


def new_pads(swap: Swap, at: Placement) -> list[Pad]:
    """The pads of the new part on the board, with the nets that its pins get."""
    ref, nets = swap.old.ref, {p.number: p.net for p in swap.part.pins}
    board = swap.design.board
    if swap.new.shape is None:
        return [
            p.model_copy(update={"net": nets.get(p.number, p.net)}) if p.ref == ref else p
            for p in (board.pads if board else []) if p.ref == ref
        ]  # fmt: skip
    part = PlanPart(
        ref=ref, value=swap.new.value, source=swap.new.footprint or "", shape=swap.new.shape
    )
    return place_pads(part, at, {(ref, n): net for n, net in nets.items() if net})


def _corners(pad: Pad) -> tuple:
    turn = pad.rotation % 180
    w, h = (pad.height, pad.width) if abs(turn - 90) < 0.01 else (pad.width, pad.height)
    skew = turn if min(turn, abs(turn - 90), 180 - turn) > 0.01 else 0.0
    return pad.net or "", pad.x, pad.y, w, h, skew, pad.drill or 0.0


def same_pads(swap: Swap) -> bool | None:
    """Whether the tracks can stay: every pad is where one of the same net was."""
    board, at = swap.design.board, swap.old.placement
    if board is None or at is None:
        return None
    old = sorted(
        (p for p in board.pads if p.ref == swap.old.ref),
        key=lambda p: (round(p.x, 1), round(p.y, 1), p.net or ""),
    )
    new = sorted(new_pads(swap, at), key=lambda p: (round(p.x, 1), round(p.y, 1), p.net or ""))
    if len(old) != len(new) or not old:
        return False
    for a, b in zip(old, new, strict=True):
        (net, *x), (other, *y) = _corners(a), _corners(b)
        if (
            net != other
            or a.shape != b.shape
            or set(a.layers) != set(b.layers)
            or a.polygons != b.polygons
        ):
            return False
        if any(abs(i - j) > SAME_MM for i, j in zip(x, y, strict=True)):
            return False
    return True


def plan_with(plan: Plan, swap: Swap, ctx: Context) -> Plan:
    """The saved circuit with the new part, so that a later layout does not bring back the old one."""
    ref = swap.old.ref
    old = plan.part(ref)
    if old is None:
        raise ValueError(f"the saved circuit has no part {ref}")
    shape = (swap.new.shape or old.shape).model_copy(update={
        "pin_names": {p.number: p.name for p in swap.new.pins if p.name}, "mpn": None,
    })  # fmt: skip
    part = old.model_copy(update={
        "value": swap.new.value, "source": swap.new.footprint or old.source, "shape": shape,
        "symbol": swap.part.lib_id or "", "datasheet": swap.new.datasheet, "doubt": "", "stand_in": False,
        "pin_types": {p.number: "passive" if p.etype == "free" else p.etype for p in swap.new.pins},
    })  # fmt: skip
    if swap.new.shape is not None:
        part.joined = touching_pads(ctx.toolkit, part)
        part.mouth = ctx.toolkit.find_mouth(part.source) if ref[0] in "JP" else None
    nets = {name: [x for x in pins if x[0] != ref] for name, pins in plan.nets.items()}
    open_ = [x for x in plan.no_connect if x[0] != ref]
    have = {p.number: p.net for p in swap.part.pins if p.net in nets}
    for number in part.numbers:
        if net := have.get(number):
            nets[net].append((ref, number))
        else:
            open_.append((ref, number))
    return plan.model_copy(update={
        "parts": [part if p.ref == ref else p for p in plan.parts], "nets": nets, "no_connect": open_,
        "facts": {k: v for k, v in plan.facts.items() if k != ref},
        "assumed": {k: v for k, v in plan.assumed.items() if v.ref != ref},
    })  # fmt: skip


def drawn_part(swap: Swap, patch: bool) -> Part:
    """The part as it goes into the board. A file that is patched keeps what it says besides the value."""
    if not patch:
        return swap.part
    old, new = swap.old, swap.part
    pins = new.pins
    if swap.same_foot:
        nets = {p.number: p.net for p in new.pins}
        pins = [p.model_copy(update={"net": nets.get(p.number, p.net)}) for p in old.pins]
    return old.model_copy(
        update={"value": new.value, "footprint": new.footprint, "pins": pins, "joined": new.joined}
    )


def places(swap: Swap, at: Placement) -> list[Placement]:
    """The same spot in four directions, those first that leave each net nearest to where it was."""
    if swap.new.shape is None:
        return [at]
    old, ref = defaultdict(list), swap.old.ref
    for pad in swap.design.board.pads if swap.design.board else []:
        if pad.ref == ref:
            old[pad.net].append((pad.x, pad.y))
    every = [xy for spots in old.values() for xy in spots]
    middle = _middle(every)
    found = []
    for turn in (0, 90, 180, 270):
        way = at.model_copy(update={"rotation": (at.rotation + turn) % 360})
        pads = new_pads(swap, way)
        x, y = _middle([(p.x, p.y) for p in pads])
        for spot in ([way] if turn == 0 else []) + [
            way.model_copy(
                update={"x": round(way.x + middle[0] - x, 4), "y": round(way.y + middle[1] - y, 4)}
            )
        ]:
            dx, dy = spot.x - way.x, spot.y - way.y
            cost = [
                min(math.dist((p.x + dx, p.y + dy), q) for q in old[p.net])
                for p in pads
                if p.net and p.net in old
            ]
            # Staying put lets a file of the user be patched instead of written anew.
            stay = 0.0 if spot is way else 0.3
            found.append((sum(cost) / max(len(cost), 1) + stay, len(found), spot))
    return [spot for _, _, spot in sorted(found, key=lambda f: f[:2])]


def _middle(spots: list[tuple[float, float]]) -> tuple[float, float]:
    xs, ys = zip(*spots, strict=True)
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


@dataclass
class Tried:
    done: Done
    verdict: Verdict
    kept: bool
    faults: list[str] = field(default_factory=list)


def as_drawn(ctx: Context, design: Design) -> Context:
    """The same limits, or those of the user's KiCad project where they ask for more."""
    board = board_path(design)
    try:
        found = json.loads(board.with_suffix(".kicad_pro").read_bytes()) if board else {}
        rules = found["board"]["design_settings"]["rules"]
        classes = found["net_settings"]["classes"] or [{}]
    except (OSError, ValueError, KeyError, TypeError):
        return ctx
    own = ctx.machine

    def most(least: float | None, *asked: object) -> float:
        fine = [float(x) for x in asked if isinstance(x, int | float) and 0 <= x < 5]
        return max([least or 0.0, *fine])

    try:
        machine = own.model_copy(update={
            "min_gap": most(own.min_gap, rules.get("min_clearance"), *(c.get("clearance") for c in classes)),
            "min_track": most(own.min_track, rules.get("min_track_width")),
            "edge_clearance": most(own.edge_clearance, rules.get("min_copper_edge_clearance")),
        })  # fmt: skip
    except AttributeError:
        return ctx
    return replace(ctx, machine=machine)


def put(session: Session, ctx: Context, swap: Swap, patch: bool, keep: bool) -> Tried:
    """The board with the new part, judged as Edit judges it. The best of a few places wins."""
    lay = as_drawn(ctx, swap.design) if patch else ctx
    state, ref = session.state(), swap.old.ref
    at = state.place(ref)
    drawn = drawn_part(swap, patch)
    best: Tried | None = None
    began = time.monotonic()
    for spot in [at] if keep else places(swap, at):
        bare, nets = (state, set()) if keep else placed(state, {ref: at}, ctx)
        part = drawn if patch and spot == at else drawn.model_copy(update={"placement": spot})
        design = swapped(bare.design, part)
        board = design.board
        assert board is not None
        pads = new_pads(swap, spot)
        own = iter(pads) if swap.new.shape is None else None
        rest = [p for p in board.pads if p.ref != ref]
        first = next(i for i, p in enumerate(board.pads) if p.ref == ref)
        first -= sum(p.ref == ref for p in board.pads[:first])
        every = (
            [next(own) if p.ref == ref else p for p in board.pads]
            if own
            else [*rest[:first], *pads, *rest[first:]]
        )
        copper = (
            board.copper if swap.new.shape is None else [c for c in board.copper if c.ref != ref]
        )
        design = design.model_copy(
            update={"board": board.model_copy(update={"pads": every, "copper": copper})}
        )
        frames = {k: f for k, f in state.frames.items() if k != ref}
        now = replace(bare, design=design, frames=frames).extended(ctx.yard)
        if keep:
            done = Done(now, "")
        else:
            now, more = _cleared(now, {ref}, lay, nets | {p.net for p in pads if p.net})
            done = _finish(now, more, lay, "", patience=PATIENCE)
        if not patch and ctx.plan and swap.new.shape is not None:
            done.state = _labelled(done.state, ctx, ref)
        if not keep and any(z.filled for z in state.board.zones):
            # KiCad fills the areas again around the new copper.
            done.state = replace(done.state, stale=True, kicad=())
        verdict = judge(done.state, ctx, session.wishes)
        faults = [f.title for f in verdict.errors if not (patch and session.is_known(f))]
        tried = Tried(done, verdict, keep, faults)
        if best is None or len(faults) < len(best.faults):
            best = tried
        if not faults or time.monotonic() - began > 20:
            break
    assert best is not None
    return best


def _labelled(state: State, ctx: Context, ref: str) -> State:
    text, *_ = label(ctx.plan, state.design, ctx.machine)  # type: ignore[arg-type]
    new = next(p for p in text.parts if p.ref == ref)
    own = {"label": new.label, "marks": new.marks}
    parts = [p.model_copy(update=own) if p.ref == ref else p for p in state.design.parts]
    return replace(state, design=state.design.model_copy(update={"parts": parts}))


def _why(tried: Tried) -> str:
    left = len(tried.verdict.missing)
    said = (
        [f"{left} connections find no way"]
        if left > 1
        else ["1 connection finds no way"]
        if left
        else []
    )
    other = [t for t in tried.faults if not t.endswith(" is open")]
    return (
        "There is no room for it at this spot: "
        + "; ".join([*said, *other[:3]])
        + ". The board is unchanged"
    )


async def make(
    engine: Engine, source: Source, swap: Swap, result: Result, design: Design, files: str | None
) -> Made:
    import asyncio

    if source.build_id is not None:
        return await _version(engine, source, swap, result, design)
    return await asyncio.to_thread(_copy, engine, source, swap, result, design, files)


async def _version(
    engine: Engine, source: Source, swap: Swap, result: Result, design: Design
) -> Made:
    import asyncio

    ref = swap.old.ref
    desk = desk_of(engine)

    def work() -> tuple[Tried, Context, Candidate, dict | None]:
        old = desk._context(source, design)
        session = Session(design, old)
        plan = plan_with(old.plan, swap, old) if old.plan else None
        asked = {k: v for k, v in old.asked.items() if k[0] != ref}
        if plan is None:
            asked |= {
                (ref, n): g for n, g in old.toolkit.find_gaps(swap.new.footprint or "").items()
            }
        ctx = Context(old.machine, old.kind, plan, old.idea, asked)
        tried = put(session, ctx, swap, False, bool(result.same_pads))
        if tried.faults or not tried.verdict.finished:
            raise NoRoom(_why(tried))
        points, metrics = rated(tried.done.state, ctx)
        name = old.idea.name if old.idea else "layout"
        made = Candidate(
            id="swapped", parent=source.candidate_id, design=tried.done.state.design, legal=True, score=points,
            metrics=metrics, findings=tried.verdict.findings, step="done",
            note=f"{name}, {ref} is now {swap.new.value[:80]}",
        )  # fmt: skip
        return tried, ctx, made, _saved(engine, source.build_id or "", plan, ctx)

    tried, _, made, saved = await asyncio.to_thread(work)
    build = engine.builds.adopt(source.build_id or "", made)
    # The child starts with the parent's circuit, which still holds the old part.
    store = engine.builds._store(build.id)
    notes = list(tried.done.notes)
    if saved is not None:
        store.save_plan(saved)
    elif store.load_plan() is not None:
        (store.dir / "plan.json").unlink(missing_ok=True)
        notes.append(
            "This version cannot be laid out anew, because its saved circuit cannot hold the new part"
        )
    return Made(
        result=result,
        build_id=build.id,
        finished=True,
        tracks="kept" if tried.kept else "laid again",
        notes=notes,
    )


def _saved(engine: Engine, build_id: str, plan: Plan | None, ctx: Context) -> dict | None:
    raw = engine.builds._store(build_id).load_plan()
    if raw is None or plan is None or inside(plan.blocks):
        return None
    data = raw | {"plan": plan.model_dump(mode="json")}
    try:
        read_plan(data, ctx.machine)
    except ValueError:
        return None
    return data


def _copy(
    engine: Engine, source: Source, swap: Swap, result: Result, design: Design, files: str | None
) -> Made:
    ref = swap.old.ref
    desk = desk_of(engine)
    old = desk._context(source, design)
    session = Session(design, old)
    session.about = {"files": files}
    ctx = old
    if swap.new.shape is not None:
        asked = {k: v for k, v in old.asked.items() if k[0] != ref}
        asked |= {(ref, n): g for n, g in old.toolkit.find_gaps(swap.new.footprint or "").items()}
        yards = {k: v for k, v in old.drawn_yards.items() if k != ref}
        ctx = Context(old.machine, old.kind, asked=asked, drawn_yards=yards)
    began, first = time.perf_counter(), session.state()
    tried = put(session, ctx, swap, True, bool(result.same_pads))
    if tried.faults:
        raise NoRoom(_why(tried))
    session.ctx = ctx
    session._record(Move(refs=[ref]), first, tried.done, began)
    if tried.done.state.stale:
        fill = kicad_fill(engine, session)
        # A file written anew loses the exceptions that the user gave to KiCad's DRC.
        session.before = _before(engine, session) | {_key(f) for f in fill(first.design)[1]}
        if not session.refill(fill):
            raise NoRoom("KiCad could not fill the copper areas again")
    if fresh := [f.title for f in session.verdict.errors if not session.is_known(f)]:
        raise NoRoom(
            f"There is no room for it at this spot: {'; '.join(fresh[:3])}. The board is unchanged"
        )
    made = save_copy(engine, session)
    path = engine.root.resolve() / made["path"]
    notes = [*tried.done.notes, *made["notes"]]
    if cleared := forget(path, ref):
        notes.append(f"The old entries of {ref} are emptied: {', '.join(cleared[:8])}")
    notes.append("The schematic is not changed. Change the part there too")
    return Made(result=result, path=made["path"], kicad_new=made["kicad_new"], finished=made["finished"],
                tracks="kept" if tried.kept else "laid again", notes=notes)  # fmt: skip


_STAY = re.compile(
    r"reference|value|footprint|sheetname|sheetfile|ki_\w+|purpose|role|notes?|comments?",
    re.IGNORECASE,
)


def forget(path: Path, ref: str) -> list[str]:
    """Empty what the copy still says about the old part, such as its order code."""
    text = path.read_text(encoding="utf-8")
    edits, found = Edits(text), []
    for item in parse_spans(text):
        if not isinstance(item, Span) or not item or item[0] not in ("footprint", "module"):
            continue
        said = [p for p in item if isinstance(p, Span) and len(p) > 2 and p[0] == "property"]
        # KiCad 7 and older write the reference as a text.
        named = [p for p in item if isinstance(p, Span) and len(p) > 2 and p[0] == "fp_text"]
        if not any(str(p[1]).lower() == "reference" and p[2] == ref for p in [*said, *named]):
            continue
        for p in said:
            if p[2] and not isinstance(p[2], list) and not _STAY.fullmatch(str(p[1])):
                edits.replace(p.spots[2], '""')
                found.append(str(p[1]))
    if edits:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False, suffix=".part"
        ) as part:
            part.write(edits.apply())
        Path(part.name).replace(path)
    return found
