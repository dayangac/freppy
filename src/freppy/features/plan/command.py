from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

if TYPE_CHECKING:
    from ...models import BuildConfig
    from .model import BoardPlan, Figure

Spec = Annotated[str, typer.Argument(metavar="DESCRIPTION", help="What the board must do.")]
Out = Annotated[Path | None, typer.Option("--out", "-o", help="Write the plan to this file.")]
Layouts = Annotated[
    int, typer.Option("--candidates", "-n", min=1, max=10_000, help="Boards to try.")
]
MachineName = Annotated[str | None, typer.Option(help="Machine or fab profile that will make it.")]
ModelName = Annotated[str | None, typer.Option(help="Model name.")]
WorkerName = Annotated[str | None, typer.Option(help="Worker, as listed by: freppy workers.")]
MaxCost = Annotated[float | None, typer.Option(help="Spending cap in USD for plan and build.")]
LayerCount = Annotated[
    int | None, typer.Option("--layers", metavar="1|2|4", help="Copper layers of the board.")
]
AsJson = Annotated[bool, typer.Option("--json", help="Print the plan as JSON.")]
Root = Annotated[Path, typer.Option("--workspace", "-w", help="Folder that holds .freppy.")]
MARK = {"said": "you said", "datasheet": "datasheet", "assumed": "assumed"}


def commands(app: typer.Typer) -> None:
    @app.command()
    def plan(
        spec: Spec,
        out: Out = None,
        layouts: Layouts = 1,
        machine: MachineName = None,
        model: ModelName = None,
        max_cost: MaxCost = None,
        worker: WorkerName = None,
        layers: LayerCount = None,
        as_json: AsJson = False,
        workspace: Root = Path(),
    ) -> None:
        """Say what a description would become and what it may cost. One model call, no board."""
        from ... import cli
        from .planner import AuthorStop

        given = {"machine": machine, "model": model, "max_cost_usd": max_cost, "worker": worker,
                 "layers": layers, "candidates": layouts}  # fmt: skip
        try:
            made = asyncio.run(_make(cli.make_engine(workspace), spec, given))
            if out:
                out.write_text(made.model_dump_json(indent=1) + "\n", encoding="utf-8")
        except AuthorStop as exc:
            raise cli.fail(f"{exc.title}. {exc.detail}") from None
        except (ValueError, OSError) as exc:
            raise cli.fail(exc) from None
        if as_json:
            typer.echo(json.dumps(made.model_dump(mode="json", exclude={"spec"}), indent=1))
        else:
            typer.echo(cli.plain(as_text(made)))
            if out:
                typer.echo(f"\nBuild it with: freppy build --plan {out}")
        if made.impossible:
            raise typer.Exit(1)


async def _make(engine, spec: str, given: dict) -> BoardPlan:
    from ...models import BuildConfig
    from .cost import own_builds
    from .planner import make_plan
    from .store import Plans

    config = BuildConfig(**{k: v for k, v in given.items() if v is not None})
    config = engine.modules.settle(config)
    engine.builds.check_shape(config)
    rows = own_builds(engine, config.model)
    plan = await make_plan(
        spec, config, engine.modules.get_machine(config.machine),
        engine.modules.make_worker(config), rows=rows, left=given["max_cost_usd"],
    )  # fmt: skip
    return Plans(engine.root).save(plan)


def money_text(plan: BoardPlan) -> str:
    e = plan.estimate
    if e.usual_usd is None:
        limit = ""
        if e.limit_calls and e.limit_tokens:
            limit = f" Stops at {e.limit_calls} calls or {e.limit_tokens:,} tokens."
        return (
            f"The price of {e.model} is not known. Usually {e.calls[0]} to {e.calls[1]} calls and "
            f"{e.tokens[0]:,} to {e.tokens[1]:,} tokens.{limit}"
        )
    return (
        f"Usually about ${e.usual_usd:.2f}, the dearest of {e.builds} similar builds took "
        f"${e.high_usd:.2f}. Stops at ${e.limit_usd:.2f}; a call that is running then can add "
        f"about ${e.over_usd:.2f}."
    )


def time_text(plan: BoardPlan) -> str:
    low, high = plan.estimate.seconds
    if high < 90:
        return f"{low} to {high} seconds"
    return f"{max(1, round(low / 60))} to {max(2, round(high / 60))} minutes"


