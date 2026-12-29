from __future__ import annotations

from types import SimpleNamespace

import pytest

from freppy.chat.actions import ActionError
from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.features.edit.actions import ACTIONS, EditLayout, edit_layout
from freppy.features.edit.router import desk_of
from freppy.features.source import Source

from .boards import small_board


@pytest.fixture
def agent(tmp_path):
    (tmp_path / "small.kicad_pcb").write_text("(kicad_pcb)")
    engine = Engine(tmp_path, Modules(load=lambda path: small_board()))
    return SimpleNamespace(
        engine=engine, focus=lambda: "check", active_design=lambda: "small.kicad_pcb"
    )


async def session_of(agent):
    return (await desk_of(agent.engine).open(Source(design_path="small.kicad_pcb")))[1]


async def test_move_a_part_to_an_edge_and_lock_it(agent):
    await edit_layout(agent, EditLayout(do="route"))
    done = await edit_layout(agent, EditLayout(do="move", parts=["R1"], to_edge="left", lock=True))
    s = await session_of(agent)
    x0 = s.state().frames["R1"].box_at(s.state().place("R1"))[0]
    assert 0 < x0 < 1.5
    assert s.state().locked == {"R1"}
    assert done.data["finished"] and not done.data["saved"]
    assert done.targets[0].tab == "x-edit"


@pytest.mark.parametrize(
    "args",
    [
        {"do": "move", "parts": ["R9"], "right": 1},
        {"do": "move", "parts": ["R1"]},
        {"do": "turn"},
        {"do": "delete_tracks"},
        {"do": "route", "net": "NOPE"},
        {"do": "undo"},
    ],
)
async def test_what_cannot_be_done_is_said_and_changes_nothing(agent, args):
    with pytest.raises(ActionError):
        await edit_layout(agent, EditLayout(**args))
    assert (await session_of(agent)).at == 0


async def test_a_request_that_fails_halfway_leaves_nothing_behind(agent):
    await edit_layout(agent, EditLayout(do="lock", parts=["R2"]))
    with pytest.raises(ActionError, match="R2 is locked"):
        await edit_layout(agent, EditLayout(do="move", parts=["R1", "R2"], to_edge="right"))
    assert (await session_of(agent)).at == 1


def test_only_saving_may_write_and_says_so():
    assert "only when the user asks" in ACTIONS["save_edited_layout"].about
