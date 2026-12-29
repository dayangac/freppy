import json

import pytest

from freppy.features.ci.rules import loosened
from freppy.features.diff.settings import read_settings


def project(severities=None, limits=None, hidden=(), erc=None, nets=None):
    design = {"rule_severities": severities or {}, "rules": limits or {}}
    design["drc_exclusions"] = list(hidden)
    return {"board": {"design_settings": design}, "erc": erc or {}, "net_settings": nets or {}}


@pytest.fixture
def weaker(tmp_path):
    def ask(old, new, rules_old="", rules_new=""):
        sides = []
        for name, data, rules in (("a", old, rules_old), ("b", new, rules_new)):
            path = tmp_path / f"{name}.kicad_pro"
            path.write_text(json.dumps(data))
            path.with_suffix(".kicad_dru").write_text(f"(version 1)\n{rules}")
            settings, notes = read_settings(path)
            assert not notes
            sides.append(settings)
        return [x.title for x in loosened(*sides)]

    return ask


def classes(clearance=0.5, patterns=(("HV*", "HV"),)):
    return {
        "classes": [{"name": "Default", "clearance": 0.2}, {"name": "HV", "clearance": clearance}],
        "netclass_patterns": [{"pattern": p, "netclass": c} for p, c in patterns],
    }


PINS = [[0] * 12 for _ in range(12)]
PAIRS = [
    (project({"clearance": "warning"}), project({"clearance": "error"})),
    (project({"clearance": "ignore"}), project()),
    (project({"silk_overlap": "ignore"}), project()),
    (project(limits={"min_hole_to_hole": 0.1}), project()),
    (project(limits={"min_track_width": 0.1}), project(limits={"min_track_width": 0.2})),
    (project(hidden=[["clearance|1|2|a|b", "fine"]]), project()),
    (project(erc={"erc_exclusions": ["pin_to_pin|1|2|a|b"]}), project()),
    (project(erc={"rule_severities": {"pin_not_driven": "ignore"}}), project()),
    (project(nets=classes(0.3)), project(nets=classes())),
    (project(nets=classes(patterns=())), project(nets=classes())),
]


@pytest.mark.parametrize(("loose", "tight"), PAIRS)
def test_only_loosening_counts(weaker, loose, tight):
    assert len(weaker(tight, loose)) == 1
    assert weaker(loose, tight) == []
    assert weaker(loose, loose) == []


def test_the_pin_conflict_map(weaker):
    loose = project(erc={"pin_map": PINS})
    assert "Pins output with output: error, now ok" in weaker(project(), loose)
    assert weaker(loose, project()) == []


HV = "(rule hv (condition \"A.NetClass == 'HV'\") {})"
WIDE = HV.format("(constraint clearance (min 1mm))")
RULES = [
    (HV.format("(constraint clearance (min 0.5mm))"), WIDE),
    (HV.format("(constraint clearance (min 1mm)) (severity warning)"), WIDE),
    ("(rule off (constraint clearance (min 0mm)))", ""),
    ("(rule off (constraint clearance (min 5mm)) (severity ignore))", ""),
    ("(rule thin (constraint hole_to_hole (min 5mil)))", ""),
    ("", WIDE),
    ("", "(rule no (constraint disallow via))"),
    (WIDE + "(rule len (constraint length (max 90mm)))", WIDE + "(rule len (constraint length (max 50mm)))"),
    (WIDE + "(rule hv (constraint clearance (min 0.1mm)))", WIDE),
]  # fmt: skip


@pytest.mark.parametrize(("loose", "tight"), RULES)
def test_custom_rules(weaker, loose, tight):
    same = project()
    assert len(weaker(same, same, tight, loose)) == 1
    assert weaker(same, same, loose, tight) == []
    assert weaker(same, same, loose, loose) == []


def test_a_new_name_of_a_custom_rule_does_not_count(weaker):
    assert weaker(project(), project(), WIDE, WIDE.replace("rule hv", "rule high")) == []


def test_another_order_counts(weaker):
    other = "(rule b (constraint clearance (min 2mm)))"
    assert len(weaker(project(), project(), WIDE + other, other + WIDE)) == 1
