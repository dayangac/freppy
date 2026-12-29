from __future__ import annotations

import json
import os

import pytest

from freppy.parts import library, search_parts

FOOTPRINT = '(footprint "{name}" (version 20241229) (descr "{descr}"))'


@pytest.fixture
def parts(tmp_path, monkeypatch):
    """A small library, a cache folder of its own and a count of the files that were read."""
    folder = tmp_path / "libs/Demo.pretty"
    folder.mkdir(parents=True)
    write(folder, "Alpha", "zebra connector")
    write(folder, "Beta", "plain part")
    reads = []
    real = library._read_head
    monkeypatch.setattr(library, "_read_head", lambda p: reads.append(p.stem) or real(p))
    monkeypatch.setattr(library, "library_dirs", lambda: [tmp_path / "libs"])
    monkeypatch.setenv("FREPPY_CACHE", str(tmp_path / "cache"))
    library._index.cache_clear()
    yield folder, reads, tmp_path / "cache/footprints.json"
    library._index.cache_clear()


def write(folder, name, descr):
    (folder / f"{name}.kicad_mod").write_text(FOOTPRINT.format(name=name, descr=descr))


def names(query):
    library._index.cache_clear()
    return [h.name for h in search_parts(query) if h.kind == "kicad"]


def test_a_second_process_reads_no_footprint(parts):
    _, reads, _ = parts
    first = names("zebra")
    assert first == ["Alpha"] and sorted(reads) == ["Alpha", "Beta"]
    reads.clear()
    assert names("zebra") == first and reads == []


def test_a_changed_added_or_removed_file_is_noticed(parts):
    folder, _, _ = parts
    names("zebra")
    write(folder, "Beta", "zebra cable")
    os.utime(folder / "Beta.kicad_mod", ns=(1, 1))
    assert sorted(names("zebra")) == ["Alpha", "Beta"]
    write(folder, "Gamma", "zebra plug")
    assert sorted(names("zebra")) == ["Alpha", "Beta", "Gamma"]
    (folder / "Alpha.kicad_mod").unlink()
    assert sorted(names("zebra")) == ["Beta", "Gamma"]


@pytest.mark.parametrize("damage", ["", "[]", '{"digest": 1}', "digest", "short"])
def test_a_damaged_cache_is_rebuilt(parts, damage):
    _, _, stored = parts
    names("zebra")
    good = json.loads(stored.read_text())
    if damage == "digest":
        damage = json.dumps(good | {"texts": [1, 2]})
    elif damage == "short":
        damage = json.dumps(good | {"texts": ["zebra"]})
    stored.write_text(damage)
    assert names("zebra") == ["Alpha"]
    assert json.loads(stored.read_text()) == good


def test_an_unusable_cache_folder_is_no_error(parts, tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("FREPPY_CACHE", str(tmp_path / "file/below"))
    assert names("zebra") == ["Alpha"]
