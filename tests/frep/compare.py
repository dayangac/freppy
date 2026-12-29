from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from bench.sexp import Node, edit, parse, quote
from freppy.frep import BoardProgram, Polygon, solve_report
from freppy.frep.solve import _Task
from freppy.ingest import kicad_environment
from freppy.ingest.kicad_board import read_board
from freppy.ingest.kicad_cli import find_kicad_cli
from freppy.parts.kicad import parse_footprint

RULES = """Rules fixed before the 20 boards were seen:
- Connectors, mounting holes and test fixtures without copper keep their place. When a board
  shrinks they keep their share of the free space, so an edge connector stays on its edge.
- KiCad judges the original file with footprints moved and routing, zones and text removed.
  An error counts only if a movable part could have avoided it: faults inside one footprint
  or among fixed parts are ignored. A movable pad outside the outline is an error too,
  because KiCad says nothing about those.
- A board is legal when at least 3 of 5 seeds are. The smallest area is the last step before
  two failed steps, going down 5% at a time.
"""
METHODS = ("shapes", "boxes", "anneal")
STEP = 0.95
FLOOR = 0.15
CLEARANCE, EDGE, SPACING = 0.2, 0.3, 0.01
CONNECTOR_REF = re.compile(r"^(J|P|CN|CON|USB|H|MH)\d", re.IGNORECASE)
CONNECTOR_LIB = re.compile(r"conn|header|socket|usb|jst|jack|terminal|mountinghole", re.IGNORECASE)
PLACEMENT = {
    "clearance", "shorting_items", "courtyards_overlap", "copper_edge_clearance",
    "hole_clearance", "hole_to_hole", "holes_co_located", "drilled_holes_too_close",
    "npth_inside_courtyard", "pth_inside_courtyard",
}  # fmt: skip


@dataclass
class Case:
    name: str
    text: str
    program: dict
    fixed: list[str]
    angle: dict[str, float] = field(default_factory=dict)


def _child(node: Node, tag: str) -> Node | None:
    return node.child(tag)


def _reference(node: Node) -> tuple[str, Node | None]:
    for prop in node.children("property"):
        if prop.value(1) == "Reference":
            return prop.value(2), prop
    for text in node.children("fp_text"):
        if text.value(1) == "reference":
            return text.value(2), text
    return "", None


def read_case(name: str, path: Path) -> Case:
    text = path.read_text(encoding="utf-8", errors="replace")
    root = parse(text)
    outline = [loop for loop in read_board(path)[0].outline if len(loop) > 2]
    parts, fixed, constraints, nets, angles = [], [], [], {}, {}
    for n, node in enumerate(root.children("footprint", "module")):
        shape = parse_footprint(text[node.start : node.end], "part", "board")
        pads = [p for p in shape.pads if p.drill or any(x.endswith(".Cu") for x in p.layers)]
        if not pads:
            continue
        ref = f"F{n}"
        at = node.child("at").numbers()
        x, y, turn = (*at, 0.0)[:3]
        back = node.child("layer").value(1) == "B.Cu"
        flip = -1 if back else 1
        numbers = {id(q): k for k, q in enumerate(shape.pads)}
        net_names = [
            (q.child("net").value(-1) if q.child("net") else "") for q in node.children("pad")
        ]
        specs = []
        for pad in pads:
            local = (pad.rotation - turn) % 360
            specs.append({
                "pin": str(numbers[id(pad)]), "x": pad.x, "y": flip * pad.y,
                "width": pad.width, "height": pad.height,
                "rotation": -local if back else local,
                "shape": pad.shape if pad.shape in ("rect", "circle", "oval", "roundrect") else "rect",
                "corner": pad.corner, "drill": pad.drill,
                "polygons": [[(px, flip * py) for px, py in loop] for loop in pad.polygons],
            })  # fmt: skip
            if len(net_names) == len(shape.pads) and net_names[numbers[id(pad)]]:
                nets.setdefault(net_names[numbers[id(pad)]], []).append(f"{ref}.{specs[-1]['pin']}")
        yard = [(px, flip * py) for px, py in shape.courtyard]
        if any("no courtyard" in w for w in shape.warnings):
            yard = []
        parts.append({"ref": ref, "pads": specs, "courtyard": yard})
        angles[ref] = turn
        known = _reference(node)[0]
        bare = all(p.drill and not p.plated for p in pads)
        if bare or CONNECTOR_REF.match(known) or CONNECTOR_LIB.search(node.value(1)):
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
            for axis, key in enumerate("xy"):
                free = (high - low)[axis] - (b[axis + 2] - b[axis])
                share = (b[axis] - low[axis]) / free if free > 0 else 0.5
                new = (high - low)[axis] * scale - (b[axis + 2] - b[axis])
                c[key] += low[axis] + share * new - b[axis]
    return BoardProgram.model_validate(data)


