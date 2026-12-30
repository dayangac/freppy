from __future__ import annotations

from dataclasses import replace

from .parse import Parsed
from .preprocess import _LEVELS, compute, number_of
from .tokens import Token
from .values import MOST_VALUES, Fail, Nothing, Obj, Ref, Scope, Val, Var, builtin, split

Atom = Val | Ref | Fail | Nothing | Obj
Bind = dict[str, tuple[list[Token], Scope, "Bind"]]
_CASTS = {
    "static_cast", "reinterpret_cast", "const_cast", "gpio_num_t", "digitalPinToInterrupt", "digitalPinToPinName", "pgm_read_byte",
    "pgm_read_byte_near", "pgm_read_word", "int", "uint8_t", "byte", "uint", "PinName", "uint32_t", "size_t", "digitalPinToGPIONumber",
}  # fmt: skip
_SHIFTS = {"BIT", "_BV", "BIT64", "bit"}
MOST_DEPTH = 30
MOST_STEPS = 400_000


def _known(atoms: list[Atom]) -> bool:
    return bool(atoms) and all(isinstance(a, Val) for a in atoms)


class Evaluator:
    """What an expression of the code can be, without running it."""

    def __init__(self, project: list[Parsed]) -> None:
        self.project = project
        self.home = {id(p.top): p for p in project}
        self.classes = {name: scope for p in project for name, scope in p.classes.items()}
        self.kept: dict[int, list[Atom]] = {}
        self.busy: set[int] = set()
        self.steps = 0

    def value(self, tokens: list[Token], scope: Scope, bind: Bind | None = None, depth: int = 0) -> list[Atom]:
        if not tokens:
            return [Fail("nothing stands there")]
        if depth > MOST_DEPTH:
            return [Fail("it is defined in a circle")]
        self.steps += 1
        if self.steps > MOST_STEPS:
            return [Fail("the program is too tangled to follow")]
        found = _Expression(self, tokens, scope, bind or {}, depth).run()
        return list(dict.fromkeys(found))[:MOST_VALUES]

    def lookup(self, name: str, scope: Scope) -> tuple[Scope, Var] | None:
        here: Scope | None = scope
        while here:
            if name in here.vars:
                return here, here.vars[name]
            if name in here.params:
                return None
            here = here.parent
        return None

    def kind_of(self, name: str, scope: Scope) -> str:
        """The type of a variable, parameter or member."""
        here: Scope | None = scope
        while here:
            if name in here.vars:
                return here.vars[name].kind
            if name in here.params:
                return here.kinds[here.params.index(name)]
            here = here.parent
        for p in self.project:
            if name in p.top.vars:
                return p.top.vars[name].kind
        return ""

    def missing(self, scope: Scope) -> str:
        found = [m[0] for m in scope.unit.missing if not m[0].startswith("<")]
        own = [m for m in dict.fromkeys(found) if "/" not in m][:3]
        return f"; not found: {', '.join(own)}" if own else ""

    def name(self, name: str, scope: Scope, bind: Bind, depth: int) -> list[Atom]:
        if name in bind:
            tokens, there, outer = bind[name]
            return self.value(tokens, there, outer, depth + 1)
        if macros := scope.unit.macros.get(name):
            return self.macro(name, macros, scope, depth)
        here: Scope | None = scope
        while here:
            if name in here.enums:
                return self.enum(name, here, depth)
            if name in here.vars:
                return self.variable(here.vars[name], here, depth)
            if name in here.params:
                return [Ref("param", here.owner, here.params.index(name))]
            here = here.parent
        for p in self.project:
            if name in p.top.vars and (p.top.vars[name].init or p.top.vars[name].sets):
                return self.variable(p.top.vars[name], p.top, depth)
        if (known := builtin(name)) is not None:
            return [known]
        return [Fail(f"{name} is not defined in the files read{self.missing(scope)}", name)]

    def macro(self, name: str, macros: list, scope: Scope, depth: int) -> list[Atom]:
        found = []
        for m in macros:
            if m.params is not None:
                return [Fail(f"{name} is a macro with arguments", name)]
            # `#define LED_BUILTIN LED_BUILTIN` only tells that it exists.
            if [t.text for t in m.body] == [name]:
                known = builtin(name)
                found.append([known] if known else [Fail(f"{name} is defined by itself", name)])
                continue
            held = self.value(m.body, scope, {}, depth + 1) if m.body else [Fail(f"{name} is empty", name)]
            found.append([self.named(a, name, m.file, m.line) for a in held])
        plain = {tuple((a.raw, a.value) if isinstance(a, Val) else a for a in f) for f in found}
        if len(plain) > 1:
            return [Fail(f"{name} depends on {macros[0].only or 'a condition'}", name)]
        return found[0]

    @staticmethod
    def named(atom: Atom, name: str, file: str, line: int, keep: bool = False) -> Atom:
        if not isinstance(atom, Val) or (keep and atom.name):
            return atom
        return replace(atom, name=name, file=file, line=line)

    def enum(self, name: str, scope: Scope, depth: int) -> list[Atom]:
        tokens, count, file, line = scope.enums[name]
        base = self.value(tokens, scope, {}, depth + 1) if tokens else [Val("0", "number", 0)]
        if not (_known(base) and base[0].value is not None):
            return [Fail(f"the value of {name} is not known", name)]
        number = base[0].value + count
        raw = base[0].raw if not count else str(number)
        return [Val(raw, base[0].numbering, number, name.rpartition("::")[2], file, line)]

    def variable(self, var: Var, scope: Scope, depth: int) -> list[Atom]:
        key = id(var)
        if key in self.busy:
            return [Fail(f"{var.name} is defined in a circle", var.name)]
        if key not in self.kept:
            self.busy.add(key)
            try:
                self.kept[key] = self.follow(var, scope, depth)
            finally:
                self.busy.discard(key)
        return self.kept[key]

    def follow(self, var: Var, scope: Scope, depth: int) -> list[Atom]:
        if var.each is not None:
            each = list(var.each)
            if each and each[0].text == "{":
                return [a for x in split(each[1:-1]) if x for a in self.value(x, scope.parent or scope, {}, depth + 1)]
            held = self.value(each, scope.parent or scope, {}, depth + 1)
            return [x for a in held for x in self.elements(a, depth)]
        if var.loop:
            return self.counter(var, scope, depth)
        if var.array or var.kind in self.classes:
            sets = [t for t, _ in var.sets if t]
            if var.only and (sets or len(var.sets) > 0):
                return [Fail(f"{var.name} depends on {var.only}", var.name)]
            tokens = tuple(var.init) if var.init else None
            return [Obj(tokens, var.kind, scope, var.name, var.array, var)]
        if scope.kind == "class" and (var.sets or var.init is None):
            return [Ref("member", (scope.name, ""), var.name)]
        if var.wild:
            return [Fail(f"{var.name} changes while the program runs", var.name)]
        ways = ([(var.init, scope)] if var.init else []) + var.sets
        ways = [w for w in ways if w[0]]
        if not ways:
            return [Fail(f"{var.name} gets no value in the files read", var.name)]
        local = scope.kind in {"block", "func"}
        found = [
            [self.named(a, var.name, var.file, var.line, keep=local) for a in self.value(t, s, {}, depth + 1)] for t, s in ways
        ]
        if len({tuple((a.raw, a.value) if isinstance(a, Val) else a for a in f) for f in found}) > 1:
            why = f"{var.name} depends on {var.only}" if var.only else f"{var.name} changes while the program runs"
            return [Fail(why, var.name)]
        return found[0]

    def counter(self, var: Var, scope: Scope, depth: int) -> list[Atom]:
        op, bound, step = var.loop
        start = self.value(var.init or [], scope, {}, depth + 1)
        stop = self.value(bound, scope, {}, depth + 1)
        if var.wild or not (_known(start) and _known(stop) and len(start) == len(stop) == 1):
            return [Fail(f"{var.name} is counted while the program runs", var.name)]
        a, b = start[0].value, stop[0].value
        if a is None or b is None:
            return [Fail(f"{var.name} is counted while the program runs", var.name)]
        out, test = [], op if op != "!=" else ("<" if step > 0 else ">")
        while compute(test, a, b) and len(out) < MOST_VALUES:
            out.append(Val(str(a), "number", a))
            a += step
        return out or [Nothing()]

    def parts(self, obj: Obj) -> list[list[Token]] | None:
        tokens = list(obj.tokens or [])
        if len(tokens) < 2 or tokens[0].text != "{":
            return None
        return [x for x in split(tokens[1:-1]) if x]

    def elements(self, atom: Atom, depth: int) -> list[Atom]:
        """Every element of an array."""
        if isinstance(atom, Ref):
            return [replace(atom, path=(*atom.path, "[]"))]
        if not isinstance(atom, Obj):
            return [atom if isinstance(atom, Fail) else Fail("it is no list")]
        if atom.var and (atom.var.wild or atom.var.fields.get("[]")):
            return [Fail(f"{atom.name} changes while the program runs", atom.name)]
        parts = self.parts(atom)
        if parts is None:
            return [Fail(f"the values of {atom.name or 'a list'} are not known", atom.name)]
        out: list[Atom] = []
        for n, part in enumerate(parts):
            out += self.element(atom, part, f"{atom.name}[{n}]", depth)
        return out

    def element(self, atom: Obj, part: list[Token], name: str, depth: int) -> list[Atom]:
        if part[0].text == "{":
            return [Obj(tuple(part), atom.kind, atom.scope, name)]
        if len(part) > 3 and part[0].text == "[" and part[2].text == "]" and part[3].text == "=":
            part = part[4:]
        line = part[0]
        return [self.named(a, name, line.file, line.line, keep=True) for a in self.value(part, atom.scope, {}, depth + 1)]

    def index(self, atom: Atom, at: list[Atom], depth: int) -> list[Atom]:
        if not isinstance(atom, Obj) or not _known(at) or any(a.value is None for a in at):
            return self.elements(atom, depth)
        whole = self.elements(atom, depth) if atom.tokens is None or self.parts(atom) is None else None
        if whole is not None:
            return whole
        if atom.var and (atom.var.wild or atom.var.fields.get("[]")):
            return self.elements(atom, depth)
        parts, out = self.parts(atom) or [], []
        for a in at:
            if 0 <= a.value < len(parts):
                out += self.element(atom, parts[a.value], f"{atom.name}[{a.value}]", depth)
        return out or [Fail(f"{atom.name} has no such element", atom.name)]

    def field(self, atom: Atom, name: str, depth: int) -> list[Atom]:
        if isinstance(atom, Ref):
            return [replace(atom, path=(*atom.path, name))]
        if not isinstance(atom, Obj):
            return [atom if isinstance(atom, Fail) else Fail(f"{name} is not known")]
        shown = f"{atom.name}.{name}" if atom.name else name
        kind = self.classes.get(atom.kind)
        if atom.var and (sets := atom.var.fields.get(name)):
            found = [self.value(t, s, {}, depth + 1) for _, t, s in sets]
            if len({tuple(f) for f in found}) > 1:
                return [Fail(f"{shown} changes while the program runs", shown)]
            first = sets[0][1][0]
            return [self.named(a, shown, first.file, first.line) for a in found[0]]
        parts = self.parts(atom)
        if parts is not None and kind and (kind.name, kind.name) not in self.functions_of(kind.name):
            for n, part in enumerate(parts):
                if part[0].text == "." and len(part) > 3:
                    if part[1].text != name:
                        continue
                    tokens = part[3:]
                elif len(part) > 2 and part[1].text == ":" and part[0].text == name:
                    tokens = part[2:]
                elif part[0].text != "." and n < len(kind.vars) and list(kind.vars)[n] == name:
                    tokens = part
                else:
                    continue
                if tokens[0].text == "{":
                    inner = kind.vars.get(name)
                    return [Obj(tuple(tokens), inner.kind if inner else "", atom.scope, shown, bool(inner and inner.array))]
                line = tokens[0]
                held = self.value(tokens, atom.scope, {}, depth + 1)
                # The name in the list says more than the field.
                return [self.named(a, shown, line.file, line.line, keep=True) for a in held]
        if kind and name in kind.vars:
            return self.variable(kind.vars[name], kind, depth)
        return [Fail(f"{shown} is not known", shown)]

    def functions_of(self, name: str) -> set[tuple[str, str]]:
        return {k for p in self.project for k in p.functions if k == (name, name)}


