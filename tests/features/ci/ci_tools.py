import subprocess
import sys


def git(folder, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", "-C", str(folder), *args],
        check=True, capture_output=True,
    )  # fmt: skip


def xmllint(schema, path):
    return subprocess.run(
        ["xmllint", "--nonet", "--noout", "--schema", str(schema), str(path)],
        capture_output=True, text=True, check=False,
    )  # fmt: skip


def python(code, out):
    return subprocess.run([sys.executable, "-c", code], stdout=out, check=False)
