from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import random
import re
import subprocess
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from multiprocessing import get_context, parent_process
from pathlib import Path

import numpy as np

from bench.sexp import Node, edit, parse, quote
from freppy.frep import BoardProgram, Polygon, solve_report
from freppy.frep.program import _crosses_itself, _touching
from freppy.frep.solve import _Task
from freppy.ingest import kicad_environment
from freppy.ingest.kicad_board import read_board
from freppy.ingest.kicad_cli import find_kicad_cli
from freppy.parts.kicad import parse_footprint

RULES = """The rules of docs/PLAN.md and bench/PLACEMENT.md, and what they leave open:
- Every footprint that `bench.placement` moved to the grid beside the board is movable. All
  others with a pad are fixed. Footprints without a pad are drawings and are left out.
- KiCad judges the given file with footprints placed. Drawings and text on copper layers are
  removed for every method. At full size the outline is not redrawn; a smaller
  outline is drawn as straight segments.
- An error is ignored when all its items belong to one footprint or to fixed footprints. An
  error against the board edge counts when a movable footprint is part of it. The pads and the
  courtyard of a movable footprint must also lie inside the outline.
- Fixed parts keep their gap to the nearest side of the outline's bounding box when it shrinks,
  and their relative position along that side.
- A method that crashes fails that attempt. A board that cannot be read fails for all methods.
- KiCad gets three tries on a placement. If it fails each time, the attempt counts as a crash.
- Every finished attempt is stored beside --out at once. The same command continues a run that was
  interrupted, and refuses if a file or a setting has changed.
"""
METHODS = ("shapes", "boxes", "anneal")
# Keeps our part names apart from pads and nets called F1 in KiCad's messages.
MARK = "freppy_"
STEP = 0.95
FLOOR = 0.1
# KiCad's defaults, which apply because the boards come without a project file. The clearance is
# the one between copper and holes, the larger of the two.
CLEARANCE, EDGE, SPACING = 0.25, 0.5, 0.01
ROOT = Path(__file__).parents[2]
CONNECTOR = re.compile(r"(?:J|P|CN|X|USB)\d")
PLACEMENT = {
    "courtyards_overlap", "clearance", "shorting_items", "copper_edge_clearance",
    "hole_clearance", "hole_to_hole", "solder_mask_bridge", "npth_inside_courtyard",
    "pth_inside_courtyard",
}  # fmt: skip
DROPPED = {
    "segment", "arc", "via", "zone", "dimension", "group", "target", "image", "table", "generated",
}  # fmt: skip


@dataclass
class Case:
    name: str
    text: str
    program: dict
    fixed: list[str]
    angle: dict[str, float] = field(default_factory=dict)


def _reference(node: Node) -> tuple[str, Node | None]:
    for prop in node.children("property"):
        if prop.value(1) == "Reference":
            return prop.value(2), prop
    for text in node.children("fp_text"):
        if text.value(1) == "reference":
            return text.value(2), text
    return "", None


def _on(node: Node, *layers: str) -> bool:
    layer = node.child("layer")
    return bool(layer) and any(layer.value(1).endswith(name) for name in layers)


def _loops(text: str, root: Node, ignore: list[Node]) -> list[list[tuple[float, float]]]:
    """The outline and the cutouts inside it, without edges drawn in movable footprints."""
    drawn = [i for f in ignore for i in f.children() if _on(i, "Edge.Cuts")]
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "outline.kicad_pcb"
        path.write_text(edit(text, [(i.start, i.end, "") for i in drawn]))
        loops = [loop for loop in read_board(path)[0].outline if len(loop) > 2]
    if not loops:
        raise ValueError("no closed outline")
    loops.sort(key=lambda loop: -_area(loop))
    outer = Polygon((tuple(map(tuple, loops[0])),))
    inside = [c for c in loops[1:] if outer.contains(*np.array(c).T).all()]
    apart = [
        c for k, c in enumerate(inside)
        if not any(Polygon((tuple(map(tuple, b)),)).contains(*c[0]) for b in inside[:k])
    ]  # fmt: skip
    return [loops[0], *_cutouts(loops[0], apart)]


