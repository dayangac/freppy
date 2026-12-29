from __future__ import annotations

import contextlib
import subprocess
from pathlib import Path

import pytest

from freppy.export import ExportError, fill, fill_zones

FONT = ": Font 'Bilderberg' not found; substituting 'Verdana Regular'."


@pytest.fixture
def kicad(monkeypatch, tmp_path):
    """A KiCad that ends with the given codes, one per call, and writes a file only after 0."""
    calls = []

    def setup(*codes, stderr=FONT):
        left = list(codes)

        def run(command, **more):
            calls.append(command)
            code = left.pop(0)
            if code == 0:
                Path(command[-1]).write_text("(kicad_pcb filled)")
            return subprocess.CompletedProcess(command, code, "", stderr)

        monkeypatch.setattr(fill.subprocess, "run", run)
        monkeypatch.setattr(fill, "_python", lambda: "python")
        monkeypatch.setattr(fill, "_major", lambda: 9)
        monkeypatch.setattr(fill, "kicad_environment", lambda: contextlib.nullcontext({}))
        source = tmp_path / "in.kicad_pcb"
        source.write_text("(kicad_pcb)")
        return source, tmp_path / "out.kicad_pcb", calls

    return setup


def test_a_missing_font_is_no_fault(kicad):
    source, target, calls = kicad(0)
    fill_zones(source, target)
    assert (target.read_text(), len(calls)) == ("(kicad_pcb filled)", 1)


def test_a_crash_of_kicad_is_tried_again(kicad):
    source, target, calls = kicad(-11, -11, 0)
    fill_zones(source, target)
    assert (target.is_file(), len(calls)) == (True, 3)


def test_a_lasting_crash_is_named_and_not_the_font(kicad):
    source, target, _ = kicad(-11, -11, -11)
    with pytest.raises(ExportError, match="KiCad crashed 3 times") as said:
        fill_zones(source, target)
    assert "Font" not in str(said.value)
    assert not target.exists()


def test_a_plain_failure_is_told_once(kicad):
    source, target, calls = kicad(1, stderr=f"OSError: no board\n{FONT}")
    with pytest.raises(ExportError, match="OSError: no board"):
        fill_zones(source, target)
    assert len(calls) == 1
