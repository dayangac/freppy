from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated, Literal

import typer


def commands(app: typer.Typer) -> None:
    @app.command()
    def ci(
        paths: Annotated[list[Path], typer.Argument(help="Designs, or folders with designs.")],
        base: Annotated[
            str | None, typer.Option(help="Git revision to compare with; only newer findings count.")
        ] = None,
        baseline: Annotated[
            Path | None, typer.Option(help="File with accepted findings. Default: freppy-baseline.json.")
        ] = None,
        own_baseline: Annotated[
            bool, typer.Option("--own-baseline", help="With --base: use the baseline of this branch.")
        ] = False,
        accept: Annotated[
            list[str] | None, typer.Option(help="Accept a new finding by its id, or all of them with 'all'.")
        ] = None,
        reason: Annotated[str, typer.Option(help="Why the findings are accepted.")] = "",
        fail_on: Annotated[
            Literal["error", "warning", "info"], typer.Option(help="The mildest finding that fails.")
        ] = "error",
        json_to: Annotated[Path | None, typer.Option("--json", help="Write JSON; - prints it.")] = None,
        junit_to: Annotated[Path | None, typer.Option("--junit", help="Write JUnit XML.")] = None,
        sarif_to: Annotated[Path | None, typer.Option("--sarif", help="Write SARIF 2.1.0.")] = None,
        markdown_to: Annotated[
            Path | None, typer.Option("--markdown", help="Write a summary for a pull request.")
        ] = None,
    ) -> None:  # fmt: skip
        """Run the free checks for a build server. Exit code 0: passed, 1: new findings, 2: not checked."""
        from ...cli import fail, make_engine
        from ...models import Severity
        from . import baseline as accepted
        from . import output
        from .run import check, root_of

        targets = [(json_to, output.as_json), (junit_to, output.junit),
                   (sarif_to, output.sarif), (markdown_to, output.markdown)]  # fmt: skip
        try:
            if accept and not reason.strip():
                raise ValueError("--accept needs a --reason")
            if missing := [p for p in paths if not p.exists()]:
                raise ValueError(f"{missing[0]} does not exist")
            for target, make in targets:
                if target and str(target) != "-" and not output.may_replace(target, make):
                    what = "is a link and" if target.is_symlink() else "is"
                    raise ValueError(
                        f"{target} {what} not a report of freppy, so it is not replaced"
                    )
            root = root_of(paths)
            file = baseline or root / accepted.NAME
            if baseline and not accept and not base and not file.is_file():
                raise ValueError(f"{baseline} does not exist")
            own = accepted.read(file)
            used = accepted.read_at(file, base) if base and not own_baseline and not accept else own
            report = asyncio.run(
                check(make_engine(root), paths, base=base, baseline=used, fail_on=Severity(fail_on))
            )
            if used.accepted != own.accepted:
                report.notes.append(
                    f"{file.name} differs from {base}; the version at {base} was used"
                )
            if accept:
                added = accepted.accept(own, report.designs, accept, reason)
                accepted.write(file, own)
                ids = {(a.design, a.id) for a in added}
                for d in report.designs:
                    for item in d.items:
                        if (d.design, item.finding.id) in ids:
                            item.state, item.reason = "accepted", reason
                report.notes.append(f"{len(added)} accepted in {file.name}")
            printed = False
            for target, make in targets:
                if target is None:
                    continue
                if str(target) == "-":
                    typer.echo(make(report), nl=False)
                    printed = True
                else:
                    target.write_text(make(report), encoding="utf-8")
        except (ValueError, OSError, LookupError, RuntimeError) as exc:
            raise fail(output.console(str(exc))) from None
        if not printed:
            for line in output.text(report):
                typer.echo(line)
        raise typer.Exit(report.exit_code)
