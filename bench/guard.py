import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path, PurePosixPath

from bench.cases import CORPUS, PRIVATE, secret

LIST = CORPUS / "guard.json"
# Projects with the design of a secret case; their names would point to it, so they stay private.
TWINS = PRIVATE / "twins.json"
_UUID = re.compile(rb"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b")
_SKETCH = 16
_SHARED = 3
_SUFFIXES = (".kicad_sch", ".kicad_pcb")
_SECRET_FILES = {"heldout.json", "heldout_review.json", "challenge.json", "placement.json"}
# Small files such as an empty sheet are alike in unrelated projects.
_MIN_FILE = 2000


class Unknown(ValueError):
    pass


def _hash(text: str) -> str:
    return hashlib.sha256(f"freppy-guard-1:{text}".encode()).hexdigest()[:16]


def _names(repo: str) -> list[str]:
    """The repository, and its bare name so that a fork or mirror is caught too."""
    parts = re.sub(r"^(?:\w+://)?(?:[^@/]+@)?", "", repo.strip().lower()).replace(":", "/")
    parts = [p for p in parts.split("/") if p]
    if len(parts) == 2 and "." not in parts[0]:
        parts = ["github.com", *parts]
    if len(parts) < 3:
        raise Unknown("give a repository as a URL or owner/name, or an existing path")
    name = parts[2].split("?")[0].split("#")[0].removesuffix(".git")
    return [f"{parts[0].removeprefix('www.')}/{parts[1]}/{name}", f"*/{name}"]


def _marks(data: bytes) -> set[str]:
    return {_hash(u.decode()) for u in _UUID.findall(data.lower())}


def _blob(data: bytes) -> str:
    """The id Git gives the same content, so the list is built without unpacking files."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def _listed() -> dict[str, list]:
    return json.loads(LIST.read_text())


def _remotes(folder: Path) -> Iterator[str]:
    done = subprocess.run(
        ["git", "-C", str(folder), "config", "--get-regexp", r"^remote\..*\.url$"],
        capture_output=True,
        text=True,
        check=False,
    )
    for line in done.stdout.splitlines():
        yield line.split(" ", 1)[1]


def forbidden(target: str) -> bool:
    listed = _listed()
    repos, blobs = set(listed["repos"]), set(listed["blobs"])
    path = Path(target).expanduser()
    if not path.exists():
        return any(_hash(n) in repos for n in _names(target))
    path = path.resolve()
    if path == CORPUS.resolve() or path.name in _SECRET_FILES:
        return True
    if path.is_relative_to(PRIVATE.resolve()):
        return True
    folder = path if path.is_dir() else path.parent
    known = False
    for remote in _remotes(folder):
        try:
            names = _names(remote)
        except Unknown:
            continue
        known = True
        if any(_hash(n) in repos for n in names):
            return True
    files = path.rglob("*") if path.is_dir() else [path]
    for file in files:
        if file.suffix not in _SUFFIXES or not file.is_file():
            continue
        known = True
        data = file.read_bytes()
        if _hash(_blob(data)) in blobs:
            return True
        marks = _marks(data)
        if any(len(marks.intersection(s)) >= min(_SHARED, len(s)) for s in listed["files"]):
            return True
    if not known:
        raise Unknown("no KiCad file and no git remote there")
    return False


def build(sources: Iterable[tuple[str, str, str]]) -> dict[str, list]:
    """Digests only, so the list can be read without learning which boards are on it."""
    from bench.corpus import _git, repo_dir, tree

    repos, files, blobs = set(), set(), set()
    for repo, commit, design in sources:
        repos.update(_hash(n) for n in _names(repo))
        if not commit:
            continue
        clone = repo_dir(repo)
        for name, blob in tree(clone, commit, str(PurePosixPath(design).parent)).items():
            if name.endswith(_SUFFIXES):
                data = _git(["cat-file", "blob", blob], clone)
                if len(data) >= _MIN_FILE:
                    blobs.add(_hash(blob))
                marks = _marks(data)
                if marks:
                    files.add(tuple(sorted(marks)[:_SKETCH]))
    return {"repos": sorted(repos), "files": sorted(files), "blobs": sorted(blobs)}


def _sources() -> Iterator[tuple[str, str, str]]:
    from bench.cases import load_cases

    for case in load_cases():
        if secret(case):
            for source in filter(None, (case.source, case.fixed)):
                yield source.repo, source.commit, source.schematic
    for board in json.loads((CORPUS / "placement.json").read_text())["test"]:
        yield board["repo"], board["commit"], board["board"]
    for twin in json.loads(TWINS.read_text()):
        yield twin["repo"], twin["commit"], twin["design"]
    pending = CORPUS / "candidates.json"
    if pending.exists():
        for repo in json.loads(pending.read_text())["reserved"]:
            yield repo, "", ""


def main() -> int:
    parser = argparse.ArgumentParser(description="May this board be used for development?")
    parser.add_argument("target", nargs="?", help="repository URL, owner/name, or local path")
    parser.add_argument("--update", action="store_true", help="rebuild the list")
    args = parser.parse_args()
    if args.update:
        LIST.write_text(json.dumps(build(_sources())) + "\n")
        return 0
    if not args.target:
        parser.error("give a target")
    try:
        bad = forbidden(args.target)
    except Unknown as error:
        print(error, file=sys.stderr)
        bad = True
    print("forbidden" if bad else "allowed")
    return int(bad)


if __name__ == "__main__":
    raise SystemExit(main())
