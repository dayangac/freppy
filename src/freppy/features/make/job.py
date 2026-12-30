from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel

from ...frep import from_design
from ...machine import get_machine
from ...models import Design
from . import pictures
from .board import Frame, Work
from .paths import Job, Run, cut_out, drill, isolate
from .setup import SOURCES, USUAL, Setup
from .simulate import BadFile, Copper, Verdict, dangers, read_gcode, read_rml
from .uneven import Cuts, Level, Strip, down, higher, lower, sentences
from .write import SUFFIX, gcode, seconds, write

FORM = 5
KEEP = 30
CHECK = 0.02
Seen = tuple[Copper, float]
WIRE_LINK = "wire link"
SPECK = 0.1
CAUTION = (
    "Feeds, speeds and depths are starting values. Check them for your own machine, tool and "
    "material before you cut."
)


class File(BaseModel):
    name: str
    kind: Literal["picture", "path"]
    job: Literal["traces", "holes", "outline"]
    side: Literal["top", "bottom"]
    size: int
    tool: str = ""
    seconds: float | None = None
    compare: str = ""


class Place(BaseModel):
    """A gap that the tool cannot pass. `gap` is its narrowest width."""

    a: str
    b: str
    gap: float
    x: float
    y: float
    line: list[tuple[float, float]]


class Thin(BaseModel):
    net: str
    x1: float
    y1: float
    x2: float
    y2: float
    width: float
    left: float


class Reach(BaseModel):
    """One milled side. Counts are conductors, that is nets and pieces without a net.

    `joined`, `split` and `lost` come from a simulation that reads the file back. Nets must be cut
    free at the underside of the copper, damage counts at its surface. `bitten` is how deep the
    tool cuts into copper that should stay. `apart` was in pieces before milling."""

    layer: str
    side: Literal["top", "bottom"]
    width: float
    total: int
    ok: int
    joined: list[list[str]] = []
    split: list[str] = []
    lost: list[str] = []
    apart: list[str] = []
    places: list[Place] = []
    fits: float | None = None
    thin: list[Thin] = []
    limit: float
    bitten: float
    level: Level | None = None


class Shown(BaseModel):
    """The way of the tool in board coordinates, in the order of cutting, with z in mm."""

    job: Literal["traces", "holes", "outline"]
    side: Literal["top", "bottom"]
    width: float
    seconds: float
    runs: list[list[tuple[float, float, float]]]


class Made(BaseModel):
    id: str
    title: str
    setup: Setup
    size: tuple[float, float]
    margin: float
    frame: tuple[float, float, float, float]
    files: list[File]
    reach: list[Reach]
    shown: list[Shown]
    notes: list[str]
    steps: list[str]
    used: dict[str, float] = {}
    caution: str = CAUTION

    @property
    def clean(self) -> bool:
        return all(r.ok == r.total for r in self.reach)


def plan(work: Work, setup: Setup) -> list[Job]:
    """In the order of cutting. The second side comes last, after the board was turned over."""
    sides = _sides(work, setup)
    jobs = [isolate(work, sides[0], setup)]
    if work.board.drills:
        jobs.append(drill(work, setup))
    if work.board.outline:
        jobs.append(cut_out(work, setup))
    return jobs + [isolate(work, layer, setup) for layer in sides[1:]]


def _sides(work: Work, setup: Setup) -> list[str]:
    if not setup.sides:
        return list(work.sides)
    if wrong := [s for s in setup.sides if s not in work.sides]:
        raise ValueError(f"no copper to mill on {', '.join(wrong)}; use {', '.join(work.sides)}")
    return [s for s in work.sides if s in setup.sides]


