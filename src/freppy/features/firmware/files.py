from __future__ import annotations

import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

C = {".ino", ".pde", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"}
SOURCE = {".ino", ".pde", ".c", ".cc", ".cpp", ".cxx"}
SKETCH = {".ino", ".pde"}
OTHER = {".py", ".ioc", ".overlay"}
NAMES = {"platformio.ini", "sdkconfig", "sdkconfig.defaults", "CMakeLists.txt"}
# Folders that hold the code of others or what a compiler made.
SKIP = {
    "build", "node_modules", "managed_components", "libdeps", "venv", "env", "__pycache__", "Drivers",
    "Middlewares", "cmake-build-debug", "Debug", "Release", "pico-sdk", "test", "tests",
}  # fmt: skip
MOST_FILES, MOST_BYTES, MOST_ALL, MOST_DIRS = 400, 1_000_000, 6_000_000, 3000


class ReadError(ValueError):
    """Why a firmware project cannot be read."""


@dataclass
class Tree:
    """The text of the files of one project, by their path inside it."""

    path: str
    texts: dict[str, str] = field(default_factory=dict)
    left: list[tuple[str, str]] = field(default_factory=list)

    def of(self, *suffixes: str) -> list[str]:
        return [n for n in self.texts if PurePosixPath(n).suffix.lower() in suffixes]


def wanted(name: str) -> bool:
    return Path(name).suffix.lower() in C | OTHER or name in NAMES


def _inside(root: Path, path: str) -> Path:
    try:
        found = (root / path).resolve(strict=True)
    except (OSError, ValueError, RuntimeError):
        raise ReadError(f"not found: {path}") from None
    root = root.resolve()
    if not found.is_relative_to(root):
        raise ReadError("the firmware must lie in the folder that freppy was started in")
    if ".freppy" in found.relative_to(root).parts:
        raise ReadError("this is engine data, not firmware")
    return found


def _walk(top: Path) -> list[Path]:
    found = []
    for folders, (here, dirs, files) in enumerate(os.walk(top, followlinks=False)):
        if folders >= MOST_DIRS:
            raise ReadError("this folder is too large; name the folder of the firmware")
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith("."))
        for name in sorted(files):
            path = Path(here) / name
            if wanted(name) and not path.is_symlink() and path.is_file():
                found.append(path)
    return found


def gather(root: Path, path: str) -> Tree:
    """Reads a file or a folder inside `root`. Links are not followed."""
    top = _inside(root, path)
    shown = top.relative_to(root.resolve()).as_posix()
    if top.is_file():
        if not wanted(top.name):
            raise ReadError(f"{top.name} is no kind of firmware file that is read here")
        beside = top.parent
        # A sketch is all .ino files of its folder, and a header beside a file belongs to it.
        paths = [p for p in sorted(beside.iterdir()) if _belongs(top, p)]
    else:
        beside, paths = top, _walk(top)
    if len(paths) > MOST_FILES:
        raise ReadError(f"more than {MOST_FILES} source files; name the folder of the firmware")
    tree, size = Tree(shown), 0
    for p in paths:
        name = p.relative_to(beside).as_posix()
        length = p.stat().st_size
        if length > MOST_BYTES:
            tree.left.append((name, "the file is larger than 1 MB"))
            continue
        size += length
        if size > MOST_ALL:
            raise ReadError("more than 6 MB of source; name the folder of the firmware")
        tree.texts[name] = p.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")
    if not any(PurePosixPath(n).suffix.lower() in C | OTHER for n in tree.texts):
        raise ReadError(f"no firmware was found in {path}")
    return tree


def _belongs(top: Path, other: Path) -> bool:
    if other == top:
        return True
    if other.is_symlink() or not other.is_file() or not wanted(other.name):
        return False
    a, b = top.suffix.lower(), other.suffix.lower()
    if a in C:
        return b in C and (a in SKETCH or b not in SKETCH) or other.name in NAMES
    return a == ".py" and b == ".py"


def programs(tree: Tree) -> list[str]:
    """Folders that each hold a program of their own, if there is more than one."""
    starts: dict[str, set[str]] = defaultdict(set)
    for name, text in tree.texts.items():
        path = PurePosixPath(name)
        folder, suffix = path.parent.as_posix(), path.suffix.lower()
        if suffix in SKETCH:
            starts["sketch"].add(folder)
        elif suffix == ".ioc":
            starts["ioc"].add(name)
        elif path.name == "platformio.ini":
            starts["pio"].add(folder)
        elif suffix == ".py" and path.name in {"main.py", "code.py"}:
            starts["py"].add(folder)
        elif suffix in SOURCE and re.search(
            r"^\s*(?:extern\s+\"C\"\s+)?(?:int\s+main|void\s+app_main|void\s+setup)\s*\(", text, re.MULTILINE
        ):
            starts["main"].add(name if "." == folder else folder)
    # A CubeMX project has one .ioc and one main; a PlatformIO project may hold a sketch.
    for kind in ("pio", "ioc", "sketch", "py", "main"):
        if len(starts[kind]) > 1:
            return sorted(starts[kind])
    kinds = {k for k in ("sketch", "py", "main") if starts[k]}
    if len(kinds) > 1:
        return sorted({x for k in kinds for x in starts[k]})
    return []
