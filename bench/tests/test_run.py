import json
import subprocess
from pathlib import Path

import pytest

from bench import arms, report, run
from bench.cases import (
    CORPUS,
    Case,
    Judgement,
    Source,
    Truth,
    digest,
    exposures,
    load_cases,
    seal,
    select,
)
from bench.stats import paired, ratio_gap
from freppy.models import Finding, Location

SOURCE = Source(repo="r", licence="MIT", commit="c", schematic="s")


def case(cid, kind="real", split="dev", cluster="p", truths=()):
    return Case(id=cid, kind=kind, split=split, cluster=cluster, source=SOURCE, truths=list(truths))


@pytest.fixture
def bench(monkeypatch, tmp_path):
    truth = Truth(id="t", kinds=["wrong_value"], refs=["R1"], pins=["R1.1"], description="secret")
    cases = [case("a", truths=[truth]), case("h", split="heldout", cluster="q", truths=[truth])]
    cases.append(case("c", kind="clean"))
    cases[0].selection = "fault-words"
    cases[2].reviewed = "yes"
    for module in (run, report):
        monkeypatch.setattr(module, "load_cases", lambda: cases)
    monkeypatch.setattr(run, "build", lambda c: tmp_path / f"{c.id}-0")
    return tmp_path / "results"


def stub(monkeypatch, name, fn):
    monkeypatch.setitem(arms.ARMS, name, fn)


def found(cost=0.5):
    f = Finding(
        id="1",
        rule="review.value",
        severity="error",
        title="x",
        detail="",
        locations=[Location(ref="R1", pin="1")],
        origin="external",
    )
    return arms.Outcome(findings=[f], cost_usd=cost, seconds=2)


def go(results, *extra, arm="plain", cost="10"):
    argv = ["--arm", arm, "--cases", "all", "--repeats", "2", "--case-cost", "1"]
    return run.main([*argv, "--max-cost", cost, "--results", str(results), *extra])


def test_resumes_without_repeating_work(bench, monkeypatch):
    calls = []
    stub(monkeypatch, "plain", lambda *a: calls.append(a) or found())
    assert go(bench) == 0
    assert go(bench) == 0
    assert len(calls) == 6


def test_refuses_to_pass_the_budget(bench, monkeypatch):
    calls = []
    stub(monkeypatch, "plain", lambda *a: calls.append(a) or found(1.0))
    assert go(bench, cost="2.5") == 2
    assert len(calls) == 2


def test_unknown_cost_counts_as_the_full_cap(tmp_path):
    ledger = run.Ledger(tmp_path / "spend.jsonl", 5)
    ledger.reserve(1.1)
    ledger.settle(1.1, None, "x")
    assert run.Ledger(tmp_path / "spend.jsonl", 5).spent == pytest.approx(1.1)


def test_failed_runs_are_retried_and_not_scored(bench, monkeypatch):
    stub(monkeypatch, "plain", lambda *a: arms.Outcome(usable=False, cost_usd=0.1, error="outage"))
    go(bench)
    calls = []
    stub(monkeypatch, "plain", lambda *a: calls.append(a) or found())
    go(bench)
    assert len(calls) == 6
    assert run.Ledger(bench / "runs" / "spend.jsonl", 99).spent == pytest.approx(3.6)


def test_a_crash_in_an_arm_is_recorded(bench, monkeypatch):
    def boom(*a):
        raise RuntimeError("boom")

    stub(monkeypatch, "plain", boom)
    assert go(bench, cost="100") == 0
    failed = list((bench / "runs").rglob("*.failed.json"))
    assert len(failed) == 6
    assert "boom" in json.loads(failed[0].read_text())["error"]


def test_report_fills_the_summary_and_hides_heldout(bench, monkeypatch):
    stub(monkeypatch, "plain", lambda *a: found())
    stub(monkeypatch, "freppy", lambda *a: arms.Outcome(cost_usd=1.0, seconds=4))
    stub(monkeypatch, "native", lambda *a: arms.Outcome())
    go(bench, arm="native,plain,freppy", cost="50")
    report.main(["--results", str(bench)])
    summary = json.loads((bench / "summary.json").read_text())
    by_name = {a["name"]: a for a in summary["arms"]}
    assert by_name["plain"]["recall"]["real"] == {"caught": 2, "total": 2, "sd": 0, "reruns": 2}
    assert by_name["plain"]["recall"]["real_unbiased"]["total"] == 1
    assert by_name["freppy"]["missed_by_native"]["real"]["caught"] == 0
    assert by_name["plain"]["unconfirmed_per_design"] == 1
    assert by_name["plain"]["false_positives_per_design"] is None
    assert by_name["freppy"]["false_positives_per_design"] == 0
    assert summary["freppy_minus_plain"]["real_missed_by_native"]["difference"] == -1
    titles = {f["design"]: f["title"] for f in summary["faults"]}
    assert titles == {"a p": "secret", "h": "Held-out fault"}


