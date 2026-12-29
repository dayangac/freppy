from __future__ import annotations

import pytest

from freppy.author import Toolkit, build, relayout
from freppy.author.blocks import inside, with_rules
from freppy.author.plan import Plan, apply_netlist
from freppy.author.schemas import BlockUse, Idea, NetlistReply, Rule
from freppy.author.symbols import symbol_dirs
from freppy.features.blocks import use as use_module
from freppy.features.blocks.library import BlockError, load_blocks
from freppy.features.blocks.use import Shelf, chosen, listed, settle_nets
from freppy.machine import get_machine
from freppy.models import Severity
from freppy.review import FakeWorker

pytestmark = pytest.mark.skipif(not symbol_dirs(), reason="needs the KiCad libraries")

FAB = get_machine("jlcpcb-2layer")


async def no_facts(design, worker, cache):
    return {}


OFFLINE = Toolkit(gather_facts=no_facts, facts_notes=lambda *_: [])


def use(ref, block, **params):
    return {"ref": ref, "block": block, "params": [{"name": n, "value": v} for n, v in params.items()]}


USB, REG = use("B1", "usb-c-5v"), use("B2", "ldo-3v3-ap2112k")
HEADER = {
    "ref": "J1", "role": "3.3 V out", "value": "Conn_01x02", "symbol_queries": ["Conn_01x02"],
    "footprint_queries": ["PinHeader_1x02_P2.54mm_Vertical"], "dimensions": [],
}  # fmt: skip
SPEC = {
    "title": "USB supply", "requirements": ["3.3 V from USB-C"], "assumptions": [],
    "questions": [], "impossible": "", "width": 0, "height": 0, "placement": [],
    "parts": [HEADER], "blocks": [USB, REG],
}  # fmt: skip
NETS = {
    "+5V": ["B1.VBUS", "B2.VIN"],
    "GND": ["B1.GND", "B2.GND", "J1.2"],
    "+3V3": ["B2.VOUT", "J1.1"],
}


def netlist(nets=NETS, **more):
    return {
        "nets": [{"name": n, "pins": p} for n, p in nets.items()], "no_connect": [], "values": [],
        "currents": [{"net": "+3V3", "amps": 0.1, "volts": 3.3, "basis": "stated"}],
        "add_parts": [], "remove_parts": [], "notes": [], "blocks": [], **more,
    }  # fmt: skip


def picked(prompt):
    return {"picks": [
        {"ref": "J1", "symbol": 0, "footprint": 0, "reason": "fits", "symbol_queries": [],
         "footprint_queries": []}
    ]}  # fmt: skip


def replies(**changes):
    return {
        "author.spec": SPEC, "author.parts": picked(""), "author.netlist": netlist(),
        "author.refute": {"ranges": [], "objections": []},
    } | {f"author.{k}": v for k, v in changes.items()}  # fmt: skip


async def go(tmp_path, **changes):
    worker, plans, events = FakeWorker(replies(**changes)), [], []
    found = await build(
        "3.3 V from USB-C on a header", FAB, worker, candidates=4, jobs=0, toolkit=OFFLINE,
        cache=tmp_path, blocks=Shelf(load_blocks()), on_plan=plans.append, on_event=events.append,
    )  # fmt: skip
    return found, worker, plans, events


def plan_with(*uses) -> Plan:
    uses = [BlockUse.model_validate(u) for u in uses]
    return Shelf(load_blocks()).insert(Plan(title="t", parts=[]), uses, Toolkit(), FAB)


def joined(plan, nets, **more):
    data = netlist(nets, currents=[], **more)
    data.pop("blocks")
    return apply_netlist(plan, NetlistReply.model_validate(data))


async def test_blocks_become_a_legal_board_with_their_own_rules(tmp_path):
    found, worker, plans, _ = await go(tmp_path)
    assert found[0].legal, [f.title for f in found[0].findings]
    plan = Plan.model_validate(plans[0]["plan"])
    assert {p.value for p in plan.parts} >= {"5.1k", "1u", "Conn_01x02"}
    assert set(plan.nets) == {"+5V", "GND", "+3V3", "B1_CC1", "B1_CC2"}
    owner = plan.net_of()
    refs = {b.ref: b.refs for b in plan.blocks}
    enable = (refs["B2"]["U1"], "3")
    assert owner[enable] == "+5V"
    assert plan.currents["+3V3"] == 0.2 and plan.currents["+5V"] == 0.5
    assert all(any(r["must"] and r["kind"] == "near" for r in i["rules"]) for i in plans[0]["ideas"])
    shown = next(c.prompt for c in worker.calls if c.label == "author.netlist")
    listed_parts = shown.split("<DATA name=parts>")[1].split("</DATA>")[0]
    assert '"ref":"J1"' in listed_parts and '"ref":"U1"' not in listed_parts
    again = await relayout(plans[0], FAB, candidates=2, jobs=0, toolkit=OFFLINE)
    assert any(c.legal for c in again)


