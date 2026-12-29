import hashlib
import json

import pytest
from engine_helpers import World

from freppy.ingest import find_designs
from freppy.models import Board, PartFacts, Zone

URL = "https://example.com/u1.pdf"
SHEET = b'(kicad_sch (version 20250114) (uuid "a"))\r\n\xc3\xa9\r\n'
PDF = b"%PDF-1.4 test"


async def send(a, *files, **options):
    form = [("files", (name, content)) for name, content in files]
    return await a.http.post("/api/designs", files=form, **options)


def stored(root):
    return [p for p in (root / "uploads").rglob("*") if p.is_file()]


@pytest.fixture
def uploads(api):
    a = api()
    a.engine.modules._overrides["find_designs"] = find_designs
    return a


async def test_upload_is_stored_in_a_new_folder(uploads, tmp_path):
    first = await send(uploads, ("amp.kicad_sch", SHEET), ("amp.kicad_pro", b"{}"))
    second = await send(uploads, ("amp.kicad_sch", SHEET), ("amp.kicad_pro", b"{}"))
    assert first.status_code == 200, first.text
    one, two = first.json(), second.json()
    assert (one["name"], one["format"]) == ("amp", "kicad")
    assert one["path"].startswith("uploads/")
    assert one["path"] != two["path"]
    folder = (tmp_path / one["path"]).parent
    assert (folder / "amp.kicad_sch").read_bytes() == SHEET
    assert one["path"] in [d["path"] for d in (await uploads.http.get("/api/designs")).json()]


@pytest.mark.parametrize(
    "name",
    [
        "../x.kicad_sch",
        "a/../../x.kicad_sch",
        "a/../x.kicad_sch",
        "a//x.kicad_sch",
        "a/./x.kicad_sch",
        ".git/x.kicad_sch",
        "a/x.kicad_sch/",
        "a/" * 8 + "x.kicad_sch",
        "/tmp/x.kicad_sch",
        "a\\x.kicad_sch",
        ".x.kicad_sch",
        "x.zip",
        "x.tsx",
        "x.json",
        "x.kicad_sch.sh",
        "-x.kicad_sch",
        "",
        "x" * 200 + ".kicad_sch",
    ],
)
async def test_unsafe_names_and_types_are_refused(uploads, tmp_path, name):
    body = (
        f'--b\r\nContent-Disposition: form-data; name="f"; filename="{name}"\r\n\r\nx\r\n--b--\r\n'
    )
    kind = {"content-type": "multipart/form-data; boundary=b"}
    reply = await uploads.http.post("/api/designs", content=body.encode(), headers=kind)
    assert reply.status_code == 400
    assert stored(tmp_path) == []


async def test_upload_limits(uploads, tmp_path, monkeypatch):
    many = [(f"s{n}.kicad_sch", SHEET) for n in range(65)]
    assert (await send(uploads, *many)).status_code == 400
    same = await send(uploads, ("a.kicad_sch", SHEET), ("A.kicad_sch", SHEET))
    assert same.status_code == 400
    monkeypatch.setattr("freppy.server.app.MAX_UPLOAD_BYTES", 10)
    monkeypatch.setattr("freppy.server.app.MAX_FORM_FILES", 1)
    assert (await send(uploads, ("a.kicad_sch", b"x" * 5000))).status_code == 413
    assert stored(tmp_path) == []


async def test_a_project_may_bring_many_footprints(uploads):
    prints = [(f"lib.pretty/p{n}.kicad_mod", b"(footprint)") for n in range(1000)]
    assert (await send(uploads, ("a.kicad_sch", SHEET), *prints[:999])).status_code == 200
    assert (await send(uploads, ("a.kicad_sch", SHEET), *prints)).status_code == 400
    others = [(f"s{n}.kicad_sym", b"x") for n in range(64)]
    assert (await send(uploads, ("a.kicad_sch", SHEET), *others, *prints[:5])).status_code == 400


