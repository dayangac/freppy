from __future__ import annotations

from pathlib import Path, PurePosixPath

from ..ingest.errors import IngestError
from ..ingest.sexpr import atom, children, parse

TABLES = {"fp-lib-table": "fp_lib_table", "sym-lib-table": "sym_lib_table"}
HERE = "${KIPRJMOD}/"


def _quote(text: str) -> str:
    flat = " ".join(text.split())
    return '"' + flat.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _why_unsafe(kind: str, uri: str, folder: PurePosixPath) -> str | None:
    if kind != "KiCad":
        return f"library type {kind or 'missing'} is not accepted"
    if not uri.startswith(HERE):
        return "it is not inside the project"
    rest = uri.removeprefix(HERE)
    if "$" in rest or "\\" in rest or "\0" in rest:
        return "its path is not plain"
    depth = list(folder.parts)
    for part in PurePosixPath(rest).parts:
        if part == "..":
            if not depth:
                return "it is outside the uploaded folder"
            depth.pop()
        elif part == "/":
            return "its path is not plain"
        else:
            depth.append(part)
    return None


def clean_table(name: str, content: bytes) -> tuple[bytes, list[str]]:
    """A library table with only the libraries of this upload, and what was left out.

    The table is written anew from the accepted fields, so nothing else in it survives.
    """
    path = PurePosixPath(name)
    try:
        tree = parse(content.decode("utf-8"))
    except (UnicodeDecodeError, IngestError, RecursionError) as exc:
        raise ValueError(f"{name} is not a readable library table: {exc}") from None
    tag = TABLES[path.name]
    if tree[0] != tag:
        raise ValueError(f"{name} is not a {path.name}")
    kept, dropped = [], []
    for entry in children(tree, "lib"):
        label, kind, uri = (atom(entry, field) for field in ("name", "type", "uri"))
        if why := _why_unsafe(kind, uri, path.parent):
            dropped.append(
                f"{name}: library {label[:80]!r} ({uri[:200]}) was left out, because {why}"
            )
            continue
        kept.append(
            f'  (lib (name {_quote(label)})(type "KiCad")(uri {_quote(uri)})(options "")(descr ""))'
        )
    return "\n".join([f"({tag}", "  (version 7)", *kept, ")", ""]).encode(), dropped


def is_table(name: str) -> bool:
    return Path(name).name in TABLES
