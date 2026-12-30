from __future__ import annotations

import multiprocessing
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

from ...author.ampacity import heavy_pins, net_amps, widths_for
from ...author.edge import size_of
from ...author.evaluate import errors_in
from ...author.gaps import own_gaps
from ...author.saved import read_plan
from ...author.toolkit import Toolkit
from ...engine.builds import _without_links
from ...engine.drc import export_and_check
from ...engine.modules import Modules
from ...models import Candidate, Design, Finding, Placement
from ...route import unrouted
from . import words
from .builds import Bench, Try, attempt, links, moved, thinner
from .diagnose import open_causes
from .model import Case, Cause, Offer, Report
from .room import pitch_cause, room_cause

# How often each kind gets a turn while nothing is found: cheap ones more often, none never.
TURNS = ("again", "move", "move", "move", "larger", "arrange", "layer", "move", "swap", "arrange",
         "thinner", "again", "move", "larger")  # fmt: skip
# For a board where parts found no place or many connections are open, one part rarely helps.
CRAMPED = ("larger", "larger", "arrange", "larger", "layer", "larger", "move", "larger", "again", "swap",
           "thinner")  # fmt: skip
MANY = 3
DIAGNOSE_SHARE = 0.3
ENOUGH = 3
FAULTS = 20
_GAP = re.compile(r"clearance ([\d.]+) mm; actual ([\d.]+) mm")
# Once something free of cost works, dearer ways get this many more seconds.
AFTER_CHEAP = 5.0
_case: tuple = ()


def toolkit_of(modules: Modules) -> Toolkit:
    """The author's tools with the limits of the project file, as a build has them."""
    bound = getattr(modules.relayout, "keywords", None) or {}
    return bound.get("toolkit") or Toolkit()


def _start(text: str) -> None:
    global _case
    case = Case.model_validate_json(text)
    modules = Modules()
    modules.bind(Path(case.root))
    toolkit = toolkit_of(modules)
    own = None
    if case.kind == "board":
        from .boards import OwnBoard

        own = OwnBoard(case.design, case.machine, case.more, toolkit)
    _case = case, modules, toolkit, own


def _work(one) -> tuple[Candidate | None, list[str], bool]:
    """The finished board or none, what it gives up, and whether only KiCad refused it."""
    case, modules, toolkit, own = _case
    if isinstance(one, Try):
        return _build_work(one, case, modules, toolkit)
    from ..edit.clean import rated
    from ..edit.session import Session
    from .boards import kicad_faults

    state, wrong, thin = own.attempt(one)
    if wrong:
        return None, wrong, False
    ctx = own.context(one)
    if faults := kicad_faults(modules, Path(case.root), Session(own.design, own.ctx), state.design, ctx):
        return None, faults, True
    points, metrics = rated(state, ctx)
    made = Candidate(id=one.id, design=state.design, legal=True, score=points, metrics=metrics, step="done")
    return made, thin, False


def _build_work(one: Try, case: Case, modules: Modules, toolkit: Toolkit):
    made = attempt(one, toolkit).candidate
    if not made.legal:
        return None, [made.lost_because], False
    folder = Path(tempfile.mkdtemp(prefix="freppy-why-"))
    try:
        path = folder / "board" / "board.kicad_pcb"
        findings, _ = export_and_check(modules, made.design, path, one.machine)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    bad = [f for f in _without_links(findings, made.design) if f.is_gap or f.severity == "error"]
    if bad:
        return None, [f.title for f in bad], True
    return made, thinner(one.plan, made.design, one.machine), False


# Faults that another layout can mend. Any other error lies in the circuit or the description.
LAYOUT = ("author.placement", "author.unrouted", "author.copper", "author.one-layer", "author.no-room",
          "author.thin-copper", "author.plane", "author.under", "author.crash", "author.impossible", "route.", "machine.",
          "frep_", "drc_", "edit.")  # fmt: skip


def circuit_faults(findings: list[Finding]) -> list[Finding]:
    return [f for f in errors_in(findings) if not f.rule.startswith(LAYOUT)]