def reach(
    work: Work, job: Job, setup: Setup, text: str, form: str, links=(), seen: Seen | None = None
) -> Reach:  # fmt: skip
    """What a simulation of the file `text` leaves of the copper."""
    moves = (read_gcode if form == "gcode" else read_rml)(text)
    frame, copper = work.frame, work.conductors[job.side]
    if wrong := dangers(moves, (frame.width, frame.height), setup.depth,
                        setup.fastest(job.tool)):  # fmt: skip
        raise BadFile(f"the tool path is unsafe and was thrown away: {'; '.join(wrong)}")
    islands, step = seen or see(work, job)
    cells = [_cells(frame.place(np.array(ends), job.mirrored), step, islands.mask.shape)
             for _, ends in links]  # fmt: skip
    cuts = Cuts(moves, job.tool, islands, step)
    laser = setup.place.kind == "laser"
    limit = get_machine(setup.place.profile).min_track
    thin = _thin(work, job, setup, limit)
    level = None if laser else _level(work, job, setup, cuts, thin, limit)
    under = cuts.under(setup.copper)
    verdict = islands.judge(under, cuts.left(0), cuts.mask(0), cells)
    return Reach(
        layer=job.side, side="bottom" if job.mirrored else "top",
        width=job.tool.width(setup.depth), total=verdict.total, ok=verdict.ok,
        joined=[[copper.names[i] for i in g] for g in verdict.joined],
        split=[copper.names[i] for i in verdict.split],
        lost=[copper.names[i] for i in verdict.gone],
        apart=[copper.names[i] for i in verdict.apart],
        places=_places(job, verdict), fits=_fits(job, verdict),
        thin=thin, limit=limit, bitten=round(verdict.bitten, 4), level=level,
    )  # fmt: skip


def see(work: Work, job: Job) -> Seen:
    """The copper of one side on the grid of the check, in machine coordinates."""
    frame, copper = work.frame, work.conductors[job.side]
    step = max(CHECK, math.sqrt(frame.width * frame.height / 36_000_000))
    wide, high = math.floor(frame.width / step), math.floor(frame.height / step)
    half = step / 2
    left = frame.x0 + (frame.width - wide * step if job.mirrored else 0) + half
    top = frame.y0 + frame.height - high * step + half
    box = left, top, left + (wide - 0.5) * step, top + (high - 0.5) * step
    seen = copper.sample(box, step)
    turn = (slice(None, None, -1), slice(None, None, -1 if job.mirrored else 1))
    return Copper(seen.near[turn], seen.who[turn], len(copper.names), step), step


def _level(
    work: Work, job: Job, setup: Setup, cuts: Cuts, thin: list[Thin], limit: float
) -> Level:  # fmt: skip
    names, frame = work.conductors[job.side].names, work.frame
    under = {(t.x1, t.y1, t.x2, t.y2, t.width) for t in thin}
    strips = []
    for item in work.conductors[job.side].tracks:
        t = item.node
        ends = frame.place(np.array([[t.x1, t.y1], [t.x2, t.y2]]), job.mirrored)
        strips.append(Strip(item.net or "", ends, t.width,
                            (t.x1, t.y1, t.x2, t.y2, t.width) in under))  # fmt: skip
    found = []
    # The higher board first: it says how wide a cut the simulation needs.
    high = higher(cuts, setup, work.thickness, strips, limit)
    for slip, who in (lower(cuts, setup.copper), high):
        if who:
            slip = slip.model_copy(update={"nets": [names[i] for i in who]})
        if slip.x is not None:
            ((x, y),) = frame.back(np.array([[slip.x, slip.y]]), job.mirrored).tolist()
            slip = slip.model_copy(update={"x": round(x, 3), "y": round(y, 3)})
        by = math.floor(slip.by * 10000 + 1e-6) / 10000
        found.append(slip.model_copy(update={"by": by}))
    level = Level(lower=found[0], higher=found[1])
    return level.model_copy(update={"text": sentences(level, setup, limit)})


def _advice(work: Work, setup: Setup, job: Job, now: Reach, links, seen: Seen, form: str) -> str:
    """What helps when the board is less flat than it must be. A depth is named only after it was
    simulated."""
    off, tool = setup.uneven, job.tool
    if off is None or now.level is None:
        return ""
    low, high = now.level.lower.by, now.level.higher.by
    if off <= min(low, high) + 1e-9:
        return ""
    out = [f"You expect up to {off:g} mm, more than this cut allows"]
    # Files round to 0.01 mm, so the next step is the first depth that goes through.
    need = max(setup.copper + off, setup.depth + off - low)
    depth = math.floor(need * 100 + 1e-6) / 100 + 0.01
    if off > low and depth <= min(setup.limits()["depth"][1], work.thickness / 2):
        tried = setup.model_copy(update={"depth": round(depth, 3), "uneven": None})
        other, same = work, tried.margin() == setup.margin()
        if not same:
            other = Work(work.board, Frame.around(work.board, tried.margin()), work.thickness)
        if tool.kind == "flat":
            # The way depends only on the width of the cut, which stays the same.
            runs = [Run(np.column_stack([r.points[:, :2], np.full(len(r.points), -tried.depth)]))
                    for r in job.runs]  # fmt: skip
            path = replace(job, runs=tuple(runs))
        else:
            path = isolate(other, job.side, tried)
        text = (write if setup.place.writes else gcode)(path, tried, "trial")
        then = reach(other, path, tried, text, form, links, seen if same else None)
        room = min(then.level.lower.by, then.level.higher.by)
        whole = then.ok >= now.ok and len(then.thin) <= len(now.thin)
        cost = "is no wider"
        if tool.kind == "vbit":
            cost = f"is {then.width:.2f} mm wide instead of {now.width:.2f} mm"
        if whole and room >= off - 1e-9:
            out.append(
                f"A trace depth of {depth:.2f} mm is enough in the simulation, the cut {cost}"
            )
        elif tool.kind == "vbit":
            fault = f"the copper may lie only {down(then.level.higher.by)} mm higher"
            if then.ok < now.ok:
                fault = f"only {then.ok} of {then.total} nets come out right"
            elif len(then.thin) > len(now.thin):
                fault = f"{len(then.thin)} tracks are under {now.limit:g} mm, now {len(now.thin)}"
            out.append(f"A trace depth of {depth:.2f} mm does not help: the cut {cost} and {fault}")
    out.append("The program that sends the file can probe the surface and correct the depth")
    return ". ".join(out)


