from __future__ import annotations

import asyncio
import gzip
import json
import re
import shutil
import time
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import BaseModel, TypeAdapter

from ..models import (
    Board,
    Build,
    BuildConfig,
    Candidate,
    ChatConfig,
    Design,
    EventType,
    Finding,
    Machine,
    Outline,
    RunStatus,
    Usage,
)
from .budget import BudgetWorker
from .context import Context
from .designs import DesignShelf
from .drc import export_and_check
from .errors import Conflict, NotFound
from .jobs import Jobs
from .modules import check_model, supported
from .outlines import Impossible, crosses_itself, measured
from .store import RunStore, State, digest, new_run_id, write_atomic

MAX_SPEC = 8000
CONCURRENCY = 3
# Each DRC takes about a second, and a search can end with thousands of legal boards.
MAX_DRC_TRIES = 20
SAME_RULE = 5
CANDIDATE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
# The build could not go on, as opposed to a sound answer that no board is possible.
STOPPED = re.compile(r"author\.(budget|spec|parts|netlist|refute|layout|crash|stopped)")
BY_HAND = "by-hand.txt"
CANDIDATES = TypeAdapter(list[Candidate])


class BuildStore(RunStore):
    def load_run(self, *, full: bool = True) -> Build:
        try:
            build = Build.model_validate_json((self.dir / "run.json").read_bytes())
            if full and (self.dir / "candidates.json").exists():
                raw = (self.dir / "candidates.json").read_bytes()
                build.candidates = CANDIDATES.validate_json(raw)
        except FileNotFoundError:
            raise NotFound(f"no such build: {self.dir.name}") from None
        return build

    def save_run(self, run: Build) -> None:
        write_atomic(self.dir / "run.json", run.model_dump_json(indent=1, exclude={"candidates"}))

    def save_candidates(self, build: Build) -> None:
        write_atomic(self.dir / "candidates.json", CANDIDATES.dump_json(build.candidates).decode())

    def save_plan(self, plan: dict[str, Any]) -> None:
        write_atomic(self.dir / "plan.json", json.dumps(plan))

    def load_plan(self) -> dict[str, Any] | None:
        try:
            return json.loads((self.dir / "plan.json").read_bytes())
        except (FileNotFoundError, ValueError):
            return None

    def save_approved(self, approved: dict[str, Any]) -> None:
        write_atomic(self.dir / "approved.json", json.dumps(approved))

    def load_approved(self) -> dict[str, Any] | None:
        try:
            return json.loads((self.dir / "approved.json").read_bytes())
        except FileNotFoundError:
            return None

    def clear(self, *, keep_plan: bool) -> None:
        """Drop the results of an earlier execution, but not the model replies."""
        if not keep_plan:
            (self.dir / "plan.json").unlink(missing_ok=True)
        for name in ("designs", "drc"):
            shutil.rmtree(self.dir / name, ignore_errors=True)
        for name in ("candidates.json", "board.kicad_pcb", "board.kicad_pro"):
            (self.dir / name).unlink(missing_ok=True)

    def shelf(self) -> DesignShelf:
        return DesignShelf(self.dir / "designs")

    def _design(self, candidate_id: str) -> Path:
        if not CANDIDATE_ID.fullmatch(candidate_id):
            raise NotFound(f"no such candidate: {candidate_id[:80]}")
        return self.dir / "designs" / f"{candidate_id}.json.gz"

    def load_design(self, candidate_id: str) -> Design:
        try:
            raw = self._design(candidate_id).read_bytes()
        except FileNotFoundError:
            raise NotFound(f"no design is stored for candidate {candidate_id}") from None
        return Design.model_validate_json(gzip.decompress(raw))


