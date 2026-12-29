import pytest
from test_review_proof import CLOCK, OEB, board, claim

from freppy.models import Cite
from freppy.review import is_unverified, verify

ROW = "OEB 7 I Output driver enable. Low = enabled, High = disabled."
SHEET = "datasheets/XC5351.pdf"


def quoting(*cites, finding=OEB, **more):
    return finding.model_copy(update={"evidence": [Cite(**c) for c in cites]} | more)


async def unasked(tmp_path, *findings):
    d = board(tmp_path, ("XC5351", CLOCK))
    return await verify(d, {}, list(findings), None, cache=tmp_path / "cache")


async def test_an_own_quote_that_passes_the_rule_is_proof_without_a_call(tmp_path):
    design_cite = {"source": "design", "quote": "U4.7 -> +3.3V"}
    [found] = await unasked(
        tmp_path, quoting(design_cite, {"source": SHEET, "page": 3, "quote": ROW})
    )
    assert (found.proof, found.status, found.confidence) == ("datasheet", "open", 0.88)
    assert found.evidence[0] == Cite(source=SHEET, page=3, quote=ROW)
    assert len(found.evidence) == 2
    assert "The review quotes XC5351.pdf p. 3" in found.verdict
    assert "Nobody has checked whether the quote supports the claim" in found.verdict
    assert not is_unverified(found)


@pytest.mark.parametrize(
    "cite",
    [
        {"source": SHEET, "page": 2, "quote": ROW},
        {"source": SHEET, "page": 3, "quote": "Tie OEB to GND in every design."},
        {"source": SHEET, "page": 4, "quote": "The package is 4 mm wide and 4 mm long."},
        {"source": "other.pdf", "page": 3, "quote": ROW},
        {"source": SHEET, "page": 3, "quote": ""},
        {"source": "design", "quote": ROW},
    ],
    ids=["other page", "invented", "beside the point", "other file", "no quote", "no page"],
)
async def test_any_other_claim_stays_the_word_of_the_model(tmp_path, cite):
    [found] = await unasked(tmp_path, quoting(cite))
    assert (found.proof, found.status, found.confidence) == ("model", "open", 0.88)
    assert "only the review says so" in found.verdict
    assert not is_unverified(found)


async def test_other_findings_pass_unchanged_and_in_order(tmp_path):
    check = claim("x", "y", ("U4", "7", None)).model_copy(update={"id": "c", "origin": "check"})
    found = await unasked(tmp_path, check, OEB)
    assert [f.id for f in found] == ["c", OEB.id]
    assert found[0] == check
