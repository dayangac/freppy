import pytest
from engine_helpers import World, claim, connect, design, floating, make_nets

from freppy.engine.changes import changes, only_removes
from freppy.engine.findings import clusters, faults, unresolved
from freppy.models import Design, EditOp, Finding, Fix, Location, Part, Pin


def spot(ref, pin, net):
    return Location(ref=ref, pin=pin, net=net)


def fault(id_, rule, origin, *places, severity="error", title=None, fix=None):
    return Finding(
        id=id_,
        rule=rule,
        severity=severity,
        title=title or id_,
        detail=f"about {id_}",
        origin=origin,
        locations=[spot(*p) for p in places],
        fix=fix,
    )


def led_board():
    """The LED is reversed and its series resistor has both ends on the supply."""
    parts = [
        Part(
            ref="M1",
            pins=[
                Pin(number="1", net="3V3"),
                Pin(number="2", net="GND"),
                Pin(number="15", net="GND"),
                Pin(number="16", net="3V3"),
            ],
        ),
        Part(ref="D1", pins=[Pin(number="1", net="3V3"), Pin(number="2", net="GND")]),
        Part(ref="R1", value="10k", pins=[Pin(number="1", net="3V3"), Pin(number="2", net="3V3")]),
    ]
    return make_nets(Design(name="led", format="kicad", source="x", parts=parts))


ADD_R2 = Fix(
    summary="Turn D1 around and add 270R",
    edits=[
        EditOp(op="connect", ref="D1", pin="2", net="D1_A"),
        EditOp(op="connect", ref="D1", pin="1", net="GND"),
        EditOp(
            op="add_part",
            ref="R2",
            part=Part(
                ref="R2",
                value="270R",
                pins=[Pin(number="1", net="3V3"), Pin(number="2", net="D1_A")],
            ),
        ),
    ],
)
USE_R1 = Fix(
    summary="Turn D1 around and put R1 in series",
    edits=[
        EditOp(op="connect", ref="D1", pin="2", net="D1_A"),
        EditOp(op="connect", ref="D1", pin="1", net="GND"),
        EditOp(op="connect", ref="R1", pin="2", net="D1_A"),
        EditOp(op="set_value", ref="R1", value="270R"),
    ],
)
D1 = (("D1", "2", "GND"), ("D1", "1", "3V3"))
R1 = (("R1", "1", "3V3"), ("R1", "2", "3V3"))


class LedWorld(World):
    def run_checks(self, d, facts):
        found = self.extra_checks(d)
        if d.part("D1").pin("1").net == "3V3":
            found = [fault("rev", "polarity-reversed", "check", *D1, fix=ADD_R2), *found]
        return found


def led_world(**kw):
    both = fault("both", "review.polarity", "review", *D1, *R1, title="D1 reversed, R1 shorted")
    return LedWorld(
        design=led_board(),
        claims=[both],
        confirm=lambda d, f: d.part("R1").pin("2").net == "3V3",
        **kw,
    )


async def test_overlapping_findings_get_one_repair(bench):
    world = led_world(proposals=[USE_R1])
    engine, run = await bench.run(world)
    assert run.status == "passed"
    assert {f.id: f.status for f in run.findings} == {"rev": "fixed", "both": "fixed"}
    assert engine.design(run.id, "repaired").part("R2") is None
    assert world.counts["propose"] == 1
    assert "about rev" in world.asked[0].detail
    assert engine.report(run.id).count("- [ ]") == 4


async def test_group_falls_back_and_rejudges_what_is_left(bench):
    _, run = await bench.run(led_world(), max_repair_rounds=1)
    assert {f.id: f.status for f in run.findings} == {"rev": "fixed", "both": "open"}
    assert run.status == "failed"


async def test_related_model_finding_is_reverified_not_repaired_again(bench):
    world = led_world()
    world.confirm = lambda d, f: d.part("R2") is None
    _, run = await bench.run(world)
    assert {f.id: f.status for f in run.findings} == {"rev": "fixed", "both": "fixed"}
    assert world.counts["propose"] == 1


def test_clusters_need_a_shared_connection():
    enable = fault("en", "a", "check", ("U1", "3", "EN"))
    supply = fault("vdd", "b", "check", ("U1", "1", "3V3"))
    other = fault("cap", "c", "check", ("C1", "1", "3V3"))
    whole = fault("u1", "d", "check", ("U1", None, None))
    assert [len(g) for g in clusters([enable, supply, other])] == [1, 1, 1]
    assert [len(g) for g in clusters([enable, whole])] == [2]


