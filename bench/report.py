"""`uv run python -m bench.report` scores saved runs and writes summary.json and summary.md."""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from statistics import mean
from typing import Any

from freppy.models import Finding

from .arms import MODEL
from .cases import Case, exposures, judgements, load_cases, seen_boards, select
from .run import RESULTS
from .score import PROOF_COUNTS, VERDICTS, Scored, fault_class, key, kinds, relation, score
from .stats import paired, ratio_gap, spread

ORDER = ["native", "plain", "freppy", "freppy-low", "fake"]


class Runs:
    def __init__(self, results: Path) -> None:
        self.data: dict[tuple[str, str, int], dict[str, Any]] = {}
        current = json.loads((results / "runs" / "current.json").read_text())
        for config in current.values():
            for path in sorted((results / "runs" / config).glob("*.json")):
                if not path.name.endswith(".failed.json"):
                    run = json.loads(path.read_text())
                    self.data[run["arm"], run["case"], run["repeat"]] = run
        self.failed = sum(
            len(list((results / "runs" / c).glob("*.failed.json"))) for c in current.values()
        )

    def of(self, arm: str, case: str) -> list[dict[str, Any]]:
        return [r for (a, c, _), r in sorted(self.data.items()) if (a, c) == (arm, case)]


def _mean(values: list[float]) -> float | None:
    return mean(values) if values else None


def _round(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, dict):
        return {k: _round(v) for k, v in value.items()}
    return [_round(v) for v in value] if isinstance(value, list) else value


def _recall(
    cases: list[Case], scored: dict[tuple[str, int], Scored], keep: set[str], upper: bool = False
) -> list[float]:
    """Faults caught in each rerun, over the runs that cover every case."""
    repeats = sorted({r for _, r in scored})
    whole = [r for r in repeats if all((c.id, r) in scored for c in cases)]
    out = []
    for r in whole:
        found = 0
        for c in cases:
            s = scored[c.id, r]
            got = s.hits | s.maybe if upper else s.hits
            found += sum(f"{c.id}/{t.id}" in keep for t in c.truths if t.id in got)
        out.append(float(found))
    return out


SPLIT_KEYS = (
    "cases",
    "clean_unreviewed",
    "arms",
    "freppy_minus_plain",
    "precision_gap",
    "awaiting_review",
)


