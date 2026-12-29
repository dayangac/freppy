from __future__ import annotations

import math
import shutil
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from ...author.copper import WIRE_LINK
from ...machine.shapes import OUTER, Shape, board_shapes, copper_layers, groups
from ...models import Board, Design, Track, Via
from ..edit.wiring import stitches
from .board import SUFFIXES, Drc, Violation, added, bring, drc, open_board, put, read
from .keep import Kept, compare
from .model import Fault, Judged, Limits, Open, Options, Proof, Report, WayOut
from .raw import read_raw
from .routes import loose_pieces, open_links, route_rest
from .rules import BoardRules, one_side, read_rules
from .texts import tidy
from .vias import stitch
from .why import as_loose, as_open, explain_all, explain_loose

Say = Callable[[str], None]
ROUNDS = 12
# How far a second try stays away from a place where KiCad objected.
AVOID = 0.6
AGAIN = 4


@dataclass
class _At:
    """One state of the board: its file, the design read from it and KiCad's opinion."""

    path: Path
    design: Design
    check: Drc


def _open(design: Design, nets: Collection[str] | None = None) -> list[Open]:
    found = [as_open(design, x) for x in open_links(design, nets)]
    return found + [as_loose(x) for x in loose_pieces(design, nets)]


def _length(board: Board) -> float:
    return sum(math.dist((t.x1, t.y1), (t.x2, t.y2)) for t in board.tracks)


def _place(kind: str, item: Track | Via) -> tuple:
    if kind == "via":
        return kind, round(item.x, 4), round(item.y, 4)
    ends = sorted([(round(item.x1, 4), round(item.y1, 4)), (round(item.x2, 4), round(item.y2, 4))])
    return kind, *ends[0], *ends[1]


def _written(kind: str, place: tuple) -> tuple:
    if kind == "via":
        return kind, *(round(v, 4) for v in place)
    ends = sorted([tuple(round(v, 4) for v in place[:2]), tuple(round(v, 4) for v in place[2:])])
    return kind, *ends[0], *ends[1]


def _distance(item: Track | Via, x: float, y: float) -> float:
    if isinstance(item, Via):
        return math.dist((item.x, item.y), (x, y))
    dx, dy = item.x2 - item.x1, item.y2 - item.y1
    size = dx * dx + dy * dy
    t = min(max(((x - item.x1) * dx + (y - item.y1) * dy) / size, 0), 1) if size else 0
    return math.dist((x, y), (item.x1 + t * dx, item.y1 + t * dy))