class BuildContext(Context):
    stopping = False

    def group(self) -> None:
        """Builds have no findings of their own to group."""

    def start_shelf(self) -> None:
        self.shelf = self.store.shelf()
        self._latest: Candidate | None = None

    def _changes_run(self, type_: EventType, data: dict[str, Any]) -> bool:
        # A search can send thousands of these, and none of them changes the saved build.
        return data.get("type") not in ("candidate", "generation")

    def candidate(self, candidate: Candidate) -> None:
        """Called just before the event of the same candidate, which says whether it leads."""
        self._latest = candidate
        self.run.candidates.append(candidate.model_copy(update={"design": None}))

    def author(self, data: dict[str, Any]) -> None:
        latest = self._latest
        if data.get("type") == "candidate" and latest and latest.id == data.get("id"):
            self.shelf.offer(latest, leads=bool(data.get("leads")))
            self._latest = None
        self.emit(EventType.author, data)


class Reply(BaseModel):
    data: dict[str, Any]
    usage: Usage = Usage()


class Replies:
    """Keeps model replies on disk, so that a resumed build does not pay for them twice."""

    def __init__(self, inner: BudgetWorker, folder: Path, model: str) -> None:
        self._inner, self._folder, self._model = inner, folder, model
        self._asked: dict[str, int] = {}

    async def run(self, prompt, schema, *, system="", files=None, label=""):
        key = digest(self._model, prompt, schema, system, files or [], label)
        # The same question asked twice in one build deserves two answers.
        turn = self._asked[key] = self._asked.get(key, 0) + 1
        path = self._folder / f"{key}-{turn}.json"
        if path.exists():
            return Reply.model_validate_json(path.read_bytes())
        result = await self._inner.run(prompt, schema, system=system, files=files, label=label)
        self._folder.mkdir(exist_ok=True)
        write_atomic(path, Reply(data=result.data).model_dump_json())
        return result


def allowed(names: list[str]) -> Any:
    if not names:
        return None
    from ..features.blocks.use import chosen

    return chosen(names)