def fault_cause(f: Finding) -> Cause:
    """A fault of KiCad or of our checks in one line, with both nets and the gap if it has them."""
    spot = next((s for s in f.locations if s.x is not None), None)
    nets = list(dict.fromkeys(s.net for s in f.locations if s.net))
    title, detail = f.title, f.detail.removeprefix(f.title).strip()[:400]
    gap = _GAP.search(f.title)
    if len(nets) == 2 and f.rule == "drc_clearance" and gap:
        title, detail = f"{nets[0]} and {nets[1]} are {float(gap[2]):.3f} mm apart, {float(gap[1]):.3f} mm is needed", ""
    elif len(nets) == 2 and f.rule == "drc_shorting_items":
        title, detail = f"{nets[0]} and {nets[1]} touch", ""
    return Cause(kind="rule", title=title, detail=detail, refs=[s.ref for s in f.locations if s.ref][:6],
                 nets=nets[:6], x=spot and spot.x, y=spot and spot.y)  # fmt: skip


class Hunt:
    def __init__(self, case: Case, say: Callable[[Report], None], keep: Callable[[Offer, Candidate], None]):
        self.case, self.say, self.keep = case, say, keep
        self.modules = Modules()
        self.modules.bind(Path(case.root))
        self.toolkit = toolkit_of(self.modules)
        self.report, self.began = Report(), time.monotonic()
        self.saved = read_plan(case.plan, case.machine) if case.plan else None
        self.hopeless = ""

    @property
    def spent(self) -> float:
        return time.monotonic() - self.began

    def tell(self) -> None:
        self.report.seconds = round(self.spent, 1)
        self.say(self.report)

    def run(self) -> Report:
        case = self.case
        placed = self._diagnose()
        self.tell()
        blocked = case.kind == "build" and circuit_faults(case.findings)
        if blocked:
            self.hopeless = "No other layout mends that, so none was tried"
        if self.hopeless:
            self.report.notes.append(self.hopeless)
        elif self.report.causes and (tries := self._tries(placed)):
            self._try(tries)
        self.report.done = True
        self.tell()
        return self.report

    # Causes

    def _diagnose(self) -> bool:
        """Fill in the causes. Tells whether the parts have places that can be kept."""
        case, causes = self.case, self.report.causes
        for f in circuit_faults(case.findings)[:FAULTS]:
            spot = f.locations[0] if f.locations else None
            causes.append(Cause(kind="circuit", title=f.title, detail=f.detail[:400],
                                refs=[s.ref for s in f.locations if s.ref][:6],
                                nets=[s.net for s in f.locations if s.net][:6],
                                x=spot and spot.x, y=spot and spot.y))  # fmt: skip
        if self.saved:
            if errors_in(case.findings) and (pitch := pitch_cause(self.saved.plan, case.machine)):
                causes.append(pitch)
                self.hopeless = "No other layout on this machine mends that, so none was tried"
                return False
            room = room_cause(self._plan(), case.machine, case.design, case.findings)
            if room:
                causes.append(room)
                return False
        if case.design is None or case.design.board is None:
            if not causes:
                causes += [Cause(kind="rule", title=r[:300]) for r in case.reasons[:3]]
            return False
        if not case.design.board.tracks and not any(z.filled for z in case.design.board.zones):
            if causes:
                return True
            # One net alone may be shut; several without a single track were never routed.
            if len({m[0] for m in unrouted(case.design)}) > 1:
                causes.append(Cause(kind="search", title="No track was laid on this layout"))
                return True
        gaps = self._gaps()
        design = self._without_thin(case.design)
        causes += open_causes(design, case.machine, gaps, self._need, DIAGNOSE_SHARE * case.seconds)
        if not causes:
            faults = errors_in(case.findings)
            causes += [fault_cause(f) for f in faults[:FAULTS]]
            if len(faults) > FAULTS:
                self.report.notes.append(f"{len(faults) - FAULTS} more faults are not listed")
        if not causes and case.kind == "build":
            causes += [Cause(kind="rule", title=r[:300]) for r in case.reasons[:3]]
        return True

    def _without_thin(self, design: Design) -> Design:
        """The board without the tracks that are too thin for their current: that net is not done."""
        said = [f for f in errors_in(self.case.findings) if f.rule == "author.thin-copper"]
        nets = {n for n in (net_amps(self.saved.plan) if self.saved else {})
                if any(n in f.title.split() or any(s.net == n for s in f.locations) for f in said)}  # fmt: skip
        if not nets:
            return design
        board = design.board.model_copy(update={
            "tracks": [t for t in design.board.tracks if t.net not in nets],
            "vias": [v for v in design.board.vias if v.net not in nets],
        })  # fmt: skip
        return design.model_copy(update={"board": board})

    def _plan(self):
        from ...author.edge import with_edge

        return with_edge(self.saved.plan, self.case.asked or self.saved.outline)

    def _gaps(self) -> dict:
        if self.saved:
            return own_gaps(self.saved.plan, self.case.machine, self.toolkit.find_gaps)
        from ..edit.context import gaps_in_file, gaps_of

        return gaps_in_file(self.case.design) if self.case.kind == "board" else gaps_of(self.case.design)

    def _need(self, link) -> tuple[float, str]:
        net, a, b = link
        if not self.saved:
            from .boards import OwnBoard

            if self.case.kind != "board":
                return 0.0, ""
            if not hasattr(self, "_own"):
                self._own = OwnBoard(self.case.design, self.case.machine, None, self.toolkit).classes
            width = self._own.get(net, 0.0)
            return width, f"The net class of {net} asks for {width:g} mm" if width else ""
        plan, machine = self.saved.plan, self.case.machine
        stated = widths_for(plan, machine, assumed=False)
        if net not in stated:
            return 0.0, ""
        heavy = heavy_pins(plan, net)
        if (a.ref, a.pin) not in heavy or (b.ref, b.pin) not in heavy:
            return 0.0, ""
        return stated[net], f"{net} carries {net_amps(plan)[net]:g} A"

    # Ways out

    def _tries(self, placed: bool) -> dict[str, Iterator]:
        self.placed, suspects = placed, []
        for c in self.report.causes:
            suspects += [*c.refs, *(p.ref for p in (c.a, c.b) if p)]
        if self.case.kind == "board":
            from .boards import OwnBoard

            own = OwnBoard(self.case.design, self.case.machine, self.case.more, self.toolkit)
            return own.tries(suspects)
        if not self.saved:
            layer = f" or with {words.layers_text(self.case.more)}" if self.case.more else ""
            self.report.notes.append(
                "The circuit of this build was not saved, so nothing could be tried. "
                f"Build it again with a larger board{layer}"
            )
            return {}
        if self.case.more is None and self.case.machine.kind != "fab":
            self.report.notes.append(f"{self.case.machine.name} makes boards with one copper layer only")
        self.saved.plan = self._plan()
        self.bench = Bench(self.saved, self.case.note, self.case.design, self.case.machine,
                           self.case.more, suspects, placed)  # fmt: skip
        return self.bench.tries()

    def _try(self, tries: dict[str, Iterator]) -> None:
        pool = ProcessPoolExecutor(
            self.case.jobs, mp_context=multiprocessing.get_context("spawn"),
            initializer=_start, initargs=(self.case.model_dump_json(),),
        )  # fmt: skip
        self.best_size = float("inf")
        self.until = self.case.seconds
        running: dict[Future, object] = {}
        turn, open_ = 0, [c for c in self.report.causes if c.net]
        turns = CRAMPED if len(open_) >= MANY or self.report.causes[0].kind == "room" or not (
            self.report.causes[0].net or self.report.causes[0].refs) else TURNS  # fmt: skip
        try:
            while self.spent < self.until:
                while tries and len(running) < self.case.jobs:
                    way = turns[turn % len(turns)]
                    turn += 1
                    if way not in tries:
                        continue
                    found = (o for o in tries[way] if way != "larger" or o.grown < self.best_size)
                    if (one := next(found, None)) is None:
                        del tries[way]
                        continue
                    running[pool.submit(_work, one)] = one
                    self.report.tried[way] = self.report.tried.get(way, 0) + 1
                if not running:
                    break
                done, _ = wait(running, timeout=max(0.05, self.until - self.spent), return_when=FIRST_COMPLETED)
                for future in done:
                    self._take(running.pop(future), future, tries)
                if done:
                    self.tell()
        except BrokenProcessPool:
            self.report.notes.append("A search process ended by itself, so fewer changes were tried")
        finally:
            for process in list((pool._processes or {}).values()):
                process.terminate()
            pool.shutdown(wait=False, cancel_futures=True)
        if self.spent >= self.case.seconds:
            self.report.notes.append(f"The time limit of {self.case.seconds:g} s ended the search")

    def _take(self, one, future: Future, tries: dict[str, Iterator]) -> None:
        try:
            made, said, refused = future.result()
        except BrokenProcessPool:
            raise
        except Exception as exc:  # noqa: BLE001
            self.report.notes.append(f"One change could not be tried: {type(exc).__name__}"[:200])
            return
        self.report.refused += refused
        if made is None:
            return
        offer = self._offer(one, made, said)
        offers = self.report.offers
        same = next((o for o in offers if o.way == offer.way), None)
        if same and same.price <= offer.price:
            return
        if same:
            offers.remove(same)
        offers.append(offer)
        offers.sort(key=lambda o: o.price)
        self.keep(offer, made.model_copy(update={"id": offer.id}))
        if one.way == "larger":
            self.best_size = min(self.best_size, one.grown)
        elif not offer.links:
            tries.pop(one.way, None)
        if offer.price < words.PRICE["arrange"]:
            for way in ("swap", "arrange", "larger", "thinner", "layer"):
                tries.pop(way, None)
            self.until = min(self.until, self.spent + AFTER_CHEAP)
        elif len(offers) >= ENOUGH:
            self.until = min(self.until, self.spent + AFTER_CHEAP)

    def _offer(self, one, made: Candidate, thin: list[str]) -> Offer:
        case, old, new = self.case, self.case.design, made.design
        count = links(new)
        before = links(old) if old else 0
        costs, gives_up = [], [*getattr(one, "gives_up", ()), *thin]
        steps = moved(_corner(old), _corner(new)) if old and old.board else {}
        if one.way == "again":
            title = "Route it again" if case.kind == "build" else "Lay the open tracks, and those in their way again"
        elif one.way in ("move", "swap") and steps:
            if one.way == "swap" and len(steps) == 2:
                title = f"Exchange {' and '.join(steps)}"
            else:
                title = "; ".join(words.step(r, s) for r, s in list(steps.items())[:4])
        elif one.way == "arrange":
            title = "Place all parts anew on the same board"
        elif one.way == "larger":
            title = self._size(one, new, costs, gives_up)
            if steps and case.kind == "build" and len(steps) > 0:
                costs.append("the parts get new places")
        elif one.way == "thinner":
            title = "Use a thinner track"
        elif one.way == "layer":
            title = f"Use {words.layers_text(case.more)}"
            costs.append(f"{case.more.max_layers} copper layers instead of {case.machine.max_layers}")
            if case.asked_layers and case.asked_layers < case.more.max_layers:
                gives_up.append(f"you asked for {case.asked_layers}")
        else:
            title = "Route it again"
        if count:
            costs.append(words.links_text(count) + (f", {before} before" if before else ""))
        price = words.PRICE[one.way] + (words.HELD if getattr(one, "gives_up", ()) else 0) + words.LINK * max(0, count - before) + 0.4 * one.grown
        outline = getattr(one, "outline", None)
        return Offer(
            id=f"way-{one.id}", way=one.way, title=title, costs=costs, gives_up=gives_up, price=round(price, 2),
            links=count, refs=list(steps)[:12] if one.way in ("move", "swap") else [],
            outline=outline.model_dump(mode="json") if outline else None, layers=one.layers,
            after=round(self.spent, 1),
        )  # fmt: skip

    def _size(self, one, new: Design, costs: list[str], gives_up: list[str]) -> str:
        wide, high = size_of(new.board.outline[0])
        if self.case.kind == "build":
            was = size_of(_loop(self.bench.now))
        else:
            was = size_of(self.case.design.board.outline[0])
        more = [f"{d:.3g} mm {w}" for d, w in ((wide - was[0], "wider"), (high - was[1], "higher")) if d > 0.05]
        if self.case.asked and self.case.asked_edge and not self.placed:
            costs.append(" and ".join(more))
            gives_up.append(f"you asked for {self.case.asked_edge}")
            return f"Make the board {wide:.4g} x {high:.4g} mm"
        costs.append(f"{wide:.4g} x {high:.4g} mm instead of {was[0]:.4g} x {was[1]:.4g} mm")
        if self.case.asked_edge:
            gives_up.append(f"you asked for {self.case.asked_edge}")
        return f"Make the board {' and '.join(more)}"


def _loop(outline):
    from ...author.edge import loop_of

    return loop_of(outline)


def _corner(design: Design) -> Design:
    """The board with its top left corner at 0, 0, so that only moves within the board count."""
    if not design.board.outline:
        return design
    x, y = (min(p[k] for p in design.board.outline[0]) for k in (0, 1))
    parts = [
        p.model_copy(update={"placement": Placement(**p.placement.model_dump() | {
            "x": p.placement.x - x, "y": p.placement.y - y})}) if p.placement else p
        for p in design.parts
    ]  # fmt: skip
    pads = [p.model_copy(update={"x": p.x - x, "y": p.y - y}) for p in design.board.pads]
    board = design.board.model_copy(update={"pads": pads})
    return design.model_copy(update={"parts": parts, "board": board})
