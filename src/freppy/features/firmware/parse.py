from __future__ import annotations

from dataclasses import dataclass, field

from .tokens import Token, Unit
from .values import Scope, Var, split

_QUALS = {
    "static", "const", "constexpr", "volatile", "extern", "inline", "register", "mutable", "unsigned", "signed", "virtual",
    "explicit", "friend", "typename", "struct", "enum", "long", "short", "PROGMEM", "IRAM_ATTR", "DRAM_ATTR", "consteval", "constinit",
}  # fmt: skip
_PLAIN = {"unsigned", "signed", "long", "short"}
_SKIP = {"return", "goto", "break", "continue", "using", "delete", "throw", "case", "default", "asm", "__asm__"}
_HEAD = {"if", "while", "switch", "catch"}
SETS = {"=", "+=", "-=", "*=", "/=", "|=", "&=", "^=", "<<=", ">>=", "%="}


@dataclass
class Call:
    """`ctor`: an object of this type is made here."""

    name: str
    owner: str
    args: list[list[Token]]
    scope: Scope
    token: Token
    ctor: bool = False
    on: str = ""


@dataclass
class Parsed:
    unit: Unit
    tokens: list[Token]
    match: dict[int, int]
    at: list[Scope]
    top: Scope
    functions: dict[tuple[str, str], Scope] = field(default_factory=dict)
    classes: dict[str, Scope] = field(default_factory=dict)
    ctors: list[Call] = field(default_factory=list)
    # Tokens, by identity, that declare a name and use none.
    heads: set[int] = field(default_factory=set)
    # Tokens of the heads of loops, where the counter changes.
    loops: set[int] = field(default_factory=set)
    member_sets: list[tuple[str, str, list[Token], Scope]] = field(default_factory=list)
    alias: dict[str, str] = field(default_factory=dict)


def _pairs(tokens: list[Token]) -> dict[int, int]:
    found, open_ = {}, []
    close = {")": "(", "]": "[", "}": "{"}
    for i, t in enumerate(tokens):
        if t.kind != "op":
            continue
        if t.text in "([{":
            open_.append((t.text, i))
        elif t.text in close:
            # Branches of an open condition may hold one bracket twice.
            while open_ and open_[-1][0] != close[t.text]:
                open_.pop()
            if open_:
                found[open_.pop()[1]] = i
    return found


