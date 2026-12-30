import os
import subprocess
import sys
import types

import pytest

from freppy import cli, system
from freppy.ingest import kicad_cli


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")


def test_a_lock_is_held_until_its_file_is_closed(tmp_path):
    first, second = (os.open(tmp_path / "lock", os.O_CREAT | os.O_RDWR) for _ in range(2))
    system.lock_file(first)
    with pytest.raises(BlockingIOError):
        system.lock_file(second)
    os.close(first)
    system.lock_file(second)
    os.close(second)


def test_a_taken_lock_reads_the_same_on_windows(windows, monkeypatch):
    def locking(fd, mode, count):
        raise PermissionError(13, "taken")

    monkeypatch.setitem(sys.modules, "msvcrt", types.SimpleNamespace(locking=locking, LK_NBLCK=2))
    with pytest.raises(BlockingIOError):
        system.lock_file(3)


def test_a_child_dies_with_its_own_children():
    child = subprocess.Popen(
        [sys.executable, "-c", "import subprocess as s; s.run(['sleep', '60'])"],
        start_new_session=True,
    )
    system.kill_tree(child.pid)
    assert child.wait(10) != 0
    system.kill_tree(child.pid)


def test_windows_ends_the_tree_with_its_own_tool(windows, monkeypatch):
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda args, **_: seen.append(args))
    system.kill_tree(41)
    assert seen == [["taskkill", "/PID", "41", "/T", "/F"]]


def test_the_newest_kicad_is_found_in_the_windows_folders(windows, tmp_path, monkeypatch):
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("KICAD_CLI", raising=False)
    monkeypatch.setattr(kicad_cli.shutil, "which", lambda name: None)
    monkeypatch.setattr(kicad_cli, "_MAC_APP", tmp_path / "none")
    for series in ("9.0", "10.0"):
        folder = tmp_path / "KiCad" / series / "bin"
        folder.mkdir(parents=True)
        (folder / "kicad-cli.exe").touch()
    assert kicad_cli.find_kicad_cli().parts[-3:] == ("10.0", "bin", "kicad-cli.exe")


async def test_a_line_is_read_without_a_watched_terminal(windows, monkeypatch):
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(readline=lambda: "yes\n"))
    assert await cli.read_line() == "yes\n"
