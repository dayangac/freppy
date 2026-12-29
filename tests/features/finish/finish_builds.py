from __future__ import annotations

import gzip
import json

from freppy.author.plan import Plan, PlanPart
from freppy.author.saved import SavedPlan
from freppy.author.schemas import Idea
from freppy.engine import Engine
from freppy.features.edit.ops import Route
from freppy.models import Build, BuildConfig, Candidate, PartShape
from tests.features.edit.boards import small_session

BUILD = {"build_id": "20260101-000000-abcdef", "candidate_id": "c1"}


def built(root, design, *, plan=None, machine="jlcpcb-2layer", layers=None) -> Engine:
    """An engine whose only build has this board as its best layout."""
    engine = Engine(root)
    folder = engine.builds.dir / BUILD["build_id"]
    (folder / "designs").mkdir(parents=True)
    best = Candidate(id="c1", legal=True, step="done")
    build = Build(id=folder.name, spec="ring", config=BuildConfig(machine=machine, layers=layers),
                  status="passed", created=1, candidates=[best], best="c1")  # fmt: skip
    (folder / "run.json").write_text(build.model_dump_json())
    (folder / "candidates.json").write_text(f"[{best.model_dump_json()}]")
    (folder / "designs/c1.json.gz").write_bytes(gzip.compress(design.model_dump_json().encode()))
    if plan:
        idea = Idea(name="a", rationale="a", rules=[])
        saved = SavedPlan(plan=plan, ideas=[idea], findings=[], outline={}, layers=2)
        (folder / "plan.json").write_text(json.dumps(saved.model_dump(mode="json")))
    return engine


def ring_with_open_b():
    """The ring of four parts, all laid but net B, which joins the plugs J1 and J2."""
    session = small_session()
    session.do(Route())
    design = session.state().design.model_copy(deep=True)
    names = {"R1": "J1", "R2": "J2"}
    design.board.tracks = [t for t in design.board.tracks if t.net != "B"]
    for x in [*design.parts, *design.board.pads, *(n for net in design.nets for n in net.nodes)]:
        x.ref = names.get(x.ref, x.ref)
    return design


def plan_of(design, currents) -> Plan:
    def shape(ref):
        own = [p for p in design.board.pads if p.ref == ref]
        pads = [p.model_copy(update={"x": x, "y": 0}) for p, x in zip(own, (-0.95, 0.95), strict=True)]
        return PartShape(name="x", source="Lib:R", pads=pads)

    parts = [PlanPart(ref=p.ref, value=p.value, source="Lib:R", shape=shape(p.ref)) for p in design.parts]
    nets = {n.name: [(x.ref, x.pin) for x in n.nodes] for n in design.nets}
    return Plan(title="t", parts=parts, nets=nets, width=28, height=22, currents=currents,
                volts=dict.fromkeys(currents, 12))  # fmt: skip
