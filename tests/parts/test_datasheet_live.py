from __future__ import annotations

import os
from pathlib import Path

import pytest

from freppy.parts import PartError, load_part, part_from_datasheet
from freppy.parts.datasheet import prefer_library
from freppy.review import ClaudeCliWorker

pytestmark = pytest.mark.live
MODEL = os.environ.get("FREPPY_LIVE_MODEL", "claude-sonnet-5-5")
SHEETS = Path(__file__).parents[2] / "bench/corpus/cache/datasheets"
CALL_LIMIT = 0.25
RUN_LIMIT = 1.2


class Capped(ClaudeCliWorker):
    """Prints what every call cost, and starts none once the run has used its share."""

    spent = 0.0

    def _args(self, *args):
        return [*super()._args(*args), "--max-budget-usd", str(CALL_LIMIT)]

    async def _once(self, prompt, schema, system, files, label):
        if Capped.spent >= RUN_LIMIT:
            pytest.fail(f"the live tests already cost ${Capped.spent:.4f}")
        cost = CALL_LIMIT
        try:
            reply = await super()._once(prompt, schema, system, files, label)
            cost = reply.usage.cost_usd
            return reply
        except Exception as e:
            cost = getattr(getattr(e, "usage", None), "cost_usd", 0) or cost
            raise
        finally:
            Capped.spent += cost
            print(f"\nCOST {label} ${cost:.4f}, total ${Capped.spent:.4f}")


def sheet(start: str) -> Path:
    found = next(SHEETS.glob(f"{start}*.pdf"), None)
    return found or pytest.skip("the datasheet is not in the corpus cache")


# Read by eye from the printed land patterns: pads 1 and 2 of a row, then the odd pad out.
PRINTED = {
    "ti-tssop": ("5160ed4a", "TSSOP-16", 16,
                 {"1": (-2.9, -2.275, 1.5, 0.45), "2": (-2.9, -1.625, 1.5, 0.45),
                  "9": (2.9, 2.275, 1.5, 0.45)},
                 "Package_SO:TSSOP-16_4.4x5mm_P0.65mm"),
    "ti-vqfn": ("8f91a0db", "VQFN-24", 25,
                {"1": (-1.9125, -1.25, 0.58, 0.24), "2": (-1.9125, -0.75, 0.58, 0.24),
                 "7": (-1.25, 1.9125, 0.24, 0.58), "25": (0, 0, 2.7, 2.7)},
                "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.7x2.7mm"),
    "skyworks-qfn": ("f3bc5285", "QFN-20", 21,
                     {"1": (-2, -1, 0.8, 0.3), "2": (-2, -0.5, 0.8, 0.3),
                      "6": (-1, 2, 0.3, 0.8), "21": (0, 0, 2.7, 2.7)},
                     "Package_DFN_QFN:QFN-20-1EP_4x4mm_P0.5mm_EP2.7x2.7mm"),
    "diodes-sot23": ("ca97931a", "SOT-23", 3,
                     {"1": (-1, -0.95, 0.9, 0.8), "2": (-1, 0.95, 0.9, 0.8), "3": (1, 0, 0.9, 0.8)},
                     "Package_TO_SOT_SMD:SOT-23"),
    "ti-sot223": ("e01707ef", "SOT-223", 4,
                  {"1": (-2.9, -2.3, 2.15, 0.95), "2": (-2.9, 0, 2.15, 0.95),
                   "4": (2.9, 0, 2.15, 3.25)},
                  "Package_TO_SOT_SMD:SOT-223-3_TabPin2"),
}  # fmt: skip


RUNS = [(c, i) for c in PRINTED for i in range(3 if "qfn" in c else 1)]


@pytest.mark.parametrize(("case", "run"), RUNS)
async def test_pads_match_the_printed_land_pattern(library, monkeypatch, case, run):
    """A refusal is acceptable and is printed; a pad that differs from the sheet is a failure."""
    start, package, count, printed, kicad = PRINTED[case]
    read = []

    def spy(shape, wanted):
        read.append(shape)
        return prefer_library(shape, wanted)

    monkeypatch.setattr("freppy.parts.datasheet.prefer_library", spy)
    try:
        part = await part_from_datasheet(sheet(start), package, Capped(MODEL))
    except PartError as e:
        print(f"RESULT {case} {run} refused: {e}")
        return
    pads = {p.number: (p.x, p.y, p.width, p.height) for p in read[0].pads}
    wrong = {n: pads.get(n) for n, want in printed.items()
             if pads.get(n) != pytest.approx(want, abs=1e-4)}  # fmt: skip
    print(f"RESULT {case} {run} {f'wrong: {wrong}' if wrong or len(pads) != count else 'exact'}")
    print(len(part.pin_names), "names;", part.warnings)
    theirs = {p.number: (p.x, p.y, p.width, p.height) for p in load_part(kicad).pads if p.number}
    print("KiCad for information", {n: theirs.get(n) for n in printed})
    assert not wrong and len(pads) == count
    if "qfn" in case:
        last = next(p for p in part.pads if p.number == str(count))
        assert (last.width, last.height) == pytest.approx(printed[str(count)][2:], abs=0.02)


async def test_a_land_pattern_that_is_only_linked_is_refused():
    """The sheet shows the package as a picture and links its land pattern as a separate file."""
    with pytest.raises(PartError) as refused:
        await part_from_datasheet(sheet("fede706c"), "QFN-32", Capped(MODEL))
    print(f"RESULT espressif-qfn 0 refused: {refused.value}")
