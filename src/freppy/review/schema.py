from __future__ import annotations

from typing import Any

_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "null": (type(None),),
}


def _is_type(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return name == "boolean"
    if name == "integer" and isinstance(value, float):
        return value.is_integer()
    return isinstance(value, _TYPES[name])


def errors(value: Any, schema: dict[str, Any]) -> list[str]:
    """Problems with `value`, for the JSON Schema subset that pydantic emits."""
    return list(_walk(value, schema, schema, "$"))


def _walk(value: Any, schema: dict[str, Any], root: dict[str, Any], at: str):
    if "$ref" in schema:
        target: Any = root
        for key in schema["$ref"].removeprefix("#/").split("/"):
            target = target[key]
        yield from _walk(value, target, root, at)
        return
    options = schema.get("anyOf") or schema.get("oneOf")
    if options:
        if all(any(True for _ in _walk(value, o, root, at)) for o in options):
            yield f"{at}: matches no allowed form"
        return
    if "const" in schema and value != schema["const"]:
        yield f"{at}: must be {schema['const']!r}"
    if "enum" in schema and value not in schema["enum"]:
        yield f"{at}: must be one of {schema['enum']}"
    kinds = schema.get("type")
    if kinds:
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if not any(_is_type(value, k) for k in kinds):
            yield f"{at}: must be {' or '.join(kinds)}"
            return
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                yield f"{at}: missing {key!r}"
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in props:
                yield from _walk(item, props[key], root, f"{at}.{key}")
            elif extra is False:
                yield f"{at}: unexpected {key!r}"
            elif isinstance(extra, dict):
                yield from _walk(item, extra, root, f"{at}.{key}")
    elif isinstance(value, list):
        if len(value) > schema.get("maxItems", len(value)):
            yield f"{at}: more than {schema['maxItems']} items"
        if len(value) < schema.get("minItems", 0):
            yield f"{at}: fewer than {schema['minItems']} items"
        for i, item in enumerate(value):
            yield from _walk(item, schema.get("items", {}), root, f"{at}[{i}]")
    elif isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            yield f"{at}: too short"
        if len(value) > schema.get("maxLength", len(value)):
            yield f"{at}: too long"
    elif isinstance(value, int | float) and not (
        schema.get("minimum", value) <= value <= schema.get("maximum", value)
    ):
        yield f"{at}: out of range"
