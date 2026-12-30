import pytest
from build_helpers import Author, candidate
from test_relayout import made

from freppy.engine import Conflict
from freppy.models import Node

OPEN = ("GND", Node(ref="J1", pin="1"), Node(ref="U1", pin="1"))


async def test_an_edited_board_becomes_a_version_without_a_search(tmp_path):
    author, builds, old = await made(tmp_path)
    before = (builds.dir / old.id / "run.json").read_bytes()
    new = builds.adopt(old.id, candidate("e1", note="moved J1"))
    new = await builds.wait(new.id)
    assert (new.status, new.best, new.parent, new.kicad) == ("passed", "e1", old.id, "accepted")
    assert (len(author.calls), author.relaid, new.usage.cost_usd) == (1, [], 0)
    assert builds.board(new.id).exists()
    assert (builds.dir / old.id / "run.json").read_bytes() == before
    again = builds.relayout(new.id, layers=1)
    assert again.parent == new.id


async def test_a_version_keeps_the_layers_and_size_that_it_was_made_with(tmp_path):
    _, builds, old = await made(tmp_path)
    same = await builds.wait(builds.adopt(old.id, candidate("e1")).id)
    assert same.config == old.config
    other = builds.adopt(old.id, candidate("e2"), outline={"width": 50, "height": 40}, layers=2)
    other = await builds.wait(other.id)
    assert (other.config.layers, other.config.outline.width) == (2, 50)
    assert builds.get(old.id).config == old.config


async def test_an_edited_board_that_kicad_rejects_fails(tmp_path):
    author, builds, old = await made(tmp_path)
    author.rejects = {"e1"}
    new = await builds.wait(builds.adopt(old.id, candidate("e1", score=77.0)).id)
    assert (new.status, new.kicad) == ("failed", "rejected")


async def test_an_edited_board_cannot_be_searched_again(tmp_path):
    _, builds, old = await made(tmp_path)
    new = await builds.wait(builds.adopt(old.id, candidate("e1")).id)
    with pytest.raises(Conflict, match="by hand"):
        builds.start(new.id)
    assert builds.board(new.id).exists()


@pytest.mark.parametrize("bad", [{"legal": False}, {"design": False}, {"unrouted": [OPEN]}])
async def test_only_a_finished_board_becomes_a_version(tmp_path, bad):
    _, builds, old = await made(tmp_path, Author(candidate("c1")))
    with pytest.raises(Conflict, match="finished"):
        builds.adopt(old.id, candidate("e1", **bad))
