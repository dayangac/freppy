import asyncio
import json
import os
import sys
from pathlib import Path

from engine_helpers import World, claim, set_value

from freppy.engine import Engine
from freppy.models import RunConfig


class Dies(World):
    async def verify(self, d, facts, findings, worker):
        if worker is None:
            return self.quoted(findings)
        os._exit(9)


async def crash(root):
    engine = Engine(root, Dies(claims=[claim(fix=set_value("100k"))]).modules())
    run = engine.create_run("tiny.kicad_sch", RunConfig(require_approval=False))
    await engine.wait(engine.start(run.id).id)


async def resume(root):
    (folder,) = (root / ".freppy/runs").iterdir()
    log = folder / "events.jsonl"
    with log.open("a") as f:
        f.write('{"seq": 99, "torn')
    world = World(claims=[claim()])
    engine = Engine(root, world.modules())
    assert engine.get(folder.name).status == "error"
    assert "interrupted" in engine.get(folder.name).error
    assert engine.interrupted(folder.name)
    engine.start(folder.name)
    run = await engine.wait(folder.name)
    assert (run.status, run.error) == ("failed", None)
    assert not {"load", "facts", "review"} & set(world.counts)
    assert world.counts["verify"] >= 1
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    assert [e["seq"] for e in lines] == list(range(1, len(lines) + 1))


if __name__ == "__main__":
    place = Path(sys.argv[1])
    # Two forks of one process, so source files that change meanwhile cannot set them apart.
    if (pid := os.fork()) == 0:
        asyncio.run(crash(place))
        os._exit(0)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 9
    asyncio.run(resume(place))
