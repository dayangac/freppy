import shutil
import subprocess
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

NEEDED = ("index.html", "licences.txt")
SOURCES = ("src", "public", "scripts", "index.html", "package.json", "package-lock.json",
           "vite.config.ts")  # fmt: skip


def run(npm: str, *words: str, folder: Path) -> None:
    try:
        subprocess.run([npm, *words], cwd=folder, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f"The freppy page could not be built: {exc}") from None


def _current(gui: Path) -> bool:
    if not all((gui / "dist" / name).is_file() for name in NEEDED):
        return False
    sources = [p for name in SOURCES for p in (gui / name, *(gui / name).rglob("*")) if p.is_file()]
    built = min((gui / "dist" / name).stat().st_mtime for name in NEEDED)
    return all(p.stat().st_mtime <= built for p in sources)


def built_page(root: Path) -> Path:
    """The folder with the built page, made first if it is missing or older than its sources."""
    gui = root / "gui"
    if (gui / "src").is_dir() and not _current(gui):
        npm = shutil.which("npm")
        if npm is None:
            raise RuntimeError(
                "The freppy page (gui/dist) is missing or out of date, and npm was not found. "
                "Install Node.js 20.19 or newer from https://nodejs.org and try again, "
                "or install freppy from a finished wheel file."
            )
        if not (gui / "node_modules").is_dir():
            run(npm, "ci", folder=gui)
        run(npm, "run", "build", folder=gui)
    if not all((gui / "dist" / name).is_file() for name in NEEDED):
        raise RuntimeError(f"There is no built page in {gui / 'dist'}, so nothing was packed.")
    return gui / "dist"


class PageHook(BuildHookInterface):
    def initialize(self, version, build_data):
        # A checkout serves gui/dist itself, and `uv sync` must work without Node.js.
        if version == "editable":
            return
        target = "gui/dist" if self.target_name == "sdist" else "freppy/page"
        build_data["force_include"][str(built_page(Path(self.root)))] = target
