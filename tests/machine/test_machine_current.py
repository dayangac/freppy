from __future__ import annotations

import math

import pytest

from freppy.checks.rules.power import _ampacity
from freppy.machine.current import PLATING_UM, carries, drill_for, width_for


@pytest.mark.parametrize("outer", [True, False])
def test_the_formula_is_the_one_of_the_circuit_check(outer):
    assert carries(0.5, 35, outer, 40) == pytest.approx(_ampacity(0.5, 0.035, outer, 40))


def test_known_widths():
    assert width_for(1) == pytest.approx(0.20, abs=0.01)
    assert width_for(3) == pytest.approx(0.90, abs=0.01)
    assert carries(width_for(2.5, 70), 70) == pytest.approx(2.5)
    assert width_for(2, 70) == pytest.approx(width_for(2) / 2)


def test_a_via_has_the_copper_of_its_track():
    drill = drill_for(0.9)
    assert math.pi * drill * PLATING_UM == pytest.approx(0.9 * 35)
