from freppy.engine.demo import create_demo
from freppy.models import RunConfig


async def test_demo_repairs_every_fault_without_a_model(tmp_path):
    engine, run = create_demo(tmp_path, require_approval=False, delay=0)
    engine.start(run.id)
    run = await engine.wait(run.id)
    assert (run.status, run.error) == ("passed", None)
    assert {(f.origin, f.severity.value, f.status.value) for f in run.findings} == {
        ("check", "error", "fixed"),
        ("check", "warning", "fixed"),
        ("review", "error", "fixed"),
        ("review", "error", "dismissed"),
    }
    assert engine.designs() == [
        {"path": "sensor.circuit.json", "name": "sensor", "format": "tscircuit"}
    ]
    assert "Dismissed by the verifier" in engine.report(run.id)


async def test_demo_runs_are_always_labelled_scripted(tmp_path):
    engine, run = create_demo(tmp_path, delay=0)
    other = engine.create_run(run.design_path, RunConfig(model="claude-sonnet-5-5"))
    assert (other.config.worker, other.config.model) == ("fake", "scripted-demo")
