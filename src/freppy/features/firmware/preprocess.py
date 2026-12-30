from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .files import SKETCH, SOURCE, Tree
from .tokens import Macro, Token, Unit, lines_of, tokens_of

# Names that a compiler, a core or a framework sets, so that their absence here says nothing.
_FOREIGN = re.compile(
    r"_|ARDUINO|ESP|STM32|CONFIG_|SOC_|PICO|USE_HAL|HAL_|AVR|NRF|CORE_|TEENSY|SAMD|LED_BUILTIN|SERIAL_|F_CPU|PIN_|NUM_|USB|"
    r"BOARD_HAS|MBED|RP2|BUILTIN|WIN|LINUX|UNIT_TEST|PLATFORMIO|TARGET_|DEVICE_|(?:SDA|SCL|MOSI|MISO|SCK|SS|TX|RX|A\d+|D\d+|P[A-K]\d+)$"
)
MOST_DEPTH, MOST_TOKENS = 40, 400_000


@dataclass
class Flags:
    """Macros that the project or the chip sets. `closed`: no other of its own can exist."""

    given: dict[str, str] = field(default_factory=dict)
    absent: set[str] = field(default_factory=set)
    closed: bool = True
    config: bool = False
    # Asked for names that belong to a chip or a core: True, False or None.
    of_chip: Callable[[str], bool | None] = lambda name: None


@dataclass
class _Frame:
    now: bool | None
    # True: an earlier branch was surely taken. None: perhaps.
    before: bool | None
    text: str


class Preprocessor:
    def __init__(self, tree: Tree, flags: Flags) -> None:
        self.tree, self.flags = tree, flags
        self.lines = {}
        self.unit = Unit("")
        self.count = 0

    def run(self, name: str, more: list[str]) -> Unit:
        """`more` are the other sketches of the same folder, which are one file to the compiler."""
        self.unit = Unit(name)
        for key, value in self.flags.given.items():
            body = tokens_of(value, "build flags", 0)
            self.unit.macros[key] = [Macro(key, None, body, "build flags", 0)]
        for one in [name, *more]:
            self.file(one, [], 0)
        return self.unit

    def file(self, name: str, outer: list[_Frame], depth: int) -> None:
        if name in self.unit.includes or depth > MOST_DEPTH:
            return
        self.unit.includes.add(name)
        if name not in self.lines:
            self.lines[name] = lines_of(self.tree.texts[name])
        lines, said = self.lines[name]
        self.unit.said |= {(name, at): text for at, text in said.items()}
        frames: list[_Frame] = []
        for at, (number, line) in enumerate(lines):
            text = line.strip()
            if text.startswith("#"):
                self.directive(name, number, text[1:].strip(), frames, outer, lines, at, depth)
                continue
            if not text or not self.on(frames):
                continue
            made = tokens_of(line, name, number, self.only(outer + frames))
            self.count += len(made)
            if self.count > MOST_TOKENS:
                raise ValueError("the code is too long to be read")
            self.unit.tokens += made

    @staticmethod
    def on(frames: list[_Frame]) -> bool:
        return all(f.now is not False for f in frames)

    @staticmethod
    def only(frames: list[_Frame]) -> str:
        return next((f.text for f in frames if f.now is None), "")

    def directive(self, name, number, text, frames, outer, lines, at, depth) -> None:
        found = re.match(r"([a-z]+)\s*(.*)", text, re.DOTALL)
        if not found:
            return
        word, rest = found[1], found[2].strip()
        if word in {"if", "ifdef", "ifndef"}:
            now = False if not self.on(frames) else self.test(word, rest, name, lines, at)
            frames.append(_Frame(now, now, f"#{word} {rest}"[:80]))
            return
        if word in {"elif", "else", "elifdef", "elifndef"} and frames:
            top = frames[-1]
            outside = self.on(frames[:-1])
            here = True if word == "else" else self.test(word[2:], rest, name, lines, at)
            if not outside or top.before is True or here is False:
                now = False
            else:
                now = None if top.before is None else here
            before = True if top.before is True or now is True else None if None in (top.before, now) else False
            if top.before is None and here is True:
                before = True
            text = top.text if word == "else" else f"#{word} {rest}"[:80]
            frames[-1] = _Frame(now, before, text)
            return
        if word == "endif":
            if frames:
                frames.pop()
            return
        if not self.on(frames):
            return
        only = self.only(outer + frames)
        if word == "define":
            self.define(name, number, rest, only)
        elif word == "undef":
            if not only:
                self.unit.macros.pop(rest.split()[0] if rest else "", None)
        elif word == "include" and (m := re.match(r'["<]([^">]+)[">]', rest)):
            there = self.find(name, m[1])
            if there:
                self.file(there, outer + frames, depth + 1)
            else:
                self.unit.missing.append((m[1], name, number))

    def find(self, here: str, wanted: str) -> str | None:
        texts, folder = self.tree.texts, PurePosixPath(here).parent
        near = _tidy(folder / wanted)
        if near in texts:
            return near
        for top in ("", "include", "src", "main", "Core/Inc", "Inc"):
            if (path := _tidy(PurePosixPath(top) / wanted)) in texts:
                return path
        ends = [n for n in texts if n.endswith("/" + wanted.lstrip("./"))]
        return ends[0] if len(ends) == 1 else None

    def define(self, name: str, number: int, rest: str, only: str) -> None:
        m = re.match(r"([A-Za-z_]\w*)(\(([^)]*)\))?\s*(.*)", rest, re.DOTALL)
        if not m:
            return
        params = [p.strip() for p in m[3].split(",") if p.strip()] if m[2] else None
        made = Macro(m[1], params, tokens_of(m[4], name, number, only), name, number, only)
        old = self.unit.macros.get(m[1], [])
        # Without a condition the last one counts.
        self.unit.macros[m[1]] = [*old, made] if only else [made]

    def test(self, word: str, rest: str, name: str, lines: list, at: int) -> bool | None:
        if word in {"ifdef", "ifndef", "def", "ndef"}:
            key = rest.split()[0] if rest.split() else ""
            known = self.defined(key)
            if word in {"ifdef", "def"} or known is not None:
                return known if word in {"ifdef", "def"} or known is None else not known
            # Sets a value only if nothing else did: `#ifndef X` and then `#define X`.
            after = next((t.strip() for _, t in lines[at + 1 :] if t.strip()), "")
            return True if re.match(rf"#\s*define\s+{re.escape(key)}\b", after) else None
        found = _Test(self, tokens_of(rest, name, 0)).run()
        return None if found is None else bool(found)

    def defined(self, key: str) -> bool | None:
        if found := self.unit.macros.get(key):
            return None if all(m.only for m in found) else True
        if key in self.flags.absent:
            return False
        if (known := self.flags.of_chip(key)) is not None:
            return known
        if key.startswith("CONFIG_") and self.flags.config:
            return False
        if self.flags.closed and not _FOREIGN.match(key):
            return False
        return None


