import re
from pathlib import Path

import pytest

from bench import kicad
from freppy.ingest import IngestError

BENCH = Path(kicad.__file__).parent


def test_kicad_goes_through_the_protected_runner(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(kicad, "run_kicad_cli", lambda *a: seen.append(a) or a[2])
    out = tmp_path / "n.xml"
    assert kicad.run(["sch", "erc", "--format", "json", "a.kicad_sch"], out, 9) == out
    assert seen == [(["sch", "erc", "--format", "json"], Path("a.kicad_sch"), out, 9)]


def test_failures_become_kicad_errors(monkeypatch, tmp_path):
    def fail(*a):
        raise IngestError("bad file")

    monkeypatch.setattr(kicad, "run_kicad_cli", fail)
    with pytest.raises(kicad.KicadError, match="bad file"):
        kicad.run(["sch", "erc", "a.kicad_sch"], tmp_path / "x")


def test_nothing_in_bench_starts_kicad_itself():
    direct = re.compile(r"kicad-cli[\"']|KiCad\.app|find_kicad_cli|pcbnew")
    files = [p for p in BENCH.rglob("*.py") if "cache" not in p.parts and p != Path(__file__)]
    assert len(files) > 8
    assert [p.name for p in files if direct.search(p.read_text())] == []
