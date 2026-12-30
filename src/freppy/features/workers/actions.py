from __future__ import annotations

from typing import Any

from ...chat.actions import Action, NoArgs, Outcome
from .choose import SHIPPED
from .health import list_workers, where
from .router import rules_view
from .settings import load_settings


async def show_models(agent: Any, args: NoArgs) -> Outcome:
    settings = load_settings()
    found = await list_workers(settings)
    rules = rules_view(agent.engine)
    # The notes stay out: they reach the model only inside their untrusted wrapper.
    data = {
        "this_chat_uses": agent.chat.config.model,
        "default": where(settings.default or SHIPPED, settings),
        "other_jobs": {job: where(c, settings) for job, c in settings.jobs.items()},
        "workers": [
            {"name": w.worker, "state": w.state, "ready": w.ready, "price": w.price, "model_runs": w.model_runs,
             "problem": w.problem}
            for w in found
        ],
        "project_limits": rules["limits"],
        "to_change": "Only the user can change this. The page Integrations connects a program or an "
        "address; the page Models says which model does which job.",
    }  # fmt: skip
    return Outcome(f"{sum(w.ready for w in found)} of {len(found)} workers ready", data)


ACTIONS = {
    "show_models": Action(
        NoArgs,
        "tell which models are set up, which one does which job, and the limits of the project",
        show_models,
        free=True,
    )
}
