from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from typer import Typer
from typer.testing import CliRunner

from freppy.chat.actions import ActionError
from freppy.features.blocks import check, feature, library
from freppy.features.blocks.actions import AddBlock, actions, add_block
from freppy.features.blocks.library import CheckLine, Record, digest, get_block, load_blocks
from freppy.models import Candidate, Design
from freppy.review.fetch import DatasheetError


@pytest.fixture
def client():
    from freppy.engine.errors import NotFound

    app = FastAPI()
    app.include_router(feature.router(None))

    @app.exception_handler(NotFound)
    async def missing(request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": str(exc)}, 404)

    return TestClient(app)


def test_the_list_and_one_block(client):
    rows = client.get("/list").json()
    assert {r["id"] for r in rows} == set(load_blocks())
    one = client.get("/block/buck-5v").json()
    assert one["block"]["facts"][0]["page"] and one["settled"]["values"]["L1"]
    assert client.get("/block/..%2Fsecret").status_code == 404
    assert client.get("/block/nothing").status_code == 404


def test_parameters_are_settled_or_refused_with_a_reason(client):
    url = "/block/ldo-3v3-ap2112k/settle"
    assert client.post(url, json={"params": {"load_a": 0.1}}).json()["problem"] == ""
    said = client.post(url, json={"params": {"load_a": 0.6}}).json()
    assert "too hot" in said["problem"] and not said["values"]
    assert client.post(url, json={"params": {"load_a": "much"}}).status_code == 422


def test_the_board_of_an_older_version_is_not_shown(client, monkeypatch, tmp_path):
    monkeypatch.setattr(library, "RECORDS", tmp_path)
    monkeypatch.setattr(check, "RECORDS", tmp_path)
    block = get_block("usb-c-5v")
    line = CheckLine(check="pins", result="passed")
    board = Design(name="b", format="kicad", source="/somewhere/private")
    check.save_record(block, Record(digest=digest(block), lines=[line]), board)
    assert client.get("/block/usb-c-5v/board").json()["source"] == "usb-c-5v alone"
    (tmp_path / "usb-c-5v.json").write_text(Record(digest="old", lines=[line]).model_dump_json())
    assert client.get("/block/usb-c-5v/board").status_code == 404


class Chat:
    def __init__(self):
        self.asked = []

    def plan(self, build):
        return "a lamp", ["make it red"]

    async def build(self, *args, blocks):
        self.asked.append(args)
        self.blocks = blocks
        return SimpleNamespace(summary="built")


async def test_the_chat_can_add_a_block_and_refuses_what_it_cannot_do(monkeypatch):
    states = {"buck-5v": "checked by code"}
    monkeypatch.setattr("freppy.features.blocks.actions.status_of", lambda b: states.get(b.id, "draft"))
    chat = Chat()
    await add_block(chat, AddBlock(block="buck-5v", params=[{"name": "vin_v", "value": 24}]))
    description, changes, layouts, build = chat.asked[0]
    assert description == "a lamp" and changes[0] == "make it red" and layouts == 1 and not build
    assert "buck-5v with vin_v = 24" in changes[1] and chat.blocks == ["buck-5v"]
    await add_block(chat, AddBlock(block="5 V from 12 or 24 V (buck converter)"))
    assert "block buck-5v in place" in chat.asked.pop()[1][1]
    with pytest.raises(ActionError, match="7 to 28 V"):
        await add_block(chat, AddBlock(block="buck-5v", params=[{"name": "vin_v", "value": 48}]))
    with pytest.raises(ActionError, match="no block 'fusion'.*ids: buck-3v3"):
        await add_block(chat, AddBlock(block="fusion"))
    with pytest.raises(ActionError, match="draft"):
        await add_block(chat, AddBlock(block="rp2040"))
    assert len(chat.asked) == 1
    assert actions()["add_block"].job and not actions()["add_block"].free


async def test_no_money_is_spent_when_builds_cannot_take_a_block():
    class Old(Chat):
        async def build(self, *args):
            self.asked.append(args)

    chat = Old()
    with pytest.raises(ActionError, match="nothing was started"):
        await add_block(chat, AddBlock(block="buck-5v"))
    assert not chat.asked


def test_the_command_lists_and_checks_on_paper():
    app = Typer()
    feature.commands(app)
    app.command()(lambda: None)
    done = CliRunner().invoke(app, ["blocks", "list"])
    assert done.exit_code == 0 and "rp2040" in done.output
    assert "page" in CliRunner().invoke(app, ["blocks", "show", "buck-5v"]).output


def test_a_kept_board_that_was_edited_is_never_replaced(monkeypatch, tmp_path):
    searches = []

    async def laid_out(plan, machine, **more):
        searches.append(machine.name)
        design = Design(name="b", format="kicad", source="made")
        return [Candidate(id="c1", legal=True, design=design)]

    def exported(modules, design, path, machine):
        path.parent.mkdir(parents=True)
        path.write_text("made by freppy")
        return [], None

    monkeypatch.setattr(check, "relayout", laid_out)
    monkeypatch.setattr("freppy.engine.drc.export_and_check", exported)
    monkeypatch.setattr(check, "load_pdf", offline)
    app = Typer()
    feature.commands(app)
    app.command()(lambda: None)
    keep = tmp_path / "boards"
    order = ["blocks", "check", "usb-c-5v", "--keep", str(keep)]
    first = CliRunner().invoke(app, order)
    board = keep / "usb-c-5v-jlcpcb-2layer-0" / "board.kicad_pcb"
    assert board.read_text() == "made by freppy", first.output
    board.write_text("edited by hand")
    before = len(searches)
    again = CliRunner().invoke(app, ["blocks", "check", "buck-5v", *order[2:]])
    assert again.exit_code == 1 and len(searches) == before
    assert str(board.parent) in again.output.replace("\n", "")
    assert board.read_text() == "edited by hand"
    assert not list(keep.glob("buck-5v*"))


async def offline(url, roots, cache):
    raise DatasheetError("offline")
