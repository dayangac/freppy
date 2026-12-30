from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import Any

from .calls import pin_like, words
from .files import Tree
from .model import CodePin, NotRead, Program, Spot
from .preprocess import compute

MOST_STEPS, MOST_DEPTH, MOST_ITEMS = 60_000, 12, 64
_OPS = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.FloorDiv: "/", ast.Mod: "%", ast.LShift: "<<", ast.RShift: ">>",
    ast.BitOr: "|", ast.BitAnd: "&", ast.BitXor: "^", ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=",
    ast.Gt: ">", ast.GtE: ">=",
}  # fmt: skip
_WAYS = {"SDA": "both", "SCL": "both", "MISO": "input", "RX": "input", "CTS": "input"}
# Classes and what their arguments are: by position, by name.
_I2C = {"scl": "SCL", "sda": "SDA"}
_SPI = {"sck": "SCK", "mosi": "MOSI", "miso": "MISO", "cs": "CS", "clock": "SCK", "MOSI": "MOSI", "MISO": "MISO"}
_UART = {"tx": "TX", "rx": "RX", "txd": "TX", "rxd": "RX", "rts": "RTS", "cts": "CTS"}
_BUS: dict[tuple[str, str], tuple[list[str], dict[str, str]]] = {
    ("machine", "I2C"): (["", ""], _I2C), ("machine", "SoftI2C"): (["SCL", "SDA"], _I2C), ("machine", "SPI"): ([], _SPI),
    ("machine", "SoftSPI"): ([], _SPI), ("machine", "UART"): ([], _UART), ("busio", "I2C"): (["SCL", "SDA"], _I2C),
    ("busio", "SPI"): (["SCK", "MOSI", "MISO"], _SPI), ("busio", "UART"): (["TX", "RX"], _UART),
    ("bitbangio", "I2C"): (["SCL", "SDA"], _I2C), ("bitbangio", "SPI"): (["SCK", "MOSI", "MISO"], _SPI),
}  # fmt: skip
_ONE: dict[tuple[str, str], tuple[str, str]] = {
    ("machine", "PWM"): ("output", ""), ("machine", "ADC"): ("input", ""), ("machine", "TouchPad"): ("input", ""),
    ("machine", "DAC"): ("output", ""), ("machine", "Signal"): ("unknown", ""), ("dht", "DHT11"): ("both", "DHT"),
    ("dht", "DHT22"): ("both", "DHT"), ("onewire", "OneWire"): ("both", "ONEWIRE"), ("neopixel", "NeoPixel"): ("output", "NEOPIXEL"),
    ("digitalio", "DigitalInOut"): ("unknown", ""), ("analogio", "AnalogIn"): ("input", ""), ("analogio", "AnalogOut"): ("output", ""),
    ("pwmio", "PWMOut"): ("output", ""), ("touchio", "TouchIn"): ("input", ""), ("pulseio", "PulseIn"): ("input", ""),
    ("pulseio", "PulseOut"): ("output", ""), ("picozero", "LED"): ("output", "LED"), ("picozero", "Button"): ("input", "BUTTON"),
    ("picozero", "Buzzer"): ("output", "BUZZER"), ("picozero", "Servo"): ("output", "SERVO"),
    ("adafruit_dht", "DHT22"): ("both", "DHT"), ("adafruit_dht", "DHT11"): ("both", "DHT"),
}  # fmt: skip
_SYSTEM = {
    "machine", "board", "busio", "digitalio", "analogio", "pwmio", "time", "utime", "network", "os", "uos", "sys", "gc", "math",
    "json", "ujson", "struct", "ustruct", "asyncio", "uasyncio", "random", "socket", "usocket", "micropython", "_thread", "re", "collections",
    "microcontroller", "storage", "supervisor", "wifi", "rp2", "esp", "esp32", "errno", "io", "select", "binascii", "ubinascii", "hashlib",
}  # fmt: skip


def _both(a: str, b: str) -> str:
    return "/".join(dict.fromkeys(x for x in [*a.split("/"), *b.split("/")] if x))


@dataclass(eq=False)
class Seen:
    """A pin that the code makes an object of."""

    raw: str
    numbering: str
    name: str = ""
    file: str = ""
    line: int = 0
    way: str = "unknown"
    weak: str = "unknown"
    role: str = ""
    about: list[str] = field(default_factory=list)
    uses: list[Spot] = field(default_factory=list)
    only: str = ""


@dataclass(frozen=True)
class V:
    """A value of the code. `kind` is data, list, dict, pin, board, module, class, made, func, foreign or none."""

    kind: str
    data: Any = None
    name: str = ""
    file: str = ""
    line: int = 0
    about: str = ""


