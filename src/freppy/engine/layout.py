from __future__ import annotations

import asyncio
import shutil
from collections import Counter
from pathlib import Path

from ..ingest import NEEDS_REFILLING, NEEDS_REROUTING
from ..models import Design, Finding, Fix, Machine, Zone
from .changes import changes
from .context import Context
from .drc import export, export_and_check
from .fills import copy_design
from .findings import RANK, find, introduced, normalise
from .limits import board_limits
from .stubs import cut_stubs

MACHINE = "generic-fab"
EXPORTED = "exported board: "
ROUTE_SECONDS = 30
NEEDS_PLACEMENT = {
    "add_part": "a new part needs a place on the board",
    "remove_part": "removing a part changes its neighbours",
    "set_footprint": "a new footprint needs new pads",
}


class NotCarried(Exception):
    """The circuit repair could not be taken through to copper."""


def changed_nets(before: Design, after: Design) -> set[str]:
    moved = [(e, old) for e, old in changes(before, after) if e.op in ("connect", "disconnect")]
    nets = {net for edit, old in moved for net in (edit.net, old)}
    return {n for n in nets if n}


def moved_pins(before: Design, after: Design) -> dict[tuple[str, str], str | None]:
    """Pins that an edit put on another net, with the net they were on."""
    old = {(p.ref, pin.number): pin.net for p in before.parts for pin in p.pins}
    new = {(p.ref, pin.number): pin.net for p in after.parts for pin in p.pins}
    return {pin: net for pin, net in old.items() if pin in new and new[pin] != net}


def pending(design: Design) -> list[str]:
    """Copper work that an edit asked for and nobody has proven done."""
    return [w for w in design.warnings if w.startswith((NEEDS_REROUTING, NEEDS_REFILLING))]


def rip_up(design: Design, nets: set[str]) -> Design:
    """Drop the tracks and vias of these nets; zones stay, KiCad refills them."""
    board = design.board
    kept = {
        "tracks": [t for t in board.tracks if t.net not in nets],
        "vias": [v for v in board.vias if v.net not in nets],
    }
    return design.model_copy(update={"board": board.model_copy(update=kept)})


def _locked(design: Design, nets: set[str]) -> Counter[str]:
    copper = [*design.board.tracks, *design.board.vias, *design.board.zones]
    copper += design.board.pads
    return Counter(c.model_dump_json(exclude={"filled"}) for c in copper if c.net not in nets)


def _real(violations: Counter) -> int:
    """Violations of the board itself, without remarks about the footprint libraries."""
    return sum(n for key, n in violations.items() if key[1] != "info")


def _violation(f: Finding) -> tuple:
    # Item ids and positions differ between exports, so they are left out.
    places = sorted((str(loc.ref), str(loc.pin), str(loc.net)) for loc in f.locations)
    return f.rule, f.severity.value, f.title, tuple(places)


def _with_fills(design: Design, filled: Design) -> Design:
    zones, found = design.board.zones, filled.board.zones if filled.board else []

    def key(zone: Zone) -> tuple:
        return zone.net or "", sorted(zone.layers), zone.keepout

    if [key(z) for z in zones] != [key(z) for z in found]:
        raise NotCarried("the refilled zones do not match the board")
    fresh = [z.model_copy(update={"filled": f.filled}) for z, f in zip(zones, found, strict=True)]
    return design.model_copy(update={"board": design.board.model_copy(update={"zones": fresh})})