def _cells(points: np.ndarray, step: float, shape: tuple[int, int]) -> list[tuple[int, int]]:
    column, row = np.floor(points / step).astype(int).T
    return list(zip(np.clip(row, 0, shape[0] - 1).tolist(),
                    np.clip(column, 0, shape[1] - 1).tolist(), strict=True))  # fmt: skip


def wire_links(design: Design) -> list[tuple[str, list[tuple[float, float]]]]:
    """Parts that are a piece of wire between two pads of one net."""
    found = []
    for part in design.parts:
        if part.value != WIRE_LINK:
            continue
        pads = [p for p in design.board.pads if p.ref == part.ref]
        if len(pads) == 2 and pads[0].net and pads[0].net == pads[1].net:
            found.append((part.ref, [(p.x, p.y) for p in pads]))
    return found


def _places(job: Job, verdict: Verdict) -> list[Place]:
    together = [set(g) for g in verdict.joined]
    found = [t for t in job.tight if any(set(t.owners) <= g for g in together)]
    return [
        Place(a=t.a, b=t.b, gap=round(t.gap, 4), x=t.x, y=t.y, line=list(t.points))
        for t in sorted(found, key=lambda t: t.gap)
    ]


def _fits(job: Job, verdict: Verdict) -> float | None:
    """The widest cut that passes every gap that is blocked now."""
    together = [set(g) for g in verdict.joined]
    gaps = [t.gap for t in job.tight if any(set(t.owners) <= g for g in together)]
    return math.floor(min(gaps) * 1000 + 0.01) / 1000 if gaps and min(gaps) > 0.05 else None


def _thin(work: Work, job: Job, setup: Setup, limit: float) -> list[Thin]:
    """Tracks that are left narrower than `limit`, because of the design or of the bite."""
    radius = job.tool.width(setup.depth) / 2
    fits = radius - setup.bite
    spots = [(g.points[(g.room >= fits) & (g.room < radius - 0.006)],
              radius - g.room[(g.room >= fits) & (g.room < radius - 0.006)]) for g in job.gaps]  # fmt: skip
    points = np.vstack([p for p, _ in spots]) if spots else np.empty((0, 2))
    bites = np.concatenate([b for _, b in spots]) if spots else np.empty(0)
    found = []
    for item in work.conductors[job.side].tracks:
        t = item.node
        left = t.width
        if len(points):
            close = item.node.distance(points[:, 0], points[:, 1]) <= radius - bites + 0.005
            cross = (t.x2 - t.x1) * (points[:, 1] - t.y1) - (t.y2 - t.y1) * (points[:, 0] - t.x1)
            for side in (cross > 0, cross <= 0):
                left -= float(bites[close & side].max(initial=0))
        if left < limit - 1e-3:
            found.append(Thin(net=item.net or "", x1=t.x1, y1=t.y1, x2=t.x2, y2=t.y2,
                              width=t.width, left=round(max(left, 0), 4)))  # fmt: skip
    return sorted(found, key=lambda t: t.left)


def flatness(r: Reach) -> list[str]:
    if not r.level:
        return []
    lines = [f"  {t}" for t in r.level.text]
    return lines + ([f"  WARNING, not flat enough: {r.level.warning}"] if r.level.warning else [])


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", text).strip("-_")[:40] or "board"


