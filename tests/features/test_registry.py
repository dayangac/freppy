import asyncio

import httpx
import pytest
import typer
from fastapi import APIRouter
from pydantic import ValidationError
from typer.testing import CliRunner

from freppy.engine import Engine
from freppy.features import Feature, Source, registry
from freppy.models import Target
from freppy.server import create_app


def hello(engine):
    router = APIRouter()

    @router.get("/hello")
    def say() -> dict:
        return {"root": engine.root.name}

    return router


def explode(engine):
    raise RuntimeError("no router today")


@pytest.fixture
def use(monkeypatch):
    def put(**found):
        monkeypatch.setattr(
            registry, "_own", lambda: [(n, lambda f=f: f) for n, f in found.items()]
        )
        monkeypatch.setattr(registry, "entry_points", lambda group: [])
        registry.load_features.cache_clear()

    yield put
    registry.load_features.cache_clear()


def get(app, path):
    async def ask():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return await client.get(path)

    return asyncio.run(ask())


def test_endpoints_of_a_feature_and_the_ones_that_fail(use, tmp_path):
    use(
        good=Feature("good", "Good", "says hello", router=hello),
        bad=Feature("bad", "Bad", router=explode),
        wrong="not a feature",
    )
    app = create_app(Engine(tmp_path))
    assert get(app, "/api/x/good/hello").json() == {"root": tmp_path.name}
    listed = get(app, "/api/x").json()
    assert {f["name"] for f in listed["features"]} == {"good", "bad"}
    assert set(listed["broken"]) == {"bad", "wrong"}
    assert get(app, "/api/x/none").status_code == 404


def test_same_or_bad_names_are_left_out(use):
    use(a=Feature("same", "A"), b=Feature("same", "B"), c=Feature("../up", "C"))
    good, bad = registry.load_features()
    assert [f.title for f in good] == ["A"]
    assert set(bad) == {"b", "c"}


def test_commands_are_added(use):
    app = typer.Typer()

    @app.command()
    def first():
        pass

    def add(to):
        @to.command()
        def wave():
            typer.echo("waves")

    use(waver=Feature("waver", "Waver", commands=add))
    registry.feature_commands(app)
    assert "waves" in CliRunner().invoke(app, ["wave"]).output


def test_an_action_cannot_be_replaced(use):
    use(thief=Feature("thief", "Thief", actions=lambda: {"relayout": object()}))
    with pytest.raises(ValueError, match="taken"):
        registry.feature_actions({"relayout": object()})


@pytest.mark.parametrize(
    "names", [{}, {"run_id": "a", "design_path": "b"}, {"build_id": "a"}, {"candidate_id": "c"}]
)
def test_a_source_names_one_design(names):
    with pytest.raises(ValidationError):
        Source(**names)


def test_the_chat_can_open_the_tab_of_a_feature():
    assert Target(tab="x-make").tab == "x-make"
    with pytest.raises(ValidationError):
        Target(tab="x-<b>")
