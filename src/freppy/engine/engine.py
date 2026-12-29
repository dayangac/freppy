from __future__ import annotations

import asyncio
import hashlib
import math
import time
from pathlib import Path
from typing import Any

from ..ingest import IngestError
from ..ingest.kicad_files import PROJECT_SUFFIXES, locate
from ..models import (
    Design,
    EventType,
    Finding,
    PartFacts,
    Run,
    RunConfig,
    RunStatus,
    StageName,
    StageResult,
    Usage,
)
from ..parts import use_project
from ..review.fetch import MAX_BYTES, DatasheetError, is_pdf, local_path
from . import stages, uploads
from .budget import BudgetWorker
from .builds import Builder
from .cache import user_cache
from .context import Context
from .errors import Conflict, NotFound
from .fills import without_fills
from .findings import UNRESOLVED, dismissal_key
from .jobs import TERMINAL, Jobs
from .modules import Modules, check_model
from .report import render
from .store import RunStore, Snapshot, new_run_id, write_atomic

MODEL_STAGES = {StageName.facts, StageName.review, StageName.verify}


def check_config(config: RunConfig) -> None:
    if not 1 <= config.concurrency <= 32:
        raise ValueError("concurrency must be between 1 and 32")
    if not math.isfinite(config.max_cost_usd) or config.max_cost_usd < 0:
        raise ValueError("max_cost_usd must be zero or more")
    if not 0 <= config.max_repair_rounds <= 10:
        raise ValueError("max_repair_rounds must be between 0 and 10")
    check_model(config.model)