def make(design: Design, setup: Setup, folder: Path) -> Made:
    """All files for one board in a new folder below `folder`. The same request is made once."""
    key = json.dumps([FORM, design.model_dump(mode="json"), setup.model_dump()], sort_keys=True)
    name = hashlib.sha256(key.encode()).hexdigest()[:16]
    target = folder / name
    if (target / "made.json").is_file():
        os.utime(target)
        return Made.model_validate_json((target / "made.json").read_bytes())
    made, files = build(design, setup, name)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix="new-") as tmp:
        for file, data in files.items():
            (Path(tmp) / file).write_bytes(data)
        (Path(tmp) / "made.json").write_text(made.model_dump_json())
        fresh = folder / f"{Path(tmp).name}-done"
        shutil.copytree(tmp, fresh)
    try:
        fresh.rename(target)
    except OSError:
        shutil.rmtree(fresh, ignore_errors=True)
    old = sorted((p for p in folder.iterdir() if re.fullmatch(r"[0-9a-f]{16}", p.name)),
                 key=lambda p: p.stat().st_mtime, reverse=True)  # fmt: skip
    for path in old[KEEP:]:
        shutil.rmtree(path, ignore_errors=True)
    return made


def build(design: Design, setup: Setup, name: str = "") -> tuple[Made, dict[str, bytes]]:
    if design.board is None:
        raise ValueError("this design has no board yet, only a circuit")
    design, specks = _without_specks(design)
    board = from_design(design)
    if not board.copper:
        raise ValueError("this board has no copper yet")
    margin = setup.margin()
    work = Work(board, Frame.around(board, margin), board_thickness(design, setup))
    _fits_machine(work, setup)
    jobs = plan(work, setup)
    stem, place = safe_name(design.name), setup.place
    files: list[File] = []
    data: dict[str, bytes] = {}
    checks, notes, shown = [], list(_warnings(design, work, setup)), []
    links = wire_links(design)
    if specks:
        notes.append(f"{specks} speck{'s' * (specks > 1)} on the edge layer left out")

    def keep(kind, job: Job, body: bytes, suffix: str, **more) -> None:
        title = f"{stem}-{job.name}{suffix}"
        side = "bottom" if job.mirrored else "top"
        data[title] = body
        files.append(File(name=title, kind=kind, job=job.kind, side=side, size=len(body), **more))

    for job in jobs:
        image = {
            "traces": lambda j=job: pictures.traces(work, j.side, setup.dpi),
            "holes": lambda: pictures.holes(work, setup.dpi),
            "outline": lambda: pictures.outline(work, setup.dpi),
        }[job.kind]()
        keep("picture", job, pictures.png(image, setup.dpi), ".png",
             compare=_compare(job, setup, work, image.shape))  # fmt: skip
    for job in jobs:
        form = place.writes or "gcode"
        text = write(job, setup, design.name) if place.writes else gcode(job, setup, design.name)
        deepest = setup.depth if job.kind == "traces" else work.thickness + setup.below
        if job.kind == "traces":
            seen = see(work, job)
            found = reach(work, job, setup, text, form, links, seen)
            if warning := _advice(work, setup, job, found, links, seen, form):
                found.level.warning = warning
            checks.append(found)
        else:
            moves = (read_gcode if form == "gcode" else read_rml)(text)
            size = work.frame.width, work.frame.height
            if job.runs and (wrong := dangers(moves, size, deepest, setup.fastest(job.tool))):
                raise BadFile(f"the tool path is unsafe and was thrown away: {'; '.join(wrong)}")
        notes += job.notes
        if not place.writes or not job.runs:
            continue
        took = float(seconds(job, setup))
        keep("path", job, text.encode("ascii"), SUFFIX[form], tool=job.tool.name, seconds=took)
        back = [work.frame.back(run.points[:, :2], job.mirrored) for run in job.runs]
        shown.append(Shown(
            job=job.kind, side="bottom" if job.mirrored else "top", seconds=took,
            width=job.tool.width(setup.depth),
            runs=[[(round(float(x), 3), round(float(y), 3), round(float(z), 3))
                   for (x, y), z in zip(b, run.points[:, 2], strict=True)]
                  for b, run in zip(back, job.runs, strict=True)],
        ))  # fmt: skip
    if work.single and (open_ := [n for r in checks for n in r.apart]):
        notes.append(
            f"The design itself leaves {len(open_)} net{'s' * (len(open_) > 1)} in pieces: {', '.join(open_[:8])}"
        )
    f = work.frame
    made = Made(
        id=name, title=design.name, setup=setup, margin=margin,
        size=(round(f.width, 3), round(f.height, 3)), frame=(f.x0, f.y0, f.width, f.height),
        used=_used(setup, work), files=files, reach=checks, shown=shown, notes=list(dict.fromkeys(notes)),
        steps=_steps(jobs, setup, work, checks) + _solder(work, links, jobs[0].mirrored),
    )  # fmt: skip
    data[f"{stem}-steps.txt"] = _sheet(made).encode()
    return made, data


