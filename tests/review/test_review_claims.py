from review_helpers import design, make_pdf, part, two
from test_review_proof import C1, CLOCK, OEB, board, claim, judge, says

from freppy.interfaces import WorkerError
from freppy.models import Board, Pad
from freppy.review import FakeWorker, is_unverified, verify
from freppy.review.computed import Workings


async def test_a_claim_without_new_evidence_is_not_sent_and_is_no_failure(tmp_path):
    found, prompt = await judge(tmp_path, C1, says(), ("XC5351", CLOCK))
    assert prompt is None
    assert (found.proof, found.status, found.confidence) == ("model", "open", 0.88)
    assert "Only the first reading says so" in found.verdict
    assert "datasheets/SI4735.pdf" in found.verdict
    assert not is_unverified(found)


async def test_a_changed_design_is_always_judged_again(tmp_path):
    reply = says(verdict="refuted")
    found, prompt = await judge(tmp_path, C1, reply, changed=True)
    assert found.status == "dismissed"
    assert "edited after the claims were made" in prompt and "needs no datasheet" in prompt


def answers(*replies):
    return {"answers": [r | {"claim": n} for n, r in replies]}


def another(id_, pin):
    return OEB.model_copy(
        update={"id": id_, "locations": claim("", "", ("U4", pin, None)).locations}
    )


async def test_claims_about_one_part_share_a_call(tmp_path):
    d = board(tmp_path, ("XC5351", CLOCK))
    row = ("U4.txt", 3, "OEB 7 I Output driver enable. Low = enabled, High = disabled.")
    twin = another("review-2", "7")
    worker = FakeWorker([answers((2, says(verdict="refuted")), (1, says(row)))])
    first, second, other = await verify(d, {}, [OEB, twin, C1], worker, cache=tmp_path / "c")
    assert len(worker.calls) == 1
    prompt = worker.calls[0].prompt
    assert "Claim 1:" in prompt and "Claim 2:" in prompt and "Claim 3:" not in prompt
    assert prompt.count("Pin Descriptions") == 1
    assert (first.id, first.proof) == ("review-1", "datasheet")
    assert (second.id, second.status) == ("review-2", "dismissed")
    assert other.proof == "model"


async def test_a_claim_left_out_of_the_reply_is_unverified(tmp_path):
    d = board(tmp_path, ("XC5351", CLOCK))
    worker = FakeWorker([answers((1, says()), (7, says(verdict="refuted")))])
    first, second = await verify(
        d, {}, [OEB, another("review-2", "7")], worker, cache=tmp_path / "c"
    )
    assert not is_unverified(first) and is_unverified(second)
    worker = FakeWorker([WorkerError("timed out")])
    both = await verify(d, {}, [OEB, another("review-2", "7")], worker, cache=tmp_path / "c")
    assert all(map(is_unverified, both))


def workings(finding, *parts, pads=()):
    d = design(list(parts))
    d.board = Board(pads=list(pads))
    return Workings(d, {}).of(finding)


def test_a_divider_is_worked_out_unless_the_claim_already_gives_the_value():
    parts = [two("R1", "10k", "+5V", "SENSE"), two("R2", "20k", "SENSE", "GND")]
    wrong = claim("GPIO gets 4 V", "Too high.", ("R1", "2", "SENSE"), rule="review.logic_level")
    [line] = workings(wrong, *parts)
    assert "3.33 V from 5 V" in line
    right = wrong.model_copy(update={"title": "GPIO gets 3.33 V"})
    assert workings(right, *parts) == []


def test_a_resistor_that_the_claim_says_is_missing_is_named():
    missing = claim("No pull-up", "/CS floats.", ("U1", "1", "/CS"), rule="review.pull_resistor")
    u1 = part("U1", "X", {"1": ("CS", "/CS")})
    assert workings(missing, u1) == []
    [line] = workings(missing, u1, two("R1", "10k", "+3V3", "/CS"))
    assert line == "R1 10k is fitted from /CS to +3V3"
    wrong_way = claim("R1 pulls /CS up", "x", ("R1", "2", "/CS"), rule="review.pull_resistor")
    assert workings(wrong_way, u1, two("R1", "10k", "+3V3", "/CS")) == []


def test_pads_are_listed_for_a_jumper_but_not_for_a_signal_claim_on_a_chip():
    names = {"1": ("A", "+5V"), "2": ("C", "VBUS"), "3": ("B", "SENSE")}

    def pads(ref):
        return [
            Pad(ref=ref, number=n, x=i * 1.3, y=0, width=1, height=1, layers=["F.Cu"])
            for i, n in enumerate(names)
        ]

    power = claim("VBUS never reaches +5V", "x", ("JP1", "3", "SENSE"), rule="review.power")
    [line] = workings(power, part("JP1", "Jumper", names), pads=pads("JP1"))
    assert "2 C (1.30, 0.00)" in line
    chip = claim("Swapped", "x", ("U1", "3", "SENSE"), rule="review.swapped_signal")
    assert workings(chip, part("U1", "X", names), pads=pads("U1")) == []
    chip.rule = "review.pinout"
    assert len(workings(chip, part("U1", "X", names), pads=pads("U1"))) == 1


async def test_a_datasheet_that_never_names_the_pin_is_no_evidence(tmp_path):
    (tmp_path / "datasheets").mkdir()
    pages = [["XC5351 mechanical data", "The package is 4 mm wide"]]
    (tmp_path / "datasheets" / "XC5351.pdf").write_bytes(make_pdf(pages))
    found, prompt = await judge(tmp_path, OEB, says())
    assert prompt is None and "To settle it, add" not in found.verdict


def test_pads_come_from_the_library_if_there_is_no_board(monkeypatch):
    import freppy.parts

    shape = type(
        "Shape", (), {"pads": [Pad(ref="", number=n, x=0, y=0, width=1, height=1) for n in "123"]}
    )
    asked = []
    monkeypatch.setattr(freppy.parts, "load_part", lambda name: asked.append(name) or shape)
    names = {"1": ("A", "+5V"), "2": ("C", "VBUS"), "3": ("B", "SENSE")}
    power = claim("VBUS never reaches +5V", "x", ("JP1", "3", "SENSE"), rule="review.power")
    assert "2 C" in workings(power, part("JP1", "Jumper", names, footprint="Jumper:SJ-3"))[0]
    for unsafe in ("../x.kicad_mod", "/etc/a.json#U1", "legacy:x"):
        assert workings(power, part("JP1", "Jumper", names, footprint=unsafe)) == []
    assert asked == ["Jumper:SJ-3"]
