from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from ..interfaces import Worker, WorkerError
from ..models import (
    Cite,
    Design,
    EditOp,
    Finding,
    FindingStatus,
    Fix,
    Location,
    Part,
    PartFacts,
    Pin,
    Severity,
)
from . import prompts
from .slices import clean, neighbourhood, render, render_facts
from .worker import ask

log = logging.getLogger(__name__)

DESIGN = "design"
_NOT_RUN = "Not checked: the model call failed."
MAX_EDITS = 12
# A less certain refutation leaves the claim open, since a lost true claim costs a board.
REFUTE = 0.7

Topic = Literal[
    "power", "ground", "enable", "decoupling", "missing_part", "value", "voltage_limit",
    "logic_level", "current", "polarity", "pinout", "swapped_signal", "pull_resistor",
    "strap_or_reset", "clock", "footprint", "layout", "other",
]  # fmt: skip


class _Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Claim(Protocol):
    topic: Topic
    severity: Severity
    title: str
    claim: str
    confidence: float


class VerifyReply(_Reply):
    reason: str = Field(max_length=2000)
    verdict: Literal["refuted", "confirmed", "unsure"]
    confidence: float = Field(ge=0, le=1)


class NewPin(_Reply):
    number: str
    name: str
    net: str


class NewPart(_Reply):
    value: str
    footprint: str
    pins: list[NewPin]


class RawEdit(_Reply):
    op: Literal["connect", "disconnect", "set_value", "set_footprint", "add_part", "remove_part"]
    ref: str
    pin: str | None
    net: str | None
    value: str | None
    footprint: str | None
    part: NewPart | None


class FixReply(_Reply):
    possible: bool
    summary: str
    edits: list[RawEdit] = Field(max_length=MAX_EDITS)


def make_finding(
    design: Design,
    raw: Claim,
    places: list[tuple[str | None, str | None, str | None]],
    cites: list[Cite],
) -> Finding:
    """A finding whose design evidence is read from the design, not taken from the reply."""
    evidence, locations = [], []
    for ref, number, net in places:
        part = design.part(ref) if ref else None
        pin = part.pin(number) if part and number else None
        if part and pin:
            net = pin.net
            quote = f"{ref}.{number} -> {net or '(unconnected)'}"
        elif part:
            quote = f"{ref}: {clean(part.value)} {clean(part.footprint or '')}".strip()
        else:
            members = design.net(net).nodes if net and design.net(net) else []
            quote = f"{net}: {', '.join(f'{n.ref}.{n.pin}' for n in members[:12])}"
        evidence.append(Cite(source=DESIGN, quote=quote))
        at = part.placement if part else None
        locations.append(
            Location(ref=ref, pin=number, net=net, x=at.x if at else None, y=at.y if at else None)
        )
    evidence += cites
    finding = Finding(
        id="",
        rule=f"review.{raw.topic}",
        severity=raw.severity,
        title=clean(raw.title, 200),
        detail=raw.claim.strip(),
        locations=[x for i, x in enumerate(locations) if x not in locations[:i]],
        evidence=[x for i, x in enumerate(evidence) if x not in evidence[:i]],
        confidence=raw.confidence,
        origin="review",
    )
    finding.id = _id(finding)
    return finding


def _id(finding: Finding) -> str:
    places = sorted(f"{x.ref}|{x.pin}|{x.net}" for x in finding.locations)
    text = "\n".join([finding.rule, finding.title, *places])
    return f"review-{hashlib.sha256(text.encode()).hexdigest()[:10]}"


def _places(finding: Finding) -> set[str]:
    refs = {x.ref for x in finding.locations if x.ref}
    return refs or {f"net:{x.net}" for x in finding.locations}


def _pins(finding: Finding) -> set[tuple[str | None, str]]:
    return {(x.ref, x.pin) for x in finding.locations if x.pin}


def _words(finding: Finding) -> set[str]:
    return set(re.findall(r"[a-z0-9.]{3,}", f"{finding.title} {finding.detail}".lower()))


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / min(len(a), len(b)) if a and b else 0


def _same(a: Finding, b: Finding) -> bool:
    if _overlap(_places(a), _places(b)) < 0.5:
        return False
    pins_a, pins_b = _pins(a), _pins(b)
    if pins_a and pins_b and not pins_a & pins_b:
        return False
    return _overlap(_words(a), _words(b)) >= (0.4 if a.rule == b.rule else 0.6)


