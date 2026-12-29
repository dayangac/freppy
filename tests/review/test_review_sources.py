import httpx
import pytest
from review_helpers import LDO_PAGES, design, facts_reply, make_pdf, part, pins_reply

from freppy.models import PartFacts, PinFact
from freppy.review import FakeWorker, facts_notes, fetch, gather_facts, sources
from freppy.review.sources import file_to_add, names_part, part_names, pdf_links, site

PINS = {n: (f"P{n}", None) for n in "12345"}


def chip(ref="U1", value="XR3301-3.3", **more):
    more = {"footprint": "Package_TO_SOT_SMD:SOT-23-5"} | more
    return part(ref, value, PINS, **more)


def replies():
    more = {"requirements": []}
    return FakeWorker({"pins:": pins_reply(), "facts:": facts_reply(), "more:": more})


@pytest.mark.parametrize(
    ("value", "link", "expected"),
    [
        ("LED_ADDR_Worldsemi_WS2812B", None, ["WS2812B"]),
        ("Module_XIAO-ESP32C3", "https://x.example/Getting_Started/", ["XIAO-ESP32C3"]),
        ("LED_1206", "https://x.example/a/LTST-C150CKT.pdf", ["LTST-C150CKT"]),
        ("Module_XIAO_Generic_SocketSMD", None, []),
        ("100nF", None, []),
        ("16MHz", None, []),
        ("SOT-23-5", None, []),
    ],
)
def test_part_names(value, link, expected):
    assert part_names(part("U1", value, PINS, datasheet=link)) == expected


@pytest.mark.parametrize(
    ("value", "text", "same"),
    [
        ("AP2112K-3.3TRG1", "AP2112 600mA CMOS LDO", True),
        ("STM32F042K6T6", "STM32F042x4 STM32F042x6 ARM-based", True),
        ("STM32F042K6T6", "STM32F405xx STM32F407xx", False),
        ("ESP32-S3-WROOM-1-N8", "ESP32-S3-WROOM-1 datasheet", True),
        ("ESP32-S3-WROOM-1-N8", "ESP32-C3 series", False),
        ("XIAO-ESP32C3", "ESP32-C3 Series Datasheet", False),
        ("TPS62160", "TPS62170 step-down", False),
        ("MCP2551-I/SN", "MCP2551 High-Speed CAN", True),
        ("LM358DR", "LM158, LM258, LM358", True),
    ],
)
def test_a_datasheet_must_name_the_part(value, text, same):
    assert names_part(text, chip(value=value)) is same


def test_only_clear_links_on_the_same_site_are_taken():
    page = """
      <a href="/files/XR3301_schematic.pdf">XR3301 schematic</a>
      <a href="https://evil.example/XR3301.pdf">Datasheet</a>
      <a href="file:///etc/XR3301.pdf">Datasheet</a>
      <a href="/files/other.pdf">Press release</a>
      <a href="/docs/generic.pdf">Data Sheet</a>
      <a href="https://cdn.vendor.example/XR3301.pdf#page=2"><b>XR3301</b> Datasheet (PDF)</a>
      <a href="http://[bad">datasheet pdf</a>
    """
    assert pdf_links(page, "https://www.vendor.example/p/xr3301", chip()) == [
        "https://cdn.vendor.example/XR3301.pdf",
        "https://www.vendor.example/docs/generic.pdf",
    ]


def test_site():
    assert site("wiki.vendor.com") == site("files.vendor.com") == "vendor.com"
    assert site("a.vendor.co.uk") != site("b.other.co.uk")


@pytest.fixture
def web(monkeypatch):
    pages, asked = {}, []

    async def get(url, *, transport=None):
        asked.append(url)
        if url not in pages:
            raise fetch.DatasheetError("HTTP 404")
        return pages[url], url

    monkeypatch.setattr(fetch, "get", get)
    pages["asked"] = asked
    return pages


LINK = "https://www.vendor.example/xr3301"
PDF = "https://cdn.vendor.example/ds.pdf"


async def test_product_page_leads_to_the_datasheet(web, tmp_path):
    web[LINK] = f'<a href="{PDF}">Datasheet</a>'.encode()
    web[PDF] = make_pdf(LDO_PAGES)
    board = design([chip(datasheet=LINK)], str(tmp_path / "b.x"))
    found = await gather_facts(board, replies(), tmp_path / "cache")
    assert found["U1"].source == found["U1"].pins[0].cite.source == PDF
    web["asked"].clear()
    assert await gather_facts(board, FakeWorker(), tmp_path / "cache") == found
    assert web["asked"] == []


