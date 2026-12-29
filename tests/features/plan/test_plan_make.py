import json

import pytest
from author_fakes import need
from plan_helpers import TEXT, ask, planned, reply, supply

from freppy.author.errors import AuthorStop
from freppy.features.plan import edits
from freppy.features.plan.command import as_text
from freppy.features.plan.cost import estimate, measured
from freppy.features.plan.edits import EDITS, approved, build_text
from freppy.features.plan.library import supply_range
from freppy.models import BuildConfig, Cite, Limit, PartFacts
from freppy.review import FakeWorker


def edit(plan, *items):
    return edits.edit(plan, EDITS.validate_python(list(items)))


def test_the_users_numbers_and_guesses_are_told_apart():
    plan = planned(supplies=[supply(), supply("LED rail", "R1", "inside", 5, 0.02, "")])
    first, second = plan.supplies
    assert (first.volts.basis, first.amps.basis) == ("said", "said")
    assert (second.volts.basis, second.amps.basis) == ("assumed", "assumed")
    assert "12 V input at J1: 12 V (you said), 3 A (you said)" in as_text(plan)
    assert "0.02 A (assumed)" in as_text(plan)


def test_a_quote_that_the_model_made_up_makes_no_fact():
    plan = planned(supplies=[supply(amps=5, quote="5 A as the user said")])
    assert plan.supplies[0].amps.basis == "assumed"


def test_a_side_and_a_layer_count_that_nobody_named_are_dropped():
    plan = planned(layers=4)
    assert (plan.connectors[0].edge, plan.board.layers) == ("any", 2)
    plan = planned(TEXT + " Input on the left. Four layers.", layers=4)
    assert (plan.connectors[0].edge, plan.board.layers) == ("left", 4)
    assert plan.board.layers_basis == "said"


def test_at_most_three_questions_and_the_rest_are_assumptions():
    asks = [ask(f"Question {n}?", f"Answer {n}") for n in range(3)]
    plan = planned("Charge a LiPo and run it off my car battery at 12 V.", questions=asks,
                   supplies=[supply(amps=2, quote="")])  # fmt: skip
    assert [q.id for q in plan.questions] == ["car", "lithium", "current"]
    assert plan.assumptions[-3:] == [f"Question {n}? Answer {n}." for n in range(3)]


def test_a_question_that_changes_nothing_is_not_asked():
    assert planned(questions=[ask(changes=" ")]).questions == []


def test_the_model_hears_what_the_page_proposes():
    worker = FakeWorker([reply()])
    planned("Charge a LiPo.", worker=worker)
    assert "Yes, only protected cells are used" in worker.calls[0].prompt
    assert len(worker.calls) == 1


def test_an_output_without_a_known_current_is_a_question():
    plan = planned(supplies=[supply("Strip output", "J2", "out", 12, None, "")])
    assert plan.questions[0].about == "current:s1"
    assert any("No current is known" in w.text for w in plan.warnings)
    plan = edit(plan, {"line": "question", "id": "current", "answer": "2.5 A"})
    assert (plan.supplies[0].amps.value, plan.supplies[0].amps.basis) == (2.5, "said")
    assert plan.warnings == []
    with pytest.raises(ValueError, match="as a number"):
        edit(plan, {"line": "question", "id": "current", "answer": "a lot"})


def test_a_missing_part_is_told_before_money_is_spent():
    parts = [need("J1", "Conn2", "input"), need("U1", "XYZ9000", "driver", ["Fp:4"])]
    plan = planned(parts=parts)
    assert "XYZ9000" in plan.parts[1].missing
    assert any("XYZ9000" in w.text for w in plan.warnings)


def test_a_similar_part_is_proposed_and_taken():
    parts = [need("J1", "Conn2"), need("U1", "MCU", "driver") | {"value": "XYZ9000"}]
    plan = planned(parts=parts)
    assert plan.questions[0].swap["symbol"] == "MCU"
    taken = approved(plan)["spec"]["parts"][1]
    assert (taken["symbol_queries"], taken["value"]) == (["MCU"], plan.questions[0].swap["value"])
    other = edit(plan, {"line": "part", "id": "U1", "value": "ABC1234"})
    assert approved(other)["spec"]["parts"][1]["value"] == "ABC1234"


