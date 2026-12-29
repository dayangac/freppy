import importlib
import pkgutil

import pytest

from bench.cases import (
    Case,
    Judgement,
    KnownIssue,
    Source,
    Truth,
    judgements,
    load_cases,
    secret,
)
from bench.score import _RULES, MAX_PLACES, key, relation, score
from freppy.checks import rules as check_rules
from freppy.checks.registry import RULES
from freppy.models import Finding, Location

SOURCE = Source(repo="r", licence="MIT", commit="c", schematic="s")
SWAP = Truth(
    id="swap",
    kinds=["swapped_signals"],
    refs=["U1", "U2"],
    pins=["U1.3", "U2.4"],
    nets=["/A{slash}TX", "/RX"],
    description="",
)
PACKAGE = Truth(id="package", kinds=["wrong_footprint"], refs=["U5"], description="")
KNOWN = KnownIssue(kinds=["floating_pin"], refs=["U3"], pins=["U3.1"], description="")
CASE = Case(
    id="x",
    kind="real",
    split="dev",
    cluster="p",
    source=SOURCE,
    truths=[SWAP, PACKAGE],
    known=[KNOWN],
)


def finding(rule, *places, title="t", fid="f", severity="error", **more):
    locs = [Location(ref=r, pin=p, net=n) for r, p, n in places]
    return Finding(
        id=fid, rule=rule, severity=severity, title=title, detail="", locations=locs, **more
    )


def test_pin_and_kind_make_a_hit():
    assert relation(finding("uart-not-crossed", ("U1", "3", None)), SWAP) == "hit"


def test_part_and_net_make_a_hit_after_unescaping():
    f = finding("review.swapped_signal", ("U2", None, None), (None, None, "/A/TX"))
    assert relation(f, SWAP) == "hit"


def test_right_place_wrong_kind_needs_a_person():
    assert relation(finding("review.current", ("U1", "3", None)), SWAP) == "unclear"


def test_right_kind_on_the_part_only_needs_a_person():
    assert relation(finding("serial-reversed", ("U1", None, None)), SWAP) == "unclear"


def test_other_pin_of_the_part_with_another_kind_is_unmatched():
    assert relation(finding("review.current", ("U1", "9", None)), SWAP) == "unmatched"


def test_part_is_enough_when_the_fault_has_no_pins():
    assert relation(finding("review.footprint", ("U5", "1", None)), PACKAGE) == "hit"
    assert relation(finding("review.power", ("U5", "1", None)), PACKAGE) == "unclear"


def test_title_supplies_a_kind_the_topic_lacks():
    f = finding("review.other", ("U1", "3", None), title="TX and RX are swapped")
    assert relation(f, SWAP) == "hit"


def test_naming_everything_is_not_a_hit():
    places = [("U1", str(n), None) for n in range(MAX_PLACES + 1)]
    assert relation(finding("serial-reversed", *places), SWAP) == "unclear"


def test_score_sorts_findings():
    out = score(
        CASE,
        [
            finding("serial-reversed", ("U1", "3", None), fid="a"),
            finding("required-level-floating", ("U3", "1", None), fid="b"),
            finding("review.value", ("R9", None, None), fid="c"),
            finding("review.value", ("R9", None, None), fid="d", severity="info"),
            finding("check-failed", ("R9", None, None), fid="e", is_gap=True),
        ],
    )
    assert out.hits == {"swap"}
    assert not out.unclear
    assert [[f.id for f in g] for g in out.unconfirmed] == [["c"]]


def test_grouped_findings_count_once_and_share_a_hit():
    fs = [
        finding("serial-reversed", ("U1", "3", None), fid="a"),
        finding("review.other", ("R1", "1", None), fid="b"),
        finding("review.value", ("R9", None, None), fid="c"),
        finding("review.other", ("R9", None, None), fid="d"),
    ]
    out = score(CASE, fs, [["a", "b"], ["c", "d"]])
    assert [[f.id for f in g] for g in out.unconfirmed] == [["c", "d"]]


def test_a_person_decides():
    near = finding("review.current", ("U1", "3", None), fid="a")
    odd = finding("review.value", ("R9", None, None), fid="b")
    out = score(CASE, [near, odd], None, {key("x", near): "swap", key("x", odd): "false"})
    assert (out.hits, out.false, out.unclear, out.unconfirmed) == ({"swap"}, 1, [], [])


def test_key_does_not_depend_on_id_or_origin():
    a = finding("review.value", ("R9", None, None), fid="a", origin="review")
    b = finding("review.value", ("R9", None, None), fid="b", origin="external")
    assert key("x", a) == key("x", b) != key("y", a)


def test_a_refuted_true_fault_is_counted_unless_also_reported():
    right = finding("review.footprint", ("U5", None, None))
    assert score(CASE, [], [], refuted=[right]).refuted
    assert not score(CASE, [right], [], refuted=[right]).refuted


