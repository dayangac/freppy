from __future__ import annotations

import ctypes
import subprocess
import sys
from pathlib import Path

import numpy as np

FOUND, PAUSED, FULL = 1, 2, 3
# `find_path` reports its work to the budget in these units.
CHUNK = 2048
KEPT: list[tuple] = []


def step_arrays(tables) -> tuple:
    """The tables from `moves` as arrays, converted once for each router."""
    for held, arrays in KEPT:
        if held is tables:
            return arrays
    offsets, dirs = np.zeros((2, 9, 8), np.int64), np.zeros((2, 9, 8), np.int64)
    lengths, turns = np.zeros((2, 9, 8)), np.zeros((2, 9, 8))
    counts = np.zeros((2, 9), np.int64)
    for layer, table in enumerate(tables):
        for heading, row in enumerate(table):
            counts[layer, heading] = len(row)
            for m, step in enumerate(row):
                at = layer, heading, m
                offsets[at], lengths[at], dirs[at], turns[at] = step
    KEPT.insert(0, (tables, (offsets, lengths, dirs, turns, counts)))
    del KEPT[4:]
    return KEPT[0][1]


def drive(kernel, cost, via, sources, targets, budget, columns: bool):
    """Run a kernel in chunks, so the budget sees the same steps as in Python."""
    size = len(cost)
    starts = np.fromiter(sources, np.int64, len(sources))
    start_costs = np.fromiter(sources.values(), float, len(sources))
    goals = np.fromiter(targets, np.int64, len(targets))
    best, parent = np.full(size, np.inf), np.full(size, -1, np.int64)
    done, target = np.zeros(size, bool), np.zeros(size, bool)
    state = np.array([-1, -1, CHUNK], np.int64)
    cost = np.asarray(cost)
    via = None if via is None else np.asarray(via)
    room = max(4096, len(starts) + 16)
    # Four 8-byte fields: estimate, cost so far, cell, heading.
    heap = np.empty((4, room) if columns else (room, 4))
    while True:
        status = kernel(
            cost, via, starts, start_costs, goals, heap, best, parent, done, target, state
        )
        if status == FULL:
            heap = np.concatenate([heap, np.empty_like(heap)], axis=int(columns))
            continue
        budget.spend(CHUNK - int(state[2]))
        if status == PAUSED:
            state[2] = CHUNK
            continue
        if status != FOUND:
            return None
        path = [int(state[1])]
        while (up := int(parent[path[-1]])) >= 0:
            path.append(up)
        return path[::-1]


def numba_path(cost, via, n, width, sources, targets, goal, tables, weight, budget):
    from perf.router.kernel_numba import search

    steps = step_arrays(tables)
    none = np.empty(0)

    def kernel(cost, via, starts, start_costs, goals, heap, best, parent, done, target, state):
        f, g = heap[:2]
        cell, head = heap[2:].view(np.int64)
        return search(
            cost, none if via is None else via, via is not None, n, width, starts, start_costs,
            goals, *goal, *steps, weight, f, g, cell, head, best, parent, done, target, state,
            state[2],
        )  # fmt: skip

    return drive(kernel, cost, via, sources, targets, budget, columns=True)


def library() -> ctypes._CFuncPtr:
    source = Path(__file__).with_name("kernel.c")
    # Beside the results, which git ignores.
    built = (
        source.parents[1]
        / "results"
        / ("kernel.dylib" if sys.platform == "darwin" else "kernel.so")
    )
    built.parent.mkdir(exist_ok=True)
    if not built.exists() or built.stat().st_mtime < source.stat().st_mtime:
        # Fused multiply-add rounds differently from Python and could change a route.
        flags = ["-O2", "-ffp-contract=off", "-shared", "-fPIC"]
        subprocess.run(["cc", *flags, "-o", str(built), str(source), "-lm"], check=True)
    call = ctypes.CDLL(str(built)).search
    call.restype = ctypes.c_int64
    d, i, p = ctypes.c_double, ctypes.c_int64, ctypes.c_void_p
    call.argtypes = [p, p, i, i, p, p, i, p, i, i, i, p, p, p, p, p, d, p, i, p, p, p, p, p, i]
    return call


def c_path(cost, via, n, width, sources, targets, goal, tables, weight, budget):
    global CALL
    CALL = CALL or library()
    steps = [a.ctypes.data for a in step_arrays(tables)]

    def kernel(cost, via, starts, start_costs, goals, heap, best, parent, done, target, state):
        return CALL(
            cost.ctypes.data, None if via is None else via.ctypes.data, n, width,
            starts.ctypes.data, start_costs.ctypes.data, len(starts), goals.ctypes.data,
            len(goals), *goal, *steps, weight, heap.ctypes.data, len(heap), best.ctypes.data,
            parent.ctypes.data, done.ctypes.data, target.ctypes.data, state.ctypes.data,
            int(state[2]),
        )  # fmt: skip

    return drive(kernel, cost, via, sources, targets, budget, columns=False)


CALL = None
