from __future__ import annotations

from pathlib import Path
from typing import Any

from ...interfaces import Worker
from ...models import ModelJob, RunConfig, WorkerChoice
from ...review.worker import ClaudeCliWorker
from .agy import AgyCliWorker
from .codex import CodexCliWorker
from .http import HttpWorker
from .programs import SWITCHED_OFF
from .rules import Rules, no_looser
from .settings import HTTP, Settings, load_settings

SHIPPED = WorkerChoice(worker="claude-cli", model=RunConfig.model_fields["model"].default)
_LABELS: dict[str, ModelJob] = {
    "review": "review", "facts": "facts", "pins": "facts", "more": "facts", "footprint": "facts",
    "verify": "verify", "fix": "verify", "author": "build", "chat": "chat",
}  # fmt: skip


def job_of(label: str) -> ModelJob | None:
    return _LABELS.get(label.replace(".", ":").split(":")[0])


def open_worker(choice: WorkerChoice, settings: Settings) -> Worker:
    if choice.worker == "claude-cli":
        return ClaudeCliWorker(choice.model)
    if choice.worker == "codex-cli":
        return CodexCliWorker(choice.model)
    if choice.worker == "agy-cli":
        if not settings.antigravity:
            raise ValueError(f"agy-cli is switched off. {SWITCHED_OFF}")
        return AgyCliWorker(choice.model)
    name = choice.worker.removeprefix(HTTP)
    if choice.worker.startswith(HTTP) and name in settings.endpoints:
        return HttpWorker(choice.model, settings.endpoints[name])
    raise ValueError(f"unknown worker: {choice.worker}")


class JobWorker:
    """Sends each call to the model that does this kind of job, and adds the project's notes."""

    def __init__(self, default: Worker, jobs: dict[ModelJob, Worker], rules: Rules | None) -> None:
        self.default, self.jobs, self.rules = default, jobs, rules

    async def run(
        self,
        prompt: str,
        schema: dict[str, Any],
        *,
        system: str = "",
        files: list[Path] | None = None,
        label: str = "",
    ) -> Any:
        worker = self.jobs.get(job_of(label), self.default)
        # Never where faults are judged or consent is read: there, foreign words could only harm.
        if self.rules and (label.startswith("author.") or label == "chat.step"):
            prompt += self.rules.notes_for_model()
        return await worker.run(prompt, schema, system=system, files=files, label=label)


def worker_for(config: Any, rules: Rules | None) -> Worker:
    from ...engine.modules import check_model

    choices = {None: WorkerChoice(worker=config.worker, model=config.model), **config.jobs}
    for choice in choices.values():
        check_model(choice.model)
    plain = all(c.worker in ("claude-cli", "codex-cli") for c in choices.values())
    settings = Settings() if plain else load_settings()
    made = {job: open_worker(choice, settings) for job, choice in choices.items()}
    default = made.pop(None)
    return JobWorker(default, made, rules) if made or rules else default


def settled[C](config: C, rules: Rules | None, machine_of: Any) -> C:
    """The config with the user's defaults in place of what nobody named."""
    settings, given, update = load_settings(), config.model_fields_set, {}
    if "worker" not in given and (default := settings.default):
        model = config.model if "model" in given else SHIPPED.model
        if model == SHIPPED.model:
            update |= {"worker": default.worker, "model": default.model}
        elif not model.startswith("claude-"):
            update["worker"] = default.worker
    if "jobs" not in given and settings.jobs:
        update["jobs"] = dict(settings.jobs)
    for name in ("max_calls", "max_tokens"):
        if name not in given and getattr(settings, name) is not None:
            update[name] = getattr(settings, name)
    maker = rules.prefer.maker if rules else None
    open_choice = "machine" in type(config).model_fields and "machine" not in given
    if maker and open_choice and maker_applies(maker, config.machine, machine_of):
        update["machine"] = maker
    return config.model_copy(update=update) if update else config


def maker_applies(maker: str, default: str, machine_of: Any) -> bool:
    """A project may name a maker only if it exists and is no less strict than the default."""
    # A name that ends in .json would be read as a path.
    if maker.endswith(".json") or "/" in maker or "\\" in maker:
        return False
    try:
        return no_looser(machine_of(maker), machine_of(default))
    except (ValueError, OSError):
        return False
