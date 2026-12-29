from __future__ import annotations

import json
from pathlib import Path

from pydantic import Field, ValidationError

from ...engine.errors import NotFound
from ...engine.store import RUN_ID, write_atomic
from ...models import Model
from ..workers.settings import config_file
from .model import BoardPlan

MAX_FILE = 2_000_000


class PlanSettings(Model):
    """`ask` off means that a build starts without showing a plan."""

    ask: bool = Field(True)


def _settings_file() -> Path:
    return config_file().with_name("plan.json")


def load_settings() -> PlanSettings:
    try:
        return PlanSettings.model_validate_json(_settings_file().read_bytes())
    except (OSError, ValidationError):
        # Asking is the answer that cannot cost anything.
        return PlanSettings()


def save_settings(settings: PlanSettings) -> PlanSettings:
    path = _settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, settings.model_dump_json())
    return settings


def _open(plan: BoardPlan) -> BoardPlan:
    """Only a build makes a plan approved; earlier versions stored the press of the button too."""
    if plan.status == "approved" and not plan.build_id:
        return plan.model_copy(update={"status": "open"})
    return plan


class Plans:
    """The plans of a workspace, one file each."""

    def __init__(self, root: Path) -> None:
        self.dir = Path(root) / ".freppy" / "plan"

    def _path(self, plan_id: str) -> Path:
        if not RUN_ID.fullmatch(plan_id):
            raise NotFound(f"no such plan: {plan_id[:80]}")
        return self.dir / f"{plan_id}.json"

    def save(self, plan: BoardPlan) -> BoardPlan:
        self.dir.mkdir(parents=True, exist_ok=True)
        ignore = self.dir.parent / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n")
        write_atomic(self._path(plan.id), plan.model_dump_json(indent=1))
        return plan

    def get(self, plan_id: str) -> BoardPlan:
        try:
            return _open(BoardPlan.model_validate_json(self._path(plan_id).read_bytes()))
        except FileNotFoundError:
            raise NotFound(f"no such plan: {plan_id}") from None

    def of_chat(self, chat_id: str) -> list[BoardPlan]:
        """Plans of one chat, oldest first."""
        found = []
        for path in sorted(self.dir.glob("*.json")) if self.dir.is_dir() else ():
            try:
                plan = _open(BoardPlan.model_validate_json(path.read_bytes()))
            except (OSError, ValidationError):
                continue
            if plan.chat_id == chat_id:
                found.append(plan)
        return sorted(found, key=lambda p: p.created)


def read_file(path: Path) -> BoardPlan:
    """A plan that was written to a file, perhaps by somebody else."""
    if path.stat().st_size > MAX_FILE:
        raise ValueError(f"{path.name} is too large for a plan")
    try:
        return BoardPlan.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (ValidationError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        why = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else exc
        raise ValueError(f"{path.name} is not a plan: {why}") from None
