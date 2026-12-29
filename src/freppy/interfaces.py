from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol

from .models import Design, Finding, PartFacts, Usage


class WorkerError(RuntimeError):
    pass


class WorkerResult(Protocol):
    data: dict[str, Any]
    usage: Usage


class Worker(Protocol):
    """A replaceable model. Returns schema-valid JSON or raises WorkerError."""

    async def run(
        self,
        prompt: str,
        schema: dict[str, Any],
        *,
        system: str = "",
        files: list[Path] | None = None,
        label: str = "",
    ) -> WorkerResult: ...


# Module entry points. Each owner must export exactly these names.
# freppy.ingest:  load(path: Path) -> Design
# freppy.ingest:  native_checks(path: Path) -> list[Finding]
# freppy.ingest:  apply_edits(design: Design, edits: list[EditOp]) -> Design
# freppy.checks:  run_checks(design: Design, facts: dict[str, PartFacts]) -> list[Finding]
# freppy.review:  ClaudeCliWorker(model: str), FakeWorker(replies)
# freppy.review:  gather_facts(design, worker, cache: Path) -> dict[str, PartFacts]   (async, keyed by ref)
# freppy.review:  review(design, facts, worker) -> list[Finding]                      (async)
# freppy.review:  verify(design, facts, findings, worker, *, cache=None, shared=None) -> list[Finding]  (async)
#   verify returns every finding once; refuted ones are `dismissed`, with the reason in `verdict`
# freppy.review:  propose_fix(design, facts, finding, worker) -> Fix | None           (async)
# freppy.engine:  Engine(root: Path), create_run / start / cancel / approve / subscribe
# freppy.server:  create_app(engine) -> FastAPI
# freppy.frep:    from_design(design: Design) -> BoardField
# freppy.frep:    check_field(field: BoardField, clearance: float) -> list[Finding]
# freppy.frep:    solve(program: BoardProgram) -> Design
# freppy.parts:   load_part(source: str | Path) -> PartShape
# freppy.parts:   part_from_datasheet(pdf: Path, package: str, worker) -> PartShape      (async)
# freppy.parts:   to_field(shape: PartShape) -> freppy.frep node tree
# freppy.export:  write_kicad_pcb(design: Design, path: Path, machine: Machine | None = None) -> list[str]
# freppy.export:  fill_zones(source: Path, target: Path) -> None                      (never overwrites)
# freppy.export:  patch_kicad_pcb(design, path, original=None, machine=None) -> list[str]   (source file plus the edits; or ExportError)
# freppy.export:  refill_zones(source: Path, target: Path) -> None                    (only zones without a saved fill)
# freppy.export:  patch_kicad_sch(design, folder, original=None) -> SchematicPatch    (all sheets; or ExportError)
# freppy.export:  schematic_steps(original, design) -> list[str]                      (the same edits, to do by hand)
# freppy.export:  new_erc(source: Path, folder: Path) -> list[Finding]               (ERC messages that only the patched sheets have)
# freppy.machine: get_machine(name: str) -> Machine; list_machines(); check_machine(design, machine) -> list[Finding]
# freppy.route:   route(design: Design, machine: Machine, *, seed=0, timeout=60, nets: list[str] | None = None,
#                       jumpers=False, widths: dict[str, float] | None = None, bodies=(),
#                       own_gaps: dict[(ref, pin), mm] | None = None) -> RouteResult
#                       (jumpers: wire links on one layer; bodies: boxes that parts cover, no link ends there; widths: smallest track per net in mm; own_gaps: pads that ask for more room than the machine; planes need a refill and a new check)
# freppy.author:  build(spec, machine, worker, *, candidates=1, on_event=None, on_candidate=None, seed=0, jobs=None,
#                       max_calls=40, max_cost_usd=None, tries=3, layout_rounds=2,
#                       toolkit=None, cache=None, stop=..., outline=None, layers=None, on_plan=None)
#                       -> list[Candidate]  (async, every one tried, best first; check `legal`)
# freppy.author:  relayout(plan: dict, machine, *, outline=None, layers=None, candidates=1, ...) -> list[Candidate]
#                       (async, no worker and no model call; `plan` is the JSON that `on_plan` got)
# freppy.machine: with_layers(machine: Machine, layers: int) -> Machine                (ValueError if the maker cannot)
Loader = Callable[[Path], Design]
Check = Callable[[Design, dict[str, PartFacts]], list[Finding]]
Review = Callable[[Design, dict[str, PartFacts], Worker], Awaitable[list[Finding]]]
