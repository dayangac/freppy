import asyncio

from author_fakes import MACHINE, need, toolkit
from build_helpers import Author, candidate

from freppy.features.plan.planner import make_plan
from freppy.models import BuildConfig
from freppy.review import FakeWorker

TEXT = "A power splitter for 12 V LED strips with two terminals. 3 amps altogether."


def supply(name="12 V input", at="J1", flow="in", volts=12, amps=3, quote="3 amps altogether"):
    return {"name": name, "at": at.split(), "flow": flow, "volts": volts, "amps": amps, "quote": quote}


def reply(**changes):
    return {
        "title": "Splitter", "requirements": ["Join the terminals"], "assumptions": ["No fuse"],
        "questions": [], "impossible": "", "width": 0, "height": 0, "placement": [],
        "functional": [],
        "parts": [need("J1", "Conn2", "input"), need("J2", "Conn2", "output"), need("R1", "R")],
        "purpose": "Splits 12 V.", "supplies": [supply()],
        "connectors": [{"ref": "J1", "carries": "12 V, GND", "edge": "left"}],
        "not_covered": ["No fuse"],
    } | changes  # fmt: skip


def ask(question="Which colour?", proposal="Green", changes="The LED"):
    return {"question": question, "proposal": proposal, "others": [], "changes": changes}


def planned(text=TEXT, config=None, worker=None, **changes):
    config = config or BuildConfig()
    worker = worker or FakeWorker([reply(**changes)])
    return asyncio.run(make_plan(text, config, MACHINE, worker, toolkit=toolkit()))


class Planned(Author):
    """The fake author of the engine tests, which also keeps the approved plan."""

    def __init__(self, *found, first=None, cost=0.03):
        super().__init__(*found or [candidate("c1")])
        self.worker = FakeWorker({"author": [first or reply()] * 5}, cost_usd=cost)
        self.prompts, self.approved = [], []

    async def build(self, *args, approved=None, **options):
        self.approved.append(approved)
        return await super().build(*args, **options)