async def test_refused_project_leaves_nothing_behind(uploads, tmp_path):
    reply = await send(uploads, ("a.kicad_pro", b"{}"), ("b.kicad_pro", b"{}"),
                       ("a.kicad_sch", SHEET), ("b.kicad_sch", SHEET))  # fmt: skip
    assert reply.status_code == 400
    assert "one design" in reply.json()["detail"]
    assert list((tmp_path / "uploads").iterdir()) == []


async def test_linked_uploads_folder_is_refused(uploads, tmp_path, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (tmp_path / "uploads").symlink_to(outside)
    assert (await send(uploads, ("a.kicad_sch", SHEET))).status_code == 400
    assert list(outside.iterdir()) == []


async def test_forms_are_only_for_uploads(uploads):
    elsewhere = await uploads.http.post("/api/runs", files={"f": ("a.kicad_sch", SHEET)})
    assert elsewhere.status_code == 403
    assert (await uploads.http.post("/api/designs", json={})).status_code == 403
    evil = await send(uploads, ("a.kicad_sch", SHEET), headers={"origin": "http://evil.test"})
    assert evil.status_code == 403
    cut = await uploads.http.post(
        "/api/designs",
        content=b'--b\r\nContent-Disposition: form-data; filename="a.kicad_sch"\r\n\r\nx',
        headers={"content-type": "multipart/form-data; boundary=b"},
    )
    assert cut.status_code == 400


@pytest.mark.parametrize("place", ["workspace", "user"])
async def test_datasheet_comes_from_the_recorded_source(api, tmp_path, user_cache_folder, place):
    a = api(World())
    run_id = await a.start()
    await a.engine.wait(run_id)
    sources = {
        "U1": URL,
        "U2": "https://example.com/never-fetched.pdf",
        "U3": "../../../../etc/passwd",
        "U4": "sheets/u4.pdf",
        "U5": "tiny.kicad_sch",
    }
    path = tmp_path / ".freppy/runs" / run_id / "stages/facts.json"
    path = path if path.is_file() else next((tmp_path / ".freppy/runs" / run_id).rglob("facts*"))
    snap = json.loads(path.read_text())
    snap["output"] = {
        r: PartFacts(mpn="X", source=s).model_dump(mode="json") for r, s in sources.items()
    }
    path.write_text(json.dumps(snap))
    ingest = next((tmp_path / ".freppy/runs" / run_id).rglob("ingest*"))
    snap = json.loads(ingest.read_text())
    snap["output"]["source"] = str(tmp_path / "tiny.kicad_sch")
    ingest.write_text(json.dumps(snap))
    caches = {"workspace": tmp_path / ".freppy/cache", "user": user_cache_folder}
    cached = caches[place] / "pdf" / f"{hashlib.sha256(URL.encode()).hexdigest()}.pdf"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(PDF)
    (tmp_path / "sheets").mkdir()
    (tmp_path / "sheets/u4.pdf").write_bytes(PDF)

    async def get(ref):
        return await a.http.get(f"/api/runs/{run_id}/datasheets/{ref}")

    good = await get("U1")
    assert (good.status_code, good.content) == (200, PDF)
    assert good.headers["content-type"] == "application/pdf"
    assert (await get("U4")).content == PDF
    for ref in ("U2", "U3", "U5", "U9", "..%2F..%2Ftiny.kicad_sch"):
        assert (await get(ref)).status_code == 404, ref


async def test_upload_keeps_subfolders(uploads, tmp_path):
    reply = await send(uploads, ("amp/amp.kicad_sch", SHEET), ("amp/amp.kicad_pro", b"{}"),
                       ("amp/sheets/psu.kicad_sym", b"(kicad_symbol_lib)"))  # fmt: skip
    assert reply.status_code == 200, reply.text
    folder = (tmp_path / reply.json()["path"]).parent
    assert (folder / "sheets/psu.kicad_sym").is_file()
    assert folder.parent.parent == tmp_path / "uploads"


async def test_a_path_cannot_be_a_file_and_a_folder(uploads, tmp_path):
    reply = await send(uploads, ("a.kicad_sch", SHEET), ("A.kicad_sch/b.kicad_sch", SHEET))
    assert reply.status_code == 400
    assert stored(tmp_path) == []


async def test_design_leaves_fills_out_by_default(api):
    a = api()
    zone = Zone(net="GND", layers=["B.Cu"], filled={"B.Cu": [[(1, 2), (3, 4), (5, 6)]]})
    a.world.design.board = Board(zones=[zone])
    run_id = await a.start(repair=False)
    await a.engine.wait(run_id)
    url = f"/api/runs/{run_id}/design"
    assert (await a.http.get(url)).json()["board"]["zones"][0]["filled"] == {}
    full = (await a.http.get(url, params={"fills": "true"})).json()
    assert full["board"]["zones"][0]["filled"]["B.Cu"][0][2] == [5, 6]


def lib(name, uri, kind="KiCad"):
    return f'(lib (name "{name}")(type "{kind}")(uri "{uri}")(options "secret")(descr ""))'


async def test_library_tables_keep_only_libraries_of_the_upload(uploads, tmp_path):
    table = "(fp_lib_table (version 7)" + "".join([
        lib("Mine", "${KIPRJMOD}/Mine.pretty"),
        lib("Up", "${KIPRJMOD}/sub/../Mine.pretty"),
        lib("Out", "${KIPRJMOD}/../../../secret.pretty"),
        lib("Abs", "/etc/x.pretty"),
        lib("Web", "https://example.com/x.pretty"),
        lib("Var", "${KIPRJMOD}/${HOME}/x.pretty"),
        lib("Env", "${KICAD9_FOOTPRINT_DIR}/R.pretty"),
        lib("Db", "${KIPRJMOD}/x.kicad_dbl", "Database"),
    ]) + ")"  # fmt: skip
    reply = await send(
        uploads,
        ("amp.kicad_sch", SHEET),
        ("amp.kicad_pro", b"{}"),
        ("fp-lib-table", table.encode()),
        ("Mine.pretty/R_1,5x2=x.kicad_mod", b"(footprint x)"),
    )
    assert reply.status_code == 200, reply.text
    folder = (tmp_path / reply.json()["path"]).parent
    saved = (folder / "fp-lib-table").read_text()
    assert saved.count("(lib ") == 2
    for word in ("secret", "etc", "example.com", "HOME", "Database", "KICAD9"):
        assert word not in saved
    dropped = reply.json()["dropped"]
    assert [d.split("'")[1] for d in dropped] == ["Out", "Abs", "Web", "Var", "Env", "Db"]
    assert "outside the uploaded folder" in dropped[0]
    assert (folder / "Mine.pretty").is_dir()


async def test_table_in_a_subfolder_may_reach_the_upload_root_only(uploads, tmp_path):
    table = lib("Up", "${KIPRJMOD}/../libs/a.kicad_sym") + lib(
        "Out", "${KIPRJMOD}/../../a.kicad_sym"
    )
    reply = await send(uploads, ("p/amp.kicad_sch", SHEET), ("p/amp.kicad_pro", b"{}"),
                       ("p/sym-lib-table", f"(sym_lib_table {table})".encode()))  # fmt: skip
    assert [d.split("'")[1] for d in reply.json()["dropped"]] == ["Out"]


@pytest.mark.parametrize("table", [b"(fp_lib_table", b"\xff", b"(other)", b"", b"(" * 5000])
async def test_broken_tables_are_refused(uploads, tmp_path, table):
    reply = await send(uploads, ("amp.kicad_sch", SHEET), ("fp-lib-table", table))
    assert reply.status_code == 400
    assert stored(tmp_path) == []
