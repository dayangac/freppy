import pytest
from review_helpers import design, make_pdf, part, two

from freppy.models import Cite, Finding, Location, PartFacts, PinFact
from freppy.review import FakeWorker, is_unverified, verify

CLOCK = [
    ["XC5351 clock generator", "Contents"],
    [
        "Output Enable (OEB)",
        "Output clocks are enabled when the OEB pin is",
        "held low, and disabled when pulled high.",
        "The part works from -40 to 85 C ambient temperature.",
    ],
    ["Pin Descriptions", "OEB 7 I Output driver enable. Low = enabled, High = disabled.", "OEB 7"],
    ["Mechanical data", "The package is 4 mm wide and 4 mm long."],
]
RADIO = [
    ["SI4735 radio receiver", "DBYP 22 Dedicated bypass for VDD, connect the capacitor to VDD"]
]


def board(tmp_path, *sheets):
    folder = tmp_path / "datasheets"
    folder.mkdir(exist_ok=True)
    for name, pages in sheets:
        (folder / f"{name}.pdf").write_bytes(make_pdf(pages))
    parts = [
        part("U2", "SI4735", {"20": ("VD", "+3.3V"), "22": ("DBYP", "Net-(U2-DBYP)")}),
        part(
            "U4",
            "XC5351",
            {"7": ("OEB", "+3.3V"), "20": ("VDD", "+3.3V"), "21": ("GND", "GND")},
        ),
        two("C1", "0.1uF", "+3.3V", "Net-(U2-DBYP)"),
    ]
    return design(parts, str(tmp_path / "b.kicad_sch"))


def claim(title, detail, *places, rule="review.enable", **more):
    return Finding(
        id="review-1",
        rule=rule,
        severity="error",
        title=title,
        detail=detail,
        locations=[Location(ref=r, pin=p, net=n) for r, p, n in places],
        evidence=[Cite(source="design", quote="x")],
        confidence=0.88,
        origin="review",
        **more,
    )


OEB = claim("U4 outputs are off", "OEB is tied to +3.3V.", ("U4", "7", "+3.3V"))
C1 = claim(
    "DBYP capacitor is tied to +3.3V instead of GND",
    "C1 sits between U2.22 (DBYP) and +3.3V. Its 0.1uF capacitor must go to ground.",
    ("C1", "1", "+3.3V"),
    ("U2", "22", "Net-(U2-DBYP)"),
    rule="review.decoupling",
)


def says(*quotes, verdict="confirmed", confidence=0.95, reason="Because."):
    return {
        "reason": reason,
        "verdict": verdict,
        "confidence": confidence,
        "quotes": [{"file": f, "page": p, "text": t} for f, p, t in quotes],
    }


async def judge(tmp_path, finding, reply, *sheets, facts=None, **options):
    worker = FakeWorker([reply])
    d = board(tmp_path, *sheets)
    [found] = await verify(d, facts or {}, [finding], worker, cache=tmp_path / "cache", **options)
    return found, worker.calls[0].prompt if worker.calls else None


async def test_a_quote_on_the_page_that_names_the_pin_is_proof(tmp_path):
    quote = "Low = enabled, High = disabled."
    row = f"OEB 7 I Output driver enable. {quote}"
    found, prompt = await judge(tmp_path, OEB, says(("U4.txt", 3, row)), ("XC5351", CLOCK))
    assert (found.proof, found.confidence) == ("datasheet", 0.95)
    assert found.evidence[-1] == Cite(source="datasheets/XC5351.pdf", page=3, quote=row)
    assert found.verdict == "Because."
    assert row in prompt and 'page="3"' in prompt and "4 mm wide" not in prompt
    assert OEB.proof == "model" and len(OEB.evidence) == 1


async def test_from_memory_is_never_proof(tmp_path):
    reply = says(reason="From memory, DBYP goes to GND. No datasheet was supplied.")
    found, prompt = await judge(tmp_path, C1, reply, ("XC5351", CLOCK), changed=True)
    assert (found.proof, found.status) == ("model", "open")
    assert "not_checkable" in prompt and "OEB" not in prompt.split("No datasheet")[-1]


async def test_a_claim_without_a_datasheet_stays_open_and_names_the_file(tmp_path):
    reply = says(verdict="not_checkable", confidence=0.9)
    found, _ = await judge(tmp_path, C1, reply, changed=True)
    assert (found.proof, found.status, found.confidence) == ("model", "open", 0.5)
    assert "datasheets/SI4735.pdf" in found.verdict
    assert not is_unverified(found)


async def test_an_invented_quote_is_dropped_and_noted(tmp_path):
    invented = says(("U4.txt", 3, "OEB must be tied to GND in all designs."))
    found, _ = await judge(tmp_path, OEB, invented, ("XC5351", CLOCK))
    assert found.proof == "model" and len(found.evidence) == 1
    assert "not on page 3" in found.verdict


async def test_a_quote_given_with_the_wrong_page_is_dropped(tmp_path):
    wrong = says(("U4.txt", 2, "OEB 7 I Output driver enable. Low = enabled"))
    found, _ = await judge(tmp_path, OEB, wrong, ("XC5351", CLOCK))
    assert found.proof == "model" and "not on page 2" in found.verdict


@pytest.mark.parametrize("file", ["U4.txt", "U2.txt"])
async def test_a_true_quote_from_another_chip_is_no_proof(tmp_path, file):
    other = says((file, 3, "OEB 7 I Output driver enable. Low = enabled, High = disabled."))
    found, _ = await judge(tmp_path, C1, other, ("XC5351", CLOCK), ("SI4735", RADIO))
    assert found.proof == "model" and len(found.evidence) == 1
    assert "Dropped" in found.verdict