@pytest.mark.parametrize(
    ("rule", "kind"),
    [
        ("net-function-mismatch", "pin_capability"),
        ("net-function-mismatch", "swapped_signals"),
        ("pair-crossed", "swapped_signals"),
        ("transceiver-in-standby", "floating_pin"),
        ("transceiver-in-standby", "missing_pull"),
        ("signal-above-supply", "overvoltage"),
        ("signal-above-supply", "level_mismatch"),
    ],
)
def test_newer_checks_can_hit(rule, kind):
    fault = SWAP.model_copy(update={"kinds": [kind]})
    assert relation(finding(rule, ("U1", "3", None)), fault) == "hit"


def test_every_check_has_a_kind():
    for module in pkgutil.iter_modules(check_rules.__path__):
        importlib.import_module(f"{check_rules.__name__}.{module.name}")
    assert not set(RULES) - set(_RULES)


def test_hits_and_false_alarms_are_counted_by_proof():
    fs = [
        finding("serial-reversed", ("U1", "3", None), fid="a", proof="code"),
        finding("review.swapped_signal", ("U1", "3", None), fid="b", proof="model"),
        finding("review.value", ("R9", None, None), fid="c", proof="model"),
        finding("review.value", ("R8", None, None), fid="d", proof="datasheet"),
        finding("review.value", ("R7", None, None), fid="e", proof="datasheet"),
    ]
    verdicts = {key("x", fs[2]): "false", key("x", fs[3]): "real"}
    out = score(CASE, fs, None, verdicts)
    assert out.by_proof == {
        "code": {"caught": 1, "real": 0, "false": 0, "unconfirmed": 0, "unclear": 0},
        "model": {"caught": 1, "real": 0, "false": 1, "unconfirmed": 0, "unclear": 0},
        "datasheet": {"caught": 0, "real": 1, "false": 0, "unconfirmed": 1, "unclear": 0},
    }


def test_two_findings_of_one_proof_catch_a_fault_once():
    fs = [
        finding("serial-reversed", ("U1", "3", None), fid="a", proof="code"),
        finding("uart-not-crossed", ("U2", "4", None), fid="b", proof="code"),
    ]
    assert score(CASE, fs).by_proof["code"]["caught"] == 1


def judged(verdict="harmless", **more):
    base = {"id": "far", "cases": ["x"], "kinds": ["layout"], "refs": ["C9"], "pins": ["C9.1"]}
    return Judgement(**(base | {"verdict": verdict, "claim": "", "reason": ""} | more))


def test_a_judgement_decides_a_reworded_finding_of_the_same_claim():
    again = finding("review.layout", ("C9", "1", "VCC"), severity="warning")
    out = score(CASE, [again], judgements=[judged()])
    assert (out.false, out.unconfirmed) == (1, [])
    assert out.verdicts == [("warning", "harmless")]


def test_a_judgement_holds_only_for_its_boards_and_kind():
    same = finding("review.layout", ("C9", "1", "VCC"))
    other = finding("review.footprint", ("C9", "1", "VCC"))
    assert score(CASE, [same], judgements=[judged(cases=["y"])]).unconfirmed
    out = score(CASE, [other], judgements=[judged()])
    assert (out.false, len(out.unconfirmed)) == (0, 1)
    assert out.verdicts == [("error", "unjudged")]


def test_judgements_that_disagree_leave_the_finding_to_a_person():
    f = finding("review.layout", ("C9", "1", "VCC"))
    out = score(CASE, [f], judgements=[judged(), judged("open", id="b")])
    assert out.verdicts == [("error", "unjudged")]


def test_an_exact_judgement_goes_before_the_place():
    f = finding("review.layout", ("C9", "1", "VCC"))
    exact = judged("fault", id="b", cases=["x"], refs=["U5"], pins=[], truth="package")
    exact.keys = [key("x", f)]
    out = score(CASE, [f], judgements=[judged(), exact])
    assert (out.hits, out.verdicts) == ({"package"}, [("error", "fault")])


def test_hits_and_known_issues_count_as_faults_for_precision():
    hit = finding("serial-reversed", ("U1", "3", "/A/TX"), fid="a")
    known = finding("input-undriven", ("U3", "1", None), fid="b", severity="warning")
    out = score(CASE, [hit, known])
    assert sorted(out.verdicts) == [("error", "fault"), ("warning", "fault")]


def test_stored_judgements_are_for_dev_boards_and_real_truths():
    cases = {c.id: c for c in load_cases()}
    claims = judgements()
    assert claims and len({j.id for j in claims}) == len(claims)
    for j in claims:
        assert j.cases and all(not secret(cases[c]) for c in j.cases)
        assert not j.truth or all(j.truth in {t.id for t in cases[c].truths} for c in j.cases)