def _figure(f: Figure, unit: str) -> str:
    value = "unknown" if f.value is None else f"{f.value:g} {unit}"
    return f"{value} ({f.cite if f.basis == 'datasheet' else MARK[f.basis]})"


def _supplies(plan: BoardPlan) -> list[str]:
    return [
        f"{s.name}{f' at {', '.join(s.at)}' if s.at else ''}: {_figure(s.volts, 'V')}, "
        f"{_figure(s.amps, 'A')}" for s in plan.supplies
    ]  # fmt: skip


SMALL = re.compile(r"(?:R|C|L|D|FB|TP|H|MH)\d+")


def short_text(plan: BoardPlan) -> str:
    """The plan for a terminal chat, with what the user can type next."""
    from ...cli import plain
    from .edits import blocked, size_text

    if plan.impossible:
        return f"{plain(plan.title)}\nCannot be built as described: {plain(plan.impossible)}"
    b, parts = plan.board, [p for p in plan.parts if p.value]
    main = [p for p in parts if p.missing or not SMALL.fullmatch(p.ref)]
    names = [f"{p.ref} {p.value}" for p in main]
    if small := len(parts) - len(main):
        names.append(f"{small} small part{'s' * (small > 1)}")
    groups = {
        "Watch out": [w.text for w in plan.warnings],
        "Questions and the answers taken": [
            f"{q.text} {q.settled}" for q in plan.questions
        ],
        "Supplies": _supplies(plan),
        "Board": [
            f"{size_text(plan)}, {b.layers} copper layer{'s' * (b.layers > 1)}",
            f"Parts: {', '.join(names)}",
        ],
        "Assumed": [a for a in plan.assumptions if a],
        "Cost": [money_text(plan)],
    }  # fmt: skip
    lines = [plain(plan.title)]
    for name, items in groups.items():
        if items:
            lines += ["", name, *(f"  - {plain(i)}" for i in items)]
    if why := blocked(plan):
        return "\n".join([*lines, "", f"Cannot be built yet: {plain(why)}"])
    return "\n".join([*lines, "", "/build starts it, /no puts it aside. To change it, say what."])


def as_text(plan: BoardPlan) -> str:
    from .edits import size_text

    lines = [plan.title, plan.purpose]
    if plan.impossible:
        return "\n".join([*lines, "", f"Cannot be built as described: {plan.impossible}"])
    b = plan.board
    groups = {
        "Watch out": [w.text for w in plan.warnings],
        "Questions": [
            f"{q.text} Proposed: {q.proposal.rstrip('.')}. Changes: {q.changes}" for q in plan.questions
        ],
        "Supplies": _supplies(plan),
        "Parts": [
            f"{p.ref} {p.value} ({MARK[p.basis]}): {p.role}"
            + (f". Takes {p.range_text} ({p.range.cite})" if p.range else "")
            for p in plan.parts
        ],
        "Connectors": [
            f"{c.ref}: {c.carries}, {'any edge' if c.edge == 'any' else f'{c.edge} edge'}"
            for c in plan.connectors
        ],
        "Board": [
            (
                f"{size_text(plan)} ({MARK[b.size_basis]}), {b.layers} copper "
                f"layer{'s' * (b.layers > 1)} ({MARK[b.layers_basis]}), made on {plan.machine}"
            )
        ],
        "Assumed": [a for a in plan.assumptions if a],
        "Not covered": plan.not_covered,
        "Cost": [
            money_text(plan),
            f"Takes {time_text(plan)} with {plan.layouts} layout{'s' * (plan.layouts > 1)}.",
            f"This plan cost {plan.usage.price()}.",
        ],
    }  # fmt: skip
    for name, items in groups.items():
        if items:
            lines += ["", name, *(f"- {i}" for i in items)]
    return "\n".join(lines)


def open_plan(path: Path, given: BuildConfig) -> tuple[str, BuildConfig, dict]:
    """The text, the settings and the approved plan that `freppy build --plan` needs."""
    from .edits import approved, build_config, build_text
    from .store import read_file

    plan = read_file(path)
    named = given.model_fields_set
    config = build_config(plan, given)
    if "model" not in named and "worker" not in named:
        config = config.model_copy(update={"model": plan.model, "worker": plan.worker})
    if "max_cost_usd" in named:
        config = config.model_copy(update={"max_cost_usd": given.max_cost_usd})
    return build_text(plan), config, approved(plan)
