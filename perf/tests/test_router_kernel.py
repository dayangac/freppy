import random
import shutil

import pytest

from freppy.route.search import INF, ROOT2, Budget, OutOfWork, find_path, moves
from perf.router.fast import c_path

pytestmark = pytest.mark.skipif(not shutil.which("cc"), reason="needs a C compiler")


def answer(search, args, steps):
    budget = Budget(steps, INF)
    try:
        return search(*args, budget), budget.used
    except OutOfWork:
        return "out of work", budget.used


@pytest.mark.parametrize("steps", [10**9, 2500, 700])
def test_the_c_search_returns_the_same_paths_and_uses_the_same_work(steps):
    rng, ends = random.Random(1), set()
    for case in range(40):
        width, n = 60, 3600
        cost = [
            INF if rng.random() < 0.25 else rng.choice([1.0, 1.0, rng.uniform(1, 9)])
            for _ in range(2 * n)
        ]
        # find_path trusts its caller to block the border.
        for c in range(2 * n):
            x, y = c % n % width, c % n // width
            if x in (0, width - 1) or y in (0, width - 1):
                cost[c] = INF
        via = [INF if rng.random() < 0.5 else 6.0 for _ in range(n)] if case % 4 else None
        open_cells = [c for c in range(2 * n) if cost[c] != INF]
        sources = dict.fromkeys(rng.sample(open_cells, 3), 0.0)
        end = rng.choice(open_cells)
        goal = end % n % width, end % n // width
        tables = moves(width, 1.0, ROOT2), moves(width, ROOT2, 1.0)
        args = (cost, via, n, width, sources, {end: 0.0}, goal, tables, 1.2)
        expected = answer(find_path, args, steps)
        assert answer(c_path, args, steps) == expected
        ends.add(expected[0] if isinstance(expected[0], str) else type(expected[0]).__name__)
    assert "list" in ends
    assert steps > 3000 or "out of work" in ends
