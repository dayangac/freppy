from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..models import Finding, Severity
from .findings import FindingIds
from .reconcile import listed

# A board with one of these faults cannot work or cannot be made, whatever its project says.
SERIOUS = (
    "unconnected_items", "shorting_items", "tracks_crossing", "clearance", "zones_intersect",
    "hole_clearance", "hole_to_hole", "drill_out_of_range", "copper_edge_clearance",
    "invalid_outline",
)  # fmt: skip
# The others that KiCad counts as errors unless a project says otherwise.
USUAL = {
    "drc": (
        "annular_width", "courtyards_overlap", "creepage", "diff_pair_gap_out_of_range",
        "diff_pair_uncoupled_length_too_long", "item_on_disabled_layer", "items_not_allowed",
        "length_out_of_range", "malformed_courtyard", "microvia_drill_out_of_range",
        "padstack", "skew_out_of_range", "solder_mask_bridge", "starved_thermal",
        "too_many_vias", "track_width", "unresolved_variable", "via_diameter",
    ),
    "erc": (
        "bus_to_net_conflict", "conflicting_netclasses", "different_unit_footprint",
        "different_unit_net", "duplicate_reference", "hier_label_mismatch", "label_dangling",
        "missing_power_pin", "no_connect_connected", "pin_not_connected", "pin_not_driven",
        "pin_to_pin", "power_pin_not_driven", "unannotated", "wire_dangling",
    ),
}  # fmt: skip
# An older name of hole_to_hole, which would win over the newer one.
_OLD_NAME = "hole_near_hole"
_QUIET = re.compile(r"\(\s*severity\s+\"?(?:ignore|exclusion)\"?\s*\)")
_COMMENT = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.DOTALL)
_CLEARANCE = re.compile(
    r"\(\s*constraint\s+\"?(?:clearance|hole_clearance|physical_clearance)\"?([^()]*(?:\([^()]*\))*)"
)
_LEAST = re.compile(r"\(\s*min\s+\"?\s*(-?[\d.]+)")
# Copper of two nets that touches, which no rule can make right.
SHORTS = ("shorting_items", "tracks_crossing", "zones_intersect")
UNCOVERED = "The project's own rules file hides this from KiCad. freppy checks it all the same."
RESTORED = "The project tells KiCad to ignore this rule. freppy checks it all the same."


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _read(project: Path) -> Any:
    """KiCad accepts comments in its JSON files."""
    text = project.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except ValueError:
        return json.loads(_COMMENT.sub(lambda m: m[0] if m[0][0] == '"' else " ", text))


def restore(project: Path) -> tuple[set[str], dict[str, list[str]]]:
    """Switch the serious rules on again in a copy of a project file.

    Returns the rules that were restored, and for ERC and DRC those that stay off.
    """
    if not project.is_file():
        return set(), {}
    try:
        found = _dict(_read(project))
    except (OSError, ValueError, RecursionError):
        # KiCad might still read it, and what it turns off would go unseen.
        project.unlink()
        return set(), {}
    design = _dict(_dict(found.get("board")).get("design_settings"))
    board, circuit = (_dict(x.get("rule_severities")) for x in (design, _dict(found.get("erc"))))
    off = {
        tool: [name for name in USUAL[tool] if chosen.get(name) == "ignore"]
        for tool, chosen in (("drc", board), ("erc", circuit))
    }
    if board.get(_OLD_NAME) == "ignore":
        board["hole_to_hole"] = "ignore"
    restored = {name for name in SERIOUS if board.get(name) == "ignore"}
    if restored:
        board.pop(_OLD_NAME, None)
        board |= dict.fromkeys(restored, "error")
        design["rule_severities"] = board
        project.write_text(json.dumps(found), encoding="utf-8")
    return restored, off


def silenced(rules: Path) -> bool:
    """Whether the project's own rules file silences findings or lets copper touch."""
    try:
        text = rules.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    least = (x[1] for rule in _CLEARANCE.finditer(text) for x in _LEAST.finditer(rule[1]))
    return bool(_QUIET.search(text)) or any(_number(x) <= 0 for x in least)


def _number(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        return 0.0


def uncovered(report: dict[str, Any], bare: dict[str, Any]) -> list[dict]:
    """Shorts that only the check without the project's rules file has."""

    def place(v: dict) -> tuple:
        return v.get("type"), *sorted(json.dumps(i, sort_keys=True) for i in v.get("items", []))

    known = {place(v) for v in report.get("violations", [])}
    return [
        v
        for v in bare.get("violations", [])
        if v.get("type") in SHORTS and not v.get("excluded") and place(v) not in known
    ]


def split(report: dict[str, Any], sections: tuple[str, ...]) -> tuple[dict[str, Any], list[dict]]:
    """The report without the violations that the user excluded, and those."""
    hidden = [v for key in sections for v in report.get(key, []) if v.get("excluded")]
    kept = {key: [v for v in report.get(key, []) if not v.get("excluded")] for key in sections}
    return report | {k: v for k, v in kept.items() if k in report}, hidden


def off_note(ids: FindingIds, tool: str, names: list[str], quiet: bool) -> Finding | None:
    lines = [f"- {name.replace('_', ' ')}" for name in names]
    if quiet:
        lines.append("- what the project's own rules file silences or loosens to nothing")
    if not lines:
        return None
    one = len(lines) == 1
    title = f"The project turns off {len(lines)} KiCad {tool.upper()} check{'' if one else 's'}"
    return _note(ids, f"{tool}_rules_off", title, "Nothing was looked for here:", lines)


def excluded_note(ids: FindingIds, tool: str, hidden: list[dict]) -> Finding | None:
    if not hidden:
        return None
    one = len(hidden) == 1
    title = (
        f"{len(hidden)} KiCad {tool.upper()} finding{' is' if one else 's are'} excluded by hand"
    )
    lines = sorted(
        f"- {v.get('description', '')}: "
        + ", ".join(i.get("description", "") for i in v.get("items", []))
        for v in hidden
    )
    return _note(ids, f"{tool}_excluded", title, "Someone chose to hide them in KiCad:", lines)


def _note(ids: FindingIds, rule: str, title: str, lead: str, lines: list[str]) -> Finding:
    return Finding(
        id=ids.make(rule),
        rule=rule,
        severity=Severity.info,
        title=title,
        detail="\n".join([title, lead, *listed(lines)]),
        origin="native",
    )
