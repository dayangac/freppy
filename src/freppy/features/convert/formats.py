from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

from .errors import ConvertError
from .lands import Land, lands_of
from .model import Component, Output, filename, identifier, need_copper


@dataclass(frozen=True)
class Format:
    """An output, and the reader that proves it. The reader shares no code with the writer."""

    id: str
    label: str
    suffix: str
    language: str
    write: Callable[[Component], tuple[str, list[str]]]
    read: Callable[[str], list[Land]]
    judge: str
    openings: bool = False


def _kicad(part: Component) -> tuple[str, list[str]]:
    from .writers import kicad

    return kicad.write(part, status=part.unproven)


def _read_kicad(text: str) -> list[Land]:
    from .judge import judge_text

    return judge_text(text)


def _python(part: Component) -> tuple[str, list[str]]:
    from .writers import program

    return program.write_python(part)


def _read_python(text: str) -> list[Land]:
    from .readers import program

    return lands_of(program.convert_python("part", text, "proof").shape)


def _json(part: Component) -> tuple[str, list[str]]:
    from .writers import program

    return program.write_json(part)


def _read_json(text: str) -> list[Land]:
    from .readers import program

    return lands_of(program.convert_json(json.loads(text), "proof").shape)


def _tscircuit(part: Component) -> tuple[str, list[str]]:
    from .writers import tscircuit

    return tscircuit.write(part)


def _read_tscircuit(text: str) -> list[Land]:
    from .readers import tsx

    return lands_of(tsx.convert(*_only(tsx.find(text)), "proof").shape)


def _svgpcb(part: Component) -> tuple[str, list[str]]:
    from .writers import svgpcb

    return svgpcb.write(part)


def _read_svgpcb(text: str) -> list[Land]:
    from .readers import svgpcb

    return lands_of(svgpcb.convert(*_only(list(svgpcb.find(text).items())), "proof").shape)


def _legacy(part: Component) -> tuple[str, list[str]]:
    from .writers import legacy

    return legacy.write(part)


def _read_legacy(text: str) -> list[Land]:
    from .readers import legacy

    return lands_of(legacy.convert(_only(legacy.find(text)), text, "proof").shape)


def _svg(part: Component) -> tuple[str, list[str]]:
    from .writers import svg

    return svg.write(part)


def _read_svg(text: str) -> list[Land]:
    from .readers import svg

    return svg.lands(text)


def _only(found: list):
    if len(found) != 1:
        raise ConvertError(f"{len(found)} parts in the file instead of one")
    return found[0]


FORMATS = {
    f.id: f
    for f in (
        Format("kicad", "KiCad", ".kicad_mod", "kicad", _kicad, _read_kicad, "KiCad", True),
        Format("frep", "FRep", ".frep.py", "python", _python, _read_python, "second reader"),
        Format("frep-json", "FRep JSON", ".frep.json", "json", _json, _read_json, "second reader"),
        Format(
            "tscircuit", "tscircuit", ".tsx", "tsx", _tscircuit, _read_tscircuit, "second reader"
        ),
        Format("svg-pcb", "SVG-PCB", ".svgpcb.js", "js", _svgpcb, _read_svgpcb, "second reader"),
        Format("pcb.py", "pcb.py", ".py", "python", _legacy, _read_legacy, "second reader"),
        Format("svg", "SVG", ".svg", "xml", _svg, _read_svg, "second reader"),
    )
}


def format_of(name: str) -> Format:
    if found := FORMATS.get(name.lower()):
        return found
    raise ConvertError(f"no format {name[:40]!r}; choose one of {', '.join(FORMATS)}")


def write(part: Component, name: str) -> Output:
    found = format_of(name)
    need_copper(part)
    text, lost = found.write(part)
    base = identifier(part.name) if found.id == "pcb.py" else filename(part.name)
    return Output(format=found.id, filename=base + found.suffix, text=text, left_out=lost)
