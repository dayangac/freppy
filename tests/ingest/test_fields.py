import pytest

from freppy.ingest.fields import find_datasheet, find_mpn, is_dnp
from freppy.ingest.nets import clean_net, unescape_net


@pytest.mark.parametrize(
    "name",
    ["MPN", "mpn", "Manufacturer Part Number", "Manufacturer_Part_Number", "Mfr. Part #",
     "MFR PN", "Part Number", "manf#", "PartNumber", "MFG P/N"],
)  # fmt: skip
def test_mpn_field_names(name):
    assert find_mpn({"Tolerance": "1%", name: " ABC-1 "}) == "ABC-1"


def test_mpn_prefers_the_explicit_field_and_ignores_placeholders():
    assert find_mpn({"Part Number": "internal-7", "MPN": "LM358"}) == "LM358"
    assert find_mpn({"MPN": "~", "Part Number": "LM358"}) == "LM358"
    assert find_mpn({"LCSC": "C1234"}) is None


def test_datasheet_placeholder_is_none():
    assert find_datasheet({"Datasheet": "~"}) is None
    assert find_datasheet({"Datasheet": "", "Datasheet URL": "http://x"}) == "http://x"


@pytest.mark.parametrize(
    ("value", "fields", "expected"),
    [
        ("10k", {}, False),
        ("10k DNP", {}, True),
        ("DNP", {}, True),
        ("DNPX1", {}, False),
        ("10k", {"DNP": "DNP"}, True),
        ("10k", {"DNP": "0"}, False),
        ("10k", {"Do Not Populate": "yes"}, True),
    ],
)
def test_dnp(value, fields, expected):
    assert is_dnp(value, fields) is expected


def test_net_names():
    assert clean_net("unconnected-(U1-Pad3)") is None
    assert clean_net("Net-(U1-PA0{slash}X)") == "Net-(U1-PA0/X)"
    assert clean_net("~{RESET}") == "~{RESET}"
    assert unescape_net("unconnected-(U1-Pad3)") == "unconnected-(U1-Pad3)"