def test_partly_run_arm_reports_no_recall(bench, monkeypatch):
    stub(monkeypatch, "plain", lambda *a: found())
    run.main(["--arm", "plain", "--cases", "a", "--max-cost", "9", "--results", str(bench)])
    runs = report.Runs(bench)
    summary, _ = report.summarise([case("a"), case("z")], runs, {})
    assert summary["arms"][0]["recall"]["real"] is None


def test_no_false_positive_figure_before_clean_designs_are_reviewed(bench, monkeypatch):
    stub(monkeypatch, "freppy", lambda *a: arms.Outcome(cost_usd=1.0))
    go(bench, arm="freppy", cost="50")
    cases = [case("c", kind="clean")]
    summary, _ = report.summarise(cases, report.Runs(bench), {})
    assert summary["clean_unreviewed"] == 1
    assert summary["arms"][0]["false_positives_per_design"] is None


def test_incomplete_runs_do_not_count_on_clean_designs(bench, monkeypatch):
    stub(monkeypatch, "freppy", lambda *a: arms.Outcome(cost_usd=1.0, error="budget exceeded"))
    go(bench, arm="freppy", cost="50")
    report.main(["--results", str(bench)])
    rows = {a["name"]: a for a in json.loads((bench / "summary.json").read_text())["arms"]}
    assert rows["freppy"]["clean_runs"] == 0
    assert rows["freppy"]["false_positives_per_design"] is None
    assert rows["freppy"]["by_class"]["real"] == {"support circuit": {"caught": 0, "total": 2}}
    assert rows["plain"] == {"name": "plain", "error": "not run"}


def test_config_id_changes_with_the_cap():
    a, b = (run.config_id(run.config("plain", c)) for c in (1, 2))
    assert a != b


def sealed(folder, hidden):
    (folder / "heldout.json").write_text(json.dumps({"cases": hidden}))
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps({"cases": [], "heldout": {"sha256": digest(hidden)}}))
    return manifest


def test_heldout_digest_is_enforced(tmp_path):
    hidden = [case("h", split="heldout").model_dump(mode="json")]
    manifest = sealed(tmp_path, hidden)
    assert [c.id for c in load_cases(manifest)] == ["h"]
    hidden[0]["note"] = "edited"
    (tmp_path / "heldout.json").write_text(json.dumps({"cases": hidden}))
    with pytest.raises(ValueError, match="held-out"):
        load_cases(manifest)


def test_a_new_model_field_does_not_change_the_digest(tmp_path, monkeypatch):
    manifest = sealed(tmp_path, [case("h", split="heldout").model_dump(mode="json")])

    class Wider(Case):
        added_later: str = "default"

    monkeypatch.setattr("bench.cases.Case", Wider)
    assert load_cases(manifest)[0].added_later == "default"


def test_sealing_records_each_change_once(tmp_path):
    hidden = [case("h", split="heldout").model_dump(mode="json")]
    manifest = sealed(tmp_path, hidden)
    assert not seal("nothing changed", manifest)
    hidden.append(case("c", kind="clean", split="heldout").model_dump(mode="json"))
    (tmp_path / "heldout.json").write_text(json.dumps({"cases": hidden}))
    assert seal("one more", manifest)
    held = json.loads(manifest.read_text())["heldout"]
    assert held["counts"] == {"real": 1, "clean": 1}
    assert [c["reason"] for c in held["changes"]] == ["one more"]
    assert len(load_cases(manifest)) == 2


def test_select():
    cases = [case("a"), case("b", split="heldout"), case("c", kind="clean")]
    assert [c.id for c in select(cases, "real:dev,c")] == ["a", "c"]
    with pytest.raises(ValueError, match="nope"):
        select(cases, "nope")


def test_no_project_spans_both_splits():
    split = {}
    for c in load_cases():
        assert split.setdefault(c.cluster, c.split) == c.split


