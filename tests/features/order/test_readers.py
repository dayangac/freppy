import math

import numpy as np
import pytest

from freppy.features.order.area import Area, Grid, blob, farthest
from freppy.features.order.gerber import GerberError, read_drill, read_gerber

HEAD = "%FSLAX46Y46*%%MOMM*%%LPD*%G01*"


def gerber(body, head=HEAD):
    return read_gerber(f"{head}\n{body}\nM02*\n")


def test_flash_line_region_and_arc():
    g = gerber(
        "%ADD10C,0.5*%%ADD11R,2X1*%D10*X0Y0D02*X3000000D01*D11*X5000000Y2000000D03*"
        "G36*X0Y-1000000D02*X2000000D01*Y-3000000D01*X0Y-1000000D01*G37*"
        "D10*G75*X1000000Y0D02*G03*X-1000000Y0I-1000000J0D01*"
    )
    line, rect, region, *arc = g.blobs
    assert line.points.tolist() == [[0, 0], [3, 0]] and line.radius == 0.25
    assert rect.box == pytest.approx((4, -2.5, 6, -1.5))
    assert region.box == pytest.approx((0, 1, 2, 3))
    tops = min(b.points[:, 1].min() for b in arc)
    assert tops == pytest.approx(-1, abs=1e-3)  # counter-clockwise goes over the top


def test_macro_with_arithmetic():
    g = gerber("%AMX*1,1,$1x2,$2-1,0*21,1,2,1,0,0,90*%%ADD10X,0.5X4*%D10*X0Y0D03*")
    circle, box = g.blobs
    assert circle.radius == 0.5 and circle.points.tolist() == [[3, 0]]
    assert box.box == pytest.approx((-0.5, -1, 0.5, 1))


@pytest.mark.parametrize(
    "body",
    [
        "%LPC*%",
        "%ADD10C,1X0.5*%D10*X0Y0D03*",
        "%SRX2Y2I1J1*%",
        "D12*",
        "%AMX*1,0,1,0,0*%%ADD10X*%D10*X0Y0D03*",
        "%AMX*1,1,__import__(1),0,0*%%ADD10X*%D10*X0Y0D03*",
        "G02*X1Y1I1J1D01*",
        "hello*",
    ],
)
def test_what_it_does_not_know_is_an_error(body):
    with pytest.raises(GerberError):
        gerber(body)


def test_a_cut_off_file_is_an_error():
    with pytest.raises(GerberError, match="early"):
        read_gerber(HEAD + "%ADD10C,1*%D10*X0Y0D03*")


def test_drill_slot_and_units():
    holes = read_drill(
        "M48\n; #@! TF.FileFunction,Plated,1,2,PTH\nFMAT,2\nINCH\nT1C0.1\n%\nG90\nG05\nT1\n"
        "X1.0Y-1.0\nX0.0Y0.0G85X1.0Y0.0\nM30\n"
    )
    assert (holes[0].x, holes[0].y, holes[0].diameter) == pytest.approx((25.4, 25.4, 2.54))
    assert (holes[1].x, holes[1].x2) == pytest.approx((0, 25.4))


def test_drill_without_decimals_is_refused():
    with pytest.raises(GerberError):
        read_drill(
            "M48\n; #@! TF.FileFunction,Plated,1,2,PTH\nMETRIC\nT1C0.1\n%\nT1\nX100Y100\nM30\n"
        )


def test_largest_difference_is_exact():
    a = Area([blob([(0, 0), (10, 0), (10, 10), (0, 10)])])
    b = Area([blob([(0, 0), (10, 0), (10, 10.03), (0, 10.03)])])
    grid = Grid((-1, -1, 11, 11), 0.05)
    assert farthest(a, b, grid)[0] < 1e-9
    assert farthest(b, a, grid)[0] == pytest.approx(0.03)


def test_a_filled_hole_in_a_pour_is_found():
    ring = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 5), (4, 5), (4, 6), (6, 6), (6, 4), (4, 4),
            (4, 5), (0, 5)]  # fmt: skip
    whole = Area([blob([(0, 0), (10, 0), (10, 10), (0, 10)])])
    gap, at = farthest(whole, Area([blob(ring)]), Grid((0, 0, 10, 10), 0.05))
    assert gap == pytest.approx(1, abs=0.06)
    assert math.dist(at, (5, 5)) < 0.1


def test_big_polygons_are_measured_like_small_ones():
    a = np.linspace(0, 2 * math.pi, 500, endpoint=False)
    disc = Area([blob(np.column_stack([10 * np.cos(a), 10 * np.sin(a)]))])
    points = np.array([(0, 0), (9.9, 0), (10.5, 0), (0, -12.0)])
    assert disc.distance(points, 5) == pytest.approx([0, 0, 0.5, 2], abs=1e-3)