def dedupe(findings: list[Finding]) -> list[Finding]:
    rank = {Severity.error: 0, Severity.warning: 1, Severity.info: 2}
    kept: list[Finding] = []
    for finding in sorted(findings, key=lambda f: (rank[f.severity], -f.confidence, f.id)):
        twin = next((k for k in kept if _same(k, finding)), None)
        if twin is None:
            kept.append(finding)
        else:
            twin.evidence += [c for c in finding.evidence if c not in twin.evidence]
    return kept


def _context(design: Design, facts: dict[str, PartFacts], finding: Finding) -> tuple[str, str, str]:
    refs = [x.ref for x in finding.locations if x.ref]
    for x in finding.locations:
        net = design.net(x.net) if x.net and not x.ref else None
        refs += [n.ref for n in net.nodes[:10]] if net else []
    group = neighbourhood(design, list(dict.fromkeys(refs)))
    places = "; ".join(
        " ".join(
            f"{k}={clean(v)}" for k, v in (("ref", x.ref), ("pin", x.pin), ("net", x.net)) if v
        )
        for x in finding.locations
    )
    return places, render(design, group), render_facts(facts, group)[0]


def is_unverified(finding: Finding) -> bool:
    """True if verify() could not check this finding, so it is neither confirmed nor refuted."""
    return finding.verdict.startswith(_NOT_RUN)


async def verify(
    design: Design, facts: dict[str, PartFacts], findings: list[Finding], worker: Worker
) -> list[Finding]:
    """Try to refute each open model finding. Returns every input once, in order. Refuted ones
    are `dismissed`, unchecked ones satisfy `is_unverified`, and other origins are unchanged."""

    async def one(finding: Finding) -> Finding:
        if finding.origin != "review" or finding.status != FindingStatus.open or finding.is_gap:
            return finding
        places, slice_text, facts_text = _context(design, facts, finding)
        evidence = "\n".join(
            f"{c.source}{f' p.{c.page}' if c.page else ''}: {clean(c.quote, 300)}"
            for c in finding.evidence
        )
        prompt = prompts.VERIFY_TASK.format(
            title=clean(finding.title, 200),
            claim=prompts.data(finding.detail, "claim"),
            locations=places,
            evidence=prompts.data(evidence, "evidence"),
            design=slice_text,
            facts=facts_text,
        )
        result = finding.model_copy(update={"verdict": ""}, deep=True)
        try:
            reply = await ask(
                worker, prompt, VerifyReply, system=prompts.VERIFY, label=f"verify:{finding.id}"
            )
        except WorkerError as e:
            log.warning("could not verify %s: %s", finding.id, e)
            result.confidence = min(finding.confidence, 0.4)
            result.verdict = f"{_NOT_RUN} {e}"
            return result
        result.verdict = reply.reason.strip()
        log.info("%s %s (%.2f): %s", finding.id, reply.verdict, reply.confidence, finding.title)
        if reply.verdict == "refuted" and reply.confidence >= REFUTE:
            result.status = FindingStatus.dismissed
            result.confidence = min(finding.confidence, 1 - reply.confidence)
        elif reply.verdict == "confirmed":
            result.confidence = reply.confidence
        else:
            result.confidence = min(finding.confidence, reply.confidence, 0.5)
        return result

    return list(await asyncio.gather(*(one(f) for f in findings)))


def to_edits(raw: list[RawEdit]) -> list[EditOp]:
    """Keep only the fields each operation uses."""
    edits = []
    for e in raw:
        edit = EditOp(op=e.op, ref=e.ref)
        if e.op in ("connect", "disconnect"):
            edit.pin = e.pin
        if e.op == "connect":
            edit.net = e.net
        if e.op == "set_value":
            edit.value = e.value
        if e.op == "set_footprint":
            edit.footprint = e.footprint
        if e.op == "add_part" and e.part:
            edit.part = Part(
                ref=e.ref,
                value=e.part.value,
                footprint=e.part.footprint or None,
                pins=[
                    Pin(number=p.number, name=p.name, etype="passive", net=p.net)
                    for p in e.part.pins
                ],
            )
        edits.append(edit)
    return edits