def test_paired_interval_uses_clusters():
    a, b = {"1": 1.0, "2": 1.0, "3": 0.0}, {"1": 0.0, "2": 0.0, "3": 0.0}
    out = paired(a, b, {"1": "p", "2": "p", "3": "q"})
    assert out["difference"] == pytest.approx(2 / 3)
    assert (out["low"], out["high"]) == (0, 1)
    assert (out["better"], out["worse"], out["clusters"]) == (2, 0, 2)
    assert paired({}, b, {}) is None


def test_agent_reply_becomes_findings():
    item = {
        "topic": "value",
        "severity": "error",
        "title": "x",
        "claim": "c",
        "evidence": "e",
        "confidence": 3,
        "locations": [{"ref": "R1", "pin": "", "net": None}],
    }
    f = arms.to_findings([item])[0]
    assert (f.rule, f.confidence, f.locations[0].pin) == ("review.value", 1, None)


def test_heldout_results_stay_out_of_the_repository(bench, monkeypatch, tmp_path):
    stub(monkeypatch, "plain", lambda *a: found())
    monkeypatch.setattr(run, "PRIVATE", tmp_path / "private")
    monkeypatch.setattr(run, "RESULTS", tmp_path / "open")
    argv = ["--arm", "plain", "--max-cost", "9", "--repeats", "1", "--case-cost", "1"]
    with pytest.raises(SystemExit):
        run.main([*argv, "--cases", "all", "--results", str(run.ROOT / "results" / "x")])
    assert run.main([*argv, "--cases", "h"]) == 0
    assert (tmp_path / "private" / "results" / "runs").exists()
    assert not (tmp_path / "open").exists()
    assert run.main([*argv, "--cases", "a"]) == 0
    assert (tmp_path / "open" / "runs").exists()


def test_heldout_is_also_reported_without_boards_seen_before(bench, monkeypatch):
    record = {"when": "then", "who": "x", "board_used": True, "cases": ["h"]}
    record |= {"what": "Board h was routed.", "effect": "Reported with and without."}
    monkeypatch.setattr("bench.cases.exposures", lambda: [record])
    monkeypatch.setattr(report, "exposures", lambda: [record])
    stub(monkeypatch, "plain", lambda *a: found())
    go(bench)
    report.main(["--results", str(bench)])
    summary = json.loads((bench / "summary.json").read_text())
    assert set(summary["splits"]) == {"dev", "dev_untuned", "heldout"}
    assert "Board h was routed." in (bench / "summary.md").read_text()
    monkeypatch.setattr("bench.cases.exposures", list)
    report.main(["--results", str(bench)])
    assert "heldout_unseen" in json.loads((bench / "summary.json").read_text())["splits"]


def test_a_published_summary_names_no_heldout_fault(bench, monkeypatch, tmp_path):
    monkeypatch.setattr(report, "RESULTS", tmp_path / "open")
    stub(monkeypatch, "plain", lambda *a: found())
    go(bench)
    with pytest.raises(SystemExit):
        report.main(["--results", str(bench), "--publish", "--reveal"])
    assert not (tmp_path / "open").exists()
    report.main(["--results", str(bench), "--publish"])
    assert {p.name for p in (tmp_path / "open").iterdir()} == {"summary.json", "summary.md"}
    faults = json.loads((tmp_path / "open" / "summary.json").read_text())["faults"]
    assert [f["title"] for f in faults if f["split"] == "heldout"] != ["secret"]


@pytest.mark.skipif(not (CORPUS / "heldout.json").exists(), reason="needs the secret cases")
def test_every_exposed_case_exists():
    split = {c.id: c.split for c in load_cases()}
    for record in exposures():
        assert set(record["cases"]) <= split.keys()


def test_dev_and_heldout_are_reported_apart(bench, monkeypatch):
    stub(monkeypatch, "plain", lambda *a: found())
    go(bench)
    report.main(["--results", str(bench)])
    summary = json.loads((bench / "summary.json").read_text())
    assert summary["splits"]["heldout"]["cases"] == {"real": {"dev": 0, "heldout": 1, "faults": 1}}
    assert summary["splits"]["dev"]["arms"][0]["recall"]["real"]["total"] == 1
    text = (bench / "summary.md").read_text()
    assert text.index("## Held-out cases") < text.index("## Dev cases")