@pytest.mark.parametrize(
    ("page", "text"),
    [
        (2, "The part works from -40 to 85 C ambient temperature."),
        (3, "OEB 7"),
        (4, "The package is 4 mm wide and 4 mm long."),
        # It names the pin but not what a level does.
        (3, "OEB 7 I Output driver enable."),
    ],
)
async def test_a_true_quote_that_does_not_bear_on_the_claim_is_no_proof(tmp_path, page, text):
    found, _ = await judge(tmp_path, OEB, says(("U4.txt", page, text)), ("XC5351", CLOCK))
    assert found.proof == "model" and "Dropped" in found.verdict


async def test_a_quote_may_run_over_a_line_break(tmp_path):
    text = "Output clocks are enabled when the OEB pin is held low, and disabled when pulled high."
    found, _ = await judge(tmp_path, OEB, says(("U4.txt", 2, text)), ("XC5351", CLOCK))
    assert found.proof == "datasheet"


async def test_only_a_confirmed_claim_gets_proof(tmp_path):
    quote = ("U4.txt", 3, "OEB 7 I Output driver enable. Low = enabled, High = disabled.")
    for verdict in ("unsure", "refuted", "not_checkable"):
        reply = says(quote, verdict=verdict)
        found, _ = await judge(tmp_path, OEB, reply, ("XC5351", CLOCK))
        assert found.proof == "model" and len(found.evidence) == 1


async def test_old_proof_does_not_survive_a_new_check(tmp_path):
    old = OEB.model_copy(update={"proof": "datasheet"})
    found, _ = await judge(tmp_path, old, says(), ("XC5351", CLOCK))
    assert found.proof == "model"
    by_code = OEB.model_copy(update={"proof": "code"})
    found, _ = await judge(tmp_path, by_code, says(), ("XC5351", CLOCK))
    assert found.proof == "code"


async def test_a_value_counts_only_for_a_claim_about_values(tmp_path):
    pages = [["XC5351 limits", "Absolute maximum supply is 3.8 V for a short time"]]
    quote = ("U4.txt", 1, "Absolute maximum supply is 3.8 V for a short time")
    too_high = claim("U4 supply is above 3.8 V", "It gets 5 V.", ("U4", "20", "+3.3V"))
    too_high.rule = "review.voltage_limit"
    found, _ = await judge(tmp_path, too_high, says(quote), ("XC5351", pages))
    assert found.proof == "datasheet"
    too_high.rule = "review.enable"
    found, _ = await judge(tmp_path, too_high, says(quote), ("XC5351", pages), changed=True)
    assert found.proof == "model"


async def test_the_voltage_of_the_rail_itself_proves_nothing(tmp_path):
    pages = [["XC5351 limits", "Typical core supply is 3.3 V for this device"]]
    quote = ("U4.txt", 1, "Typical core supply is 3.3 V for this device")
    level = claim("OEB level", "OEB is at 3.3 V.", ("U4", "7", "+3.3V"), rule="review.logic_level")
    found, _ = await judge(tmp_path, level, says(quote), ("XC5351", pages), changed=True)
    assert found.proof == "model"


async def test_facts_that_code_checked_serve_as_pages(tmp_path):
    row = "OEB 7 I Output driver enable. Low = enabled, High = disabled."
    cite = Cite(source="https://example.com/x.pdf", page=9, quote=row)
    pins = [PinFact(number="7", name="OEB", function="Output driver enable", cite=cite)]
    facts = {"U4": PartFacts(mpn="XC5351", source=cite.source, pins=pins)}
    found, _ = await judge(tmp_path, OEB, says(("U4.txt", 9, row)), facts=facts)
    assert found.proof == "datasheet" and found.evidence[-1] == cite


SHIFTER = [
    ["SN74HC595 shift register", "Recommended load 10 pF on every output pin"],
    ["Pin Functions", "SRCLR 10 I Shift-register clear, active low, tie high if not used"],
]


async def test_a_pin_with_another_name_in_the_datasheet_is_found_by_number(tmp_path):
    reset = claim("U4 MR# floats", "Pin 10 is open.", ("U4", "10", None))
    d = board(tmp_path, ("XC5351", [["XC5351"], *SHIFTER]))
    d.part("U4").pins[0].number, d.part("U4").pins[0].name = "10", "MR#"
    row = ("U4.txt", 3, "SRCLR 10 I Shift-register clear, active low, tie high if not used")
    load = ("U4.txt", 2, "Recommended load 10 pF on every output pin")
    worker = FakeWorker([says(row), says(load)])
    [found] = await verify(d, {}, [reset], worker, cache=tmp_path / "cache")
    assert found.proof == "datasheet"
    assert "Recommended load" not in worker.calls[0].prompt
    [found] = await verify(d, {}, [reset], worker, cache=tmp_path / "cache")
    assert found.proof == "model"


async def test_the_name_in_the_claim_helps_if_the_symbol_has_another(tmp_path):
    flash = claim("U4 WE# floats", "WE# (pin 31) is open.", ("U4", "31", None))
    d = board(tmp_path, ("XC5351", [["XC5351"], ["WE# must be held high to block writes"]]))
    d.part("U4").pins[0].number, d.part("U4").pins[0].name = "31", "PGM"
    worker = FakeWorker([says(("U4.txt", 2, "WE# must be held high to block writes"))])
    [found] = await verify(d, {}, [flash], worker, cache=tmp_path / "cache")
    assert found.proof == "datasheet"
