"""Fetch pinned commits as plain data and build hint-free case folders.

`python -m bench.corpus build|verify [cases]`
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

import httpx

from . import inject
from .cases import CACHE, PRIVATE, Case, Source, load_cases, seal, select, store
from .kicad import NetDiff, Netlist, diff, netlist
from .sexp import Node, edit, parse, quote

BUILD_VERSION = 3
_GIT = ["git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.ext.allow=never"]
_AGENT = {"User-Agent": "Mozilla/5.0 (compatible; datasheet-fetch)"}
# Board text that names the project or its revision would let a model recall the fix.
_IDENTITY = re.compile(
    r"\brev\b|\brevision\b|copyright|https?:|www\.|\.(?:com|org|io|dev|net)\b|\bv\d",
    re.IGNORECASE,
)
_MAX_PDF = 40 * 1024 * 1024


def _git(args: list[str], cwd: Path | None = None) -> bytes:
    env = {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"}
    done = subprocess.run([*_GIT, *args], cwd=cwd, env=env, capture_output=True, check=False)
    if done.returncode:
        raise RuntimeError(f"git {args[0]}: {done.stderr.decode(errors='replace')[-300:]}")
    return done.stdout


def repo_dir(repo: str) -> Path:
    """A bare, blobless clone: no checkout, so nothing in the repository can run."""
    path = PRIVATE / "repos" / re.sub(r"\W+", "_", repo.removeprefix("https://"))
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        _git(["clone", "-q", "--bare", "--filter=blob:none", repo, str(tmp)])
        tmp.rename(path)
    return path


def tree(repo: Path, commit: str, folder: str) -> dict[str, str]:
    """Regular files under a folder, as path relative to it -> blob id."""
    spec = f"{commit}:{folder}" if folder not in ("", ".") else commit
    found = {}
    for line in _git(["ls-tree", "-r", "-z", spec], repo).decode().split("\0"):
        if not line:
            continue
        meta, path = line.split("\t", 1)
        mode, _, blob = meta.split()
        if mode in ("100644", "100755") and ".." not in PurePosixPath(path).parts:
            found[path] = blob
    return found


def _sheet_files(node: Node) -> list[str]:
    names = []
    for sheet in node.children("sheet"):
        for prop in sheet.children("property"):
            if prop.value(1) in ("Sheetfile", "Sheet file"):
                names.append(prop.value(2))
    return names


def fetch(source: Source, out: Path) -> Path:
    """Write the schematic, its sheets, the board and the project file. Returns the schematic."""
    repo = repo_dir(source.repo)
    root = PurePosixPath(source.schematic)
    files = tree(repo, source.commit, str(root.parent))

    def write(name: str) -> bytes:
        data = _git(["cat-file", "blob", files[name]], repo)
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return data

    todo, done = [root.name], set()
    while todo:
        name = todo.pop()
        if name in done:
            continue
        done.add(name)
        node = parse(write(name).decode())
        todo += [str(PurePosixPath(name).parent / s) for s in _sheet_files(node)]
    for suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        if root.stem + suffix in files:
            write(root.stem + suffix)
    return out / root.name


def _unlink(text: str) -> str:
    """freppy would download linked datasheets, which the plain agent cannot do."""
    return re.sub(r'https?://[^\s"\\]*', "", text)


def _clean_schematic(text: str, project: str, sheets: dict[str, str]) -> str:
    root = parse(text)
    changes = [(n.start, n.end, "") for n in root.children("title_block")]
    for symbol in root.walk("symbol"):
        for prop in symbol.children("property"):
            if prop.value(1) == "Datasheet":
                part = next((p for p in symbol.children("property") if p.value(1) == "Value"), None)
                path = sheets.get(part.value(2), "") if part and symbol.child("lib_id") else ""
                atom = prop.atoms()[2]
                changes.append((atom.start, atom.end, quote(path)))
    for node in root.walk("project"):
        if node.value(1) == project:
            atom = node.atoms()[1]
            changes.append((atom.start, atom.end, '"design"'))
    return edit(text, changes)


def _clean_board(text: str) -> str:
    root = parse(text)
    changes = [(n.start, n.end, "") for n in root.children("title_block")]
    for node in root.children("gr_text"):
        atom = node.atoms()[1]
        if _IDENTITY.search(atom.text):
            changes.append((atom.start, atom.end, '"TEXT"'))
    return edit(text, changes)


def sanitise(schematic: Path, sheets: dict[str, str]) -> Path:
    """Remove project identity and revision text, and point datasheets at the local copies."""
    folder, project = schematic.parent, schematic.stem
    for path in sorted(folder.rglob("*.kicad_sch")):
        path.write_text(_unlink(_clean_schematic(path.read_text(), project, sheets)))
    for path in folder.glob("*.kicad_pcb"):
        path.write_text(_unlink(_clean_board(path.read_text())))
    for path in folder.glob("*.kicad_pro"):
        data = json.loads(path.read_text())
        data.get("meta", {}).pop("filename", None)
        data.pop("text_variables", None)
        path.write_text(json.dumps(data, indent=2))
    for path in list(folder.glob(f"{project}.kicad_*")):
        path.rename(folder / f"design{path.suffix}")
    return folder / "design.kicad_sch"


def datasheet(url: str, sha256: str, folder: Path = CACHE) -> Path:
    path = folder / "datasheets" / f"{sha256}.pdf"
    if not path.exists():
        content = download_pdf(url)
        if hashlib.sha256(content).hexdigest() != sha256:
            raise RuntimeError(f"datasheet changed since it was pinned: {url}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return path


def download_pdf(url: str) -> bytes:
    with httpx.stream("GET", url, headers=_AGENT, follow_redirects=True, timeout=60) as r:
        r.raise_for_status()
        body = bytearray()
        for chunk in r.iter_bytes():
            body += chunk
            if len(body) > _MAX_PDF:
                raise RuntimeError("datasheet is too large")
    if b"%PDF-" not in body[:1024]:
        raise RuntimeError("not a PDF")
    return bytes(body)


def _same(a: Netlist, b: Netlist) -> bool:
    return (a.parts, a.pins) == (b.parts, b.pins)


def build(case: Case) -> Path:
    """The folder a tool under test may see: design files and datasheets, nothing else."""
    used = case.model_dump_json(
        include={"id", "source", "datasheets", "injection", "schematic_only"}
    )
    key = hashlib.sha256(f"{BUILD_VERSION}{used}".encode()).hexdigest()[:16]
    out = store(case) / "built" / f"{case.id}-{key}"
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".build-") as tmp:
        folder, work = Path(tmp) / "case", Path(tmp) / "work"
        work.mkdir()
        original = fetch(case.source, folder)
        before = netlist(original, work)
        paths = {v: f"datasheets/{d.name}" for d in case.datasheets for v in d.values}
        schematic = sanitise(original, paths)
        if case.schematic_only or case.injection:
            for path in folder.glob("design.kicad_pcb"):
                path.unlink()
        clean = netlist(schematic, work)
        if not _same(before, clean):
            raise RuntimeError(f"{case.id}: cleaning changed the netlist")
        if case.injection:
            fault = case.injection
            truth = inject.apply(schematic, fault.op, fault.seed, work, fault.args)
            if [t.model_dump() for t in case.truths] != [truth.model_dump()]:
                raise RuntimeError(f"{case.id}: injection does not reproduce the recorded truth")
        for sheet in case.datasheets:
            target = folder / "datasheets" / sheet.name
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(datasheet(sheet.url, sheet.sha256, store(case)), target)
        folder.rename(out)
    return out


def _pin(text: str) -> tuple[str, str]:
    ref, _, pin = text.partition(".")
    return ref, pin


def check_proof(case: Case, faulty: Netlist, change: NetDiff | None) -> list[str]:
    """Problems with the recorded ground truth, judged from the netlists alone."""
    problems = []
    for truth in case.truths:
        for ref in truth.refs:
            if ref not in faulty.parts:
                problems.append(f"{truth.id}: {ref} is not in the faulty design")
        for pin in truth.pins:
            if _pin(pin) not in faulty.pins:
                problems.append(f"{truth.id}: pin {pin} is not in the faulty design")
        for net in truth.nets:
            if not faulty.net(net):
                problems.append(f"{truth.id}: net {net!r} is not in the faulty design")
        proof = truth.proof
        for pin in proof.unconnected:
            if len(faulty.net(faulty.pins.get(_pin(pin), ""))) > 1:
                problems.append(f"{truth.id}: {pin} is connected")
        for pair in proof.joined:
            a, b = pair.split("=")
            nets = [faulty.pins.get(_pin(x), x) for x in (a, b)]
            if nets[0] != nets[1]:
                problems.append(f"{truth.id}: {pair} is not one net")
        if change:
            problems += [
                f"{truth.id}: {p} did not move" for p in proof.moved if _pin(p) not in change.moved
            ]
            problems += [f"{truth.id}: {r} not added" for r in proof.added if r not in change.added]
            problems += [
                f"{truth.id}: {r} not changed" for r in proof.changed if r not in change.changed
            ]
        if truth.evidence == "netlist-diff" and not (
            change and (proof.moved or proof.added or proof.changed)
        ):
            problems.append(f"{truth.id}: no netlist proof recorded")
        supported = proof.unconnected or proof.joined
        if truth.evidence == "author-report" and not (supported and case.evidence):
            problems.append(f"{truth.id}: author report without netlist support")
    return problems


def verify(case: Case) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="bench-verify-") as tmp:
        work = Path(tmp)
        if case.injection:
            build(case)
            return []
        faulty = netlist(fetch(case.source, work / "a"), work)
        change = None
        if case.fixed:
            change = diff(faulty, netlist(fetch(case.fixed, work / "b"), work))
        return check_proof(case, faulty, change)


def main() -> None:
    parser = argparse.ArgumentParser(prog="bench.corpus")
    parser.add_argument("action", choices=["build", "verify", "seal"])
    parser.add_argument("cases", nargs="?", default="all")
    parser.add_argument("--reason", help="why the held-out cases changed, for seal")
    args = parser.parse_args()
    if args.action == "seal":
        if not args.reason:
            parser.error("seal needs --reason")
        print("sealed" if seal(args.reason) else "unchanged")
        return
    failed = 0
    for case in select(load_cases(), args.cases):
        if args.action == "build":
            print(case.id, build(case))
            continue
        problems = verify(case)
        failed += bool(problems)
        print(case.id, "ok" if not problems else "; ".join(problems))
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
