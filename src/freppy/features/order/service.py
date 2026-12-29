from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from pathlib import Path

import numpy as np

from ...engine.findings import normalise
from ...export import fill_zones
from ...ingest import IngestError, native_checks
from ...ingest.kicad_files import project_files
from ...ingest.netlist import read_netlist
from ...machine import UnknownMachineError, get_machine, with_layers
from ...models import Design, Machine, Model
from .area import Area, blob
from .board import RULES, Origin, bring_models, has_zones, read
from .files import copper_of, layers_of, pack, safe_name, write_files
from .gerber import read_drill, read_gerber
from .lists import check_parts, check_placement
from .makers import MAKERS, Maker
from .model3d import ModelInfo, about_model, write_model
from .proof import Proof, proof_of, prove
from .ready import Entry, Rules, Turn, ready, turn_key, turn_proof, turns

VERSION = "6"
KEEP = 20
MAX_TURNS = 5000


class FileInfo(Model):
    name: str
    about: str
    size: int


class SourcePage(Model):
    url: str
    says: str
    read: str


class Order(Model):
    # Names this exact list, so that a download can ask for the files that were shown.
    id: str
    maker: str
    title: str
    makers: list[dict[str, str]]
    name: str
    layers: list[str]
    size: tuple[float, float] | None
    thickness: float
    entries: list[Entry]
    proof: Proof
    turns: list[Turn]
    files: list[FileInfo]
    download: str
    pages: list[SourcePage]
    notes: list[str]

    @property
    def stops(self) -> list[Entry]:
        return [e for e in self.entries if e.state == "stop"]


def _size(design: Design) -> tuple[float, float] | None:
    points = np.array([p for loop in design.board.outline for p in loop], float)
    if not len(points):
        return None
    w, h = points.max(0) - points.min(0)
    return round(float(w), 2), round(float(h), 2)


def _digest(*parts: bytes) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(len(part).to_bytes(8, "big") + part)
    return h.hexdigest()[:32]


def maker_machine(maker: Maker, layers: int) -> Machine | None:
    if not maker.machine:
        return None
    try:
        return with_layers(get_machine(f"{maker.machine}-{max(layers, 2)}layer"), layers)
    except (UnknownMachineError, ValueError):
        return None


def check_rules(board: Path) -> Rules:
    try:
        return Rules(normalise(native_checks(board), "native"))
    except IngestError as exc:
        return Rules(None, str(exc))


def off_bom(origin: Origin) -> frozenset[str]:
    """Parts that the schematic keeps out of the bill of materials."""
    if not (origin.project and origin.project.schematic):
        return frozenset()
    try:
        return read_netlist(origin.project).off_bom
    except IngestError:
        return frozenset()


