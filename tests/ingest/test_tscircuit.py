import json

import pytest

from freppy.ingest import IngestError, load, native_checks


def test_parts(circuit):
    design = load(circuit)
    assert (design.name, design.format) == ("divider", "tscircuit")
    chip = design.part("U1")
    assert (chip.mpn, chip.datasheet) == ("AP2112K-3.3", "https://example.com/ap2112.pdf")
    assert chip.fields["jlcpcb"] == "C51118"
    assert [(p.number, p.name, p.etype) for p in chip.pins] == [
        ("1", "VIN", "power_in"),
        ("2", "GND", "unspecified"),
        ("3", "NC", "no_connect"),
    ]
    assert [design.part(r).value for r in ("R1", "C1")] == ["4.7kΩ", "100nF"]


def test_nets(circuit):
    design = load(circuit)
    assert {n.name: {(x.ref, x.pin) for x in n.nodes} for n in design.nets} == {
        "GND": {("U1", "2"), ("C1", "2")},
        "SENSE": {("R1", "2"), ("C1", "1")},
        "Net-(R1-pin1)": {("U1", "1"), ("R1", "1")},
    }
    assert design.part("U1").pin("3").net is None


def test_board_flips_y_and_uses_kicad_layer_names(circuit):
    design = load(circuit)
    board = design.board
    assert design.part("U1").placement.model_dump() == {
        "x": 2, "y": -3, "rotation": 90, "side": "bottom",
    }  # fmt: skip
    assert board.layers == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert sorted(board.outline[0]) == [(-10, -5), (-10, 5), (10, -5), (10, 5)]
    smt, plated, hole = board.pads
    assert (smt.number, smt.net, smt.y, smt.rotation) == ("1", "Net-(R1-pin1)", -3, 45)
    assert (plated.number, plated.shape, plated.drill) == ("B12", "oval", 0.8)
    assert (plated.drill_height, plated.corner, plated.plated) == (1.4, 0.6, True)
    assert (hole.layers, hole.drill, hole.ref, hole.plated) == ([], 3, "", False)
    assert [(t.layer, t.net) for t in board.tracks] == [
        ("F.Cu", "Net-(R1-pin1)"),
        ("B.Cu", "Net-(R1-pin1)"),
    ]
    assert [(v.net, v.layers) for v in board.vias] == [("Net-(R1-pin1)", board.layers)]
    zone = board.zones[0]
    assert (zone.net, zone.layers) == ("GND", ["In1.Cu"])
    assert {p[1] for p in zone.polygon} == {-1, -3}
    assert zone.filled == {"In1.Cu": [zone.polygon]}


def test_only_error_elements_become_findings(circuit):
    found = {f.rule: f for f in native_checks(circuit)}
    assert set(found) == {"pcb_port_not_connected_error", "pcb_trace_error"}
    port = found["pcb_port_not_connected_error"].locations
    assert ("U1", "1") in {(loc.ref, loc.pin) for loc in port}
    trace = found["pcb_trace_error"].locations[0]
    assert (trace.net, trace.x, trace.y) == ("Net-(R1-pin1)", 1, -2)
    assert [f.id for f in native_checks(circuit)] == [f.id for f in native_checks(circuit)]


def test_same_name_in_unconnected_subcircuits_stays_apart(tmp_path):
    elements = []
    for i in (0, 1):
        elements += [
            {"type": "source_component", "source_component_id": f"c{i}", "name": "R1"},
            {"type": "source_port", "source_port_id": f"p{i}", "source_component_id": f"c{i}",
             "name": "pin1", "pin_number": 1},
            {"type": "source_net", "source_net_id": f"n{i}", "name": "VCC"},
            {"type": "source_trace", "source_trace_id": f"t{i}",
             "connected_source_port_ids": [f"p{i}"], "connected_source_net_ids": [f"n{i}"]},
        ]  # fmt: skip
    path = tmp_path / "circuit.json"
    path.write_text(json.dumps({"circuitJson": elements}))
    design = load(path)
    assert [(p.ref, p.pins[0].net) for p in design.parts] == [("R1", "VCC"), ("R1_2", "VCC#2")]
    assert design.board is None


@pytest.mark.parametrize(
    "text", ["nope", "{}", "[]", '[{"type": "other"}]', '[{"type": "source_net", "name": "A"}]']
)
def test_other_json_raises(tmp_path, text):
    path = tmp_path / "circuit.json"
    path.write_text(text)
    with pytest.raises(IngestError):
        load(path)


def test_keepouts_and_no_connect_pins(circuit, tmp_path):
    area = {"type": "pcb_keepout", "shape": "rect", "center": {"x": 1, "y": 1}, "width": 2,
            "height": 2, "layers": ["top"]}  # fmt: skip
    soft = area | {"allow_traces": True}
    path = tmp_path / "k.circuit.json"
    path.write_text(json.dumps(json.loads(circuit.read_text()) + [area, soft]))
    design = load(path)
    kept = [z for z in design.board.zones if z.keepout]
    assert [(z.net, z.layers) for z in kept] == [(None, ["F.Cu"])]
    assert {p[1] for p in kept[0].polygon} == {0, -2}
    assert [p.no_connect for p in design.part("U1").pins] == [False, False, True]
