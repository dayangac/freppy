from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any

NO_BUILD = "The demo has scripted replies, so it cannot build boards. It can check the design."


def _step(text: str, *actions: tuple[str, dict[str, Any]], **more: Any) -> dict[str, Any]:
    calls = [{"name": name, "args": args} for name, args in actions]
    return {"text": text, "actions": calls, "ask": None, "targets": [],
            "finished": not actions} | more  # fmt: skip


def _results(prompt: str) -> dict[str, dict[str, Any]]:
    found = re.findall(r'<data id="(\w+)" name="result of (\w+)">\n(.*)\n</data id="\1">', prompt)
    return {name: json.loads(text) for _, name, text in found if not text.endswith("(cut)")}


def reply(call: Any) -> dict[str, Any]:
    """Scripted chat replies, picked from simple words in the user's message."""
    if call.label == "chat.consent":
        return {"reason": "scripted", "asked": True}
    message = re.search(r"latest message, as JSON: (.*)", call.prompt)
    text = " ".join(json.loads(message[1])).lower() if message else ""
    results = _results(call.prompt)
    if "none" in results:
        return _step("I have no scripted answer for that.")
    if waits := results.get("check_design", {}).get("repair"):
        return _step(f"The check proposes a repair: {waits['summary']}. It is tried on a copy. "
                     "Approve or reject it in the panel.")  # fmt: skip
    if done := results.get("check"):
        titles = "\n".join(f"- {f['title']}" for f in done["data"]["worst_findings"])
        return _step(f"{done['data']['outcome']}.\n{titles}")
    if results:
        lines = [r.get("error") or json.dumps(r["data"])[:300] for r in results.values()]
        return _step("\n".join(lines))
    if "check" in text:
        return _step("Checking the demo design.", ("check_design", {}))
    if "build" in text or "smaller" in text:
        return _step(NO_BUILD)
    if "stop" in text:
        return _step("", ("stop_job", {}))
    if "yes" in text or "approve" in text:
        return _step("Only the button in the panel can approve a repair.")
    if "which" in text:
        ask = {"question": "What do you want?", "options": ["Check it", "List the designs"]}
        return _step("", ask=ask, finished=True)
    if part := re.search(r"\b([a-z]{1,2}\d+)\b", text):
        return _step("", ("find", {"kind": "part", "query": part[1]}))
    if "open" in text:
        return _step("", ("open_design", {"design": "sensor"}))
    return _step("", ("list_designs", {}))


def main() -> None:
    """A server with the bundled design and scripted replies, for work on the page."""
    import typer

    from ..cli import serve
    from ..engine.demo import create_demo

    def run(port: int = 0) -> None:
        with tempfile.TemporaryDirectory(prefix="freppy-chat-demo-") as folder:
            engine, _ = create_demo(Path(folder))
            serve(engine, port, False)

    typer.run(run)


if __name__ == "__main__":
    main()