def _tidy(path: PurePosixPath) -> str:
    out: list[str] = []
    for part in path.parts:
        if part == "..":
            if not out:
                return ""
            out.pop()
        elif part != ".":
            out.append(part)
    return "/".join(out)


def number_of(text: str) -> int | None:
    text = re.sub(r"[uUlL]+$", "", text.replace("'", ""))
    try:
        if re.fullmatch(r"0[0-7]+", text):
            return int(text, 8)
        return int(text, 0)
    except ValueError:
        return None


_LEVELS = [["||"], ["&&"], ["|"], ["^"], ["&"], ["==", "!="], ["<", ">", "<=", ">="], ["<<", ">>"], ["+", "-"], ["*", "/", "%"]]


def compute(op: str, a: int, b: int) -> int | None:
    if op in {"<<", ">>"} and not 0 <= b < 64 or op in {"/", "%"} and b == 0:
        return None
    return int(
        {
            "|": lambda: a | b, "^": lambda: a ^ b, "&": lambda: a & b, "==": lambda: a == b,
            "!=": lambda: a != b, "<": lambda: a < b, ">": lambda: a > b, "<=": lambda: a <= b,
            ">=": lambda: a >= b, "<<": lambda: a << b, ">>": lambda: a >> b, "+": lambda: a + b,
            "-": lambda: a - b, "*": lambda: a * b, "/": lambda: abs(a) // abs(b) * (1 if a * b >= 0 else -1),
            "%": lambda: abs(a) % abs(b) * (1 if a >= 0 else -1),
        }[op]()
    )  # fmt: skip


class _Test:
    """The value of a condition, or None if something in it is not known."""

    def __init__(self, owner: Preprocessor, tokens: list[Token], depth: int = 0) -> None:
        self.owner, self.tokens, self.at, self.depth = owner, tokens, 0, depth

    def peek(self) -> str:
        return self.tokens[self.at].text if self.at < len(self.tokens) else ""

    def take(self) -> str:
        self.at += 1
        return self.tokens[self.at - 1].text if self.at <= len(self.tokens) else ""

    def run(self) -> int | None:
        if len(self.tokens) > 400:
            return None
        return self.level(0)

    def level(self, n: int) -> int | None:
        if n == len(_LEVELS):
            return self.single()
        left = self.level(n + 1)
        while self.peek() in _LEVELS[n]:
            op, right = self.take(), self.level(n + 1)
            if op == "||":
                left = 1 if left or right else None if None in (left, right) else 0
            elif op == "&&":
                left = 0 if 0 in (left, right) else None if None in (left, right) else 1
            else:
                left = None if left is None or right is None else compute(op, left, right)
        return left

    def single(self) -> int | None:
        text = self.take()
        if text == "!":
            found = self.single()
            return None if found is None else int(not found)
        if text == "-":
            found = self.single()
            return None if found is None else -found
        if text == "(":
            found = self.level(0)
            self.take()
            return found
        if text in {"defined", "__has_include"}:
            if self.peek() == "(":
                self.take()
                key = self.take()
                while self.peek() not in {")", ""}:
                    self.take()
                self.take()
            else:
                key = self.take()
            known = self.owner.defined(key) if text == "defined" else None
            return None if known is None else int(known)
        if text[:1].isdigit():
            return number_of(text)
        if re.match(r"[A-Za-z_]", text):
            if self.peek() == "(":
                depth = 0
                while self.at < len(self.tokens):
                    depth += {"(": 1, ")": -1}.get(self.take(), 0)
                    if not depth:
                        break
                return None
            if text in {"true", "false"}:
                return int(text == "true")
            found = self.owner.unit.macros.get(text)
            if found and len(found) == 1 and not found[0].only and self.depth < 20:
                return _Test(self.owner, found[0].body, self.depth + 1).run() if found[0].body else None
            known = self.owner.defined(text)
            return 0 if known is False else None
        return None


