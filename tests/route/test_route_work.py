import time
from types import SimpleNamespace

import pytest
from route_boards import generated

from freppy.machine import get_machine
from freppy.route import route, router, search

FAB = get_machine("generic-fab")


@pytest.fixture
def crowded(monkeypatch):
    """A board that uses up its whole allowance, which is where a time limit would show."""
    monkeypatch.setattr(router, "WORK", 150_000)
    return generated(30, wires=4)


def slow_clock(monkeypatch, factor):
    start = time.monotonic()
    fake = SimpleNamespace(monotonic=lambda: start + factor * (time.monotonic() - start))
    monkeypatch.setattr(search, "time", fake)
    monkeypatch.setattr(router, "time", fake)


def test_a_slow_machine_gives_the_same_board(crowded, monkeypatch):
    fast = route(crowded, FAB, seed=1, timeout=10_000)
    assert fast.unrouted and "route.timeout" not in {f.rule for f in fast.findings}
    slow_clock(monkeypatch, 100)
    slow = route(crowded, FAB, seed=1, timeout=10_000)
    assert slow.seconds > 10 * fast.seconds
    assert slow.design.model_dump_json() == fast.design.model_dump_json()
    assert slow.unrouted == fast.unrouted


def test_the_time_limit_is_reported_when_it_stops_the_search(crowded, monkeypatch):
    slow_clock(monkeypatch, 1000)
    result = route(crowded, FAB, timeout=60)
    assert [f.rule for f in result.findings].count("route.timeout") == 1
    assert not result.complete


def test_a_quick_board_says_nothing_about_time():
    assert route(generated(5), FAB).findings == []
