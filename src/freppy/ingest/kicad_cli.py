from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from .errors import IngestError, KicadCliMissing
from .kicad_files import project_files

_MAC_FOLDER = Path("/Applications/KiCad/KiCad.app/Contents")
_MAC_APP = _MAC_FOLDER / "MacOS/kicad-cli"
_CONFIG_FILES = ("kicad_common.json", "sym-lib-table", "fp-lib-table", "design-block-lib-table")
_NOISE = "Fontconfig"
_PROTECTED = re.compile(r"\((?:capping|filling|front|back) yes\)")
_TEXT_OUTPUT = {".json", ".xml", ".net", ".rpt", ".txt", ".csv"}


def _windows_folders() -> list[Path]:
    """Installed KiCad versions, newest first."""
    bases = [Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))]
    if local := os.environ.get("LOCALAPPDATA"):
        bases.append(Path(local) / "Programs")
    found = [p for base in bases for p in base.glob("KiCad/*") if re.fullmatch(r"\d+\.\d+", p.name)]
    return sorted(found, key=lambda p: tuple(map(int, p.name.split("."))), reverse=True)


def find_kicad_cli() -> Path:
    override = os.environ.get("KICAD_CLI")
    if override:
        if Path(override).is_file():
            return Path(override)
        raise KicadCliMissing(f"KICAD_CLI points to {override}, which does not exist")
    found = shutil.which("kicad-cli")
    if found:
        return Path(found)
    if _MAC_APP.is_file():
        return _MAC_APP
    if sys.platform == "win32":
        for folder in _windows_folders():
            if (cli := folder / "bin/kicad-cli.exe").is_file():
                return cli
    raise KicadCliMissing(
        "kicad-cli was not found. Install KiCad 9 (https://www.kicad.org/download/), "
        "add kicad-cli to PATH, "
        "or set KICAD_CLI to its full path."
    )


def app_folder() -> Path:
    """The Mac app that kicad-cli belongs to; its Python and libraries have the same version."""
    try:
        cli = find_kicad_cli().resolve()
    except KicadCliMissing:
        return _MAC_FOLDER
    inside = cli.parent.name == "MacOS" and cli.parents[1].name == "Contents"
    return cli.parents[1] if inside else _MAC_FOLDER


def _user_config(series: str) -> Path:
    override = os.environ.get("KICAD_CONFIG_HOME")
    if override:
        return Path(override) / series
    home = Path.home()
    base = {
        "Darwin": home / "Library/Preferences/kicad",
        "Windows": Path(os.environ.get("APPDATA", home)) / "kicad",
    }.get(platform.system(), Path(os.environ.get("XDG_CONFIG_HOME", home / ".config")) / "kicad")
    return base / series


def _shipped(name: str) -> Path | None:
    """The library table that KiCad would copy when its window is opened the first time."""
    if not name.endswith("-lib-table"):
        return None
    if platform.system() == "Darwin":
        folders = [app_folder() / "SharedSupport/template"]
    elif sys.platform == "win32":
        folders = [p / "share/kicad/template" for p in _windows_folders()]
    else:
        folders = [Path("/usr/share/kicad/template"), Path("/usr/local/share/kicad/template")]
    return next((f / name for f in folders if (f / name).is_file()), None)


def _copy_config(series: str, target: Path) -> None:
    """KiCad rewrites its settings on every run, so give it a copy, with English messages."""
    target.mkdir(parents=True)
    source = _user_config(series)
    for name in _CONFIG_FILES:
        if (source / name).is_file():
            shutil.copyfile(source / name, target / name)
        elif (shipped := _shipped(name)) is not None:
            shutil.copyfile(shipped, target / name)
    common = target / "kicad_common.json"
    try:
        settings = json.loads(common.read_text(encoding="utf-8"))
        settings["system"]["language"] = "English"
    except (OSError, ValueError, KeyError, TypeError):
        return
    common.write_text(json.dumps(settings), encoding="utf-8")


def _environment(config: Path) -> dict[str, str]:
    return {**os.environ, "KICAD_CONFIG_HOME": str(config), "LC_ALL": "C"}


