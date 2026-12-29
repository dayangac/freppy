from __future__ import annotations

from collections import Counter

from ...models import Finding
from .match import names
from .model import Change, Comparison

_COUNTED = {
    "part": ("part", "parts"),
    "net": ("net", "nets"),
    "copper": ("copper change", "copper changes"),
    "edge": ("change of the edge", "changes of the edge"),
    "rule": ("rule", "rules"),
    "board": ("change of the whole board", "changes of the whole board"),
}


def number(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or f'{one}s'}"


def headline(found: Comparison) -> str:
    kinds = Counter(c.kind for c in found.changes)
    parts = [number(kinds[k], *words) for k, words in _COUNTED.items() if kinds[k]]
    text = ", ".join(parts) if parts else "No change in parts, nets, copper, edge or rules"
    if found.findings:
        text += f"; findings: {len(found.findings.new)} new, {len(found.findings.gone)} gone"
    return text


def change_line(c: Change) -> str:
    where = f" on {c.layer}" if c.layer else ""
    about = "; ".join(c.lines) or ", ".join(c.what)
    return f"{c.name}{where}: {about}"


def finding_line(f: Finding) -> str:
    places = dict.fromkeys(
        (f"{x.ref}.{x.pin}" if x.pin else x.ref) if x.ref else x.net for x in f.locations
    )
    where = names([p for p in places if p], 4)
    return f"{f.severity} {f.title}" + (f" ({where})" if where and where not in f.title else "")


def text(found: Comparison) -> list[str]:
    """The comparison as plain lines. Names in it come from the designs, so they are untrusted."""
    out = [f"{found.a} -> {found.b}", headline(found)]
    titles = {"part": "Parts", "net": "Nets", "copper": "Copper", "edge": "Edge",
              "board": "Board", "rule": "Rules"}  # fmt: skip
    for kind, title in titles.items():
        lines = [change_line(c) for c in found.changes if c.kind == kind]
        if lines:
            out += ["", title, *(f"  {line}" for line in lines)]
    if f := found.findings:
        for word, listed in (("New findings", f.new), ("Gone findings", f.gone)):
            if listed:
                out += ["", word, *(f"  {finding_line(x)} [{x.id}]" for x in listed)]
        out += [f"Not run: {x}" for x in f.not_run]
    return out + [f"Note: {n}" for n in found.notes]
