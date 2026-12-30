import os
import sys
import time

import pytest

from freppy.models import Usage
from freppy.review import worker

HELPER = "import time; time.sleep(8)"
LEAVES_ONE = f"""
import subprocess, sys, time
subprocess.Popen([sys.executable, "-c", {HELPER!r}], start_new_session=True)
print("answer", flush=True)
time.sleep(%d)
"""


async def run(code, limit):
    return await worker.run_program(
        [sys.executable, "-c", code], "hi", cwd=os.getcwd(), env=dict(os.environ),
        limit=limit, label="call", lost=Usage(calls=1, unpriced=1),
    )  # fmt: skip


async def test_a_helper_left_behind_does_not_stretch_the_time_limit():
    began = time.monotonic()
    with pytest.raises(worker.CallFailed, match="timed out after 1 s"):
        await run(LEAVES_ONE % 60, 1)
    assert time.monotonic() - began < 5


async def test_the_answer_counts_although_a_helper_stays(monkeypatch):
    monkeypatch.setattr(worker, "GRACE", 0.5)
    began = time.monotonic()
    out, _, code = await run(LEAVES_ONE % 0, 30)
    assert (out, code) == (b"answer\n", 0)
    assert time.monotonic() - began < 5


async def test_long_output_is_whole_when_the_program_ends():
    out, err, code = await run(
        "import sys; sys.stdout.write('x' * 3_000_000); sys.stderr.write('y' * 200_000)", 30
    )
    assert (len(out), len(err), code) == (3_000_000, 200_000, 0)


async def test_a_program_may_end_without_reading():
    assert (await worker.run_program(
        [sys.executable, "-c", "print('done')"], "x" * 2_000_000, cwd=os.getcwd(),
        env=dict(os.environ), limit=30, label="call", lost=Usage(),
    ))[0].strip() == b"done"  # fmt: skip


async def test_endless_output_is_stopped(monkeypatch):
    monkeypatch.setattr(worker, "MAX_OUTPUT", 100_000)
    began = time.monotonic()
    with pytest.raises(worker.CallFailed, match="wrote too much"):
        await run("while True: print('x' * 1000)", 30)
    assert time.monotonic() - began < 5
