import asyncio

from engine_helpers import Worker
from test_layout import FAB, routed

from freppy.engine import Modules
from freppy.models import Candidate, Finding


def candidate(id_, *, legal=True, design=True, score=50.0, rule="author.unrouted", **more):
    errors = [] if legal else [Finding(id="e", rule=rule, severity="error", title=rule, detail="")]
    return Candidate(id=id_, legal=legal, score=score if legal else None, findings=errors,
                     design=routed() if design else None, step="done" if legal else "route",
                     **more)  # fmt: skip


def with_layers(machine, layers):
    if layers > 2:
        raise ValueError(f"{machine.name} makes boards with at most 2 layers")
    return machine.model_copy(update={"max_layers": layers})


class Author:
    """A fake author with a scripted result and a KiCad that rejects chosen boards."""

    def __init__(self, *found, cost=0.0):
        self.found = list(found)
        self.worker = Worker(cost)
        self.rejects, self.kicad = set(), True
        self.gap = False
        self.leads = {0}
        self.prompts = ["spec", "netlist"]
        self.hang = None
        self.calls, self.shapes, self.relaid = [], [], []
        self.plan = {"circuit": "a blinky"}

    async def build(self, spec, machine, worker, *, candidates, seed, on_event, on_candidate, stop,
                    cache=None, outline=None, layers=None, on_plan=None):  # fmt: skip
        self.cache = cache
        self.calls.append((spec, machine.name, candidates, seed))
        self.shapes.append((outline, layers))
        on_event({"type": "build_started", "seq": 1, "t": 0})
        for prompt in self.prompts:
            await worker.run(prompt, {}, label=f"author.{prompt}")
        if on_plan and self.plan is not None:
            on_plan(self.plan)
        return await self._search(on_event, on_candidate, stop)

    async def relayout(self, plan, machine, *, outline=None, layers=None, candidates=1, seed=0,
                       on_event=None, on_candidate=None, stop=lambda: False):  # fmt: skip
        self.relaid.append((plan, machine.name, outline, layers, candidates))
        on_event({"type": "build_started", "seq": 1, "t": 0})
        return await self._search(on_event, on_candidate, stop)

    async def _search(self, on_event, on_candidate, stop):
        for n, c in enumerate(self.found):
            on_candidate(c)
            on_event({"type": "candidate", "seq": 2, "t": 0, "errors": [], "leads": n in self.leads,
                      **c.model_dump(mode="json", exclude={"design", "findings"})})  # fmt: skip
        if self.hang:
            self.hang.set()
            while not stop():
                await asyncio.sleep(0.005)
        return [c.model_copy(deep=True) for c in self.found]

    def write(self, design, path, machine=None):
        path.write_text("(kicad_pcb)")
        path.with_suffix(".kicad_pro").write_text("{}")
        return []

    def drc(self, path):
        if self.gap:
            return [
                Finding(id="g", rule="drc_not_run", severity="warning", title="no DRC", detail="x")
            ]
        if path.parent.name in self.rejects:
            return [Finding(id="d", rule="drc_x", severity="error", title="Too close", detail="")]
        return []

    def modules(self):
        made = Modules(
            build=self.build,
            relayout=self.relayout,
            with_layers=with_layers,
            make_worker=lambda config: self.worker,
            get_machine=lambda name: FAB,
            write_kicad_pcb=self.write,
            native_checks=self.drc,
        )
        made.kicad = lambda: self.kicad
        return made
