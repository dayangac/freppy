import json

import pytest

from freppy.machine import UnknownMachineError, get_machine, list_machines, with_layers

BUILT_IN = {
    "fiber-laser", "generic-fab", "generic-fab-4layer", "jlcpcb-2layer", "jlcpcb-4layer", "mill-1-64",
    "oshpark-2layer", "oshpark-4layer", "pcbway-2layer", "pcbway-4layer",
}  # fmt: skip


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("FREPPY_MACHINES", str(tmp_path))
    return tmp_path


def profile(**changes):
    return json.dumps(
        {"name": "mine", "kind": "fab", "max_layers": 2, "min_track": 0.3, "min_gap": 0.3,
         "min_drill": 0.5} | changes
    )  # fmt: skip


def test_ships_the_named_profiles():
    assert {m.name for m in list_machines()} == BUILT_IN


def test_every_profile_cites_a_page_and_the_day_it_was_read():
    for machine in list_machines():
        assert machine.source.source.startswith("https://")
        assert "read 2026-12-29" in machine.source.quote


def test_generic_fab_is_at_least_as_strict_as_every_fab():
    generic = get_machine("generic-fab")
    for m in list_machines():
        if m.kind != "fab":
            continue
        for name in ("min_track", "min_gap", "min_drill", "min_annular", "edge_clearance",
                     "min_hole_gap", "min_text", "min_text_width"):
            assert getattr(generic, name) >= (getattr(m, name) or 0), (m.name, name)
        assert generic.min_via_annular >= (m.min_via_annular or m.min_annular)
        small, large = sorted(generic.max_size), sorted(m.max_size)
        assert small[0] <= large[0] and small[1] <= large[1]


def test_limits_the_makers_publish():
    found = {m.name: (m.min_hole_gap, m.min_text, m.min_text_width) for m in list_machines()}
    assert found == {
        "fiber-laser": (None, None, None),
        "generic-fab": (0.254, 1.0, 0.15),
        "generic-fab-4layer": (0.254, 1.0, 0.15),
        "jlcpcb-2layer": (0.2, 1.0, 0.15),
        "jlcpcb-4layer": (0.2, 1.0, 0.15),
        "mill-1-64": (None, None, None),
        "oshpark-2layer": (0.127, None, 0.127),
        "oshpark-4layer": (0.254, None, 0.127),
        "pcbway-2layer": (None, 0.8, 0.15),
        "pcbway-4layer": (0.1778, 0.8, 0.15),
    }


def test_user_profile_is_listed_and_can_replace_a_built_in(folder):
    (folder / "a.json").write_text(profile())
    (folder / "b.json").write_text(profile(name="generic-fab"))
    assert get_machine("mine").min_track == 0.3
    assert get_machine("generic-fab").min_track == 0.3
    assert len(list_machines()) == len(BUILT_IN) + 1


def test_profile_from_a_path(tmp_path):
    path = tmp_path / "x.json"
    path.write_text(profile(name="elsewhere"))
    assert get_machine(str(path)).name == "elsewhere"


@pytest.mark.parametrize(
    "text",
    ["{", profile(min_gap=0), profile(min_track=-1), profile(extra=1), profile(max_layers=0),
     profile(tool_diameter=0), profile(max_size=[0, 5]), profile(min_annular=-0.1),
     profile(min_hole_gap=-1), profile(min_text=-1), profile(min_text_width=-1)],
)  # fmt: skip
def test_bad_profile_is_skipped_in_the_list_and_refused_by_path(folder, text):
    path = folder / "bad.json"
    path.write_text(text)
    assert {m.name for m in list_machines()} == BUILT_IN
    with pytest.raises(ValueError, match="bad.json"):
        get_machine(str(path))


def test_unknown_name_lists_what_exists():
    with pytest.raises(UnknownMachineError, match="generic-fab"):
        get_machine("nope")


def test_generic_four_layers_is_as_strict_as_every_four_layer_fab():
    generic = get_machine("generic-fab-4layer")
    for m in list_machines():
        if m.max_layers == 4:
            for name in ("min_track", "min_gap", "min_drill", "min_annular", "edge_clearance",
                         "min_hole_gap", "min_text", "min_text_width"):
                assert getattr(generic, name) >= (getattr(m, name) or 0), (m.name, name)


@pytest.mark.parametrize(
    ("name", "layers", "found"),
    [
        ("jlcpcb-2layer", 4, "jlcpcb-4layer"), ("jlcpcb-4layer", 2, "jlcpcb-2layer"),
        ("generic-fab", 4, "generic-fab-4layer"), ("generic-fab-4layer", 2, "generic-fab"),
        ("oshpark-2layer", 2, "oshpark-2layer"), ("mill-1-64", 1, "mill-1-64"),
    ],
)  # fmt: skip
def test_the_layer_count_picks_the_rules_of_the_same_maker(name, layers, found):
    machine = with_layers(get_machine(name), layers)
    assert machine == get_machine(found)


def test_one_layer_keeps_the_two_layer_rules_without_plated_holes():
    for name in ("jlcpcb-2layer", "jlcpcb-4layer"):
        one = with_layers(get_machine(name), 1)
        assert (one.max_layers, one.plated_holes, one.min_track) == (1, False, 0.1)


@pytest.mark.parametrize(("name", "layers"), [("jlcpcb-2layer", 3), ("jlcpcb-2layer", 6)])
def test_a_layer_count_nobody_offers_is_refused(name, layers):
    with pytest.raises(ValueError, match="layers"):
        with_layers(get_machine(name), layers)


def test_a_maker_without_four_layers_is_refused(folder):
    (folder / "mine.json").write_text(profile())
    with pytest.raises(ValueError, match="mine offers no board with 4"):
        with_layers(get_machine("mine"), 4)