class Parser:
    def __init__(self, unit: Unit, tokens: list[Token]) -> None:
        top = Scope("file", unit)
        self.p = Parsed(unit, tokens, _pairs(tokens), [top] * len(tokens), top)
        self.t = tokens
        self.anon = 0

    def run(self) -> Parsed:
        self.walk(0, len(self.t), self.p.top)
        return self.p

    def is_(self, i: int, *texts: str) -> bool:
        return 0 <= i < len(self.t) and self.t[i].text in texts

    def close(self, i: int, end: int) -> int:
        return self.p.match.get(i, end)

    def end_of(self, i: int, end: int) -> int:
        """Position behind the statement that starts at `i`."""
        while i < end:
            if self.t[i].text in {"(", "[", "{"}:
                was = self.t[i].text
                i = self.close(i, end)
                if was == "{" and not self.is_(i + 1, ";", ",", ")", ".", "[", "=", "{"):
                    return i + 1
            elif self.t[i].text == ";":
                return i + 1
            i += 1
        return end

    def enter(self, start: int, end: int, scope: Scope) -> None:
        for k in range(max(0, start), min(end, len(self.t))):
            self.p.at[k] = scope

    def walk(self, i: int, end: int, scope: Scope) -> None:
        while i < end:
            step = self.statement(i, end, scope)
            i = step if step > i else i + 1

    def statement(self, i: int, end: int, scope: Scope) -> int:
        t = self.t[i]
        if t.text == "{":
            stop = self.close(i, end)
            inner = Scope("block", scope.unit, scope, owner=scope.owner)
            self.enter(i, stop + 1, inner)
            self.walk(i + 1, stop, inner)
            return stop + 1
        if t.kind != "id":
            return i + 1 if t.text in {";", "}", ":", ")"} else self.expression(i, end, scope)
        if t.text == "for" and self.is_(i + 1, "("):
            return self.loop(i, end, scope)
        if t.text in _HEAD and self.is_(i + 1, "("):
            return self.close(i + 1, end) + 1
        if t.text in {"else", "do", "try", "public", "private", "protected"}:
            return i + 1
        if t.text in _SKIP:
            return self.expression(i, end, scope)
        if t.text == "template" and self.is_(i + 1, "<"):
            return self.angle(i + 1, end)
        if t.text in {"namespace", "extern"}:
            k = i + 1
            while k < end and (self.t[k].kind in {"id", "str"} or self.t[k].text == "::"):
                if t.text == "extern" and self.t[k].kind != "str":
                    break
                k += 1
            if self.is_(k, "{"):
                self.walk(k + 1, self.close(k, end), scope)
                return self.close(k, end) + 1
        kind = self.kind_word(i, end)
        if kind is not None:
            return self.compound(i, kind, end, scope)
        return self.declaration(i, end, scope) or self.expression(i, end, scope)

    def expression(self, i: int, end: int, scope: Scope) -> int:
        stop, k = self.end_of(i, end), i
        while k < stop:
            # The body of a lambda.
            if self.t[k].text == "{" and self.is_(k - 1, ")", "]", "mutable"):
                close = self.close(k, stop)
                inner = Scope("block", scope.unit, scope, owner=scope.owner)
                self.enter(k, close + 1, inner)
                self.walk(k + 1, close, inner)
                k = close
            k += 1
        return stop

    def angle(self, i: int, end: int) -> int:
        """Behind the brackets <...> that start at `i`, or `i` if they are none."""
        depth, k = 0, i
        while k < min(end, i + 60):
            text = self.t[k].text
            if text == "<":
                depth += 1
            elif text in {">", ">>"}:
                depth -= len(text)
                if depth <= 0:
                    return k + 1
            elif text in {";", "{", "}", "&&", "||"}:
                return i
            k += 1
        return i

    def kind_word(self, i: int, end: int) -> int | None:
        """Position of class, struct or enum if a body follows."""
        k = i
        while k < end and self.t[k].text in {"typedef", "static", "const", "constexpr", "volatile"}:
            k += 1
        if not self.is_(k, "class", "struct", "union", "enum"):
            return None
        m = k + 1
        while m < end and self.t[m].text not in {"{", ";", "=", "(", ")", "}", "["}:
            m += 1
        return k if self.is_(m, "{") else None

    def compound(self, start: int, k: int, end: int, scope: Scope) -> int:
        word, m, name = self.t[k].text, k + 1, ""
        while not self.is_(m, "{"):
            if self.t[m].text == ":":
                while not self.is_(m, "{"):
                    m += 1
                break
            if self.t[m].kind == "id" and self.t[m].text not in {"class", "struct", "final"}:
                name = self.t[m].text
            m += 1
        stop = self.close(m, end)
        if word == "enum":
            self.enum(m, stop, scope, name)
            return self.after(stop + 1, end, scope, "int", self.is_(start, "typedef"))
        self.anon += not name
        name = name or f"<{self.anon}>"
        inner = Scope("class", scope.unit, scope, name, owner=(name, ""))
        self.p.classes[name] = inner
        self.enter(m, stop + 1, inner)
        self.walk(m + 1, stop, inner)
        return self.after(stop + 1, end, scope, name, self.is_(start, "typedef"))

    def after(self, i: int, end: int, scope: Scope, kind: str, typedef: bool) -> int:
        """`} name;` behind a body names the type or a variable of it."""
        if self.is_(i, ";"):
            return i + 1
        while self.is_(i, "*", "const", "__attribute__"):
            i += 1
        if i < end and self.t[i].kind == "id":
            if typedef:
                self.p.alias[self.t[i].text] = kind
                return self.end_of(i, end)
            return self.names(i, end, scope, kind)
        return i

    def enum(self, i: int, stop: int, scope: Scope, name: str) -> None:
        last: list[Token] = []
        count = 0
        for part in split(self.t[i + 1 : stop]):
            if not part or part[0].kind != "id":
                continue
            if len(part) > 2 and part[1].text == "=":
                last, count = part[2:], 0
            entry = (last, count, part[0].file, part[0].line)
            scope.enums[part[0].text] = entry
            if name:
                scope.enums[f"{name}::{part[0].text}"] = entry
            count += 1

    def type_at(self, i: int, end: int) -> tuple[str, int] | None:
        """The type that starts at `i` and the position behind it."""
        kind, k = "", i
        while k < end and self.t[k].kind == "id" and self.t[k].text in _QUALS:
            kind = "int" if self.t[k].text in _PLAIN else kind
            k += 1
        if k < end and self.t[k].kind == "id" and self.t[k].text not in _SKIP | {"new", "operator"}:
            ahead = k + 1
            if self.is_(ahead, "<"):
                ahead = self.angle(ahead, end)
            fits = ahead < end and (self.t[ahead].kind == "id" or self.t[ahead].text in {"*", "&", "::", "&&"})
            if not kind or fits:
                kind = self.t[k].text
                k = ahead
                while self.is_(k, "::") and k + 1 < end and self.t[k + 1].kind == "id":
                    kind = self.t[k + 1].text
                    k += 2
                    if self.is_(k, "<"):
                        k = self.angle(k, end)
        if not kind:
            return None
        while self.is_(k, "*", "&", "&&", "const", "volatile", "PROGMEM", "IRAM_ATTR", "ICACHE_RAM_ATTR"):
            k += 1
        return kind, k

    def declaration(self, i: int, end: int, scope: Scope) -> int | None:
        # A constructor, a destructor or a method outside of its class has no type.
        if scope.kind in {"file", "class"} and (found := self.function(i, "", end, scope)):
            return found
        got = self.type_at(i, end)
        if not got:
            return None
        kind, k = got
        if not (k < end and self.t[k].kind == "id"):
            return None
        if scope.kind in {"file", "class"} and (found := self.function(k, kind, end, scope)):
            return found
        if not self.is_(k + 1, "=", ";", "[", "{", "(", ",", ":", ")"):
            return None
        return self.names(k, end, scope, kind)

    def function(self, k: int, kind: str, end: int, scope: Scope) -> int | None:
        """A function with its body or only its prototype."""
        owner, m = scope.name if scope.kind == "class" else "", k
        if self.is_(m, "~"):
            m += 1
        while m + 2 < end and self.t[m].kind == "id" and self.t[m + 1].text == "::":
            owner, m = self.t[m].text, m + 2
            if self.is_(m, "~"):
                m += 1
        if not (m + 1 < end and self.t[m].kind == "id" and self.t[m + 1].text == "("):
            return None
        name, stop = self.t[m].text, self.close(m + 1, end)
        if not kind and name != owner:
            return None
        after = stop + 1
        while self.is_(after, "const", "override", "final", "noexcept", "volatile", "IRAM_ATTR"):
            after += 1
        lists: list[tuple[str, list[Token]]] = []
        if self.is_(after, ":") and name == owner:
            after += 1
            while after + 1 < end and self.t[after].kind == "id" and self.t[after + 1].text in {"(", "{"}:
                shut = self.close(after + 1, end)
                lists.append((self.t[after].text, self.t[after + 2 : shut]))
                self.p.heads.add(id(self.t[after]))
                after = shut + 1
                if not self.is_(after, ","):
                    break
                after += 1
        params = split(self.t[m + 2 : stop])
        if not self.is_(after, "{"):
            # `Motor left(2, 4)` is an object, `void run(int s);` a prototype.
            if kind and params and not all(self.is_param(x) for x in params):
                return None
            if self.is_(after, ";", "=") and (kind != "" or name == owner):
                self.p.heads.add(id(self.t[m]))
                self.note_defaults(owner, name, params)
                return self.end_of(after, end)
            return None
        self.p.heads.add(id(self.t[m]))
        made = Scope("func", scope.unit, scope, name, owner=(owner, name))
        if owner and scope.kind != "class":
            made.parent = self.p.classes.get(owner, scope)
        for one in params:
            text = split(one, "=")
            ids = [x for x in text[0] if x.kind == "id"] if text else []
            made.params.append(ids[-1].text if len(ids) > 1 or (ids and not kind and not owner) else "")
            made.kinds.append(next((x.text for x in ids[:-1] if x.text not in _QUALS), ""))
            made.defaults.append(text[1] if len(text) > 1 else None)
        old = self.p.functions.get((owner, name))
        if old and old.kind == "proto":
            made.defaults = [a or b for a, b in zip(made.defaults, old.defaults, strict=False)] or made.defaults
        # Two functions with one name differ in their arguments.
        key = (owner, name)
        while key in self.p.functions and self.p.functions[key].kind == "func":
            key = (key[0], key[1] + "'")
        made.owner = key
        self.p.functions[key] = made
        for field_name, tokens in lists:
            self.p.member_sets.append((owner, field_name, tokens, made))
        shut = self.close(after, end)
        self.enter(m + 1, shut + 1, made)
        self.walk(after + 1, shut, made)
        return shut + 1

    def note_defaults(self, owner: str, name: str, params: list[list[Token]]) -> None:
        if (owner, name) not in self.p.functions:
            held = Scope("proto", self.p.unit, None, name, owner=(owner, name))
            for one in params:
                text = split(one, "=")
                held.defaults.append(text[1] if len(text) > 1 else None)
            self.p.functions[owner, name] = held

    @staticmethod
    def is_param(tokens: list[Token]) -> bool:
        head = split(tokens, "=")[0] if tokens else []
        ids = [t for t in head if t.kind == "id"]
        if not head or any(t.kind in {"num", "str"} for t in head if t.text != "0"):
            return False
        if [t.text for t in head] == ["void"] or head[-1].text in {"...", "]"}:
            return True
        known = {"int", "char", "bool", "float", "double", "byte", "void", "String", "auto", "uint", "size_t", "word", "long"}
        if len(ids) == 1:
            return ids[0].text in known or ids[0].text.endswith("_t") or head[-1].text in {"*", "&"}
        return len(ids) > 1 and not any(t.text in {"+", "-", "/", "."} for t in head)

    def names(self, k: int, end: int, scope: Scope, kind: str) -> int:
        """The names of one declaration: `int a = 1, b[] = {2}, c(3);`"""
        kind = self.p.alias.get(kind, kind)
        while k < end:
            while self.is_(k, "*", "&"):
                k += 1
            if self.t[k].kind != "id":
                return self.end_of(k, end)
            name = self.t[k]
            made = Var(name.text, kind, None, name.file, name.line, only=name.only)
            self.p.heads.add(id(name))
            k += 1
            while self.is_(k, "["):
                made.array = True
                k = self.close(k, end) + 1
            while self.is_(k, "PROGMEM", "__attribute__"):
                k += 1
                if self.is_(k, "("):
                    k = self.close(k, end) + 1
            if self.is_(k, ":") and scope.kind == "class":
                k += 1
                while k < end and not self.is_(k, ";", ",", "="):
                    k += 1
            if self.is_(k, "="):
                start = k + 1
                while k < end and not self.is_(k, ";", ","):
                    if self.t[k].text in {"(", "[", "{"}:
                        k = self.close(k, end)
                    elif self.t[k].text == "<" and self.angle(k, end) > k and self.is_(self.angle(k, end), "("):
                        k = self.angle(k, end) - 1
                    k += 1
                made.init = self.t[start:k]
                self.made_by(made, scope, start)
            elif self.is_(k, "(", "{"):
                stop = self.close(k, end)
                made.init = self.t[k : stop + 1] if self.is_(k, "{") else self.t[k + 1 : stop]
                args = split(self.t[k + 1 : stop])
                self.p.heads.add(id(name))
                self.p.ctors.append(Call(kind, "", args, scope, name, True, name.text))
                k = stop + 1
            old = scope.vars.get(name.text)
            if old and (old.only or made.only):
                old.sets.append((made.init or [], scope))
                old.only = old.only or made.only
            else:
                scope.vars[name.text] = made
            if not self.is_(k, ","):
                return k + 1 if self.is_(k, ";") else max(k, 1)
            k += 1
        return end

    def made_by(self, made: Var, scope: Scope, start: int) -> None:
        """`Motor right = Motor(1, 2)` and `Motor *m = new Motor(1, 2)`."""
        init = made.init or []
        at = 1 if init and init[0].text == "new" else 0
        if len(init) > at + 1 and init[at].kind == "id" and init[at + 1].text == "(" and init[-1].text == ")":
            kind = self.p.alias.get(init[at].text, init[at].text)
            if at or kind == made.kind:
                made.kind = kind
                args = split(init[at + 2 : -1])
                self.p.heads.add(id(self.t[start + at]))
                self.p.ctors.append(Call(kind, "", args, scope, init[at], True, made.name))

    def loop(self, i: int, end: int, scope: Scope) -> int:
        stop = self.close(i + 1, end)
        inner = Scope("block", scope.unit, scope, owner=scope.owner)
        body_end = self.close(stop + 1, end) + 1 if self.is_(stop + 1, "{") else self.body_end(stop + 1, end)
        self.enter(i, body_end, inner)
        head = self.t[i + 2 : stop]
        self.p.loops |= {id(t) for t in head}
        parts = split(head, ";")
        if len(parts) == 1 and any(t.text == ":" for t in head):
            at = next(n for n, t in enumerate(head) if t.text == ":")
            ids = [t for t in head[:at] if t.kind == "id"]
            if ids:
                name = ids[-1]
                inner.vars[name.text] = Var(name.text, "auto", None, name.file, name.line, each=head[at + 1 :])
        elif len(parts) >= 2:
            self.names_of_loop(parts, inner, scope)
        if self.is_(stop + 1, "{"):
            self.walk(stop + 2, body_end - 1, inner)
        else:
            self.walk(stop + 1, body_end, inner)
        return body_end

    def body_end(self, i: int, end: int) -> int:
        """Behind one statement, which may be another head such as `if (...)`."""
        if self.is_(i, "for", "if", "while", "switch") and self.is_(i + 1, "("):
            after = self.close(i + 1, end) + 1
            i = self.close(after, end) + 1 if self.is_(after, "{") else self.body_end(after, end)
            while self.is_(i, "else"):
                i = self.close(i + 1, end) + 1 if self.is_(i + 1, "{") else self.body_end(i + 1, end)
            return i
        return self.end_of(i, end)

    def names_of_loop(self, parts: list[list[Token]], inner: Scope, outer: Scope) -> None:
        first = split(parts[0])[0] if parts[0] else []
        eq = next((n for n, t in enumerate(first) if t.text == "="), 0)
        test = parts[1]
        step = [t.text for t in parts[2]] if len(parts) > 2 else []
        if not eq or first[eq - 1].kind != "id":
            return
        name = first[eq - 1]
        made = Var(name.text, "int", first[eq + 1 :], name.file, name.line, only=name.only)
        by = 1 if "++" in step else -1 if "--" in step else 0
        if "+=" in step and step[-1].isdigit():
            by = int(step[-1])
        if len(test) > 2 and test[0].text == name.text and test[1].text in {"<", "<=", ">", ">=", "!="} and by:
            made.loop = (test[1].text, test[2:], by)
        else:
            made.wild = True
        if eq > 1:
            inner.vars[name.text] = made
            return
        # `int i; for (i = 0; ...)`: the counter belongs to this loop while it runs.
        inner.vars[name.text] = made
