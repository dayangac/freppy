import shutil

from freppy.ingest import load
from freppy.ingest.kicad_schematic import parse_netlist
from freppy.ingest.symbols import read_alternates


def _pin(number, *names):
    listed = "".join(f'(alternate "{n}" input line)' for n in names)
    return f'(pin bidirectional line (at 0 0 0) (name "P") (number "{number}") {listed})'


def _sheet(folder, symbols, placed):
    path = folder / "a.kicad_sch"
    path.write_text(f"(kicad_sch (lib_symbols {symbols}) {placed})")
    return read_alternates([path])


def test_units_and_repeated_pins_are_joined_in_file_order(tmp_path):
    symbols = f"""(symbol "L:M"
      (symbol "M_1_1" {_pin("1", "TX", "SCL", "TX")} {_pin("2")})
      (symbol "M_2_1" {_pin("1", "ADC", "SCL", "A{slash}B")} {_pin("7", "RX")}))"""
    found = _sheet(tmp_path, symbols, '(symbol (lib_id "L:M") (uuid "u1"))')
    assert found == {"u1": {"1": ["TX", "SCL", "ADC", "A/B"], "7": ["RX"]}}


def test_extended_and_locally_changed_symbols(tmp_path):
    symbols = f"""(symbol "L:Child" (extends "Base"))
      (symbol "L:Base" (symbol "Base_1_1" {_pin("1", "TX")}))
      (symbol "Base_1" (symbol "Base_1_1_1" {_pin("1", "RX")}))
      (symbol "L:Loop" (extends "Loop"))"""
    placed = """(symbol (lib_id "L:Child") (uuid "u1"))
      (symbol (lib_name "Base_1") (lib_id "L:Base") (uuid "u2"))
      (symbol (lib_id "L:Loop") (uuid "u3")) (symbol (lib_id "L:Gone") (uuid "u4"))"""
    assert _sheet(tmp_path, symbols, placed) == {"u1": {"1": ["TX"]}, "u2": {"1": ["RX"]}}


def test_load_fills_alternates_and_takes_the_selected_one_as_name(tiny, tmp_path):
    copy = tmp_path / "tiny"
    shutil.copytree(tiny, copy)
    sheet = copy / "tiny.kicad_sch"
    text = sheet.read_text()
    for number in ("2", "6"):
        end = f'(number "{number}" (effects (font (size 1.27 1.27))))'
        text = text.replace(end, f'{end} (alternate "SDA" bidirectional line)'
                                 '(alternate "SCL" output line)')  # fmt: skip
    uuid = '(uuid "00000000-0000-4000-8000-000000000001")'
    text = text.replace(uuid, f'{uuid} (pin "2" (uuid "{"9" * 8}-0000-4000-8000-{"9" * 12}") '
                              '(alternate "SCL"))')  # fmt: skip
    sheet.write_text(text)
    amp = load(copy).part("U1")
    assert (amp.pin("2").name, amp.pin("2").alternates) == ("SCL", ["SDA", "SCL"])
    # Unit 2 is not placed, but its pins are on the part.
    assert (amp.pin("6").name, amp.pin("6").alternates) == ("-B", ["SDA", "SCL"])
    assert amp.pin("1").alternates == []


def test_units_drawn_with_different_copies_of_a_symbol_are_merged():
    netlist = """<export><components><comp ref="U1"><libsource lib="L" part="M"/>
      <tstamps>u1 u2</tstamps></comp></components>
      <libparts><libpart lib="L" part="M"><pins><pin num="1" name="P" type="input"/></pins></libpart>
      </libparts><nets/></export>"""
    found = {"u1": {"1": ["TX", "RX"]}, "u2": {"1": ["RX", "SDA"], "9": ["X"]}}
    (part,) = parse_netlist(netlist, found)
    assert [(p.number, p.alternates) for p in part.pins] == [("1", ["TX", "RX", "SDA"])]