def _area(loop) -> float:
    x, y = np.array(loop, dtype=float).T
    return abs(float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))) / 2


def _simple(yard: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """A courtyard drawn across itself is replaced by its bounding box."""
    if not yard or not _crosses_itself(yard):
        return yard
    (x0, y0), (x1, y1) = np.min(yard, axis=0).tolist(), np.max(yard, axis=0).tolist()
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _cutouts(outer, loops) -> list:
    """Cutouts the solver can take: apart from the outline and from each other."""
    kept = []
    for loop in loops:
        if not _touching([tuple(map(tuple, c)) for c in (outer, *kept, loop)]):
            kept.append(loop)
    return kept


def _right(root: Node) -> float:
    spots = [
        xy.numbers()[0]
        for item in root.children()
        if item.tag.startswith("gr_") and _on(item, "Edge.Cuts")
        for xy in item.walk("start", "end", "mid", "xy")
    ]
    return max(spots, default=0.0)


def read_case(name: str, path: Path) -> Case:
    text = path.read_text(encoding="utf-8", errors="replace")
    root = parse(text)
    beside = _right(root) + 45
    nodes = list(root.children("footprint", "module"))
    known = [_reference(f)[0] for f in nodes]
    movable = [
        bool(ref) and not CONNECTOR.match(ref) and f.child("at").numbers()[0] > beside
        for f, ref in zip(nodes, known, strict=True)
    ]
    outline = _loops(text, root, [f for f, m in zip(nodes, movable, strict=True) if m])
    parts, fixed, constraints, nets, angles = [], [], [], {}, {}
    for n, node in enumerate(nodes):
        shape = parse_footprint(text[node.start : node.end], "part", "board")
        given = list(node.children("pad"))
        if len(given) != len(shape.pads):
            given = [q for q in given if min(q.child("size").numbers()) > 0]
        if len(given) != len(shape.pads):
            raise ValueError(f"footprint {n}: {len(shape.pads)} of {len(given)} pads were read")
        ref = f"F{n}"
        at = node.child("at").numbers()
        x, y, turn = (*at, 0.0)[:3]
        back = node.child("layer").value(1) == "B.Cu"
        flip = -1 if back else 1
        specs = []
        for k, (pad, source) in enumerate(zip(shape.pads, given, strict=True)):
            if not pad.drill and not any(x.endswith(".Cu") for x in pad.layers):
                continue
            own = [
                c.numbers()[0] for c in (source.child("clearance"), node.child("clearance")) if c
            ]
            # A pad with a larger clearance of its own is modelled as a larger pad.
            more = max([own[0] - CLEARANCE, 0] if own else [0])
            local = (pad.rotation - turn) % 360
            specs.append({
                "pin": str(k), "x": pad.x, "y": flip * pad.y,
                "width": pad.width + 2 * more, "height": pad.height + 2 * more,
                "rotation": -local if back else local, "shape": pad.shape,
                "corner": pad.corner + more, "drill": pad.drill, "drill_height": pad.drill_height,
                "drill_offset": (pad.drill_offset[0], flip * pad.drill_offset[1]),
                "plated": pad.plated,
                "polygons": [[(px, flip * py) for px, py in loop] for loop in pad.polygons],
            })  # fmt: skip
            net = source.child("net")
            if net and net.value(-1):
                nets.setdefault(net.value(-1), []).append(f"{ref}.{k}")
        if not specs:
            continue
        guessed = any("no courtyard" in w for w in shape.warnings)
        yard = [] if guessed else [(px, flip * py) for px, py in shape.courtyard]
        parts.append({"ref": ref, "pads": specs, "courtyard": _simple(yard)})
        angles[ref] = turn
        if not movable[n]:
            fixed.append(ref)
            constraints.append({"kind": "fixed", "part": ref, "x": x, "y": y, "rotation": turn})
        if back:
            constraints.append({"kind": "side", "part": ref, "side": "bottom"})
    program = {
        "name": name, "outline": outline[0], "cutouts": outline[1:], "parts": parts,
        "nets": {k: v for k, v in nets.items() if len(v) > 1}, "constraints": constraints,
        "clearance": CLEARANCE, "edge_clearance": EDGE, "spacing": SPACING, "grid": 0.05,
    }  # fmt: skip
    return Case(name, text, program, fixed, angles)


def shrink(case: Case, area: float) -> BoardProgram:
    """The same board with its outline scaled to a share of its area."""
    data = json.loads(json.dumps(case.program))
    scale = math.sqrt(area)
    points = np.array(data["outline"])
    low, high = points.min(axis=0), points.max(axis=0)
    for key in ("outline", "cutouts"):
        loops = [data[key]] if key == "outline" else data[key]
        moved = [(low + (np.array(loop) - low) * scale).tolist() for loop in loops]
        data[key] = moved[0] if key == "outline" else moved
    if area != 1:
        task = _Task(BoardProgram.model_validate(case.program), boxes=True)
        for c in data["constraints"]:
            if c["kind"] != "fixed":
                continue
            i = task.index[c["part"]]
            b = task._place(task.home[i], task.body[i]).bounds()
            gaps = [b[0] - low[0], b[1] - low[1], high[0] - b[2], high[1] - b[3]]
            side = int(np.argmin(gaps))
            for axis, key in enumerate("xy"):
                size, new = (high - low)[axis], (high - low)[axis] * scale
                wide = b[axis + 2] - b[axis]
                if side == axis:
                    target = gaps[axis]
                elif side == axis + 2:
                    target = new - wide - gaps[axis + 2]
                else:
                    target = gaps[axis] * (new - wide) / (size - wide) if size > wide else 0.0
                c[key] += target - gaps[axis]
    return BoardProgram.model_validate(data)


def fixed_clashes(program: BoardProgram) -> int:
    task = _Task(program)
    return sum(task.stuck(f) and f.kind == "overlap" for f in task.faults(task.home))


def write_board(case: Case, program: BoardProgram, design, path: Path, whole: bool) -> None:
    """The given file with footprints placed; `whole` keeps the outline as it was drawn."""
    root = parse(case.text)
    at = {p.ref: p.placement for p in design.parts}
    fixed = set(case.fixed)
    changes = []
    n = -1
    for item in root.children():
        if item.tag in ("footprint", "module"):
            n += 1
            ref = f"F{n}"
            if ref in at:
                changes += _move(item, ref, at[ref], case.angle[ref], whole and ref in fixed)
            elif not whole or not any(_on(i, "Edge.Cuts") for i in item.children()):
                changes.append((item.start, item.end, ""))
        elif item.tag in DROPPED or (
            item.tag.startswith("gr_")
            and (_on(item, ".Cu") or not whole and _on(item, "Edge.Cuts"))
        ):
            changes.append((item.start, item.end, ""))
    if not whole:
        lines = [
            f"(gr_line (start {x1:.6f} {y1:.6f}) (end {x2:.6f} {y2:.6f}) "
            '(stroke (width 0.05) (type default)) (layer "Edge.Cuts"))'
            for loop in design.board.outline
            for (x1, y1), (x2, y2) in zip(loop, [*loop[1:], loop[0]], strict=True)
        ]
        changes.append((root.end - 1, root.end - 1, "\n".join(lines) + "\n"))
    path.write_text(edit(case.text, changes))


def _move(node: Node, ref: str, at, old: float, edges: bool) -> list[tuple[int, int, str]]:
    changes = []
    spot = node.child("at")
    changes.append((spot.start, spot.end, f"(at {at.x:.6f} {at.y:.6f} {at.rotation:.6f})"))
    _, holder = _reference(node)
    if holder:
        atom = holder.atoms()[2]
        changes.append((atom.start, atom.end, quote(MARK + ref)))
    else:
        name = f'(fp_text reference "{MARK}{ref}" (at 0 0) (layer "F.SilkS"))'
        changes.append((node.end - 1, node.end - 1, name))
    for item in node.children():
        if item.tag == "pad":
            place = item.child("at")
            x, y, turn = (*place.numbers(), 0.0)[:3]
            turn = (turn + at.rotation - old) % 360
            changes.append((place.start, place.end, f"(at {x} {y} {turn:.6f})"))
        elif item.tag == "zone" or (
            item.tag.startswith("fp_")
            and (_on(item, ".Cu") or not edges and _on(item, "Edge.Cuts"))
        ):
            changes.append((item.start, item.end, ""))
    return changes


def judge(case: Case, program: BoardProgram, design, folder: Path, whole: bool) -> list[str]:
    """KiCad's placement errors that a movable part could have avoided."""
    board, report = folder / "b.kicad_pcb", folder / "drc.json"
    write_board(case, program, design, board, whole)
    report.unlink(missing_ok=True)
    with kicad_environment() as env:
        done = subprocess.run(
            [find_kicad_cli(), "pcb", "drc", "--format", "json", "--severity-error", "-o", report, board],
            capture_output=True, text=True, timeout=300, check=False, env=env,
        )  # fmt: skip
    if not report.exists():
        raise RuntimeError(f"kicad-cli failed on {case.name}: {done.stderr[-300:]}")
    fixed = set(case.fixed)
    faults = []
    for v in json.loads(report.read_text())["violations"]:
        if v["type"] not in PLACEMENT:
            continue
        text = [i["description"] for i in v["items"]]
        refs = {r for t in text for r in re.findall(rf"\b{MARK}(F\d+)\b", t)}
        edge = v["type"] == "copper_edge_clearance"
        if refs <= fixed or (len(refs) == 1 and not edge):
            continue
        faults.append(f"{v['type']}: {', '.join(sorted(refs))}")
    return faults + _outside(program, design, fixed)


def _outside(program: BoardProgram, design, fixed: set[str]) -> list[str]:
    """Movable footprints beyond the outline, about which KiCad says nothing."""
    outline = Polygon(tuple(tuple(map(tuple, loop)) for loop in design.board.outline))
    yards = {p.ref: p.courtyard for p in program.parts}
    faults = []
    for part in design.parts:
        if part.ref in fixed:
            continue
        at = part.placement
        spots = [(p.x, p.y) for p in design.board.pads if p.ref == part.ref]
        c, s = math.cos(math.radians(at.rotation)), math.sin(math.radians(at.rotation))
        flip = -1 if at.side == "bottom" else 1
        spots += [
            (at.x + c * x + s * flip * y, at.y - s * x + c * flip * y) for x, y in yards[part.ref]
        ]
        if (outline.distance(*np.array(spots).T) > 0.01).any():
            faults.append(f"outside: {part.ref}")
    return faults


def attempt(case: Case, area: float, method: str, seed: int, seconds: float) -> dict:
    program = shrink(case, area)
    row = {"board": case.name, "area": round(area, 4), "method": method, "seed": seed}
    began, clock = time.thread_time(), time.perf_counter()
    try:
        r = solve_report(program, method=method, seed=seed, seconds=seconds)
    except Exception as e:  # noqa: BLE001
        return row | {"legal": False, "claimed": False, "crash": repr(e)[:300], "faults": []}
    took, wall = time.thread_time() - began, time.perf_counter() - clock
    for left in (2, 1, 0):
        try:
            with tempfile.TemporaryDirectory() as folder:
                faults = judge(case, program, r.design, Path(folder), area == 1)
            break
        except Exception as e:  # noqa: BLE001
            if not left:
                crash = {"legal": False, "claimed": False, "crash": repr(e)[:300], "faults": []}
                return row | crash | {"seconds": round(took, 2)}
    task = _Task(program)
    mine = [f for f in r.violations if not task.stuck(f)]
    return row | {
        "legal": not faults, "claimed": not mine, "seconds": round(took, 2),
        "wall_seconds": round(wall, 2), "wirelength": r.wirelength, "faults": faults[:5],
        "own": [f.message for f in mine[:3]],
    }  # fmt: skip


class Journal:
    """The folder of finished attempts of one run, held by one process at a time."""

    def __init__(self, folder: Path, identity: dict):
        self.folder, self.identity = folder, json.loads(json.dumps(identity))

    def __enter__(self) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = (self.folder / "lock").open("w")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            known = self.folder / "run.json"
            if not known.exists():
                draft = self.folder / "run.tmp"
                draft.write_text(json.dumps(self.identity, indent=1))
                draft.replace(known)
            old = json.loads(known.read_text())
            changed = [k for k in old | self.identity if old.get(k) != self.identity.get(k)]
            if changed:
                raise SystemExit(f"{self.folder} belongs to a run with other {', '.join(changed)}")
        except BlockingIOError:
            self.lock.close()
            raise SystemExit(f"another run is using {self.folder}") from None
        except BaseException:
            self.lock.close()
            raise
        return self.folder

    def __exit__(self, *_) -> None:
        self.lock.close()


def _finished(path: Path) -> dict[tuple, dict]:
    """Stored attempts; a last line that was cut off is removed."""
    if not path.exists():
        return {}
    text = path.read_bytes()
    whole = text[: text.rfind(b"\n") + 1]
    if whole != text:
        os.truncate(path, len(whole))
    rows = [json.loads(line) for line in whole.splitlines()]
    return {(r["area"], r["method"], r["seed"]): r for r in rows}


def _leave_if_alone() -> None:
    """A worker whose run was killed must not write into the journal of the next run."""
    parent = parent_process()
    if parent and not parent.is_alive():
        os._exit(1)


def _store(path: Path, row: dict) -> None:
    with path.open("a") as f:
        f.write(json.dumps(row) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _digest(paths) -> str:
    total = hashlib.sha256()
    for path in paths:
        total.update(hashlib.sha256(path.read_bytes()).digest())
    return total.hexdigest()


def ladder(job) -> dict:
    """One board: shrink it for each method until that method fails two steps in a row."""
    case, seeds, seconds, floor, path = job
    known = _finished(path)
    order = random.Random(case.name)
    base = fixed_clashes(shrink(case, 1.0))
    smallest: dict[str, float | None] = dict.fromkeys(METHODS)
    misses = dict.fromkeys(METHODS, 0)
    area, rows, ended = 1.0, [], ""
    while area >= floor:
        alive = [m for m in METHODS if misses[m] < 2]
        if not alive:
            break
        try:
            stop = area != 1 and fixed_clashes(shrink(case, area)) > base
            why = "fixed parts collide"
        except Exception as e:  # noqa: BLE001
            stop, why = True, repr(e)[:200]
        if stop:
            ended = f"{why} at {area:.4f}"
            break
        turns = [(m, seed) for m in alive for seed in range(seeds)]
        order.shuffle(turns)
        got = []
        for m, seed in turns:
            row = known.get((round(area, 4), m, seed))
            if row is None:
                _leave_if_alone()
                row = attempt(case, area, m, seed, seconds)
                _leave_if_alone()
                _store(path, row)
            got.append(row)
        rows += got
        for m in alive:
            if 2 * sum(r["legal"] for r in got if r["method"] == m) > seeds:
                smallest[m], misses[m] = area, 0
            else:
                misses[m] += 1
        area *= STEP
    return {"board": case.name, "parts": len(case.program["parts"]), "fixed": len(case.fixed),
            "smallest": smallest, "ended": ended, "rows": rows}  # fmt: skip


def _table(results: list[dict]) -> dict:
    """The pass mark of docs/PLAN.md on one set of boards."""
    legal = {
        m: sum(
            2 * sum(a["legal"] for a in rows) > len(rows)
            for r in results
            if (rows := [a for a in r["rows"] if a["area"] == 1 and a["method"] == m])
        )
        for m in METHODS
    }

    def full(r: dict, m: str) -> bool:
        rows = [a["legal"] for a in r["rows"] if a["area"] == 1 and a["method"] == m]
        return 2 * sum(rows) > len(rows)

    shared = [r for r in results if all(full(r, m) for m in METHODS)]
    size = {
        m: float(np.exp(np.mean([math.log(r["smallest"][m]) for r in shared])))
        for m in METHODS
    } if shared else {}  # fmt: skip
    rival = max(METHODS[1:], key=lambda m: (legal[m], -size.get(m, 9)))
    more = legal["shapes"] - legal[rival]
    less = 1 - size["shapes"] / size[rival] if size else 0.0
    rows = [a for r in results for a in r["rows"]]
    return {
        "boards": len(results), "legal": legal, "solved_by_all": len(shared),
        "smallest_area_mean": {m: round(v, 4) for m, v in size.items()},
        "better_box_method": rival, "extra_legal": more,
        "less_area": round(less, 4), "passes": more >= 3 or (more >= 0 and less >= 0.10 - 1e-9),
        "crashes": {m: sum("crash" in a for a in rows if a["method"] == m) for m in METHODS},
        "claimed_but_illegal": {
            m: sum(a["claimed"] and not a["legal"] for a in rows if a["method"] == m)
            for m in METHODS
        },
    }  # fmt: skip


def summarise(results: list[dict], awkward: set[str]) -> dict:
    """`passes` under "ordinary" is the verdict; the other two tables are for information."""
    groups = {
        "ordinary": [r for r in results if r["board"] not in awkward],
        "awkward": [r for r in results if r["board"] in awkward],
        "all": results,
    }
    return {label: _table(group) for label, group in groups.items() if group}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="FRep placement test, see docs/PLAN.md.",
        epilog=RULES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("boards", type=Path)
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--seconds", type=float, default=30)
    run.add_argument("--seeds", type=int, default=5)
    run.add_argument("--floor", type=float, default=FLOOR, help="smallest area; 1 skips shrinking")
    run.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 4))
    dev = sub.add_parser("dev")
    dev.add_argument("folder", type=Path)
    dev.add_argument("--count", type=int, default=12)
    args = parser.parse_args()
    if args.command == "dev":
        from tests.frep.compare_dev import write_dev_boards

        write_dev_boards(args.folder, args.count)
        return
    listed = json.loads(args.boards.read_text())
    cases, unread = [], {}
    for b in listed:
        try:
            case = read_case(b["name"], args.boards.parent / b["path"])
            fixed_clashes(shrink(case, 1.0))
            cases.append(case)
        except Exception as e:  # noqa: BLE001
            unread[b["name"]] = repr(e)[:300]
    code = [*sorted((ROOT / "src/freppy").rglob("*.py")), Path(__file__), ROOT / "bench/sexp.py"]
    identity = {
        "code": _digest(code), "list": _digest([args.boards]),
        "boards": _digest(args.boards.parent / b["path"] for b in listed),
        "seeds": args.seeds, "seconds": args.seconds, "floor": args.floor,
    }  # fmt: skip
    # The clock of an attempt sees one thread, so numpy must not start others.
    os.environ |= dict.fromkeys(("OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"), "1")
    results = []
    with (
        Journal(args.out.with_suffix(".attempts"), identity) as folder,
        ProcessPoolExecutor(args.jobs, mp_context=get_context("spawn")) as pool,
    ):
        jobs = [
            (c, args.seeds, args.seconds, args.floor, folder / f"{n:02}.jsonl")
            for n, c in enumerate(cases)
        ]
        for r in pool.map(ladder, jobs):
            results.append(r)
            print(r["board"], r["smallest"], r["ended"], len(r["rows"]), flush=True)
    results += [
        {"board": n, "smallest": dict.fromkeys(METHODS), "ended": "unread", "rows": []}
        for n in unread
    ]
    awkward = {b["name"] for b in listed if b.get("awkward")}
    summary = summarise(results, awkward) | {"unread": unread, "seconds": args.seconds}
    args.out.write_text(json.dumps({"summary": summary, "results": results}, indent=1))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