class _Expression:
    def __init__(self, owner: Evaluator, tokens: list[Token], scope: Scope, bind: Bind, depth: int) -> None:
        self.e, self.t, self.scope, self.bind, self.depth, self.at = owner, tokens, scope, bind, depth, 0

    def peek(self, ahead: int = 0) -> str:
        return self.t[self.at + ahead].text if self.at + ahead < len(self.t) else ""

    def run(self) -> list[Atom]:
        found = self.level(0)
        if self.peek() == "?":
            self.at += 1
            depth, start = 0, self.at
            while self.at < len(self.t):
                text = self.peek()
                depth += (text in {"(", "[", "{", "?"}) - (text in {")", "]", "}"})
                if text == ":":
                    if not depth:
                        break
                    depth -= 1
                self.at += 1
            yes, no = self.t[start : self.at], self.t[self.at + 1 :]
            return [x for part in (yes, no) for x in self.e.value(part, self.scope, self.bind, self.depth + 1)]
        if self.at < len(self.t):
            return [Fail("it is computed while the program runs")]
        return found

    def level(self, n: int) -> list[Atom]:
        if n == len(_LEVELS):
            return self.single()
        left = self.level(n + 1)
        while self.peek() in _LEVELS[n]:
            op = self.peek()
            self.at += 1
            right = self.level(n + 1)
            left = self.join(op, left, right)
        return left

    def join(self, op: str, left: list[Atom], right: list[Atom]) -> list[Atom]:
        for a in [*left, *right]:
            if isinstance(a, Fail):
                return [a]
        out: list[Atom] = []
        for a in left:
            for b in right:
                if not (isinstance(a, Val) and isinstance(b, Val)) or a.value is None or b.value is None:
                    return [Fail("it is computed while the program runs")]
                if "port" in {a.numbering, b.numbering} and op in {"+", "-", "*", "/"}:
                    return [Fail("it is computed from the name of a port")]
                if (value := compute(op, a.value, b.value)) is None:
                    return [Fail("it is computed while the program runs")]
                kind = "gpio" if "gpio" in {a.numbering, b.numbering} else "number"
                out.append(Val(str(value), kind, value))
        return out[:MOST_VALUES]

    def single(self) -> list[Atom]:
        text = self.peek()
        if text in {"-", "+", "~", "!"}:
            self.at += 1
            held = self.single()
            if not _known(held) or any(a.value is None for a in held):
                return held if any(isinstance(a, Fail) for a in held) else [Fail("it is computed while the program runs")]
            turn = {"-": lambda v: -v, "+": lambda v: v, "~": lambda v: ~v, "!": lambda v: int(not v)}[text]
            return [Val(str(turn(a.value)), a.numbering, turn(a.value)) for a in held]
        if text in {"&", "*"}:
            self.at += 1
            return self.single()
        found = self.primary()
        while self.peek() in {"[", ".", "->"}:
            if self.peek() == "[":
                stop = self.shut()
                at = self.e.value(self.t[self.at + 1 : stop], self.scope, self.bind, self.depth + 1)
                self.at = stop + 1
                found = [x for a in found for x in self.e.index(a, at, self.depth)]
            else:
                name = self.peek(1)
                self.at += 2
                if self.peek() == "(":
                    return [Fail(f"what {name}() gives is only known when it runs")]
                found = [x for a in found for x in self.e.field(a, name, self.depth)]
        return found

    def shut(self) -> int:
        """Position of the bracket that closes the one at `at`."""
        depth = 0
        for k in range(self.at, len(self.t)):
            depth += (self.t[k].text in {"(", "[", "{"}) - (self.t[k].text in {")", "]", "}"})
            if not depth:
                return k
        return len(self.t)

    def primary(self) -> list[Atom]:
        if self.at >= len(self.t):
            return [Fail("nothing stands there")]
        t = self.t[self.at]
        if t.kind == "num":
            self.at += 1
            number = number_of(t.text)
            return [Fail(f"{t.text} is no whole number") if number is None else Val(str(number), "number", number)]
        if t.kind == "str":
            self.at += 1
            return [Fail(f"{t.text[:20]} is a text")]
        if t.text in {"(", "{"}:
            stop = self.shut()
            inside, self.at = self.t[self.at + 1 : stop], stop + 1
            if t.text == "{":
                return self.e.value(inside, self.scope, self.bind, self.depth + 1) if len(split(inside)) == 1 else [Fail("it is a list")]
            more = self.at < len(self.t) and (self.t[self.at].kind in {"id", "num"} or self.peek() in {"(", "{"})
            if more and inside and all(x.kind == "id" or x.text in {"*", "::"} for x in inside):
                return self.single()
            return self.e.value(inside, self.scope, self.bind, self.depth + 1)
        if t.kind != "id":
            self.at = len(self.t)
            return [Fail("it is computed while the program runs")]
        self.at += 1
        name = t.text
        if name == "this" and self.peek() == "->":
            self.at += 1
            return self.primary()
        while self.peek() == "::" and self.at + 1 < len(self.t):
            inner = self.peek(1)
            whole = f"{name}::{inner}"
            self.at += 2
            here: Scope | None = self.scope
            while here:
                if whole in here.enums:
                    return self.e.enum(whole, here, self.depth)
                here = here.parent
            if (kind := self.e.classes.get(name)) and inner in kind.vars:
                return self.e.variable(kind.vars[inner], kind, self.depth)
            name = inner
        if self.peek() == "<" and name.endswith("_cast"):
            while self.peek() not in {">", ""}:
                self.at += 1
            self.at += 1
        if self.peek() in {"(", "{"}:
            return self.called(name)
        if name == "sizeof":
            return [Fail("a size is no pin")]
        return self.e.name(name, self.scope, self.bind, self.depth)

    def called(self, name: str) -> list[Atom]:
        stop = self.shut()
        inside, self.at = self.t[self.at + 1 : stop], stop + 1
        args = split(inside)
        if name == "sizeof":
            return self.size(inside)
        if name in _CASTS or name.endswith("_t"):
            return self.e.value(inside, self.scope, self.bind, self.depth + 1)
        if name in _SHIFTS:
            return self.join("<<", [Val("1", "number", 1)], self.e.value(inside, self.scope, self.bind, self.depth + 1))
        macros = self.scope.unit.macros.get(name, [])
        if len(macros) == 1 and macros[0].params is not None and len(macros[0].params) == len(args):
            bound = {p: (a, self.scope, self.bind) for p, a in zip(macros[0].params, args, strict=True)}
            return self.e.value(macros[0].body, self.scope, bound, self.depth + 1)
        return [Fail(f"what {name}() gives is only known when it runs", name)]

    def size(self, inside: list[Token]) -> list[Atom]:
        """sizeof(a) / sizeof(a[0]) is the length of a list."""
        rest = [t.text for t in self.t[self.at :]]
        held = self.e.value(inside, self.scope, self.bind, self.depth + 1)
        if len(held) == 1 and isinstance(held[0], Obj) and (parts := self.e.parts(held[0])) is not None and rest[:3] == ["/", "sizeof", "("]:
            self.at += 2
            self.at = self.shut() + 1
            return [Val(str(len(parts)), "number", len(parts))]
        return [Fail("a size is no pin")]
