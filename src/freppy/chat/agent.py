from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from ..engine import Conflict, Engine, NotFound
from ..engine.budget import limits_for, used_up
from ..engine.inputs import design_files, hash_files
from ..engine.outlines import reshape, smaller
from ..features.plan import chat as planning
from ..features.source import Source, load_source
from ..interfaces import WorkerError
from ..models import (
    Build,
    BuildConfig,
    ChatAction,
    ChatItem,
    Design,
    PartFacts,
    Run,
    RunConfig,
    RunStatus,
    Target,
    Usage,
)
from . import describe, pointed, prompts
from .actions import (
    ACTIONS,
    EXPECTED,
    ActionError,
    Outcome,
    Relayout,
    Show,
    beside_a_job,
    guide,
    problems,
    right_form,
)
from .jobs import Job
from .pointed import Look, Pointed
from .session import Session, add, clean, spent, title_from
from .store import Plan

MAX_STEPS = 8
MAX_ACTIONS = 4
MAX_JOBS = 3
MAX_TARGETS = 1
MIN_JOB_USD = 0.05
# Kept back from a job, so that its result can still be explained.
RESERVE = 0.1
MAX_RESERVE_USD = 0.25
MAX_RESERVE_CALLS = 10
MAX_RESERVE_TOKENS = 200_000
SAYS_UNPROVEN = re.compile(r"\b(not|nobody has|never) (been )?proven\b", re.IGNORECASE)
FINISHED = {RunStatus.passed, RunStatus.failed}
SIZES = {"width", "height", "points"}
EDGE = SIZES | {"shape", "corner", "margin"}
DRAWN_TABS = {"board", "frep", "circuit"}
BUILD_TABS = DRAWN_TABS | {"layouts", "steps"}


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Call(Form):
    name: str
    args: dict[str, Any]


class Ask(Form):
    question: str
    options: list[str] = []


class Reply(Form):
    text: str
    actions: list[Call]
    ask: Ask | None = None
    targets: list[Show] = []
    finished: bool


class Consent(Form):
    reason: str
    asked: bool


class Stopped(Exception):
    """The user ended the turn."""


class Interrupted(Exception):
    """The engine shut down under a running job."""