def test_changes_win_over_the_model():
    plan = edit(
        planned(),
        {"line": "supply", "id": "s1", "amps": 5},
        {"line": "part", "id": "R1", "value": ""},
        {"line": "connector", "id": "J1", "edge": "top"},
        {"line": "board", "width": 40, "height": 30, "size_is": "at most", "layers": 4},
        {"line": "assumption", "index": 0, "text": "A fuse of 6 A"},
        {"line": "note", "text": "Print the voltage beside the input"},
        {"line": "limit", "usd": 0.4},
    )
    got = approved(plan)
    assert got["supplies"] == [{"name": "12 V input", "refs": ["J1"], "volts": 12, "amps": 5}]
    spec = got["spec"]
    assert [p["ref"] for p in spec["parts"]] == ["J1", "J2"]
    assert (spec["width"], spec["height"], spec["size_is"], spec["layers"]) == (40, 30, "at most", 4)
    assert spec["assumptions"] == ["A fuse of 6 A"]
    assert "J1 sits at the top edge" in spec["placement"]
    text = build_text(plan)
    assert text.startswith(TEXT) and "12 V, 5 A" in text and "Print the voltage" in text
    config = edits.build_config(plan, BuildConfig(max_cost_usd=5))
    assert (config.layers, config.max_cost_usd) == (4, 0.4)
    assert edits.build_config(plan, BuildConfig(max_cost_usd=0.1)).max_cost_usd == 0.1


def test_going_back_leaves_no_trace():
    plan = edit(planned(), {"line": "supply", "id": "s1", "amps": 5})
    assert len(plan.changes) == 1
    assert edit(plan, {"line": "supply", "id": "s1", "amps": 3}).changes == []


def test_an_untouched_plan_hands_over_the_answer_as_it_came():
    plan = planned()
    assert build_text(plan) == TEXT
    given = {k: v for k, v in reply().items() if k in approved(plan)["spec"]}
    assert {k: v for k, v in approved(plan)["spec"].items() if k in given} | {"layers": 0} | {
        "parts": 0, "supplies": 0} == given | {"parts": 0, "layers": 0, "supplies": 0}  # fmt: skip


def test_an_impossible_board_cannot_be_approved():
    plan = planned(impossible="1000 A do not fit a coin", parts=[])
    with pytest.raises(ValueError, match="1000 A"):
        approved(plan)


def test_a_model_without_a_usable_answer_still_tells_its_cost():
    from freppy.models import Usage
    spent = Usage()
    import asyncio

    from author_fakes import MACHINE, toolkit

    from freppy.features.plan.planner import make_plan
    worker = FakeWorker([{"bad": 1}, {"bad": 1}], cost_usd=0.02)
    with pytest.raises(AuthorStop):
        asyncio.run(make_plan(TEXT, BuildConfig(), MACHINE, worker, toolkit=toolkit(), spent=spent))
    assert spent.cost_usd == pytest.approx(0.04)


def test_the_datasheet_range_names_its_page():
    limit = Limit(parameter="Supply voltage VM", min=2.7, max=10.8, unit="V", kind="recommended",
                  cite=Cite(source="x.pdf", page=5, quote="2.7 10.8"))  # fmt: skip
    facts = {"drv8833": PartFacts(mpn="DRV8833", limits=[limit], source="x.pdf")}
    figure, text = supply_range("DRV8833PWP", facts)
    assert (figure.basis, figure.cite, text) == ("datasheet", "DRV8833 datasheet, page 5", "2.7 to 10.8 V")
    assert supply_range("DRV8871", facts) is None


def test_a_price_is_told_only_for_a_model_that_was_measured():
    known = estimate(8, BuildConfig(model=measured()["model"]), [])
    assert known.low_usd <= known.usual_usd <= known.high_usd < known.limit_usd
    other = estimate(8, BuildConfig(model="other", worker="http:mine"), [], unpriced=True)
    assert other.usual_usd is None
    assert (other.limit_calls, other.limit_tokens) == (200, 2_000_000)


def test_the_limit_never_exceeds_what_is_left():
    assert estimate(8, BuildConfig(), [], left=0.2).limit_usd == 0.2


def test_the_measured_builds_hold_nothing_private():
    text = json.dumps(measured())
    assert "/" not in text
    assert all(r["cost_usd"] > r["plan_usd"] > 0 for r in measured()["builds"])


def test_an_amount_for_each_load_is_worked_out_and_counts_as_said():
    text = "Drives two 6 V motors, up to 1 A each."
    plan = planned(text, supplies=[supply("Motors", "J1 J2", "out", 6, 2, "up to 1 A each")])
    assert (plan.supplies[0].amps.basis, plan.supplies[0].amps.cite) == ("said", "2 x up to 1 A each")
    assert plan.questions == []


def test_a_risk_is_found_in_the_plan_when_the_user_speaks_another_language():
    plan = planned("Ein Modul an der Autobatterie", purpose="Runs a sensor from a car battery.")
    assert "car" in {w.kind for w in plan.warnings} and plan.questions[0].id == "car"


def test_a_typed_current_also_answers_the_question_about_it():
    plan = planned("A splitter for 12 V strips.", supplies=[supply(amps=2, quote="")])
    asked = next(q for q in plan.questions if q.about == "current:s1")
    changed = edit(plan, {"line": "supply", "id": "s1", "amps": 3})
    assert next(q for q in changed.questions if q.id == asked.id).settled == "3 A"
    assert "2 A" not in build_text(changed)
