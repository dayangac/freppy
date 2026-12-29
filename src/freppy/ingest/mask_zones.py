from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from .sexpr import Sexpr, atom, child, children, parse

_FILL = re.compile(r'\(filled_polygon\s+\(layer\s+"?([FB]\.Mask)"?\)')
_POINTS = re.compile(r"\(pts\b.*\)", re.DOTALL)


def _corner(zone: Sexpr) -> dict[str, float]:
    ring = child(zone, "polygon")
    first = next(children(child(ring, "pts") or [], "xy"), None) if ring else None
    return {"x": float(first[1]), "y": float(first[2])} if first else {}


def show_mask_zones(board: Path) -> dict[str, dict[str, Any]]:
    """Draw each filled mask zone again as a polygon, because KiCad's DRC skips such zones.

    `board` is KiCad's temporary copy. The result tells for the id of each polygon how a report
    must name it. A board without filled mask zones is not written.
    """
    text = board.read_bytes().decode("utf-8", errors="surrogateescape")
    if not _FILL.search(text):
        return {}
    root, drawn, owners = parse(text), [], {}
    # KiCad plots no opening for a zone inside a footprint, so those stay out.
    for zone in children(root, "zone"):
        name = atom(zone, "name")
        for _, fill in children(zone, "filled_polygon"):
            layer, points = _FILL.match(fill), _POINTS.search(fill[:-1])
            if not layer or not points:
                continue
            own = str(uuid.uuid5(uuid.NAMESPACE_OID, f"{len(drawn)} {fill}"))
            drawn.append(
                f"(gr_poly {points[0]} (stroke (width 0) (type solid)) (fill yes)"
                f' (layer "{layer[1]}") (uuid "{own}"))\n'
            )
            title = f'Zone "{name}"' if name else "Zone"
            owners[own] = {"description": f"{title} on {layer[1]}", "pos": _corner(zone)}
            if known := atom(zone, "uuid") or atom(zone, "tstamp"):
                owners[own]["uuid"] = known
    if not drawn:
        return {}
    end = text.rindex(")")
    text = f"{text[:end]}{''.join(drawn)}{text[end:]}"
    board.write_bytes(text.encode("utf-8", errors="surrogateescape"))
    return owners


def name_mask_zones(report: dict[str, Any], owners: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The report with the user's zones in place of the polygons drawn for them."""
    if not owners:
        return report

    def named(found: dict[str, Any]) -> dict[str, Any]:
        items = [i | owners.get(i.get("uuid", ""), {}) for i in found.get("items", [])]
        return found | {"items": items}

    return report | {"violations": [named(v) for v in report.get("violations", [])]}