class Agent:
    """One turn of a chat, from a message until nothing is left to do or to wait for."""

    def __init__(self, engine: Engine, session: Session) -> None:
        self.engine, self.session = engine, session
        self.task: asyncio.Task | None = None
        self.stopping = False
        self._job: Job | None = None
        self._item: ChatItem | None = None
        self._inbox: list[str] = []
        self._wake = asyncio.Event()
        self._call: asyncio.Task | None = None
        self._halting: asyncio.Task | None = None
        self._steps = self._jobs = 0
        self._asked = False
        # The plan whose button started this turn; no model can set it.
        self.pressed: str | None = None
        self._ended = ""
        self._notices: list[str] = []
        self._designs: dict[str, tuple[str, Design]] = {}
        self._checks: dict[str, str | None] = {}
        self._pointed: Pointed | None = None
        self._look: Look | None = None
        self._doubted: list[tuple[str, dict[str, Any]]] = []
        # True only while a job runs and the model has nothing to do.
        self._parked = False
        # What the model said on its way to an answer while a job runs; the page reads the
        # first text after a message as its whole answer.
        self._held: list[str] = []
        self._answered = False

    @property
    def chat(self):
        return self.session.chat

    def receive(self, text: str, plan: str | None = None, about: Pointed | None = None) -> None:
        self.pressed = plan
        self._pointed, self._look, self._doubted = about, None, []
        self.session.add("user", text, targets=[about.target()] if about else None)
        if about and not self.locked(pointed.path_of(self.engine, about.source), about.source):
            self._turn_to(about)
        self._inbox.append(text)
        self._wake.set()

    def _turn_to(self, about: Pointed) -> None:
        """Make the board that the user pointed at the one that every action works on."""
        if path := pointed.path_of(self.engine, about.source):
            return self.activate(path)
        build_id, ids = about.source.build_id, self.chat.build_ids
        if build_id not in ids:
            used = self.engine.builds.get(build_id, full=False).usage
            self.session.state.before[build_id] = used
        self.session.state.focus = "build"
        self.session.store.save_state(self.session.state)
        self.session.touch(build_ids=[*(i for i in ids if i != build_id), build_id])
        return None

    def locked(self, path: str | None, source: Source | None = None) -> bool:
        """Whether a running job is about another board, which must stay the active one."""
        job = self._job
        if job is None:
            return False
        if job.kind == "check":
            return path != self.engine.get(job.id).design_path
        return source is None or source.build_id != job.id

    def running(self) -> str:
        """What runs now, in plain words, or nothing."""
        job = self._job
        if job is None:
            return ""
        what = "A new layout" if job.free else "A build"
        if job.kind == "check":
            what = f"A check of {self.engine.get(job.id).design_path}"
        if job.done:
            return f"{what} has just ended and its result comes next"
        now = f" ({job.text[0].lower()}{job.text[1:]})" if job.text else ""
        return clean(f"{what} is running{now}", 300)

    def refusal(self, plan: str | None = None) -> str:
        """Why no message can be taken now, or nothing."""
        if self.stopping:
            return "the chat is being stopped; try again in a moment"
        if plan and self._job:
            return f"{self.running()}. Only one job runs at a time. Wait for it, or stop it"
        if self.chat.status == "waiting" and not plan:
            return ""
        if self._job is None or plan:
            return "the chat is working; wait for it or stop it"
        if self._inbox or not self._parked:
            return "your last message is still being answered; send the next one after that"
        return ""

    async def _look_at(self, about: Pointed) -> dict[str, Any]:
        """The facts about what the user pointed at, read once for each message."""
        if self._look is None:
            source, text = about.source, self._last_words()
            design, run = await self._pointed_board(source)
            self._look = pointed.look(design, about, text, run, self.facts(run))
            if source.build_id and (best := self.engine.builds.get(source.build_id).best) not in (
                None, source.candidate_id,
            ):  # fmt: skip
                self._look.data["note"] = (
                    f"The user looks at layout {source.candidate_id}, but actions work on the best "
                    f"layout {best}. The circuit is the same, the places differ."
                )
            if self.locked(source.design_path or (run.design_path if run else None), source):
                self._look.data["other_board"] = (
                    "The user points at another board than the one that the running job is about. "
                    "Answer from these facts; actions cannot work on that board now."
                )
        return describe.clip(self._look.data)

    async def _pointed_board(self, source: Source) -> tuple[Design, Run | None]:
        if source.design_path:
            return await self.load(source.design_path), self.last_check(source.design_path)
        run = self.engine.get(source.run_id) if source.run_id else None
        return await load_source(self.engine, source), run

    async def _named(self) -> dict[str, Any]:
        """The facts about the parts and nets that the user's message names."""
        about = self._pointed
        aside = about is not None and self.locked(
            pointed.path_of(self.engine, about.source), about.source
        )
        design, run = await self._pointed_board(about.source) if aside else await self.board(None)
        known = [*self._look.refs, *self._look.nets] if about and self._look else []
        every = [n for n in pointed.named(self._last_words(), design) if n not in known]
        if not every:
            return {}
        data = pointed.about_named(design, every, run, self.facts(run))
        if aside:
            data["board"] = "the one the user points at"
        return describe.clip(data)

    def _last_words(self) -> str:
        return next((i.text for i in reversed(self.chat.items) if i.kind == "user"), "")

    def needs_user(self) -> bool:
        """Whether only the user's decision on a repair can move this turn on."""
        job = self._job
        if job is None or job.approval is None or self._inbox or self._call:
            return False
        return job.approval[0] in job.told and self.engine.get(job.id).status == RunStatus.waiting

    def stop(self) -> None:
        if self.stopping:
            return
        self.stopping = True
        if self._call:
            self._call.cancel()
        if self._job:
            self._halting = asyncio.create_task(self._halt(self._job))
        self._wake.set()

    async def run(self) -> None:
        try:
            try:
                await self._converse()
            except Stopped:
                await self._wind_up()
            self.session.touch(status="waiting" if self._asked else "idle")
        except (asyncio.CancelledError, Interrupted):
            self.session.interrupt()
        except Exception as exc:  # noqa: BLE001
            if self._job:
                await self._halt(self._job)
            self.session.interrupt()
            self.session.add("error", f"Internal failure: {type(exc).__name__}: {exc}")
        finally:
            if self._job and self._job.task:
                self._job.task.cancel()

    async def _wind_up(self) -> None:
        if self._job:
            await self._job_result()
        self._say(f"Stopped. {self._ended}.".removesuffix(" ."), final=True)

    async def _converse(self) -> None:
        results: list[dict[str, Any]] = []
        while True:
            await self._turn(results)
            self._close_answer()
            results = []
            if self._inbox:
                continue
            if self._job is None:
                break
            if found := await self._next():
                results = [found]
        self._flush()

    def _close_answer(self) -> None:
        """A message that came during a job always gets an end that the page can see."""
        if self._job is None or self._inbox:
            return
        if self._held:
            self._say("")
        since = [i.kind for i in self.chat.items]
        since = since[[i.id for i in self.chat.items].index(self._job.item_id) + 1 :]
        if "user" not in since:
            return
        self._answered = True
        while since.pop(0) != "user" or "user" in since:
            pass
        if not {"say", "ask", "error"} & set(since):
            self.session.add("say", "Done.")

    # Thinking

    async def _turn(self, results: list[dict[str, Any]]) -> None:
        idle = False
        # A question that is still open must not end the turn about a result.
        self._asked = False
        ended = False
        # Calls in a wrong form that the model has not corrected yet.
        owed: dict[str, dict[str, Any]] = {}
        while True:
            self._set_status()
            ended = ended or any("plain" in r for r in results)
            if self._inbox:
                self._inbox.clear()
                self._steps = self._jobs = 0
                owed.clear()
                # The state says that the job runs; as a result it reads like a turn half done.
                results = [r for r in results if not r.get("later")]
                self._asked, self._ended, self._answered = False, "", False
                if self.pressed:
                    done = await self._build_pressed(self.pressed)
                    if done is None:
                        return None
                    results = [*results, done]
                    continue
            if why := self._must_end():
                return self._say(" ".join([*(r["plain"] for r in results if "plain" in r), why]))
            self._steps += 1
            last = self._steps == MAX_STEPS
            try:
                reply = await self._think(results, ended)
            except WorkerError as exc:
                self.session.add("error", f"The model call failed: {clean(exc, 500)}")
                return None
            if self._decided(results):
                return None
            if self._inbox and any("approval" in r for r in results):
                # The user asked something while a repair was being explained: answer that instead.
                continue
            end = bool(reply.finished or reply.ask) and all(c.name == "show" for c in reply.actions)
            # Correcting a call takes one step, and answering from it another.
            more = self._steps < MAX_STEPS - 1 and not self._must_end()
            if end and owed and more and not self._inbox:
                results = list(owed.values())
                owed.clear()
                continue
            targets = await self._targets(reply.targets)
            text = reply.text
            if not self._job:
                names = [c.name for c in reply.actions]
                text = planning.announce(text, names, self._with_blocks(reply.actions))
            self._say(text, targets, final=end)
            results, wrong = [], {}
            for n, call in enumerate(reply.actions):
                if n >= MAX_ACTIONS:
                    text = f"not done, only {MAX_ACTIONS} actions fit in a step"
                    results.append({"action": call.name[:40], "ok": False, "error": text})
                    break
                if last and call.name != "show":
                    results.append({"action": call.name[:40], "ok": False})
                    continue
                done = await self._act(call)
                results.append(done)
                if done.get("again"):
                    wrong[call.name] = done
                else:
                    owed = {n: r for n, r in owed.items() if n in ACTIONS and n != call.name}
                if self._asked:
                    self._flush()
                    return None
            owed |= wrong
            if reply.ask and clean(reply.ask.question):
                options = [clean(o, 80) for o in reply.ask.options[:4] if clean(o)]
                self._flush()
                self.session.add("ask", reply.ask.question, options=options)
                self._asked = True
                return None
            if self._inbox:
                continue
            if reply.finished and all(r["ok"] and not r["seen"] for r in results):
                return None
            if not reply.actions:
                if idle:
                    return None
                idle = True
                note = "you asked for no action; act now, or finish with an answer"
                results = [{"action": "none", "ok": False, "error": note}]

    async def _build_pressed(self, plan: str) -> dict[str, Any] | None:
        """Build the plan whose button was pressed; the press is the consent, and it counts once."""
        if self.stopping:
            raise Stopped
        try:
            done = await self._act(Call(name="build_plan", args={"plan": plan}), asked=True)
        finally:
            self.pressed = None
        if done.get("ok") is False:
            self.session.add("error", f"The build did not start: {done['error']}")
            return None
        return done

    def _decided(self, results: list[dict[str, Any]]) -> bool:
        """The user decided on a repair before its explanation was ready."""
        asked = [r["approval"] for r in results if "approval" in r]
        now = self._job.approval[0] if self._job and self._job.approval else None
        return bool(asked) and now not in asked and not self._inbox

    def _must_end(self) -> str:
        limits = self.chat.config.max_calls, self.chat.config.max_tokens
        if self._job and (self.left() <= 0 or used_up(self._with_job(), *limits)):
            return (
                "I cannot answer now: the rest of this chat's budget is kept for what is running. "
                f"{self.running()}."
            )
        if self.left() <= 0:
            return (
                f"The budget of this chat is used up: ${self._committed():.2f} of "
                f"${self.chat.config.max_cost_usd:.2f}. Raise it in the chat's settings to go on."
            )
        config = self.chat.config
        if reached := used_up(self._used(), config.max_calls, config.max_tokens):
            return f"This chat has used {reached}. Set another limit in its settings to go on."
        if self._steps >= MAX_STEPS:
            return f"I stopped after {MAX_STEPS} steps. Send a message if I should go on."
        return ""

    async def _think(self, results: list[dict[str, Any]], ended: bool = False) -> Reply:
        beside = self._job is not None and self._job.approval is None
        note = prompts.JOB_RUNS if beside else ""
        if beside and not results:
            note += "\n\n" + prompts.NOTHING_ASKED
        if results and not beside and self._answered:
            note = prompts.ANSWERED
        elif ended and self.chat.items[-1].kind == "user":
            note = prompts.ANSWER_TOO
        prompt = prompts.step_prompt(
            self.chat,
            await self._state(results),
            results,
            MAX_STEPS - self._steps + 1,
            self._notices,
            pointing=self._pointed is not None,
            note=note,
        )
        system = prompts.SYSTEM.replace("{actions}", guide())
        return await self._ask_model(prompt, Reply, system, "chat.step")

    async def stoppable[T](self, work: Awaitable[T]) -> T:
        """Paid work that ends when the user stops the turn."""
        if self.stopping:
            raise Stopped
        self._call = asyncio.ensure_future(work)
        try:
            return await self._call
        except asyncio.CancelledError:
            if self.stopping:
                raise Stopped from None
            raise
        finally:
            self._call = None

    async def _ask_model[M: BaseModel](
        self, prompt: str, form: type[M], system: str, label: str
    ) -> M:
        if self.stopping:
            raise Stopped
        worker = self.engine.modules.make_worker(self.chat.config)
        call = worker.run(prompt, form.model_json_schema(), system=system, label=label)
        self._call = asyncio.ensure_future(call)
        used = Usage(calls=1)
        try:
            result = await self._call
            used = result.usage
            return form.model_validate(result.data)
        except asyncio.CancelledError:
            if self.stopping:
                raise Stopped from None
            raise
        except ValidationError as exc:
            raise WorkerError(f"the reply does not fit: {problems(exc)}") from None
        except WorkerError as exc:
            used = getattr(exc, "usage", None) or used
            raise
        finally:
            self._call = None
            self.session.charge(used)

    async def _state(self, results: list[dict[str, Any]]) -> dict[str, Any]:
        """What is known now, small enough to send with every step."""
        designs = self.designs()
        state: dict[str, Any] = {"designs": designs[:40], "designs_in_total": len(designs)}
        path = self.chat.design_path
        if path:
            state["active_design"] = {"path": path}
            try:
                state["active_design"] |= describe.design_brief(await self.load(path))
            except EXPECTED as exc:
                state["active_design"]["error"] = clean(exc, 300)
            if any(r["action"] == "check" for r in results):
                state["last_check"] = "it has just ended, see its result"
            elif run := self.last_check(path):
                brief = describe.check_brief(run)
                brief["files_changed_since"] = await asyncio.to_thread(self._changed_since, run)
                if self._job and self._job.id == run.id:
                    brief["status"] = "still running, so its findings are not final"
                    del brief["outcome"]
                state["last_check"] = brief
            else:
                state["last_check"] = "this design has not been checked"
        state |= self._builds_state()
        if job := self._job:
            found = await asyncio.to_thread(job.jobs(self.engine).get, job.id)
            state["running_job"] = job.progress(found)
        state["talking_about"] = self.focus()
        if about := self._pointed:
            try:
                state["user_points_at"] = await self._look_at(about)
            except EXPECTED as exc:
                state["user_points_at"] = {"error": clean(exc, 300)}
        with contextlib.suppress(*EXPECTED):
            if facts := await self._named():
                state["user_names"] = facts
        config = self.chat.config
        state["machine_for_builds"] = config.machine
        if config.outline:
            state["outline_for_new_builds"] = describe.outline_line(config.outline)
        if config.layers:
            state["layers_for_new_builds"] = config.layers
        state["money_left_usd"] = round(self.left(), 2)
        state["steps_left"] = MAX_STEPS - self._steps + 1
        return state

    def _builds_state(self) -> dict[str, Any]:
        lines = [
            {
                "build": b.id,
                "status": describe.BUILD_WORDS.get(b.status, b.status.value),
                "description": describe.clip(b.spec, 200),
            }
            for b in self.engine.builds.listing()[:3]
        ]
        state: dict[str, Any] = {"newest_builds_in_workspace": lines} if lines else {}
        if self.chat.build_ids:
            try:
                build = self.need_build()
                plan = self.session.state.plans.get(build.id, Plan(description=build.spec))
                runs = self._job is not None and self._job.id == build.id
                brief = (
                    {"build": build.id, "status": "still running, see running_job"}
                    if runs else describe.build_brief(build, plan.notes, None)
                )  # fmt: skip
                state["last_build_of_this_chat"] = brief | {
                    "description": describe.clip(plan.description, 1500),
                    "changes": plan.changes,
                }
            except EXPECTED:
                pass
        return state

    # Speaking

    def _say(self, text: str, targets: list[Target] | None = None, *, final: bool = True) -> None:
        text = clean(text)
        if self._job and not final:
            self._held += [text] if text else []
            return
        if self._held:
            text, self._held = "\n\n".join([*self._held, *([text] if text else [])]), []
        if final and text and self._notices:
            already = SAYS_UNPROVEN.search(text)
            added = [n for n in self._notices if not (already and n == describe.UNPROVEN)]
            text = "\n\n".join([text, *added])
            self._notices.clear()
        if not text:
            return
        if not targets and self._job and self._job.approval:
            targets = self._job.targets
        self.session.add("say", text, targets=targets)

    def _flush(self) -> None:
        if self._held:
            self._say("")
        if self._notices:
            text, self._notices = "\n\n".join(self._notices), []
            self.session.add("say", text)

    def _set_status(self) -> None:
        waits = self._job is not None and self._job.approval is not None
        self.session.touch(status="waiting" if waits else "working")

    async def _targets(self, wanted: list[Show]) -> list[Target]:
        found = []
        for show in wanted[:MAX_TARGETS]:
            with contextlib.suppress(*EXPECTED):
                found += await self.target(show)
        return found

    # Acting

    async def _act(self, call: Call, asked: bool = False) -> dict[str, Any]:
        """Validate and execute one action; what went wrong goes back to the model."""
        name, seen = call.name, self._look

        def refused(why: str) -> dict[str, Any]:
            found = {"action": clean(name, 40), "ok": False, "error": clean(why, 600)}
            if seen and seen.label:
                found["user_points_at"] = clean(seen.label, 300)
            given = json.dumps(call.args, ensure_ascii=False, default=str)
            self.session.store.refuse(found["action"], clean(given, 1000), found["error"])
            return found

        def malformed(why: str) -> dict[str, Any]:
            return refused(why) | {"again": True, "right_form": right_form(name)}

        action = ACTIONS.get(name)
        if action is None:
            return malformed(f"unknown action; known: {', '.join(ACTIONS)}")
        filled = pointed.fill(name, action.args, call.args, seen) if seen else {}
        try:
            args = action.args.model_validate(call.args | filled)
        except ValidationError as exc:
            return malformed(f"wrong arguments: {problems(exc)}")
        given = args.model_dump(exclude_defaults=True)
        if seen and (name, given) not in self._doubted and (
            others := pointed.strays(name, given, seen)
        ):  # fmt: skip
            self._doubted.append((name, given))
            return refused(
                f"not done yet: the user points at something else than {', '.join(others[:5])} and "
                "wrote no name. Use what the user points at, or ask which one is meant. Only if the "
                "message clearly describes the other one, ask for the same action again"
            )
        if self._job and not beside_a_job(name, action, args):
            return refused(
                f"{self.running()}. This would start a second job or change what the running one "
                "works on, so it has to wait. The user can stop the running one with the Stop "
                "button or by asking for it"
            )
        if name == "stop_job" and self._job and not self._job.done:
            try:
                consent = await self._consent(name, {"running": self.running()})
            except WorkerError as exc:
                return refused(f"could not verify that the user asked for this: {exc}")
            if not consent.asked:
                return refused("not stopped, because the user did not ask to stop it. It goes on")
        if action.job:
            if self._jobs >= MAX_JOBS:
                return refused(f"only {MAX_JOBS} jobs can start for one message")
            if not action.free and self._budget_for_job() < MIN_JOB_USD:
                return refused(f"only ${self.left():.2f} are left, too little to start a job")
            try:
                consent = (
                    Consent(reason="", asked=True) if asked else await self._consent(name, given)
                )
            except WorkerError as exc:
                return refused(f"could not verify that the user asked for this: {exc}")
            except EXPECTED as exc:
                return refused(str(exc))
            if not consent.asked:
                return refused(
                    "not started, because the user did not ask for this job. Answer from what is "
                    f"known, or offer it. Reason: {consent.reason}"
                )
            self._jobs += 1
            if not self.chat.title:
                asked = [i.text for i in self.chat.items if i.kind == "user"]
                self.session.touch(title=title_from(asked[-1]))
        item = self.session.add("action", action=ChatAction(name=name, args=given))
        self._item = item
        try:
            outcome = await action.run(self, args)
        except EXPECTED as exc:
            why = clean(exc, 600)
            self._put(item.id, status=RunStatus.error, summary=clean(exc, 200))
            return {"action": name, "ok": False, "error": why} | (
                {"user_points_at": clean(seen.label, 300)} if seen and seen.label else {}
            )
        if self.stopping:
            if action.job is False:
                self._put(item.id, status=RunStatus.passed, summary=outcome.summary)
            raise Stopped
        if action.job:
            if self._asked:
                return {"action": name, "ok": True, "seen": True, "data": outcome.data}
            return outcome.data
        self._put(
            item.id, targets=outcome.targets, status=RunStatus.passed, summary=outcome.summary
        )
        done = {
            "action": name,
            "ok": True,
            "seen": outcome.seen,
            "data": describe.clip(outcome.data),
        }
        return done | ({"filled_in_from_pointing": filled} if filled else {})

    async def _consent(self, name: str, args: dict[str, Any]) -> Consent:
        """A second look that sees the user's words but no state, reports or design text."""
        if name == "check_design":
            args = {"design": self.chat.design_path} | args
        if name in ("build_again", "relayout"):
            args = {"old_description": self.plan(args.get("build"))[0]} | args
        prompt = prompts.consent_prompt(self.chat, name, args)
        system = prompts.STOP_CONSENT if name == "stop_job" else prompts.CONSENT
        return await self._ask_model(prompt, Consent, system, "chat.consent")

    def _put(self, item_id: str, *, targets: list[Target] | None = None, **action: Any) -> None:
        item = next(i for i in self.chat.items if i.id == item_id)
        changes: dict[str, Any] = {"action": item.action.model_copy(update=action)}
        if targets is not None:
            changes["targets"] = targets
        self.session.put(item.model_copy(update=changes))

    # Money

    def _used(self) -> Usage:
        return spent(self.engine, self.chat, self.session.state)

    def _committed(self) -> float:
        return self._used().cost_usd

    def _models_for_job(self, before: Usage) -> dict[str, Any]:
        """The chat's models, and what is left of its calls and tokens for a job."""
        config, used = self.chat.config, self._used()
        calls, tokens = limits_for(used, config.max_calls, config.max_tokens)
        found = {"model": config.model, "worker": config.worker, "jobs": config.jobs}
        found |= {"max_calls": None, "max_tokens": None}
        if calls is not None:
            left = calls - used.calls
            left -= min(int(left * RESERVE), MAX_RESERVE_CALLS)
            found["max_calls"] = max(before.calls + left, 1)
        if tokens is not None:
            now = used.input_tokens + used.output_tokens
            start = before.input_tokens + before.output_tokens
            left = tokens - now
            left -= min(int(left * RESERVE), MAX_RESERVE_TOKENS)
            found["max_tokens"] = max(start + left, 1)
        return found

    def _with_job(self) -> Usage:
        """What is used, with the calls and tokens that a running job may still take."""
        used, job = self._used(), self._job
        if job is None or job.free:
            return used
        run = job.jobs(self.engine).get(job.id, full=False)
        calls, tokens = run.config.max_calls, run.config.max_tokens
        if calls is not None:
            used = add(used, Usage(calls=max(calls - run.usage.calls, 0)))
        if tokens is not None:
            now = run.usage.input_tokens + run.usage.output_tokens
            used = add(used, Usage(input_tokens=max(tokens - now, 0)))
        return used

    def left(self) -> float:
        """What the chat may still spend, with a running job counted at its full cap."""
        committed = self._committed()
        if job := self._job:
            used = add(self._job_usage(job), job.before, -1).cost_usd
            committed += max(job.cap - used, 0)
        return self.chat.config.max_cost_usd - committed

    def _budget_for_job(self) -> float:
        left = self.left()
        return round(left - min(left * RESERVE, MAX_RESERVE_USD), 4)

    # Jobs

    def _job_usage(self, job: Job) -> Usage:
        return job.jobs(self.engine).get(job.id, full=False).usage

    async def check(self, path: str, *, deep: bool, repair: bool) -> Outcome:
        cap, engine = self._budget_for_job(), self.engine
        old = self._resumable(path, deep)
        if old:
            limit = old.usage.cost_usd + cap
            config = old.config.model_copy(
                update={"deep": deep, "repair": repair, "max_cost_usd": limit}
                | self._models_for_job(old.usage)
            )
            run = old
        else:
            config = RunConfig(
                max_cost_usd=cap, deep=deep, repair=repair, **self._models_for_job(Usage())
            )
            run = engine.create_run(path, config)
        after = len(engine.events(run.id))
        engine.start(run.id, config)
        self._checks[path] = run.id
        self.session.state.focus = "check"
        return await self._launch(Job("check", run.id, self._item.id, cap, run.usage), after)

    def _same_models(self, config: RunConfig) -> bool:
        mine = self.chat.config
        return all(getattr(config, n) == getattr(mine, n) for n in ("model", "worker", "jobs"))

    def _resumable(self, path: str, deep: bool) -> Run | None:
        """A run of this chat that can go on instead of starting, and paying, from zero."""
        for run_id in reversed(self.chat.run_ids):
            try:
                run = self.engine.get(run_id)
                if run.design_path != path or not self._same_models(run.config):
                    continue
                if self.engine.interrupted(run_id) or run.status == RunStatus.cancelled:
                    return run if run.config.deep == deep else None
                if deep and not run.config.deep and run.status in FINISHED:
                    return None if self._changed_since(run) else run
            except (NotFound, ValueError):
                continue
            return None
        return None

    async def build(
        self,
        description: str,
        changes: list[str],
        layouts: int,
        old: str | None = None,
        *,
        settle: Callable[[BuildConfig], BuildConfig] | None = None,
        approved: dict[str, Any] | None = None,
        started: Callable[[str], None] = lambda _: None,
        blocks: list[str] | None = None,
    ) -> Outcome:
        """Show a plan, or build at once if it is `approved`, names blocks or needs no plan."""
        cap, builds, config = self._budget_for_job(), self.engine.builds, self.chat.config
        spec = join_plan(description, changes)
        plans, plan = self.session.state.plans, Plan(description=description, changes=changes)
        if changes and (known := plans.get(self.base_build(old).id)):
            plan.outline, plan.layers = known.outline, known.layers
            plan.machine, plan.blocks = known.machine, known.blocks
        plan.blocks = list(dict.fromkeys([*plan.blocks, *(blocks or [])]))
        options = BuildConfig(
            blocks=plan.blocks,
            machine=plan.machine or config.machine,
            outline=plan.outline or config.outline, layers=plan.layers or config.layers,
            candidates=layouts, max_cost_usd=cap, **self._models_for_job(Usage()),
        )  # fmt: skip
        if approved is None and not plan.blocks and planning.asks_first():
            outcome = await planning.propose(self, spec, options, self._item.id)
            self._asked = True
            return outcome
        if settle:
            options = settle(options)
            cap = options.max_cost_usd
            plan.outline, plan.layers, plan.machine = (
                options.outline,
                options.layers,
                options.machine,
            )
        unfinished = None if approved else self._unfinished_build(spec, options)
        build = unfinished or builds.create(spec, options, approved=approved)
        options = options.model_copy(
            update={"max_cost_usd": build.usage.cost_usd + cap} | self._models_for_job(build.usage)
        )
        after = len(builds.events(build.id))
        builds.start(build.id, options)
        started(build.id)
        state = self.session.state
        state.plans[build.id] = plan
        state.focus = "build"
        return await self._launch(Job("build", build.id, self._item.id, cap, build.usage), after)

    async def relayout(self, args: Relayout) -> Outcome:
        builds, old = self.engine.builds, self.base_build(args.build)
        asked, board = builds.edge(old.id), await asyncio.to_thread(builds.shape, old.id)
        edge = args.model_dump(include=EDGE, exclude_none=True)
        if args.smaller:
            if edge.keys() & SIZES:
                raise ActionError("give a size or smaller, not both")
            outline = smaller(asked, board, fitted=self._was_fitted(old))
            outline = reshape(outline, board, **edge) or outline
        else:
            outline = reshape(asked, board, **edge)
        if not (outline or args.layers or args.machine or args.layouts):
            raise ActionError("say what to change: smaller, shape, size, corner, layers or machine")
        new = builds.relayout(old.id, outline=outline, layers=args.layers, machine=args.machine,
                              candidates=args.layouts)  # fmt: skip
        builds.start(new.id)
        state = self.session.state
        known = state.plans.get(old.id, Plan(description=old.spec))
        notes = {k: v for k, v in known.notes.items() if k not in ("board_size", "size_before")}
        design = builds.design(old.id, old.best) if old.best else None
        if before := describe.size(design) if design else None:
            notes["size_before"] = before
        chosen = {"outline": outline, "layers": args.layers, "machine": args.machine}
        chosen = {name: value for name, value in chosen.items() if value is not None}
        state.plans[new.id] = known.model_copy(update={"notes": notes} | chosen)
        state.focus = "build"
        job = Job("build", new.id, self._item.id, 0, new.usage, notes=notes, free=True)
        return await self._launch(job, 0)

    def _with_blocks(self, calls: list[Call]) -> bool:
        """Whether a board that is built again has ready blocks."""
        for call in calls:
            if call.name == "build_again":
                with contextlib.suppress(ActionError, NotFound):
                    old = self.base_build(call.args.get("build"))
                    known = self.session.state.plans.get(old.id)
                    return bool(known and known.blocks)
        return False

    def base_build(self, build_id: str | None) -> Build:
        """The build to change; a new layout that did not fit gives way to the one before it."""
        build = self.need_build(build_id)
        while build_id is None and build.parent and not build.best:
            try:
                build = self.engine.builds.get(build.parent)
            except NotFound:
                break
        return build

    def _was_fitted(self, build: Build) -> bool:
        while build.parent:
            try:
                build = self.engine.builds.get(build.parent, full=False)
            except NotFound:
                return False
            edge = self.engine.builds.edge(build.id)
            if edge and edge.shape == "fit":
                return True
        return False

    def _unfinished_build(self, spec: str, options: BuildConfig):
        builds = self.engine.builds
        for build_id in reversed(self.chat.build_ids):
            with contextlib.suppress(NotFound, ValueError):
                build = builds.get(build_id, full=False)
                ended = build.status == RunStatus.cancelled or builds.interrupted(build_id)
                same = all(
                    getattr(build.config, name) == getattr(options, name)
                    for name in ("machine", "outline", "layers", "blocks")
                )
                if build.spec == spec and same and ended and build.parent is None:
                    return build
        return None

    def plan(self, build_id: str | None) -> tuple[str, list[str]]:
        build = self.need_build(build_id)
        plan = self.session.state.plans.get(build.id)
        return (plan.description, plan.changes) if plan else (build.spec, [])

    async def _launch(self, job: Job, after: int) -> Outcome:
        self._job = job
        ids = self.chat.run_ids if job.kind == "check" else self.chat.build_ids
        name = "run_ids" if job.kind == "check" else "build_ids"
        self.session.store.save_state(self.session.state)
        self.session.touch(**{name: [*(i for i in ids if i != job.id), job.id]})
        self._show_job()
        job.task = asyncio.create_task(job.follow(self.engine, after, self._job_changed))
        found = await self._next()
        return Outcome("", found or {"action": job.kind, "ok": True, "seen": True, "later": True})

    def _job_changed(self, news: bool) -> None:
        if news and self._job:
            self._show_job()
            self._set_status()
        self._wake.set()

    def _show_job(self, **final: Any) -> None:
        job = self._job
        usage = self._job_usage(job)
        self._put(
            job.item_id,
            targets=job.targets or [job.link("steps")],
            **{
                "status": RunStatus.waiting if job.approval else RunStatus.running,
                "summary": job.text or "Starting",
                "run_id": job.id if job.kind == "check" else None,
                "build_id": job.id if job.kind == "build" else None,
                "seconds": round(time.monotonic() - job.started, 1),
                "usage": add(usage, job.before, -1),
                **final,
            },
        )

    async def _next(self) -> dict[str, Any] | None:
        """Wait for the job: its result, a repair to decide on, or None for a message."""
        while True:
            job = self._job
            if job.done:
                found = await self._job_result()
                if self.stopping:
                    raise Stopped
                return found
            if not self.stopping:
                if job.approval and job.approval[0] not in job.told:
                    job.told.add(job.approval[0])
                    return await self._approval_result(job)
                if self._inbox:
                    return None
            self._wake.clear()
            self._parked = True
            try:
                await self._wake.wait()
            finally:
                self._parked = False

    async def _approval_result(self, job: Job) -> dict[str, Any]:
        finding_id, fix = job.approval
        run = self.engine.get(job.id)
        finding = next((f for f in run.findings if f.id == finding_id), None)
        summary = clean(fix.summary, 300).rstrip(".")
        design = None
        with contextlib.suppress(*EXPECTED):
            design = await self.load(run.design_path)
        return {
            "action": "check_design",
            "ok": True,
            "seen": True,
            "approval": finding_id,
            "status": "waits for the user to approve or reject one repair with the panel's buttons",
            "finding": describe.clip(describe.finding_data(finding, run, design))
            if finding
            else None,
            "repair": {
                "summary": summary,
                "steps": [describe.step(e, fmt=str) for e in fix.edits],
            },
            "approve_button": "tries the repair on a copy and checks the copy; the user's files "
            "stay as they are",
            "reject_button": "leaves the finding open, and the check goes on without this repair",
            "tell": "Write 2 to 4 sentences about this repair only: what is wrong, what it "
            "changes, what could speak against it. The check has not ended, so do not report "
            "other findings, and leave out what you already told about approving.",
            "plain": f"A repair needs your decision in the panel: {summary}.",
        }

    async def _job_result(self) -> dict[str, Any]:
        """Close the action of a job that ended, and say what came of it."""
        job = self._job
        while not job.done:
            self._wake.clear()
            await self._wake.wait()
        jobs = job.jobs(self.engine)
        if jobs.interrupted(job.id):
            raise Interrupted
        found = jobs.get(job.id)
        if job.kind == "check":
            summary, data = describe.check_outcome(found), describe.fresh_check(found)
            job.targets = describe.check_targets(found)
            if (missed := len(found.unchecked_parts)) and found.status in FINISHED:
                were = "part was" if missed == 1 else "parts were"
                names = clean(", ".join(found.unchecked_parts[:8]), 200)
                more = ", ..." if missed > 8 else ""
                self._notices.append(
                    f"{missed} {were} not checked against a datasheet: {names}{more}."
                )
        else:
            board = None
            job.targets = describe.build_targets(found)
            if job.free:
                self._notices.append("The new layout cost nothing.")
            if found.best:
                self._notices.append(describe.UNPROVEN)
                with contextlib.suppress(*EXPECTED):
                    board, _ = await self.board("build", job.id)
                    job.notes["board_size"] = describe.size(board)
            summary = describe.build_outcome(found)
            data = describe.build_brief(found, job.notes, board)
            self.session.state.plans[job.id].notes = job.notes
            self.session.store.save_state(self.session.state)
        self._show_job(status=found.status, summary=clean(summary, 500))
        self._job, self._ended = None, summary
        self._set_status()
        kind = "The check" if job.kind == "check" else "The build"
        return {
            "action": job.kind, "ok": True, "seen": True, "data": data,
            "plain": f"{kind} has ended. {summary}.",
        }  # fmt: skip

    async def _halt(self, job: Job) -> None:
        with contextlib.suppress(Conflict, NotFound):
            if job.kind == "check":
                await self.engine.cancel(job.id)
            elif self.engine.builds.get(job.id).candidates:
                self.engine.builds.stop(job.id)
            else:
                await self.engine.builds.cancel(job.id)

    async def stop_job(self) -> Outcome:
        if self._job is None:
            raise ActionError("nothing is running")
        await self._halt(self._job)
        found = await self._job_result()
        return Outcome(found["plain"], found["data"])

    # Looking things up

    def designs(self) -> list[dict[str, str]]:
        return self.engine.designs()

    def find_design(self, name: str) -> str:
        found = self.designs()
        wanted = name.strip().strip("/").lower()
        tests = [
            lambda d: d["path"] == name,
            lambda d: wanted in (d["path"].lower(), d["name"].lower()),
            lambda d: wanted in d["path"].lower().split("/"),
            lambda d: wanted and wanted in d["path"].lower(),
        ]
        for test in tests:
            hits = [d["path"] for d in found if test(d)]
            if len(hits) == 1:
                return hits[0]
            if hits:
                raise ActionError(f"{name!r} fits several designs: {', '.join(hits[:10])}")
        known = ", ".join(d["path"] for d in found[:20]) or "none"
        raise ActionError(f"there is no design {name!r}; known: {known}")

    def active_design(self) -> str:
        if self.chat.design_path:
            return self.chat.design_path
        found = self.designs()
        if len(found) == 1:
            return found[0]["path"]
        raise ActionError("no design is active; name one, or ask the user which one is meant")

    def activate(self, path: str) -> None:
        if self.locked(path):
            raise ActionError(f"{self.running()}. The active design can change when it is over")
        self.session.state.focus = "check"
        self.session.store.save_state(self.session.state)
        self.session.touch(design_path=path)

    async def load(self, path: str) -> Design:
        source = self.engine.resolve_design(path)
        key = await asyncio.to_thread(lambda: hash_files(design_files(source)))
        if path not in self._designs or self._designs[path][0] != key:
            try:
                design = await asyncio.to_thread(self.engine.modules.load, source)
            except Exception as exc:
                raise ActionError(f"the design cannot be read: {exc}") from exc
            self._designs[path] = key, design
        return self._designs[path][1]

    def last_check(self, path: str) -> Run | None:
        """The newest finished check of a design in this workspace, or else the newest one."""
        if path not in self._checks:
            # The checks of this chat come first, since they are what it is about.
            own = [self.engine.get(i) for i in reversed(self.chat.run_ids)]
            runs = [r for r in [*own, *self.engine.list_runs()]
                    if r.design_path == path and r.status != RunStatus.queued]  # fmt: skip
            best = next((r for r in runs if r.status in FINISHED), runs[0] if runs else None)
            self._checks[path] = best.id if best else None
        run_id = self._checks[path]
        return self.engine.get(run_id) if run_id else None

    def _changed_since(self, run: Run) -> bool:
        try:
            files = design_files(self.engine.resolve_design(run.design_path))
            return max((f.stat().st_mtime for f in files), default=0) > run.created
        except (OSError, ValueError):
            return True

    def need_check(self) -> Run:
        path = self.active_design()
        run = self.last_check(path)
        if run is None:
            raise ActionError(f"{path} has not been checked, so nothing is known about its faults")
        return run

    def need_build(self, build_id: str | None = None):
        if build_id is None and not self.chat.build_ids:
            raise ActionError("this chat has not built a board yet")
        return self.engine.builds.get(build_id or self.chat.build_ids[-1])

    def focus(self) -> str | None:
        return self.session.state.focus or ("check" if self.chat.design_path else None)

    async def board(
        self, source: str | None, build_id: str | None = None
    ) -> tuple[Design, Run | None]:
        """The design that is talked about, and the check that belongs to it."""
        if (source or self.focus()) == "build":
            build = self.need_build(build_id)
            with_design = [build.best] if build.best else [c.id for c in build.candidates]
            for candidate_id in with_design[:5]:
                with contextlib.suppress(NotFound):
                    load = self.engine.builds.design
                    return await asyncio.to_thread(load, build.id, candidate_id), None
            raise ActionError("that build has no board")
        path = self.active_design()
        return await self.load(path), self.last_check(path)

    def facts(self, run: Run | None) -> dict[str, PartFacts]:
        return self.engine.facts(run.id) if run else {}

    # The side panel

    def panel(
        self, source: str | None, tab: str, *, finding: str | None = None,
        layout: str | None = None, refs: list[str] | None = None, nets: list[str] | None = None,
    ) -> list[Target]:  # fmt: skip
        """A link into the last check or build, or nothing if there is none."""
        more = {"refs": refs or [], "nets": nets or []}
        if (source or self.focus()) == "build":
            build = self.need_build()
            candidate = layout or (build.best if tab in DRAWN_TABS else None)
            return [Target(tab=tab, build_id=build.id, candidate_id=candidate, **more)]
        path = self.chat.design_path
        run = self.last_check(path) if path else None
        if path and tab in DRAWN_TABS and (run is None or self._changed_since(run)):
            return [Target(tab=tab, design_path=path, **more)]
        return [Target(tab=tab, run_id=run.id, finding_id=finding, **more)] if run else []

    async def target(self, show: Show) -> list[Target]:
        """A link the model asked for, only if everything in it exists."""
        source = show.source or ("build" if show.tab == "layouts" or show.layout else None)
        source = source or ("check" if show.finding or show.tab in ("findings", "report") else None)
        source = source or self.focus()
        if source is None:
            raise ActionError("nothing is open yet; check a design or build a board first")
        if source == "build":
            build = self.need_build()
            if show.finding or show.tab not in BUILD_TABS:
                raise ActionError(f"a build has only the tabs {', '.join(sorted(BUILD_TABS))}")
            if show.layout and show.layout not in {c.id for c in build.candidates}:
                raise ActionError(f"there is no layout {show.layout!r}")
        else:
            if show.tab in DRAWN_TABS and not show.finding:
                run = None
                self.active_design()
            else:
                run = self.need_check()
            if show.layout or show.tab == "layouts":
                raise ActionError("a check has no layouts")
            if run and show.finding and show.finding not in {f.id for f in run.findings}:
                raise ActionError(f"there is no finding {show.finding!r}")
        if show.refs or show.nets or show.tab in ("board", "frep"):
            design, _ = await self.board(source)
            if show.tab in ("board", "frep") and design.board is None:
                raise ActionError("this design has no board yet, only a circuit")
            missing = [r for r in show.refs if design.part(r) is None]
            missing += [n for n in show.nets if design.net(n) is None]
            if missing:
                raise ActionError(f"not on this board: {', '.join(missing[:10])}")
        return self.panel(source, show.tab, finding=show.finding, layout=show.layout,
                          refs=show.refs, nets=show.nets)  # fmt: skip


def join_plan(description: str, changes: list[str]) -> str:
    if not changes:
        return description
    lines = [f"{n}. {change}" for n, change in enumerate(changes, 1)]
    return (
        f"{description}\n\nChanges the user asked for later, in order. "
        "Where they differ from the text above or from each other, the later one wins:\n"
        + "\n".join(lines)
    )
