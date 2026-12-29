from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

TIMEOUT = 60
MAX_FILE = 100_000_000
MAX_TOTAL = 300_000_000
MAX_FILES = 3000
_SUFFIXES = {
    ".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_dru", ".kicad_sym", ".kicad_mod",
    ".kicad_wks",
}  # fmt: skip
_TABLES = {"sym-lib-table", "fp-lib-table"}
_SKIP = re.compile(
    r"(?:^|/)(?:node_modules|_autosave[^/]*|~[^/]*|\.[^/]*|[^/]*-backups?|backups?)/"
)
_REV = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./@{}^~+-]{0,200}")
# A repository from a stranger may name programs in its own settings; none of them may run.
_QUIET = [
    "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.pager=cat",
    "-c", "protocol.allow=never", "-c", "log.showSignature=false", "-c", "core.quotePath=false",
    "-c", "core.attributesFile=/dev/null",
]  # fmt: skip


class GitError(ValueError):
    pass


@dataclass(frozen=True)
class Commit:
    id: str
    when: int
    subject: str


def _git(folder: Path, *args: str, limit: int = MAX_FILE) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {
        "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1", "LC_ALL": "C",
    }  # fmt: skip
    command = ["git", "--no-pager", *_QUIET, "-C", str(folder), *args]
    try:
        done = subprocess.run(
            command, check=False, capture_output=True, timeout=TIMEOUT, env=env,
            stdin=subprocess.DEVNULL,
        )  # fmt: skip
    except FileNotFoundError:
        raise GitError("git is not installed") from None
    except subprocess.TimeoutExpired:
        raise GitError(f"git {args[0]} took longer than {TIMEOUT} s") from None
    if done.returncode:
        reason = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise GitError(reason[-1][:300] if reason else f"git {args[0]} failed")
    if len(done.stdout) > limit:
        raise GitError("the file in git is too large")
    return done.stdout


def _place(path: Path) -> tuple[Path, PurePosixPath]:
    """The repository and the path in it."""
    folder = path.parent
    while not folder.is_dir() and folder != folder.parent:
        folder = folder.parent
    try:
        root = top_of(folder)
        inside = _git(folder, "rev-parse", "--show-prefix").decode().rstrip("\n")
    except GitError as exc:
        text = str(exc)
        if "not a git repository" in text:
            raise GitError(f"{path.name} is not in a git repository") from None
        raise
    rest = path.relative_to(folder).as_posix()
    return root, PurePosixPath(inside) / rest


def top_of(folder: Path) -> Path:
    return Path(_git(folder, "rev-parse", "--show-toplevel").decode().rstrip("\n"))


def files_at(top: Path, commit: str) -> dict[str, str]:
    """The plain files of a commit, each with the id of its content."""
    listed = _git(top, "ls-tree", "-r", "-z", "--full-tree", commit)
    return _entries(listed, ("100644", "100755"), 2)


def files_now(top: Path) -> dict[str, str]:
    """What git holds or would add now, links too. Files that git does not hold have no id."""
    found = _entries(_git(top, "ls-files", "-s", "-z"), ("100644", "100755", "120000"), 1)
    others = _git(top, "ls-files", "-z", "--others", "--exclude-standard")
    return found | {n: "" for n in others.decode("utf-8", "surrogateescape").split("\0") if n}


def _entries(listed: bytes, modes: tuple[str, ...], at: int) -> dict[str, str]:
    out = {}
    for line in listed.decode("utf-8", "surrogateescape").split("\0"):
        head, _, name = line.partition("\t")
        fields, parts = head.split(), PurePosixPath(name).parts
        if fields and fields[0] in modes and not name.startswith("/") and ".." not in parts:
            out[name] = fields[at]
    return out


def blob(top: Path, name: str) -> bytes:
    return _git(top, "show", "--no-textconv", "--no-ext-diff", name)


def exists_at(path: Path, revision: str) -> bool:
    root, inside = _place(path)
    commit = commit_of(root, revision)
    listed = _git(root, "ls-tree", "-z", "--full-tree", commit, "--", inside.as_posix())
    return listed.startswith((b"100644 blob", b"100755 blob"))


def read_file(path: Path, revision: str) -> bytes:
    """One file as it was at a revision."""
    root, inside = _place(path)
    commit = commit_of(root, revision)
    listed = _git(root, "ls-tree", "-l", "-z", "--full-tree", commit, "--", inside.as_posix())
    fields = listed.decode("utf-8", "replace").partition("\t")[0].split()
    if len(fields) != 4 or fields[0] not in ("100644", "100755"):
        raise GitError(f"{path.name} does not exist at {revision}")
    if int(fields[3]) > MAX_FILE:
        raise GitError(f"{path.name} is too large at {revision}")
    return _git(root, "show", "--no-textconv", "--no-ext-diff", f"{commit}:{inside.as_posix()}")