class Layout:
    """Carries accepted circuit repairs through to copper, judged by KiCad's own DRC."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.current: Design = ctx.design
        self.folder = ctx.store.dir / "board"
        self._baseline: Counter | None = None
        self._notes: list[str] = []

    async def carry(self, finding: Finding, fix: Fix, circuit: Design) -> str:
        """Update the copper for one repair and return what was proven, or raise NotCarried."""
        modules, base = self.ctx.modules, self.current
        for edit in fix.edits:
            if reason := NEEDS_PLACEMENT.get(edit.op):
                raise NotCarried(reason)
        lines = set(pending(base))
        copy = copy_design(base)
        design = await asyncio.to_thread(modules.apply_edits, copy, fix.edits)
        if design.parts != circuit.parts:
            raise NotCarried("an earlier repair is not in the layout yet")
        prefix = f"{NEEDS_REROUTING} net "
        nets = changed_nets(base, design)
        nets |= {w.removeprefix(prefix) for w in pending(design) if w.startswith(prefix)}
        if not nets and set(pending(design)) == lines:
            self.current = design
            return "no copper is affected"
        if not base.board.tracks:
            raise NotCarried("the board is not routed")

        machine = modules.get_machine(MACHINE)
        moved = moved_pins(base, design)
        local = cut_stubs(design, moved)
        # Local first: on a board with power planes, ripping up whole nets undoes good work.
        for opened in (local, rip_up(design, nets)):
            try:
                return await self._try(finding, base, opened, machine, nets)
            except NotCarried as exc:
                problem = exc
        raise problem

    async def _try(
        self, finding: Finding, base: Design, opened: Design, machine: Machine, nets: set[str]
    ) -> str:
        # An edit empties the zones, and the router must see which pins the planes still join.
        if opened.board.zones:
            opened = await asyncio.to_thread(self._refill, opened, machine)
        locked = _locked(opened, nets)
        limits = board_limits(base, self._project(), machine, nets)
        design = await self._reroute(opened, limits, nets)
        if _locked(design, nets) != locked:
            raise NotCarried("the router changed copper of other nets")
        await self._still_sound(finding, base, design)

        if self._baseline is None:
            self._baseline = await self._drc(self.ctx.design, machine, "original")
        after = await self._drc(design, machine, "repaired")
        design = await self._settle(design, nets)
        if new := after - self._baseline:
            titles = "; ".join(f"{key[2]} (x{n})" for key, n in list(new.items())[:5])
            raise NotCarried(f"KiCad DRC reports new problems: {titles}")
        notes = [EXPORTED + note for note in self._notes]
        kept = [w for w in design.warnings if not w.startswith(EXPORTED)]
        self.current = design.model_copy(update={"warnings": [*kept, *notes]})
        shutil.copyfile(self._board("repaired"), self.folder / "repaired.kicad_pcb")
        text = (
            f"rerouted {', '.join(sorted(nets))}; KiCad DRC shows nothing new from the repair "
            f"({_real(self._baseline)} before, {_real(after)} after)"
        )
        if library := after.total() - _real(after):
            own = sum(f.rule.startswith("drc_lib_") for f in self.ctx.run.findings)
            text += (
                f"; apart from that, it gives {library} footprint library warning{'s' if library != 1 else ''} on "
                f"our exports of both boards and {own} on your own file, because the export "
                "does not repeat every footprint exactly as in its library"
            )
        return text

    async def _settle(self, design: Design, nets: set[str]) -> Design:
        """Clear the notes of finished work, judged on the board that KiCad filled."""
        done = {f"{NEEDS_REROUTING} net {n}" for n in nets}
        if design.board.zones:
            filled = await asyncio.to_thread(self.ctx.modules.load, self._board("repaired"))
            design = _with_fills(design, filled)
            done |= {
                f"{NEEDS_REFILLING} {f'net {z.net}' if z.net else 'no net'}"
                for z in design.board.zones
            }
        links = await asyncio.to_thread(self.ctx.modules.unrouted, design)
        if missing := sorted({net for net, *_ in links if net in nets}):
            raise NotCarried(f"still not connected after routing: {', '.join(missing)}")
        design = design.model_copy(
            update={"warnings": [w for w in design.warnings if w not in done]}
        )
        if left := pending(design):
            raise NotCarried("; ".join(left))
        return design

    async def _reroute(self, design: Design, machine: Machine, nets: set[str]) -> Design:
        links = await asyncio.to_thread(self.ctx.modules.unrouted, design)
        broken = {net for net, *_ in links if net in nets}
        if not broken:
            return design
        route = self.ctx.modules.route
        result = await asyncio.to_thread(
            route, design, machine, nets=broken, timeout=ROUTE_SECONDS
        )
        if missing := sorted({net for net, *_ in result.unrouted if net in nets}):
            raise NotCarried(f"no legal route was found for {', '.join(missing)}")
        return result.design

    async def _still_sound(self, finding: Finding, base: Design, design: Design) -> None:
        run, facts = self.ctx.modules.run_checks, self.ctx.facts
        before, after = [
            normalise(await asyncio.to_thread(run, copy_design(d), facts), "check")
            for d in (base, design)
        ]
        if finding.origin == "check" and find(finding, after):
            raise NotCarried("the finding is back on the rerouted board")
        worse = [f for f in introduced(before, after) if RANK[f.severity] >= RANK[finding.severity]]
        if worse:
            raise NotCarried("the new copper causes: " + "; ".join(f.title for f in worse))

    def _board(self, name: str) -> Path:
        # One file name for both, because KiCad may repeat it in messages.
        return self.folder / name / "board.kicad_pcb"

    async def _drc(self, design: Design, machine: Machine, name: str) -> Counter:
        """Violations of a fresh export, so both boards carry the same exporter artefacts."""
        return await asyncio.to_thread(self._drc_sync, design, machine, name)

    def _refill(self, design: Design, machine: Machine) -> Design:
        path = self._board("opened")
        export(self.ctx.modules, design, path, machine, self._project())
        filled = self.ctx.modules.load(path)
        shutil.rmtree(path.parent)
        return _with_fills(design, filled)

    def _drc_sync(self, design: Design, machine: Machine, name: str) -> Counter:
        found, self._notes = export_and_check(
            self.ctx.modules, design, self._board(name), machine, self._project()
        )
        if gaps := [f"{f.title}: {f.detail}" for f in found if f.is_gap]:
            raise NotCarried("; ".join(gaps))
        return Counter(_violation(f) for f in found)

    def _project(self) -> Path | None:
        source = Path(self.ctx.design.source)
        is_file = self.ctx.design.format == "kicad" and source.suffix.startswith(".kicad_")
        return source if is_file else None
