from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ...ingest.sexpr import Sexpr, atom, atoms, child, children, numbers, parse

MAX_RULE_FILE = 4_000_000
# What KiCad 9.0.7 fills in when it saves a project that does not state these.
RULES = {
    "max_error": 0.005, "min_clearance": 0.0, "min_connection": 0.0,
    "min_copper_edge_clearance": 0.5, "min_groove_width": 0.0, "min_hole_clearance": 0.25,
    "min_hole_to_hole": 0.25, "min_microvia_diameter": 0.2, "min_microvia_drill": 0.1,
    "min_resolved_spokes": 2, "min_silk_clearance": 0.0, "min_text_height": 0.8,
    "min_text_thickness": 0.08, "min_through_hole_diameter": 0.3, "min_track_width": 0.0,
    "min_via_annular_width": 0.1, "min_via_diameter": 0.5,
    "solder_mask_to_copper_clearance": 0.0, "use_height_for_length_calcs": True,
}  # fmt: skip
CLASS = {
    "clearance": 0.2, "track_width": 0.2, "via_diameter": 0.6, "via_drill": 0.3,
    "microvia_diameter": 0.3, "microvia_drill": 0.1, "diff_pair_gap": 0.25,
    "diff_pair_via_gap": 0.25, "diff_pair_width": 0.2,
}  # fmt: skip
_WARNINGS = {
    "connection_width", "copper_sliver", "duplicate_footprints", "extra_footprint",
    "footprint_symbol_mismatch", "hole_to_hole", "holes_co_located", "isolated_copper",
    "lib_footprint_issues", "lib_footprint_mismatch", "mirrored_text_on_front_layer",
    "missing_footprint", "net_conflict", "nonmirrored_text_on_back_layer", "padstack",
    "silk_edge_clearance", "silk_over_copper", "silk_overlap", "text_height", "text_thickness",
    "track_dangling", "via_dangling",
}  # fmt: skip
_IGNORED = {
    "footprint_filters_mismatch", "footprint_type_mismatch", "missing_courtyard",
    "npth_inside_courtyard", "pth_inside_courtyard",
}  # fmt: skip
_CIRCUIT_WARNINGS = {
    "endpoint_off_grid", "footprint_link_issues", "global_label_dangling", "label_multiple_wires",
    "lib_symbol_issues", "lib_symbol_mismatch", "missing_bidi_pin", "missing_input_pin",
    "missing_unit", "multiple_net_names", "net_not_bus_member", "no_connect_connected",
    "no_connect_dangling", "pin_to_pin", "same_local_global_label", "similar_label_and_power",
    "similar_labels", "similar_power", "unconnected_wire_endpoint",
}  # fmt: skip
_CIRCUIT_IGNORED = {"footprint_filter", "four_way_junction", "single_global_label"}
_PIN_TYPES = (
    "input", "output", "bidirectional", "tri-state", "passive", "free", "unspecified",
    "power input", "power output", "open collector", "open emitter", "unconnected",
)  # fmt: skip
_PIN_ROWS = (
    "000000100002",
    "020100102222",
    "000000101012",
    "010000112112",
    "000000100002",
    "000000000002",
    "111110111112",
    "000100100002",
    "021200102222",
    "020100102002",
    "021100102002",
    "222222222222",
)
_MASK = {
    "pad_to_mask_clearance": "0", "solder_mask_min_width": "0", "pad_to_paste_clearance": "0",
    "pad_to_paste_clearance_ratio": "0", "allow_soldermask_bridges_in_footprints": "no",
}  # fmt: skip
_ZONE = {
    "name": "", "priority": "0", "min_thickness": "0.25", "clearance": "0",
    "thermal_gap": "0.5", "thermal_bridge_width": "0.5", "island_removal_mode": "0",
}  # fmt: skip


@dataclass(frozen=True)
class ZoneSettings:
    ref: str
    values: dict[str, str]


@dataclass
class Settings:
    """What a KiCad project says besides its parts and copper. Empty for other formats."""

    known: bool = False
    rules: dict[str, str] = field(default_factory=dict)
    ids: dict[str, str] = field(default_factory=dict)
    # Value and footprint as the board file has them; the schematic may say otherwise.
    placed: dict[str, tuple[str, str]] = field(default_factory=dict)
    zones: list[ZoneSettings] = field(default_factory=list)
    custom: list[tuple[str, list]] = field(default_factory=list)