class Builder(Jobs[Build]):
    folder = "builds"
    store_type = BuildStore

    def create(
        self, spec: str, config: BuildConfig | None = None, *,
        approved: dict[str, Any] | None = None,
    ) -> Build:
        """`approved` is the plan that the user agreed to, as `author.build` takes it."""
        config = self.modules.settle(config or BuildConfig())
        if not spec.strip():
            raise ValueError("the description is empty")
        if len(spec) > MAX_SPEC:
            raise ValueError(f"the description is over {MAX_SPEC} characters")
        check_model(config.model)
        self.modules.make_worker(config)
        self.check_shape(config)
        allowed(config.blocks)
        build = self._create(Build(id=new_run_id(), spec=spec, config=config, created=time.time()))
        if approved:
            self._store(build.id).save_approved(approved)
        return build

    def check_shape(self, config: BuildConfig | ChatConfig) -> Machine:
        """The machine with the layers that are asked for, or why nobody can make the board."""
        machine = self.modules.get_machine(config.machine)
        outline = config.outline
        if outline and outline.shape == "polygon" and crosses_itself(outline.points):
            raise Impossible("the outline crosses or touches itself")
        if config.layers is None:
            return machine
        try:
            return self.modules.with_layers(machine, config.layers)
        except ValueError as exc:
            raise Impossible(str(exc)) from None

    def relayout(self, parent_id: str, **changes: Any) -> Build:
        """A new build of a saved circuit; what is not named, or None, stays as it was."""
        store = self._store(parent_id)
        parent = store.load_run(full=False)
        if parent_id in self._active or store.locked():
            raise Conflict("the build has not ended yet")
        plan = store.load_plan()
        if plan is None:
            raise Conflict("this build has no saved circuit to lay out again")
        given = {name: value for name, value in changes.items() if value is not None}
        config = BuildConfig.model_validate(dict(parent.config) | given)
        self.check_shape(config)
        build = Build(id=new_run_id(), spec=parent.spec, parent=parent.id, config=config,
                      created=time.time())  # fmt: skip
        self._create(build)
        self._store(build.id).save_plan(plan)
        return build

    def adopt(
        self, parent_id: str, made: Candidate, *, outline: Any = None, layers: int | None = None
    ) -> Build:
        """A child build that holds one ready board, such as one edited by hand. KiCad judges it.

        `outline` and `layers` are given if the board has others than its parent was asked for.
        """
        parent_store = self._store(parent_id)
        parent = parent_store.load_run(full=False)
        if parent_id in self._active or parent_store.locked():
            raise Conflict("the build has not ended yet")
        if made.design is None or not made.legal or made.unrouted:
            raise Conflict("only a finished board can become a version")
        given = {"outline": outline, "layers": layers}
        given = {name: value for name, value in given.items() if value is not None}
        config = BuildConfig.model_validate(dict(parent.config) | given)
        build = Build(id=new_run_id(), spec=parent.spec, parent=parent.id, config=config,
                      created=time.time(), status=RunStatus.running)  # fmt: skip
        self._as_built(self.check_shape(build.config), made)
        self._create(build)
        store = self._store(build.id)
        if plan := parent_store.load_plan():
            store.save_plan(plan)
        write_atomic(store.dir / BY_HAND, made.note)
        store.lock()
        try:
            ctx = BuildContext(build, store, State(), self.modules, store.repair_events())
            ctx.start_shelf()
            ctx.emit(EventType.run_started, {"config": build.config.model_dump(mode="json")})
        except BaseException:
            store.unlock()
            raise
        self._active[build.id] = ctx
        ctx.task = asyncio.get_running_loop().create_task(
            self._main(ctx, made), name=f"build {build.id}"
        )
        return ctx.run.model_copy(deep=True)

    def edge(self, build_id: str) -> Outline | None:
        """The edge that was asked for, by the user or else by the description."""
        store = self._store(build_id)
        if asked := store.load_run(full=False).config.outline:
            return asked
        try:
            return Outline.model_validate((store.load_plan() or {})["outline"])
        except (KeyError, TypeError, ValueError):
            return None

    def shape(self, build_id: str) -> Outline | None:
        """The edge of the best board of a build."""
        build = self.get(build_id)
        if not build.best:
            return None
        return measured(self.design(build_id, build.best))

    def _brief(self, run: Build) -> Build:
        return run.model_copy(update={"candidates": []}).model_copy(deep=True)

    def start(self, build_id: str, config: BuildConfig | None = None) -> Build:
        """Execute a build, or start it again with the replies already paid for."""
        self._refuse_active(build_id)
        store = self._store(build_id)
        if (store.dir / BY_HAND).exists():
            raise Conflict("this version was edited by hand, so there is no search to run again")
        store.lock()
        try:
            build = store.load_run(full=False)
            if config:
                check_model(config.model)
                build.config = config
            store.clear(keep_plan=build.parent is not None)
            build = Build(
                id=build.id, spec=build.spec, parent=build.parent, config=build.config, created=build.created,
                usage=build.usage, status=RunStatus.running,
            )  # fmt: skip
            ctx = BuildContext(build, store, State(), self.modules, store.repair_events())
            if build.parent is None:
                ctx.worker = BudgetWorker(
                    self.modules.make_worker(build.config),
                    build.usage,
                    build.config.max_cost_usd,
                    CONCURRENCY,
                    lambda *_: None,
                    max_calls=build.config.max_calls,
                    max_tokens=build.config.max_tokens,
                )
            ctx.start_shelf()
            ctx.emit(EventType.run_started, {"config": build.config.model_dump(mode="json")})
        except BaseException:
            store.unlock()
            raise
        self._active[build_id] = ctx
        ctx.task = asyncio.get_running_loop().create_task(self._main(ctx), name=f"build {build_id}")
        return ctx.run.model_copy(deep=True)

    def stop(self, build_id: str) -> Build:
        """End the search; what it found is still ranked and checked."""
        ctx = self._active.get(build_id)
        if ctx is None:
            self.get(build_id, full=False)
            raise Conflict("the build is not active here")
        if not ctx.stopping:
            ctx.stopping = True
            ctx.log("Stopping the search; the boards found so far are ranked and checked")
        return self.get(build_id)

    def design(self, build_id: str, candidate_id: str) -> Design:
        ctx = self._active.get(build_id)
        if ctx and (design := ctx.shelf.waiting(candidate_id)):
            return design
        return self._store(build_id).load_design(candidate_id)

    def board(self, build_id: str) -> Path:
        path = self._store(build_id).dir / "board.kicad_pcb"
        if not path.is_file():
            raise NotFound("this build has no board")
        return path

    def _abandon(self, run: Build, store: RunStore) -> None:
        ctx = BuildContext(run, store, State(), self.modules, store.repair_events())
        self._close(ctx, RunStatus.cancelled, "cancelled")

    async def _main(self, ctx: BuildContext, made: Candidate | None = None) -> Build:
        try:
            status, error = await (self._take(ctx, made) if made else self._build(ctx))
            await self._stop_writing(ctx)
            self._close(ctx, status, error)
        except asyncio.CancelledError:
            if not ctx.cancelling:
                raise
            await self._stop_writing(ctx)
            self._close(ctx, RunStatus.cancelled, "cancelled by the user")
        except Exception as exc:  # noqa: BLE001
            self._close(ctx, RunStatus.error, f"engine failure: {type(exc).__name__}: {exc}")
        finally:
            ctx.shelf.abandon()
            self._release(ctx)
        return ctx.run

    @staticmethod
    async def _stop_writing(ctx: BuildContext) -> None:
        for problem in await asyncio.to_thread(ctx.shelf.close):
            ctx.log(f"a candidate design was not stored: {problem}")

    def _close(self, ctx: BuildContext, status: RunStatus, error: str | None) -> None:
        build = ctx.run
        build.status, build.error, build.finished = status, error, time.time()
        ctx.store.save_candidates(build)
        ctx.emit(
            EventType.run_finished,
            {"status": status.value, "usage": build.usage.model_dump(mode="json")},
        )

    async def _take(self, ctx: BuildContext, made: Candidate) -> tuple[RunStatus, str | None]:
        machine = self._as_built(self.check_shape(ctx.run.config), made)
        ctx.shelf.settle([made])
        ctx.run.candidates = [made.model_copy(update={"design": None})]
        ctx.run.best = made.id
        ctx.log("Checking the edited board with KiCad DRC")
        return await self._judge(ctx, [made], machine), None

    async def _build(self, ctx: BuildContext) -> tuple[RunStatus, str | None]:
        build, config, modules = ctx.run, ctx.run.config, self.modules
        machine = self.check_shape(config)
        options = {
            "candidates": config.candidates,
            "seed": config.seed,
            "on_event": ctx.author,
            "on_candidate": ctx.candidate,
            "stop": lambda: ctx.stopping,
            "outline": config.outline,
            "layers": config.layers,
        }
        if build.parent:
            plan = ctx.store.load_plan()
            if plan is None:
                return RunStatus.error, "the saved circuit of this build is gone"
            found = await modules.relayout(plan, machine, **options)
        else:
            who = config.model
            if config.jobs or config.worker != "claude-cli":
                who = config.model_dump_json(include={"worker", "model", "jobs"})
            worker = Replies(ctx.worker, ctx.store.dir / "replies", who)
            found = await modules.build(
                build.spec,
                machine,
                worker,
                on_plan=ctx.store.save_plan,
                **options,
                **supported(
                    modules.build, cache=ctx.cache(), approved=ctx.store.load_approved(),
                    blocks=allowed(config.blocks),
                ),
            )
        machine = self._as_built(machine, found[0])
        ctx.shelf.settle(found)
        build.candidates = [c.model_copy(update={"design": None}) for c in found]
        if not found[0].legal:
            errors = [f for f in found[0].findings if f.severity == "error"]
            build.reasons = [_text(f) for f in errors[:5]] or [found[0].lost_because]
            if ctx.stopping:
                build.reasons.append(f"the search was stopped after {len(found)} boards")
            if errors and found[0].design is None and STOPPED.fullmatch(errors[0].rule):
                return RunStatus.error, build.reasons[0]
            return RunStatus.failed, None
        build.best = found[0].id
        ctx.log("Checking the best board with KiCad DRC")
        return await self._judge(ctx, found, machine), None

    def machine_of(self, build_id: str, design: Design) -> Machine:
        """The limits by which a layout of this build is judged."""
        config = self._store(build_id).load_run(full=False).config
        return self._limits(self.check_shape(config), design)

    def _as_built(self, machine: Machine, best: Candidate) -> Machine:
        return self._limits(machine, best.design)

    def _limits(self, machine: Machine, design: Design | None) -> Machine:
        """The description can ask for more layers than the profile has."""
        copper = _copper_layers(design.board) if design else 0
        if copper <= machine.max_layers:
            return machine
        return self.modules.with_layers(machine, copper)

    async def _judge(
        self, ctx: BuildContext, found: list[Candidate], machine: Machine
    ) -> RunStatus:
        """Export the legal boards, best first, until KiCad accepts one."""
        build, folder = ctx.run, ctx.store.dir / "drc"
        legal = [c for c in found if c.legal and c.design]
        summaries = {c.id: c for c in build.candidates}
        if not self.modules.kicad():
            path = folder / legal[0].id / "board.kicad_pcb"
            path.parent.mkdir(parents=True)
            build.reasons = ["KiCad is not installed, so its DRC did not run on the best board"]
            try:
                self.modules.write_kicad_pcb(legal[0].design, path, machine)
                self._publish(ctx, path)
            except Exception as exc:  # noqa: BLE001
                build.reasons.append(f"the board could not be exported: {exc}")
            return RunStatus.failed
        broken: list[set[str]] = []
        rejected: dict[str, str] = {}
        for candidate in legal[:MAX_DRC_TRIES]:
            path = folder / candidate.id / "board.kicad_pcb"
            summary = summaries[candidate.id]
            problems, findings = await self._drc(candidate, path, machine)
            summary.findings = [*summary.findings, *findings]
            if path.is_file() and (candidate is legal[0] or not problems):
                self._publish(ctx, path)
            if any(f.is_gap for f in findings):
                build.reasons = problems
                return RunStatus.failed
            if candidate is legal[0] and any(f.severity == "error" for f in findings):
                build.kicad = "rejected"
            if not problems:
                self._crown(build, summary, rejected)
                return RunStatus.passed
            why = f"KiCad DRC rejects it: {'; '.join(problems[:3])}"
            ctx.log(f"{candidate.id}: {why}")
            build.reasons.append(f"{candidate.id}: {why}")
            rejected[candidate.id] = why
            if candidate is not legal[0]:
                summary.lost_because = why
            broken.append({f.rule for f in findings if f.severity == "error"})
            shared = set.intersection(*broken)
            # Not a reason to stop: on real boards a later candidate often passes.
            if len(broken) == SAME_RULE and shared:
                ctx.log(f"The first {SAME_RULE} boards {_same_rule(shared)}")
        if len(broken) >= SAME_RULE and shared:
            build.reasons.insert(0, f"All {len(broken)} boards tried {_same_rule(shared)}")
        if len(legal) > MAX_DRC_TRIES:
            build.reasons.append(f"only the best {MAX_DRC_TRIES} legal boards were tried")
        return RunStatus.failed

    async def _drc(
        self, candidate: Candidate, path: Path, machine: Machine
    ) -> tuple[list[str], list[Finding]]:
        """Why KiCad would not accept a board, and everything it said."""
        if candidate.unrouted:
            return [f"{len(candidate.unrouted)} connections are not routed"], []
        # A folder of this build, named after the candidate.
        shutil.rmtree(path.parent, ignore_errors=True)
        try:
            findings, _ = await asyncio.to_thread(
                export_and_check, self.modules, candidate.design, path, machine
            )
        except Exception as exc:  # noqa: BLE001
            return [f"the board could not be exported: {type(exc).__name__}: {exc}"], []
        findings = _without_links(findings, candidate.design)
        bad = [f for f in findings if f.is_gap or f.severity == "error"]
        return [_text(f) if f.is_gap else f.title for f in bad], findings

    @staticmethod
    def _crown(build: Build, winner: Candidate, rejected: dict[str, str]) -> None:
        if winner.id != build.best:
            for c in build.candidates:
                if c.legal:
                    c.lost_because = rejected.get(c.id) or _why_worse(c, winner)
            build.best = winner.id
        winner.lost_because = ""
        build.candidates.remove(winner)
        build.candidates.insert(0, winner)
        build.kicad, build.kicad_checked = "accepted", True
        # A pass without this would hide that part of the wiring is a guess.
        build.reasons = [_text(f) for f in winner.findings if f.rule == "author.unnamed-pins"]

    @staticmethod
    def _publish(ctx: BuildContext, path: Path) -> None:
        for suffix in (".kicad_pcb", ".kicad_pro"):
            if path.with_suffix(suffix).is_file():
                shutil.copyfile(path.with_suffix(suffix), ctx.store.dir / f"board{suffix}")


