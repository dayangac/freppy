"""Deterministic matching of findings to ground truth. The same rules serve every arm.

A finding is a hit when it is placed on the fault and its kind agrees. Placed means a shared pin,
or a shared part plus a shared net, or a shared part when the fault has no pins. When only one of
the two holds, or the finding names more than MAX_PLACES places, it goes to a person.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Literal

from freppy.ingest.nets import unescape_net
from freppy.models import Finding, Severity

from .cases import Case, Judgement, KnownIssue, Truth

MAX_PLACES = 12
Verdict = Literal["hit", "neutral", "unclear", "unmatched"]

_CONNECT = {"wrong_connection", "missing_connection", "floating_pin"}
_RULES: dict[str, set[str]] = {
    "control-pin-inactive": {"wrong_connection", "floating_pin", "missing_pull"},
    "crystal-load": {"wrong_value"},
    "crystal-pads": {"wrong_pinout", "wrong_connection", "wrong_footprint"},
    "crystal-pin-grounded": {"wrong_connection"},
    "decoupling-far": {"layout"},
    "decoupling-missing": {"missing_decoupling", "missing_part"},
    "feedback-divider": {"wrong_value"},
    "feedback-tied": {"wrong_value", "missing_part"},
    "i2c-pullup-missing": {"missing_pull"},
    "input-undriven": {"floating_pin"},
    "led-no-resistor": {"missing_part"},
    "net-function-mismatch": {"pin_capability", "swapped_signals"},
    "net-name-typo": {"wrong_connection", "missing_connection"},
    "output-capacitor-missing": {"missing_decoupling", "missing_part"},
    "output-contention": {"contention", "wrong_connection"},
    "package-mismatch": {"wrong_footprint"},
    "pair-crossed": {"swapped_signals"},
    "pin-lacks-function": {"pin_capability"},
    "pin-pad-mismatch": {"wrong_footprint", "wrong_pinout"},
    "pinout-mismatch": {"wrong_pinout"},
    "polarity-reversed": {"reversed_polarity"},
    "power-pin-wrong-rail": {"wrong_supply", "overvoltage"},
    "required-level-floating": {"floating_pin", "missing_pull"},
    "sd-pullup-missing": {"missing_pull", "missing_part"},
    "serial-reversed": {"swapped_signals"},
    "shorted-part": {"wrong_connection"},
    "signal-above-supply": {"overvoltage", "level_mismatch"},
    "supply-marked-unused": {"floating_pin", "missing_connection", "wrong_supply"},
    "supply-voltage-limit": {"overvoltage"},
    "track-too-thin": {"layout"},
    "transceiver-in-standby": {"floating_pin", "missing_pull"},
    "uart-not-crossed": {"swapped_signals"},
    "contact-spacing": {"layout"},
    "mains-not-checked": {"layout"},
    "voltage-not-known": {"layout"},
    "voltage-spacing": {"layout"},
    "usb-c-cc": {"missing_cc", "missing_pull"},
    "usb-data-swapped": {"swapped_signals"},
    "review.power": {"wrong_supply"},
    "review.ground": {"wrong_connection"},
    "review.enable": {"floating_pin", "missing_pull"},
    "review.decoupling": {"missing_decoupling"},
    "review.missing_part": {"missing_part"},
    "review.value": {"wrong_value"},
    "review.voltage_limit": {"overvoltage"},
    "review.logic_level": {"level_mismatch"},
    "review.polarity": {"reversed_polarity"},
    "review.pinout": {"wrong_pinout"},
    "review.swapped_signal": {"swapped_signals"},
    "review.pull_resistor": {"missing_pull"},
    "review.strap_or_reset": {"floating_pin", "missing_pull"},
    "review.footprint": {"wrong_footprint"},
    "review.layout": {"layout"},
    "erc_pin_not_connected": {"floating_pin", "missing_connection"},
    "erc_pin_not_driven": {"floating_pin"},
    "erc_power_pin_not_driven": {"wrong_supply", "missing_connection"},
    "erc_pin_to_pin": {"contention", "wrong_connection"},
    "erc_multiple_net_names": {"wrong_connection"},
    "erc_label_dangling": _CONNECT,
    "erc_wire_dangling": _CONNECT,
}
# Titles add to the rule's kinds, since one topic such as "power" covers several mistakes.
_WORDS = [
    ((r"\b(?:swapped|reversed|crossed|uncrossed|exchanged|transposed|straight.through)\b|not cross"
     r"|\b(?:tx|txd)\b.*\b(?:tx|txd)\b"), {"swapped_signals"}),
    (r"\b(?:backwards?|reverse[ds]?|polarity|cathode|anode|can never (?:light|conduct))\b",
     {"reversed_polarity"}),
    (r"\b(?:float(?:s|ing)?|unconnected|not connected|left open|undriven|no.connect)\b",
     {"floating_pin", "missing_connection"}),
    (r"\bpull.?(?:up|down)s?\b", {"missing_pull"}),
    (r"\bcc[12]?\b", {"missing_cc"}),
    (r"\b(?:decoupling|bypass|bulk|input|output|vcap\w*) ?(?:cap\w*)", {"missing_decoupling"}),
    (r"\b(?:over.?voltage|exceeds?|above|absolute max\w*|too high)\b", {"overvoltage"}),
    (r"\b(?:wrong (?:rail|supply)|instead of \+?\d|powered from|supplied from|fed (?:from|by))",
     {"wrong_supply"}),
    (r"\b(?:logic|signal|io|i/o).{0,12}level|\b5 ?v\b.{0,40}\b3[.v]3", {"level_mismatch"}),
    ((r"\binput.only\b|\bnot (?:capable|support\w*)|\bcannot (?:drive|output)|\badc2\b"
     r"|\bhardware (?:sck|spi)"
     r"|\b(?:no|not an?|lacks?(?: an?)?|without(?: an?)?) (?:adc|analog\w*|us?art|usb)\b"),
     {"pin_capability"}),
    (r"\b(?:footprint|land pattern|package)\b", {"wrong_footprint"}),
    (r"\bpin.?out\b|\bpin (?:order|numbering|mapping)", {"wrong_pinout"}),
    (r"\bfeedback\b|\bdivider\b|\bwrong value\b", {"wrong_value"}),
    (r"\b(?:pnp|npn|p.channel|n.channel|wrong (?:part|transistor))\b", {"wrong_part"}),
    (r"\b(?:contention|both drive|drive each other|two outputs)\b", {"contention"}),
]  # fmt: skip
_WORDS_RE = [(re.compile(p, re.IGNORECASE), kinds) for p, kinds in _WORDS]


_CLASS = {
    "swapped_signals": "pin order",
    "wrong_pinout": "pin order",
    "pin_capability": "pin lacks function",
    "floating_pin": "required pin unconnected",
    "missing_connection": "required pin unconnected",
    "missing_pull": "support circuit",
    "missing_cc": "support circuit",
    "missing_decoupling": "support circuit",
    "missing_part": "support circuit",
    "wrong_value": "support circuit",
    "wrong_footprint": "footprint",
    "reversed_polarity": "polarity",
    "overvoltage": "supply or level",
    "wrong_supply": "supply or level",
    "level_mismatch": "supply or level",
}


def fault_class(truth: Truth) -> str:
    """The class of the fault's first, most specific kind."""
    return _CLASS.get(truth.kinds[0], "other") if truth.kinds else "other"