def summarise(
    cases: list[Case], runs: Runs, decisions: dict[str, str], reveal: bool = False
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    present = [a for a in ORDER if any(a == k[0] for k in runs.data)]
    scored: dict[str, dict[tuple[str, int], Scored]] = {a: {} for a in present}
    review: dict[str, dict[str, Any]] = {}
    claims = judgements()
    for arm in present:
        for case in cases:
            for run in runs.of(arm, case.id):
                found = [Finding.model_validate(f) for f in run["findings"]]
                # ERC output is scored in its own arm and shown to every arm alike.
                own = [f for f in found if arm == "native" or f.origin != "native"]
                result = score(case, own, run["groups"], decisions, _refuted(run), claims)
                scored[arm][case.id, run["repeat"]] = result
                if arm == "native":
                    continue
                for reason, items in (
                    ("unclear", result.unclear),
                    ("unconfirmed", [f for g in result.unconfirmed for f in g]),
                ):
                    for f in items:
                        review[key(case.id, f)] = _review_row(case, f, reason) | {
                            "claims": {
                                j.id: f"{j.verdict}: {j.claim}"
                                for j in claims
                                if case.id in j.cases and relation(f, j) != "unmatched"
                            }
                        }

    truths = {f"{c.id}/{t.id}": (c, t) for c in cases for t in c.truths}
    native_hits = {f"{c}/{t}" for (c, _), s in scored.get("native", {}).items() for t in s.hits}
    missed = set(truths) - native_hits
    caught: dict[str, dict[str, float]] = defaultdict(dict)
    for arm in present:
        for name, (case, truth) in truths.items():
            got = [truth.id in s.hits for (c, _), s in scored[arm].items() if c == case.id]
            if got:
                caught[arm][name] = mean(map(float, got))

    rows = []
    for arm in present:
        row: dict[str, Any] = {
            "name": arm,
            "recall": {},
            "recall_upper": {},
            "missed_by_native": {},
        }
        noise = []
        for kind in ("injected", "real", "real_unbiased", "challenge"):
            group = [c for c in cases if c.kind == kind]
            if kind == "real_unbiased":
                group = [c for c in cases if c.kind == "real" and c.selection != "fault-words"]
            for field, keep, upper in (
                ("recall", set(truths), False),
                ("recall_upper", set(truths), True),
                ("missed_by_native", missed, False),
            ):
                total = sum(f"{c.id}/{t.id}" in keep for c in group for t in c.truths)
                counts = _recall(group, scored[arm], keep, upper) if total else []
                row[field][kind] = (
                    {
                        "caught": mean(counts),
                        "total": total,
                        "sd": spread([n / total for n in counts]),
                        "reruns": len(counts),
                    }
                    if counts
                    else None
                )
                if field == "recall" and kind in ("injected", "real") and len(counts) > 1:
                    noise.append(spread([n / total for n in counts]) or 0.0)
        clean = {c.id for c in cases if c.kind == "clean"}
        # An incomplete run says little about a clean design, so silence there earns nothing.
        whole = {(c, r) for (a, c, r), x in runs.data.items() if a == arm and not x["error"]}
        on_clean = [s for k, s in scored[arm].items() if k[0] in clean and k in whole]
        on_faulty = [s for (c, _), s in scored[arm].items() if c not in clean]
        reviewed = {c.id for c in cases if c.kind == "clean" and c.reviewed}
        on_reviewed = [s for k, s in scored[arm].items() if k[0] in reviewed and k in whole]
        mine = [r for (a, c, _), r in runs.data.items() if a == arm and c in {x.id for x in cases}]
        by_class: dict[str, dict[str, Any]] = {}
        for name, rate in sorted(caught[arm].items()):
            case, truth = truths[name]
            slot = by_class.setdefault(case.kind, {}).setdefault(
                fault_class(truth), {"caught": 0.0, "total": 0}
            )
            slot["caught"] += rate
            slot["total"] += 1
        spent = sum(r["cost_usd"] or 0 for r in mine)
        hits = sum(len(s.hits) for s in scored[arm].values())
        kept = any(r.get("refuted") is not None for r in mine)
        row |= {
            "faults_per_usd": hits / spent if spent else None,
            "refuted_true": sum(len(s.refuted) for s in scored[arm].values()) if kept else None,
            "ended_on_budget": sum(bool(r.get("ended_on_budget")) for r in mine),
            "by_class": by_class,
            "by_proof": _proofs(scored[arm].values()),
            "precision": _precision(scored[arm].values()),
            "clean_runs": len(on_clean),
            "unconfirmed_per_design": _mean([float(len(s.unconfirmed)) for s in on_clean]),
            "confirmed_false_per_design": _mean([float(s.false) for s in on_clean]),
            "false_positives_per_design": None
            if any(s.unconfirmed or s.unclear for s in on_reviewed)
            else _mean([float(s.false) for s in on_reviewed]),
            "unconfirmed_per_faulty_design": _mean([float(len(s.unconfirmed)) for s in on_faulty]),
            "cost_usd_per_design": _mean(
                [r["cost_usd"] for r in mine if r["cost_usd"] is not None]
            ),
            "seconds_per_design": _mean([r["seconds"] for r in mine]),
            "rerun_noise": 0.0 if arm == "native" else (max(noise) if noise else None),
            "runs": len(mine),
            "runs_with_errors": sum(bool(r["error"]) for r in mine),
            "error": None,
        }
        rows.append(row)
    rows += [{"name": a, "error": "not run"} for a in ORDER[:3] if a not in present]

    cluster = {name: case.cluster for name, (case, _) in truths.items()}
    comparison = {}
    for first in ("freppy", "freppy-low"):
        if not {"plain", first} <= set(present):
            continue
        prefix = "" if first == "freppy" else "low_cost_"
        for kind in ("injected", "real"):
            for label, keep in (("all", set(truths)), ("missed_by_native", missed)):
                chosen = {n for n in keep if truths[n][0].kind == kind}
                pick = [
                    {n: v for n, v in caught[a].items() if n in chosen} for a in (first, "plain")
                ]
                comparison[f"{prefix}{kind}_{label}"] = paired(*pick, cluster)

    board = {c.id: c.cluster for c in cases}
    gaps = {
        first: {s: _gap(scored[first], scored["plain"], board, s) for s in SEVERITIES}
        for first in ("freppy", "freppy-low")
        if {"plain", first} <= set(present)
    }

    faults = []
    for name, (case, truth) in truths.items():
        hidden = case.split == "heldout" and not reveal
        faults.append(
            {
                "id": name if not hidden else f"{case.id}/{case.truths.index(truth) + 1}",
                "design": case.id if hidden else f"{case.id} {case.cluster}",
                "kind": case.kind,
                "class": fault_class(truth),
                "split": case.split,
                "title": "Held-out fault" if hidden else truth.description,
                "caught": {a: caught[a].get(name) for a in present},
            }
        )
    counts: dict[str, dict[str, int]] = {}
    for c in cases:
        slot = counts.setdefault(c.kind, {"dev": 0, "heldout": 0, "faults": 0})
        slot[c.split] += 1
        slot["faults"] += len(c.truths)
    summary = {
        "schema": 1,
        "generated": time.time(),
        "model": MODEL if {"plain", "freppy"} & set(present) else None,
        "reruns": max((r for a, _, r in runs.data if a != "native"), default=1),
        "cases": counts,
        "clean_unreviewed": sum(c.kind == "clean" and not c.reviewed for c in cases),
        "arms": rows,
        "freppy_minus_plain": comparison,
        "precision_gap": gaps,
        "faults": faults,
        "awaiting_review": len(review),
        "failed_runs": runs.failed,
    }
    return _round(summary), sorted(review.values(), key=lambda r: (r["case"], r["key"]))


def _proofs(runs: Iterable[Scored]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for run in runs:
        for proof, counts in run.by_proof.items():
            row = out.setdefault(proof, dict.fromkeys(PROOF_COUNTS, 0))
            for name, n in counts.items():
                row[name] += n
    return dict(sorted(out.items()))


SEVERITIES = ("error", "warning", "all")


def _precision(runs: Iterable[Scored]) -> dict[str, dict[str, Any]]:
    """Faults among the judged findings. `low` and `high` count open and unjudged ones as wrong or
    right."""
    counts = {s: dict.fromkeys(VERDICTS, 0) for s in SEVERITIES}
    for run in runs:
        for severity, verdict in run.verdicts:
            counts[severity][verdict] += 1
            counts["all"][verdict] += 1
    out: dict[str, dict[str, Any]] = {}
    for severity, n in counts.items():
        judged, rest = n["fault"] + n["harmless"] + n["false"], n["open"] + n["unjudged"]
        out[severity] = n | {
            "precision": n["fault"] / judged if judged else None,
            "low": n["fault"] / (judged + rest) if judged + rest else None,
            "high": (n["fault"] + rest) / (judged + rest) if judged + rest else None,
        }
    return out


def _gap(
    first: dict[tuple[str, int], Scored],
    second: dict[tuple[str, int], Scored],
    board: dict[str, str],
    severity: str,
) -> dict[str, float | int] | None:
    """Over the cases that both arms ran."""
    shared = {c for c, _ in first} & {c for c, _ in second}
    sides: list[dict[str, tuple[int, int]]] = []
    for scored in (first, second):
        side = {board[c]: (0, 0) for c in shared}
        for (c, _), s in scored.items():
            for level, verdict in s.verdicts if c in shared else ():
                if severity in (level, "all") and verdict in ("fault", "harmless", "false"):
                    right, total = side[board[c]]
                    side[board[c]] = (right + (verdict == "fault"), total + 1)
        sides.append(side)
    return ratio_gap(*sides)


def _refuted(run: dict[str, Any]) -> list[Finding]:
    return [Finding.model_validate(f) for f in run.get("refuted") or []]


def _review_row(case: Case, finding: Finding, reason: str) -> dict[str, Any]:
    return {
        "key": key(case.id, finding),
        "case": case.id,
        "reason": reason,
        "rule": finding.rule,
        "kinds": sorted(kinds(finding)),
        "title": finding.title,
        "detail": finding.detail,
        "locations": [f"{x.ref or ''}.{x.pin or ''} {x.net or ''}" for x in finding.locations],
        "truths": {t.id: t.description for t in case.truths} if reason == "unclear" else {},
    }


def _show(value: float | None, form: str) -> str:
    return "not measured" if value is None else form.format(value)


def _zero(d: dict[str, Any]) -> str:
    return ". It includes zero: no difference shown" if d["low"] <= 0 <= d["high"] else ""


def _ratio(cell: dict[str, Any] | None) -> str:
    if not cell:
        return "not measured"
    text = f"{cell['caught']:.1f} of {cell['total']} ({cell['caught'] / cell['total']:.0%}"
    return text + (f", SD {cell['sd']:.0%})" if cell["sd"] is not None else ")")


def markdown(summary: dict[str, Any]) -> str:
    """Dev and held-out results are never shown as one table."""
    names = {
        "heldout": "Held-out cases",
        "heldout_unseen": "Held-out cases without the boards used while freppy was built",
        "dev": "Dev cases",
        "dev_untuned": "Dev cases without those freppy was tuned on",
    }
    out = ["# Benchmark results", ""]
    for split, title in names.items():
        if split in summary["splits"]:
            out += [f"## {title}", "", _table(summary | summary["splits"][split])]
    if summary.get("exposure"):
        out += ["## Held-out data seen while freppy was built", ""]
        out += [f"- {r['when']}: {r['what']} {r['effect']}" for r in summary["exposure"]]
        out.append("")
    return "\n".join(out)


def _table(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    for kind, n in summary["cases"].items():
        lines.append(
            f"- {kind}: {n['dev']} dev and {n['heldout']} held-out designs, {n['faults']} faults"
        )
    if checked := summary["clean_unreviewed"]:
        lines.append(f"- {checked} clean designs have no known faults but no datasheet review yet")
    lines.append("- the native result on this set is not a rate for real boards in general")
    lines += [f"- model: {summary['model']}, reruns: {summary['reruns']}", ""]
    table = [
        ("Real faults ERC/DRC miss", lambda a: _ratio(a["missed_by_native"]["real"])),
        ("Injected faults ERC/DRC miss", lambda a: _ratio(a["missed_by_native"]["injected"])),
        (
            "Real faults ERC/DRC miss, without cases found by fault words",
            lambda a: _ratio(a["missed_by_native"]["real_unbiased"]),
        ),
        ("All real faults", lambda a: _ratio(a["recall"]["real"])),
        ("All injected faults", lambda a: _ratio(a["recall"]["injected"])),
        ("Real faults if every unclear match counts", lambda a: _ratio(a["recall_upper"]["real"])),
        ("Challenge board, public answers", lambda a: _ratio(a["recall"]["challenge"])),
        ("Unconfirmed per clean design", lambda a: _show(a["unconfirmed_per_design"], "{:.1f}")),
        (
            "False positives per reviewed clean design",
            lambda a: _show(a["false_positives_per_design"], "{:.1f}"),
        ),
        (
            "Confirmed false per clean design",
            lambda a: _show(a["confirmed_false_per_design"], "{:.1f}"),
        ),
        ("Cost per run", lambda a: _show(a["cost_usd_per_design"], "${:.2f}")),
        ("Seconds per run", lambda a: _show(a["seconds_per_design"], "{:.0f}")),
        ("Faults found per dollar", lambda a: _show(a["faults_per_usd"], "{:.1f}")),
        ("True faults its verifier refuted", lambda a: _show(a["refuted_true"], "{}")),
        ("Runs that ended on budget", lambda a: str(a["ended_on_budget"])),
        ("Runs, with errors", lambda a: f"{a['runs']}, {a['runs_with_errors']}"),
    ]
    arms = [a for a in summary["arms"] if a["error"] is None]
    lines += ["| | " + " | ".join(a["name"] for a in arms) + " |", "|---" * (len(arms) + 1) + "|"]
    lines += [f"| {title} | " + " | ".join(cell(a) for a in arms) + " |" for title, cell in table]
    lines += ["", "### By proof, summed over runs", ""]
    lines += ["| Arm | Proof | " + " | ".join(PROOF_COUNTS) + " |"]
    lines += ["|---" * (len(PROOF_COUNTS) + 2) + "|"]
    for a in arms:
        for proof, n in a["by_proof"].items():
            cells = " | ".join(str(n[c]) for c in PROOF_COUNTS)
            lines.append(f"| {a['name']} | {proof} | {cells} |")
    lines += ["", "### Precision by severity, over all reported findings", ""]
    lines += ["| Arm | Severity | precision | if open and unjudged were wrong or right | "]
    lines[-1] += " | ".join(VERDICTS) + " |"
    lines += ["|---" * (len(VERDICTS) + 4) + "|"]
    for a in arms:
        for severity, n in a["precision"].items() if a["name"] != "native" else ():
            span = f"{n['low']:.0%} to {n['high']:.0%}" if n["low"] is not None else "no findings"
            cells = " | ".join(str(n[v]) for v in VERDICTS)
            rate = _show(n["precision"], "{:.0%}")
            lines.append(f"| {a['name']} | {severity} | {rate} | {span} | {cells} |")
    for first, by_severity in summary["precision_gap"].items():
        lines += ["", f"### Precision, {first} minus plain agent, resampled by board", ""]
        lines += [
            f"- {severity}: {d['difference']:+.0%} (95% interval {d['low']:+.0%} to "
            f"{d['high']:+.0%}, {d['clusters']} boards){_zero(d)}"
            for severity, d in by_severity.items()
            if d
        ]
    if summary["freppy_minus_plain"]:
        lines += ["", "### freppy minus plain agent, paired by fault", ""]
        for name, d in summary["freppy_minus_plain"].items():
            if d:
                lines.append(
                    f"- {name.replace('_', ' ')}: {d['difference']:+.0%} "
                    f"(95% interval {d['low']:+.0%} to {d['high']:+.0%}; better on {d['better']}, "
                    f"worse on {d['worse']} of {d['items']} faults in {d['clusters']} projects){_zero(d)}"
                )
    lines += [
        "",
        (
            f"{summary['awaiting_review']} findings wait for a person in `review.json`. Unconfirmed "
            "findings are not known to be false."
        ),
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="bench.report")
    parser.add_argument("--cases", default="all")
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--reveal", action="store_true", help="name held-out faults")
    parser.add_argument(
        "--publish", action="store_true", help="also write the summary to bench/results"
    )
    args = parser.parse_args(argv)
    if args.publish and args.reveal:
        parser.error("a summary that names held-out faults must stay in its own folder")
    runs = Runs(args.results)
    done = {c for _, c, _ in runs.data}
    cases = [c for c in select(load_cases(), args.cases) if c.id in done]
    path = args.results / "decisions.json"
    decisions = json.loads(path.read_text()) if path.exists() else {}
    summary, review = summarise(cases, runs, decisions, args.reveal)
    groups = {
        "dev": [c for c in cases if c.split == "dev"],
        "dev_untuned": [c for c in cases if c.split == "dev" and not c.tuned],
        "heldout": [c for c in cases if c.split == "heldout"],
        "heldout_unseen": [c for c in cases if c.split == "heldout" and c.id not in seen_boards()],
    }
    summary["splits"] = {
        name: {k: part[k] for k in SPLIT_KEYS}
        for name, group in groups.items()
        if group
        for part in [summarise(group, runs, decisions)[0]]
    }
    summary["exposure"] = exposures()
    for folder in {args.results, RESULTS} if args.publish else {args.results}:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
        (folder / "summary.md").write_text(markdown(summary))
    (args.results / "review.json").write_text(json.dumps(review, indent=1) + "\n")
    print(markdown(summary))


if __name__ == "__main__":
    main()
