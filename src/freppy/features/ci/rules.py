from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from ...models import Finding, Severity
from ..diff.settings import CLASS, PIN_MAP, RULES, Settings, circuit_severity, default_severity

RULE = "rule_loosened"
_RANK = {"ignore": 0, "warning": 1, "error": 2}
_PINS = {"ok": 2, "warning": 1, "error": 0}
_UNITS = {"": 1.0, "mm": 1.0, "um": 0.001, "mil": 0.0254, "in": 25.4, "deg": 1.0, "%": 1.0}
# The limit in the project that a custom rule of this kind replaces.
_LIMIT = {
    "hole_clearance": "min_hole_clearance", "hole_to_hole": "min_hole_to_hole",
    "edge_clearance": "min_copper_edge_clearance", "track_width": "min_track_width",
    "annular_width": "min_via_annular_width", "hole_size": "min_through_hole_diameter",
    "via_diameter": "min_via_diameter", "silk_clearance": "min_silk_clearance",
    "text_height": "min_text_height", "text_thickness": "min_text_thickness",
    "connection_width": "min_connection", "min_resolved_spokes": "min_resolved_spokes",
}  # fmt: skip


@dataclass(frozen=True)
class Loose:
    title: str
    suffix: str = ".kicad_pro"

    def finding(self) -> Finding:
        key = hashlib.sha256(self.title.encode()).hexdigest()[:12]
        return Finding(
            id=f"rule-{key}", rule=RULE, severity=Severity.error, title=self.title, origin="check",
            detail="Checks became weaker than in the base revision, so faults can stay hidden.",
        )  # fmt: skip


def loosened(old: Settings, new: Settings) -> list[Loose]:
    """What the new version no longer checks, or checks less strictly than the old one."""
    if not (old.known and new.known):
        return []
    out = [*_severities(old, new), *_limits(old, new), *_classes(old, new), *_hidden(old, new)]
    return [*out, *_custom(old, new)]


def _severities(old: Settings, new: Settings) -> list[Loose]:
    out = []
    for key in sorted({*old.rules, *new.rules}):
        if key.startswith("pins "):
            was, now = (s.rules.get(key) or PIN_MAP[key] for s in (old, new))
            weaker = _PINS.get(now, 2) > _PINS.get(was, 0)
        elif key.startswith(("severity ", "circuit severity ")):
            name = key.rpartition(" ")[2]
            usual = (circuit_severity if key.startswith("circuit") else default_severity)(name)
            was, now = (s.rules.get(key) or usual for s in (old, new))
            weaker = _RANK.get(now, 0) < _RANK.get(was, 2)
        else:
            continue
        if weaker:
            out.append(Loose(f"{key.replace('_', ' ').capitalize()}: {was}, now {now}"))
    return out


def _limits(old: Settings, new: Settings) -> list[Loose]:
    out = []
    for key in sorted({*old.rules, *new.rules}):
        kind, _, name = key.partition(" ")
        suffix = ".kicad_pcb" if kind == "board" else ".kicad_pro"
        if kind not in ("rule", "board"):
            continue
        usual = RULES.get(name)
        was, now = (s.rules.get(key, None if usual is None else f"{usual:g}") for s in (old, new))
        if name.startswith("allow_"):
            weaker = now == "yes" and was != "yes"
        elif name.startswith("min_") or name == "solder_mask_to_copper_clearance":
            weaker = _less(now, was)
        elif name.startswith("max_"):
            weaker = _less(was, now)
        else:
            continue
        if weaker:
            out.append(Loose(f"Rule {name.replace('_', ' ')}: {was}, now {now}", suffix))
    return out


def _less(a: str | None, b: str | None) -> bool:
    x, y = _length(a), _length(b)
    return y is not None and (x is None or x < y - 1e-9)


def _clearance(s: Settings, names: str = "Default") -> float:
    usual = _length(s.rules.get("net class Default, clearance"))
    usual = CLASS["clearance"] if usual is None else usual
    found = [_length(s.rules.get(f"net class {n}, clearance")) for n in names.split(", ")]
    return max(usual if v is None else v for v in found)


def _classes(old: Settings, new: Settings) -> list[Loose]:
    out = []
    names = {"Default"} | {
        k[len("net class ") :] for k, v in old.rules.items() if k.startswith("net class ") and v == "yes"
    }  # fmt: skip
    for name in sorted(names):
        was, now = _clearance(old, name), _clearance(new, name)
        if now < was - 1e-9:
            out.append(Loose(f"Clearance of net class {name}: {was:g} mm, now {now:g} mm"))
    for key in sorted({*old.rules, *new.rules}):
        first, second = old.rules.get(key), new.rules.get(key)
        if not key.startswith("class of net") or first == second:
            continue
        was, now = _clearance(old, first or "Default"), _clearance(new, second or "Default")
        if now < was - 1e-9:
            where = f"{first or 'Default'}, now {second or 'Default'}"
            out.append(Loose(f"{key.capitalize()}: {where}, with less clearance"))
    return out


def _hidden(old: Settings, new: Settings) -> list[Loose]:
    return [
        Loose(f"{k.capitalize()}") for k in new.rules if k.startswith("hidden ") and k not in old.rules
    ]  # fmt: skip


