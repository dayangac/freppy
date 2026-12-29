from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Request

from ...models import Model
from . import edits
from .built import Built, planned_and_built
from .chat import put_aside, start
from .model import BoardPlan
from .store import Plans, PlanSettings, load_settings, save_settings

if TYPE_CHECKING:
    from ...engine import Engine


class Edits(Model):
    edits: list[edits.Edit]


class PlanView(Model):
    """The plan without the raw answer of the model, and what came of it."""

    plan: BoardPlan
    blocked: str = ""
    built: Built | None = None


def _view(plan: BoardPlan, built: Built | None = None) -> PlanView:
    blocked = "" if plan.build_id or plan.impossible else edits.blocked(plan)
    return PlanView(plan=plan.model_copy(update={"spec": {}}), blocked=blocked, built=built)


def router(engine: Engine) -> APIRouter:
    api, plans = APIRouter(), Plans(engine.root)

    # The fixed path comes first, or it would be read as the id of a plan.
    @api.get("/settings")
    def settings() -> PlanSettings:
        return load_settings()

    @api.post("/settings")
    def set_settings(body: PlanSettings) -> PlanSettings:
        return save_settings(body)

    @api.get("/{plan_id}")
    async def plan(plan_id: str) -> PlanView:
        found = plans.get(plan_id)
        return _view(found, await planned_and_built(engine, found))

    @api.post("/{plan_id}/edits")
    async def change(plan_id: str, body: Edits) -> PlanView:
        changed = edits.edit(plans.get(plan_id), body.edits)
        engine.builds.check_shape(_shape(changed))
        return _view(plans.save(changed))

    @api.post("/{plan_id}/build")
    async def build(plan_id: str, request: Request) -> PlanView:
        return _view(start(request.app.state.chats, plan_id))

    @api.post("/{plan_id}/decline")
    async def decline(plan_id: str) -> PlanView:
        return _view(put_aside(engine, plan_id))

    return api


def _shape(plan: BoardPlan) -> Any:
    from ...models import BuildConfig

    return edits.build_config(plan, BuildConfig())