def flags_of(tree: Tree) -> tuple[Flags, str, str, list[str]]:
    """Flags, board and chip that the project files state, and what stays open."""
    flags, board, chip, notes = Flags(), "", "", []
    for name, text in tree.texts.items():
        last = PurePosixPath(name).name
        if last == "platformio.ini":
            board, chip = _platformio(text, flags, notes)
        elif last in {"sdkconfig", "sdkconfig.defaults"}:
            flags.config = flags.config or last == "sdkconfig"
            for m in re.finditer(r"^(CONFIG_\w+)=(.*)$", text, re.MULTILINE):
                if last == "sdkconfig" or m[1] not in flags.given:
                    value = m[2].strip()
                    flags.given[m[1]] = "1" if value == "y" else value
            if m := re.search(r'^CONFIG_IDF_TARGET="(\w+)"', text, re.MULTILINE):
                chip = m[1]
        elif last == "CMakeLists.txt":
            if re.search(r"definitions|-D", text):
                flags.closed = False
            if m := re.search(r"PICO_BOARD\s+\"?(\w+)", text):
                board = m[1]
    return flags, board, chip, notes


def _platformio(text: str, flags: Flags, notes: list[str]) -> tuple[str, str]:
    sections: dict[str, dict[str, str]] = {}
    here: dict[str, str] = {}
    key = ""
    for line in text.split("\n"):
        line = re.sub(r"(?:^|\s)[;#].*", "", line).rstrip()
        if m := re.match(r"\[([^\]]+)\]", line):
            here, key = sections.setdefault(m[1].strip(), {}), ""
        elif line[:1].isspace() and key:
            here[key] += " " + line.strip()
        elif m := re.match(r"([\w.]+)\s*=\s*(.*)", line):
            key = m[1]
            here[key] = m[2]
    base = sections.get("env", {})
    names = [n for n in sections if n.startswith("env:")]
    first = re.split(r"[,\s]+", sections.get("platformio", {}).get("default_envs", "").strip())
    chosen = [f"env:{n}" for n in first if f"env:{n}" in names] or names
    envs = [base | sections[n] for n in chosen] or [base]
    each = [_defines(e.get("build_flags", ""), sections) for e in envs]
    for key in {k for found, _ in each for k in found}:
        values = {found.get(key) for found, _ in each}
        if len(values) == 1:
            flags.given[key] = values.pop() or ""
        else:
            flags.closed = False
            notes.append(f"{key} differs between the environments of platformio.ini")
    if not all(whole for _, whole in each):
        flags.closed = False
    differ = {k for found, _ in each for k in found} - set(flags.given)
    if differ:
        flags.of_chip = lambda name: None
    boards = {e.get("board", "").strip() for e in envs} - {""}
    return (boards.pop() if len(boards) == 1 else ""), ""


def _defines(text: str, sections: dict) -> tuple[dict[str, str], bool]:
    whole = True

    def other(m: re.Match[str]) -> str:
        nonlocal whole
        section, _, key = m[1].rpartition(".")
        if section in sections and key in sections[section]:
            return sections[section][key]
        whole = False
        return ""

    text = re.sub(r"\$\{([^}]+)\}", other, text)
    found = {}
    for m in re.finditer(r"""-D\s*(?:'([^']*)'|"([^"]*)"|(\S+))""", text):
        key, given, value = (m[1] or m[2] or m[3]).partition("=")
        found[key.strip()] = value.strip().strip("\"'\\") if given else "1"
    return found, whole


def units_of(tree: Tree, flags: Flags) -> list[Unit]:
    sketches = tree.of(*SKETCH)
    others = tree.of(*(SOURCE - SKETCH))
    found = []
    maker = Preprocessor(tree, flags)
    if sketches:
        folder = PurePosixPath(sketches[0]).parent.name or PurePosixPath(tree.path).name
        # The compiler puts the sketch with the name of the folder first.
        order = sorted(sketches, key=lambda n: (PurePosixPath(n).stem != folder, n))
        found.append(maker.run(order[0], order[1:]))
    found += [maker.run(name, []) for name in others]
    if not found:
        found = [maker.run(name, []) for name in tree.of(".h", ".hh", ".hpp", ".hxx")]
    return found