_FOOTPRINT = re.compile(r"[\w.+-]+:[\w.,+()-]+")
_REF = re.compile(r"[A-Za-z]{1,5}\d{1,5}")
_NET = re.compile(r"[^\s\"'\\\x00-\x1f]{1,80}")


def edit_problems(design: Design, edits: list[EditOp]) -> list[str]:
    problems = []
    joined: dict[str, int] = {}
    for e in edits:
        nets = [e.net] if e.op == "connect" else [p.net for p in e.part.pins] if e.part else []
        for net in nets:
            joined[net or ""] = joined.get(net or "", 0) + 1

    def net_problem(name: str | None) -> str | None:
        if not name:
            return "needs a net"
        if design.net(name) or (joined[name] > 1 and _NET.fullmatch(name)):
            return None
        return f"net {name!r} does not exist"

    removed = {e.ref for e in edits if e.op == "remove_part"}
    seen: set[tuple[str, str, str | None]] = set()
    footprints = {p.footprint for p in design.parts if p.footprint}
    for i, e in enumerate(edits):
        at = f"edit {i + 1} ({e.op} {e.ref})"
        part = design.part(e.ref)
        key = (e.op, e.ref, e.pin)
        if key in seen:
            problems.append(f"{at}: repeated")
        seen.add(key)
        if e.op == "add_part":
            if part or not _REF.fullmatch(e.ref):
                problems.append(f"{at}: ref is in use or malformed")
            if not e.part or not e.part.pins or not e.part.value.strip():
                problems.append(f"{at}: needs a part with a value and pins")
                continue
            if len({p.number for p in e.part.pins}) != len(e.part.pins):
                problems.append(f"{at}: pin numbers repeat")
            if e.part.footprint and not (
                e.part.footprint in footprints or _FOOTPRINT.fullmatch(e.part.footprint)
            ):
                problems.append(f"{at}: malformed footprint")
            problems += [f"{at}: {m}" for p in e.part.pins if (m := net_problem(p.net))]
            continue
        if part is None:
            problems.append(f"{at}: no such part")
            continue
        if e.ref in removed and e.op != "remove_part":
            problems.append(f"{at}: the part is also removed")
        if e.op in ("connect", "disconnect"):
            pin = part.pin(e.pin or "")
            if pin is None:
                problems.append(f"{at}: no pin {e.pin!r}")
            elif e.op == "connect":
                if m := net_problem(e.net):
                    problems.append(f"{at}: {m}")
                elif pin.net == e.net:
                    problems.append(f"{at}: pin {e.pin} is already on {e.net}")
            elif pin.net is None:
                problems.append(f"{at}: pin {e.pin} is already unconnected")
        elif e.op == "set_value" and (not (e.value or "").strip() or e.value == part.value):
            problems.append(f"{at}: needs a new value")
        elif e.op == "set_footprint" and (
            e.footprint == part.footprint
            or not (e.footprint in footprints or _FOOTPRINT.fullmatch(e.footprint or ""))
        ):
            problems.append(f"{at}: needs a new, well-formed footprint")
    return problems


async def propose_fix(
    design: Design, facts: dict[str, PartFacts], finding: Finding, worker: Worker
) -> Fix | None:
    places, slice_text, facts_text = _context(design, facts, finding)
    prompt = prompts.FIX_TASK.format(
        title=clean(finding.title, 200),
        claim=prompts.data(finding.detail, "claim"),
        locations=places,
        design=slice_text,
        facts=facts_text,
        refs=prompts.data(" ".join(p.ref for p in design.parts), "design"),
    )
    problems: list[str] = []
    for _ in range(2):
        retry = prompts.FIX_RETRY.format(errors="; ".join(problems[:8])) if problems else ""
        reply = await ask(
            worker, prompt + retry, FixReply, system=prompts.FIX, label=f"fix:{finding.id}"
        )
        if not reply.possible or not reply.edits:
            return None
        edits = to_edits(reply.edits)
        problems = edit_problems(design, edits)
        if not problems:
            return Fix(summary=reply.summary.strip(), edits=edits)
    log.warning("no valid fix for %s: %s", finding.id, "; ".join(problems))
    return None
