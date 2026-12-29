from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, model_validator

from ..models import Design

if TYPE_CHECKING:
    from ..engine import Engine


class Source(BaseModel):
    """Names one design: a file, a version of a check, or a layout of a build."""

    model_config = ConfigDict(extra="forbid")

    design_path: str | None = None
    run_id: str | None = None
    version: Literal["original", "repaired"] = "original"
    build_id: str | None = None
    candidate_id: str | None = None

    @model_validator(mode="after")
    def _one(self) -> Source:
        if sum(n is not None for n in (self.design_path, self.run_id, self.build_id)) != 1:
            raise ValueError("name one design: design_path, run_id or build_id")
        if (self.build_id is None) != (self.candidate_id is None):
            raise ValueError("build_id and candidate_id belong together")
        return self


async def load_source(engine: Engine, source: Source) -> Design:
    """The design with its zone fills. Raises NotFound or ValueError."""
    if source.run_id is not None:
        return await asyncio.to_thread(engine.design, source.run_id, source.version, fills=True)
    if source.build_id is not None:
        return await asyncio.to_thread(engine.builds.design, source.build_id, source.candidate_id)
    path = engine.resolve_design(source.design_path)
    try:
        return await asyncio.to_thread(engine.modules.load, path)
    except Exception as exc:
        raise ValueError(f"the design cannot be read: {exc}") from exc