@dataclass(eq=False)
class Env:
    file: str
    names: dict[str, V] = field(default_factory=dict)
    parent: Env | None = None

    def get(self, name: str) -> V | None:
        here: Env | None = self
        while here:
            if name in here.names:
                return here.names[name]
            here = here.parent
        return None


class _Back(Exception):
    def __init__(self, value: V) -> None:
        self.value = value


def none(why: str) -> V:
    return V("none", why)


class Interpreter:
    """Follows a script without running it: only values that are written in the code count."""

    def __init__(self, tree: Tree) -> None:
        self.tree, self.steps = tree, 0
        self.pins: list[Seen] = []
        self.not_read: list[NotRead] = []
        self.modules: dict[str, V] = {}
        self.maybe: list[str] = []
        self.calls: list[int] = []
        self.functions: list[V] = []
        self.ran: set[int] = set()
        self.notes: list[str] = []
        self.imports: set[str] = set()

    # Modules.

    def module(self, name: str, here: str) -> V | None:
        path = name.replace(".", "/")
        folder = PurePosixPath(here).parent
        for one in (folder / f"{path}.py", PurePosixPath(f"{path}.py"), PurePosixPath("lib") / f"{path}.py", folder / path / "__init__.py"):
            if one.as_posix() in self.tree.texts:
                return self.load(one.as_posix())
        return None

    def load(self, file: str) -> V:
        if file in self.modules:
            return self.modules[file]
        env = Env(file)
        self.modules[file] = V("module", env, name=file)
        try:
            body = ast.parse(self.tree.texts[file]).body
        except (SyntaxError, ValueError, MemoryError) as exc:
            self.not_read.append(NotRead(text=file, why=f"it is no Python that can be read ({type(exc).__name__})", file=file, line=getattr(exc, "lineno", 0) or 0))
            return self.modules[file]
        try:
            self.block(body, env)
        except _Back:
            pass
        return self.modules[file]

    # Statements.

    def block(self, body: list[ast.stmt], env: Env) -> None:
        for s in body:
            self.steps += 1
            if self.steps > MOST_STEPS:
                raise ValueError("the code is too long to be followed")
            self.statement(s, env)

    def statement(self, s: ast.stmt, env: Env) -> None:
        if isinstance(s, ast.Import | ast.ImportFrom):
            self.bring(s, env)
        elif isinstance(s, ast.FunctionDef | ast.AsyncFunctionDef):
            env.names[s.name] = V("func", (s, env, None), s.name, env.file, s.lineno)
            self.functions.append(env.names[s.name])
        elif isinstance(s, ast.ClassDef):
            inner = Env(env.file, {}, env)
            self.block(s.body, inner)
            bases = [b for x in s.bases if (b := self.value(x, env)).kind == "class"]
            env.names[s.name] = V("class", (inner, bases), s.name, env.file, s.lineno)
        elif isinstance(s, ast.Assign):
            value = self.value(s.value, env)
            for target in s.targets:
                self.put(target, value, env)
        elif isinstance(s, ast.AnnAssign) and s.value is not None:
            self.put(s.target, self.value(s.value, env), env)
        elif isinstance(s, ast.AugAssign):
            now = self.join(_OPS.get(type(s.op), ""), self.value(s.target, env), self.value(s.value, env))
            self.put(s.target, now, env)
        elif isinstance(s, ast.Return):
            raise _Back(self.value(s.value, env) if s.value else none("nothing"))
        elif isinstance(s, ast.Expr):
            self.value(s.value, env)
        elif isinstance(s, ast.If):
            self.branch(s, env)
        elif isinstance(s, ast.While):
            self.value(s.test, env)
            self.block(s.body, env)
            self.block(s.orelse, env)
        elif isinstance(s, ast.For | ast.AsyncFor):
            self.loop(s, env)
        elif isinstance(s, ast.With | ast.AsyncWith):
            for item in s.items:
                held = self.value(item.context_expr, env)
                if item.optional_vars:
                    self.put(item.optional_vars, held, env)
            self.block(s.body, env)
        elif isinstance(s, ast.Try):
            self.block(s.body, env)
            self.block(s.orelse, env)
            for h in s.handlers:
                self.perhaps(h.body, Env(env.file, {}, env), f"after an error in line {s.lineno}")
            self.block(s.finalbody, env)
        elif isinstance(s, ast.Match):
            for case in s.cases:
                self.perhaps(case.body, Env(env.file, {}, env), f"in one case of line {s.lineno}")

    def perhaps(self, body: list[ast.stmt], env: Env, why: str) -> None:
        self.maybe.append(why)
        try:
            self.block(body, env)
        except _Back:
            pass
        finally:
            self.maybe.pop()

    def branch(self, s: ast.If, env: Env) -> None:
        test = self.value(s.test, env)
        # `if __name__ == "__main__":`
        known = test.kind == "data" and not isinstance(test.data, float)
        if known:
            return self.block(s.body if test.data else s.orelse, env)
        if test.kind == "main":
            return self.block(s.body, env)
        why = f"if {ast.unparse(s.test)[:50]}"
        before = dict(env.names)
        self.perhaps(s.body, env, f"only {why}")
        first, env.names = env.names, dict(before)
        self.perhaps(s.orelse, env, f"only if not: {ast.unparse(s.test)[:50]}")
        for name, value in first.items():
            other = env.names.get(name)
            if other is value or (other and (other.kind, other.data) == (value.kind, value.data)):
                continue
            both = {value.kind, other.kind if other else "none"}
            if both <= {"pin", "none"}:
                env.names[name] = value if value.kind == "pin" else other or value
                continue
            env.names[name] = none(f"{name} depends on the condition in line {s.lineno}")
        return None

    def loop(self, s: ast.For | ast.AsyncFor, env: Env) -> None:
        items = self.items(self.value(s.iter, env))
        if items is None:
            self.put(s.target, none("it is counted while the program runs"), env)
            return self.block(s.body, env)
        for item in items[:MOST_ITEMS]:
            self.put(s.target, item, env, keep=True)
            self.block(s.body, env)
        return self.block(s.orelse, env)

    @staticmethod
    def items(v: V) -> list[V] | None:
        if v.kind == "list":
            return list(v.data)
        if v.kind == "dict":
            return [V("data", k) for k, _ in v.data]
        return None

    def bring(self, s: ast.Import | ast.ImportFrom, env: Env) -> None:
        if isinstance(s, ast.Import):
            for one in s.names:
                self.imports.add(one.name)
                own = self.module(one.name, env.file)
                name = one.asname or one.name.split(".")[0]
                env.names[name] = own or V("foreign", (one.name if one.asname else name, ""), name)
            return
        self.imports.add(s.module or "")
        own = self.module(s.module or "", env.file)
        for one in s.names:
            if one.name == "*":
                if own:
                    env.names |= {k: v for k, v in own.data.names.items() if not k.startswith("_")}
                elif (s.module or "") not in _SYSTEM:
                    self.notes.append(f"{s.module} was not found, so its names are not known")
                elif s.module == "machine":
                    env.names |= {k: V("foreign", ("machine", k), k) for k in ("Pin", "I2C", "SPI", "UART", "PWM", "ADC", "SoftI2C", "SoftSPI")}
                continue
            if own:
                held = own.data.names.get(one.name) or self.module(f"{s.module}.{one.name}", env.file)
                env.names[one.asname or one.name] = held or none(f"{one.name} is not in {s.module}")
            else:
                env.names[one.asname or one.name] = V("foreign", (s.module or "", one.name), one.name)

    def put(self, target: ast.expr, value: V, env: Env, keep: bool = False) -> None:
        if isinstance(target, ast.Tuple | ast.List):
            parts = self.items(value)
            for n, one in enumerate(target.elts):
                self.put(one, parts[n] if parts and n < len(parts) else none("it is not known"), env, keep)
            return
        name = target.id if isinstance(target, ast.Name) else target.attr if isinstance(target, ast.Attribute) else ""
        if value.kind == "pin":
            pin: Seen = value.data
            if name and not pin.name:
                pin.name, pin.file, pin.line = name, env.file, target.lineno
        elif value.kind in {"data", "board", "list", "dict"} and name and not (keep and value.name):
            local = env.parent is not None and value.name
            if not local and not keep:
                value = replace(value, name=name, file=env.file, line=target.lineno)
                if value.kind == "list":
                    value = replace(value, data=[self.member(x, f"{name}[{n}]") for n, x in enumerate(value.data)])
                elif value.kind == "dict":
                    value = replace(value, data=[(k, self.member(x, f"{name}[{k!r}]")) for k, x in value.data])
        if isinstance(target, ast.Name):
            env.names[target.id] = value
        elif isinstance(target, ast.Attribute):
            owner = self.value(target.value, env)
            if owner.kind == "pin":
                self.set_pin(owner.data, target.attr, value)
            elif owner.kind == "made":
                owner.data[1].names[target.attr] = value
            elif owner.kind in {"module", "class"}:
                (owner.data if owner.kind == "module" else owner.data[0]).names[target.attr] = value
        elif isinstance(target, ast.Subscript):
            owner = self.value(target.value, env)
            key = self.value(target.slice, env)
            if owner.kind == "dict" and key.kind == "data":
                owner.data[:] = [(k, x) for k, x in owner.data if k != key.data] + [(key.data, value)]
            elif isinstance(target.value, ast.Name) and owner.kind == "list":
                env.names[target.value.id] = none(f"{target.value.id} changes while the program runs")

    @staticmethod
    def member(value: V, name: str) -> V:
        return replace(value, name=name) if value.kind in {"data", "board"} and not value.name else value

    @staticmethod
    def set_pin(pin: Seen, attr: str, value: V) -> None:
        said = value.data[1] if value.kind == "foreign" else ""
        if attr == "direction":
            pin.way = "output" if said.endswith("OUTPUT") else "input" if said.endswith("INPUT") else pin.way
        elif attr in {"value", "duty_cycle"}:
            pin.weak = "output"
        elif attr == "pull" and pin.weak == "unknown":
            pin.weak = "input"

    # Expressions.

    def value(self, x: ast.expr | None, env: Env) -> V:
        self.steps += 1
        if self.steps > MOST_STEPS:
            raise ValueError("the code is too long to be followed")
        if x is None:
            return none("nothing")
        at = {"file": env.file, "line": x.lineno}
        if isinstance(x, ast.Constant):
            return V("data", x.value, "", **at) if x.value is None or isinstance(x.value, int | str | bool | float) else none("a value")
        if isinstance(x, ast.Name):
            if x.id == "__name__":
                return V("main")
            return env.get(x.id) or none(f"{x.id} is not defined in the files read")
        if isinstance(x, ast.List | ast.Tuple | ast.Set):
            return V("list", [self.value(e, env) for e in x.elts][:400], "", **at)
        if isinstance(x, ast.Dict):
            keys = [self.value(k, env) for k in x.keys]
            values = [self.value(v, env) for v in x.values]
            if any(k.kind != "data" for k in keys):
                return none("the keys are not known")
            return V("dict", [(k.data, v) for k, v in zip(keys, values, strict=True)], "", **at)
        if isinstance(x, ast.Attribute):
            held = self.attribute(self.value(x.value, env), x.attr)
            return held if held.line else replace(held, **at)
        if isinstance(x, ast.Call):
            return self.call(x, env)
        if isinstance(x, ast.BinOp):
            return self.join(_OPS.get(type(x.op), ""), self.value(x.left, env), self.value(x.right, env))
        if isinstance(x, ast.UnaryOp):
            held = self.value(x.operand, env)
            if held.kind == "data" and isinstance(held.data, int):
                turn = {ast.USub: lambda v: -v, ast.Not: lambda v: not v, ast.Invert: lambda v: ~v}.get(type(x.op), lambda v: v)
                return V("data", turn(held.data), "", **at)
            return none("it is computed while the program runs")
        if isinstance(x, ast.Compare) and len(x.ops) == 1:
            return self.compare(x, env)
        if isinstance(x, ast.BoolOp):
            held = [self.value(v, env) for v in x.values]
            stop = isinstance(x.op, ast.Or)
            for h in held:
                if h.kind != "data":
                    return none("it is known only when it runs")
                if bool(h.data) is stop:
                    return h
            return held[-1]
        if isinstance(x, ast.IfExp):
            test = self.value(x.test, env)
            if test.kind == "data":
                return self.value(x.body if test.data else x.orelse, env)
            a, b = self.value(x.body, env), self.value(x.orelse, env)
            return a if (a.kind, a.data) == (b.kind, b.data) else none(f"it depends on {ast.unparse(x.test)[:40]}")
        if isinstance(x, ast.Subscript):
            return self.item(self.value(x.value, env), self.value(x.slice, env))
        if isinstance(x, ast.ListComp | ast.GeneratorExp | ast.SetComp):
            return self.comprehension(x, env)
        if isinstance(x, ast.DictComp):
            out = [(self.value(x.key, e), self.value(x.value, e)) for e in self.rounds(x.generators, env)]
            return V("dict", [(k.data, v) for k, v in out if k.kind == "data"], "", **at)
        if isinstance(x, ast.Lambda):
            made = V("func", (x, env, None), "", **at)
            self.functions.append(made)
            return made
        if isinstance(x, ast.Await | ast.Starred | ast.NamedExpr):
            held = self.value(x.value, env)
            if isinstance(x, ast.NamedExpr):
                self.put(x.target, held, env)
            return held
        for child in ast.iter_child_nodes(x):
            if isinstance(child, ast.expr):
                self.value(child, env)
        return none("it is computed while the program runs")

    def comprehension(self, x: ast.ListComp | ast.GeneratorExp | ast.SetComp, env: Env) -> V:
        rounds = self.rounds(x.generators, env)
        return V("list", [self.value(x.elt, e) for e in rounds], "", env.file, x.lineno)

    def rounds(self, generators: list[ast.comprehension], env: Env) -> list[Env]:
        envs = [Env(env.file, {}, env)]
        for g in generators:
            more = []
            for e in envs:
                items = self.items(self.value(g.iter, e))
                for item in [none("it is counted while the program runs")] if items is None else items[:MOST_ITEMS]:
                    inner = Env(env.file, dict(e.names), env)
                    self.put(g.target, item, inner, keep=True)
                    tests = [self.value(t, inner) for t in g.ifs]
                    if not any(t.kind == "data" and not t.data for t in tests):
                        more.append(inner)
            envs = more[:MOST_ITEMS]
        return envs

    def compare(self, x: ast.Compare, env: Env) -> V:
        a, b = self.value(x.left, env), self.value(x.comparators[0], env)
        if "main" in {a.kind, b.kind}:
            return V("main")
        op = x.ops[0]
        if isinstance(op, ast.Is | ast.IsNot):
            for one, other in ((a, b), (b, a)):
                if other.kind == "data" and other.data is None and one.kind != "none":
                    same = one.kind == "data" and one.data is None
                    return V("data", same == isinstance(op, ast.Is))
            return none("it is known only when it runs")
        if a.kind == b.kind == "data" and isinstance(op, ast.Eq | ast.NotEq):
            return V("data", (a.data == b.data) == isinstance(op, ast.Eq))
        if a.kind == b.kind == "data" and isinstance(a.data, int) and isinstance(b.data, int) and type(op) in _OPS:
            return V("data", bool(compute(_OPS[type(op)], a.data, b.data)))
        return none("it is known only when it runs")

    def join(self, op: str, a: V, b: V) -> V:
        if a.kind == b.kind == "data" and op:
            if isinstance(a.data, str) and isinstance(b.data, str) and op == "+":
                return V("data", (a.data + b.data)[:200], "", a.file, a.line)
            if isinstance(a.data, int) and isinstance(b.data, int):
                found = compute(op, a.data, b.data) if op != "<<" or 0 <= b.data < 64 else None
                if found is not None:
                    return V("data", found, "", a.file, a.line)
        if a.kind == b.kind == "list" and op == "+":
            return V("list", [*a.data, *b.data][:400], "", a.file, a.line)
        return none(a.data if a.kind == "none" else b.data if b.kind == "none" else "it is computed while the program runs")

    def item(self, v: V, at: V) -> V:
        if at.kind == "data" and v.kind == "list" and isinstance(at.data, int) and -len(v.data) <= at.data < len(v.data):
            return v.data[at.data]
        if at.kind == "data" and v.kind == "dict":
            return next((x for k, x in v.data if k == at.data), none("no such key"))
        return none("it is known only when it runs")

    def attribute(self, owner: V, name: str) -> V:
        if owner.kind == "module":
            return owner.data.names.get(name) or none(f"{name} is not in {owner.name}")
        if owner.kind == "foreign":
            module, path = owner.data
            if module == "board" and not path:
                return V("board", name)
            if module == "microcontroller" and path == "pin":
                return V("board", name)
            if path in {"Pin.board", "Pin.cpu"} or (module, path) in {("pyb", "Pin.board")}:
                return V("data", name if path.endswith("board") else f"P{name}")
            return V("foreign", (module, f"{path}.{name}" if path else name), name)
        if owner.kind == "made":
            held = owner.data[1].names.get(name)
            return held or self.of_class(owner.data[0], name, owner)
        if owner.kind == "class":
            return self.of_class(owner, name, None)
        if owner.kind == "pin":
            return V("method", (owner, name), name)
        if owner.kind == "dict" and name in {"items", "values", "keys"}:
            return V("method", (owner, name), name)
        if owner.kind == "list":
            return V("method", (owner, name), name)
        return none(owner.data if owner.kind == "none" else "it is known only when it runs")

    def of_class(self, cls: V, name: str, me: V | None) -> V:
        env, bases = cls.data
        if name in env.names:
            held = env.names[name]
            if held.kind == "func":
                node, home, _ = held.data
                static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in getattr(node, "decorator_list", []))
                return replace(held, data=(node, home, None if static else me))
            return held
        for base in bases:
            held = self.of_class(base, name, me)
            if held.kind != "none":
                return held
        return none(f"{name} is not known")

    # Calls.

    def call(self, x: ast.Call, env: Env) -> V:
        if isinstance(x.func, ast.Name) and env.get(x.func.id) is None:
            return self.builtin(x, env)
        f = self.value(x.func, env)
        args: list[V] = []
        for a in x.args:
            held = self.value(a, env)
            args += self.items(held) or [none("a list that is not known")] if isinstance(a, ast.Starred) else [held]
        named = {k.arg: self.value(k.value, env) for k in x.keywords if k.arg}
        for k in x.keywords:
            held = self.value(k.value, env) if k.arg is None else None
            if held and held.kind == "dict":
                named |= {str(key): v for key, v in held.data}
        spot = Spot(file=env.file, line=x.lineno, what=ast.unparse(x.func)[:40])
        if f.kind == "func":
            return self.enter(f, args, named, env)
        if f.kind == "class":
            made = V("made", (f, Env(env.file)), f.name, env.file, x.lineno)
            start = self.of_class(f, "__init__", made)
            if start.kind == "func":
                self.enter(start, args, named, env)
            return made
        if f.kind == "foreign":
            return self.foreign(f.data[0], f.data[1], args, named, spot, env)
        if f.kind == "method":
            return self.method(f.data[0], f.data[1], args, named)
        if f.kind == "board":
            return self.board_bus(f.data, spot)
        return none(f"what {ast.unparse(x.func)[:40]}() gives is only known when it runs")

    def builtin(self, x: ast.Call, env: Env) -> V:
        name, args = x.func.id, [self.value(a, env) for a in x.args]
        for k in x.keywords:
            self.value(k.value, env)
        numbers = [a.data for a in args if a.kind == "data" and isinstance(a.data, int)]
        if name == "range" and args and len(numbers) == len(args) and 0 not in numbers[2:]:
            return V("list", [V("data", n) for n in range(*numbers)[:MOST_ITEMS]])
        if name in {"list", "tuple", "sorted", "set"} and args and args[0].kind == "list":
            return args[0]
        if name == "len" and args and args[0].kind in {"list", "dict"}:
            return V("data", len(args[0].data))
        if name == "enumerate" and args and (held := self.items(args[0])) is not None:
            return V("list", [V("list", [V("data", n), v]) for n, v in enumerate(held)])
        if name == "zip" and args and all(self.items(a) is not None for a in args):
            return V("list", [V("list", list(t)) for t in zip(*(self.items(a) for a in args), strict=False)])
        if name == "int" and numbers:
            return args[0]
        if name == "super":
            return none("super")
        if name not in {"print", "str", "min", "max", "abs", "isinstance", "getattr", "hasattr", "input", "open", "bytes", "bytearray", "float", "bool"}:
            return none(f"{name} is not defined in the files read")
        return none(f"what {name}() gives is only known when it runs")

    def enter(self, f: V, args: list[V], named: dict[str, V], env: Env) -> V:
        node, home, me = f.data
        self.ran.add(id(node))
        if len(self.calls) >= MOST_DEPTH or self.calls.count(id(node)) > 1:
            return none("the functions call each other too deeply")
        inner = Env(home.file, {}, home)
        a = node.args
        names = [p.arg for p in [*a.posonlyargs, *a.args]]
        given = ([me] if me is not None else []) + args
        missing = len(names) - len(a.defaults)
        for n, name in enumerate(names):
            if n < len(given):
                held = given[n]
            elif name in named:
                held = named[name]
            elif n >= missing:
                held = self.value(a.defaults[n - missing], home)
            else:
                held = none(f"{name} is not given")
            if held.kind in {"data", "board"} and not held.name:
                held = replace(held, about=f"{held.about} {name}".strip())
            inner.names[name] = held
        for p, default in zip(a.kwonlyargs, a.kw_defaults, strict=True):
            inner.names[p.arg] = named.get(p.arg) or (self.value(default, home) if default else none(f"{p.arg} is not given"))
        if a.vararg:
            inner.names[a.vararg.arg] = V("list", given[len(names) :])
        self.calls.append(id(node))
        try:
            if isinstance(node, ast.Lambda):
                return self.value(node.body, inner)
            self.block(node.body, inner)
        except _Back as back:
            return back.value
        finally:
            self.calls.pop()
        return none("nothing")

    def method(self, owner: V, name: str, args: list[V], named: dict[str, V]) -> V:
        if owner.kind == "pin":
            pin: Seen = owner.data
            if name == "switch_to_output":
                pin.way = "output"
            elif name == "switch_to_input":
                pin.way = "input"
            elif name in {"init", "mode"}:
                self.mode(pin, args[:1], named)
            elif name in {"on", "off", "high", "low", "toggle", "duty", "duty_u16", "duty_ns", "freq"} or (name == "value" and args):
                pin.weak = "output"
            elif name in {"value", "irq", "read", "read_u16", "read_uv"} and pin.weak == "unknown":
                pin.weak = "input"
            return none("it is known only when it runs")
        if owner.kind == "dict":
            pairs = owner.data
            return V("list", [V("list", [V("data", k), v]) if name == "items" else v if name == "values" else V("data", k) for k, v in pairs])
        if owner.kind == "list" and name == "append" and args:
            owner.data.append(args[0])
        return none("it is known only when it runs")

    # What the hardware modules do.

    def pin(self, v: V, spot: Spot, way: str = "unknown", role: str = "", about: str = "") -> V:
        """Makes a pin of a value, or says why that is not possible."""
        if v.kind == "pin":
            seen: Seen = v.data
            if role:
                seen.role, seen.way = _both(seen.role, role), _WAYS.get(role, "output")
            elif way != "unknown" and seen.way == "unknown":
                seen.way = way
            if about and about not in seen.about:
                seen.about.append(about)
            seen.uses.append(spot)
            return v
        if v.kind == "data" and (v.data is None or v.data == -1):
            return none("no pin")
        raw = numbering = ""
        if v.kind == "board":
            raw, numbering = _board_name(v.data)
        elif v.kind == "data" and isinstance(v.data, bool):
            pass
        elif v.kind == "data" and isinstance(v.data, int) and 0 <= v.data < 255:
            raw, numbering = str(v.data), "gpio"
        elif v.kind == "data" and isinstance(v.data, str):
            raw, numbering = _text_name(v.data)
        if not raw:
            why = v.data if v.kind == "none" else "it is no pin that can be read"
            self.not_read.append(NotRead(text=v.name or spot.what, why=str(why)[:200], file=spot.file, line=spot.line))
            return none("a pin that is not known")
        seen = Seen(
            raw, numbering, v.name, v.file if v.name else spot.file, v.line if v.name else spot.line,
            _WAYS.get(role, "output") if role else way, role=role, about=[x for x in (about, v.about) if x], uses=[spot],
            only=self.maybe[-1] if self.maybe else "",
        )  # fmt: skip
        self.pins.append(seen)
        return V("pin", seen)

    @staticmethod
    def mode(pin: Seen, args: list[V], named: dict[str, V]) -> None:
        held = args[0] if args else named.get("mode")
        if held is None:
            return
        said = str(held.data[1]) if held.kind == "foreign" else str(held.data) if held.kind == "data" else ""
        last = said.rpartition(".")[2]
        if last.startswith(("OUT", "OPEN_DRAIN")):
            pin.way = "output"
        elif last.startswith(("IN", "ANALOG")):
            pin.way = "input"

    def foreign(self, module: str, path: str, args: list[V], named: dict[str, V], spot: Spot, env: Env) -> V:
        if module == "pyb" and path == "Pin":
            module = "machine"
        if (module, path) == ("machine", "Pin"):
            held = self.pin(args[0] if args else named.get("id", none("no pin is given")), spot)
            if held.kind == "pin":
                self.mode(held.data, args[1:2], named)
            return held
        if (bus := _BUS.get((module, path))) is not None:
            return self.bus(module, path, bus, args, named, spot)
        if (one := _ONE.get((module, path))) is not None:
            first = args[0] if args else named.get("pin", none("no pin is given"))
            if path == "ADC" and first.kind == "data" and isinstance(first.data, int) and first.data < 26:
                self.not_read.append(NotRead(text=f"ADC({first.data})", why="this can be a channel or a pin", file=spot.file, line=spot.line))
                return none("a channel")
            return self.pin(first, spot, one[0], about=one[1])
        if module == "asyncio" or module == "uasyncio" or path.endswith(("start_new_thread", "Timer")):
            for a in [*args, *named.values()]:
                if a.kind == "func":
                    self.enter(a, [], {}, env)
            return none("it is known only when it runs")
        for name, v in [*((path, a) for a in args), *named.items()]:
            for one in self.items(v) or [v] if v.kind == "list" else [v]:
                self.passed(module, path, name, one, spot)
        return none(f"what {path or module}() gives is only known when it runs")

    def passed(self, module: str, path: str, name: str, v: V, spot: Spot) -> None:
        """A value that goes into a library that is not known here."""
        if v.kind == "board" or (v.kind == "pin" and module not in _SYSTEM):
            role = {"scl": "SCL", "sda": "SDA", "tx": "TX", "rx": "RX", "mosi": "MOSI", "miso": "MISO", "sck": "SCK"}.get(name.lower(), "")
            self.pin(v, spot, role=role, about=" ".join(words(path)))
        elif v.kind == "data" and isinstance(v.data, int) and not isinstance(v.data, bool) and module not in _SYSTEM:
            said = pin_like(v.name) or (pin_like(name) if name != path else "")
            if said == "pin":
                self.pin(v, spot, about=" ".join([*words(path), *(words(name) if name != path else [])]))
            elif path[:1].isupper() and 0 <= v.data <= 48 and (said or name == path):
                why = "whether this number is a pin depends on the library"
                self.not_read.append(NotRead(text=f"{path}({v.name or v.data})", why=why, file=spot.file, line=spot.line))

    def bus(self, module: str, path: str, bus: tuple, args: list[V], named: dict[str, V], spot: Spot) -> V:
        by_place, by_name = bus
        found = [(by_place[n], a) for n, a in enumerate(args) if n < len(by_place) and by_place[n]]
        found += [(by_name[k], v) for k, v in named.items() if k in by_name]
        for role, v in found:
            self.pin(v, spot, role=role)
        if not found and module == "machine":
            why = f"{path} is made without pins, so the port of MicroPython picks them"
            self.not_read.append(NotRead(text=f"{path}(...)", why=why, file=spot.file, line=spot.line))
        return none("a bus")

    def board_bus(self, name: str, spot: Spot) -> V:
        for role in {"I2C": ["SCL", "SDA"], "SPI": ["SCK", "MOSI", "MISO"], "UART": ["TX", "RX"]}.get(name, []):
            self.pin(V("board", role), spot, role=role)
        return none("a bus")

    def rest(self) -> None:
        """Functions that nothing calls here, such as those of a timer."""
        for f in list(self.functions):
            node, home, _ = f.data
            if id(node) not in self.ran and not isinstance(node, ast.Lambda) and not node.args.args:
                self.enter(replace(f, data=(node, home, None)), [], {}, home)


