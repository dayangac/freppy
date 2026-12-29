import pytest

from freppy.engine.report import headline
from freppy.models import Finding, Run, RunConfig, RunStatus


@pytest.mark.parametrize(
    ("rules", "end"),
    [
        ([], ": no faults found"),
        (["drc_rules_off"], ": no faults found, but the project hides some KiCad findings"),
        (["erc_excluded"], ": no faults found, but the project hides some KiCad findings"),
        (["parity_net_names"], ": no faults found"),
    ],
)
def test_the_result_says_when_the_project_hides_something(rules, end):
    notes = [
        Finding(id=r, rule=r, severity="info", title=r, detail="", origin="native") for r in rules
    ]
    run = Run(id="r", design_path="b.kicad_pcb", config=RunConfig(), created=0, findings=notes)
    run.status = RunStatus.passed
    assert headline(run).endswith(end)