REMOVALS = [
    [EditOp(op="disconnect", ref="M1", pin="15"), EditOp(op="disconnect", ref="M1", pin="16")],
    [EditOp(op="remove_part", ref="M1")],
    [EditOp(op="connect", ref="M1", pin="15", net="NOWHERE")],
]


class PadWorld(World):
    def run_checks(self, d, facts):
        m1 = d.part("M1")
        if m1 and m1.pin("15").net == "GND":
            return [fault("pad", "pin-pad-mismatch", "check", ("M1", "15", "GND"))]
        return []


@pytest.mark.parametrize("edits", REMOVALS)
async def test_removal_is_never_accepted_unasked(bench, edits):
    world = PadWorld(design=led_board(), proposals=[Fix(summary="Drop it", edits=edits)])
    engine, run = await bench.run(world)
    assert (run.status, run.findings[0].status) == ("failed", "open")
    assert "needs your decision" in engine.report(run.id)
    with pytest.raises(LookupError):
        engine.design(run.id, "repaired")


async def test_a_person_may_approve_a_removal(bench, until):
    fix = Fix(summary="Drop it", edits=REMOVALS[0])
    engine = bench.engine(PadWorld(design=led_board(), proposals=[fix]))
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: engine.get(run.id).status == "waiting")
    asked = [e for e in engine.events(run.id) if e.type == "approval_requested"]
    assert asked[0].data["fix"]["summary"].startswith("CAUTION")
    engine.approve(run.id, "pad", True)
    assert (await engine.wait(run.id)).status == "passed"


def test_moving_or_adding_is_not_only_removal():
    before = led_board()
    after = before.model_copy(deep=True)
    after.part("R1").pin("2").net = "GND"
    assert not only_removes(before, make_nets(after), USE_R1.edits)


def test_changes_are_net():
    before = led_board()
    after = before.model_copy(deep=True)
    after.part("R1").value = "270R"
    after.part("D1").pin("1").net = None
    assert [(e.op, e.ref, old) for e, old in changes(before, after)] == [
        ("disconnect", "D1", "3V3"),
        ("set_value", "R1", "10k"),
    ]


def test_same_fault_from_code_and_model_counts_once():
    at = ("U1", "1", "3V3")
    code = fault("a", "decoupling-missing", "check", at, severity="warning")
    model = fault("b", "review.decoupling", "review", at, ("R3", "2", "3V3"), severity="warning")
    limit = fault("c", "supply-voltage-limit", "check", at)
    assert sorted(len(g) for g in faults([code, model, limit])) == [1, 2]


async def test_native_noise_is_collapsed_and_info_not_counted(bench):
    library = [
        fault(
            f"l{i}", "lib", "native", (f"R{i}", None, None), severity="info", title="No lib 'fab'"
        )
        for i in range(8)
    ]
    pads = [
        fault(
            f"p{i}",
            "pad",
            "native",
            ("M1", None, None),
            severity="warning",
            title=f"No pad found for pin {i} in schematic.",
        )
        for i in (17, 18, 19)
    ]
    power = fault("n", "erc", "native", ("U1", "1", None), title="Power pin not driven")
    world = World(native=[*library, *pads, power])
    engine, run = await bench.run(world, repair=False)
    text = engine.report(run.id)
    assert text.count("No lib 'fab'") == 1
    assert "(x8)" in text
    assert "Faults: 2 errors and 1 warning unresolved (notes, not counted: 1)" in text
    assert text.index("EN floats") < text.index("Power pin not driven") < text.index("- Faults:")
    assert len(run.findings) == 13
    assert not [f for f in unresolved(run.findings) if f.severity == "info"]


async def test_unchecked_reply_does_not_prove_a_repair(bench):
    class Gives(World):
        async def verify(self, d, facts, findings, worker):
            changed = d.part("R1").value == "100k"
            note = {"detail": "unverified"} if changed else {"proof": "datasheet"}
            return [f.model_copy(update=note) for f in findings]

    fix = Fix(summary="x", edits=[EditOp(op="set_value", ref="R1", value="100k")])
    world = Gives(design=design(en="VCC"), claims=[claim(fix=fix)])
    engine, run = await bench.run(world, max_repair_rounds=1)
    assert run.findings[0].status == "fix_failed"
    assert "no answer" in engine.report(run.id)


def test_worst_unresolved_fault_leads():
    done = floating().model_copy(update={"id": "done", "status": "fixed"})
    native = fault("n", "erc", "native", ("U1", "1", None))
    code = fault("c", "x", "check", ("U2", "1", "A"))
    assert [g[0].id for g in faults([done, native, code])] == ["c", "n", "done"]


