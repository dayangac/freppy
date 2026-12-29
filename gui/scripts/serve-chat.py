# Usage: uv run python gui/scripts/serve-chat.py <copy of a workspace> <port> [dist]   (scripted replies, real everything else)
import asyncio
import json
import re
import runpy
import sys
from pathlib import Path

import uvicorn

from freppy.chat import demo as chat_demo
from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.review import FakeWorker
from freppy.server import create_app

rec = runpy.run_path(str(Path(__file__).with_name("record-build.py")))
f = rec["f"]
step = chat_demo._step
DELAY = 0.8


def chat(call):
    if call.label == "chat.consent":
        return {"reason": "scripted", "asked": True}
    found = re.search(r"latest message, as JSON: (.*)", call.prompt)
    text = " ".join(json.loads(found[1])).lower() if found else ""
    results = chat_demo._results(call.prompt)
    if results:
        lines = [r.get("error") or str(r["data"].get("outcome") or "Done.") if isinstance(r.get("data"), dict) else str(r.get("error") or "Done.") for r in results.values()]
        return step("\n".join(lines))
    if part := re.search(r"\b([a-z]{1,2}\d+)\b", text):
        return step("", ("find", {"kind": "part", "query": part[1].upper()}))
    if "round" in text or "circle" in text:
        return step("", ("relayout", {"shape": "circle"}))
    if "smaller" in text:
        return step("", ("relayout", {"smaller": True}))
    if "check" in text:
        return step("I check the design.", ("check_design", {"repair": "repair" in text}))
    if "build" in text:
        return step("", ("build_board", {"description": text, "layouts": 24}))
    if "which" in text:
        return step("", ask={"question": "Which board do you mean?", "options": ["Check the first", "Build a new one"]}, finished=True)
    return step("", ("list_designs", {}))


class Worker:
    def __init__(self):
        names = [p["ref"] for p in rec["SPEC"]["parts"]]
        self.author = FakeWorker(f.replies(
            spec=rec["SPEC"], parts=f.picks(names), layout=rec["LAYOUT"],
            netlist=f.netlist(rec["NETS"], no_connect=["U1.PA2", "U1.PA6", "U1.PA7"], currents=rec["CURRENTS"]),
        ), cost_usd=0.02)  # fmt: skip
        self.rest = FakeWorker(self.reply, cost_usd=0.01)

    @staticmethod
    def reply(call):
        if call.label.startswith("chat."):
            return chat(call)
        kind = call.label.split(":")[0]
        if kind == "review":
            return {"findings": []}
        if kind == "verify":
            return {"reason": "scripted", "verdict": "refuted", "confidence": 0.5}
        return {"possible": False, "summary": "", "edits": []}

    async def run(self, prompt, schema, **options):
        await asyncio.sleep(DELAY)
        mine = options.get("label", "").split(":")[0].split(".")[0]
        return await (self.rest if mine in ("chat", "review", "verify", "repair", "fix") else self.author).run(prompt, schema, **options)


if __name__ == "__main__":
    engine = Engine(Path(sys.argv[1]), modules=Modules(make_worker=lambda _config: Worker()))
    dist = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    uvicorn.run(create_app(engine, dist=dist), host="127.0.0.1", port=int(sys.argv[2]), log_level="warning")
