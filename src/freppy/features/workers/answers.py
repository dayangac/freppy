from __future__ import annotations

import json
import re
from typing import Any

from ...review.schema import errors

MAX_ANSWER = 2_000_000
MAX_STARTS = 200
_THOUGHT = re.compile(r"\A\s*<(think|thinking|reasoning)>.*?</\1>", re.DOTALL)
_KEPT = ("title", "description", "enum", "const", "type")


class NotStrict(ValueError):
    """The schema has a form that strict JSON modes do not know."""


def extract(text: str, schema: dict[str, Any]) -> dict[str, Any] | None:
    """The JSON object in a reply that may also hold thoughts, prose or code fences.

    An object that fits the schema wins; otherwise the longest one, so its faults can be named.
    """
    text = _THOUGHT.sub("", text[:MAX_ANSWER]).strip()
    decoder, best, longest = json.JSONDecoder(), None, 0
    at = text.find("{")
    for _ in range(MAX_STARTS):
        if at < 0:
            break
        try:
            value, end = decoder.raw_decode(text, at)
        except (ValueError, RecursionError):
            at = text.find("{", at + 1)
            continue
        if not errors(value, schema):
            return value
        if end - at > longest:
            best, longest = value, end - at
        at = text.find("{", end)
    return best


def strict(schema: dict[str, Any]) -> dict[str, Any]:
    """The schema as strict JSON modes want it: every field is required, optional ones may be null.

    Limits on length and range are left out here; the answer is checked against the original.
    """
    made = _strict(schema)
    if defs := schema.get("$defs"):
        made["$defs"] = {name: _strict(d) for name, d in defs.items()}
    return made


def _strict(node: dict[str, Any]) -> dict[str, Any]:
    if "$ref" in node:
        return {"$ref": node["$ref"]}
    if options := node.get("anyOf") or node.get("oneOf"):
        return {"anyOf": [_strict(o) for o in options]}
    made = {k: node[k] for k in _KEPT if k in node}
    if not made.keys() & {"type", "enum", "const"}:
        raise NotStrict("a field may hold anything")
    if node.get("type") == "array":
        if "items" not in node:
            raise NotStrict("a list may hold anything")
        made["items"] = _strict(node["items"])
    if node.get("type") == "object":
        if node.get("additionalProperties") or "properties" not in node:
            raise NotStrict("a field is a free map")
        needed = node.get("required", [])
        made["properties"] = {
            name: _strict(p) if name in needed else _or_null(_strict(p))
            for name, p in node["properties"].items()
        }
        made["required"] = list(node["properties"])
        made["additionalProperties"] = False
    return made


def _or_null(node: dict[str, Any]) -> dict[str, Any]:
    if {"type": "null"} in node.get("anyOf", []):
        return node
    options = node["anyOf"] if set(node) == {"anyOf"} else [node]
    return {"anyOf": [*options, {"type": "null"}]}


def without_nulls(value: Any, schema: dict[str, Any], root: dict[str, Any] | None = None) -> Any:
    """Undo `strict`: drop the nulls that stand for a field that was left out."""
    root = root or schema
    if "$ref" in schema:
        target: Any = root
        for key in schema["$ref"].removeprefix("#/").split("/"):
            target = target[key]
        return without_nulls(value, target, root)
    if options := schema.get("anyOf") or schema.get("oneOf"):
        for option in options:
            tried = without_nulls(value, option, root)
            if not errors(tried, option | {"$defs": root.get("$defs", {})}):
                return tried
        return value
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [without_nulls(v, schema["items"], root) for v in value]
    if not isinstance(value, dict):
        return value
    props, needed = schema.get("properties", {}), schema.get("required", [])
    kept = {}
    for name, item in value.items():
        if name not in props:
            kept[name] = item
            continue
        optional = item is None and name not in needed
        if optional and errors(None, props[name] | {"$defs": root.get("$defs", {})}):
            continue
        kept[name] = without_nulls(item, props[name], root)
    return kept
