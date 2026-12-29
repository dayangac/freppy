"""Case manifest models and loading."""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

ROOT = Path(__file__).resolve().parent
CORPUS = ROOT / "corpus"
CACHE = CORPUS / "cache"
# Outside the repository, so that nobody meets held-out boards by listing or searching a folder.
PRIVATE = Path(
    os.environ.get("FREPPY_BENCH_PRIVATE") or Path.home() / ".local" / "share" / "freppy-bench"
)
MANIFEST = CORPUS / "manifest.json"
HELDOUT = CORPUS / "heldout.json"
CHALLENGE = "challenge.json"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(_Model):
    repo: str
    licence: str
    commit: str
    schematic: str


class Proof(_Model):
    """What must differ between the faulty and the fixed netlist for the fault to be real."""

    moved: list[str] = []
    added: list[str] = []
    changed: list[str] = []
    unconnected: list[str] = []
    joined: list[str] = []


class Truth(_Model):
    id: str
    kinds: list[str]
    refs: list[str]
    pins: list[str] = []
    nets: list[str] = []
    description: str
    evidence: Literal["netlist-diff", "author-report", "injected"] = "netlist-diff"
    proof: Proof = Proof()


class KnownIssue(_Model):
    """A real but unscored issue: matching findings count neither as hits nor as false."""

    kinds: list[str]
    refs: list[str]
    pins: list[str] = []
    nets: list[str] = []
    description: str


class Judgement(_Model):
    """A judged claim about dev boards. `keys` are the findings judged; others match by place and kind."""

    id: str
    cases: list[str]
    claim: str
    verdict: Literal["fault", "harmless", "false", "open"]
    reason: str
    truth: str = ""
    kinds: list[str] = []
    refs: list[str] = []
    pins: list[str] = []
    nets: list[str] = []
    keys: list[str] = []


class Injection(_Model):
    op: str
    seed: int
    args: list[str] = []
    note: str = ""


class Datasheet(_Model):
    name: str
    url: str
    sha256: str
    values: list[str]


class Case(_Model):
    id: str
    kind: Literal["real", "injected", "clean", "challenge"]
    split: Literal["dev", "heldout"]
    cluster: str
    source: Source
    fixed: Source | None = None
    evidence: list[str] = []
    note: str = ""
    found_by: str = ""
    selection: Literal["fault-words", "change-log", "neutral", ""] = ""
    reviewed: str = ""
    tuned: bool = False
    truths: list[Truth] = []
    known: list[KnownIssue] = []
    injection: Injection | None = None
    datasheets: list[Datasheet] = []
    schematic_only: bool = False


def secret(case: Case) -> bool:
    return case.split != "dev" or case.kind == "challenge"


def store(case: Case) -> Path:
    if not secret(case):
        return CACHE
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    return PRIVATE


def digest(cases: list[dict[str, Any]]) -> str:
    """Over the stored JSON, not the models, so a new model field does not change it."""
    return hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest()


def seal(reason: str, manifest: Path = MANIFEST) -> bool:
    """Record a deliberate change of the held-out cases; nothing else may change the digest."""
    data = json.loads(manifest.read_text())
    hidden = json.loads(manifest.with_name("heldout.json").read_text())["cases"]
    held = data["heldout"]
    new = digest(hidden)
    if held["sha256"] == new:
        return False
    held["sha256"] = new
    held["counts"] = dict(Counter(c["kind"] for c in hidden))
    now = datetime.now().astimezone().isoformat(timespec="minutes")
    held.setdefault("changes", []).append({"at": now, "sha256": new, "reason": reason})
    manifest.write_text(json.dumps(data, indent=1) + "\n")
    return True


def exposures(path: Path = CORPUS / "exposure.json") -> list[dict[str, Any]]:
    return json.loads(path.read_text())["records"] if path.exists() else []


def judgements(path: Path = CORPUS / "judgements.json") -> list[Judgement]:
    if not path.exists():
        return []
    return [Judgement.model_validate(j) for j in json.loads(path.read_text())]


def seen_boards() -> set[str]:
    """Held-out cases whose board was used while freppy was built."""
    return {c for r in exposures() if r["board_used"] for c in r["cases"]}


def load_cases(manifest: Path = MANIFEST, heldout: Path | None = None) -> list[Case]:
    data = json.loads(manifest.read_text())
    cases = [Case.model_validate(c) for c in data["cases"]]
    path = heldout or manifest.with_name("heldout.json")
    if path.exists():
        hidden = json.loads(path.read_text())["cases"]
        if digest(hidden) != data["heldout"]["sha256"]:
            raise ValueError("held-out cases differ from the digest fixed in the manifest")
        cases += [Case.model_validate(c) for c in hidden]
    extra = manifest.with_name(CHALLENGE)
    if extra.exists():
        cases += [Case.model_validate(c) for c in json.loads(extra.read_text())["cases"]]
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case id")
    return cases


def select(cases: list[Case], spec: str) -> list[Case]:
    """`all` (without the challenge board), a kind, a split, `kind:split`, or comma-separated ids."""
    chosen: dict[str, Case] = {}
    for item in filter(None, (s.strip() for s in spec.split(","))):
        words = set(item.split(":"))
        if item == "all":
            found = [c for c in cases if c.kind != "challenge"]
        elif words <= {"real", "injected", "clean", "challenge", "dev", "heldout"}:
            found = [c for c in cases if words <= {c.kind, c.split}]
        else:
            found = [c for c in cases if c.id == item]
        if not found:
            raise ValueError(f"no case matches {item!r}")
        chosen |= {c.id: c for c in found}
    return list(chosen.values())
