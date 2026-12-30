from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, replace

from .calls import (
    ANY,
    BOTH,
    CALLS,
    FIELDS,
    HARMLESS,
    IN,
    OBJECTS,
    OUT,
    TALK,
    Spec,
    objects,
    pin_like,
    words,
)
from .evaluate import Evaluator
from .files import Tree
from .model import CodePin, NotRead, Spot
from .parse import SETS, Call, Parsed, Parser
from .preprocess import Flags, units_of
from .tokens import Token, Unit
from .values import Fail, Nothing, Obj, Ref, Scope, Val, builtin, split, text_of

_CONTROL = {"if", "while", "for", "switch", "catch", "return", "sizeof", "defined", "alignas", "decltype"}
_MODE_OUT = re.compile(r"OUTPUT|GPIO_OUT$|_OD$|GPIO_MODE_OUT")
_MODE_IN = re.compile(r"INPUT|GPIO_IN$|_IT_|ANALOG|GPIO_MODE_IN")
_FUNC = {
    "GPIO_FUNC_I2C": Spec(BOTH, "pico:I2C", sure=True, gpio=True), "GPIO_FUNC_SPI": Spec(ANY, "pico:SPI", sure=True, gpio=True),
    "GPIO_FUNC_UART": Spec(ANY, "pico:UART", sure=True, gpio=True), "GPIO_FUNC_PWM": Spec(OUT, sure=True, gpio=True),
}  # fmt: skip
_REGISTER = re.compile(r"(DDR|PORT|PIN)([A-L])")
_RAW_ACCESS = re.compile(r"^(?:GPIO[A-K]|REG_WRITE|REG_SET_BIT|GPIO_REG_WRITE|VPORT[A-G]|sio_hw|portOutputRegister|portModeRegister|NRF_P[01])$")
MOST_FEEDS = 60_000


@dataclass
class Found:
    """What one name is used for, gathered from all its uses."""

    val: Val
    ways: list[tuple[str, bool]]
    roles: list[str]
    about: list[str]
    uses: list[Spot]