def kinds(finding: Finding) -> set[str]:
    found = set(_RULES.get(finding.rule, ()))
    for pattern, extra in _WORDS_RE:
        if pattern.search(finding.title):
            found |= extra
    return found


@dataclass
class _Places:
    pins: set[str]
    refs: set[str]
    nets: set[str]


def _finding_places(finding: Finding) -> _Places:
    locs = finding.locations
    return _Places(
        {f"{x.ref}.{x.pin}" for x in locs if x.ref and x.pin},
        {x.ref for x in locs if x.ref},
        {unescape_net(x.net) or "" for x in locs if x.net},
    )


def _truth_places(truth: Truth | KnownIssue | Judgement) -> _Places:
    return _Places(set(truth.pins), set(truth.refs), {unescape_net(n) or "" for n in truth.nets})


def relation(finding: Finding, truth: Truth | KnownIssue | Judgement) -> Verdict:
    ours, theirs = _finding_places(finding), _truth_places(truth)
    refs, nets = ours.refs & theirs.refs, ours.nets & theirs.nets
    placed = bool(ours.pins & theirs.pins or (refs and nets) or (refs and not theirs.pins))
    agrees = bool(kinds(finding) & set(truth.kinds))
    if placed and agrees:
        return "hit" if len(finding.locations) <= MAX_PLACES else "unclear"
    if placed or (agrees and (refs or nets)):
        return "unclear"
    return "unmatched"


def key(case_id: str, finding: Finding) -> str:
    """Names a finding without its arm, so a reviewer cannot tell who wrote it."""
    places = sorted(f"{x.ref}|{x.pin}|{x.net}" for x in finding.locations)
    text = json.dumps([case_id, finding.rule, finding.title, finding.detail, places])
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass
class Scored:
    hits: set[str] = field(default_factory=set)
    maybe: set[str] = field(default_factory=set)
    unclear: list[Finding] = field(default_factory=list)
    unconfirmed: list[list[Finding]] = field(default_factory=list)
    false: int = 0
    refuted: set[str] = field(default_factory=set)
    confirmed_real: int = 0
    by_proof: dict[str, dict[str, int]] = field(default_factory=dict)
    verdicts: list[tuple[str, str]] = field(default_factory=list)


