from __future__ import annotations

import gzip
import json
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path

from pydantic import ValidationError

from ...models import Design, Finding, Severity
from .context import Context, ms
from .frames import frames_of
from .judge import Verdict, judge, shape_check
from .ops import OPS, Entry
from .perform import PLACING, Refused, perform, placed, places_for
from .rules import wishes_of
from .state import State, apply, difference

# States beyond these are made again from the journal.
KEEP = 200


class Session:
    """One board being edited: where it began, and every operation since.

    The journal holds each operation with what it changed. Any state is the first board plus the
    changes up to it, so nothing has to be routed twice and undo is exact.
    """

    def __init__(self, base: Design, ctx: Context, folder: Path | None = None, locked=()) -> None:
        if base.board is None:
            raise Refused("This design has no board yet")
        self.ctx, self.folder = ctx, folder
        first = State(
            base, frames_of(base, ctx.yard), frozenset(locked),
            poured=any(z.net and not z.keepout and not z.filled and len(set(z.layers) & {"F.Cu", "B.Cu"})
                       for z in base.board.zones),
        )  # fmt: skip
        self.entries: list[Entry] = []
        self.at = 0
        self._states: OrderedDict[int, State] = OrderedDict({0: first})
        self._verdicts: dict[int, Verdict] = {}
        self.lock = threading.RLock()
        self.wishes = wishes_of(first, ctx)
        self.known: set[str] = set()
        self.known = {f.id for f in self.verdict.findings}
        self.touched = time.time()

    # States

    def state(self, at: int | None = None) -> State:
        at = self.at if at is None else at
        if not 0 <= at <= len(self.entries):
            raise Refused(f"There is no step {at}")
        if at not in self._states:
            start = max(k for k in self._states if k < at)
            state = self._states[start]
            for n in range(start, at):
                state = apply(state, self.entries[n].change, self.ctx.yard)
            self._keep(at, state)
        elif at:
            self._states.move_to_end(at)
        return self._states[at]

    def _keep(self, at: int, state: State) -> None:
        self._states[at] = state
        while len(self._states) > KEEP:
            oldest = next(k for k in self._states if k)
            del self._states[oldest]

    @property
    def verdict(self) -> Verdict:
        if self.at not in self._verdicts:
            if len(self._verdicts) > KEEP:
                self._verdicts.clear()
            self._verdicts[self.at] = judge(self.state(), self.ctx, self.wishes)
        return self._verdicts[self.at]

    def is_known(self, f: Finding) -> bool:
        """Whether the first board already had this."""
        return f.id in self.known

    # Changes

    def do(self, op) -> dict:
        with self.lock:
            began = time.perf_counter()
            old = self.state()
            done = perform(old, op, self.ctx)
            change = difference(old, done.state)
            says = ". ".join([done.says, *done.notes])
            if not change.model_dump(exclude_none=True):
                return {"says": says, "ms": ms(time.perf_counter() - began), "changed": False}
            entry = Entry(op=op, change=change, says=says)
            cut = self.at < len(self.entries)
            del self.entries[self.at :]
            for k in [k for k in self._states if k > self.at]:
                del self._states[k]
            self._verdicts = {k: v for k, v in self._verdicts.items() if k <= self.at}
            self.entries.append(entry)
            self.at += 1
            self._keep(self.at, done.state)
            self._save(rewrite=cut)
            return {"says": says, "ms": ms(time.perf_counter() - began), "changed": True}

    def go(self, at: int) -> None:
        with self.lock:
            self.state(at)
            self.at = at
            self._save_place()

    def undo(self) -> None:
        if self.at == 0:
            raise Refused("There is nothing to undo")
        self.go(self.at - 1)

    def redo(self) -> None:
        if self.at == len(self.entries):
            raise Refused("There is nothing to do again")
        self.go(self.at + 1)

    def attempt(self, op) -> dict:
        """What would be wrong if the parts were dropped here; the board stays as it is."""
        began = time.perf_counter()
        if not isinstance(op, PLACING):
            raise Refused("Only a move can be tried")
        state = self.state()
        to = places_for(state, op)
        trial, nets = placed(state, to, self.ctx)
        refs = set(to)
        faults = [
            f for f in shape_check(trial, self.ctx, self.wishes)
            if f.severity != Severity.info and not f.rule.startswith("frep_unconnected")
            and f.rule not in ("frep_zone_fill", "frep_loose_copper", "machine.unplated")
            and any(s.ref in refs for s in f.locations)
        ]  # fmt: skip
        lost = {id(t) for t in state.board.tracks} - {id(t) for t in trial.board.tracks}
        return {
            "poses": {r: at.model_dump() for r, at in to.items()},
            "findings": faults, "nets": sorted(nets),
            "tracks": [i for i, t in enumerate(state.board.tracks) if id(t) in lost],
            "ms": ms(time.perf_counter() - began),
        }  # fmt: skip

    # Disk

    def _save_place(self) -> None:
        if self.folder:
            _write(self.folder / "at.json", json.dumps({"at": self.at}).encode())

    def _save(self, *, rewrite: bool) -> None:
        if not self.folder:
            return
        path = self.folder / "journal.jsonl"
        if rewrite:
            _write(path, "".join(e.model_dump_json(exclude_none=True) + "\n" for e in self.entries).encode())
        else:
            with path.open("a", encoding="utf-8") as f:
                f.write(self.entries[-1].model_dump_json(exclude_none=True) + "\n")
        self._save_place()

    def begin(self, about: dict) -> None:
        """Start the folder of this session."""
        self.folder.mkdir(parents=True, exist_ok=True)
        for name in ("journal.jsonl", "at.json"):
            (self.folder / name).unlink(missing_ok=True)
        text = self.state(0).design.model_dump_json()
        _write(self.folder / "base.json.gz", gzip.compress(text.encode(), 6))
        _write(self.folder / "about.json", json.dumps(about).encode())

    def resume(self) -> None:
        """Read the journal back, up to the first line that is damaged."""
        try:
            lines = (self.folder / "journal.jsonl").read_bytes().split(b"\n")[:-1]
        except FileNotFoundError:
            return
        for line in lines:
            try:
                self.entries.append(Entry.model_validate_json(line))
            except ValidationError:
                break
        try:
            at = int(json.loads((self.folder / "at.json").read_bytes())["at"])
        except (OSError, ValueError, KeyError, TypeError):
            at = len(self.entries)
        self.go(min(max(at, 0), len(self.entries)))


def _write(path: Path, data: bytes) -> None:
    part = path.with_name(f"{path.name}.part")
    part.write_bytes(data)
    os.replace(part, path)


def read_op(data: dict):
    try:
        return OPS.validate_python(data)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"][1:])
        raise Refused(f"{where or 'operation'}: {first['msg']}") from None


