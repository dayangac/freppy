from __future__ import annotations

import numpy as np
from numba import njit

ROOT2 = 2**0.5
FOUND, NONE, PAUSED, FULL = 1, 0, 2, 3


@njit(cache=True)
def _less(f, g, cell, head, a, b):
    if f[a] != f[b]:
        return f[a] < f[b]
    if g[a] != g[b]:
        return g[a] < g[b]
    if cell[a] != cell[b]:
        return cell[a] < cell[b]
    return head[a] < head[b]


@njit(cache=True)
def _swap(f, g, cell, head, a, b):
    f[a], f[b] = f[b], f[a]
    g[a], g[b] = g[b], g[a]
    cell[a], cell[b] = cell[b], cell[a]
    head[a], head[b] = head[b], head[a]


@njit(cache=True)
def _push(f, g, cell, head, size, vf, vg, vc, vh):
    f[size], g[size], cell[size], head[size] = vf, vg, vc, vh
    k = size
    while k:
        up = (k - 1) >> 1
        if not _less(f, g, cell, head, k, up):
            break
        _swap(f, g, cell, head, k, up)
        k = up
    return size + 1


@njit(cache=True)
def _drop(f, g, cell, head, size):
    """Move the smallest entry to the end of the heap and shorten it."""
    size -= 1
    _swap(f, g, cell, head, 0, size)
    k = 0
    while True:
        low = 2 * k + 1
        if low >= size:
            break
        if low + 1 < size and _less(f, g, cell, head, low + 1, low):
            low += 1
        if not _less(f, g, cell, head, low, k):
            break
        _swap(f, g, cell, head, low, k)
        k = low
    return size


@njit(cache=True)
def _guess(cell, n, width, gx, gy, weight, k):
    c = cell % n
    dx, dy = abs(c % width - gx), abs(c // width - gy)
    return weight * (dx + dy + k * min(dx, dy))


@njit(cache=True)
def search(
    cost, via, two_layers, n, width, starts, start_costs, goal_cells, gx, gy,
    offsets, lengths, dirs, turns, counts, weight,
    f, g, cell, head, best, parent, done, target, state, budget,
):  # fmt: skip
    """The loop of `find_path`, at most `budget` cells at a time.

    `state` keeps the heap size, the cell where the search ended, and the budget left.
    """
    k = ROOT2 - 2
    size = state[0]
    if size < 0:
        size = 0
        for t in goal_cells:
            target[t] = True
        for a in range(len(starts)):
            i, c = starts[a], start_costs[a]
            best[i] = c
            size = _push(
                f, g, cell, head, size, c + _guess(i, n, width, gx, gy, weight, k), c, i, 8
            )
    while size:
        if size + 9 >= len(f):
            state[0], state[2] = size, budget
            return FULL
        if budget == 0:
            state[0], state[2] = size, 0
            return PAUSED
        size = _drop(f, g, cell, head, size)
        gi, i, heading = g[size], cell[size], head[size]
        if done[i]:
            continue
        done[i] = True
        if target[i]:
            state[1], state[2] = i, budget
            return FOUND
        budget -= 1
        layer = 0 if i < n else 1
        for m in range(counts[layer, heading]):
            j = i + offsets[layer, heading, m]
            c = cost[j]
            if c == np.inf or done[j]:
                continue
            new = gi + lengths[layer, heading, m] * c + turns[layer, heading, m]
            if new < best[j]:
                best[j] = new
                parent[j] = i
                size = _push(
                    f, g, cell, head, size,
                    new + _guess(j, n, width, gx, gy, weight, k), new, j, dirs[layer, heading, m],
                )  # fmt: skip
        if two_layers:
            c = via[i % n]
            if c != np.inf:
                j = i % n if i >= n else i % n + n
                new = gi + c
                if not done[j] and cost[j] != np.inf and new < best[j]:
                    best[j] = new
                    parent[j] = i
                    size = _push(
                        f, g, cell, head, size,
                        new + _guess(j, n, width, gx, gy, weight, k), new, j, 8,
                    )  # fmt: skip
    state[2] = budget
    return NONE