async def test_a_block_outside_its_range_is_sent_back_with_the_reason(tmp_path):
    wrong = SPEC | {"blocks": [USB, use("B2", "ldo-3v3-ap2112k", vin_v=12)]}
    _, worker, _, events = await go(tmp_path, spec=[wrong, SPEC])
    errors = next(e for e in events if e["type"] == "retry")["errors"]
    assert "it must be 3.4 to 6 V" in errors[0]
    assert "it must be 3.4 to 6 V" in [c for c in worker.calls if c.label == "author.spec"][1].prompt


async def test_a_load_above_the_setting_is_sent_back_and_the_block_can_be_set_again(tmp_path):
    more = [{"net": "+3V3", "amps": 0.25, "volts": 3.3, "basis": "stated"}]
    again = netlist(currents=more, blocks=[use("B2", "ldo-3v3-ap2112k", load_a=0.25)])
    good = netlist(currents=more)
    found, _, plans, events = await go(tmp_path, netlist=[netlist(currents=more), again, good])
    errors = next(e for e in events if e["type"] == "retry")["errors"]
    assert "needs 0.25 A, but B2.VOUT is set for 0.2 A" in errors[0]
    assert found[0].legal
    assert plans[0]["plan"]["blocks"][1]["params"]["load_a"] == 0.25
    refs = [p["ref"] for p in plans[0]["plan"]["parts"]]
    assert len(refs) == len(set(refs)) == 7


async def test_an_objection_inside_a_block_cannot_stop_the_board(tmp_path):
    def objects(prompt):
        return {"ranges": [], "objections": [
            {"severity": "error", "claim": "The resistors are wrong", "requirement": "none",
             "pins": ["R1.1"], "nets": []}]}  # fmt: skip

    found, worker, _, _ = await go(tmp_path, refute=objects({}))
    assert found[0].legal
    said = next(f for f in found[0].findings if f.rule == "author.refuted")
    assert said.severity == Severity.warning
    assert sum(c.label == "author.netlist" for c in worker.calls) == 1


async def test_without_blocks_nothing_is_said_about_them(tmp_path):
    spec = {k: v for k, v in SPEC.items() if k != "blocks"}
    nets = {"A": ["J1.1", "J1.2"]}
    plain = {k: v for k, v in netlist(nets, currents=[]).items() if k != "blocks"}
    worker = FakeWorker(replies(spec=spec, netlist=plain))
    await build("a jumper", FAB, worker, jobs=0, toolkit=OFFLINE, cache=tmp_path)
    assert [c.label for c in worker.calls][:4] == [
        "author.spec", "author.parts", "author.netlist", "author.refute",
    ]  # fmt: skip
    assert not any("eady block" in c.prompt or '"blocks"' in c.prompt for c in worker.calls)


def test_the_inside_of_a_block_cannot_be_named_or_changed():
    plan = plan_with(USB, REG)
    inner = next(iter(inside(plan.blocks)))
    _, errors = joined(plan, NETS | {"X": [f"{inner}.1", "B1.CC1"]})
    assert any(f"{inner} is inside B1" in e for e in errors)
    assert any("B1 has no port 'CC1'" in e for e in errors)
    _, errors = joined(plan, NETS, values=[{"ref": inner, "value": "1k"}])
    assert any("its value is fixed" in e for e in errors)
    _, errors = joined(plan, {"+5V": ["B1.VBUS", "B2.VIN"], "GND": ["B1.GND", "B2.GND"]})
    assert any("B2.VOUT must be joined" in e for e in errors)


def test_voltages_and_currents_between_blocks_are_checked():
    nets = {"V": ["B1.VOUT", "B2.VIN"], "GND": ["B1.GND", "B2.GND"], "IN": ["B1.VIN"], "O": ["B2.VOUT"]}

    def faults(*uses, **rename):
        done, _ = joined(plan_with(*uses), {rename.get(k, k): v for k, v in nets.items()})
        return " ".join(settle_nets(done)[1])

    fine = use("B1", "buck-5v", load_a=0.5), use("B2", "ldo-3v3-ap2112k")
    assert not faults(*fine)
    assert "at 3.23 to 3.37 V, but B2.VIN takes" in faults(
        use("B1", "buck-3v3"), use("B2", "buck-5v")
    )
    assert "gives 4.9 to 5.1 V" in faults(*fine, V="+3V3")
    assert "vin_v 24" in faults(*fine, IN="+24V")
    assert "needs 0.355 A" in faults(use("B1", "buck-5v", load_a=0.1), use("B2", "ldo-3v3-ap2112k", vin_v=4, load_a=0.355))