async def test_a_report_about_the_part_is_not_its_datasheet(web, tmp_path):
    web[LINK] = f'<a href="{PDF}">XR3301 pdf</a>'.encode()
    web[PDF] = make_pdf([["XR3301 current draw in sleep mode", "Operating conditions: 25 C"]])
    with pytest.raises(fetch.DatasheetError, match="not a datasheet"):
        await sources.find_sheet(chip(datasheet=LINK), tmp_path, tmp_path / "cache")


async def test_linked_pdf_for_another_part_is_refused(web, tmp_path):
    web[LINK] = f'<a href="{PDF}">Datasheet</a>'.encode()
    web[PDF] = make_pdf([["QQ9999", "Absolute Maximum Ratings", "Pin Functions"]])
    board = design([chip(datasheet=LINK)], str(tmp_path / "b.x"))
    worker = FakeWorker()
    assert await gather_facts(board, worker, tmp_path / "cache") == {}
    assert worker.calls == []
    [note] = facts_notes(board, {}, tmp_path / "cache")
    assert "is for another part" in note
    assert "datasheets/XR3301-3.3.pdf" in note


async def test_links_get_the_same_address_checks(monkeypatch, tmp_path):
    page = httpx.Response(
        200, content=b'<a href="http://10.0.0.1.vendor.example/a.pdf">datasheet</a>'
    )
    table = {"www.vendor.example": "93.184.216.34", "10.0.0.1.vendor.example": "10.0.0.1"}

    async def resolve(self, host, port, **kwargs):
        return [(2, 1, 6, "", (table[host], port))]

    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", resolve)
    real, seen = fetch.get, []

    def answer(request):
        seen.append(request.url.host)
        return page

    async def get(url):
        return await real(url, transport=httpx.MockTransport(answer))

    monkeypatch.setattr(fetch, "get", get)
    with pytest.raises(fetch.DatasheetError, match="not a public address"):
        await sources.find_sheet(chip(datasheet=LINK), tmp_path, tmp_path / "cache")
    assert seen == ["93.184.216.34"]


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "datasheets").mkdir()
    return tmp_path / "datasheets"


@pytest.mark.parametrize("name", ["XR3301.pdf", "xr3301-3.3.PDF", "Vendor_XR3301_rev2.pdf"])
async def test_folder_is_used_first(web, folder, tmp_path, name):
    (folder / name).write_bytes(make_pdf(LDO_PAGES))
    board = design([chip(datasheet=LINK)], str(tmp_path / "b.x"))
    found = await gather_facts(board, replies(), tmp_path / "cache")
    assert found["U1"].source == f"datasheets/{name}"
    assert web["asked"] == []


async def test_folder_file_must_name_the_part(folder, tmp_path):
    (folder / "XR3301.pdf").write_bytes(make_pdf([["QQ9999 regulator"], [""], ["x"], ["XR3301"]]))
    (tmp_path / "secret.pdf").write_bytes(make_pdf(LDO_PAGES))
    (folder / "XR3301-3.3.pdf").symlink_to("/etc/hosts")
    board = design([chip()], str(tmp_path / "b.x"))
    assert await gather_facts(board, FakeWorker(), tmp_path / "cache") == {}
    [note] = facts_notes(board, {}, tmp_path / "cache")
    assert "does not name the part" in note


async def test_notes_rank_parts_and_name_the_file(tmp_path):
    parts = [
        part("D1", "LED_1206", {"1": ("K", None), "2": ("A", None)}),
        part("Q1", "BSS138", {n: ("x", None) for n in "123"}),
        chip("U2", "XR3301-3.3"),
        chip("U3", "XR3301-3.3"),
        part("U1", "BIG12345", {str(n): ("x", None) for n in range(40)}),
        part("R1", "10k", {"1": ("", None), "2": ("", None)}),
    ]
    board = design(parts, str(tmp_path / "b.x"))
    await gather_facts(board, FakeWorker(), tmp_path / "cache")
    notes = facts_notes(board, {}, tmp_path / "cache")
    assert [n.split(" ")[0] for n in notes] == ["U1", "U2", "Q1", "D1"]
    assert "U3 (XR3301-3.3)" in notes[1]
    assert "Add its datasheet as datasheets/XR3301-3.3.pdf" in notes[1]
    assert "set the MPN field" in notes[3]
    assert not any("R1" in n for n in notes)


def test_unlisted_pins_are_reported_as_not_checked(tmp_path):
    board = design([chip()], str(tmp_path / "b.x"))
    pins = [PinFact(number=n, name="x") for n in "1235"]
    facts = {"U1": PartFacts(mpn="XR3301", source="a", pins=pins)}
    [note] = facts_notes(board, facts, tmp_path)
    assert "pin 4 not checked" in note
    facts["U1"].pins = []
    [note] = facts_notes(board, facts, tmp_path)
    assert "pinout not checked" in note


def test_file_name_is_safe():
    assert file_to_add(chip(value="MCP2551-I/SN")) == "datasheets/MCP2551-I-SN.pdf"