def test_report_counts_value_refutations_and_empty_budgets(bench, monkeypatch):
    def broke(*a):
        out = found(0.5)
        return out.model_copy(
            update={"findings": [], "refuted": out.findings, "ended_on_budget": True}
        )

    stub(monkeypatch, "freppy", broke)
    stub(monkeypatch, "plain", lambda *a: found(0.5))
    go(bench, arm="plain")
    go(bench, arm="freppy", cost="20")
    report.main(["--results", str(bench)])
    arm = {a["name"]: a for a in json.loads((bench / "summary.json").read_text())["arms"]}
    assert arm["freppy"]["ended_on_budget"] == 6
    assert arm["freppy"]["refuted_true"] == 4
    assert arm["freppy"]["faults_per_usd"] == 0
    assert arm["plain"]["faults_per_usd"] == pytest.approx(4 / 3, abs=0.01)
    assert arm["plain"]["refuted_true"] is None


def test_report_splits_hits_and_false_alarms_by_proof(bench, monkeypatch):
    stub(monkeypatch, "plain", lambda *a: found())
    go(bench)
    report.main(["--results", str(bench)])
    summary = json.loads((bench / "summary.json").read_text())
    arm = next(a for a in summary["arms"] if a["name"] == "plain")
    assert arm["by_proof"]["model"] == {
        "caught": 4,
        "real": 0,
        "false": 0,
        "unconfirmed": 2,
        "unclear": 0,
    }
    assert "By proof" in (bench / "summary.md").read_text()


def test_the_low_cost_arm_has_its_own_cap(bench, monkeypatch):
    caps = []
    stub(monkeypatch, arms.LOW, lambda folder, cap, repeat: caps.append(cap) or found(0.1))
    go(bench, "--low-cost", "0.2", arm=arms.LOW)
    assert set(caps) == {0.2}


def test_every_freppy_run_starts_with_an_empty_fact_cache(tmp_path, monkeypatch):
    seen = []

    def fake(command, env, **kwargs):
        cache = Path(env["FREPPY_CACHE"])
        assert not list(cache.iterdir())
        (cache / "fact").write_text("x")
        seen.append(cache)
        return subprocess.CompletedProcess(command, 0, "noise\n" + found().model_dump_json(), "")

    monkeypatch.setattr(arms.subprocess, "run", fake)
    for repeat in range(2):
        assert arms.freppy(tmp_path, 1.0, repeat).findings
    assert len(set(seen)) == 2 and not any(p.exists() for p in seen)


def test_precision_gap_is_resampled_over_boards():
    a = {"p": (1, 2), "q": (0, 40)}
    b = {"p": (1, 2), "q": (4, 4)}
    out = ratio_gap(a, b)
    assert out["difference"] == pytest.approx(1 / 42 - 5 / 6)
    assert (out["low"], out["high"]) == (-1, 0)
    assert out["clusters"] == 2


def test_a_draw_in_which_an_arm_reports_nothing_is_left_out():
    out = ratio_gap({"p": (1, 1), "q": (0, 0)}, {"p": (0, 1), "q": (0, 0)})
    assert (out["low"], out["high"]) == (1, 1)
    assert ratio_gap({"p": (0, 0)}, {"p": (1, 1)}) is None


def test_report_gives_precision_by_severity_and_the_gap(bench, monkeypatch):
    def noisy(*a):
        out = found()
        extra = out.findings[0].model_copy(update={"id": "2", "rule": "review.layout"})
        extra.locations = [Location(ref="C9", pin="1")]
        return out.model_copy(update={"findings": [*out.findings, extra]})

    claim = Judgement(
        id="far", cases=["a", "h", "c"], kinds=["layout"], refs=["C9"], pins=["C9.1"],
        claim="", verdict="harmless", reason="",
    )  # fmt: skip
    monkeypatch.setattr(report, "judgements", lambda: [claim])
    stub(monkeypatch, "plain", lambda *a: found())
    stub(monkeypatch, "freppy", noisy)
    go(bench)
    go(bench, arm="freppy", cost="20")
    report.main(["--results", str(bench)])
    summary = json.loads((bench / "summary.json").read_text())
    arm = {a["name"]: a for a in summary["arms"]}
    row = arm["freppy"]["precision"]["error"]
    assert (row["fault"], row["harmless"], row["unjudged"]) == (4, 6, 2)
    assert row["precision"] == 0.4
    assert (row["low"], row["high"]) == (pytest.approx(4 / 12, abs=1e-4), 0.5)
    gap = summary["precision_gap"]["freppy"]["error"]
    assert gap["difference"] == -0.6
    text = (bench / "summary.md").read_text()
    assert "Precision by severity" in text
    assert "zero" in text