def _compare(job: Job, setup: Setup, work: Work, shape: tuple[int, int]) -> str:
    """What mods must show, because its presets can be wrong. The size is as mods computes it."""
    high, wide = (25.4 * n / setup.dpi for n in shape)
    size = f"picture {wide:.2f} x {high:.2f} mm"
    if setup.place.kind == "laser":
        return size
    if job.kind == "traces":
        return f"tool {job.tool.width(setup.depth):.3f} mm, depth {setup.depth:.3f} mm, {size}"
    each = setup.step(job.kind)
    deepest = work.thickness + setup.below
    return (
        f"tool {job.tool.diameter:.3f} mm, depth {each:.3f} mm for each pass, "
        f"{deepest:.2f} mm in all, {size}"
    )


def board_thickness(design: Design, setup: Setup) -> float:
    """The file is only believed if it names a usual thickness, because cuts go as deep as that."""
    if setup.thickness is not None:
        return setup.thickness
    found, (low, high) = design.board.thickness, USUAL
    if low <= found <= high:
        return found
    if setup.place.kind == "laser":
        return 1.6
    raise ValueError(
        f"the file says the board is {found:g} mm thick, but boards are usually {low:g} to "
        f"{high:g} mm. Measure it and set the board thickness yourself (--thickness)"
    )


def _fits_machine(work: Work, setup: Setup) -> None:
    f, place, tool = work.frame, setup.place, setup.cut_tool
    if place.kind == "laser":
        return
    if place.size and (f.width > place.size[0] or f.height > place.size[1]):
        raise ValueError(
            f"the job is {f.width:.0f} x {f.height:.0f} mm, but the {place.title} reaches only "
            f"{place.size[0]:.0f} x {place.size[1]:.0f} mm"
        )
    if setup.depth > work.thickness / 2:
        raise ValueError(
            f"the traces would be cut {setup.depth:g} mm deep, more than half of the "
            f"{work.thickness:g} mm board"
        )
    deep = work.thickness + setup.below
    if (work.board.drills or work.board.outline) and deep > tool.reach + 1e-9:
        raise ValueError(
            f"holes and outline are {deep:.2f} mm deep, but the cutter ({tool.name}) cuts only "
            f"{tool.reach:.2f} mm. Take a longer cutter, or set its cutting length if you know it "
            "(--cutter-length)"
        )
    travel = setup.travel or place.travel
    if deep + setup.lift > travel:
        raise ValueError(
            f"cut and lift need {deep + setup.lift:.1f} mm up and down, but the machine moves only "
            f"{travel:.1f} mm"
        )


def _without_specks(design: Design) -> tuple[Design, int]:
    """Edge loops too small to be cut are drawing leftovers, and would stretch the job."""
    rings = design.board.outline
    real = [r for r in rings if len(r) and np.ptp(np.array(r), axis=0).max() >= SPECK]
    if len(real) == len(rings):
        return design, 0
    board = design.board.model_copy(update={"outline": real})
    return design.model_copy(update={"board": board}), len(rings) - len(real)


def _warnings(design: Design, work: Work, setup: Setup):
    yield from (f"Not in the files: {w}" for w in design.warnings if "copper" in w)
    yield from (f"Not in the files: {s}" for s in work.board.skipped)
    if any(not z.filled for z in work.board.zones):
        yield (
            "A zone has no saved fill, so its copper is missing here. Fill the zones in your CAD "
            "tool and save the board"
        )
    if work.board.outline is None:
        yield "The board has no closed outline, so nothing cuts it out"
    if len(work.board.layers) > 2 and any(
        layer in work.board.layers[1:-1] and c.kind not in ("pad", "via")
        for c in work.board.copper for layer in c.layers
    ):  # fmt: skip
        yield "Copper on inner layers cannot be made on this machine and is left out"
    if len(work.sides) == 2:
        yield "Two sides are a trial: nothing checks that the turned board lies in the right place"
        count = sum(d.plated for d in work.board.drills)
        if count:
            yield (
                f"Milled holes have no copper inside. {count} plated holes and vias join layers "
                "only with a wire or rivet that is soldered on both sides"
            )


