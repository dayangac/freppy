from __future__ import annotations

import json
import re
import shutil

import pytest

from freppy.author.copper import WIRE_LINK
from freppy.engine import Engine
from freppy.engine.drc import export
from freppy.engine.modules import Modules
from freppy.features.order.board import of_file
from freppy.features.order.makers import get_maker
from freppy.ingest import load, run_kicad_cli
from freppy.models import Part, Pin, Placement, Track

from .conftest import hole, small_board

pytestmark = pytest.mark.skipif(not Modules().kicad(), reason="KiCad is not installed")

BRIDGE = Track(net="VIN", x1=4, y1=5, x2=5.6, y2=5, width=0.3, layer="F.Cu")


def save(folder, tracks=None, more=(), **settings):
    """The small board as a KiCad file, with `settings` in its project."""
    modules = Modules()
    design = small_board()
    tracks = [*(design.board.tracks if tracks is None else tracks), *more]
    board = design.board.model_copy(update={"tracks": tracks, "zones": []})
    path = folder / "made" / "b.kicad_pcb"
    export(modules, design.model_copy(update={"board": board}), path,
           modules.get_machine("generic-fab"))  # fmt: skip
    rules = {"board": {"design_settings": settings}, "meta": {"version": 3}}
    path.with_suffix(".kicad_pro").write_text(json.dumps(rules))
    path.with_suffix(".kicad_dru").unlink(missing_ok=True)
    return path


def entries(desk, tmp_path, path, maker="jlcpcb"):
    order = desk.order(of_file(Engine(tmp_path), path, load(path)), get_maker(maker))
    return {e.id: e for e in order.entries}, order


def test_a_sound_board_has_no_stop(desk, tmp_path):
    found, order = entries(desk, tmp_path, save(tmp_path), "plain")
    assert not order.stops
    assert found["unrouted"].title == "Every net is routed" and "excluded" not in found


def test_a_muted_rule_does_not_hide_open_nets(desk, tmp_path):
    path = save(tmp_path, [], rule_severities={"unconnected_items": "ignore"})
    before = path.with_suffix(".kicad_pro").read_bytes()
    found, _ = entries(desk, tmp_path, path)
    assert found["unrouted"].state == "stop" and "GND" in found["unrouted"].nets
    assert path.with_suffix(".kicad_pro").read_bytes() == before


def test_muted_rules_do_not_hide_a_short(desk, tmp_path):
    quiet = dict.fromkeys(("shorting_items", "clearance", "tracks_crossing"), "ignore")
    path = save(tmp_path, more=[BRIDGE], rule_severities=quiet)
    found, _ = entries(desk, tmp_path, path, "plain")
    assert found["drc"].state == "stop"


def test_a_rules_file_does_not_hide_a_short(desk, tmp_path):
    path = save(tmp_path, more=[BRIDGE])
    path.with_suffix(".kicad_dru").write_text(
        "(version 1)\n(rule quiet (severity ignore) (constraint clearance (min 0mm)))\n"
    )
    found, _ = entries(desk, tmp_path, path, "plain")
    assert found["touching"].state == "stop" and {"OUT", "VIN"} <= set(found["touching"].nets)


def test_other_muted_rules_are_named(desk, tmp_path):
    path = save(tmp_path, rule_severities={"solder_mask_bridge": "ignore"})
    found, order = entries(desk, tmp_path, path, "plain")
    assert not order.stops and "solder mask bridge" in found["muted"].detail


def test_what_the_user_excluded_is_shown(desk, tmp_path):
    path = save(tmp_path, more=[BRIDGE])
    report = json.loads(
        run_kicad_cli(["pcb", "drc", "--format", "json"], path, tmp_path / "o.json").read_text()
    )
    shorts = [v for v in report["violations"] if v["severity"] == "error"]
    # The report does not tell where KiCad puts its marker, so every likely place is excluded.
    spots = [(5.6, 4), (5.6, 5), (5.6, 7), (9, 5), (5.45, 5), (5.75, 5), (5.6, 4.55)]
    text = path.read_text()
    excluded = []
    for v in shorts:
        ids = [i["uuid"] for i in v["items"]]
        for x, y in [*spots, *((i["pos"]["x"], i["pos"]["y"]) for i in v["items"])]:
            for a, b in (ids, ids[::-1]):
                excluded.append(f"{v['type']}|{round(x * 1e6)}|{round(y * 1e6)}|{a}|{b}")
    assert shorts and re.search(shorts[0]["items"][0]["uuid"], text)
    rules = {"board": {"design_settings": {"drc_exclusions": excluded}}, "meta": {"version": 3}}
    path.with_suffix(".kicad_pro").write_text(json.dumps(rules))
    found, _ = entries(desk, tmp_path, path, "plain")
    assert found["excluded"].state == "look"
    assert found["excluded"].title.startswith("You excluded this in KiCad")
    assert (
        "short" in found["excluded"].detail.lower() or "cross" in found["excluded"].detail.lower()
    )


