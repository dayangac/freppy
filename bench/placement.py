"""Choose and prepare the boards for the placement test by the rule in PLACEMENT.md.

`python -m bench.placement choose|prepare`
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from freppy.ingest import IngestError, load
from freppy.models import Design

from .cases import CACHE, CORPUS, PRIVATE, load_cases
from .corpus import _git, repo_dir
from .kicad import KicadError
from .kicad import run as kicad
from .sexp import Node, edit, parse

SEARCHES = ["topic:kicad", "topic:kicad-pcb", "topic:open-hardware kicad"]
LICENCES = {
    "MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "CC-BY-4.0", "CC0-1.0", "Unlicense",
    "CERN-OHL-P-2.0",
}  # fmt: skip
TEST, PRACTICE = 20, 3
LISTED = CORPUS / "placement.json"
_CONNECTOR = re.compile(r"(?:J|P|CN|X|USB)\d")
_IGNORED = re.compile(r"(?:FID|H|MH|LOGO|G|REF|KIBUZZARD|TP)[*\d]*", re.IGNORECASE)
_MAX_BOARD = 30_000_000


def rank(text: str) -> str:
    return hashlib.sha256(f"freppy-placement-1:{text}".encode()).hexdigest()


def pool(pages: tuple[int, ...]) -> list[dict]:
    found: dict[str, dict] = {}
    for query in SEARCHES:
        for page in pages:
            args = ["-f", f"q={query}", "-f", "sort=stars", "-f", "per_page=100"]
            done = subprocess.run(
                ["gh", "api", "-X", "GET", "search/repositories", *args, "-f", f"page={page}"],
                capture_output=True,
                text=True,
                check=True,
            )
            for repo in json.loads(done.stdout)["items"]:
                found[repo["full_name"]] = repo
            time.sleep(3)
    used = {c.source.repo.removeprefix("https://github.com/") for c in load_cases()}
    return sorted(
        (
            r
            for r in found.values()
            if not (r["fork"] or r["mirror_url"])
            and (r["license"] or {}).get("spdx_id") in LICENCES
            and r["full_name"] not in used
        ),
        key=lambda r: rank(r["full_name"]),
    )


def _reference(footprint: Node) -> str:
    for prop in footprint.children("property"):
        if prop.value(1) == "Reference":
            return prop.value(2)
    for text in footprint.children("fp_text"):
        if text.value(1) == "reference":
            return text.value(2)
    return ""


def _at_text(footprint: Node) -> str:
    return " ".join(a.text for a in footprint.child("at").atoms()[1:])


def parts(root: Node) -> dict[str, Node]:
    return {
        ref: f
        for f in root.children("footprint")
        if f.child("pad") and (ref := _reference(f)) and not _IGNORED.fullmatch(ref)
    }


def _courtyard(footprint: Node) -> list[Node]:
    shapes = footprint.children("fp_line", "fp_rect", "fp_circle", "fp_poly", "fp_arc")
    return [s for s in shapes if (y := s.child("layer")) and y.value(1).endswith(".CrtYd")]


def _area(points: list[tuple[float, float]]) -> float:
    pairs = zip(points, points[1:] + points[:1], strict=True)
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs)) / 2


def awkward(design: Design, footprints: dict[str, Node]) -> bool:
    outline = design.board.outline if design.board else []
    points = [tuple(p) for p in (outline[0] if outline and isinstance(outline[0], list) else [])]
    if len(points) > 2:
        xs, ys = zip(*points, strict=True)
        if _area(points) < 0.9 * (max(xs) - min(xs)) * (max(ys) - min(ys)):
            return True
    round_ones = sum(any(s.tag == "fp_circle" for s in _courtyard(f)) for f in footprints.values())
    return round_ones >= 0.1 * len(footprints)


def reject(path: Path) -> str:
    """Why a board fails the rule, or an empty string."""
    root = parse(path.read_text())
    version = int(root.child("version").value(1))
    if not 20211014 <= version <= 20241229:
        return "format"
    found = parts(root)
    if not 10 <= len(found) <= 100:
        return "part count"
    if not list(root.children("segment")):
        return "no tracks"
    if sum(bool(_courtyard(f)) for f in found.values()) < 0.9 * len(found):
        return "courtyards"
    try:
        design = load(path)
    except IngestError as exc:
        return f"not loaded: {str(exc)[:80]}"
    if not design.board or not design.board.outline:
        return "no outline"
    if sum(len(n.nodes) > 1 for n in design.nets) < 5:
        return "nets"
    with tempfile.TemporaryDirectory(prefix="place-") as tmp:
        try:
            report = kicad(["pcb", "drc", "--format", "json", str(path)], Path(tmp) / "drc.json")
        except KicadError:
            return "DRC failed"
        if any(
            v["type"] == "invalid_outline" for v in json.loads(report.read_text())["violations"]
        ):
            return "outline not closed"
    return ""


def _boards(repo: Path, commit: str) -> list[tuple[str, str]]:
    out = []
    for line in _git(["ls-tree", "-r", "-z", commit], repo).decode().split("\0"):
        if line.endswith(".kicad_pcb") and line[:3] == "100":
            meta, name = line.split("\t", 1)
            out.append((name, meta.split()[2]))
    return sorted(out, key=lambda b: rank(b[0]))


def choose() -> None:
    """Boards already listed stay; later pools only fill the places left."""
    old = (
        json.loads(LISTED.read_text())
        if LISTED.exists()
        else {"test": [], "practice": [], "log": []}
    )
    test, practice, log = old["test"], old["practice"], old["log"]
    withdrawn = old.get("withdrawn", [])
    owners = {b["repo"].split("/")[-2] for b in test + practice + withdrawn}
    seen = {row[0] for row in log}
    for repo in pool((1,)) + pool((2, 3)):
        name = repo["full_name"]
        owner = name.split("/")[0]
        if owner in owners or name in seen:
            continue
        if len(test) == TEST and len(practice) == PRACTICE:
            break
        seen.add(name)
        try:
            clone = repo_dir(f"https://github.com/{name}")
            commit = _git(["rev-parse", "HEAD"], clone).decode().strip()
            boards = _boards(clone, commit)
        except (RuntimeError, OSError) as exc:
            log.append([name, "", f"clone: {str(exc)[:80]}"])
            continue
        for path, blob in boards[:25]:
            data = _git(["cat-file", "blob", blob], clone)
            with tempfile.TemporaryDirectory(prefix="place-") as tmp:
                file = Path(tmp) / "board.kicad_pcb"
                file.write_bytes(data)
                try:
                    why = reject(file) if len(data) < _MAX_BOARD else "too large"
                    odd = not why and awkward(load(file), parts(parse(file.read_text())))
                except (ValueError, AttributeError, IndexError, TypeError) as exc:
                    why, odd = f"unreadable: {exc!r}"[:90], False
            log.append([name, path, why or "chosen"])
            if not why:
                (test if len(test) < TEST else practice).append(
                    {
                        "repo": f"https://github.com/{name}",
                        "licence": repo["license"]["spdx_id"],
                        "commit": commit,
                        "board": path,
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "awkward": odd,
                    }
                )
                owners.add(owner)
                print(len(test) + len(practice), "boards", flush=True)
                break
    result = {"test": test, "practice": practice, "withdrawn": withdrawn, "log": log}
    LISTED.write_text(json.dumps(result, indent=1) + "\n")


def strip(text: str) -> str:
    """Drop copper routing and move everything but connectors to a grid beside the board."""
    root = parse(text)
    changes = [(n.start, n.end, "") for n in root.children("segment", "arc", "via", "zone")]
    edges = [
        xy
        for shape in root.children(
            "gr_line", "gr_arc", "gr_rect", "gr_circle", "gr_poly", "gr_curve"
        )
        if (layer := shape.child("layer")) and layer.value(1) == "Edge.Cuts"
        for xy in shape.walk("start", "end", "mid", "center", "xy")
    ]
    left = max((e.numbers()[0] for e in edges), default=0) + 50
    top = min((e.numbers()[1] for e in edges), default=0)
    movable = [f for ref, f in sorted(parts(root).items()) if not _CONNECTOR.match(ref)]
    for n, footprint in enumerate(movable):
        at = footprint.child("at")
        x, y, *_ = at.atoms()[1:]
        changes += [
            (x.start, x.end, f"{left + 40 * (n % 10):g}"),
            (y.start, y.end, f"{top + 40 * (n // 10):g}"),
        ]
    return edit(text, changes)


def prepare(group: str) -> Path:
    """Write the stripped boards and the runner's list. Folder names carry no origin."""
    out = (CACHE if group == "practice" else PRIVATE) / f"placement-{group}"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    rows = []
    for n, item in enumerate(json.loads(LISTED.read_text())[group], 1):
        spec = f"{item['commit']}:{item['board']}"
        data = _git(["cat-file", "blob", spec], repo_dir(item["repo"]))
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise RuntimeError("board differs from the pinned one")
        path = out / f"b{n:02}" / "board.kicad_pcb"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(strip(data.decode()))
        rows.append({"name": f"b{n:02}", "path": str(path), "awkward": item["awkward"]})
    (out / "boards.json").write_text(json.dumps(rows, indent=1) + "\n")
    return out / "boards.json"


def main() -> None:
    parser = argparse.ArgumentParser(prog="bench.placement")
    parser.add_argument("action", choices=["choose", "prepare"])
    args = parser.parse_args()
    if args.action == "choose":
        choose()
    else:
        print(prepare("practice"), prepare("test"))


if __name__ == "__main__":
    main()