@dataclass(frozen=True)
class _Custom:
    name: str
    body: str
    where: str
    severity: str
    # Kind of constraint, and its lowest value, highest value and words.
    limits: dict[str, tuple[float | None, float | None, frozenset[str]]]


def _length(text: Any) -> float | None:
    found = re.fullmatch(r"([-+]?(?:\d+\.?\d*|\.\d+))\s*([a-z%]*)", str(text).strip())
    return float(found[1]) * _UNITS[found[2]] if found and found[2] in _UNITS else None


def _read(name: str, body: list) -> _Custom:
    limits, where, severity = {}, [], "error"
    for item in body:
        if not isinstance(item, list) or not item:
            continue
        if item[0] == "constraint" and len(item) > 1:
            low = high = None
            words = set()
            for x in item[2:]:
                if isinstance(x, list) and len(x) > 1:
                    if x[0] == "min":
                        low = _length(x[1])
                    elif x[0] == "max":
                        high = _length(x[1])
                elif (value := _length(x)) is not None:
                    low = value
                else:
                    words.add(str(x))
            limits[str(item[1])] = low, high, frozenset(words)
        elif item[0] == "severity" and len(item) > 1:
            severity = str(item[1])
        else:
            where.append(str(item))
    return _Custom(name, str(body), " ".join(sorted(where)), severity, limits)


def _bounds(kind: str, s: Settings, rules: list[_Custom]) -> tuple[float | None, float | None, set]:
    """The strictest values that hold for a kind of constraint without the rule in question."""
    lows = [r.limits[kind][0] for r in rules if kind in r.limits]
    highs = [r.limits[kind][1] for r in rules if kind in r.limits]
    words = set().union(*(r.limits[kind][2] for r in rules if kind in r.limits))
    if kind == "clearance":
        classes = [
            k[10:-11] for k in s.rules if k.startswith("net class ") and k.endswith(", clearance")
        ]
        lows += [_clearance(s, c) for c in ["Default", *classes]]
        lows.append(_length(s.rules.get("rule min_clearance")))
    elif name := _LIMIT.get(kind):
        lows.append(_length(s.rules.get(f"rule {name}", RULES[name])))
    low = max((v for v in lows if v is not None), default=None)
    return low, min((v for v in highs if v is not None), default=None), words


def _relaxes(rule: _Custom, s: Settings, others: list[_Custom]) -> list[bool]:
    """For each constraint of a rule, whether it asks for less than what holds without it."""
    out = []
    for kind, (low, high, words) in rule.limits.items():
        least, most, known = _bounds(kind, s, others)
        exists = least is not None or most is not None or bool(known)
        out.append(
            (exists and _RANK.get(rule.severity, 0) < 2)
            or (least is not None and (low is None or low < least - 1e-9))
            or (most is not None and (high is None or high > most + 1e-9))
            or (kind == "disallow" and not words >= known)
        )
    return out


def _weaker(was: _Custom, now: _Custom, s: Settings, others: list[_Custom]) -> bool:
    if _RANK.get(now.severity, 0) < _RANK.get(was.severity, 2):
        return True
    for kind, (low, high, words) in was.limits.items():
        if kind not in now.limits:
            return True
        low2, high2, words2 = now.limits[kind]
        if low is not None and (low2 is None or low2 < low - 1e-9):
            return True
        if high is not None and (high2 is None or high2 > high + 1e-9):
            return True
        if words != words2 and not (kind == "disallow" and words2 >= words):
            return True
    fresh = {k: v for k, v in now.limits.items() if k not in was.limits}
    return any(_relaxes(_Custom(now.name, "", "", now.severity, fresh), s, others))


def _custom(old: Settings, new: Settings) -> list[Loose]:
    a, b = ([_read(n, body) for n, body in s.custom] for s in (old, new))
    same = Counter(r.body for r in a) & Counter(r.body for r in b)
    left, kept = [], []
    for rules in (a, b):
        count, rest, common = Counter(same), [], []
        for r in rules:
            if count[r.body]:
                count[r.body] -= 1
                common.append(r.body)
            else:
                rest.append(r)
        left.append(rest)
        kept.append(common)
    out = []

    def add(rule: _Custom, what: str) -> None:
        out.append(Loose(f"Custom rule {rule.name} {what}", ".kicad_dru"))

    gone, come = left
    for was in gone:
        others = [r for r in a if r is not was]
        now = next((r for r in come if r.where == was.where and r.name == was.name), None)
        now = now or next((r for r in come if r.where == was.where), None)
        if now:
            come.remove(now)
            if _weaker(was, now, old, others):
                add(was, f"asks for less: {_short(now)}")
        elif not (was.limits and all(_relaxes(was, old, others))):
            add(was, "removed")
    for now in come:
        if any(_relaxes(now, old, a)):
            add(now, f"asks for less than the rules before it: {_short(now)}")
    if kept[0] != kept[1]:
        out.append(
            Loose("Order of the custom rules changed; the last one that fits wins", ".kicad_dru")
        )
    return out


def _short(rule: _Custom) -> str:
    text = " ".join(re.sub(r"[\[\],']+", " ", rule.body).split())
    digest = hashlib.sha256(rule.body.encode()).hexdigest()[:8]
    return f"{text[:160]} ({digest})"
