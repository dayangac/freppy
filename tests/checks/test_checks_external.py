import copy

import pytest

from freppy.checks.external import from_kicad_happy

LED = {
    "detector": "validate_led_resistors",
    "rule_id": "LR-001",
    "category": "component_integrity",
    "summary": "LED D1: no current-limiting resistor found",
    "description": "LED D1 has no series resistor.",
    "components": ["D1"],
    "nets": ["__unnamed_1", "+5V"],
    "pins": [],
    "severity": "error",
    "confidence": "heuristic",
    "evidence_source": "topology",
    "recommendation": "Add a resistor.",
    "fix_params": {"type": "add_component", "components": []},
    "finding_id": "schematic:LR-001:d1",
}


def convert(*items, **changes):
    items = items or ({**LED, **changes},)
    return from_kicad_happy({"analyzer_type": "schematic", "findings": list(items)})


def test_converts_a_finding():
    (found,) = convert()
    assert found.rule == "kicad-happy/LR-001"
    assert found.severity == "error"
    assert [(x.ref, x.net) for x in found.locations] == [("D1", None), (None, "+5V")]
    assert "Add a resistor." in found.detail
    assert found.evidence[0].source == "kicad-happy"
    assert found.fix is None
    assert found.origin == "external"


@pytest.mark.parametrize(
    "pin", [{"ref": "U1", "pin": 5}, {"component": "U1", "pin_number": "5"}, "U1.5"]
)
def test_pin_shapes(pin):
    (found,) = convert(pins=[pin, "#PWR01.1"], components=["U1"], nets=[])
    assert [(x.ref, x.pin) for x in found.locations] == [("U1", "5")]


@pytest.mark.parametrize(
    ("given", "want"),
    [("CRITICAL", "error"), ("high", "error"), ("MEDIUM", "warning"), ("odd", "info")],
)
def test_older_severity_names(given, want):
    assert convert(severity=given)[0].severity == want


def test_inventory_notes_and_suppressed_entries_are_dropped():
    assert convert(severity="info", recommendation="") == []
    assert convert(severity="info", components=[], nets=[]) == []
    assert convert(suppressed=True) == []


def test_paperwork_is_not_an_error():
    assert convert(category="sourcing")[0].severity == "info"


def test_ids_are_stable_and_unique():
    second = {**LED, "finding_id": "schematic:LR-001:d1#1", "components": ["D2"]}
    ids = [f.id for f in convert(LED, second)]
    assert len(set(ids)) == 2
    assert ids == [f.id for f in convert(LED, second)]
    bare = {k: v for k, v in LED.items() if k != "finding_id"}
    assert convert(bare)[0].id == convert(copy.deepcopy(bare))[0].id


@pytest.mark.parametrize(
    "report", [{}, {"findings": None}, {"findings": [None, 3, {}, {"summary": 4}]}, [], None]
)
def test_malformed_reports(report):
    assert from_kicad_happy(report) == []


def test_wrong_field_types_do_not_raise():
    assert len(convert(pins="U1", nets={"a": 1}, components=[None, "D1"], severity=None)) == 1
