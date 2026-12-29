import logging
import os
from pathlib import Path

import pytest
from review_helpers import LDO_PAGES, buck_design, design, ldo_design, make_pdf, part

from freppy.checks import run_checks
from freppy.models import Usage
from freppy.review import ClaudeCliWorker, gather_facts, propose_fix, review, verify

pytestmark = pytest.mark.live
MODEL = os.environ.get("FREPPY_LIVE_MODEL", "claude-sonnet-5-5")


class Meter:
    """Records what each call cost."""

    def __init__(self):
        self.inner = ClaudeCliWorker(MODEL)
        self.total = Usage()

    async def run(self, prompt, schema, **options):
        reply = await self.inner.run(prompt, schema, **options)
        u = reply.usage
        print(
            f"\n{options.get('label'):28} in={u.input_tokens} out={u.output_tokens} "
            f"calls={u.calls} ${u.cost_usd:.4f}"
        )
        self.total.cost_usd += u.cost_usd
        return reply


@pytest.fixture
def meter():
    worker = Meter()
    yield worker
    print(f"\ntotal ${worker.total.cost_usd:.4f}")


def folder(tmp_path: Path) -> str:
    (tmp_path / "ldo.pdf").write_bytes(make_pdf(LDO_PAGES))
    return str(tmp_path / "board.kicad_sch")


async def test_files_can_be_read(meter, tmp_path):
    note = tmp_path / "note.txt"
    note.write_text("The code is 4417.")
    schema = {
        "type": "object",
        "properties": {"code": {"type": "integer"}},
        "required": ["code"],
        "additionalProperties": False,
    }
    reply = await meter.run("What is the code in the file?", schema, files=[note], label="files")
    assert reply.data == {"code": 4417}


async def test_end_to_end_disabled_regulator(meter, tmp_path):
    board = ldo_design(folder(tmp_path), en="GND")
    facts = await gather_facts(board, meter, tmp_path / "cache")
    print(facts["U1"].model_dump_json(indent=1))
    assert any(x.max == 5.5 for x in facts["U1"].limits)
    found = await review(board, facts, meter)
    checked = await verify(board, facts, found, meter)
    for f in checked:
        print(f.status, f.confidence, f.title, "|", f.detail)
    target = next(f for f in checked if f.status == "open" and f.locations[0].ref == "U1")
    fix = await propose_fix(board, facts, target, meter)
    print(fix)
    assert any(e.ref == "U1" and e.pin == "3" and e.net == "+5V" for e in fix.edits)


async def test_clean_design_has_no_open_errors(meter, tmp_path):
    board = ldo_design(folder(tmp_path), en="+5V")
    facts = await gather_facts(board, meter, tmp_path / "cache")
    checked = await verify(board, facts, await review(board, facts, meter), meter)
    for f in checked:
        print(f.status, f.severity, f.confidence, f.title, "|", f.detail)
    assert not [f for f in checked if f.status == "open" and f.severity == "error"]


async def test_false_claim_is_refuted(meter, tmp_path):
    board = ldo_design(folder(tmp_path), en="+5V")
    facts = await gather_facts(board, meter, tmp_path / "cache")
    from freppy.review.core import RawFinding, accept

    claim = accept(
        board,
        RawFinding(
            topic="decoupling",
            severity="error",
            title="U1 has no output capacitor",
            claim="Nothing is connected from +3V3 to GND near U1, so the regulator oscillates.",
            locations=[{"ref": "U1", "pin": "5", "net": "+3V3"}],
            nodes=[{"ref": "U1", "pin": "5", "net": "+3V3"}],
            facts=[],
            confidence=0.9,
        ),
        {},
    )
    [result] = await verify(board, facts, [claim], meter)
    print(result.verdict)
    assert result.status == "dismissed"


async def test_real_datasheets_seeded_and_clean(meter, tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="freppy.review")
    unresolved = {}
    for faulty in (True, False):
        board = buck_design(faulty=faulty)
        facts = await gather_facts(board, meter, tmp_path)
        assert set(facts) == {"U1", "U2"}
        for ref, f in facts.items():
            print(ref, len(f.pins), "pins", len(f.limits), "limits")
            for p in f.pins:
                print("  PIN", p.number, p.name, p.direction, p.alternates, "|", p.requirement)
            for r in f.requirements:
                print("  REQ", r.number, r.name, "|", r.requirement, "| p", r.cite.page)
        needs = {
            ref: " ".join(r.cite.quote for r in f.requirements).lower() for ref, f in facts.items()
        }
        for word in ("input capacitor", "400 k", "pullup", "inductor", "output capacitor"):
            if word.replace("-", "") not in needs["U1"].replace("-", ""):
                print("MISSING U1", word)
        for word in ("en pin floating", "rc delay", "gpio0", "antenna"):
            if word not in needs["U2"]:
                print("MISSING U2", word)
        assert "input capacitor" in needs["U1"]
        assert "floating" in needs["U2"]
        found = await verify(board, facts, await review(board, facts, meter), meter)
        for f in found:
            print(f.status, f.severity, f.confidence, f.rule, f.title, "|", f.detail)
        unresolved[faulty] = [f for f in found if f.status == "open" and f.severity == "error"]
    print("\n".join(r.message for r in caplog.records if r.name.startswith("freppy")))
    hit = {x.ref for f in unresolved[True] for x in f.locations}
    assert {"R1", "D1", "U2"} <= hit
    assert unresolved[False] == []


AP2112 = "https://www.diodes.com/assets/Datasheets/AP2112.pdf"
SOT25 = {"1": "VIN", "2": "GND", "3": "EN", "5": "VOUT"}


@pytest.mark.parametrize(
    ("value", "footprint", "expected"),
    [
        ("AP2112K-3.3", "Package_TO_SOT_SMD:SOT-23-5", SOT25),
        (
            "AP2112R5-3.3",
            "Package_TO_SOT_SMD:SOT-89-5",
            {"1": "NC", "2": "GND", "3": "EN", "4": "VIN", "5": "VOUT"},
        ),
        (
            "AP2112M-3.3",
            "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
            {"1": "VOUT", "2": "NC", "3": "NC", "4": "NC", "5": "EN", "6": "GND", "7": "GND"}
            | {"8": "VIN"},
        ),
        ("AP2112", None, {}),
    ],
)
async def test_one_datasheet_with_several_packages(meter, tmp_path, value, footprint, expected):
    # The symbol always has input and output swapped against SOT25.
    names = ["VOUT", "GND", "EN", "NC", "VIN"]
    pins = {str(i): (name, f"N{i}") for i, name in enumerate(names, 1)}
    board = design([part("U1", value, pins, footprint=footprint, datasheet=AP2112)])
    facts = await gather_facts(board, meter, tmp_path)
    found = {p.number: p.name for p in facts["U1"].pins}
    print(facts["U1"].package, found, [p.direction for p in facts["U1"].pins])
    assert found == expected
    if expected == SOT25:
        [hit] = [f for f in run_checks(board, facts) if f.rule.endswith("pinout-mismatch")]
        print(hit.title, "|", hit.detail)
        assert {x.pin for x in hit.locations} == {"1", "5"}
