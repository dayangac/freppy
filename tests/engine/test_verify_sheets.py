import asyncio

from engine_helpers import World, claim, design, one_page_pdf, set_value

from freppy.engine.cache import user_cache


class Sheets(World):
    """Notes what each call of the verifier is given."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.given, self.changed = [], []

    def load(self, path):
        return super().load(path).model_copy(update={"source": str(path)})

    async def verify(self, d, facts, findings, worker, *, cache=None, shared=None, changed=False):
        self.given.append((d.source, cache, shared))
        self.changed.append(changed)
        return await super().verify(d, facts, findings, worker)


def world():
    return Sheets(design=design(en="VCC"), claims=[claim()], proposals=[set_value("100k")])


async def test_every_call_of_the_verifier_knows_the_datasheets(bench):
    seen = world()
    _, run = await bench.run(seen)
    assert run.findings[0].status == "fixed"
    source = str(bench.root / "tiny.kicad_sch")
    # The quotes, the second look and the repaired copy, which must still lie beside datasheets/.
    assert seen.given == [(source, bench.root / ".freppy/cache", user_cache())] * 3
    # The edit is new evidence, so the claim must be judged again.
    assert seen.changed == [False, False, True]


async def test_a_datasheet_added_later_is_shown_to_the_verifier(bench):
    seen = world()
    engine, run = await bench.run(seen, repair=False)
    folder = bench.root / "datasheets"
    folder.mkdir()
    (folder / "R1.pdf").write_bytes(one_page_pdf("use 100k"))
    for calls in (2, 2):
        engine.start(run.id)
        await asyncio.wait_for(engine.wait(run.id), 5)
        assert len(seen.given) == calls
    assert seen.worker.calls.count("review") == 1