def counted(finding: Finding) -> bool:
    return finding.severity != Severity.info and not finding.is_gap


PROOF_COUNTS = ("caught", "real", "false", "unconfirmed", "unclear")


def _by_proof(
    groups: list[list[Finding]], state: dict[str, str], caught: dict[str, set[str]]
) -> dict[str, dict[str, int]]:
    """Faults caught and other findings, by what backs the finding. A finding that shares a group
    with a hit is not unconfirmed."""
    faults: dict[str, set[str]] = {}
    out: dict[str, dict[str, int]] = {}
    for group in groups:
        settled = bool({state[f.id] for f in group} & {"hit", "neutral", "unclear", "real"})
        for f in group:
            row = out.setdefault(f.proof or "model", dict.fromkeys(PROOF_COUNTS, 0))
            faults.setdefault(f.proof or "model", set()).update(caught.get(f.id, ()))
            if state[f.id] in ("real", "false", "unclear"):
                row[state[f.id]] += 1
            elif state[f.id] == "unmatched" and not settled:
                row["unconfirmed"] += 1
    for proof, row in out.items():
        row["caught"] = len(faults[proof])
    return out


VERDICTS = ("fault", "harmless", "false", "open", "unjudged")
_STATE = {"fault": "real", "harmless": "false", "false": "false", "open": "neutral"}
_VERDICT = {"real": "fault", "neutral": "open"}


def _judged(finding: Finding, claims: list[Judgement]) -> Judgement | None:
    """The stored claim that this finding repeats, unless several claims with other verdicts fit."""
    near = [j for j in claims if relation(finding, j) == "hit"]
    return near[0] if len({j.verdict for j in near}) == 1 else None


def score(
    case: Case,
    findings: list[Finding],
    groups: list[list[str]] | None = None,
    decisions: dict[str, str] | None = None,
    refuted: list[Finding] | None = None,
    judgements: list[Judgement] | None = None,
) -> Scored:
    """`groups` lists finding ids that report one fault; `decisions` maps key() to a person's
    verdict: a truth id, "real", "false" or "neutral". `judgements` are claims judged before."""
    claims = [j for j in judgements or [] if case.id in j.cases]
    exact = {k: j for j in claims for k in j.keys}
    decisions = {k: j.truth or j.verdict for k, j in exact.items()} | (decisions or {})
    verdict: dict[str, str] = {}
    out = Scored()
    state: dict[str, str] = {}
    caught: dict[str, set[str]] = {}
    findings = [f for f in findings if counted(f)]
    for finding in findings:
        decided = decisions.get(key(case.id, finding))
        if decided in {t.id for t in case.truths}:
            out.hits.add(decided)
            caught[finding.id] = {decided}
            state[finding.id] = "hit"
            verdict[finding.id] = "fault"
            continue
        if decided:
            verdict[finding.id] = _VERDICT.get(decided, decided)
            state[finding.id] = _STATE.get(decided, decided)
            continue
        relations = {t.id: relation(finding, t) for t in case.truths}
        if hit := {t for t, r in relations.items() if r == "hit"}:
            out.hits |= hit
            caught[finding.id] = hit
            state[finding.id] = "hit"
        elif any(relation(finding, k) == "hit" for k in case.known):
            state[finding.id] = "neutral"
            verdict[finding.id] = "fault"
        elif claim := _judged(finding, claims):
            state[finding.id] = _STATE[claim.verdict]
            verdict[finding.id] = claim.verdict
        elif near := {t for t, r in relations.items() if r == "unclear"}:
            out.maybe |= near
            out.unclear.append(finding)
            state[finding.id] = "unclear"
        else:
            state[finding.id] = "unmatched"
        if state[finding.id] == "hit":
            verdict[finding.id] = "fault"
    out.maybe -= out.hits
    out.refuted = {
        t.id for t in case.truths for f in refuted or [] if relation(f, t) == "hit"
    } - out.hits
    out.verdicts = [(f.severity.value, verdict.get(f.id, "unjudged")) for f in findings]
    by_id = {f.id: f for f in findings}
    grouped = [[by_id[i] for i in g if i in by_id] for g in groups or []]
    seen = {f.id for g in grouped for f in g}
    grouped += [[f] for f in findings if f.id not in seen]
    out.by_proof = _by_proof(grouped, state, caught)
    for group in filter(None, grouped):
        states = {state[f.id] for f in group}
        if states & {"hit", "neutral", "unclear"}:
            continue
        if "real" in states:
            out.confirmed_real += 1
        elif "unmatched" in states:
            out.unconfirmed.append(group)
        else:
            out.false += 1
    return out
