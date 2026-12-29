import json

import pytest

from freppy.machine import UnknownMachineError, get_machine, list_machines

BUILT_IN = {
    "fiber-laser", "generic-fab", "jlcpcb-2layer", "jlcpcb-4layer", "mill-1-64",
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
        for name in ("min_track", "min_gap", "min_drill", "min_annular", "edge_clearance"):
            assert getattr(generic, name) >= getattr(m, name), (m.name, name)
        assert generic.min_via_annular >= (m.min_via_annular or m.min_annular)
        small, large = sorted(generic.max_size), sorted(m.max_size)
        assert small[0] <= large[0] and small[1] <= large[1]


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
     profile(tool_diameter=0), profile(max_size=[0, 5]), profile(min_annular=-0.1)],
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