def _without_links(findings: list[Finding], design: Design) -> list[Finding]:
    """KiCad does not know that a wire link closes a gap: one per link, on the link's own net."""
    links = Counter(p.pins[0].net for p in design.parts if p.value == "wire link")
    left = []
    for f in findings:
        net = next((at.net for at in f.locations if at.net), None)
        if f.rule == "drc_unconnected_items" and links[net] > 0:
            links[net] -= 1
        else:
            left.append(f)
    return left


# Larger is worse.
MEASURES = {
    "wire_mm": "Longer tracks: {:.1f} mm against {:.1f} mm",
    "vias": "More vias: {:.0f} against {:.0f}",
    "area_mm2": "Bigger board: {:.0f} mm2 against {:.0f} mm2",
    "decoupling_mm": "Capacitors further from supply pins: {:.1f} mm against {:.1f} mm",
}


def _why_worse(loser: Candidate, winner: Candidate) -> str:
    """The scores, and the measure that differs most; the author's weights are not known here."""
    text = f"Scores {loser.score or 0:.1f} against {winner.score or 0:.1f} for {winner.id}"
    worse = {
        k: loser.metrics[k] / max(winner.metrics[k], 1e-6)
        for k in MEASURES
        if k in loser.metrics and k in winner.metrics
    }
    most = max(worse, key=worse.get, default=None)
    if most is None or worse[most] <= 1:
        return text
    return f"{text}. {MEASURES[most].format(loser.metrics[most], winner.metrics[most])}"


def _same_rule(rules: set[str]) -> str:
    return f"break {', '.join(sorted(rules))}, so the search probably does not know that limit"


def _copper_layers(board: Board) -> int:
    """A one-sided board names both outer layers too, so an unused side does not count."""
    named = sum(n.endswith(".Cu") for n in board.layers)

    def used(side: str) -> bool:
        return (
            any(t.layer == side for t in board.tracks)
            or any(side in z.layers and not z.keepout for z in board.zones)
            or any(side in p.layers and not p.drill for p in board.pads)
        )

    return named if named != 2 or board.vias or (used("F.Cu") and used("B.Cu")) else 1


def _text(finding: Finding) -> str:
    detail = finding.detail if finding.detail != finding.title else ""
    return f"{finding.title}: {detail}" if detail else finding.title
