import asyncio
import json
import re

from build_helpers import Author, candidate
from engine_helpers import World

from freppy.chat import Chats
from freppy.engine import Engine, Modules
from freppy.review import FakeWorker

DESIGN = "tiny.kicad_sch"


def step(text="", *actions, ask=None, targets=(), finished=None):
    """One model reply; `actions` are (name, args) pairs or names."""
    calls = [(a, {}) if isinstance(a, str) else a for a in actions]
    return {
        "text": text,
        "actions": [{"name": n, "args": a} for n, a in calls],
        "ask": ask,
        "targets": list(targets),
        "finished": not calls and not ask if finished is None else finished,
    }


class Desk:
    """A chat service on fake modules, with a scripted model for the chat itself."""

    def __init__(self, root, steps, world=None, author=None, consent=True, cost=0.0):
        self.world = world or World()
        self.author = author or Author(candidate("c1"), candidate("c2", lost_because="longer"))
        self.steps, self.consent = steps, consent
        self.model = FakeWorker(self._reply, cost_usd=cost)
        self.gate = None
        self.engine = Engine(root, self._modules())
        self.chats = Chats(self.engine)

    def _reply(self, call):
        if call.label == "chat.consent":
            allowed = self.consent(call) if callable(self.consent) else self.consent
            return {"reason": "because", "asked": allowed}
        assert self.steps, f"no scripted step left for:\n{call.prompt[-1500:]}"
        found = self.steps.pop(0)
        return found(call) if callable(found) else found

    def _modules(self):
        world, build = self.world.modules(), self.author.modules()
        made = Modules(
            **world._overrides
            | {k: build._overrides[k] for k in ("build", "relayout", "with_layers", "write_kicad_pcb")}
            | {
                "make_worker": lambda config: self,
                "find_designs": lambda root: [
                    {"path": str(p), "name": p.stem, "format": "kicad"}
                    for p in sorted(root.glob("*.kicad_sch"))
                ],
                "native_checks": lambda path: (
                    self.author.drc(path) if path.suffix == ".kicad_pcb"
                    else self.world.native_checks(path)
                ),
            }
        )  # fmt: skip
        made.kicad = lambda: True
        return made

    async def run(self, prompt, schema, *, system="", files=None, label=""):
        if label.startswith("chat."):
            if self.gate:
                await self.gate.wait()
            return await self.model.run(prompt, schema, system=system, label=label)
        inner = self.author.worker if label.startswith("author.") else self.world.worker
        return await inner.run(prompt, schema, system=system, files=files, label=label)

    @property
    def prompts(self):
        return [c.prompt for c in self.model.calls if c.label == "chat.step"]

    @property
    def consents(self):
        return [c.prompt for c in self.model.calls if c.label == "chat.consent"]

    async def say(self, text, chat=None):
        """Send a message and wait until the chat is not working any more."""
        chat = chat or self.chats.create()
        self.chats.send(chat.id, text)
        return await self.settle(chat.id)

    async def settle(self, chat_id, until=lambda c: c.status != "working"):
        async with asyncio.timeout(5):
            while not until(chat := self.chats.get(chat_id)):
                await asyncio.sleep(0.005)
        return chat

    async def settle_run(self, chat_id):
        """Wait for a repair to decide on, whichever service runs the chat."""
        async with asyncio.timeout(5):
            while not any(ctx.pending for ctx in self.engine._active.values()):
                await asyncio.sleep(0.005)
            await asyncio.sleep(0.05)

    def approve(self, chat, yes=True):
        run = self.engine.get(chat.run_ids[-1])
        finding = next(iter(self.engine._active[run.id].pending))
        return self.engine.approve(run.id, finding, yes)


def said(chat):
    return [i.text for i in chat.items if i.kind == "say"]


def actions(chat):
    return [i.action for i in chat.items if i.action]


def blocks(prompt):
    """The data blocks of a prompt by name."""
    found = re.findall(r'<data id="(\w+)" name="([^"]*)">\n(.*)\n</data id="\1">', prompt)
    return {name: json.loads(text) for _, name, text in found if not text.endswith("(cut)")}
