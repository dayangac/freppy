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
from freppy.features.order.gerber import read_gerber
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
    # Before KiCad 11 the report does not tell where the marker is, so every likely place is excluded.
    spots = [(5.6, 4), (5.6, 5), (5.6, 7), (9, 5), (5.45, 5), (5.75, 5), (5.6, 4.55)]
    text = path.read_text()
    excluded = []
    for v in shorts:
        ids = [i["uuid"] for i in v["items"]]
        told = [v["pos"]] if "pos" in v else []
        for x, y in [*spots, *((p["x"], p["y"]) for p in [*told, *(i["pos"] for i in v["items"])])]:
            for a, b in (ids, ids[::-1]):
                excluded.append([f"{v['type']}|{round(x * 1e6)}|{round(y * 1e6)}|{a}|{b}", ""])
    assert shorts and re.search(shorts[0]["items"][0]["uuid"], text)
    chosen = {"drc_exclusions": excluded, "meta": {"version": 2}}
    rules = {"board": {"design_settings": chosen}, "meta": {"version": 3}}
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
        told = [i["pos"] for i in v["items"]] + ([v["pos"]] if "pos" in v else [])
        for x, y in [(p["x"], p["y"]) for p in told] + [(9, 5), (5.6, 5)]:
            spot = f"{round(x * 1e6)}|{round(y * 1e6)}"
            pairs = ((a, b), (b, a))
            excluded += [[f"unconnected_items|{spot}|{p}|{q}", ""] for p, q in pairs]
    chosen = {"drc_exclusions": excluded, "meta": {"version": 2}}
    rules = {"board": {"design_settings": chosen}, "meta": {"version": 3}}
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


def test_openings_that_leave_the_pad_covered_are_a_stop(desk, tmp_path):
    path = save(tmp_path)
    text = re.sub(r"\(pad_to_mask_clearance [^)]*\)", "", path.read_text())
    path.write_text(text.replace("(setup", "(setup (pad_to_mask_clearance -0.39)", 1))
    found, order = entries(desk, tmp_path, path)
    assert found["proof"].state == "stop" and "solder mask covers" in found["proof"].detail
    assert "R1" in found["proof"].refs
    assert next(i for i in order.proof.layers if i.layer == "F.Mask").state == "fail"


def test_openings_a_little_smaller_than_the_pad_are_a_look(desk, tmp_path):
    path = save(tmp_path)
    text = re.sub(r"\(pad_to_mask_clearance [^)]*\)", "", path.read_text())
    path.write_text(text.replace("(setup", "(setup (pad_to_mask_clearance -0.08)", 1))
    found, _ = entries(desk, tmp_path, path)
    assert found["proof"].state == "fine"
    assert found["mask"].state == "look" and "R1" in found["mask"].refs


@pytest.mark.parametrize(("gap", "state"), [(0.0, "stop"), (0.01, "stop"), (0.08, "look")])
def test_copper_that_nearly_touches_is_named_without_a_maker(desk, tmp_path, gap, state):
    # The left edge of R1.2 lies at x = 5.2.
    near = Track(net="VIN", x1=4, y1=5, x2=5.2 - gap - 0.1, y2=5, width=0.2, layer="F.Cu")
    path = save(tmp_path, more=[near])
    path.with_suffix(".kicad_dru").write_text(
        "(version 1)\n(rule a (constraint clearance (min 0mm)))\n"
    )
    found, _ = entries(desk, tmp_path, path, "plain")
    assert found["close"].state == state
    assert {"VIN", "OUT"} <= set(found["close"].nets)


def test_a_normal_gap_says_nothing_without_a_maker(desk, tmp_path):
    assert "close" not in entries(desk, tmp_path, save(tmp_path), "plain")[0]


def test_two_outlines_are_named_and_a_cutout_is_not(desk, tmp_path):
    def loop(x0, y0, x1, y1):
        return (f'(gr_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width 0.05) (type solid)) '
                '(fill no) (layer "Edge.Cuts"))')  # fmt: skip

    path = save(tmp_path)
    text = path.read_text().rstrip()
    x, y = map(min, zip(*load(path).board.outline[0], strict=True))
    path.write_text(text[:-1] + loop(x + 40, y, x + 60, y + 10) + ")\n")
    found, _ = entries(desk, tmp_path, path)
    assert found["pieces"].state == "look" and "2 separate pieces" in found["pieces"].title
    path.write_text(text[:-1] + loop(x + 17, y + 8, x + 18.5, y + 10) + ")\n")
    assert "pieces" not in entries(desk, tmp_path, path)[0]