class Desk:
    """Makes and keeps order files under one folder. Safe to call from several threads."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._locks: dict[str, threading.RLock] = {}
        self._guard = threading.Lock()

    def _lock(self, key: str) -> threading.RLock:
        with self._guard:
            return self._locks.setdefault(key, threading.RLock())

    @contextmanager
    def _held(self, origin: Origin) -> Iterator[Path]:
        """The folder of the prepared board, which no other thread changes meanwhile."""
        while True:
            home = self.prepared(origin)
            with self._lock(home.name):
                if (home / "board.kicad_pcb").is_file():
                    yield home
                    return

    # The board as it is ordered: a copy with every zone filled by KiCad.

    def prepared(self, origin: Origin) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        ready_made = _digest(VERSION.encode(), origin.key.encode()) if origin.key else ""
        if ready_made and (self.folder / ready_made / "board.kicad_pcb").is_file():
            os.utime(self.folder / ready_made)
            return self.folder / ready_made
        with tempfile.TemporaryDirectory(prefix="new-", dir=self.folder) as tmp:
            raw = Path(tmp) / "raw.kicad_pcb"
            origin.write(raw)
            rules = [raw.with_suffix(s) for s in RULES if raw.with_suffix(s).is_file()]
            given = [p.read_bytes() for p in (raw, *rules)]
            key = ready_made or _digest(VERSION.encode(), str(origin.folder).encode(), *given)
            home = self.folder / key
            with self._lock(key):
                if (home / "board.kicad_pcb").is_file():
                    os.utime(home)
                    return home
                made = Path(tmp) / "made"
                made.mkdir()
                board = made / "board.kicad_pcb"
                if has_zones(origin.design):
                    fill_zones(raw, board)
                else:
                    shutil.copyfile(raw, board)
                for path in rules:
                    shutil.copyfile(path, board.with_suffix(path.suffix))
                bring_models(board, origin.folder, home)
                shutil.rmtree(home, ignore_errors=True)
                made.rename(home)
        self._prune()
        return home

    def _prune(self) -> None:
        homes = [p for p in self.folder.iterdir() if len(p.name) == 32 and p.is_dir()]
        for old in sorted(homes, key=lambda p: p.stat().st_mtime, reverse=True)[KEEP:]:
            lock = self._lock(old.name)
            if lock.acquire(blocking=False):
                try:
                    shutil.rmtree(old, ignore_errors=True)
                finally:
                    lock.release()

    @staticmethod
    def filled(origin: Origin, home: Path) -> Design:
        """What freppy holds, with the fills that KiCad has just made."""
        board = origin.design.board
        fresh = read(home / "board.kicad_pcb").board
        return origin.design.model_copy(
            update={"board": board.model_copy(update={"zones": fresh.zones})}
        )

    # Rotations that the user compared with a maker's preview.

    def known_turns(self) -> dict[str, float]:
        try:
            found = json.loads((self.folder / "turns.json").read_bytes())
            return {str(k): float(v) for k, v in found.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def set_turn(self, origin: Origin, maker: Maker, ref: str, added: float | None) -> None:
        """`added` in degrees counter-clockwise; None forgets it."""
        with self._held(origin) as home:
            order, out = self._order(origin, maker, home)
            if all(t.ref != ref for t in order.turns):
                raise ValueError(f"{ref[:40]} is not in the placement file")
            key = json.loads((out / "keys.json").read_bytes())[ref]
        with self._lock("turns"):
            known = self.known_turns()
            known.pop(key, None)
            if added is not None:
                if len(known) >= MAX_TURNS:
                    raise ValueError("too many saved rotations")
                known[key] = added % 360
            path = self.folder / "turns.json"
            part = path.with_suffix(".part")
            part.write_text(json.dumps(known, indent=1), encoding="utf-8")
            os.replace(part, path)

    # Files, proof and list for one maker.

    def _state(self, origin: Origin, maker: Maker, known: dict[str, float]) -> str:
        run = origin.run
        about = [maker.name, origin.design.name, origin.layers, bool(origin.plan),
                 run and [run.id, run.status, [[f.id, f.status] for f in run.findings]],
                 origin.build and origin.build.id]  # fmt: skip
        known = {k: v for k, v in known.items() if k.startswith(f"{maker.name}|")}
        design = origin.design.model_dump_json(exclude={"source"})
        sheets = []
        if origin.project and origin.project.schematic:
            files = project_files(origin.project.source)
            sheets = [p.read_bytes() for p in files if p.suffix == ".kicad_sch"]
        told = json.dumps([about, known], sort_keys=True).encode()
        return _digest(told, design.encode(), *sheets)

    def _order(self, origin: Origin, maker: Maker, home: Path) -> tuple[Order, Path]:
        known = self.known_turns()
        out = home / f"{maker.name}-{self._state(origin, maker, known)}"
        if not (out / "order.json").is_file():
            self._make(origin, maker, out, known)
        return Order.model_validate_json((out / "order.json").read_bytes()), out

    def order(self, origin: Origin, maker: Maker) -> Order:
        with self._held(origin) as home:
            return self._order(origin, maker, home)[0]

    def _make(self, origin: Origin, maker: Maker, out: Path, known: dict[str, float]) -> None:
        home, layers = out.parent, origin.layers
        board, name = home / "board.kicad_pcb", safe_name(origin.design.name)
        filled = self.filled(origin, home)
        for old in home.glob(f"{maker.name}-*"):
            shutil.rmtree(old, ignore_errors=True)
        with tempfile.TemporaryDirectory(prefix="files-", dir=home) as tmp:
            work = Path(tmp) / "work"
            off = off_bom(origin)
            plain = write_files(board, filled, layers, maker, name, work, None, off)
            added = {r.ref: known.get(turn_key(maker.name, r), 0) for r in plain.rows}
            files = plain
            if any(added.values()):
                shutil.rmtree(work)
                files = write_files(board, filled, layers, maker, name, work, added, off)
            wanted = layers_of(filled, layers)
            proof, made = prove(filled, files.gerbers, files.drills, wanted)
            turned = turns(filled, plain.rows, maker, known)
            out_of = files.left_out
            proof = proof_of([
                *proof.layers, check_parts(filled, files.parts, maker, out_of),
                check_placement(filled, files.placement, maker, out_of, added, files.unlike),
                *turn_proof(turned, maker, files.placement.name),
            ])  # fmt: skip
            copper = copper_of(filled, layers)
            entries = ready(origin, filled, files, copper, proof, maker,
                            maker_machine(maker, layers), check_rules(board), turned,
                            {layer: g.text for layer, g in made.items() if g.text})  # fmt: skip
            order = Order(
                id=_digest(home.name.encode(), out.name.encode()), maker=maker.name, title=maker.title,
                makers=[{"name": m.name, "title": m.title} for m in MAKERS.values()],
                name=name, layers=copper, size=_size(filled), thickness=filled.board.thickness,
                entries=entries, proof=proof, turns=turned, files=[],
                download=f"{name}-{maker.name}.zip",
                pages=[SourcePage(url=p.url, says=p.says, read=p.read) for p in maker.pages],
                notes=[*maker.notes, *origin.notes],
            )  # fmt: skip
            content = pack(files, name, about(order))
            (work / order.download).write_bytes(content)
            sizes = {p.name: p.stat().st_size for p in work.iterdir()}
            order.files = [
                FileInfo(name=f"{name}-gerbers.zip", size=sum(
                    p.stat().st_size for p in (*files.gerbers.values(), *files.drills.values())),
                    about=f"{len(files.gerbers)} layers and {len(files.drills)} drill files"),
                FileInfo(name=files.parts.name, about="parts list", size=sizes[files.parts.name]),
                FileInfo(name=files.placement.name, about="placement",
                         size=sizes[files.placement.name]),
            ]  # fmt: skip
            keys = {r.ref: turn_key(maker.name, r) for r in plain.rows}
            (work / "keys.json").write_text(json.dumps(keys), encoding="utf-8")
            (work / "order.json").write_text(order.model_dump_json(), encoding="utf-8")
            work.rename(out)

    def zip(self, origin: Origin, maker: Maker, shown: str | None = None) -> tuple[str, bytes]:
        """`shown`: the id of the order that the user looked at."""
        from ...engine import Conflict

        with self._held(origin) as home:
            order, out = self._order(origin, maker, home)
            if shown is not None and shown != order.id:
                raise Conflict("The board has changed, look at the list again")
            return order.download, (out / order.download).read_bytes()

    def drawing(self, origin: Origin, maker: Maker, layer: str) -> dict:
        """One layer drawn from the file itself, not from the board."""
        with self._held(origin) as home:
            order, out = self._order(origin, maker, home)
            return self._drawing(order, out, layer)

    @staticmethod
    def _drawing(order: Order, out: Path, layer: str) -> dict:
        item = next((i for i in order.proof.layers if i.layer == layer and i.file), None)
        if item is None or item.compared in ("list", "turn"):
            raise ValueError(f"there is no drawing for {layer[:40]}")
        text = (out / item.file).read_text(encoding="utf-8")
        if item.compared == "holes":
            holes = read_drill(text)
            return draw(Area([blob([(h.x, h.y), (h.x2, h.y2)], h.diameter / 2) for h in holes]))
        return draw(read_gerber(text).area)

    # The 3D view.

    def model(self, origin: Origin) -> tuple[Path, ModelInfo]:
        with self._held(origin) as home:
            target, info = home / "board.glb", home / "board.glb.json"
            if not info.is_file():
                write_model(home / "board.kicad_pcb", target)
                found = about_model(home / "board.kicad_pcb", target, origin.design)
                info.write_text(found.model_dump_json(), encoding="utf-8")
            return target, ModelInfo.model_validate_json(info.read_bytes())


def draw(area: Area) -> dict:
    """Paths for the page: filled shapes, and lines by width."""
    shapes: list[str] = []
    lines: dict[float, list[str]] = {}
    for b in area.blobs:
        text = "M" + "L".join(f"{x:.4g} {y:.4g}" if abs(x) + abs(y) < 1 else f"{x:.3f} {y:.3f}"
                              for x, y in b.points)  # fmt: skip
        if len(b.points) > 2:
            shapes.append(text + "Z")
        else:
            lines.setdefault(round(2 * b.radius, 4), []).append(
                text if len(b.points) == 2 else text + "h0"
            )
    return {
        "box": area.box,
        "shapes": shapes,
        "lines": [{"width": w, "path": "".join(p)} for w, p in sorted(lines.items())],
    }


def about(order: Order) -> str:
    """The note in the zip: what each file is for, and what is still open."""
    size = f"{order.size[0]:g} x {order.size[1]:g} mm" if order.size else "unknown"
    lines = [
        f"{order.name}: files for {order.title}",
        time.strftime("Made on %Y-%m-%d"),
        "",
        f"{order.name}-gerbers.zip     upload this for the board, as it is",
        f"{order.name}-parts.csv       parts list, only for assembly",
        f"{order.name}-placement.csv   placement file, only for assembly",
        "",
        "Choose on the maker's form",
        f"  Layers: {len(order.layers)} ({', '.join(order.layers)})",
        f"  Size: {size}",
        f"  Thickness: {order.thickness:g} mm",
        "",
        "Not ready" if order.stops else "Look at this first",
    ]
    for e in order.entries:
        if e.state != "fine":
            mark = "STOP" if e.state == "stop" else "look"
            lines.append(f"  [{mark}] {e.title}. {e.detail}".rstrip())
    if order.pages:
        lines += ["", "Formats after"]
        lines += [f"  {p.url} (read {p.read})" for p in order.pages]
    return "\r\n".join(lines) + "\r\n"


@cache
def _desk(folder: Path) -> Desk:
    return Desk(folder)


def desk_for(root: Path) -> Desk:
    """One desk for each workspace: the page and the chat must wait for the same locks."""
    return _desk(Path(root).resolve() / ".freppy" / "order")