class _Settler:
    """Writes new copper, has KiCad check it, and takes back what KiCad objects to."""

    def __init__(self, before: _At, folder: Path) -> None:
        self.before, self.folder = before, folder
        self.refused: dict[str, str] = {}
        self.spots: list[tuple[float, float]] = []

    def put(self, tracks: list[Track], vias: list[Via]) -> _At:
        base = self.before.design.board
        for _ in range(ROUNDS):
            if not tracks and not vias:
                return self.before
            board = base.model_copy(
                update={"tracks": [*base.tracks, *tracks], "vias": [*base.vias, *vias]}
            )
            path, _ = put(self.before.design, board, self.folder)
            now = _At(path, open_board(path), drc(path))
            ours = {own: _written(*x) for own, x in added(self.before.path, path).items()}
            bad, loose = self._blame(now.check, ours, tracks, vias)
            if not bad and not loose:
                return now
            gone = loose | _branches(self.before.design, board, bad)
            tracks = [t for t in tracks if id(t) not in gone]
            vias = [v for v in vias if id(v) not in gone]
        return self.before

    def _blame(self, check: Drc, ours: dict, tracks: list[Track], vias: list[Via]):
        """New copper that KiCad objects to, and ends of it that lead nowhere."""
        items = {_place("track", t): t for t in tracks} | {_place("via", v): v for v in vias}
        bad: list[Track | Via] = []
        loose: set[int] = set()
        for v in self.before.check.new_in(check):
            named = [items[ours[own]] for own, _ in v.items if own in ours and ours[own] in items]
            if v.kind in ("track_dangling", "via_dangling"):
                loose |= {id(x) for x in named}
                continue
            # A fault that names nothing of ours is put down to our nearest copper.
            if not named and v.x is not None and v.severity == "error":
                named = sorted(items.values(), key=lambda x: _distance(x, v.x, v.y))[:1]
            for x in named:
                self.refused.setdefault(x.net or "", v.text)
            if named and v.x is not None:
                self.spots.append((v.x, v.y))
            bad += named
        if len(check.open) > len(self.before.check.open) and not bad:
            lost = _nets(check.open) - _nets(self.before.check.open)
            spots = [(v.x, v.y) for v in check.open if _nets([v]) & lost and v.x is not None]
            near = sorted(items.values(), key=lambda x: min((_distance(x, *s) for s in spots), default=0))
            bad += near[: max(1, len(near) // 4)]
        return bad, loose


def _branches(design: Design, board: Board, bad: list[Track | Via]) -> set[int]:
    """The new copper that hangs together with these items, as one without the other is useless."""
    counts = len(design.board.tracks), len(design.board.vias)
    items = {("track", i): t for i, t in enumerate(board.tracks) if i >= counts[0]}
    items |= {("via", i): v for i, v in enumerate(board.vias) if i >= counts[1]}
    nets = {x.net for x in bad}
    shapes = [
        s for s in board_shapes(design.model_copy(update={"board": board}))
        if (s.kind, s.index) in items and s.net in nets
    ]  # fmt: skip
    group = groups(shapes)
    own = [id(items[s.kind, s.index]) for s in shapes]
    wrong = {id(x) for x in bad}
    hit = {g for g, i in zip(group, own, strict=True) if i in wrong}
    return wrong | {i for g, i in zip(group, own, strict=True) if g in hit}


def _nets(rows: list[Violation]) -> set[str]:
    found = set()
    for v in rows:
        for _, text in v.items:
            if "[" in text:
                found.add(text.split("[", 1)[1].split("]", 1)[0])
    return found


def _fault(v: Violation) -> Fault:
    return Fault(severity=v.severity, kind=v.kind, text=v.text, x=v.x, y=v.y)


def _judge(before: Drc, after: Drc) -> Judged:
    def words(d: Drc) -> dict[str, int]:
        return {f"{s} {k}": n for (s, k), n in sorted(d.kinds().items())}

    return Judged(
        before=words(before),
        after=words(after),
        open_before=len(before.open),
        open_after=len(after.open),
        new=[_fault(v) for v in before.new_in(after)],
        new_kinds=[f"{s} {k}" for s, k in sorted(set(after.kinds()) - set(before.kinds()))],
    )


def _around(design: Design, spots: list[tuple[float, float]]) -> tuple[Shape, ...]:
    """Areas to stay out of: the pads that KiCad named, or else the bare places."""
    every = frozenset(copper_layers(design.board))
    pads = {(round(s.at[0], 3), round(s.at[1], 3)): s
            for s in board_shapes(design) if s.kind == "pad"}  # fmt: skip
    found = []
    for p in sorted(set(spots)):
        pad = pads.get((round(p[0], 3), round(p[1], 3)))
        points, radius = (pad.points, pad.radius) if pad else ((p,), 0.0)
        found.append(Shape("keepout", None, points, radius + AVOID, every, at=p))
    return tuple(found)


def _rules(at: _At, options: Options, limits: Limits) -> BoardRules:
    """The rules of the board with what its maker and the user ask for."""
    side = None
    if limits.one_sided or limits.one_sided is None and not options.both_sides:
        side = one_side(at.design, bool(limits.one_sided))
    return replace(read_rules(at.path), side=side, strong=limits.strong, copper_um=limits.copper_um)


def _side_note(side: str) -> str:
    return f"All copper so far is on {side}, so new tracks stay there"


def _seen(design: Design, limits: Limits) -> Design:
    """The board as its maker counts connections: for a build, without its poured outer areas."""
    if not limits.by_tracks:
        return design
    board = design.board
    poured = [z for z in board.zones if z.net and not z.keepout and set(z.layers) <= set(OUTER)]
    lone = stitches(design, {z.net for z in poured})
    zones = [z.model_copy(update={"filled": {}}) if z in poured else z for z in board.zones]
    # A via that only joins areas needs no track, so it gets a net of its own.
    vias = [
        v.model_copy(update={"net": f"{v.net}~{i}"}) if i in lone else v
        for i, v in enumerate(board.vias)
    ]
    return design.model_copy(update={"board": board.model_copy(update={"zones": zones, "vias": vias})})


def _routes(at: _At, folder: Path, options: Options, rules: BoardRules, limits: Limits,
            report: Report, say: Say) -> _At:  # fmt: skip
    seen = partial(_seen, limits=limits)
    if options.thinnest:
        rules = replace(rules, width=max(rules.width, options.thinnest))
    links = _open(seen(at.design), options.nets)
    if options.nets:
        known = {p.net for p in at.design.board.pads}
        if missing := [n for n in options.nets if n not in known]:
            raise ValueError(f"no pad is on a net called {missing[0]}")
    if not links:
        return at
    nets = {x.net for x in links}
    say(f"Routing {len(links)} open connections on {len(nets)} nets")
    done = route_rest(seen(at.design), rules, options.nets, seconds=options.seconds, thinnest=options.thinnest)
    settle = _Settler(at, folder)
    say("KiCad checks the new tracks")
    now = settle.put(done.tracks, done.vias)
    spots, refused = list(settle.spots), dict(settle.refused)
    already = {x.net for x in _open(seen(at.design))}
    for n in range(AGAIN):
        # A new track may cut an area of another net in two, which then is ours to join.
        nets |= {x.net for x in _open(seen(now.design))} - already
        if not _open(seen(now.design), nets):
            break
        say("Joining what is still open")
        avoid = _around(at.design, spots)
        more = route_rest(seen(now.design), replace(rules, avoid=avoid), nets,
                          seconds=options.seconds / 3, thinnest=options.thinnest)  # fmt: skip
        settle = _Settler(now, folder / f"again-{n}")
        again = settle.put(more.tracks, more.vias)
        spots += settle.spots
        refused = {**settle.refused, **refused}
        if len(_open(seen(again.design))) < len(_open(seen(now.design))):
            now = again
        elif not settle.spots:
            break
    old = at.design.board
    report.tracks = now.design.board.tracks[len(old.tracks) :] if now is not at else []
    report.track_vias = now.design.board.vias[len(old.vias) :] if now is not at else []
    if done.late:
        report.notes.append("The time limit stopped the routing. More time may find more.")
    if done.narrow:
        report.notes.append(f"Narrower than usual in places: {', '.join(done.narrow[:8])}")
    if left := open_links(seen(now.design), nets):
        say(f"Looking for a way out for {len(left)} connections")
        report.left = explain_all(seen(now.design), rules, left, min(options.seconds / 2, 120))
        for one in report.left:
            if why := refused.get(one.link.net):
                one.obstacle += f". KiCad refused a track: {why}"
                if not one.ways:
                    thermal = "Thermal" in why
                    text = "Join that pad solidly to its area, or allow fewer spokes" if thermal else (
                        "Lay this one by hand in KiCad")  # fmt: skip
                    one.ways = [WayOut(kind="room", text=text)]
    report.left += [explain_loose(x) for x in loose_pieces(seen(now.design), nets)]
    return now


def _vias(at: _At, folder: Path, options: Options, rules: BoardRules, report: Report, say: Say) -> _At:
    say("Placing ground vias")
    found = stitch(at.design, read_raw(read(at.path)), rules, options)
    report.ground, report.skipped = found.ground, dict(found.skipped)
    report.notes += found.notes
    if not found.vias:
        return at
    say(f"KiCad checks {len(found.vias)} ground vias")
    now = _Settler(at, folder).put(found.tracks, found.vias)
    if now is at:
        report.skipped["refused by KiCad"] = len(found.vias)
        return at
    old = at.design.board
    report.ground_vias = now.design.board.vias[len(old.vias) :]
    report.ground_tracks = now.design.board.tracks[len(old.tracks) :]
    if refused := len(found.vias) - len(report.ground_vias):
        report.skipped["refused by KiCad"] = refused
    return now


def _texts(at: _At, folder: Path, report: Report, say: Say) -> _At:
    say("Tidying the reference texts")
    text, report.texts = tidy(at.design)
    if not any(t.after for t in report.texts):
        return at
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / at.path.name
    path.write_bytes(text.encode("utf-8", errors="surrogateescape"))
    for suffix in SUFFIXES[1:]:
        if at.path.with_suffix(suffix).is_file():
            shutil.copyfile(at.path.with_suffix(suffix), path.with_suffix(suffix))
    return _At(path, at.design, drc(path))


def look(
    source: Path, folder: Path, nets: Collection[str] | None = None, limits: Limits | None = None
) -> Report:
    """What is open on a board, before anything is done."""
    path = bring(source, folder)
    design = open_board(path)
    side = one_side(design) if limits is None or limits.one_sided is None else None
    return Report(name=source.stem, open=_open(_seen(design, limits or Limits()), nets), length_before=round(_length(design.board), 2),
                  side=side or "", notes=list(read_rules(path).notes))  # fmt: skip


def finish(
    source: Path, folder: Path, options: Options, say: Say = lambda text: None,
    limits: Limits | None = None,
) -> Report:  # fmt: skip
    """Finish a copy of a board in `folder`, an empty folder of our own. `Report.file` names it."""
    began, limits = time.monotonic(), limits or Limits()
    say("Reading the board")
    path = bring(source, folder / "0-start")
    design = open_board(path)
    start = at = _At(path, design, drc(path))
    rules = _rules(at, options, limits)
    report = Report(name=source.stem, notes=list(rules.notes))
    if limits.one_sided is None and (side := one_side(design)):
        report.side = side
        if rules.side and options.routes:
            report.notes.append(_side_note(side))
    report.open = _open(_seen(design, limits), options.nets)
    report.length_before = round(_length(design.board), 2)
    if options.routes:
        report.steps.append("routes")
        at = _routes(at, folder / "1-routes", options, rules, limits, report, say)
    if options.vias:
        report.steps.append("vias")
        at = _vias(at, folder / "2-vias", options, rules, report, say)
    if options.texts:
        report.steps.append("texts")
        at = _texts(at, folder / "3-texts", report, say)
    report.length_after = round(_length(at.design.board), 2)
    report.judged = _judge(start.check, at.check)
    # KiCad does not know that a wire link joins its two pads.
    wired = {p.pins[0].net for p in at.design.parts if p.value == WIRE_LINK and p.joined}
    ours = [x for x in _open(at.design) if x.net not in wired]
    theirs = [v for v in at.check.open if not _nets([v]) & wired]
    report.judged.agrees = len(ours) == len(theirs) and {x.net for x in ours} == _nets(theirs)
    if len(theirs) < len(at.check.open):
        report.notes.append("KiCad counts wire links as open, because the file does not say that "
                            "a wire joins their pads")  # fmt: skip
    kept: Kept = compare(read(source), read(at.path), texts=options.texts)
    report.proof = Proof(same=kept.items, tracks=kept.tracks, vias=kept.vias,
                         texts=len(kept.texts), refilled=kept.refilled)  # fmt: skip
    report.file = str(at.path)
    report.seconds = round(time.monotonic() - began, 1)
    return report
