"""Usage: judge.py OUT blind|open. `blind` hides which arm made a board; `open` tells it."""

from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

from checklist import checked

from freppy.models import Design

INNER = re.compile(r"^B\d+_")


def hidden(design: Design) -> Design:
    """Net names that only a block makes would give the arm away."""
    data = design.model_copy(deep=True)
    for net in data.nets:
        net.name = INNER.sub("", net.name)
    for part in data.parts:
        for pin in part.pins:
            pin.net = pin.net and INNER.sub("", pin.net)
    return data


def circuit(design: Design) -> str:
    return "\n".join(
        f"  {p.ref} {p.value} [{p.footprint}] "
        + " ".join(f"{x.number}{f'({x.name})' if x.name else ''}={x.net or '-'}" for x in p.pins)
        for p in design.parts
    )


def blind(root: Path) -> None:
    key_file = root / "key.json"
    key = json.loads(key_file.read_text()) if key_file.exists() else {}
    jobs = [f.parent.name for f in root.glob("main-*/summary.json")]
    new = [j for j in jobs if j not in key.values()]
    random.shuffle(new)
    key |= {f"{len(key) + n:03}": job for n, job in enumerate(new, 1)}
    key_file.write_text(json.dumps(key))
    verdicts = {}
    for number, job in sorted(key.items(), key=lambda x: (x[1].split("-")[1], x[0])):
        name = job.split("-")[1]
        run = json.loads((root / job / "summary.json").read_text())
        checks, shown = {}, "  no board"
        if run["kicad"]:
            found = json.loads((root / job / "result.json").read_text())
            design = next(c["design"] for c in found if c["id"] == run["candidate"])
            design = hidden(Design.model_validate(design))
            checks, shown = checked(name, design), circuit(design)
        good = bool(run["kicad"] and run["copper"] and all(checks.values()))
        verdicts[number] = {"good": good, "checks": checks, "copper": run["copper"]}
        wrong = [k for k, v in checks.items() if not v]
        print(f"{number} {name} {'GOOD' if good else 'not good'} kicad={run['kicad']} "
              f"copper={run['copper']} wrong={wrong}\n{shown}")  # fmt: skip
    (root / "verdicts.json").write_text(json.dumps(verdicts, indent=1))


def unblind(root: Path) -> None:
    key = json.loads((root / "key.json").read_text())
    verdicts = json.loads((root / "verdicts.json").read_text())
    for number, job in sorted(key.items(), key=lambda x: x[1]):
        run = json.loads((root / job / "summary.json").read_text())
        wrong = [k for k, v in verdicts[number]["checks"].items() if not v]
        print(job, "GOOD" if verdicts[number]["good"] else "not good", run["blocks"], wrong,
              run["lost"][:200], f"${run['cost']:.3f} {run['wall']} s {run['calls']} calls")  # fmt: skip


if __name__ == "__main__":
    {"blind": blind, "open": unblind}[sys.argv[2]](Path(sys.argv[1]))
