import ast
import re
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
# A program name, a path to one or a script for KiCad's Python; not a mere mention in a message.
PROGRAM = re.compile(r"(^|/)kicad-cli(\s+\w.*)?$|import .*\bpcbnew\b|Python\.framework")
RUNNERS = {"run", "Popen", "call", "check_call", "check_output", "create_subprocess_exec",
           "create_subprocess_shell", "system"}  # fmt: skip
SAFE = {"kicad_environment", "_environment"}


def is_runner(node):
    return (
        isinstance(node, ast.Attribute)
        and node.attr in RUNNERS
        and isinstance(node.value, ast.Name)
        and node.value.id in ("subprocess", "asyncio", "os")
        and (node.value.id, node.attr) != ("asyncio", "run")
    )


def names_kicad(tree):
    return any(
        (isinstance(n, ast.Constant) and isinstance(n.value, str) and PROGRAM.search(n.value))
        or (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "cli")
        for n in ast.walk(tree)
    )


def direct_calls(source):
    """Lines that start a program without KiCad's throwaway settings, in a file about KiCad."""
    tree = ast.parse(source)
    if not names_kicad(tree):
        return []
    safe = any(isinstance(n, ast.Name) and n.id in SAFE for n in ast.walk(tree))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not any(map(is_runner, [node.func, *node.args])):
            continue
        if not safe or not any(k.arg == "env" for k in node.keywords):
            found.append(node.lineno)
    return found


def test_every_kicad_call_uses_a_copy_of_the_settings():
    bad = []
    for folder in ("src", "tests", "bench", "perf"):
        for path in sorted((REPO / folder).rglob("*.py")):
            if path != Path(__file__):
                text = path.read_text(encoding="utf-8")
                bad += [f"{path.relative_to(REPO)}:{line}" for line in direct_calls(text)]
    assert bad == [], "use freppy.ingest.run_kicad_cli or kicad_environment"


@pytest.mark.parametrize(
    "source",
    [
        'subprocess.run(["kicad-cli", "version"])',
        'subprocess.run(["kicad-cli", "version"], env=os.environ)',
        'with kicad_environment() as env:\n    subprocess.run(["kicad-cli"])',
        'asyncio.to_thread(subprocess.run, ["kicad-cli"])',
        'os.system("kicad-cli version")',
    ],
)
def test_direct_calls_are_found(source):
    assert direct_calls(source)


def test_ways_to_name_kicad_are_recognised():
    for line in (
        'PATH = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"',
        'shutil.which("kicad-cli")',
        'SCRIPT = "import sys, pcbnew"',
        "done = [cli(), 1]",
    ):
        assert names_kicad(ast.parse(line)), line


def test_safe_calls_pass():
    label = 'print(f"  kicad-cli {n} calls")\nsubprocess.run(["git", "status"])'
    assert direct_calls(label) == []
    good = 'with kicad_environment() as env:\n    subprocess.run(["kicad-cli"], env=env)'
    assert direct_calls(good) == []