def test_missing_pads_reported_by_kicad_join_the_check():
    ours = fault("ours", "pin-pad-mismatch", "check", ("M1", "15", "GND"), ("M1", "16", "3V3"))
    theirs = [
        fault(
            f"k{n}",
            "parity_net_conflict",
            "native",
            ("M1", None, None),
            severity="warning",
            title=f"No pad found for pin {n} in schematic.",
        )
        for n in (15, 16, 17)
    ]
    assert [[f.id for f in g] for g in faults([*theirs, ours])] == [["ours", "k15", "k16"], ["k17"]]


async def test_attempts_are_structured_on_the_run(bench):
    _, run = await bench.run(World(proposals=[connect(), connect()], extra_checks=lambda d: []))
    assert [(a.finding_id, a.outcome) for a in run.repairs] == [("en-floating", "accepted")]
    fix = Fix(summary="Drop it", edits=REMOVALS[0])
    _, run = await bench.run(PadWorld(design=led_board(), proposals=[fix]))
    assert [a.outcome for a in run.repairs] == ["needs_human"]


MIXED = Fix(
    summary="Swap",
    edits=[
        EditOp(op="disconnect", ref="R1", pin="2"),
        EditOp(op="connect", ref="U1", pin="3", net="VCC"),
    ],
)


def r1_grounded(d):
    low = d.part("R1").pin("2").net == "GND"
    return [fault("low", "r1", "check", ("R1", "2", "GND"))] if low else []


async def test_mixed_repair_may_not_open_the_pin_in_question_unasked(bench):
    world = World(design=design(en="GND"), extra_checks=r1_grounded, proposals=[MIXED])
    _, run = await bench.run(world)
    assert [a.outcome for a in run.repairs] == ["needs_human"]
    assert "contains a removal: it disconnects R1 pin 2" in run.repairs[0].reason
    assert run.findings[0].status == "open"


async def test_person_sees_the_removal_in_a_mixed_repair(bench, until):
    world = World(design=design(en="GND"), extra_checks=r1_grounded, proposals=[MIXED])
    engine = bench.engine(world)
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: engine.get(run.id).status == "waiting")
    asked = next(e for e in engine.events(run.id) if e.type == "approval_requested")
    summary = asked.data["fix"]["summary"]
    assert summary.startswith("CAUTION, this contains a removal: it disconnects R1 pin 2")
    engine.approve(run.id, "low")
    run = await engine.wait(run.id)
    assert "(contains a removal: disconnects R1 pin 2)" in run.repairs[0].reason
    assert "Contains a removal: disconnects R1 pin 2" in engine.report(run.id)


async def test_run_lists_faults_with_the_worst_first(bench):
    findings = [
        fault("a", "x", "check", ("R1", None, None), severity="warning"),
        fault("b", "y", "check", ("U1", "1", "VCC")),
    ]
    world = World(design=design(en="VCC"), extra_checks=lambda d: findings)
    engine, run = await bench.run(world, repair=False)
    assert run.faults == [[f.id for f in g] for g in faults(run.findings)]
    assert len(run.faults) == 2
    worst = run.faults[0][0]
    assert next(f for f in run.findings if f.id == worst).severity == "error"
    engine.dismiss(run.id, worst, "known")
    assert engine.get(run.id).faults[-1] == [worst]


def near(id_, title, *refs, rule="drc_clearance", severity="error"):
    return fault(id_, rule, "native", *((r, None, None) for r in refs), severity=severity, title=title)


def test_native_findings_of_one_rule_on_one_part_are_one_fault():
    small = [near(f"s{i}", f"Gap (actual 0.{i} mm)", "U4", "U4") for i in range(35)]
    other = [
        near("elsewhere", "Gap (actual 0.1 mm)", "U2", "U2"),
        near("between", "Gap (actual 0.1 mm)", "U4", "U2"),
        near("track", "Gap (actual 0.1 mm)", "U4", None),
        near("rule", "Gap (actual 0.1 mm)", "U4", "U4", rule="drc_short"),
    ]
    assert sorted(len(g) for g in faults([*small, *other])) == [1, 1, 1, 1, 35]


def test_pads_that_one_part_lacks_are_one_fault_and_all_are_named():
    lost = [
        near(f"p{n}", f"No pad found for pin {n} in schematic.", "J5", rule="p", severity="warning")
        for n in ("MOSI", "CS")
    ]
    assert len(faults(lost)) == 1


async def test_report_names_every_wording_in_a_group(bench):
    lost = [near(f"p{n}", f"No pad found for pin {n}.", "J5", rule="p") for n in ("MOSI", "CS")]
    engine, run = await bench.run(World(design=design(en="VCC"), native=lost), repair=False)
    text = engine.report(run.id)
    assert "(x2)" in text and "pin MOSI" in text and "pin CS" in text
