from __future__ import annotations

import json
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ...ingest import IngestError, load
from ...models import Design
from ...parts import PartError, load_part
from ...parts.kicad import PROJECT, find_footprint
from ...parts.placed import shape_of
from .errors import ConvertError
from .lands import without_hairs
from .model import Component

MAX_BYTES = 30_000_000
MAX_PARTS = 5000
FOREIGN = {".pcblib": ("ALTIUM_DESIGNER", "Altium")}
SUFFIXES = (
    ".kicad_mod",
    ".kicad_pcb",
    ".json",
    ".tsx",
    ".jsx",
    ".ts",
    ".js",
    ".py",
    ".lbr",
    *FOREIGN,
)
KICAD_LICENCE = (
    "KiCad's libraries are CC-BY-SA 4.0 with an exception for finished designs. If you pass this "
    "part on by itself, name KiCad and keep the licence."
)


@dataclass(frozen=True)
class Opened:
    """A file that was understood: what it is, its parts, and how to read one."""

    kind: str
    parts: list[str]
    read: Callable[[str], Component]


def _text(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ConvertError("the file is not UTF-8 text") from None


def _json(content: bytes) -> object:
    try:
        return json.loads(content)
    except (ValueError, RecursionError):
        raise ConvertError("the file is not valid JSON") from None


def placed(design: Design, ref: str | None, source: str) -> Component:
    """A part lifted off a board."""
    try:
        shape = shape_of(design, ref, f"{source}#{ref}")
    except PartError as e:
        raise ConvertError(str(e)) from None
    lost = ["silkscreen", "texts", "3D models"]
    return Component(
        shape=without_hairs(shape), lost=lost, origin="board", openings=design.format == "kicad"
    )


def _placed(content: bytes, name: str, suffix: str, kind: str) -> Opened:
    with tempfile.TemporaryDirectory(prefix="convert-") as tmp:
        path = Path(tmp) / f"file{suffix}"
        path.write_bytes(content)
        try:
            design = load(path)
        except IngestError as e:
            raise ConvertError(str(e)) from None
    pads = design.board.pads if design.board else []
    refs = list(dict.fromkeys(p.ref for p in pads if p.ref))
    return Opened(kind, refs, lambda ref: placed(design, ref, name))


def _from_json(content: bytes, name: str) -> Opened:
    from .readers import easyeda, program, svgpcb

    data = _json(content)
    if program.is_json(data):
        title = str(data.get("name") or "part")
        return Opened("FRep", [title], lambda _: program.convert_json(data, name))
    if easyeda.is_easyeda(data):
        found = easyeda.find(data)
        return Opened("EasyEDA", found, lambda part: easyeda.convert(part, data, name))
    if isinstance(data, list) and any(isinstance(e, dict) and "type" in e for e in data):
        return _placed(content, name, ".json", "circuit-json")
    if isinstance(data, dict) and data and all(
        isinstance(v, dict) and "shape" in v and "pos" in v for v in data.values()
    ):  # fmt: skip
        return Opened("SVG-PCB", ["part"], lambda part: svgpcb.convert(part, data, name))
    raise ConvertError("the JSON file is no part that freppy knows")


def _from_script(text: str, name: str) -> Opened:
    from .readers import svgpcb, tsx

    if found := dict(reversed(tsx.find(text))):
        return Opened("tscircuit", list(reversed(found)),
                      lambda part: tsx.convert(part, found[part], name))  # fmt: skip
    if pads := svgpcb.find(text):
        return Opened("SVG-PCB", list(pads), lambda part: svgpcb.convert(part, pads[part], name))
    raise ConvertError("the file has no <footprint> and no footprint({...}) with pads written out")


def _from_python(text: str, name: str) -> Opened:
    from .readers import legacy, program

    if program.is_python(text):
        stem = Path(name).name.removesuffix(".py").removesuffix(".frep")
        return Opened("FRep", [stem], lambda part: program.convert_python(part, text, name))
    return Opened("pcb.py", legacy.find(text), lambda part: legacy.convert(part, text, name))


@lru_cache(maxsize=4)
def _imported(content: bytes, kind: str, suffix: str) -> dict[str, str]:
    from .judge import import_library

    with tempfile.TemporaryDirectory(prefix="convert-") as tmp:
        path = Path(tmp) / f"library{suffix}"
        path.write_bytes(content)
        rows = import_library(path, kind, Path(tmp) / "out.pretty")
        return {name: file.read_text(encoding="utf-8") for file, name in rows}


def _foreign(content: bytes, name: str, suffix: str) -> Opened:
    from .readers import kicad

    plugin, label = FOREIGN[suffix]
    texts = _imported(content, plugin, suffix)

    def read(part: str) -> Component:
        found = kicad.convert(part, texts[part], name)
        found.shape.warnings.append(f"read by KiCad's own {label} importer")
        return found

    return Opened(label, list(texts), read)


def open_file(content: bytes, name: str) -> Opened:
    """Say what a file holds. The content decides together with the ending; nothing is run."""
    if len(content) > MAX_BYTES:
        raise ConvertError(f"the file is larger than {MAX_BYTES // 1_000_000} MB")
    suffix = Path(name).suffix.lower()
    if suffix == ".kicad_mod":
        from .readers import kicad

        text = _text(content)
        title = kicad.name_of(text, Path(name).stem)
        opened = Opened("KiCad", [title], lambda part: kicad.convert(part, text, name))
    elif suffix == ".kicad_pcb":
        opened = _placed(content, name, suffix, "KiCad board")
    elif suffix == ".json":
        opened = _from_json(content, name)
    elif suffix in (".tsx", ".jsx", ".ts", ".js"):
        opened = _from_script(_text(content), name)
    elif suffix == ".py":
        opened = _from_python(_text(content), name)
    elif suffix == ".lbr" and content.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<"):
        from .readers import eagle

        opened = Opened(
            "Eagle", eagle.find(content), lambda part: eagle.convert(part, content, name)
        )
    elif suffix == ".lbr":
        raise ConvertError(
            "this Eagle library is older than version 6; save it again in Eagle 6 or newer"
        )
    elif suffix in FOREIGN:
        opened = _foreign(content, name, suffix)
    else:
        raise ConvertError(f"no reader for {suffix or 'a file without an ending'}; "
                           f"known are {', '.join(SUFFIXES)}")  # fmt: skip
    if not opened.parts:
        raise ConvertError("the file has no parts with pads")
    if len(opened.parts) > MAX_PARTS:
        raise ConvertError(f"the file has more than {MAX_PARTS} parts")
    return opened


def read_part(opened: Opened, name: str | None) -> Component:
    if name is None:
        if len(opened.parts) != 1:
            some = ", ".join(opened.parts[:12])
            raise ConvertError(f"the file has {len(opened.parts)} parts; choose one: {some}")
        name = opened.parts[0]
    if name not in opened.parts:
        raise ConvertError(f"no part {name[:80]!r} in the file")
    try:
        part = opened.read(name)
    except ConvertError:
        raise
    except (PartError, IngestError, ValueError) as e:
        raise ConvertError(_short(e)) from None
    except (KeyError, IndexError, TypeError, AttributeError, OverflowError, RecursionError) as e:
        raise ConvertError(f"the part is damaged ({type(e).__name__})") from None
    part.origin = part.origin or ("datasheet" if part.unproven else opened.kind)
    return part


def _short(error: Exception) -> str:
    """The first sentence of a validation error, not its whole report."""
    errors = getattr(error, "errors", None)
    if callable(errors) and (rows := errors()):
        return str(rows[0].get("msg", "")).removeprefix("Value error, ")[:300]
    return str(error)[:300]


def installed(source: str) -> Component:
    """A part from `search_parts`: `Library:Name`, `project:Name` or `legacy:Name`."""
    from .readers import kicad

    library, _, name = source.partition(":")
    if library != "legacy" and name and (path := find_footprint(library, name)):
        part = kicad.convert(name, path.read_text(encoding="utf-8", errors="replace"), source)
        own = library == PROJECT and ".freppy" in path.parts
        part.origin = "your parts" if own else "KiCad library"
        return part
    try:
        return Component(shape=load_part(source), origin="first freppy", openings=False)
    except PartError as e:
        raise ConvertError(str(e)) from None
