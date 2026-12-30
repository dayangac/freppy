from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response
from pydantic import ValidationError

from ...engine.errors import Conflict
from ...engine.modules import check_model
from ...models import Model
from .choose import SHIPPED, maker_applies, open_worker
from .health import account, check_endpoint, list_workers
from .kicad import kicad_state
from .programs import PROGRAMS, view_of
from .rules import FILE, Rules, RulesError, read_rules
from .settings import HTTP, Settings, load_settings, revision_of, save_settings
from .signin import SignIn

PRESETS = [
    {"name": "ollama", "address": "http://localhost:11434/v1"},
    {"name": "lm-studio", "address": "http://localhost:1234/v1"},
    {"name": "vllm", "address": "http://localhost:8000/v1"},
]


class Check(Model):
    """`address` repeats what the user saw, so nothing is sent to an address that changed since."""

    worker: str
    address: str


class Start(Model):
    worker: str


def checked(settings: Settings) -> Settings:
    """Raises ValueError if a job names a worker or model that cannot be used."""
    for choice in [settings.default, *settings.jobs.values()]:
        if choice:
            check_model(choice.model)
            open_worker(choice, settings)
    return settings


def rules_view(engine: Any) -> dict[str, Any]:
    try:
        rules = read_rules(engine.root)
    except RulesError as exc:
        return {"file": FILE, "found": True, "error": str(exc), "limits": [], "ignored": []}
    if rules is None:
        return {"file": FILE, "found": False, "error": None, "limits": [], "ignored": []}
    return {
        "file": FILE, "found": True, "error": None, "limits": limit_lines(rules),
        "prefer": rules.prefer.model_dump(), "notes": rules.notes, "ignored": rules.ignored,
        "maker_applies": bool(rules.prefer.maker)
        and maker_applies(rules.prefer.maker, "generic-fab", engine.modules.get_machine),
    }  # fmt: skip


def limit_lines(rules: Rules) -> list[dict[str, str]]:
    names = {
        "min_track": "Smallest track", "min_gap": "Smallest gap", "min_drill": "Smallest hole",
        "edge_clearance": "Copper to edge", "max_layers": "Most copper layers",
        "min_passive": "Smallest resistor or capacitor",
    }  # fmt: skip
    found = rules.limits.model_dump(exclude_none=True)
    return [
        {"name": names[k], "value": f"{v} mm" if isinstance(v, float) else str(v), "from": FILE}
        for k, v in found.items()
    ]


def make_router(engine: Any) -> APIRouter:
    router = APIRouter()
    signing = SignIn()

    def view(settings: Settings, workers: list[Any]) -> dict[str, Any]:
        return {
            "workers": [w.shown() for w in workers],
            "settings": settings.model_dump() | {"revision": revision_of(settings)},
            "shipped": SHIPPED.model_dump(),
            "presets": [p for p in PRESETS if p["name"] not in settings.endpoints],
            "programs": [view_of(p) for p in PROGRAMS.values()],
        }

    @router.get("")
    async def listing(fresh: bool = False, waiting: bool = False) -> dict[str, Any]:
        settings = load_settings()
        return view(settings, await list_workers(settings, fresh=fresh, waiting=waiting))

    @router.get("/account")
    async def told(worker: str, response: Response) -> dict[str, str]:
        response.headers["cache-control"] = "no-store"
        return {"account": await account(worker)}

    @router.post("/check")
    async def check(body: Check) -> dict[str, Any]:
        name = body.worker.removeprefix(HTTP)
        endpoint = load_settings().endpoints.get(name)
        if endpoint is None or not body.worker.startswith(HTTP):
            raise ValueError("no such address in the settings")
        if endpoint.address != body.address:
            raise ValueError("the address has changed; load the page again")
        state = await check_endpoint(name, endpoint)
        return state.shown()

    @router.get("/kicad")
    def kicad() -> dict[str, Any]:
        return kicad_state()

    @router.get("/signin")
    async def signin() -> dict[str, Any]:
        return signing.view()

    @router.post("/signin")
    async def start(body: Start) -> dict[str, Any]:
        return signing.start(body.worker)

    @router.post("/signin/cancel")
    async def cancel() -> dict[str, Any]:
        return await signing.cancel()

    @router.post("/settings")
    async def save(body: dict[str, Any]) -> dict[str, Any]:
        """`revision` is that of the settings that the caller changed; without it, of none."""
        loaded = body.pop("revision", revision_of(Settings()))
        try:
            settings = checked(Settings.model_validate(body))
        except ValidationError as exc:
            # The rejected value may be a key that was typed into the wrong field.
            first = exc.errors(include_input=False)[0]
            raise ValueError(first["msg"].removeprefix("Value error, ")) from None
        if loaded != revision_of(load_settings()):
            raise Conflict(
                "The settings were changed in another place after this page loaded them. "
                "Look at them again, then repeat your change."
            )
        save_settings(settings)
        return view(settings, await list_workers(settings))

    @router.get("/rules")
    def rules() -> dict[str, Any]:
        return rules_view(engine)

    return router