def test_an_open_net_that_the_user_excluded_is_a_look(desk, tmp_path):
    whole = small_board().board.tracks
    path = save(tmp_path, [t for t in whole if (t.x1, t.y1, t.x2, t.y2) != (5.6, 5, 9, 5)])
    found, _ = entries(desk, tmp_path, path, "plain")
    assert found["unrouted"].state == "stop" and found["unrouted"].nets == ["OUT"]
    report = json.loads(
        run_kicad_cli(["pcb", "drc", "--format", "json"], path, tmp_path / "o.json").read_text()
    )
    excluded = []
    for v in report["unconnected_items"]:
        a, b = (i["uuid"] for i in v["items"])
        for x, y in [(i["pos"]["x"], i["pos"]["y"]) for i in v["items"]] + [(9, 5), (5.6, 5)]:
            spot = f"{round(x * 1e6)}|{round(y * 1e6)}"
            excluded += [f"unconnected_items|{spot}|{a}|{b}", f"unconnected_items|{spot}|{b}|{a}"]
    rules = {"board": {"design_settings": {"drc_exclusions": excluded}}, "meta": {"version": 3}}
    path.with_suffix(".kicad_pro").write_text(json.dumps(rules))
    found, order = entries(desk, tmp_path, path, "plain")
    assert not order.stops and found["unrouted"].title == "Every other net is routed"
    assert "Missing connection" in found["excluded"].detail


NETLIST_PART = """
  (symbol (lib_id "x:R") (at {x} 50 0) (unit 1) (exclude_from_sim no) (in_bom {bom})
    (on_board {board}) (dnp {dnp}) (uuid "00000000-0000-4000-8000-00000000000{n}")
    (property "Reference" "R{n}" (at {x} 45 0)) (property "Value" "10k" (at {x} 47 0))
    (property "Footprint" "" (at {x} 50 0))
    (instances (project "b" (path "/00000000-0000-4000-8000-000000000099"
      (reference "R{n}") (unit 1)))))"""


def schematic(*parts):
    drawn = "".join(
        NETLIST_PART.format(**({"n": n, "x": 40 + 20 * n, "bom": "yes", "board": "yes",
                                "dnp": "no"} | more)) for n, more in parts)  # fmt: skip
    return f"""(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0")
  (uuid "00000000-0000-4000-8000-000000000099") (paper "A4")
  (lib_symbols (symbol "x:R" (exclude_from_sim no) (in_bom yes) (on_board yes)
    (property "Reference" "R" (at 0 0 0)) (property "Value" "R" (at 0 0 0))
    (symbol "R_1_1" (pin passive line (at 0 3 270) (length 1) (name "~") (number "1"))
      (pin passive line (at 0 -3 90) (length 1) (name "~") (number "2")))))
  {drawn}
  (sheet_instances (path "/" (page "1"))))"""


def test_parts_of_the_schematic_that_the_board_lacks(desk, tmp_path):
    path = save(tmp_path)
    path.with_suffix(".kicad_sch").write_text(
        schematic((1, {}), (5, {}), (6, {"dnp": "yes"}), (7, {"board": "no"}))
    )
    found, order = entries(desk, tmp_path, path, "plain")
    assert found["missing"].state == "stop" and found["missing"].refs == ["R5"]
    assert found["missing"] in order.stops


def test_a_complete_board_lacks_no_part(desk, tmp_path):
    path = save(tmp_path)
    path.with_suffix(".kicad_sch").write_text(schematic((1, {}), (2, {})))
    found, _ = entries(desk, tmp_path, path, "plain")
    assert "missing" not in found
    shutil.rmtree(path.parent)


def test_a_saved_one_layer_board_with_a_wire_link_is_whole(desk, tmp_path):
    design = small_board(1)
    # The link takes the place of the track between R1 and R2.
    tracks = [t for t in design.board.tracks if (t.x1, t.y1, t.x2, t.y2) != (5.6, 5, 9, 5)]
    ends = [(5.6, 6.5), (9, 6.5)]
    tracks += [Track(net="OUT", x1=x, y1=5, x2=x, y2=y, width=0.3, layer="F.Cu") for x, y in ends]
    pads = [
        hole("W1", str(n), "OUT", x, y, 0.8, layers=["F.Cu"]) for n, (x, y) in enumerate(ends, 1)
    ]
    link = Part(ref="W1", value=WIRE_LINK, joined=[["1", "2"]], placement=Placement(x=7.3, y=6.5),
                pins=[Pin(number=p.number, net="OUT") for p in pads])  # fmt: skip
    board = design.board.model_copy(
        update={"tracks": tracks, "zones": [], "pads": [*design.board.pads, *pads]}
    )
    design = design.model_copy(update={"board": board, "parts": [*design.parts, link]})
    path = tmp_path / "made" / "b.kicad_pcb"
    export(Modules(), design, path, Modules().get_machine("generic-fab"))
    found, order = entries(desk, tmp_path, path)
    assert found["unrouted"].state == "fine" and found["proof"].state == "fine"
    assert order.layers == ["F.Cu"] and found["links"].refs == ["W1"]