def test_a_supply_must_carry_the_short_peaks_too():
    plan = plan_with(use("B1", "ldo-3v3-ap7361c", load_a=0.4), use("B2", "esp32-s3"))
    nets = {"+5V": ["B1.VIN"], "GND": ["B1.GND", "B2.GND"], "+3V3": ["B1.VOUT", "B2.V3V3"]}
    done, _ = joined(plan, nets)
    assert not settle_nets(done)[1]
    done.blocks[0].ports["VOUT"].peak = 0.45
    assert "0.5 A for a moment" in settle_nets(done)[1][0]


def test_two_supplies_on_one_net_are_refused():
    plan = plan_with(USB, use("B2", "buck-5v"))
    done, _ = joined(plan, {"+5V": ["B1.VBUS", "B2.VOUT"], "GND": ["B1.GND", "B2.GND"]})
    assert "both feed it" in " ".join(settle_nets(done)[1])


def test_a_wish_for_an_edge_wins_over_the_block_but_not_over_its_capacitors():
    plan = plan_with(use("B1", "esp32-s3"))
    refs = plan.blocks[0].refs
    idea = Idea(name="x", rationale="", rules=[
        Rule(kind="edge", items=[refs["U1"]], edge="left"),
        Rule(kind="near", items=[f"{refs['C2']}.1", f"{refs['U1']}.3"], distance=9),
    ])  # fmt: skip
    rules = with_rules(idea, plan.blocks).rules
    assert [r.edge for r in rules if r.kind == "edge"] == ["left"]
    assert not any(r.distance == 9 for r in rules)
    assert any(r.must and r.items[0] == f"{refs['C2']}.1" for r in rules)


def test_the_model_sees_ports_and_ranges_in_few_words():
    text = listed(Shelf(load_blocks()).blocks["esp32-s3"])
    assert "IO1 to IO18" in text and "V3V3 (takes 3 to 3.6 V" in text
    assert len(Shelf(load_blocks()).prompt(FAB)) < 7000


def test_a_fab_that_cannot_make_a_block_is_not_offered_it():
    assert "esp32-s3:" not in Shelf(load_blocks()).prompt(get_machine("oshpark-2layer"))


def test_a_draft_is_neither_offered_nor_accepted(monkeypatch):
    states = {"usb-c-5v": "checked by code"}
    monkeypatch.setattr(use_module, "status_of", lambda b: states.get(b.id, "draft"))
    shelf = Shelf()
    text = shelf.prompt(FAB)
    assert "usb-c-5v" in text and "rp2040" not in text
    assert "no block 'rp2040'" in shelf.check([BlockUse(ref="B1", block="rp2040")])[0]


def test_the_title_that_cost_a_counted_run_its_board_is_understood():
    title = "3.3 V from 12 or 24 V (buck converter)"
    shelf = Shelf(load_blocks())
    named = BlockUse.model_validate(use("B1", title, vin_v=14.4))
    assert shelf.check([named]) == []
    plan = shelf.insert(Plan(title="t", parts=[]), [named], Toolkit(), FAB)
    assert plan.blocks[0].block == "buck-3v3"


def test_a_build_gets_blocks_only_when_a_person_allows_them():
    assert chosen([]) is None
    assert "rp2040" not in chosen(["all"]).blocks and len(chosen(["all"]).blocks) > 1
    assert list(chosen(["ESP32-S3 module"]).blocks) == ["esp32-s3"]
    with pytest.raises(BlockError, match="rp2040: a draft"):
        chosen(["rp2040"])


def test_a_name_is_only_understood_if_it_fits_one_block():
    one, two = load_blocks()["buck-3v3"], load_blocks()["buck-5v"]
    blocks = {b.id: b for b in (one, two.model_copy(update={"title": one.title}))}
    errors = Shelf(blocks).check([BlockUse.model_validate(use("B1", one.title))])
    assert "fits buck-3v3 and buck-5v" in errors[0]
    errors = Shelf(blocks).check([BlockUse.model_validate(use("B1", "buck"))])
    assert "there is no block 'buck'" in errors[0] and "ids: buck-3v3, buck-5v" in errors[0]


def test_a_block_the_fab_cannot_make_is_refused_before_it_is_used():
    shelf = Shelf(load_blocks())
    shelf.prompt(get_machine("oshpark-2layer"))
    assert "no block 'esp32-s3'" in shelf.check([BlockUse(ref="B1", block="esp32-s3")])[0]
