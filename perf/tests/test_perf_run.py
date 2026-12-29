from perf.run import lost_tests, merge, problems, slower, spread, summarise


def stat(*cpu):
    return spread([{"cpu": c, "wall": c} for c in cpu])


def result(**benchmarks):
    return {"benchmarks": benchmarks}


def test_spread():
    assert stat(3, 1, 2)["cpu"] == {"median": 2, "min": 1, "max": 3}


def test_regression_needs_ratio_floor_and_no_overlap():
    old = stat(1.0, 1.1, 1.2)["cpu"]
    assert slower(stat(1.5, 1.6, 1.7)["cpu"], old)
    assert not slower(stat(1.25, 1.3, 1.35)["cpu"], old)
    assert not slower(stat(1.1, 1.6, 1.7)["cpu"], old)
    assert not slower(stat(0.02, 0.02)["cpu"], stat(0.01, 0.01)["cpu"])


def test_budget_uses_least_disturbed_run():
    budgets = {"a": {"cpu": 1.0}}
    assert not problems(result(a=stat(0.9, 5, 6)), None, budgets)
    assert problems(result(a=stat(1.1, 5, 6)), None, budgets)


def test_size_budget():
    new = result(gui_build=stat(1) | {"code_gzip_bytes": 200})
    assert problems(new, None, {"gui_build": {"code_gzip_bytes": 100}})


def test_failed_or_newly_skipped_benchmark_is_a_problem():
    base = result(a=stat(1))
    assert problems(result(a={"failed": "boom"}), base, {})
    assert problems(result(a={"skipped": "gone"}), base, {})
    assert not problems(result(a={"skipped": "not landed"}), None, {})


def test_lost_skipped_and_failing_tests_are_problems():
    old = {"a": "passed", "b": "passed", "c": "passed"}
    assert not lost_tests(old | {"d": "passed"}, old)
    found = lost_tests({"b": "skipped", "c": "failed"}, old)
    assert [line.split(",")[0] for line in found] == [
        "tests: 1 failing",
        "tests: 1 gone since the baseline",
        "tests: 1 newly skipped",
    ]


def test_summary_takes_medians_and_groups_by_folder():
    def run(cpu):
        tests = {
            "tests/frep/test_a.py::t[x/y]": {"cpu": cpu, "wall": 9, "state": "passed"},
            "tests/frep/test_a.py::u": {"cpu": 0.5, "wall": 9, "state": "skipped"},
        }
        return {"tests": tests, "kicad": {}}

    out = summarise([run(1), run(5), run(2)])
    assert out["folders"] == {"tests/frep": {"tests": 2, "cpu": 2.5}}
    assert out["slowest"][0] == ["tests/frep/test_a.py::t[x/y]", 2]
    assert out["states"]["tests/frep/test_a.py::u"] == "skipped"


def test_a_slower_machine_is_not_a_regression():
    old = stat(1.0, 1.1, 1.2) | {"pace": 0.02}
    loaded = stat(2.0, 2.2, 2.4) | {"pace": 0.04}
    assert not problems(result(a=loaded), result(a=old), {})
    same_pace = loaded | {"pace": 0.02}
    assert problems(result(a=same_pace), result(a=old), {})


def test_worker_results_are_merged():
    one = {"tests": {"a": {"cpu": 1}}, "kicad": {"pcb drc": {"calls": 1, "wall": 2.0}}}
    two = {"tests": {"b": {"cpu": 1}}, "kicad": {"pcb drc": {"calls": 2, "wall": 3.5}}}
    out = merge([one, two, {"tests": {}, "kicad": {}}])
    assert set(out["tests"]) == {"a", "b"}
    assert out["kicad"] == {"pcb drc": {"calls": 3, "wall": 5.5}}
