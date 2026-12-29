import pytest

from freppy.ingest.errors import IngestError
from freppy.ingest.sexpr import atom, atoms, children, parse


def test_strings_keep_parentheses_quotes_and_newlines():
    node = parse(r'(a "x (y" "say \"hi\"" "1\n2" bare)')
    assert node == ["a", "x (y", 'say "hi"', "1\n2", "bare"]


def test_bulky_blocks_are_dropped_and_fills_stay_text():
    node = parse(
        '(z (net 1) (filled_polygon (layer "a)b") (pts (xy 1 2) (xy 3 4))) (net 2) (model "x" (at 0)) (models))'
    )
    assert [atoms(n) for n in children(node, "net")] == [["1"], ["2"]]
    assert node[-1] == ["models"]
    assert node[2] == ["filled_polygon", '(filled_polygon (layer "a)b") (pts (xy 1 2) (xy 3 4)))']
    assert not list(children(node, "model"))
    assert atom(node, "missing", "x") == "x"


def test_deep_nesting_does_not_recurse():
    assert parse("(" * 50_000 + "a" + ")" * 50_000)


@pytest.mark.parametrize("text", ["", "plain", "(a (b)", "(a))"])
def test_broken_files_raise(text):
    with pytest.raises(IngestError):
        parse(text)


def test_a_bracket_that_kicad_forgot_is_put_back():
    good = "(teardrops (curved_edges no) (filter_ratio 0.9) (enabled yes))"
    assert parse(good.replace(" (filter_ratio", "filter_ratio")) == parse(good)