class CReader:
    def __init__(self, tree: Tree, flags: Flags) -> None:
        self.tree = tree
        self.units = units_of(tree, flags)
        self.parsed: list[Parsed] = []
        for unit in self.units:
            self.parsed.append(Parser(unit, unit.tokens + _macro_functions(unit)).run())
        self.e = Evaluator(self.parsed)
        self.pins: dict[tuple, Found] = {}
        self.not_read: dict[tuple, NotRead] = {}
        self.maybe: list[tuple[tuple, Token, str, str]] = []
        self.sites: dict[tuple[str, str], list[Call]] = defaultdict(list)
        self.needs: dict[tuple, set] = defaultdict(set)
        self.members: dict[tuple[str, str], list[tuple[list[Token], Scope]]] = defaultdict(list)
        self.called: dict[str, Token] = {}
        self.notes: list[str] = []
        self.touched: set[tuple[str, int]] = set()
        self.seen: set[tuple[str, int]] = set()
        self.feeds = 0
        self.every: dict[tuple[str, str], Scope] = {}
        self.by_word: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for p in self.parsed:
            for key, f in p.functions.items():
                if f.kind == "func" and key not in self.every:
                    self.every[key] = f
                    self.by_word[key[1].rstrip("'")].append(key)

    def read(self) -> None:
        for p in self.parsed:
            for owner, name, tokens, scope in p.member_sets:
                self.members[owner, name].append((tokens, scope))
            self.writes(p)
        calls = [c for p in self.parsed for c in self.calls(p)]
        for c in calls:
            for key in self.targets(c):
                self.sites[key].append(c)
        for c in calls:
            self.handle(c)
        for p in self.parsed:
            self.fields(p)
            self.registers(p)
        self.defaults()
        self.by_name(calls)
        for key, token, why, text in self.maybe:
            if key not in self.pins:
                self.miss(text, why, token)

    # What changes a variable.

    def writes(self, p: Parsed) -> None:
        t = p.tokens
        for i, tok in enumerate(t):
            if tok.kind != "id" or id(tok) in p.heads or id(tok) in p.loops:
                continue
            after = t[i + 1].text if i + 1 < len(t) else ""
            before = t[i - 1].text if i else ""
            scope = p.at[i]
            if before in {".", "->"} and not (i > 1 and t[i - 2].text == "this"):
                if after == "=" and i > 1 and t[i - 2].kind == "id" and (held := self.e.lookup(t[i - 2].text, scope)):
                    held[1].fields.setdefault(tok.text, []).append((i, self.until(t, i + 2), scope))
                continue
            if after == "[" and (stop := p.match.get(i + 1)) and stop + 1 < len(t) and t[stop + 1].text in SETS:
                if held := self.e.lookup(tok.text, scope):
                    held[1].fields.setdefault("[]", []).append((i, [], scope))
                continue
            counted = after in {"++", "--"} or before in {"++", "--"}
            if before == "&" and i > 1 and t[i - 2].text in {"(", ","}:
                counted = counted or not self.is_config(tok, scope)
            if after not in SETS and not counted:
                continue
            held = self.e.lookup(tok.text, scope)
            if not held:
                continue
            home, var = held
            if after == "=" and not counted:
                tokens = self.until(t, i + 2)
                if home.kind == "class":
                    self.members[home.name, var.name].append((tokens, scope))
                    var.sets.append((tokens, scope))
                else:
                    var.sets.append((tokens, scope))
            else:
                var.wild = True

    def is_config(self, tok: Token, scope: Scope) -> bool:
        kind = self.e.kind_of(tok.text, scope)
        return bool(kind) and not re.fullmatch(r"u?int\w*|byte|char|long|short|uint|gpio_num_t|auto", kind)

    @staticmethod
    def until(t: list[Token], i: int) -> list[Token]:
        out, depth = [], 0
        while i < len(t):
            if t[i].text in {"(", "[", "{"}:
                depth += 1
            elif t[i].text in {")", "]", "}"}:
                if not depth:
                    break
                depth -= 1
            elif t[i].text in {";", ","} and not depth:
                break
            out.append(t[i])
            i += 1
        return out

    # Calls and what they call.

    def calls(self, p: Parsed) -> list[Call]:
        t, found = p.tokens, list(p.ctors)
        for i, tok in enumerate(t):
            if tok.kind != "id" or id(tok) in p.heads or tok.text in _CONTROL or i + 1 >= len(t):
                continue
            at = i + 1
            if t[at].text == "<" and tok.text == "addLeds":
                stop = next((k for k in range(at, min(len(t), at + 30)) if t[k].text == ">"), at)
                found.append(Call("addLeds", "", split(t[at + 1 : stop]), p.at[i], tok))
                continue
            if t[at].text not in {"(", "{"} or at not in p.match:
                continue
            scope, owner, on = p.at[i], "", ""
            if t[at].text == "{" and (tok.text not in self.e.classes or (i and t[i - 1].text in {"class", "struct", "public", "private", ",", ">"})):
                continue
            if i > 1 and t[i - 1].text in {".", "->"}:
                on = t[i - 2].text if t[i - 2].kind == "id" else "?"
                owner = self.e.kind_of(on, scope) or ("?" if on != "this" else self.home_class(scope))
            elif i > 1 and t[i - 1].text == "::":
                owner = t[i - 2].text
            args = split(t[at + 1 : p.match[at]])
            ctor = not owner and (tok.text in self.e.classes or (t[i - 1].text == "new" if i else False))
            found.append(Call(tok.text, owner, args, scope, tok, ctor, on))
        return found

    @staticmethod
    def home_class(scope: Scope | None) -> str:
        while scope:
            if scope.kind == "class":
                return scope.name
            scope = scope.parent
        return ""

    def targets(self, c: Call) -> list[tuple[str, str]]:
        """The functions of the project that this call can mean."""
        name = c.name
        keys = self.by_word.get(name)
        if not keys:
            return []
        if c.ctor:
            wanted = [(name, name)]
        elif c.owner and c.owner != "?":
            wanted = [(c.owner, name)]
        elif c.owner == "?":
            homes = {k[0] for k in keys if k[0]}
            wanted = [(h, name) for h in homes] if len(homes) == 1 else []
        else:
            wanted = [(self.home_class(c.scope), name), ("", name)]
        for one in wanted:
            found = [k for k in keys if k[0] == one[0]]
            fits = [k for k in found if self.takes(self.function(k), len(c.args))]
            if found:
                return list(dict.fromkeys(fits or found))
        return []

    @staticmethod
    def takes(f: Scope, count: int) -> bool:
        return sum(d is None for d in f.defaults) <= count <= len(f.params)

    def function(self, key: tuple[str, str]) -> Scope:
        return self.every[key]

    # What a call does with a pin.

    def handle(self, c: Call) -> None:
        self.called.setdefault(c.name, c.token)
        n, a = c.name, c.args
        if n.startswith("pinMode") and len(a) == 2:
            return self.feed(a[0], c, Spec(self.way(a[1], c.scope), sure=True))
        if n in {"gpio_set_direction", "rtc_gpio_set_direction"} and len(a) == 2:
            return self.feed(a[0], c, Spec(self.way(a[1], c.scope), sure=True, gpio=True))
        if n == "gpio_set_dir" and len(a) == 2:
            held = self.e.value(a[1], c.scope)
            way = self.way(a[1], c.scope)
            if way == ANY and len(held) == 1 and isinstance(held[0], Val) and held[0].value is not None:
                way = OUT if held[0].value else IN
            return self.feed(a[0], c, Spec(way, sure=True, gpio=True))
        if n == "gpio_set_function" and len(a) == 2:
            spec = next((_FUNC[t.text] for t in a[1] if t.text in _FUNC), Spec(gpio=True))
            return self.feed(a[0], c, spec)
        if n in {"gpio_init_mask", "gpio_set_dir_out_masked", "gpio_set_dir_in_masked", "gpio_set_mask", "gpio_clr_mask"} and a:
            way = OUT if n.endswith(("out_masked", "set_mask", "clr_mask")) else IN if "in_masked" in n else ANY
            return self.mask(a[0], c, Spec(way, sure="dir" in n, gpio=True))
        if n == "attachInterrupt" and a:
            texts = [t.text for t in a[0]]
            if "digitalPinToInterrupt" in texts or len(a) < 2:
                return None
            held = self.e.value(a[0], c.scope)
            if all(isinstance(x, Val) and not (x.name or x.numbering != "number") for x in held):
                return self.miss(text_of(a[0]), "attachInterrupt gets a number that may be an interrupt or a pin", c.token)
            return self.feed(a[0], c, Spec(IN))
        if n == "gpio_config" and a:
            return self.config(a[0], c)
        if n.startswith("HAL_GPIO_") and len(a) > 1:
            return self.hal(n, a, c)
        if n == "addLeds" and len(a) > 1:
            for one in a[1:3]:
                if all(isinstance(x, Val) for x in self.e.value(one, c.scope)):
                    self.feed(one, c, Spec(OUT, about="LED", sure=True))
            return None
        if n == "Keypad" or (c.ctor and c.name == "Keypad"):
            for one in a[1:3]:
                self.feed_all(one, c, Spec(BOTH, about="KEYPAD", sure=True))
            return None
        if self.bus(c):
            return None
        table = None
        if c.ctor:
            table = objects(n, len(a)) if n not in self.e.classes else None
        elif c.owner:
            table = OBJECTS.get(f"{c.owner}.{n}")
            if table is None and c.owner == "SD":
                table = OBJECTS["SD.begin"] if n == "begin" else None
            if c.on == "SD" and n == "begin":
                table = OBJECTS["SD.begin"]
        elif not self.targets(c):
            table = CALLS.get(n)
        if table is not None:
            for at, spec in table.items():
                if at < len(a):
                    self.feed(a[at], c, spec)
            return None
        if c.ctor and n not in self.e.classes and not HARMLESS.match(n):
            self.strange(c)
        return None

    def strange(self, c: Call) -> None:
        """An object of a library that is not known here."""
        bare = [x for x in c.args if len(x) == 1 and x[0].kind == "num" and (v := self.e.value(x, c.scope)) and isinstance(v[0], Val) and 0 <= v[0].value <= 60]
        if bare and not any(pin_like(t.text) for x in c.args for t in x if t.kind == "id"):
            shown = f"{c.name} {c.on}({', '.join(text_of(x) for x in c.args)})"
            self.miss(shown[:80], "whether these numbers are pins depends on the library", c.token)

    def bus(self, c: Call) -> bool:
        """Wire, SPI and serial ports."""
        a, n, on = c.args, c.name, c.on
        wire = on.startswith("Wire") or c.owner in {"TwoWire", "SoftWire", "MbedI2C"}
        spi = re.fullmatch(r"SPI\d?", on) or c.owner in {"SPIClass", "SPIClassRP2040"}
        serial = re.fullmatch(r"Serial\w{0,3}", on) or c.owner in {"HardwareSerial", "SerialUART", "UART"}
        if c.ctor or not (wire or spi or serial):
            return False
        roles = {
            "setSDA": "SDA", "setSCL": "SCL", "setSCK": "SCK", "setSCLK": "SCK", "setMISO": "MISO", "setMOSI": "MOSI",
            "setCS": "CS", "setSSEL": "CS", "setRTS": "RTS", "setCTS": "CTS",
        } | ({"setTX": "MOSI", "setRX": "MISO"} if spi else {"setTX": "TX", "setRX": "RX", "setTx": "TX", "setRx": "RX"})  # fmt: skip
        if n in roles and a:
            self.feed(a[0], c, _role(roles[n]))
            self.set_pins.add(on)
        elif wire and n == "setPins" and len(a) >= 2:
            self.pair(a[:2], ["SDA", "SCL"], c)
        elif wire and n == "begin" and len(a) >= 2:
            if len(a) == 4:
                self.pair(a[1:3], ["SDA", "SCL"], c)
            elif len(a) == 2 or self.is_rate(a[2], c.scope):
                self.pair(a[:2], ["SDA", "SCL"], c)
            else:
                self.miss(text_of([t for x in a for t in x]), "what the numbers of Wire.begin mean is not certain", c.token)
        elif spi and n == "begin" and len(a) >= 3:
            self.pair(a[:4], ["SCK", "MISO", "MOSI", "CS"][: len(a)], c)
        elif serial and n == "begin" and len(a) >= 4:
            self.pair(a[2:4], ["RX", "TX"], c)
        elif serial and n == "setPins" and len(a) >= 2:
            self.pair(a[:4], ["RX", "TX", "CTS", "RTS"][: len(a)], c)
        elif n == "begin":
            self.begun.setdefault(on, c.token)
        return n in {"begin", "setPins", *roles}

    @property
    def set_pins(self) -> set[str]:
        return self.__dict__.setdefault("_set_pins", set())

    @property
    def begun(self) -> dict[str, Token]:
        return self.__dict__.setdefault("_begun", {})

    def is_rate(self, tokens: list[Token], scope: Scope) -> bool:
        held = self.e.value(tokens, scope)
        return all(isinstance(x, Val) and x.value is not None and x.value >= 1000 for x in held)

    def pair(self, args: list[list[Token]], roles: list[str], c: Call) -> None:
        self.set_pins.add(c.on)
        for tokens, role in zip(args, roles, strict=False):
            self.feed(tokens, c, _role(role))

    def defaults(self) -> None:
        """A bus that is started without pins uses those of the core."""
        given = {c.on for p in self.parsed for c in p.ctors if len(c.args) == 2 and c.name in {"HardwareSerial", "TwoWire"}}
        self.set_pins.update(given)
        for on, token in self.begun.items():
            if on in self.set_pins or not on:
                continue
            number = re.sub(r"\D", "", on).replace("0", "")
            if on.startswith("Wire"):
                self.default(on, ["SDA", "SCL"], number, token)
            elif on.startswith("SPI"):
                self.default(on, ["SCK", "MISO", "MOSI"], number, token)
            elif on.startswith("Serial") and number:
                self.default(on, ["RX", "TX"], number, token)
            elif on == "Serial":
                self.serial = token
        for unit in self.units:
            wire = next((m for m in unit.missing if m[0] == "Wire.h"), None)
            if wire and not any(k.startswith("Wire") for k in [*self.begun, *self.set_pins]):
                if any(t.text == "Wire" for t in unit.tokens):
                    self.default("Wire", ["SDA", "SCL"], "", Token("id", "Wire.h", wire[1], wire[2]))
                else:
                    self.notes.append("Wire.h is included, but no pins are set for it")

    serial: Token | None = None

    def default(self, on: str, roles: list[str], number: str, token: Token) -> None:
        for role in roles:
            val = Val(role + number, "name", None, "", token.file, token.line)
            self.record(val, replace(_role(role), about=on), token, on)

    def way(self, tokens: list[Token], scope: Scope, depth: int = 0) -> str:
        """The direction that a mode names."""
        out = set()
        for t in tokens:
            if t.kind != "id":
                continue
            macros = scope.unit.macros.get(t.text)
            if macros and depth < 5 and not _MODE_OUT.search(t.text) and not _MODE_IN.search(t.text):
                out |= {self.way(m.body, scope, depth + 1) for m in macros}
            else:
                out |= {OUT} if _MODE_OUT.search(t.text) else set()
                out |= {IN} if _MODE_IN.search(t.text) else set()
        out.discard(ANY)
        return BOTH if len(out) > 1 or BOTH in out else out.pop() if out else ANY

    def before(self, c: Call, name: str, field: str) -> tuple[list[Token], Scope] | None:
        """The last value that a field got before this call."""
        held = self.e.lookup(name, c.scope)
        if not held:
            return None
        var = held[1]
        p = next((x for x in self.parsed if x.unit is c.scope.unit), None)
        here = next((i for i, t in enumerate(p.tokens) if t is c.token), 0) if p else 0
        sets = [s for s in var.fields.get(field, []) if s[0] < here]
        if sets:
            return sets[-1][1], sets[-1][2]
        init = var.init or []
        for part in split(init[1:-1]) if init and init[0].text == "{" else []:
            if len(part) > 3 and part[0].text == "." and part[1].text == field:
                return part[3:], held[0]
        return None

    def config(self, arg: list[Token], c: Call) -> None:
        name = next((t.text for t in arg if t.kind == "id"), "")
        mask, mode = self.before(c, name, "pin_bit_mask"), self.before(c, name, "mode")
        if not mask:
            return self.miss(text_of(arg), "gpio_config gets a structure whose pins are not set in one place", c.token)
        way = self.way(mode[0], mode[1]) if mode else ANY
        return self.mask(mask[0], c, Spec(way, sure=True, gpio=True), mask[1])

    def hal(self, n: str, a: list[list[Token]], c: Call) -> None:
        port = self.port(a[0], c.scope)
        if n == "HAL_GPIO_Init":
            name = next((t.text for t in a[1] if t.kind == "id"), "")
            pin, mode = self.before(c, name, "Pin"), self.before(c, name, "Mode")
            if not pin:
                return self.miss(text_of(a[1]), "HAL_GPIO_Init gets a structure whose pins are not set in one place", c.token)
            tokens, scope = pin
            spec = Spec(self.way(mode[0], mode[1]) if mode else ANY, sure=True)
        elif n in {"HAL_GPIO_WritePin", "HAL_GPIO_TogglePin", "HAL_GPIO_ReadPin"}:
            tokens, scope, spec = a[1], c.scope, Spec(IN if n.endswith("ReadPin") else OUT)
        else:
            return None
        if not port:
            return self.miss(text_of(a[0]), "the port is not known", c.token)
        return self.mask(tokens, c, spec, scope, port)

    def port(self, tokens: list[Token], scope: Scope, depth: int = 0) -> str:
        if len(tokens) == 1 and depth < 8:
            if m := re.fullmatch(r"GPIO([A-K])", tokens[0].text):
                return m[1]
            macros = scope.unit.macros.get(tokens[0].text, [])
            if len({text_of(m.body) for m in macros}) == 1:
                return self.port(macros[0].body, scope, depth + 1)
        return ""

    def bits(self, tokens: list[Token], scope: Scope, name: Token | None = None, depth: int = 0) -> list:
        """The pins of a mask such as (1 << LED) | (1 << 5)."""
        while len(tokens) > 1 and tokens[0].text == "(" and _whole(tokens):
            tokens = tokens[1:-1]
        shut = _shut(tokens) if tokens and tokens[0].text == "(" else 0
        # A cast such as (uint64_t)1 << 5.
        if 0 < shut < len(tokens) - 1 and all(t.kind == "id" for t in tokens[1:shut]):
            tokens = tokens[shut + 1 :]
        parts = split(tokens, "|")
        if len(parts) > 1:
            return [x for p in parts for x in self.bits(p, scope, name, depth)]
        shift = split(tokens, "<<")
        if len(shift) == 2:
            one = self.e.value(shift[0], scope)
            if len(one) == 1 and isinstance(one[0], Val) and one[0].value == 1:
                return self.e.value(shift[1], scope)
        if len(tokens) > 3 and tokens[0].text in {"BIT", "_BV", "BIT64", "bit"} and _shut(tokens) == len(tokens) - 1:
            return self.e.value(tokens[2:-1], scope)
        if len(tokens) == 1 and tokens[0].kind == "id" and depth < 8:
            macros = scope.unit.macros.get(tokens[0].text, [])
            if len(macros) == 1 and macros[0].params is None and macros[0].body:
                m = macros[0]
                held = self.bits(m.body, scope, tokens[0], depth + 1)
                # LED_Pin is GPIO_PIN_5: the name belongs to the pin.
                if len(held) == 1 and isinstance(held[0], Val) and not held[0].name:
                    return [replace(held[0], name=tokens[0].text, file=m.file, line=m.line)]
                return held
        held = self.e.value(tokens, scope)
        out = []
        for x in held:
            if isinstance(x, Val) and x.value is not None:
                numbers = [n for n in range(64) if x.value >> n & 1]
                out += [replace(x, raw=str(n), value=n, name=x.name if len(numbers) == 1 else "") for n in numbers]
            else:
                out.append(x)
        return out

    def mask(self, tokens: list[Token], c: Call, spec: Spec, scope: Scope | None = None, port: str = "") -> None:
        for x in self.bits(tokens, scope or c.scope):
            if isinstance(x, Val) and x.value is not None:
                if port:
                    x = replace(x, raw=f"P{port}{x.value}", numbering="chip")
                self.record(x, spec, c.token, c.name)
            else:
                self.take(x, text_of(tokens), spec, c.token, c.name)

    def feed_all(self, tokens: list[Token], c: Call, spec: Spec) -> None:
        for x in self.e.value(tokens, c.scope):
            for y in self.e.elements(x, 0):
                self.take(y, text_of(tokens), spec, c.token, c.name)

    def feed(self, tokens: list[Token], c: Call, spec: Spec, path: tuple[str, ...] = ()) -> None:
        self.feeds += 1
        if self.feeds > MOST_FEEDS:
            raise ValueError("the code is too tangled to be read")
        if c.on and c.ctor and not spec.role:
            spec = replace(spec, about=f"{spec.about} {c.on}".strip())
        for x in self.e.value(tokens, c.scope):
            for y in self.follow(x, path):
                self.take(y, text_of(tokens), spec, c.token, c.name)

    def follow(self, x, path: tuple[str, ...]) -> list:
        held = [x]
        for step in path:
            held = [y for a in held for y in (self.e.elements(a, 0) if step == "[]" else self.e.field(a, step, 0))]
        return held

    def take(self, x, text: str, spec: Spec, token: Token, what: str) -> None:
        if isinstance(x, Nothing):
            return
        if isinstance(x, Val):
            self.record(x, spec, token, what)
        elif isinstance(x, Fail):
            self.miss(x.text or text, x.why, token)
        elif isinstance(x, Obj):
            self.miss(text, "it is a list or a structure", token)
        elif isinstance(x, Ref):
            self.need(x, spec, token, what)

    def need(self, ref: Ref, spec: Spec, token: Token, what: str) -> None:
        """A function or an object gets its pin from elsewhere: look at every place that gives it."""
        key = (ref.kind, ref.owner, ref.key, ref.path)
        if (spec, token.file, token.line) in self.needs[key]:
            return
        self.needs[key].add((spec, token.file, token.line))
        if ref.kind == "member":
            for tokens, scope in self.members.get((ref.owner[0], ref.key), []):
                c = Call(what, "", [], scope, token)
                self.feed(tokens, c, spec, ref.path)
            home = self.e.classes.get(ref.owner[0])
            var = home.vars.get(ref.key) if home else None
            if var and var.init:
                self.feed(var.init, Call(what, "", [], home, token), spec, ref.path)
            return
        f = self.function(ref.owner)
        for site in self.sites.get(ref.owner, []):
            at = ref.key
            tokens = site.args[at] if at < len(site.args) else f.defaults[at] if at < len(f.defaults) else None
            if tokens is None:
                continue
            said = [w for w in words(f.params[at]) if w not in {"PIN", "P", "N", "GPIO", "NUM"} and len(w) > 1]
            more = replace(spec, about=" ".join(dict.fromkeys([*spec.about.split(), *said])))
            self.feed(tokens, Call(what, "", [], site.scope, token, site.ctor, site.on), more, ref.path)

    def record(self, val: Val, spec: Spec, token: Token, what: str) -> None:
        if val.value is not None and val.numbering in {"number", "gpio"} and not 0 <= val.value < 255:
            return
        if spec.gpio and val.numbering == "number":
            val = replace(val, numbering="gpio")
        if what == "analogRead" and val.numbering == "number" and val.value is not None and val.value < 16:
            val = replace(val, numbering="analog")
        role = _pico_role(spec.role, val.value)
        way = {"RX": IN, "MISO": IN, "CTS": IN, "SDA": BOTH, "SCL": BOTH, "": spec.way}.get(role, OUT if role else spec.way)
        way = way if spec.role.startswith("pico:") else spec.way
        if not val.name:
            said = self.said(token)
            spec = replace(spec, about=f"{spec.about} {said}".strip())
        key = (val.name or "", val.raw, val.numbering, val.file if val.name else "", val.line if val.name else 0)
        if token.only:
            why = f"only with {token.only}"
            self.maybe.append((key, token, why, val.name or val.raw))
            return
        if val.name:
            self.touched.add((val.name, val.line))
        held = self.pins.get(key)
        if held is None:
            if not val.file:
                val = replace(val, file=token.file, line=token.line)
            held = self.pins[key] = Found(val, [], [], [], [])
        held.ways.append((way, spec.sure))
        if role and role not in held.roles:
            held.roles.append(role)
        held.about += [w for w in spec.about.split() if w not in held.about]
        spot = Spot(file=token.file, line=token.line, what=what)
        if spot not in held.uses:
            held.uses.append(spot)

    def said(self, token: Token) -> str:
        for unit in self.units:
            if text := unit.said.get((token.file, token.line)):
                return text if len(text) < 60 else ""
        return ""

    def miss(self, text: str, why: str, token: Token) -> None:
        if token.only and "only with" not in why:
            why = f"{why}, only with {token.only}"
        self.not_read.setdefault((text, token.file, why), NotRead(text=text, why=why, file=token.file, line=token.line))

    # Pins in structures and registers.

    def fields(self, p: Parsed) -> None:
        t = p.tokens
        for i in range(1, len(t) - 2):
            if t[i].kind != "id" or t[i - 1].text not in {".", "->"} or t[i + 1].text != "=":
                continue
            tokens, scope, spec = self.until(t, i + 2), p.at[i], FIELDS.get(t[i].text)
            if not tokens or t[i].text in {"pin_bit_mask", "Pin"}:
                continue
            call = Call(t[i].text, "", [], scope, t[i])
            if spec:
                self.feed(tokens, call, spec)
                continue
            held = self.e.value(tokens, scope)
            # A field of a structure that is not known here, but with a value that is surely a pin.
            if all(isinstance(x, Val) and x.numbering in {"gpio", "port"} for x in held) and not self.own_field(t[i].text):
                self.feed(tokens, call, Spec(about=" ".join(words(t[i].text)), gpio=held[0].numbering == "gpio"))

    def own_field(self, name: str) -> bool:
        return any(name in c.vars for c in self.e.classes.values())

    def registers(self, p: Parsed) -> None:
        t = p.tokens
        for i, tok in enumerate(t):
            if tok.kind != "id" or id(tok) in p.heads:
                continue
            after = t[i + 1].text if i + 1 < len(t) else ""
            if _RAW_ACCESS.match(tok.text) and after in {"->", "("}:
                self.miss(text_of(t[i : i + 3]), "the code writes to a register", tok)
                continue
            m = _REGISTER.fullmatch(tok.text)
            if not m or builtin(tok.text) or tok.text in p.unit.macros:
                continue
            kind, port, scope = m[1], m[2], p.at[i]
            call = Call(tok.text, "", [], scope, tok)
            if after in SETS:
                tokens = self.until(t, i + 2)
                turned = bool(tokens) and tokens[0].text == "~"
                if kind == "DDR":
                    if after in {"|=", "^="} or (after == "=" and not turned):
                        self.port_bits(tokens, call, Spec(OUT, sure=True), port)
                    elif after == "&=" and turned:
                        self.port_bits(tokens[1:], call, Spec(IN, sure=True), port)
                    else:
                        self.miss(f"{tok.text} {after} {text_of(tokens)}", "which pins this register gets is not certain", tok)
                elif kind == "PORT":
                    if after in {"|=", "^="} or (after == "&=" and turned):
                        self.port_bits(tokens[1:] if turned else tokens, call, Spec(OUT if after == "^=" else ANY), port)
                    else:
                        self.miss(f"{tok.text} {after} {text_of(tokens)}", "a whole port is written", tok)
            elif kind == "PIN" and after in {"&", ">>"}:
                tokens = self.until(t, i + 2)
                if after == ">>":
                    held = split(tokens, "&")[0] if tokens else []
                    tokens = [Token("num", "1", tok.file, tok.line), Token("op", "<<", tok.file, tok.line), *held]
                self.port_bits(split(tokens, "==")[0] if tokens else [], call, Spec(IN), port)
            elif kind == "PIN" and before_is(t, i, {"=", "(", "return"}):
                self.miss(tok.text, "a whole port is read", tok)

    def port_bits(self, tokens: list[Token], c: Call, spec: Spec, port: str) -> None:
        self.mask(tokens, c, spec, None, port)

    # Names that say that they are a pin.

    def by_name(self, calls: list[Call]) -> None:
        """Pins that go into calls that are not known here."""
        for c in calls:
            if TALK.match(c.name) or CALLS.get(c.name) or self.targets(c) or (c.owner and c.owner in {"Serial", "ESP"}):
                continue
            if c.name in FIELDS or (c.ctor and objects(c.name, len(c.args)) is not None):
                continue
            for arg in c.args:
                ids = [t for t in arg if t.kind == "id"]
                if len(ids) != 1 or any(t.kind in {"num", "str"} for t in arg) or any(t.text in {"(", "?"} for t in arg):
                    continue
                name = ids[0].text
                held = self.e.value(arg, c.scope)
                if len(held) != 1 or not isinstance(held[0], Val):
                    continue
                val, how = held[0], pin_like(name)
                typed = val.numbering in {"gpio", "port", "name"}
                if (val.name, val.line) in self.touched or val.raw in {"0", "1"} and val.name == "" and not how:
                    continue
                if val.value is not None and not 0 <= val.value <= 60:
                    continue
                if typed or how == "pin":
                    self.record(val, Spec(about=c.name if c.ctor else "", role=_named_role(name)), c.token, c.name)
                elif how == "signal":
                    self.miss(name, f"what {c.name} does with it is not known here", c.token)
        self.lonely()

    def lonely(self) -> None:
        """Names of pins that no code uses."""
        names = {t.text for p in self.parsed for t in p.tokens if id(t) not in p.heads}
        names |= {t.text for u in self.units for ms in u.macros.values() for m in ms for t in m.body}
        for unit in self.units:
            for name, macros in unit.macros.items():
                if name not in names and pin_like(name) == "pin" and macros[0].line and macros[0].body and macros[0].params is None:
                    self.idle.setdefault(name, (macros[0].file, macros[0].line))
        for p in self.parsed:
            for name, var in p.top.vars.items():
                if name not in names and pin_like(name) == "pin" and var.init:
                    self.idle.setdefault(name, (var.file, var.line))

    @property
    def idle(self) -> dict[str, tuple[str, int]]:
        return self.__dict__.setdefault("_idle", {})

    def result(self) -> tuple[list[CodePin], list[NotRead], list[str]]:
        pins = []
        for found in self.pins.values():
            sure = {w for w, s in found.ways if s and w != ANY}
            weak = {w for w, s in found.ways if not s and w != ANY}
            ways = sure or weak
            # Reading back an output does not make it an input.
            way = BOTH if BOTH in ways or sure == {OUT, IN} else OUT if OUT in ways else IN if IN in ways else ANY
            v = found.val
            pins.append(
                CodePin(
                    name=v.name, raw=v.raw, numbering=v.numbering, direction=way, role="/".join(found.roles),
                    about=" ".join(found.about)[:120], file=v.file, line=v.line, uses=found.uses[:12],
                )
            )  # fmt: skip
        notes = list(self.notes)
        if self.idle:
            some = ", ".join(sorted(self.idle)[:8])
            notes.append(f"Defined, but used nowhere: {some}{' and more' if len(self.idle) > 8 else ''}.")
        return pins, list(self.not_read.values()), notes


