from freppy.chat import Chats
from freppy.engine.demo import create_demo
from freppy.models import RunConfig


async def test_demo_leaves_the_claim_of_the_model_to_the_user(tmp_path):
    engine, run = create_demo(tmp_path, require_approval=False, delay=0)
    engine.start(run.id)
    run = await engine.wait(run.id)
    assert (run.status, run.error) == ("failed", None)
    left = {a.finding_id for a in run.repairs if a.outcome == "needs_human"}
    assert [f.origin for f in run.findings if f.id in left] == ["review"]
    assert sum(a.outcome == "accepted" for a in run.repairs) == 2


async def test_demo_repairs_every_approved_fault_and_leaves_the_false_claim(tmp_path):
    engine, run = create_demo(tmp_path, delay=0)
    engine.start(run.id)
    async for event in engine.subscribe(run.id):
        if event.type == "approval_requested":
            engine.approve(run.id, event.data["finding_id"])
    run = await engine.wait(run.id)
    assert (run.status, run.error) == ("failed", None)
    assert {(f.origin, f.severity.value, f.status.value) for f in run.findings} == {
        ("check", "error", "fixed"),
        ("check", "warning", "fixed"),
        ("review", "error", "fixed"),
        ("review", "error", "open"),
    }
    assert engine.designs() == [
        {"path": "sensor.circuit.json", "name": "sensor", "format": "tscircuit"}
    ]
    assert "only the model says so" in engine.report(run.id)


async def test_demo_runs_are_always_labelled_scripted(tmp_path):
    engine, run = create_demo(tmp_path, delay=0)
    other = engine.create_run(run.design_path, RunConfig(model="claude-sonnet-5-5"))
    assert (other.config.worker, other.config.model) == ("fake", "scripted-demo")


async def test_demo_answers_in_the_chat(tmp_path):
    engine, _ = create_demo(tmp_path, delay=0)
    chats = Chats(engine)
    chat = chats.create()
    chats.send(chat.id, "build a blinky")
    done = await chats.wait(chat.id)
    assert "cannot build boards" in done.items[-1].text
    await chats.shutdown()