def _show(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int | float):
        return f"{round(value, 6):g}"
    if isinstance(value, list | dict):
        return json.dumps(value, sort_keys=True)[:200]
    return str(value)[:200]


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _pins(given: Any) -> dict[str, str]:
    """What KiCad says of each pair of pin types that meet on a net."""
    rows = [_list(r) for r in _list(given)]
    out = {}
    for i, a in enumerate(_PIN_TYPES):
        for j, b in enumerate(_PIN_TYPES[i:], i):
            usual = int(_PIN_ROWS[i][j])
            found = [
                rows[x][y] if x < len(rows) and y < len(rows[x]) else usual
                for x, y in ((i, j), (j, i))
            ]
            values = [v if v in (0, 1, 2) else 0 for v in found]
            out[f"pins {a} with {b}"] = ("ok", "warning", "error")[min(values)]
    return out


PIN_MAP = _pins(None)


def _project(path: Path) -> dict[str, str]:
    if path.stat().st_size > MAX_RULE_FILE:
        raise ValueError(f"{path.name} is too large")
    found = _dict(json.loads(path.read_bytes()))
    design = _dict(_dict(found.get("board")).get("design_settings"))
    out = {f"rule {k}": _show(v) for k, v in {**RULES, **_dict(design.get("rules"))}.items()}
    checks = dict(_dict(design.get("rule_severities")))
    # KiCad renamed this check and writes the new name when it saves.
    if (older := checks.pop("hole_near_hole", None)) is not None:
        checks.setdefault("hole_to_hole", older)
    out |= {f"severity {k}": _show(v) for k, v in checks.items()}
    circuit = _dict(found.get("erc"))
    out |= _pins(circuit.get("pin_map"))
    erc = _dict(circuit.get("rule_severities"))
    out |= {f"circuit severity {k}": _show(v) for k, v in erc.items()}
    nets = _dict(found.get("net_settings"))
    classes = {c.get("name"): c for c in _list(nets.get("classes")) if isinstance(c, dict)}
    classes.setdefault("Default", {})
    for name, given in classes.items():
        out[f"net class {name}"] = "yes"
        # Only the default class has a value for everything; the others inherit.
        values = CLASS if name == "Default" else {}
        for key in CLASS:
            value = given.get(key, values.get(key))
            if value is not None:
                out[f"net class {name}, {key}"] = _show(value)
    for net, given in _dict(nets.get("netclass_assignments")).items():
        out[f"class of net {net}"] = ", ".join(
            map(str, given if isinstance(given, list) else [given])
        )
    for entry in _list(nets.get("netclass_patterns")):
        entry = _dict(entry)
        key = f"class of nets like {entry.get('pattern')}"
        name = _show(entry.get("netclass"))
        out[key] = f"{out[key]}, {name}" if key in out else name
    hidden = (("DRC", design.get("drc_exclusions")), ("ERC", circuit.get("erc_exclusions")))
    for kind, entries in hidden:
        for entry in _list(entries):
            # Newer files keep the comment beside the entry.
            message = entry[0] if isinstance(entry, list) and entry else entry
            out[f"hidden {kind} message {str(message)[:2000]}"] = "hidden"
    return out


def default_severity(name: str) -> str:
    return "warning" if name in _WARNINGS else "ignore" if name in _IGNORED else "error"


def circuit_severity(name: str) -> str:
    if name in _CIRCUIT_WARNINGS:
        return "warning"
    return "ignore" if name in _CIRCUIT_IGNORED else "error"


def _custom_rules(path: Path, out: Settings) -> None:
    if path.stat().st_size > MAX_RULE_FILE:
        raise ValueError(f"{path.name} is too large")
    text = path.read_text(encoding="utf-8", errors="replace")
    tree = parse(f"(rules {text}\n)")
    seen: set[str] = set()
    for item in children(tree, "rule"):
        name = next((v for v in item[1:] if isinstance(v, str)), "?")
        name = _unique(name, seen)
        out.custom.append((name, item[2:]))
        out.rules[f"custom rule {name}"] = _flat(item[2:])