def _steps(jobs: list[Job], setup: Setup, work: Work, checks: list[Reach]) -> list[str]:
    laser = setup.place.kind == "laser"
    out = [
        "Fix the copper clad flat, with waste material below it.",
        *(
            []
            if laser
            else [
                (
                    f"Measure the board. The cuts are made for one that is {work.thickness:.2f} mm thick and "
                    f"go {work.thickness + setup.below:.2f} mm deep."
                )
            ]
        ),
        "Set X and Y zero at the lower left corner of the job. Never change them until the end.",
    ]
    if levels := [r.level for r in checks if r.level]:
        low, high = (min(getattr(v, k).by for v in levels) for k in ("lower", "higher"))
        out.insert(1, f"Check how flat it lies: the copper may be at most {down(low)} mm lower and "
                      f"{down(high)} mm higher than where you set Z zero. mods and freppy do not "
                      "probe the surface.")  # fmt: skip
    tool = None
    for n, job in enumerate(jobs):
        if n and job.kind == "traces":
            out.append(
                "Turn the board over sideways, left to right, into the same place. Keep X and Y zero."
            )
            tool = None
        if laser:
            out.append(f"Run {job.name}.")
            continue
        if job.tool != tool:
            out.append(f"Put in {job.tool.name}. Set Z zero where the tip touches the copper.")
            tool = job.tool
        out.append(f"Run {job.name}.")
    return out


def _solder(work: Work, links, mirrored: bool) -> list[str]:
    if not links:
        return []
    places = []
    for ref, ends in links:
        (ax, ay), (bx, by) = work.frame.place(np.array(ends), mirrored)
        places.append(f"{ref} from {ax:.2f}, {ay:.2f} to {bx:.2f}, {by:.2f}")
    many = f"{len(links)} wire link{'s' * (len(links) > 1)}"
    return [
        (
            f"Solder in {many}: {'; '.join(places)}. Places are in mm from the lower left corner of "
            "the job, seen from the first milled side."
        )
    ]


def _used(setup: Setup, work: Work) -> dict[str, float]:
    """The starting values that stand for the settings left open."""
    tool = setup.trace_tool
    return {
        "hole_step": setup.step("holes"), "cut_step": setup.step("outline"),
        "feed": setup.speed("feed", tool), "plunge": setup.speed("plunge", tool),
        "thickness": work.thickness, "length": setup.cut_tool.reach,
    }  # fmt: skip


def _sheet(made: Made) -> str:
    s = made.setup
    lines = [made.title, "", CAUTION, "", f"Machine: {s.place.title}",
             f"Job: {made.size[0]} x {made.size[1]} mm, zero at the lower left corner", ""]  # fmt: skip
    lines += [f"{n}. {step}" for n, step in enumerate(made.steps, 1)]
    lines += ["", "Compare in mods before you calculate, its presets can be wrong:"]
    lines += [f"- {f.name}: {f.compare}" for f in made.files if f.compare]
    lines += ["", "Check:"]
    for r in made.reach:
        lines.append(f"- {r.side}: {r.ok} of {r.total} nets are separate and whole")
        lines += [f"  stay joined: {', '.join(g)}" for g in r.joined]
        lines += [f"  gap of {p.gap:.3f} mm between {p.a} and {p.b} at {p.x:.2f}, {p.y:.2f}"
                  for p in r.places]  # fmt: skip
        lines += [f"  track of {t.net} is left {t.left:.3f} mm wide" for t in r.thin]
        lines += flatness(r)
    lines += [f"- {n}" for n in made.notes]
    lines += ["", "Where the starting values come from:"]
    lines += [f"- tool {s.trace_tool.name}: {s.trace_tool.source or 'your own'}",
              f"- cutter {s.cut_tool.name}: {s.cut_tool.source or 'your own'}"]  # fmt: skip
    if s.place.source:
        lines.append(f"- {s.place.source}")
    lines += [f"- {k}: {v}" for k, v in SOURCES.items() if k != "laser" or s.place.kind == k]
    return re.sub(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]", " ", "\n".join(lines)) + "\n"
