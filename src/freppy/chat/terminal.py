from __future__ import annotations

import asyncio
import contextlib
import signal
from pathlib import Path
from typing import Annotated

import typer

from ..engine import Conflict, Engine, NotFound
from ..engine.report import step
from ..features.plan.terminal import Shown
from ..models import Chat, ChatConfig, ChatItem, Fix
from .chats import Chats

HELP = (
    "Ctrl-C or /stop ends what is running. /approve and /reject decide on a proposed repair. "
    "/build starts the plan shown last and /no puts it aside. /quit leaves."
)


def show(item: ChatItem, shown: dict[str, str]) -> None:
    """Print what is new in an item; design text must not reach the terminal as control codes."""
    from ..cli import plain

    lines = [plain(line) for line in item.text.splitlines()]
    if item.kind == "user":
        return
    if item.action:
        a = item.action
        text = f"  [{a.name}] {plain(a.summary) or a.status.value}"
        if a.status in ("error", "cancelled"):
            text += f" ({a.status.value})"
    elif item.kind == "error":
        text = f"error: {' '.join(lines)}"
    else:
        text = "\n".join(lines + [f"  - {plain(o)}" for o in item.options])
    if shown.get(item.id) != text:
        shown[item.id] = text
        typer.echo(text)


def pending(engine: Engine, chat: Chat) -> tuple[str, str, Fix] | None:
    """The repair that waits for a decision: run, finding and fix."""
    if chat.status != "waiting" or not chat.run_ids:
        return None
    run_id = chat.run_ids[-1]
    found = None
    for event in engine.events(run_id):
        if event.type == "approval_requested":
            found = run_id, event.data["finding_id"], Fix.model_validate(event.data["fix"])
        elif event.type in ("approval_resolved", "run_finished"):
            found = None
    return found


async def talk(engine: Engine, chats: Chats, chat: Chat) -> None:
    from ..cli import plain, read_line

    shown: dict[str, str] = {}
    plans = Shown(chats)
    asked: set[tuple[str, str]] = set()

    async def follow() -> None:
        async for event in chats.subscribe(chat.id):
            if event.item:
                show(plans.words(event.item), shown)
                if text := plans.new(event.item):
                    typer.echo(f"\n{text}\n")
            now = chats.get(chat.id) if event.chat else None
            if now and (repair := pending(engine, now)) and repair[:2] not in asked:
                asked.add(repair[:2])
                typer.echo(f"\nProposed repair: {plain(repair[2].summary)}")
                for edit in repair[2].edits:
                    typer.echo(f"  - {step(edit, fmt=plain)}")
                typer.echo("It is tried on a copy. Type /approve or /reject, or ask about it.")
            if now and now.status != "working":
                typer.echo("> ", nl=False)

    async def stop() -> None:
        with contextlib.suppress(Conflict, NotFound):
            await chats.stop(chat.id)

    loop, stops = asyncio.get_running_loop(), set()

    def interrupt() -> None:
        if chats.get(chat.id).status == "idle":
            typer.echo("\n/quit leaves.")
            return
        task = asyncio.create_task(stop())
        stops.add(task)
        task.add_done_callback(stops.discard)

    # Windows has no such handler: there Ctrl-C ends the chat.
    with contextlib.suppress(NotImplementedError):
        loop.add_signal_handler(signal.SIGINT, interrupt)
    follower = asyncio.create_task(follow())
    typer.echo("> ", nl=False)
    try:
        while line := await read_line():
            text = line.strip()
            if not text:
                continue
            if text in ("/quit", "/exit"):
                break
            try:
                if text == "/stop":
                    await stop()
                elif text in ("/approve", "/reject"):
                    if repair := pending(engine, chats.get(chat.id)):
                        engine.approve(repair[0], repair[1], text == "/approve")
                    else:
                        typer.echo("No repair waits for a decision.")
                elif text in ("/build", "/no"):
                    said = plans.build() if text == "/build" else await plans.decline()
                    if said:
                        typer.echo(f"{said}\n> ", nl=False)
                elif text.startswith("/"):
                    typer.echo(HELP)
                else:
                    chats.send(chat.id, text)
            except (Conflict, NotFound, ValueError) as exc:
                typer.echo(f"error: {plain(exc)}")
        else:
            # Piped input ends at once, but its last answer should still be seen.
            await chats.settled(chat.id)
    finally:
        with contextlib.suppress(NotImplementedError):
            loop.remove_signal_handler(signal.SIGINT)
        await chats.shutdown()
        await asyncio.wait({follower}, timeout=2)
        await engine.shutdown()


def chat(
    workspace: Annotated[Path, typer.Argument(help="Folder with designs.")] = Path(),
    resume: Annotated[str | None, typer.Option("--resume", help="Go on with this chat.")] = None,
    model: Annotated[str | None, typer.Option(help="Model name.")] = None,
    machine: Annotated[str | None, typer.Option(help="Machine or fab for new boards.")] = None,
    max_cost: Annotated[float | None, typer.Option(help="Spending cap in USD.")] = None,
    worker: Annotated[str | None, typer.Option(help="Worker, see: freppy workers.")] = None,
    max_calls: Annotated[int | None, typer.Option(min=1, help="Most model calls.")] = None,
    max_tokens: Annotated[int | None, typer.Option(min=1, help="Most tokens.")] = None,
) -> None:
    """Talk about the boards of a workspace: check them, ask about them, build new ones."""
    from ..cli import fail, make_engine, say_places

    if not workspace.is_dir():
        raise fail(f"not a folder: {workspace}")
    engine = make_engine(workspace)
    chats = Chats(engine)
    given = {"model": model, "machine": machine, "max_cost_usd": max_cost,
             "worker": worker, "max_calls": max_calls, "max_tokens": max_tokens}  # fmt: skip
    given = {name: value for name, value in given.items() if value is not None}
    try:
        if resume:
            found = chats.get(resume)
            if given:
                chats.update(resume, {"config": found.config.model_copy(update=given)})
        else:
            found = chats.create(ChatConfig(**given))
    except (NotFound, Conflict, ValueError) as exc:
        raise fail(exc) from None
    say_places(chats.get(found.id).config)
    typer.echo(HELP)
    asyncio.run(talk(engine, chats, found))
    typer.echo(f"\n{chats.get(found.id).usage.price()} spent. "
               f"Go on with: freppy chat --resume {found.id}")  # fmt: skip