def _board_name(name: str) -> tuple[str, str]:
    if m := re.fullmatch(r"(?:GP|IO|GPIO)(\d{1,2})", name):
        return m[1], "gpio"
    if m := re.fullmatch(r"P(\d)_(\d{1,2})", name):
        return f"P{m[1]}.{int(m[2]):02d}", "chip"
    if m := re.fullmatch(r"P([A-K])(\d{1,2})", name):
        return f"P{m[1]}{int(m[2])}", "chip"
    return name, "name"


def _text_name(name: str) -> tuple[str, str]:
    if m := re.fullmatch(r"(?:GP|GPIO)(\d{1,2})", name):
        return m[1], "gpio"
    if m := re.fullmatch(r"P([A-K])(\d{1,2})", name):
        return f"P{m[1]}{int(m[2])}", "chip"
    # Pin("B6") is PB6 on an STM32.
    if re.fullmatch(r"[A-K]\d{1,2}", name):
        return name, "port"
    return (name, "name") if re.fullmatch(r"[A-Za-z]\w{0,20}", name) else ("", "")


def read_python(tree: Tree, found: Program) -> None:
    files = tree.of(".py")
    run = Interpreter(tree)
    first = [n for n in files if PurePosixPath(n).name in {"main.py", "code.py"}]
    wanted = PurePosixPath(tree.path).name
    starts = [n for n in files if n == wanted] or first
    if not starts:
        used = {m[1].split(".")[0] for n in files for m in re.finditer(r"^\s*(?:from|import)\s+([\w.]+)", tree.texts[n], re.MULTILINE)}
        starts = [n for n in files if PurePosixPath(n).stem not in used] or files
    for name in [*(n for n in files if PurePosixPath(n).name == "boot.py" and n not in starts), *starts]:
        run.load(name)
    run.rest()
    circuit = run.imports & {"board", "digitalio", "busio"}
    found.kind = "circuitpython" if circuit else "python"
    sure = {(p.name, p.raw) for p in run.pins if not p.only}
    kept: dict[tuple, Seen] = {}
    for p in run.pins:
        if p.only and (p.name, p.raw) not in sure:
            run.not_read.append(NotRead(text=p.name or p.raw, why=p.only, file=p.uses[0].file, line=p.uses[0].line))
            continue
        key = (p.name, p.raw, p.file if p.name else "", p.line if p.name else 0)
        old = kept.get(key)
        if old is None:
            kept[key] = p
            continue
        if {old.way, p.way} == {"input", "output"}:
            old.way = "both"
        elif old.way == "unknown":
            old.way = p.way
        old.role = _both(old.role, p.role)
        old.weak = p.weak if old.weak == "unknown" else old.weak
        old.about += [a for a in p.about if a not in old.about]
        old.uses += [u for u in p.uses if u not in old.uses]
    for p in kept.values():
        found.pins.append(
            CodePin(
                name=p.name, raw=p.raw, numbering=p.numbering, direction=p.way if p.way != "unknown" else p.weak, role=p.role,
                about=" ".join(p.about)[:120], file=p.file, line=p.line, uses=p.uses[:12],
            )
        )  # fmt: skip
    seen: set[tuple] = set()
    for n in run.not_read:
        if (n.text, n.why, n.line) not in seen:
            seen.add((n.text, n.why, n.line))
            found.not_read.append(n)
    found.notes += list(dict.fromkeys(run.notes))
