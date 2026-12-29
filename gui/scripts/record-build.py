# Usage: uv run python gui/scripts/record-build.py   (scripted model replies, real solver and router)
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "author"))

import author_fakes as f

from freppy.author import build
from freppy.machine import get_machine, list_machines
from freppy.review import FakeWorker

TEXT = (
    "A small status light that runs from 5 V. An ATtiny412 on 3.3 V blinks one LED. "
    "Bring out UPDI for programming and one spare pin on a header. Keep it under 40 x 30 mm."
)
SPEC = {
    "title": "status-light",
    "requirements": [
        "Runs from a 5 V input on a two-pin header",
        "Supplies the processor with 3.3 V",
        "One LED driven by the processor",
        "UPDI and one spare pin on a header",
        "Board no larger than 40 x 30 mm",
    ],
    "assumptions": ["The 5 V supply is regulated", "The LED may run at about 4 mA"],
    "questions": ["Should the board have mounting holes?"],
    "impossible": "", "placement": [], "width": 0, "height": 0,
    "parts": [
        f.need("U1", "ATtiny412", "Processor"),
        f.need("U2", "AMS1117-3.3", "3.3 V regulator"),
        f.need("C1", "C", "Regulator input capacitor, 10 uF", ["C_0805_2012Metric"]),
        f.need("C2", "C", "Regulator output capacitor, 22 uF", ["C_0805_2012Metric"]),
        f.need("C3", "C", "Decoupling for U1, 100 nF", ["C_0603_1608Metric"]),
        f.need("R1", "R", "LED series resistor, 330", ["R_0603_1608Metric"]),
        f.need("D1", "LED", "Status light", ["LED_0805_2012Metric"]),
        f.need("J1", "Conn_01x02", "5 V input", ["PinHeader_1x02_P2.54mm_Vertical"]),
        f.need("J2", "Conn_01x04", "UPDI and spare pin", ["PinHeader_1x04_P2.54mm_Vertical"]),
    ],
}  # fmt: skip
NETS = {
    "5V": ["J1.1", "U2.VI", "C1.1"],
    "3V3": ["U2.VO", "C2.1", "C3.1", "U1.VCC", "J2.1"],
    "GND": ["J1.2", "U2.GND", "C1.2", "C2.2", "C3.2", "U1.GND", "D1.K", "J2.4"],
    "UPDI": ["U1.PA0", "J2.2"],
    "SPARE": ["U1.PA1", "J2.3"],
    "LED": ["U1.PA3", "R1.1"],
    "LED_A": ["R1.2", "D1.A"],
}
CURRENTS = [
    {"net": "5V", "amps": 0.05, "volts": 5, "basis": "example"},
    {"net": "3V3", "amps": 0.05, "volts": 3.3, "basis": "example"},
]
LAYOUT = {"demands": [], "ideas": [
    f.idea("power on the left", f.rule("edge", "J1", edge="left"), f.rule("edge", "J2", edge="right"),
           f.rule("near", "C1.1", "U2.3", distance=1), f.rule("near", "C3.1", "U1.1", distance=1)),
    f.idea("headers on one side", f.rule("edge", "J1", edge="bottom"), f.rule("edge", "J2", edge="bottom"),
           f.rule("near", "C3.1", "U1.1", distance=1), f.rule("near", "C2.1", "U2.2", distance=2)),
]}  # fmt: skip


async def record(name: str, count: int) -> dict:
    names = [p["ref"] for p in SPEC["parts"]]
    worker = FakeWorker(f.replies(
        spec=SPEC, parts=f.picks(names), layout=LAYOUT,
        netlist=f.netlist(NETS, no_connect=["U1.PA2", "U1.PA6", "U1.PA7"], currents=CURRENTS),
    ))  # fmt: skip
    events, began = [], time.time()
    found = await build(TEXT, get_machine(name), worker, candidates=count,
                        on_event=lambda e: events.append(json.loads(json.dumps(e))))  # fmt: skip
    print(f"{time.time() - began:.1f} s, {len(events)} events", {e["type"] for e in events})
    print([(c.id, c.legal, c.score) for c in found][:12], [x.title for x in found[0].findings])
    keep = {c.id: c.design.model_dump(mode="json") for c in found[:8] if c.design}
    led = {e["id"] for e in events if e["type"] == "candidate" and e["leads"]}
    keep |= {c.id: c.design.model_dump(mode="json") for c in found if c.id in led and c.design}
    for design in keep.values():
        design["source"] = design["name"]
    if len(found) < 2:
        sys.exit(f"{name}: the build stopped early: {found[0].findings}")
    final = [c.model_dump(mode="json", exclude={"design"}) | {"findings": []} for c in found]
    return {"machine": name, "spec": TEXT, "events": events, "candidates": final, "designs": keep}


async def main() -> None:
    builds = [await record("jlcpcb-2layer", 48), await record("mill-1-64", 24)]
    machines = [m.model_dump(mode="json") for m in list_machines()]
    out = ROOT / "gui" / "src" / "mock" / "build.json"
    out.write_text(json.dumps({"builds": builds, "machines": machines}))
    print(out.stat().st_size)


if __name__ == "__main__":
    asyncio.run(main())
