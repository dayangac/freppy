import pytest

from freppy.export.source import read_footprint
from freppy.export.spans import parse_spans
from freppy.ingest import IngestError
from freppy.ingest.kicad_board import parse_board
from freppy.ingest.kicad_schematic import parse_netlist
from freppy.ingest.sexpr import parse
from freppy.parts.kicad import parse_footprint

BOARD = """(kicad_pcb (version 20261031) (generator "pcbnew") (generator_version "11.0")
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (footprint "R:R_0805" (layer "{layer}") (uuid "a")
    {place}
    (property "Reference" "R1" (at 0 -1.6 90) (layer "F.SilkS"))
    (pad "1" smd rect (at 1 0 90) (size 1 1.4) (layers "F.Cu") (net "A"))))
"""
OLD = "(at 20 10 90)"
NEW = "(transform (translate 20 10) (rotate 90) (scale 1 1))"


def read(place, layer="F.Cu"):
    board, parts, _ = parse_board(BOARD.format(place=place, layer=layer))
    pad = board.pads[0]
    where = parts[0].placement
    return (where.x, where.y, where.rotation, where.side), (round(pad.x, 6), round(pad.y, 6)), pad.net


@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu"])
def test_a_part_of_a_kicad_11_board_stands_where_it_stood_before(layer):
    assert read(NEW, layer) == read(OLD, layer)
    assert read(NEW)[0] == (20, 10, 90, "top")


def test_a_transform_without_turn_or_scale_is_read():
    assert read("(transform (translate 3 4))")[0] == (3, 4, 0, "top")


def test_a_scaled_part_is_refused_and_not_read_at_the_wrong_size():
    with pytest.raises(IngestError, match="scaled"):
        read("(transform (translate 20 10) (rotate 90) (scale 2 1))")


def test_the_writer_sees_the_same_place_and_the_old_text():
    text = BOARD.format(place=NEW, layer="F.Cu")
    part = next(i for i in parse_spans(text) if isinstance(i, list) and i[0] == "footprint")
    at = next(i for i in part if isinstance(i, list) and i[0] == "at")
    assert [float(v) for v in at[1:]] == [20, 10, 90]
    assert text[at.start : at.end] == NEW


NETLIST = """<export><design><tool>Eeschema {tool}</tool></design><components>
  <comp ref="U1"><value>MCU</value></comp><comp ref="J1"><value>Plug</value></comp></components>
  <nets><net code="1" name="A"><node ref="U1" pin="5" pinfunction="{sda}" pintype="input"/>
    <node ref="J1" pin="1" pinfunction="{plug}" pintype="passive"/></net></nets></export>"""


@pytest.mark.parametrize(
    ("tool", "sda", "plug"),
    [("9.0.7", "SDA", "Pin_1"), ("10.0.1", "SDA_5", "Pin_1_1"), ("11.0.0-rc1", "SDA_5", "Pin_1_1")],
)
def test_the_number_that_kicad_joins_to_a_pin_name_is_taken_off(tool, sda, plug):
    parts = parse_netlist(NETLIST.format(tool=tool, sda=sda, plug=plug))
    assert {p.ref: p.pins[0].name for p in parts} == {"U1": "SDA", "J1": "Pin_1"}


def test_a_name_of_kicad_9_that_ends_with_its_number_is_kept():
    parts = parse_netlist(NETLIST.format(tool="9.0.7", sda="GPIO_5", plug="Pin_1"))
    assert {p.ref: p.pins[0].name for p in parts} == {"U1": "GPIO_5", "J1": "Pin_1"}


@pytest.mark.parametrize(
    ("version", "names", "expected"),
    [
        (20241229, ("SDA_1", "GND_2"), ["SDA_1", "GND_2"]),
        (20260206, ("SDA_1", "GND_2"), ["SDA", "GND"]),
        (20261031, ("Pin_1", "Pin_2"), ["Pin_1", "Pin_2"]),
        (20261031, ("Pin_1_1", "Pin_2_2"), ["Pin_1", "Pin_2"]),
        (20261031, ("SDA_1", "GND"), ["SDA_1", "GND"]),
    ],
)
def test_pin_names_in_a_board_file(version, names, expected):
    pads = "".join(
        f'(pad "{i}" smd rect (at {i} 0) (size 1 1) (layers "F.Cu") (pinfunction "{name}"))'
        for i, name in enumerate(names, 1)
    )
    text = f"""(kicad_pcb (version {version}) (layers (0 "F.Cu" signal) (2 "B.Cu" signal))
      (footprint "a:b" (layer "F.Cu") (at 5 5) (property "Reference" "U1" (at 0 0)) {pads}))"""
    _, parts, _ = parse_board(text)
    assert [p.name for p in parts[0].pins] == expected


def test_a_footprint_file_that_kicad_11_saved_is_unpacked():
    inner = """(footprint "R" (layer "F.Cu") (descr "a resistor")
      (pad "1" smd rect (at 1 2) (size 1 1) (layers "F.Cu")))"""
    old = inner.replace('"R" ', '"R" (version 20241229) (generator "pcbnew") ', 1)
    new = f'(kicad_footprint_lib (version 20261031) (generator "kicad_footprint_editor") {inner})'
    assert parse_footprint(new, "R", "t").model_dump() == parse_footprint(old, "R", "t").model_dump()
    assert parse_footprint(new, "R", "t").pads[0].x == 1


def test_a_footprint_library_with_two_parts_is_not_guessed():
    two = '(kicad_footprint_lib (version 20261031) (footprint "A") (footprint "B"))'
    with pytest.raises(IngestError, match="2 footprints"):
        parse(two)


def test_the_writer_reads_such_a_file_too(tmp_path):
    path = tmp_path / "R.kicad_mod"
    path.write_text(
        '(kicad_footprint_lib (version 20261031) (generator "kicad_footprint_editor")\\n'
        '(footprint "R" (layer "F.Cu") (duplicate_pad_numbers_are_jumpers no) (attr smd)))'
    )
    tree = read_footprint(path)
    assert tree[:2] == ["footprint", "R"]
    assert [x[0] for x in tree[2:]] == ["version", "layer", "attr"]