def _flat(node: Any) -> str:
    if isinstance(node, str):
        return node
    return "(" + " ".join(_flat(n) for n in node) + ")"


def _board(root: Sexpr, out: Settings) -> None:
    setup = child(root, "setup") or []
    for key, default in _MASK.items():
        values = atoms(child(setup, key))
        out.rules[f"board {key}"] = _number(values[0] if values else default)
    if stack := child(setup, "stackup"):
        for layer in children(stack, "layer"):
            name = next((v for v in layer[1:] if isinstance(v, str)), "?")
            for key in ("thickness", "material", "epsilon_r", "color"):
                if values := atoms(child(layer, key)):
                    out.rules[f"stackup {name}, {key}"] = _number(values[0])
        if values := atoms(child(stack, "copper_finish")):
            out.rules["stackup copper_finish"] = values[0]
    refs: set[str] = set()
    for item in children(root, "footprint", "module"):
        ref = _unique(_field(item, "Reference"), refs)
        library = item[1] if len(item) > 1 and isinstance(item[1], str) else ""
        out.placed[ref] = _field(item, "Value"), library
        if known := atoms(child(item, "uuid")) or atoms(child(item, "tstamp")):
            out.ids[ref] = known[0].lower()
        out.zones += [_zone(z, ref) for z in _areas(item)]
    out.zones += [_zone(z, "") for z in _areas(root)]


def _areas(owner: Sexpr) -> Iterator[Sexpr]:
    """The copper zones and keep-outs that the board reader takes, in its order."""
    for node in children(owner, "zone"):
        layers = atoms(child(node, "layers")) or atoms(child(node, "layer"))
        rings = [child(p, "pts") for p in children(node, "polygon")]
        area = child(node, "keepout")
        if not any(n.endswith(".Cu") for n in layers) or not rings or not rings[0]:
            continue
        if len(rings[0]) < 2 or (area and atom(area, "tracks") != "not_allowed"):
            continue
        yield node


def _zone(node: Sexpr, ref: str) -> ZoneSettings:
    fill = child(node, "fill") or []
    connect = child(node, "connect_pads") or []
    values = dict(_ZONE)
    for key in ("name", "priority", "min_thickness"):
        if found := atoms(child(node, key)):
            values[key] = found[0]
    for key in ("thermal_gap", "thermal_bridge_width", "island_removal_mode"):
        if found := atoms(child(fill, key)):
            values[key] = found[0]
    if found := atoms(child(connect, "clearance")):
        values["clearance"] = found[0]
    if child(node, "keepout"):
        values = {"name": values["name"]}
    return ZoneSettings(ref, {k: v if k == "name" else _number(v) for k, v in values.items()})


def _number(text: str) -> str:
    found = numbers(["", text])
    return f"{found[0]:g}" if found else text


def _field(node: Sexpr, name: str) -> str:
    fields = [atoms(p) for p in children(node, "property")]
    found = [v[1] for v in fields if len(v) > 1 and v[0] == name]
    texts = [atoms(t) for t in children(node, "fp_text")]
    found += [v[1] for v in texts if len(v) > 1 and v[0] == name.lower()]
    return found[0] if found else ""


def _unique(ref: str, seen: set[str]) -> str:
    """The same names that the board reader gives to repeated and missing references."""
    base = name = ref or "unnamed"
    n = 1
    while name in seen:
        n += 1
        name = f"{base}_{n}"
    seen.add(name)
    return name


def read_settings(source: Path | None) -> tuple[Settings, list[str]]:
    """The settings beside a KiCad file, and what could not be read of them."""
    out, notes = Settings(), []
    if source is None or source.suffix not in (".kicad_pro", ".kicad_pcb", ".kicad_sch"):
        return out, notes
    out.known = True
    readers = (
        (".kicad_pcb", lambda p: _board(parse(p.read_text("utf-8", errors="replace")), out)),
        (".kicad_pro", lambda p: out.rules.update(_project(p))),
        (".kicad_dru", lambda p: _custom_rules(p, out)),
    )
    for suffix, read in readers:
        path = source.with_suffix(suffix)
        if path.is_file():
            try:
                read(path)
            except (OSError, ValueError, TypeError, RecursionError) as exc:
                notes.append(f"{path.name} could not be read for its rules: {exc}")
    return out, notes