def fixed_clashes(program: BoardProgram) -> int:
    task = _Task(program)
    return sum(task.stuck(f) and f.kind == "overlap" for f in task.faults(task.home))


def write_board(case: Case, program: BoardProgram, design, path: Path) -> None:
    root = parse(case.text)
    at = {p.ref: p.placement for p in design.parts}
    changes = []
    n = -1
    for item in root.children():
        if item.tag in ("footprint", "module"):
            n += 1
            ref = f"F{n}"
            if ref not in at:
                changes.append((item.start, item.end, ""))
                continue
            changes += _move(item, ref, at[ref], case.angle[ref])
        elif item.tag in (
            "segment",
            "arc",
            "via",
            "zone",
            "dimension",
            "group",
            "target",
            "image",
            "table",
            "generated",
        ) or item.tag.startswith("gr_"):
            changes.append((item.start, item.end, ""))
    lines = []
    outline = design.board.outline
    for loop in outline:
        for (x1, y1), (x2, y2) in zip(loop, [*loop[1:], loop[0]], strict=True):
            lines.append(
                f"(gr_line (start {x1:.6f} {y1:.6f}) (end {x2:.6f} {y2:.6f}) "
                '(stroke (width 0.05) (type default)) (layer "Edge.Cuts"))'
            )
    changes.append((root.end - 1, root.end - 1, "\n".join(lines) + "\n"))
    path.write_text(edit(case.text, changes))


def _move(node: Node, ref: str, at, old: float) -> list[tuple[int, int, str]]:
    changes = []
    spot = node.child("at")
    changes.append((spot.start, spot.end, f"(at {at.x:.6f} {at.y:.6f} {at.rotation:.6f})"))
    _, holder = _reference(node)
    if holder:
        atom = holder.atoms()[2]
        changes.append((atom.start, atom.end, quote(ref)))
    for item in node.children():
        if item.tag == "pad":
            place = item.child("at")
            x, y, turn = (*place.numbers(), 0.0)[:3]
            turn = (turn + at.rotation - old) % 360
            changes.append((place.start, place.end, f"(at {x} {y} {turn:.6f})"))
        elif item.tag == "zone" or (
            item.tag.startswith("fp_") and (layer := item.child("layer"))
            and (layer.value(1) == "Edge.Cuts" or layer.value(1).endswith(".Cu"))
        ):  # fmt: skip
            changes.append((item.start, item.end, ""))
    return changes


def judge(case: Case, program: BoardProgram, design, folder: Path) -> list[str]:
    """KiCad's placement errors that a movable part could have avoided."""
    board, report = folder / "b.kicad_pcb", folder / "drc.json"
    write_board(case, program, design, board)
    (folder / "b.kicad_dru").write_text(
        f"(version 1)\n(rule c (constraint clearance (min {CLEARANCE}mm)))\n"
        f"(rule e (constraint edge_clearance (min {EDGE}mm)))\n"
    )
    report.unlink(missing_ok=True)
    (folder / "config").mkdir(exist_ok=True)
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
        refs = {r for t in text for r in re.findall(r"\b(F\d+)\b", t.replace("F.Cu", ""))}
        edge = v["type"] == "copper_edge_clearance"
        if refs <= fixed or (len(refs) == 1 and not edge):
            continue
        faults.append(f"{v['type']}: {', '.join(sorted(refs))}")
    outline = Polygon(tuple(tuple(map(tuple, loop)) for loop in design.board.outline))
    pads = [p for p in design.board.pads if p.ref not in fixed]
    if pads:
        out = ~outline.contains([p.x for p in pads], [p.y for p in pads])
        faults += [f"outside: {pads[k].ref}" for k in np.nonzero(out)[0]]
    return faults


