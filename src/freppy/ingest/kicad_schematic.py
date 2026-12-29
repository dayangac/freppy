from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from freppy.models import Part, Pin

from .errors import IngestError
from .fields import custom_fields, find_datasheet, find_mpn, is_dnp
from .nets import clean_net, pin_order, split_etype, take_numbers_off, unescape_net
from .symbols import Alternates

_TOOL = re.compile(r"(\d+)\.")


def _fields(comp: ET.Element) -> dict[str, str]:
    fields = {f.get("name", ""): (f.text or "").strip() for f in comp.iterfind("fields/field")}
    for name in ("value", "footprint", "datasheet"):
        text = (comp.findtext(name) or "").strip()
        if text:
            fields[name.capitalize()] = text
    return {k: v for k, v in fields.items() if k}


def _root(xml: str | bytes) -> ET.Element:
    try:
        return ET.fromstring(xml)
    except ET.ParseError as exc:
        raise IngestError(f"kicad-cli wrote an unreadable netlist: {exc}") from exc


def pin_net_names(xml: str | bytes) -> dict[tuple[str, str], str]:
    """KiCad's own net name for each pin, also for pins that are not connected."""
    return {
        (node.get("ref", ""), node.get("pin", "")): unescape_net(net.get("name")) or ""
        for net in _root(xml).iterfind("nets/net")
        for node in net.iterfind("node")
    }


def flagged(xml: str | bytes, name: str) -> frozenset[str]:
    """Parts with an option of KiCad set, such as `exclude_from_board`."""
    return frozenset(
        comp.get("ref", "")
        for comp in _root(xml).iterfind("components/comp")
        if any(p.get("name") == name for p in comp.iterfind("property"))
    )


def parse_netlist(xml: str | bytes, alternates: dict[str, Alternates] | None = None) -> list[Part]:
    """Parts of a KiCad netlist. `alternates` is keyed by the uuid of the placed symbol."""
    root = _root(xml)
    library = {
        (lib.get("lib"), lib.get("part")): lib.findall("pins/pin")
        for lib in root.iterfind("libparts/libpart")
    }
    connected: dict[str, dict[str, Pin]] = {}
    for net in root.iterfind("nets/net"):
        name = clean_net(net.get("name"))
        for node in net.iterfind("node"):
            number = node.get("pin", "")
            etype, no_connect = split_etype(node.get("pintype"))
            connected.setdefault(node.get("ref", ""), {})[number] = Pin(
                number=number,
                name=node.get("pinfunction") or "",
                etype=etype,
                net=name,
                no_connect=no_connect,
            )

    tool = _TOOL.search(root.findtext("design/tool") or "")
    if tool and int(tool[1]) >= 10:
        for pins in connected.values():
            take_numbers_off(pins.values())

    parts: dict[str, Part] = {}
    for comp in root.iterfind("components/comp"):
        ref = comp.get("ref", "")
        source = comp.find("libsource")
        lib, name = (source.get("lib"), source.get("part")) if source is not None else (None, None)
        pins = connected.get(ref, {})
        # Pins of units that were never placed are in no net but still exist on the part.
        for pin in library.get((lib, name), []):
            number = pin.get("num", "")
            etype, no_connect = split_etype(pin.get("type"))
            known = pins.setdefault(number, Pin(number=number, etype=etype, no_connect=no_connect))
            known.name = known.name or pin.get("name") or ""
        for uuid in (comp.findtext("tstamps") or "").split() if alternates else []:
            for number, names in alternates.get(uuid, {}).items():
                if number in pins:
                    # Units can use different local copies of the same symbol.
                    merged = dict.fromkeys(pins[number].alternates + names)
                    pins[number].alternates = list(merged)
        fields = _fields(comp)
        value = fields.get("Value", "")
        flags = {p.get("name") for p in comp.iterfind("property") if p.get("value") is None}
        parts.setdefault(
            ref,
            Part(
                ref=ref,
                value="" if value == "~" else value,
                mpn=find_mpn(fields),
                lib_id=":".join(x for x in (lib, name) if x) or None,
                footprint=fields.get("Footprint") or None,
                datasheet=find_datasheet(fields),
                dnp="dnp" in flags or is_dnp(value, fields),
                pins=sorted(pins.values(), key=lambda p: pin_order(p.number)),
                fields=custom_fields(fields),
            ),
        )
    return sorted(parts.values(), key=lambda p: pin_order(p.ref))
