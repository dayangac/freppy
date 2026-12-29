import json
from pathlib import Path

import pytest

from bench import inject
from bench.cases import Case, Proof, Source, Truth
from bench.corpus import check_proof, sanitise
from bench.kicad import NetDiff, Netlist, diff
from bench.sexp import edit, parse

SCH = """(kicad_sch (version 20231120)
  (title_block (title "Secret board") (rev "A"))
  (symbol (lib_id "Device:R") (at 10 10 0)
    (property "Reference" "R1") (property "Value" "10k")
    (property "Datasheet" "https://example.com/r.pdf")
    (instances (project "secret" (path "/x" (reference "R1"))))))
"""


def nets(**pins):
    keys = {tuple(k.split("_")): v for k, v in pins.items()}
    refs = {r for r, _ in keys}
    return Netlist({r: ("v", "f") for r in refs}, keys, dict.fromkeys(keys, ""))


def test_edit_replaces_only_the_given_spans():
    text = '(a (b "x (y") (c 1))'
    b, c = parse(text).child("b"), parse(text).child("c")
    assert edit(text, [(c.start, c.end, "(d)"), (b.start, b.end, "")]) == "(a  (d))"


def test_sanitise_removes_identity(tmp_path):
    (tmp_path / "secret.kicad_sch").write_text(SCH)
    (tmp_path / "secret.kicad_pro").write_text(
        json.dumps({"meta": {"filename": "secret.kicad_pro"}, "text_variables": {"REV": "A"}})
    )
    pcb = '(kicad_pcb (title_block (rev "A")) (gr_text "Secret Rev B" (at 0 0)) (gr_text "GND")'
    pcb += ' (footprint "R" (property "Datasheet" "https://example.com/b.pdf") (descr "R, see http://x.org/a b")))'
    (tmp_path / "secret.kicad_pcb").write_text(pcb)
    out = sanitise(tmp_path / "secret.kicad_sch", {"10k": "datasheets/r.pdf"})
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "design.kicad_pcb",
        "design.kicad_pro",
        "design.kicad_sch",
    ]
    text = "".join(p.read_text() for p in tmp_path.iterdir())
    assert "ecret" not in text
    assert "http" not in text
    assert "datasheets/r.pdf" in out.read_text()
    assert '"GND"' in text


def test_diff_ignores_net_names():
    a = nets(U1_1="A", U2_1="A", U1_2="B", U2_2="B")
    renamed = nets(U1_1="X", U2_1="X", U1_2="Y", U2_2="Y")
    swapped = nets(U1_1="B", U2_1="A", U1_2="A", U2_2="B")
    assert not diff(a, renamed).moved
    assert ("U1", "1") in diff(a, swapped).moved


def _case(truth):
    source = Source(repo="r", licence="", commit="c", schematic="s")
    return Case(
        id="x", kind="real", split="dev", cluster="p", source=source, truths=[truth], evidence=["u"]
    )


def test_proof_must_hold():
    bad = nets(U1_1="A", U2_1="A", U3_1="B", U4_1="C")
    good = nets(U1_1="A", U2_1="B", U3_1="B", U4_1="C")
    truth = Truth(id="t", kinds=[], refs=["U2"], description="", proof=Proof(moved=["U2.1"]))
    assert check_proof(_case(truth), bad, diff(bad, good)) == []
    truth.proof = Proof(moved=["U4.1"])
    assert "did not move" in check_proof(_case(truth), bad, diff(bad, good))[0]
    report = Truth(id="t", kinds=[], refs=["U2"], description="", evidence="author-report")
    assert "without netlist support" in check_proof(_case(report), bad, None)[0]
    report.proof = Proof(joined=["U1.1=U2.1"], unconnected=["U4.1"])
    assert check_proof(_case(report), bad, None) == []
    report.proof = Proof(joined=["U1.1=U3.1"])
    assert "not one net" in check_proof(_case(report), bad, None)[0]


