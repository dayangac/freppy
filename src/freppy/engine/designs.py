from __future__ import annotations

import gzip
import os
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from ..models import Candidate, Design

KEEP = 50


def _rank(candidate: Candidate) -> tuple:
    return candidate.legal, candidate.score or 0, -len(candidate.unrouted)


class DesignShelf:
    """Candidate designs on disk: every one that led, and the best of the others.

    Files are written by one thread, in order, so a search never waits for the disk.
    """

    def __init__(self, folder: Path, keep: int = KEEP) -> None:
        self._folder, self._keep = folder, keep
        self._writer = ThreadPoolExecutor(1, thread_name_prefix="designs")
        self._waiting: dict[str, Design] = {}
        self._jobs: list[Future] = []
        self._best: dict[str, tuple] = {}
        self._led: set[str] = set()

    def path(self, candidate_id: str) -> Path:
        return self._folder / f"{candidate_id}.json.gz"

    def waiting(self, candidate_id: str) -> Design | None:
        """A design that is kept but not on disk yet."""
        return self._waiting.get(candidate_id)

    def offer(self, candidate: Candidate, *, leads: bool) -> None:
        if candidate.design is None:
            return
        if leads:
            self._led.add(candidate.id)
        else:
            self._best[candidate.id] = _rank(candidate)
            if len(self._best) > self._keep:
                worst = min(self._best, key=self._best.get)
                del self._best[worst]
                if worst == candidate.id:
                    return
                self._waiting.pop(worst, None)
                self._submit(self.path(worst).unlink, True)
        self._write(candidate)

    def settle(self, ranked: list[Candidate]) -> None:
        """Keep the leaders and the best of the final order, which may differ from the live one."""
        final = {c.id for c in ranked[: self._keep]} | self._led
        for gone in set(self._best) - final:
            self._waiting.pop(gone, None)
            self._submit(self.path(gone).unlink, True)
        for candidate in ranked:
            known = candidate.id in self._best or candidate.id in self._led
            if candidate.id in final and candidate.design and not known:
                self._write(candidate)

    def _write(self, candidate: Candidate) -> None:
        self._waiting[candidate.id] = candidate.design
        self._submit(self._save, candidate.id, candidate.design)

    def _submit(self, job, *args) -> None:
        self._jobs.append(self._writer.submit(job, *args))

    def _save(self, candidate_id: str, design: Design) -> None:
        if self._waiting.get(candidate_id) is not design:
            return
        path = self.path(candidate_id)
        path.parent.mkdir(exist_ok=True)
        part = path.with_suffix(".part")
        part.write_bytes(gzip.compress(design.model_dump_json().encode(), 6))
        os.replace(part, path)
        self._waiting.pop(candidate_id, None)

    def close(self) -> list[str]:
        """Finish all writes; returns what went wrong with them."""
        self._writer.shutdown(wait=True)
        self._waiting.clear()
        return sorted({str(e) for job in self._jobs if (e := job.exception())})

    def abandon(self) -> None:
        self._writer.shutdown(wait=False, cancel_futures=True)
