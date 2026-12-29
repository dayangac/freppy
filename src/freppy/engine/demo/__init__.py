from __future__ import annotations

import asyncio
import re
from importlib.resources import files
from pathlib import Path
from typing import Any

from ...interfaces import WorkerResult
from ...models import Cite, Limit, PartFacts, PinFact, Run, RunConfig
from ..engine import Engine
from ..modules import Modules

DESIGN = "sensor.circuit.json"


def _pin(number: str, name: str, page: int, requirement: str = "") -> PinFact:
    cite = Cite(source="demo-ldo33.pdf (fictional)", page=page, quote=requirement or name)
    return PinFact(number=number, name=name, requirement=requirement, cite=cite)


def _facts() -> dict[str, PartFacts]:
    source = "demo-ldo33.pdf (fictional)"
    return {
        "U1": PartFacts(
            mpn="DEMO-LDO33",
            package="SOT-23-5",
            source=source,
            pins=[
                _pin("1", "VIN", 3),
                _pin("2", "GND", 3),
                _pin("3", "EN", 3, "Do not float. Connect EN to VIN for always-on operation."),
                _pin("4", "NC", 3),
                _pin("5", "VOUT", 3),
            ],
            limits=[
                Limit(
                    parameter="Supply voltage VIN",
                    pin="1",
                    max=6.5,
                    unit="V",
                    kind="absolute",
                    cite=Cite(source=source, page=4, quote="VIN 6.5 V"),
                )
            ],
        )
    }


def _claim(topic: str, title: str, claim: str, nodes: list[tuple[str, str, str]]) -> dict:
    return {
        "topic": topic,
        "severity": "error",
        "title": title,
        "claim": claim,
        "locations": [{"ref": r, "pin": p, "net": n} for r, p, n in nodes],
        "quotes": [],
        "confidence": 0.8,
    }


LED = _claim(
    "current",
    "R1 lets about 130 mA through the LED",
    "R1 is 10 ohm between 3V3 and a red LED that drops about 2 V, so (3.3 - 2.0) / 10 = 130 mA "
    "flows. A small indicator LED is rated for about 20 mA and will fail.",
    [("R1", "1", "3V3"), ("R1", "2", "LED_A")],
)
PULL_UPS = _claim(
    "pull_resistor",
    "SDA has no pull-up resistor",
    "SDA of the sensor goes only to the connector J2, so the I2C bus would never go high.",
    [("U2", "3", "SDA"), ("J2", "3", "SDA")],
)

_NO_EDIT = dict.fromkeys(("pin", "net", "value", "footprint", "part"))


def _edits(title: str) -> tuple[str, list[dict[str, Any]]] | None:
    if "decoupling" in title:
        capacitor = {
            "value": "1uF",
            "footprint": "",
            "pins": [
                {"number": "1", "name": "1", "net": "3V3"},
                {"number": "2", "name": "2", "net": "GND"},
            ],
        }
        return "Add a 1 uF capacitor on 3V3", [{"op": "add_part", "ref": "C2", "part": capacitor}]
    if "floating" in title:
        edit = {"op": "connect", "ref": "U1", "pin": "3", "net": "VIN_5V"}
        return "Tie EN to VIN so the regulator turns on", [edit]
    if "LED" in title:
        return "Limit the LED to 2.8 mA", [{"op": "set_value", "ref": "R1", "value": "470"}]
    return None


def reply(call: Any) -> dict[str, Any]:
    """What a model might answer for the bundled design, judged from the prompt it was sent."""
    if call.label.startswith("chat."):
        from ...chat.demo import reply as chat_reply

        return chat_reply(call)
    kind = call.label.split(":")[0]
    if kind == "review":
        return {"findings": [LED, PULL_UPS]}
    if kind == "verify":
        # The claim about R1 holds only while the design still shows 10 ohm.
        real = LED["title"] in call.prompt and re.search(r"^R1 10(?!\d)", call.prompt, re.MULTILINE)
        return {
            "reason": "130 mA is far above an indicator LED's rating."
            if real
            else "R2 already pulls SDA up to 3V3.",
            "verdict": "confirmed" if real else "refuted",
            "confidence": 0.95,
        }
    title = re.search(r"Mistake: (.*)", call.prompt)
    fix = _edits(title[1] if title else "")
    if not fix:
        return {"possible": False, "summary": "", "edits": []}
    return {"possible": True, "summary": fix[0], "edits": [_NO_EDIT | e for e in fix[1]]}


class ScriptedWorker:
    """The review module's own fake worker, slowed down so progress is visible."""

    def __init__(self, delay: float) -> None:
        from ...review import FakeWorker

        self.delay = delay
        self.inner = FakeWorker(reply)

    async def run(self, prompt: str, schema: dict[str, Any], **options: Any) -> WorkerResult:
        await asyncio.sleep(self.delay)
        return await self.inner.run(prompt, schema, **options)


class DemoEngine(Engine):
    """Labels every run as scripted, whatever model the caller asked for."""

    def create_run(
        self, design_path: str | Path, config: RunConfig | None = None, *, confine: bool = True
    ) -> Run:
        scripted = {"worker": "fake", "model": "scripted-demo"}
        config = (config or RunConfig()).model_copy(update=scripted)
        return super().create_run(design_path, config, confine=confine)


def create_demo(
    root: Path, *, require_approval: bool = True, delay: float = 0.7
) -> tuple[Engine, Run]:
    async def gather_facts(design: Any, worker: Any, cache: Path) -> dict[str, PartFacts]:
        return _facts() if design.part("U1") else {}

    modules = Modules(gather_facts=gather_facts, make_worker=lambda config: ScriptedWorker(delay))
    (root / DESIGN).write_text(files(__package__).joinpath(DESIGN).read_text())
    engine = DemoEngine(root, modules)
    return engine, engine.create_run(DESIGN, RunConfig(require_approval=require_approval))