@pytest.mark.parametrize(
    ("angle", "mirror", "want"),
    [
        (0, "", (10, 6.19)),
        (90, "", (6.19, 10)),
        (180, "", (10, 13.81)),
        (0, "x", (10, 13.81)),
        (0, "y", (10, 6.19)),
    ],
)
def test_pin_placement(angle, mirror, want):
    assert inject.place((0, 3.81), (10, 10, angle), mirror) == want


def _resistor(ref, x):
    return f"""(symbol (lib_id "R") (at {x} 20 0) (unit 1)
      (property "Reference" "{ref}") (property "Value" "4k7")
      (instances (project "design" (path "/a" (reference "{ref}") (unit 1)))))"""


def test_removal_prunes_only_its_own_stub(tmp_path):
    text = f"""(kicad_sch
      (lib_symbols (symbol "R" (symbol "R_1_1"
        (pin passive line (at 0 5 270) (number "1")) (pin passive line (at 0 -5 90) (number "2")))))
      (label "SDA" (at 0 30 0)) (label "X" (at 40 30 0))
      (wire (pts (xy 0 30) (xy 10 30))) (wire (pts (xy 10 30) (xy 40 30)))
      (wire (pts (xy 10 25) (xy 10 30))) (junction (at 10 30))
      {_resistor("R1", 10)} {_resistor("R2", 80)})"""
    path = tmp_path / "design.kicad_sch"
    path.write_text(text)
    out = parse(inject._remove(inject.Sheets(path), ["R1"])[path])
    assert [s.child("at").value(1) for s in out.children("symbol")] == ["80"]
    assert len(list(out.children("wire"))) == 2
    assert not list(out.children("junction"))


BUILT = Path(__file__).parents[1] / "corpus" / "cache" / "built"


@pytest.mark.skipif(not BUILT.exists(), reason="corpus is not built")
def test_built_cases_hold_only_design_files():
    allowed = {".kicad_sch", ".kicad_pcb", ".kicad_pro", ".kicad_dru", ".pdf"}
    for path in BUILT.rglob("*"):
        assert path.is_dir() or path.suffix in allowed, path


def test_a_label_is_found_along_the_wires_of_its_pin(tmp_path):
    text = f"""(kicad_sch
      (lib_symbols (symbol "R" (symbol "R_1_1"
        (pin passive line (at 0 5 270) (number "1")) (pin passive line (at 0 -5 90) (number "2")))))
      (label "OTHER" (at 10 40 0)) (label "SDA" (at 5 30 0))
      (wire (pts (xy 0 30) (xy 10 30))) (wire (pts (xy 10 25) (xy 10 30)))
      {_resistor("R1", 10)})"""
    path = tmp_path / "design.kicad_sch"
    path.write_text(text)
    sheets = inject.Sheets(path)
    assert inject._label_at(sheets, "R1", "2")[1].value(1) == "SDA"
    with pytest.raises(inject.NoSite):
        inject._label_at(sheets, "R1", "1")


def exchanged(tmp_path, op):
    path = tmp_path / "design.kicad_sch"
    path.write_text(f"""(kicad_sch
      (lib_symbols (symbol "R" (symbol "R_1_1"
        (pin passive line (at 0 5 270) (number "1")) (pin passive line (at 0 -5 90) (number "2")))))
      (label "A2" (at 10 15 0)) (label "E1" (at 10 25 0)) {_resistor("R1", 10)})""")
    net = nets(R1_1="/A2", R1_2="/E1")
    (attempt,) = op(inject.Sheets(path), net, "R1", "1", "2")
    return attempt


@pytest.mark.parametrize(
    "op, others", [(inject.exchange_pins, set()), (inject.exchange_labels, {("J1", "2")})]
)
def test_exchanged_labels_must_do_what_the_truth_says(tmp_path, op, others):
    attempt = exchanged(tmp_path, op)
    pins = {("R1", "1"), ("R1", "2")}
    for moved in (pins, pins | {("J1", "2")}):
        assert attempt.check(NetDiff(set(), set(), {}, moved)) == (moved == pins | others)


def test_a_label_exchange_does_not_claim_a_missing_pin_function(tmp_path):
    truth = exchanged(tmp_path, inject.exchange_labels).truth
    assert "pin_capability" not in truth.kinds