def commit_of(folder: Path, revision: str) -> str:
    """The full id of a revision. The name is checked, so that it cannot become an option."""
    if not _REV.fullmatch(revision):
        raise GitError(f"not a revision: {revision[:80]!r}")
    try:
        found = _git(folder, "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}")
    except GitError:
        raise GitError(f"git knows no commit {revision[:80]!r}") from None
    return found.decode().strip()


def commits(path: Path, most: int = 30) -> list[Commit]:
    """The latest commits that touched a design, newest first."""
    root, inside = _place(path)
    stem = inside.with_suffix("").as_posix()
    # Sheets lie beside the project, and the literal form keeps odd names from being patterns.
    files = [f":(literal){stem}{s}" for s in sorted(_SUFFIXES)] + [
        f":(glob){_escaped(inside.parent)}*.kicad_sch"
    ]
    out = _git(
        root, "log", "--no-show-signature", "--no-ext-diff", "--no-textconv", f"-n{most}",
        "--format=%H%x00%ct%x00%s%x00", "--", *files,
    )  # fmt: skip
    fields = out.decode("utf-8", "replace").split("\0")
    return [
        Commit(fields[i].strip(), int(fields[i + 1]), fields[i + 2][:200])
        for i in range(0, len(fields) - 2, 3)
    ]


def _escaped(folder: PurePosixPath) -> str:
    text = folder.as_posix()
    return "" if text == "." else re.sub(r"([*?\[\]\\])", r"\\\1", text) + "/"


def _wanted(name: str) -> bool:
    path = PurePosixPath(name)
    return path.suffix in _SUFFIXES or path.name in _TABLES


def extract(path: Path, revision: str, target: Path) -> Path:
    """Write a design as it was at a revision into the empty folder `target`, with `git show`.

    Nothing is checked out and nothing in the repository is changed.
    """
    root, inside = _place(path)
    commit = commit_of(root, revision)
    listing = _git(root, "ls-tree", "-r", "-l", "-z", "--full-tree", commit)
    sizes: dict[str, int] = {}
    for line in listing.decode("utf-8", "surrogateescape").split("\0"):
        head, _, name = line.partition("\t")
        fields = head.split()
        # Links and submodules have other modes.
        if len(fields) == 4 and fields[0] in ("100644", "100755") and fields[3].isdecimal():
            sizes[name] = int(fields[3])
    if inside.as_posix() not in sizes:
        raise GitError(f"{path.name} does not exist at {revision}")
    folder = "" if inside.parent.as_posix() == "." else f"{inside.parent.as_posix()}/"
    near = [
        n
        for n in sizes
        if n.startswith(folder) and _wanted(n) and not _SKIP.search(f"/{n[len(folder) :]}")
    ]
    if inside.as_posix() not in near:
        near.append(inside.as_posix())
    done: set[str] = set()
    total = 0
    while near:
        name = near.pop()
        if name in done:
            continue
        done.add(name)
        parts = PurePosixPath(name).parts
        if name.startswith("/") or any(p in ("..", ".", "") or p.lower() == ".git" for p in parts):
            raise GitError("the repository holds a file with an unsafe name")
        total += sizes[name]
        if sizes[name] > MAX_FILE or total > MAX_TOTAL or len(done) > MAX_FILES:
            raise GitError(f"the design is too large at {revision}")
        content = _git(root, "show", "--no-textconv", "--no-ext-diff", f"{commit}:{name}")
        if content.startswith(b"version https://git-lfs.github.com/"):
            raise GitError(f"{parts[-1]} is kept in Git LFS, which freppy does not read")
        file = target.joinpath(*parts)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
        near += [n for n in _linked(name, content, sizes) if n not in done]
    return target / inside


_SHEET = re.compile(rb'\(property\s+"Sheet ?file"\s+"([^"\\]+)"', re.IGNORECASE)
_URI = re.compile(rb'\(uri\s+"?\$\{KIPRJMOD\}/([^")]+)"?\)')


def _linked(name: str, content: bytes, sizes: dict[str, int]) -> list[str]:
    """Sheets and libraries that a file names outside its own folder."""
    found = []
    base = PurePosixPath(name).parent.as_posix()
    if name.endswith(".kicad_sch"):
        found = _SHEET.findall(content)
    elif PurePosixPath(name).name in _TABLES:
        found = _URI.findall(content)
    out = []
    for raw in found:
        path = os.path.normpath(os.path.join(base, raw.decode("utf-8", "replace")))
        if path.startswith(".."):
            continue
        if path in sizes and _wanted(path):
            out.append(path)
        elif path.endswith(".pretty"):
            out += [n for n in sizes if n.startswith(f"{path}/") and _wanted(n)]
    return out
