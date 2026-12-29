from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import math
import os
import random
import resource
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

KICAD_TEMPLATES = Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/template")
DEFAULT_BOARD = KICAD_TEMPLATES / "Arduino_Mega/Arduino_Mega.kicad_pcb"


class Skip(Exception):
    pass


def need(module: str, name: str):
    try:
        found = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        raise Skip(f"not landed: {exc}") from None
    if not hasattr(found, name):
        raise Skip(f"not landed: {module}.{name}")
    return getattr(found, name)


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


def dump(items) -> list:
    return [i.model_dump(mode="json") for i in items]


def big_design(pads: int = 2000, tracks: int = 5000):
    """A deterministic two-layer board with real clearance faults and split nets in it."""
    from freppy.models import Board, Design, Net, Node, Pad, Part, Pin, Track, Via

    rng = random.Random(7)
    side = 100.0
    per_part = 8
    parts, pad_list = [], []
    nets: dict[str, list] = {}
    columns = 16
    for p in range(pads // per_part):
        ref = f"U{p + 1}"
        cx, cy = 4 + (p % columns) * 6.0, 4 + (p // columns) * 6.0
        turn = rng.choice([0, 0, 90, 45])
        pins = []
        for n in range(per_part):
            net = f"N{rng.randrange(pads // 5)}"
            x, y = cx + (n % 4) * 1.0 - 1.5, cy + (n // 4) * 3.0 - 1.5
            pad = Pad(
                ref=ref,
                number=str(n + 1),
                net=net,
                x=x,
                y=y,
                width=0.6,
                height=0.9,
                rotation=turn,
                shape="roundrect" if n % 2 else "rect",
                corner=0.15 if n % 2 else 0,
                layers=["F.Cu"],
            )
            pad_list.append(pad)
            pins.append(Pin(number=pad.number, net=net))
            nets.setdefault(net, []).append(Node(ref=ref, pin=pad.number))
        parts.append(Part(ref=ref, pins=pins))

    names = sorted(nets)
    track_list, vias = [], []
    while len(track_list) < tracks:
        net = rng.choice(names)
        layer = rng.choice(["F.Cu", "B.Cu"])
        x, y = rng.uniform(1, side - 1), rng.uniform(1, side - 1)
        for _ in range(rng.randrange(2, 8)):
            if len(track_list) == tracks:
                break
            dx, dy = rng.choice([(1, 0), (0, 1), (1, 1), (1, -1), (-1, 0)])
            step = rng.uniform(0.2, 1.2)
            u = min(max(x + dx * step, 0.5), side - 0.5)
            v = min(max(y + dy * step, 0.5), side - 0.5)
            track_list.append(Track(net=net, x1=x, y1=y, x2=u, y2=v, width=0.15, layer=layer))
            x, y = u, v
        vias.append(Via(net=net, x=x, y=y, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"]))
    return Design(
        name="synthetic",
        format="kicad",
        source="synthetic",
        parts=parts,
        nets=[Net(name=n, nodes=v) for n, v in sorted(nets.items())],
        board=Board(
            outline=[[(0, 0), (side, 0), (side, side), (0, side)]],
            layers=["F.Cu", "B.Cu"],
            pads=pad_list,
            tracks=track_list,
            vias=vias,
        ),
    )


def field_build():
    build = need("freppy.frep", "from_design")
    design = big_design()
    return lambda: digest([(c.identity, c.net) for c in build(design).copper])


def field_check():
    build, check = need("freppy.frep", "from_design"), need("freppy.frep", "check_field")
    design = big_design()
    # A new field each time, because fields cache their pieces and indexes.
    return lambda: digest(dump(check(build(design), 0.15)))


def _board() -> Path:
    path = Path(os.environ.get("FREPPY_PERF_BOARD") or DEFAULT_BOARD)
    if not path.is_file():
        raise Skip(f"no board at {path}")
    return path


def ingest_load():
    load, path = need("freppy.ingest", "load"), _board()
    forget = need("freppy.ingest.netlist", "forget")

    def run() -> str:
        # Otherwise every sample after the first measures the netlist cache.
        forget()
        return digest(load(path).model_dump(mode="json"))

    return run


def ingest_board():
    read, path = need("freppy.ingest.kicad_board", "read_board"), _board()
    return lambda: digest(read(path)[0].model_dump(mode="json"))


def ingest_native():
    native, path = need("freppy.ingest", "native_checks"), _board()
    forget = need("freppy.ingest.netlist", "forget")

    def run() -> str:
        forget()
        return digest(sorted(f.id for f in native(path)))

    return run


def engine_run():
    create = need("freppy.engine.demo", "create_demo")

    async def once(folder: Path) -> str:
        engine, run = create(folder, require_approval=False, delay=0)
        engine.start(run.id)
        done = await engine.wait(run.id)
        if done.status in ("error", "cancelled"):
            raise RuntimeError(f"demo run ended as {done.status}: {done.error}")
        return digest([str(done.status), sorted((f.rule, str(f.status)) for f in done.findings)])

    def run() -> str:
        with tempfile.TemporaryDirectory(prefix="freppy-perf-") as folder:
            return asyncio.run(once(Path(folder)))

    return run


def program(parts: int, area: float):
    """Chips with small parts kept near them, on a square with `area` mm2 for each part."""
    from freppy.frep import BoardProgram

    rng = random.Random(5)
    specs, nets = [], {}
    for i in range(parts):
        ref, chip = f"U{i + 1}", i % 4 == 0
        half = 4 if chip else 1
        pads = [
            {
                "pin": str(k + 1),
                "x": (k % half - (half - 1) / 2) * 1.27,
                "y": (-1 if k < half else 1) * (2.5 if chip else 0.9),
                "width": 0.6,
                "height": 1.4 if chip else 0.9,
            }
            for k in range(2 * half)
        ]
        specs.append({"ref": ref, "pads": pads})
        for k in range(2 * half):
            nets.setdefault(f"N{rng.randrange(parts)}", []).append(f"{ref}.{k + 1}")
    rules = [
        {"kind": "near", "a": f"U{i + 1}", "b": f"U{i - i % 4 + 1}", "within": 12}
        for i in range(parts)
        if i % 4
    ]
    side = (parts * area) ** 0.5
    return BoardProgram(
        outline={"width": side, "height": side},
        parts=specs,
        nets=nets,
        constraints=[*rules, {"kind": "edge", "part": "U1", "edge": "left", "within": 3}],
    )


def _solver(parts: int, area: float):
    """Three seeds, because the wire length of a single one moves by several percent."""
    solve = need("freppy.frep", "solve_report")
    tasks = [program(parts, area).model_copy(update={"seed": seed}) for seed in range(3)]

    def run():
        found = [solve(task) for task in tasks]
        quality = {
            "legal": sum(f.ok for f in found),
            "wire": round(sum(f.wirelength for f in found) / len(found), 2),
        }
        return digest(dump([f.design for f in found])), quality

    return run


def solver():
    return _solver(24, 45)


def solver_tight():
    return _solver(40, 30)


def open_design(parts: int = 24):
    """Unrouted parts on a grid; each net joins pads of nearby parts."""
    from freppy.models import Board, Design, Net, Node, Pad, Part, Pin

    rng = random.Random(3)
    columns = 6
    pads, part_list, nets = [], [], {}
    for p in range(parts):
        ref = f"U{p + 1}"
        cx, cy = 6 + (p % columns) * 9.0, 6 + (p // columns) * 9.0
        pins = []
        for n in range(8):
            near = p - rng.choice([0, 1, columns])
            net = f"N{max(near, 0)}_{rng.randrange(5)}"
            x, y = cx + (n % 4) * 1.27 - 1.9, cy + (n // 4) * 5.0 - 2.5
            pads.append(
                Pad(
                    ref=ref,
                    number=str(n + 1),
                    net=net,
                    x=x,
                    y=y,
                    width=0.6,
                    height=1.5,
                    layers=["F.Cu"],
                )
            )
            pins.append(Pin(number=str(n + 1), net=net))
            nets.setdefault(net, []).append(Node(ref=ref, pin=str(n + 1)))
        part_list.append(Part(ref=ref, pins=pins))
    w, h = 3 + columns * 9.0, 3 + -(-parts // columns) * 9.0
    return Design(
        name="open",
        format="kicad",
        source="synthetic",
        parts=part_list,
        nets=[Net(name=n, nodes=v) for n, v in sorted(nets.items())],
        board=Board(outline=[[(0, 0), (w, 0), (w, h), (0, h)]], layers=["F.Cu", "B.Cu"], pads=pads),
    )


def router():
    route = need("freppy.route", "route")
    machine = need("freppy.machine", "get_machine")("generic-fab")
    design = open_design()

    def run():
        found = route(design, machine, seed=0, timeout=600)
        board = found.design.board
        quality = {
            "complete": int(found.complete),
            "unrouted": len(found.unrouted),
            "track_mm": round(sum(math.dist((t.x1, t.y1), (t.x2, t.y2)) for t in board.tracks), 1),
            "vias": len(board.vias),
        }
        return digest(found.design.model_dump(mode="json")), quality

    return run


def freppmaxx():
    """Nine candidates in one process, through the real solver, router and checks."""
    build = need("freppy.author", "build")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests/author"))
    try:
        fakes = importlib.import_module("author_fakes")
        real = importlib.import_module("test_author_real")
        machine = need("freppy.machine", "get_machine")("jlcpcb-2layer")
    except ModuleNotFoundError as exc:
        raise Skip(f"scripted replies are missing: {exc}") from None
    if not real.symbol_dirs():
        raise Skip("KiCad libraries are not installed")

    def run():
        found = asyncio.run(build(fakes.SPEC_TEXT, machine, real.blinky(), candidates=9, jobs=0))
        quality = {"legal": sum(c.legal for c in found), "score": round(found[0].score or 0, 2)}
        return digest(dump(found)), quality

    return run


CASES: dict[str, tuple[Callable, int]] = {
    "field_build": (field_build, 7),
    "field_check": (field_check, 7),
    "ingest_board": (ingest_board, 7),
    "ingest_load": (ingest_load, 5),
    "ingest_native": (ingest_native, 3),
    "engine_run": (engine_run, 5),
    "solver": (solver, 3),
    "solver_tight": (solver_tight, 3),
    "router": (router, 3),
    "freppmaxx": (freppmaxx, 3),
}


def cpu() -> float:
    total = 0.0
    for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN):
        used = resource.getrusage(who)
        total += used.ru_utime + used.ru_stime
    return total


def measure(name: str) -> dict:
    setup, repeats = CASES[name]
    try:
        run = setup()
    except Skip as exc:
        return {"skipped": str(exc)}
    run()
    samples, outputs, quality = [], set(), {}
    for _ in range(repeats):
        wall, used = time.perf_counter(), cpu()
        output = run()
        samples.append({"cpu": cpu() - used, "wall": time.perf_counter() - wall})
        if isinstance(output, tuple):
            output, quality = output
        outputs.add(output)
    return {"samples": samples, "output": sorted(outputs), "quality": quality}


if __name__ == "__main__":
    print(json.dumps(measure(sys.argv[1])))