def attempt(case: Case, area: float, method: str, seed: int, seconds: float) -> dict:
    program = shrink(case, area)
    began = time.perf_counter()
    r = solve_report(program, method=method, seed=seed, seconds=seconds)
    took = time.perf_counter() - began
    with tempfile.TemporaryDirectory() as folder:
        faults = judge(case, program, r.design, Path(folder))
    task = _Task(program)
    mine = [f for f in r.violations if not task.stuck(f)]
    return {
        "board": case.name, "area": round(area, 4), "method": method, "seed": seed,
        "legal": not faults, "claimed": not mine, "seconds": round(took, 2),
        "wirelength": r.wirelength, "faults": faults[:5],
        "own": [f.message for f in mine[:3]],
    }  # fmt: skip


def ladder(job) -> dict:
    """One board and method: shrink until two steps in a row fail."""
    case, method, seeds, seconds, start = job
    base = fixed_clashes(shrink(case, 1.0))
    area, last, misses, rows = start, None, 0, []
    while area >= FLOOR and misses < 2:
        if area != 1 and fixed_clashes(shrink(case, area)) > base:
            break
        got = [attempt(case, area, method, s, seconds) for s in range(seeds)]
        rows += got
        if sum(r["legal"] for r in got) * 2 > seeds:
            last, misses = area, 0
        else:
            misses += 1
        area *= STEP
    return {"board": case.name, "method": method, "smallest": last, "rows": rows}


def summarise(results: list[dict], awkward: set[str]) -> dict:
    out = {}
    names = sorted({r["board"] for r in results})
    for label, group in (("ordinary", [n for n in names if n not in awkward]),
                         ("awkward", [n for n in names if n in awkward])):  # fmt: skip
        if not group:
            continue
        table = {(r["board"], r["method"]): r for r in results}
        legal = {
            m: sum(
                2 * sum(a["legal"] for a in rows) > len(rows)
                for n in group
                if (rows := [a for a in table[n, m]["rows"] if a["area"] == 1])
            )
            for m in METHODS
        }
        shared = [n for n in group if all(table[n, m]["smallest"] for m in METHODS)]
        size = {
            m: round(float(np.exp(np.mean([math.log(table[n, m]["smallest"]) for n in shared]))), 4)
            for m in METHODS
        } if shared else {}  # fmt: skip
        rows = [a for r in results if r["board"] in group for a in r["rows"]]
        entry = {
            "boards": len(group), "legal": legal, "smallest_area_mean": size, "shared": len(shared),
            "claimed_but_illegal": {
                m: sum(a["claimed"] and not a["legal"] for a in rows if a["method"] == m)
                for m in METHODS
            },
        }  # fmt: skip
        if label == "ordinary":
            rival = max(METHODS[1:], key=lambda m: (legal[m], -size.get(m, 9)))
            more = legal["shapes"] - legal[rival]
            smaller = 1 - size["shapes"] / size[rival] if size else 0.0
            entry |= {
                "better_box_method": rival, "extra_legal": more, "less_area": round(smaller, 4),
                "passes": more >= 3 or (more == 0 and smaller >= 0.10),
            }  # fmt: skip
        out[label] = entry
    return out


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
    cases, skipped = [], {}
    for b in listed:
        try:
            case = read_case(b["name"], args.boards.parent / b["path"])
            shrink(case, 1.0)
            cases.append(case)
        except (ValueError, IndexError, RuntimeError) as e:
            skipped[b["name"]] = str(e)[:300]
    jobs = [(c, m, args.seeds, args.seconds, 1.0) for c in cases for m in METHODS]
    results = []
    with ProcessPoolExecutor(args.jobs) as pool:
        for r in pool.map(ladder, jobs):
            results.append(r)
            print(r["board"], r["method"], r["smallest"], len(r["rows"]), flush=True)
    awkward = {b["name"] for b in listed if b.get("awkward")}
    summary = summarise(results, awkward) | {"skipped": skipped, "seconds": args.seconds}
    args.out.write_text(json.dumps({"summary": summary, "results": results}, indent=1))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