def test_a_value_that_only_the_schematic_has_is_a_look(desk, tmp_path):
    path = save(tmp_path)
    path.with_suffix(".kicad_sch").write_text(schematic((1, {}), (2, {})))
    found, _ = entries(desk, tmp_path, path, "plain")
    assert found["values"].state == "look" and found["values"].refs == ["R2"]
    assert "R2 (10k, on the board 1k)" in found["values"].detail


@pytest.mark.parametrize(("at", "maker"), [((13, 10.5), "plain"), ((13, 10.5), "pcbway")])
def test_text_in_copper_is_named_and_is_no_difference(desk, tmp_path, at, maker):
    path = save(tmp_path)
    found, order = entries(desk, tmp_path, written(path, *at), maker)
    assert found["proof"].state == "fine" and "F.Cu" in found["copper-text"].detail
    layer = next(i for i in order.proof.layers if i.layer == "F.Cu")
    assert layer.text and "without its text" in layer.reason


def test_text_in_copper_that_touches_a_track_is_a_stop(desk, tmp_path):
    found, _ = entries(desk, tmp_path, written(save(tmp_path), 10, 2), "plain")
    assert "text drawn in copper touches other copper" in found["proof"].detail


def written(path, x, y, words="AB"):
    text = path.read_text().rstrip()
    more = f"""(gr_text "{words}" (at {x} {y} 0) (layer "F.Cu")
      (effects (font (size 1 1) (thickness 0.2))))"""
    path.write_text(text[:-1] + more + ")\n")
    return path


LOOSE = "(version 1)\n(rule a (constraint clearance (min -1mm)))\n"


def line(x1, y1, x2, y2):
    return (
        f"(gr_line (start {x1} {y1}) (end {x2} {y2}) (stroke (width 0.3) (type solid)) "
        '(layer "F.Cu"))'
    )


@pytest.mark.parametrize("maker", ["plain", "jlcpcb"])
def test_text_in_copper_that_completes_a_short_is_a_stop(desk, tmp_path, maker):
    # Loose lines reach from VIN and from GND to the two ends of a dash of text.
    path = dash(desk, tmp_path, maker, 5.25, 11.5)
    text = path.read_text().rstrip()
    one = line(4, 10, 4, 11.5) + line(4, 11.5, 4.9, 11.5)
    path.write_text(text[:-1] + one + ")\n")
    found, _ = entries(desk, tmp_path, path, maker)
    assert "touching" not in found
    two = line(6.54, 10, 6.54, 11.5) + line(6.54, 11.5, 5.6, 11.5)
    path.write_text(text[:-1] + one + two + ")\n")
    found, _ = entries(desk, tmp_path, path, maker)
    assert found["touching"].state == "stop" and {"VIN", "GND"} <= set(found["touching"].nets)
    plain = re.sub(r"\(gr_text .*?thickness [\d.]+\)+", "", path.read_text(), flags=re.DOTALL)
    path.write_text(plain)
    assert "touching" not in entries(desk, tmp_path, path, maker)[0]


@pytest.mark.parametrize("maker", ["plain", "jlcpcb"])
def test_text_in_copper_right_beside_a_net_is_a_stop(desk, tmp_path, maker):
    # The VIN track at y = 2 is 0.3 mm wide and the dash 0.2 mm high, so 0.02 mm stay free.
    path = dash(desk, tmp_path, maker, 10, 2 - 0.15 - 0.1 - 0.02)
    found, _ = entries(desk, tmp_path, path, maker)
    assert "0.020 mm" in found["proof"].detail and found["proof"].state == "stop"


def dash(desk, tmp_path, maker, x, y):
    """The small board with loose rules and a dash of text whose middle lies at x, y."""
    path = written(save(tmp_path), 10, 0, "-")
    path.with_suffix(".kicad_dru").write_text(LOOSE)
    x0, y0, x1, y1 = drawn(desk, tmp_path, path, maker)[0].box
    place = f"(at {10 + x - (x0 + x1) / 2} {y - (y0 + y1) / 2} 0)"
    path.write_text(path.read_text().replace("(at 10 0 0)", place))
    return path


def drawn(desk, tmp_path, path, maker):
    """The pieces of text in the copper file of the top."""
    origin = of_file(Engine(tmp_path), path, load(path))
    order = desk.order(origin, get_maker(maker))
    file = next(i.file for i in order.proof.layers if i.layer == "F.Cu")
    gerber = read_gerber(next(desk.folder.glob(f"*/{maker}-*/{file}")).read_text())
    return [gerber.blobs[i] for i in gerber.idle]