@lru_cache(maxsize=4)
def _version(cli: Path, modified: int, size: int) -> str:
    with tempfile.TemporaryDirectory(prefix="freppy-") as config:
        try:
            done = subprocess.run(
                [str(cli), "version"],
                check=True,
                capture_output=True,
                text=True,
                timeout=60,
                env=_environment(Path(config)),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise IngestError(f"{cli} does not run: {exc}") from exc
    if not (words := done.stdout.split()):
        raise IngestError(f"{cli} does not report a version")
    return words[-1]


def kicad_version(cli: Path) -> str:
    """Cached until the file changes. A failed call raises, so it is not cached."""
    cli = cli.resolve()
    info = cli.stat()
    return _version(cli, info.st_mtime_ns, info.st_size)


class KicadWorkspace:
    """A throwaway copy of a project that kicad-cli may write into."""

    def __init__(self, cli: Path, folder: Path, files: dict[Path, Path]) -> None:
        self._cli = cli
        self._folder = folder
        self._files = files
        self.version = kicad_version(cli)

    def copy_of(self, source: Path) -> Path:
        return self._files[source]

    def run(self, command: list[str], source: Path, output: str, timeout: float) -> Path:
        target = self._folder / "output" / output
        target.parent.mkdir(exist_ok=True)
        series = ".".join(self.version.split(".")[:2])
        # ERC and DRC run at the same time, so each command gets its own settings.
        config = self._folder / "config" / output
        _copy_config(series, config / series)
        args = [str(self._cli), *command, "--output", str(target), str(self._files[source])]
        label = f"kicad-cli {' '.join(command[:3])}"
        try:
            done = subprocess.run(
                args,
                check=False,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
                env=_environment(config),
                cwd=self._folder,
            )
        except subprocess.TimeoutExpired as exc:
            raise IngestError(f"{label} took longer than {timeout:.0f} s on {source.name}") from exc
        if done.returncode != 0 or not target.exists():
            lines = [
                line
                for line in (done.stderr + done.stdout).splitlines()
                if line.strip() and _NOISE not in line
            ]
            reason = "; ".join(lines[-3:]) or f"exit code {done.returncode}"
            hint = (
                f" Was it saved by a KiCad newer than {self.version}?" if "load" in reason else ""
            )
            raise IngestError(f"{label} failed on {source.name}: {reason}.{hint}")
        # KiCad puts the project's path in messages; a temporary one would change on every run.
        if target.suffix in _TEXT_OUTPUT:
            text = target.read_text(encoding="utf-8", errors="replace")
            text = text.replace(str(self._files[source].parent), "${KIPRJMOD}")
            target.write_text(text, encoding="utf-8")
        return target


@contextmanager
def kicad_workspace(source: Path) -> Iterator[KicadWorkspace]:
    cli = find_kicad_cli()
    files = project_files(source)
    root = Path(os.path.commonpath([source.parent, *(p.parent for p in files)]))
    with tempfile.TemporaryDirectory(prefix="freppy-") as temp:
        folder = Path(temp).resolve()
        copies = {}
        for path in files:
            copies[path] = folder / "project" / path.relative_to(root)
            copies[path].parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copies[path])
        copies[source] = folder / "project" / source.relative_to(root)
        yield KicadWorkspace(cli, folder, copies)


def run_kicad_cli(
    command: list[str], source: Path | str, output: Path | str, timeout: float = 300
) -> Path:
    """Run `kicad-cli <command> --output <output> <source>` without touching the source.

    KiCad gets a copy of the project and of the user's settings. The source may be a
    project file, a footprint or symbol file, or a `.pretty` folder. The output, a file
    or a folder, is written where asked and returned. Raises IngestError on failure and
    KicadCliMissing when KiCad is not installed.
    """
    source, output = Path(source).absolute(), Path(output).absolute()
    if not source.exists():
        raise IngestError(f"{source} does not exist")
    with kicad_workspace(source) as workspace:
        made = workspace.run(command, source, output.name, timeout)
        output.parent.mkdir(parents=True, exist_ok=True)
        if made.is_dir():
            shutil.copytree(made, output, dirs_exist_ok=True)
        else:
            shutil.copyfile(made, output)
    return output


def major() -> int:
    """The version of the KiCad in use, such as 9."""
    return int(kicad_version(find_kicad_cli()).split(".")[0])


def saved_for_kicad_9(board: Path) -> tuple[str, list[str]] | None:
    """A newer board as KiCad 11 saves it for version 9, and what that leaves out."""
    try:
        cli = find_kicad_cli()
        if major() < 11:
            return None
        with tempfile.TemporaryDirectory(prefix="freppy-") as tmp, kicad_environment() as env:
            made = Path(tmp) / "older.kicad_pcb"
            done = subprocess.run(
                [str(cli), "pcb", "downgrade", "--target", "9.0", "--force", "--output", str(made),
                 str(board)],
                capture_output=True, text=True, timeout=120, check=False, env=env, cwd=tmp,
            )  # fmt: skip
            if not made.is_file():
                return None
            text = made.read_text(encoding="utf-8", errors="replace")
    except (IngestError, OSError, ValueError, subprocess.SubprocessError):
        return None
    said = [x.strip() for x in (done.stdout + done.stderr).splitlines()]
    lost = [x.partition("]")[2].strip() for x in said if x.startswith("[")]
    # KiCad 11 gives every via these entries, mostly with the value no.
    if not _PROTECTED.search(board.read_text(encoding="utf-8", errors="replace")):
        lost = [x for x in lost if not x.startswith("Via protection")]
    return text, lost


@contextmanager
def kicad_environment() -> Iterator[dict[str, str]]:
    """Environment for running KiCad's own Python with a throwaway copy of the settings."""
    series = ".".join(kicad_version(find_kicad_cli()).split(".")[:2])
    with tempfile.TemporaryDirectory(prefix="freppy-") as config:
        _copy_config(series, Path(config) / series)
        yield _environment(Path(config))
