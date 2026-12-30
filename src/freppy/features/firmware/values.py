from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from .tokens import Token, Unit

MOST_VALUES = 64


@dataclass(frozen=True)
class Val:
    """A value that the code surely has here."""

    raw: str
    numbering: str
    value: int | None = None
    name: str = ""
    file: str = ""
    line: int = 0


@dataclass(frozen=True)
class Ref:
    """A parameter or a member: what it holds is told where it is set."""

    kind: str
    owner: tuple[str, str]
    key: object
    path: tuple[str, ...] = ()


@dataclass(frozen=True)
class Fail:
    why: str
    text: str = ""


@dataclass(frozen=True)
class Nothing:
    """A value that means that no pin is used, such as -1."""


@dataclass(eq=False)
class Obj:
    """A structure or an array, by the tokens between its brackets."""

    tokens: tuple[Token, ...] | None
    kind: str
    scope: Scope
    name: str = ""
    array: bool = False
    var: Var | None = None


@dataclass(eq=False)
class Var:
    name: str
    kind: str
    init: list[Token] | None
    file: str
    line: int
    array: bool = False
    only: str = ""
    # `for (int i = a; i < b; i++)`: comparison, bound and step.
    loop: tuple[str, list[Token], int] | None = None
    each: list[Token] | None = None
    sets: list[tuple[list[Token], Scope]] = field(default_factory=list)
    wild: bool = False
    fields: dict[str, list[tuple[int, list[Token], Scope]]] = field(default_factory=dict)


@dataclass(eq=False)
class Scope:
    kind: str
    unit: Unit
    parent: Scope | None = None
    name: str = ""
    owner: tuple[str, str] = ("", "")
    params: list[str] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    defaults: list[list[Token] | None] = field(default_factory=list)
    vars: dict[str, Var] = field(default_factory=dict)
    enums: dict[str, tuple[list[Token], int, str, int]] = field(default_factory=dict)

    def function(self) -> Scope | None:
        here: Scope | None = self
        while here and here.kind != "func":
            here = here.parent
        return here


NOTHING = re.compile(
    r"^(?:\w*NO_CHANGE|GPIO_NUM_NC|\w*NOT_CONNECTED|NOT_A_PIN|NC|NULL|nullptr|PIN_UNUSED|\w*UNUSED_PIN|PIN_NONE)$"
)
_CORE = re.compile(
    r"^(?:A\d{1,2}|D\d{1,2}|T\d{1,2}|(?:SDA|SCL|MOSI|MISO|SCK|SS|TX|RX)\d?|LED_BUILTIN(?:_\w+)?|BUILTIN_LED|RGB_BUILTIN|LED[RGB]|DAC\d|"
    r"PIN_(?:WIRE|SPI|SERIAL|LED|A|NEOPIXEL)\w*|PICO_DEFAULT_\w*PIN|NEOPIXEL_POWER)$"
)
_PORT = re.compile(r"^(?:P[A-K]_?\d{1,2}|PIN_P[A-K]\d{1,2}|P\d_\d{1,2})$")


def builtin(name: str) -> Val | Nothing | None:
    """What a core or a framework calls so."""
    if NOTHING.match(name):
        return Nothing()
    if m := re.fullmatch(r"GPIO_NUM_(\d{1,2})", name):
        return Val(name, "gpio", int(m[1]))
    if m := re.fullmatch(r"GPIO_PIN_(\d{1,2})", name):
        return Val(name, "chip", 1 << int(m[1]))
    if _PORT.match(name):
        # PIN_PA5 is a number of the core, but always the one of PA5.
        sure = name.startswith("PIN_") or "_" in name
        text = name.removeprefix("PIN_").replace("_", "" if name[1].isalpha() or name[0:4] == "PIN_" else ".")
        return Val(text, "chip" if sure else "port", int(re.findall(r"\d+", name)[-1]))
    if _CORE.match(name):
        return Val(name, "name")
    if name in {"true", "HIGH"}:
        return Val("1", "number", 1)
    if name in {"false", "LOW"}:
        return Val("0", "number", 0)
    return None


def split(tokens: list[Token], at: str = ",") -> list[list[Token]]:
    """Parts between commas that stand in no bracket."""
    out, depth = [[]], 0
    for t in tokens:
        if t.text in {"(", "[", "{"}:
            depth += 1
        elif t.text in {")", "]", "}"}:
            depth -= 1
        if t.text == at and not depth:
            out.append([])
        else:
            out[-1].append(t)
    return [] if out == [[]] else out


def text_of(tokens: list[Token]) -> str:
    out = ""
    for t in tokens:
        gap = out and re.search(r"[\w,]$", out) and re.match(r"\w", t.text)
        out += (" " if gap else "") + t.text
    return out[:80]


__all__ = ["NOTHING", "Fail", "Nothing", "Obj", "Ref", "Scope", "Val", "Var", "builtin", "replace", "split", "text_of"]
