from __future__ import annotations

import re

_MPN = [
    "mpn",
    "manufacturerpartnumber",
    "manufacturerpartno",
    "manufacturerpart",
    "manufacturerpn",
    "mfrpartnumber",
    "mfrpartno",
    "mfrpart",
    "mfrpn",
    "mfgpartnumber",
    "mfgpartno",
    "mfgpart",
    "mfgpn",
    "mfpn",
    "mfpartnumber",
    "mfrno",
    "manfpartnumber",
    "manfpn",
    "manf#",
    "mfr#",
    "mfg#",
    "partnumber",
    "partno",
    "pn",
]
_DATASHEET = ["datasheet", "datasheeturl", "datasheetlink", "datasheets"]
_DNP = {"dnp", "dnf", "dni", "donotpopulate", "donotplace", "donotfit"}
_STANDARD = {"reference", "value", "footprint", "datasheet"}
_EMPTY = {"", "~", "-", "n/a", "na", "none", "tbd", "?"}
_FALSE = {"", "~", "0", "no", "false", "n", "-"}
_DNP_VALUE = re.compile(r"(?:^|[\s,;/_(\[-])(?:DNP|DNF|DNI)(?:$|[\s,;/_)\]-])", re.IGNORECASE)


def _key(name: str) -> str:
    key = re.sub(r"[^a-z0-9#]", "", name.lower())
    return key if key in _MPN else key.replace("#", "")


def _pick(fields: dict[str, str], names: list[str]) -> str | None:
    by_key: dict[str, str] = {}
    for name, value in fields.items():
        value = value.strip()
        if value.lower() not in _EMPTY:
            by_key.setdefault(_key(name), value)
    return next((by_key[n] for n in names if n in by_key), None)


def find_mpn(fields: dict[str, str]) -> str | None:
    return _pick(fields, _MPN)


def find_datasheet(fields: dict[str, str]) -> str | None:
    return _pick(fields, _DATASHEET)


def is_dnp(value: str, fields: dict[str, str]) -> bool:
    if _DNP_VALUE.search(value):
        return True
    return any(_key(k) in _DNP and v.strip().lower() not in _FALSE for k, v in fields.items())


def custom_fields(fields: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in fields.items() if k.lower() not in _STANDARD and v}
