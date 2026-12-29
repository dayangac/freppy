from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

from ..ingest import IngestError, load
from ..models import Model, PartShape
from ..review.fetch import write_atomic
from .errors import PartError
from .kicad import PROJECT, find_footprint, library_dirs, load_file, project_files
from .legacy import load_legacy, table
from .placed import shape_of

_HEAD = 4096
_FORMAT = 1
MAX_OWN = 5000
_DESCR = re.compile(r'\((descr|tags)\s+"((?:[^"\\]|\\.)*)"')
_WORD = re.compile(r"[a-z0-9.]+")
_DESIGNS = (".json", ".kicad_pcb")


class PartHit(Model):
    """One search result. Pass `source` to `load_part`."""

    source: str
    name: str
    description: str = ""
    kind: str


def load_part(source: str | Path) -> PartShape:
    """Read a component footprint.

    `source` is a `.kicad_mod` path, `Library:Footprint`, `legacy:Name`, or a circuit-json or
    `.kicad_pcb` path followed by `#REF`.
    """
    text = str(source)
    if text.endswith(".kicad_mod"):
        path = Path(text).expanduser()
        if not path.is_file():
            raise PartError(f"{text} does not exist")
        return load_file(path)
    file, _, ref = text.partition("#")
    if file.endswith(_DESIGNS):
        path = Path(file).expanduser()
        if not path.is_file():
            raise PartError(f"{file} does not exist")
        try:
            return shape_of(load(path), ref or None, text)
        except IngestError as e:
            raise PartError(str(e)) from None
    library, colon, name = text.partition(":")
    if not colon:
        if text in table():
            return load_legacy(text)
        raise PartError(f"{text[:120]!r} is not a part file, 'Library:Footprint' or legacy part")
    if library == "legacy":
        return load_legacy(name)
    if path := find_footprint(library, name):
        return load_file(path, text)
    where = ", ".join(map(str, library_dirs())) or "no KiCad footprint folder on this machine"
    raise PartError(f"no footprint {text[:120]!r} (looked in {where})")


def _read_head(path: Path) -> str:
    try:
        with path.open("rb") as f:
            text = f.read(_HEAD).decode("utf-8", "replace")
    except OSError:
        return ""
    return " ".join(m[2] for m in _DESCR.finditer(text)).replace('\\"', '"')


def _footprint_files(roots: tuple[Path, ...]) -> tuple[dict[str, Path], str]:
    """Every library footprint, and a digest that changes when any of the files does."""
    found: dict[str, Path] = {}
    digest = hashlib.sha256(f"footprints {_FORMAT} {_HEAD}".encode())
    for root in roots:
        for library in sorted(root.glob("*.pretty")):
            for entry in sorted(os.scandir(library), key=lambda e: e.name):
                if entry.name.endswith(".kicad_mod"):
                    info = entry.stat()
                    digest.update(f"{entry.path}\0{info.st_mtime_ns}\0{info.st_size}\n".encode())
                    found.setdefault(f"{library.stem}:{entry.name[:-10]}", Path(entry.path))
    return found, digest.hexdigest()


def _descriptions(found: dict[str, Path], digest: str) -> list[str]:
    # Imported here because the engine package loads much more than the cache folder.
    from ..engine.cache import user_cache

    stored = user_cache() / "footprints.json"
    try:
        data = json.loads(stored.read_bytes())
        texts = data["texts"]
        if (
            data["digest"] == digest
            and len(texts) == len(found)
            and all(isinstance(t, str) for t in texts)
        ):
            return texts
    except (OSError, ValueError, KeyError, TypeError):
        pass
    with ThreadPoolExecutor(8) as pool:
        texts = [t[:300] for t in pool.map(_read_head, found.values(), chunksize=64)]
    # The cache only saves time, so a full or read-only disk is no error.
    with contextlib.suppress(OSError):
        write_atomic(stored, json.dumps({"digest": digest, "texts": texts}).encode())
    return texts


@lru_cache(maxsize=4)
def _index(roots: tuple[tuple[Path, int], ...]) -> list[tuple[PartHit, str, str]]:
    found, digest = _footprint_files(tuple(root for root, _ in roots))
    texts = _descriptions(found, digest)
    hits = [
        PartHit(source=key, name=key.partition(":")[2], description=text, kind="kicad")
        for key, text in zip(found, texts, strict=True)
    ]
    hits += [
        PartHit(source=f"legacy:{k}", name=k, description=v["description"][:300], kind="legacy")
        for k, v in table().items()
    ]
    return [(h, h.source.lower(), h.description.lower()) for h in hits]


def _stamp(root: Path) -> int:
    return root.stat().st_mtime_ns


def _own_parts() -> list[tuple[PartHit, str, str]]:
    """Read anew every time, so a part is found as soon as it is saved."""
    hits = [
        PartHit(source=f"{PROJECT}:{p.stem}", name=p.stem, description=_read_head(p)[:300],
                kind=PROJECT)
        for p in project_files()[:MAX_OWN]
    ]  # fmt: skip
    return [(h, h.source.lower(), h.description.lower()) for h in hits]


def _score(words: list[str], name: str, text: str) -> float:
    total = 0.0
    parts = set(_WORD.findall(name.replace("_", " ")))
    for word in words:
        if word in parts:
            total += 4
        elif any(p.startswith(word) for p in parts):
            total += 3
        elif word in name:
            total += 2
        elif re.search(rf"(?<![a-z0-9]){re.escape(word)}", text):
            total += 1.5
        elif word in text:
            total += 0.5
        else:
            total -= 3
    return total


def search_parts(query: str, limit: int = 20) -> list[PartHit]:
    """Best matches first over the installed KiCad libraries, the legacy parts and the saved ones."""
    words = list(dict.fromkeys(w.strip(".") for w in _WORD.findall(query.lower()[:200])))
    words = [w for w in words if w][:12]
    if not words or limit <= 0:
        return []
    index = _index(tuple((root, _stamp(root)) for root in library_dirs())) + _own_parts()
    ranked = []
    for hit, name, text in index:
        score = _score(words, name, text)
        if score > 0:
            ranked.append((-score, len(name), name, hit))
    ranked.sort(key=lambda r: r[:3])
    return [r[3].model_copy() for r in ranked[:limit]]