class Engine(Jobs[Run]):
    folder = "runs"

    def __init__(self, root: Path | str, modules: Modules | None = None) -> None:
        super().__init__(root, modules)
        self.builds = Builder(self.root, self.modules)
        use_project(self.root)

    def list_runs(self) -> list[Run]:
        return self.listing()

    async def shutdown(self) -> None:
        await super().shutdown()
        await self.builds.shutdown()

    def _abandon(self, run: Run, store: RunStore) -> None:
        ctx = Context(run, store, store.load_state(), self.modules, store.repair_events())
        self._close(ctx, RunStatus.cancelled, "cancelled")

    def resolve_design(self, design_path: str | Path, *, confine: bool = True) -> Path:
        """Absolute path of a design; with `confine`, links and `..` cannot leave the root."""
        try:
            path = (self.root / design_path).resolve(strict=True)
        except (OSError, ValueError, RuntimeError):
            raise ValueError(f"design not found: {design_path}") from None
        if confine and not path.is_relative_to(self.root):
            raise ValueError("the design must lie in the folder that freppy was started in")
        if confine and ".freppy" in path.relative_to(self.root).parts:
            raise ValueError("design_path must be a design, not engine data")
        if confine:
            self._refuse_links_out(path)
        return path

    def _refuse_links_out(self, path: Path) -> None:
        """The board, schematic and rules beside a design must lie in the workspace too."""
        try:
            project = locate(path)
        except IngestError:
            return  # A folder with several designs; reading it reports that.
        source = project.source if project else None
        if source is None or source.is_dir():
            return
        for suffix in PROJECT_SUFFIXES:
            beside = source.with_suffix(suffix)
            if not beside.resolve().is_relative_to(self.root):
                raise ValueError(f"{beside.name} is a link out of the workspace")

    def designs(self) -> list[dict[str, str]]:
        """Designs under the workspace, with paths relative to it."""
        out = []
        for found in self.modules.find_designs(self.root):
            path = Path(found["path"])
            if path.resolve().is_relative_to(self.root):
                out.append({**found, "path": path.relative_to(self.root).as_posix()})
        return out

    def add_design(self, files: list[tuple[str, bytes]]) -> dict[str, Any]:
        return uploads.store(self.root, files, self.modules.find_designs)

    def create_run(
        self, design_path: str | Path, config: RunConfig | None = None, *, confine: bool = True
    ) -> Run:
        config = self.modules.settle(config or RunConfig())
        check_config(config)
        self.modules.make_worker(config)
        path = self.resolve_design(design_path, confine=confine)
        if path.is_relative_to(self.root):
            path = path.relative_to(self.root)
        run = Run(id=new_run_id(), design_path=path.as_posix(), config=config, created=time.time())
        return self._create(run)

    def start(self, run_id: str, config: RunConfig | None = None) -> Run:
        """Execute or resume a run in the background of the current event loop."""
        self._refuse_active(run_id)
        loop = asyncio.get_running_loop()
        store = self._store(run_id)
        store.lock()
        try:
            run = store.load_run()
            if config:
                check_config(config)
                run.config = config
            events = store.repair_events()
            previous = {f.id: f for f in run.findings}
            run.status, run.finished, run.error = RunStatus.running, None, None
            run.needs_repairs, run.repairs = False, []
            run.faults, run.not_checked, run.unchecked_parts = [], [], []
            for result in run.results.values():
                result.added, result.changed = [], []
            run.findings, run.stages = [], dict.fromkeys(stages.ORDER, RunStatus.queued)
            ctx = Context(run, store, store.load_state(), self.modules, events)
            ctx.previous, ctx.state.stop = previous, ""
            ctx.worker = BudgetWorker(
                self.modules.make_worker(run.config),
                run.usage,
                run.config.max_cost_usd,
                run.config.concurrency,
                ctx.emit,
                max_calls=run.config.max_calls,
                max_tokens=run.config.max_tokens,
            )
            ctx.emit(EventType.run_started, {"config": run.config.model_dump(mode="json")})
        except BaseException:
            store.unlock()
            raise
        self._active[run_id] = ctx
        ctx.task = loop.create_task(self._main(ctx), name=f"run {run_id}")
        return ctx.run.model_copy(deep=True)

    def approve(self, run_id: str, finding_id: str, approve: bool = True) -> Run:
        ctx = self._active.get(run_id)
        if ctx is None:
            self.get(run_id)
            raise Conflict("run is not active here")
        if ctx.finding(finding_id) is None:
            raise NotFound(f"no such finding: {finding_id}")
        if not ctx.resolve(finding_id, approve):
            raise Conflict("no approval is pending for this finding")
        return ctx.run.model_copy(deep=True)

    def dismiss(self, run_id: str, finding_id: str, reason: str) -> Finding:
        reason = reason.strip()
        if not reason:
            raise ValueError("a reason is required")
        if ctx := self._active.get(run_id):
            return self._dismiss(ctx, finding_id, reason)
        store = self._store(run_id)
        store.lock()
        try:
            run = store.load_run()
            ctx = Context(run, store, store.load_state(), self.modules, store.repair_events())
            ctx.previous = {f.id: f.model_copy(deep=True) for f in run.findings}
            finding = self._dismiss(ctx, finding_id, reason)
            if run.status == RunStatus.failed:
                status, error = stages.verdict(run)
                error = stages.explain(error, ctx.state)
                if (status, error) != (run.status, run.error):
                    self._close(ctx, status, error)
            if run.status in TERMINAL:
                self._write_report(ctx)
            return finding
        finally:
            store.unlock()

    def _dismiss(self, ctx: Context, finding_id: str, reason: str) -> Finding:
        finding = ctx.finding(finding_id)
        if finding is None:
            raise NotFound(f"no such finding: {finding_id}")
        if finding.status not in UNRESOLVED:
            raise Conflict(f"finding is already {finding.status}")
        ctx.state.dismissals[dismissal_key(finding)] = reason
        ctx.store.save_state(ctx.state)
        finding = ctx.put(finding)
        ctx.group()
        ctx.log(f"{finding_id} dismissed: {reason}")
        ctx.resolve(finding_id, False)
        return finding.model_copy(deep=True)

    def design(self, run_id: str, version: str = "original", *, fills: bool = False) -> Design:
        """The parsed or repaired design; zone fills are large, so they come only on request."""
        if version not in ("original", "repaired"):
            raise ValueError("version must be original or repaired")
        if ctx := self._active.get(run_id):
            found = ctx.repaired if version == "repaired" else ctx.design
        else:
            outputs = self._outputs(run_id, fills=fills)
            found = outputs.get(StageName.ingest)
            if version == "repaired":
                result = outputs.get(StageName.repair)
                found = None
                if result and any(a["outcome"] == "accepted" for a in result["attempts"]):
                    found = result["design"]
        if found is None:
            raise NotFound(f"this run has no {version} design")
        design = Design.model_validate(found)
        return design if fills else without_fills(design)

    def facts(self, run_id: str) -> dict[str, PartFacts]:
        if ctx := self._active.get(run_id):
            return dict(ctx.facts)
        found = self._outputs(run_id).get(StageName.facts) or {}
        return {ref: PartFacts.model_validate(f) for ref, f in found.items()}

    def datasheet(self, run_id: str, ref: str) -> bytes:
        """The PDF whose source this run recorded for a part; never downloads."""
        facts = self.facts(run_id).get(ref)
        if not facts or not facts.source:
            raise NotFound(f"this run used no datasheet for {ref}")
        source, cache = facts.source, self.root / ".freppy" / "cache"
        if "://" in source and not source.startswith("file://"):
            name = f"{hashlib.sha256(source.encode()).hexdigest()}.pdf"
            places = [folder / "pdf" / name for folder in (cache, user_cache())]
            path = next((p for p in places if p.is_file()), places[0])
        else:
            design = Path(self.design(run_id).source)
            folder = design if design.is_dir() else design.parent
            try:
                path = local_path(source, [folder, cache])
            except (DatasheetError, OSError, ValueError):
                raise NotFound(f"the datasheet of {ref} is gone") from None
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            raise NotFound(f"the datasheet of {ref} is not in the cache")
        content = path.read_bytes()
        if not is_pdf(content):
            raise NotFound(f"the datasheet of {ref} is not a PDF")
        return content

    def not_checked(self, run_id: str) -> list[str]:
        """Parts that no datasheet covered, most important first, and what to do about it."""
        ctx = self._active.get(run_id)
        return list((ctx.state if ctx else self._store(run_id).load_state()).facts_notes)

    def report(self, run_id: str) -> str:
        if ctx := self._active.get(run_id):
            return render(ctx.run, ctx.outputs, ctx.state)
        store = self._store(run_id)
        return render(self.get(run_id), self._outputs(run_id), store.load_state())

    def _outputs(self, run_id: str, *, fills: bool = False) -> dict[StageName, Any]:
        """Stage outputs that belong to the latest execution, not to an older one."""
        store = self._store(run_id)
        run = store.load_run()
        found = {}
        for stage, status in run.stages.items():
            snap = store.load_snapshot(stage, fills=fills)
            if snap and snap.status == status and snap.output is not None:
                found[stage] = snap.output
        return found

    async def _main(self, ctx: Context) -> Run:
        try:
            await self._stages(ctx)
        except asyncio.CancelledError:
            if not ctx.cancelling:
                raise
            if ctx.partial is not None:
                partial = ctx.partial()
                ctx.outputs[ctx.stage] = partial
                ctx.store.save_snapshot(
                    Snapshot(
                        stage=ctx.stage,
                        status=RunStatus.cancelled,
                        input_hash="",
                        output=partial,
                    )
                )
            self._close(ctx, RunStatus.cancelled, "cancelled by the user")
        except Exception as exc:  # noqa: BLE001
            self._close(ctx, RunStatus.error, f"engine failure: {type(exc).__name__}: {exc}")
        finally:
            self._release(ctx)
        return ctx.run

    def _close(self, ctx: Context, status: RunStatus, error: str | None) -> None:
        ctx.stage = None
        ctx.run.status, ctx.run.error, ctx.run.finished = status, error, time.time()
        for stage, state in ctx.run.stages.items():
            if state not in TERMINAL | {RunStatus.skipped}:
                ctx.run.stages[stage] = RunStatus.cancelled
                ctx.state.stage_notes[stage] = error or "not run"
        ctx.run.needs_repairs = stages.needs_repairs(ctx.run)
        ctx.store.save_state(ctx.state)
        if ctx.outputs:
            try:
                self._write_report(ctx)
            except Exception as exc:  # noqa: BLE001
                # A run must always reach a final state, even without its report.
                ctx.run.status = status = RunStatus.error
                ctx.run.error = f"{error or ''} report failed: {type(exc).__name__}: {exc}".strip()
                ctx.run.needs_repairs = False
        ctx.emit(
            EventType.run_finished,
            {"status": status.value, "usage": ctx.run.usage.model_dump(mode="json")},
        )

    def _write_report(self, ctx: Context) -> None:
        outputs = ctx.outputs or self._outputs(ctx.run.id)
        write_atomic(ctx.store.dir / "report.md", render(ctx.run, outputs, ctx.state))

    async def _stages(self, ctx: Context) -> None:
        path = self.resolve_design(
            ctx.run.design_path, confine=not Path(ctx.run.design_path).is_absolute()
        )
        ctx.outputs["files"] = await asyncio.to_thread(stages.source_hash, path)
        stale: set[StageName] = set()
        for stage in stages.ORDER:
            ctx.stage = stage
            if stage == StageName.report:
                break
            if reason := stages.skip_reason(ctx, stage):
                ctx.store.drop_partial(stage)
                self._finish(ctx, stage, RunStatus.skipped, 0, reason)
                continue
            await self._stage(ctx, stage, path, stale)
            if ctx.cancelling:
                raise asyncio.CancelledError
            if ctx.worker.exceeded and not ctx.stop:
                ctx.stop = ctx.state.stop = ctx.worker.message()
                ctx.log(ctx.stop)

        ctx.run.stages[StageName.report] = RunStatus.running
        ctx.emit(EventType.stage_started)
        started = time.monotonic()
        status, error = stages.verdict(ctx.run, before_report=True)
        error = stages.explain(error, ctx.state)
        final = ctx.run.model_copy(update={"status": status, "error": error}, deep=True)
        final.stages[StageName.report] = RunStatus.passed
        final.needs_repairs = stages.needs_repairs(final)
        text = render(final, ctx.outputs, ctx.state)
        write_atomic(ctx.store.dir / "report.md", text)
        self._finish(
            ctx, StageName.report, RunStatus.passed, time.monotonic() - started, "report.md"
        )
        status, error_after = stages.verdict(ctx.run)
        self._close(ctx, status, error if error_after else None)

    async def _stage(
        self, ctx: Context, stage: StageName, path: Path, stale: set[StageName]
    ) -> None:
        spec = stages.STAGES[stage]
        ctx.run.stages[stage] = RunStatus.running
        ctx.emit(EventType.stage_started)
        started = time.monotonic()
        key = stages.input_hash(ctx, stage, path)
        old = ctx.store.load_snapshot(stage)
        # Facts cut short by the budget are continued once there is more of it.
        limit = ctx.run.config.max_cost_usd
        other = [ctx.run.config.max_calls, ctx.run.config.max_tokens]
        enough = old is None or (old.cut_short_at or math.inf) >= limit
        enough = enough and (old is None or old.cut_short_by in (None, other))
        if old and old.status == RunStatus.passed and old.input_hash == key and enough:
            ctx.outputs[stage] = old.output
            spec.restore(ctx, old.output)
            return self._finish(
                ctx, stage, RunStatus.passed, 0, f"{old.summary} (reused, inputs unchanged)"
            )
        if old and old.status == RunStatus.passed:
            self._mark_stale(ctx, stage, stale)

        ctx.worker.take_failures()
        ctx.worker.share(stages.CEILINGS.get(stage))
        output, status = None, RunStatus.passed
        spent = ctx.run.usage.model_copy()
        try:
            result = await spec.run(ctx, path)
            output, summary = result.output, result.summary
        except stages.Incomplete as exc:
            output, status, summary = exc.output, RunStatus.error, f"incomplete: {exc}"
        except Exception as exc:  # noqa: BLE001
            output, status = ctx.partial and ctx.partial(), RunStatus.error
            summary = f"{type(exc).__name__}: {exc}"
        finally:
            self._record(ctx, stage, spent, time.monotonic() - started)
        ctx.partial = None
        failures = ctx.worker.take_failures()
        if status == RunStatus.passed:
            # Facts that were not read are listed one by one instead.
            refused = ctx.worker.refused and stage != StageName.facts
            if refused or (stage == StageName.repair and ctx.worker.exceeded):
                status, summary = RunStatus.error, f"{summary}; stopped by the budget"
            elif ctx.worker.capped and stage != StageName.facts:
                status = RunStatus.error
                summary += "; incomplete, stopped at its share of the budget"
            elif failures and stage in MODEL_STAGES:
                status = RunStatus.error
                summary += f"; incomplete, failed model calls: {'; '.join(failures.values())}"
        short = stage == StageName.facts and stages.out_of_budget(ctx)
        seconds = time.monotonic() - started
        if output is not None:
            ctx.outputs[stage] = output
            spec.restore(ctx, output)
        ctx.store.save_snapshot(
            Snapshot(
                stage=stage,
                status=status,
                input_hash=key,
                summary=summary,
                seconds=seconds,
                cut_short_at=limit if short else None,
                cut_short_by=other if short else None,
                output=output,
            )
        )
        self._finish(ctx, stage, status, seconds, summary)

    def _record(self, ctx: Context, stage: StageName, before: Usage, seconds: float) -> None:
        """Add what a stage used. Like the usage of the run, this counts every attempt."""
        result = ctx.run.results.setdefault(stage, StageResult())
        result.seconds += seconds
        for name, total in ctx.run.usage:
            used = getattr(result.usage, name) + total - getattr(before, name)
            setattr(result.usage, name, used)

    def _mark_stale(self, ctx: Context, first: StageName, stale: set[StageName]) -> None:
        for stage in stages.ORDER[stages.ORDER.index(first) :]:
            snap = ctx.store.load_snapshot(stage)
            if stage not in stale and snap and snap.status == RunStatus.passed:
                stale.add(stage)
                ctx.emit(EventType.stage_stale, stage=stage)

    def _finish(
        self, ctx: Context, stage: StageName, status: RunStatus, seconds: float, summary: str
    ) -> None:
        ctx.run.stages[stage] = status
        ctx.state.stage_notes[stage] = summary
        ctx.store.save_state(ctx.state)
        ctx.emit(
            EventType.stage_finished,
            {"status": status.value, "seconds": round(seconds, 3), "summary": summary},
        )