def before_is(t: list[Token], i: int, texts: set[str]) -> bool:
    return i > 0 and t[i - 1].text in texts


def _role(role: str) -> Spec:
    way = {"SDA": BOTH, "SCL": BOTH, "RX": IN, "MISO": IN, "CTS": IN}.get(role, OUT)
    return Spec(way, role, sure=True)


def _named_role(name: str) -> str:
    found = [w for w in words(name) if w in {"SDA", "SCL", "MOSI", "MISO", "SCK", "TX", "RX"}]
    return found[0] if len(found) == 1 else ""


def _pico_role(role: str, number: int | None) -> str:
    """What a bus function means on a GPIO of the RP2040, from the pin table of its data sheet."""
    if not role.startswith("pico:") or number is None:
        return role
    if role == "pico:I2C":
        return ("SDA", "SCL")[number % 2]
    if role == "pico:SPI":
        return ("MISO", "CS", "SCK", "MOSI")[number % 4]
    return ("TX", "RX", "CTS", "RTS")[number % 4]


def _shut(tokens: list[Token]) -> int:
    depth = 0
    for k, t in enumerate(tokens):
        depth += (t.text in {"(", "[", "{"}) - (t.text in {")", "]", "}"})
        if not depth and t.text in {")", "]", "}"}:
            return k
    return len(tokens) - 1


def _whole(tokens: list[Token]) -> bool:
    return _shut(tokens) == len(tokens) - 1


def _macro_functions(unit: Unit) -> list[Token]:
    """Macros that hold calls, written as functions, so that they are read like them."""
    out: list[Token] = []
    used = {t.text for t in unit.tokens} | {t.text for ms in unit.macros.values() for m in ms for t in m.body}
    for name, macros in unit.macros.items():
        m = macros[-1]
        has_call = any(a.kind == "id" and b.text == "(" for a, b in zip(m.body, m.body[1:], strict=False))
        if name not in used or not has_call:
            continue

        def op(text: str, kind: str = "op", m=m) -> Token:
            return Token(kind, text, m.file, m.line, m.only)

        out += [op("void", "id"), op(name if m.params is not None else f"{name}#", "id"), op("(")]
        for n, param in enumerate(m.params or []):
            out += ([op(",")] if n else []) + [op("auto", "id"), op(param, "id")]
        out += [op(")"), op("{"), *(replace(t) for t in m.body), op(";"), op("}")]
    return out
