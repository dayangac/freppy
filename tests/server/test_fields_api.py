import httpx
import pytest
from build_helpers import Author, candidate
from engine_helpers import World, design

from freppy.engine import Engine
from freppy.models import Board, Machine, Pad
from freppy.server import create_app, fields


def with_board():
    d = design()
    d.parts[1].footprint = "R_0603"
    pads = [
        Pad(ref="R1", number=n, net=net, x=x, y=5, width=1, height=1, layers=["F.Cu"])
        for n, net, x in (("1", "VCC", 3), ("2", "GND", 6))
    ]
    d.board = Board(layers=["F.Cu", "B.Cu"], pads=pads, outline=[[(0, 0), (9, 0), (9, 9), (0, 9)]])
    return d


@pytest.fixture
def boards(api, monkeypatch):
    made = []
    real = fields.field_map
    monkeypatch.setattr(fields, "field_map", lambda *a: made.append(a[1:]) or real(*a))
    a = api(World(design=with_board()))
    a.made = made
    return a


PATH = {"design_path": "tiny.kicad_sch"}


async def get(a, params, part=""):
    return await a.http.get(f"/api/fields{part}", params=params)


async def test_map_of_a_path_is_kept(boards):
    first = await get(boards, {**PATH, "layer": "F.Cu", "px": 100})
    assert first.status_code == 200, first.text
    m = first.json()
    assert (m["layer"], m["layers"], m["nets"]) == ("F.Cu", ["F.Cu", "B.Cu"], ["GND", "VCC"])
    assert (m["width"], m["height"], m["min_gap"]) == (100, 100, None)
    assert (await get(boards, {**PATH, "px": 100})).json() == m
    assert boards.made == [("F.Cu", 100)]
    assert boards.world.counts["load"] == 1
    boards.world.design.board.pads[0].x = 2
    (boards.engine.root / "tiny.kicad_sch").write_text("(kicad_sch new)")
    assert (await get(boards, {**PATH, "px": 100})).json() != m
    assert len(boards.made) == 2
    for px in range(20, 20 + fields.KEEP):
        await get(boards, {**PATH, "px": px})
    boards.made.clear()
    await get(boards, {**PATH, "px": 100})
    assert len(boards.made) == 1


async def test_machine_sets_the_gap(boards, monkeypatch):
    mill = Machine(name="mill", kind="mill", max_layers=2, min_track=0.2, min_gap=0.25, min_drill=1)
    monkeypatch.setattr(boards.engine.modules, "list_machines", lambda: [mill], raising=False)
    assert (await get(boards, {**PATH, "px": 50, "machine": "mill"})).json()["min_gap"] == 0.25
    assert (await get(boards, {**PATH, "px": 50})).json()["min_gap"] is None
    assert (await get(boards, {**PATH, "px": 50, "machine": "x"})).status_code == 400


async def test_run_and_part(boards):
    run_id = await boards.start()
    await boards.engine.wait(run_id)
    assert (await get(boards, {"run_id": run_id, "px": 50})).status_code == 200
    late = await get(boards, {"run_id": run_id, "version": "repaired"})
    assert late.status_code == 404
    part = await get(boards, {"run_id": run_id, "ref": "R1"}, "/part")
    assert part.json()["footprint"] == "R_0603"
    assert part.json()["text"].startswith("union(\n  rect(1, 1) at (3, 5),  # 1\n")
    assert (await get(boards, {"run_id": run_id, "ref": "U1"}, "/part")).status_code == 404
    assert (await get(boards, {"run_id": run_id}, "/part")).status_code == 422


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({}, 400),
        ({**PATH, "run_id": "x"}, 400),
        ({"build_id": "x"}, 400),
        ({**PATH, "candidate_id": "c1"}, 400),
        ({"design_path": "../x.kicad_pcb"}, 400),
        ({"design_path": ".freppy"}, 400),
        ({"run_id": "nope"}, 404),
        ({"build_id": "nope", "candidate_id": "c1"}, 404),
        ({"run_id": "../..", "version": "x"}, 422),
        ({**PATH, "layer": "In9.Cu"}, 400),
        ({**PATH, "px": 5000}, 400),
        ({**PATH, "px": "wide"}, 422),
    ],
)
async def test_bad_requests(boards, params, status):
    assert (await get(boards, params)).status_code == status


async def test_design_without_a_board(api):
    assert (await get(api(), PATH)).status_code == 404


async def test_candidate_of_a_build(tmp_path):
    author = Author(candidate("c1"))
    engine = Engine(tmp_path, author.modules())
    transport = httpx.ASGITransport(create_app(engine, dist=tmp_path / "dist"))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as http:
        build = engine.builds.start(engine.builds.create("a blinky").id)
        await engine.builds.wait(build.id)
        for candidate_id, status in (("c1", 200), ("c9", 404)):
            params = {"build_id": build.id, "candidate_id": candidate_id, "px": 50}
            reply = await http.get("/api/fields", params=params)
            assert reply.status_code == status, reply.text


async def test_picture_and_program(boards):
    whole = await get(boards, {**PATH, "px": 90}, "/picture")
    assert whole.headers["content-type"] == "image/png"
    assert whole.content.startswith(b"\x89PNG")
    assert whole.headers["x-box"].startswith("-0.500000,-0.500000,9.5")
    small = await get(boards, {**PATH, "px": 90, "box": "2,4,4,6", "layers": "F.Cu"}, "/picture")
    assert small.headers["x-box"] == "2.000000,4.000000,4.000000,6.000000"
    assert small.content != whole.content
    for bad in ({"box": "1,2,3"}, {"box": "a,b,c,d"}, {"box": "4,4,2,2"}, {"layers": "X"}):
        assert (await get(boards, {**PATH, **bad}, "/picture")).status_code == 400
    lines = (await get(boards, PATH, "/program")).json()["lines"]
    assert lines[1]["text"] == "R1.1  rect(1, 1) at (3, 5)  VCC"
