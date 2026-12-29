from __future__ import annotations

import json
import logging
import sys

MAX_GLYPHS = 30_000
MAX_DEPTH = 4
_START = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mul(a: tuple, b: tuple) -> tuple:
    return (
        a[0] * b[0] + a[1] * b[2],
        a[0] * b[1] + a[1] * b[3],
        a[2] * b[0] + a[3] * b[2],
        a[2] * b[1] + a[3] * b[3],
        a[4] * b[0] + a[5] * b[2] + b[4],
        a[4] * b[1] + a[5] * b[3] + b[5],
    )


class _Reader:
    """Follows the text operators of a page and notes where each character is drawn."""

    def __init__(self) -> None:
        self.found: list[list] = []
        self.fonts: dict[int, object] = {}

    def run(self, stream, resources, pdf, ctm: tuple, depth: int = 0) -> None:
        from pypdf.generic import ContentStream

        fonts = _get(resources, "/Font")
        forms = _get(resources, "/XObject")
        state = {"Tc": 0.0, "Tw": 0.0, "Tz": 1.0, "TL": 0.0, "Ts": 0.0, "font": None, "size": 0.0}
        stack: list[tuple] = []
        tm = line = _START
        for args, op in ContentStream(stream, pdf).operations:
            if op == b"q":
                stack.append((ctm, dict(state)))
            elif op == b"Q" and stack:
                ctm, state = stack.pop()
            elif op == b"cm":
                ctm = _mul(tuple(map(float, args)), ctm)
            elif op == b"BT":
                tm = line = _START
            elif op == b"Tm":
                tm = line = tuple(map(float, args))
            elif op in (b"Td", b"TD"):
                if op == b"TD":
                    state["TL"] = -float(args[1])
                tm = line = _mul((1, 0, 0, 1, float(args[0]), float(args[1])), line)
            elif op == b"T*":
                tm = line = _mul((1, 0, 0, 1, 0, -state["TL"]), line)
            elif op == b"Tf":
                state["font"], state["size"] = self.font(fonts, args[0]), float(args[1])
            elif op == b"Tz":
                state["Tz"] = float(args[0]) / 100
            elif op in (b"Tc", b"Tw", b"TL", b"Ts"):
                state[op.decode()] = float(args[0])
            elif op in (b"Tj", b"TJ", b"'", b'"'):
                if op == b'"':
                    state["Tw"], state["Tc"] = float(args[0]), float(args[1])
                if op in (b"'", b'"'):
                    tm = line = _mul((1, 0, 0, 1, 0, -state["TL"]), line)
                tm = self.show(args[0] if op == b"TJ" else [args[-1]], tm, ctm, state)
            elif op == b"Do" and depth < MAX_DEPTH and args and args[0] in forms:
                form = forms[args[0]].get_object()
                if form.get("/Subtype") == "/Form":
                    inner = tuple(map(float, form.get("/Matrix", _START)))
                    own = form.get("/Resources", resources)
                    self.run(form, own, pdf, _mul(inner, ctm), depth + 1)

    def font(self, fonts, name):
        from pypdf.generic._font import Font

        resource = fonts[name].get_object()
        if id(resource) not in self.fonts:
            self.fonts[id(resource)] = Font.from_font_resource(resource)
        return self.fonts[id(resource)]

    def show(self, items, tm: tuple, ctm: tuple, state: dict) -> tuple:
        font, size, wide = state["font"], state["size"], state["Tz"]
        for item in items:
            if isinstance(item, (int, float)):
                tm = _mul((1, 0, 0, 1, -float(item) / 1000 * size * wide, 0), tm)
                continue
            raw = item if isinstance(item, bytes) else item.original_bytes
            for code in font.decode(raw):
                text = "".join(font.get_unicode_characters(code))
                width = font.get_advance(code, font_size=size, horizontal_scaling=wide) / 1000
                step = width + (state["Tc"] + (state["Tw"] if code == " " else 0)) * wide
                at = _mul((1, 0, 0, 1, 0, state["Ts"]), _mul(tm, ctm))
                scale = abs(at[0] * at[3] - at[1] * at[2]) ** 0.5
                end = (at[4] + width * at[0], at[5] + width * at[1])
                if text.strip():
                    if len(self.found) >= MAX_GLYPHS:
                        raise ValueError("too many characters")
                    spot = [round(v, 2) for v in (at[4], at[5], *end, abs(size) * scale)]
                    self.found.append([text, *spot])
                tm = _mul((1, 0, 0, 1, step, 0), tm)
        return tm


def _get(resources, key: str):
    found = resources.get_object().get(key) if resources is not None else None
    return found.get_object() if found is not None else {}


# Run as a child process, so a hostile or huge PDF can be killed.
def main(path: str, numbers: list[int]) -> None:
    from pypdf import PdfReader

    logging.disable(logging.CRITICAL)
    pdf = PdfReader(path)
    if pdf.is_encrypted:
        pdf.decrypt("")
    for number in numbers:
        page, reader = pdf.pages[number - 1], _Reader()
        try:
            reader.run(page.get_contents(), page.get("/Resources"), pdf, _START)
        except Exception:  # noqa: BLE001
            # Half a page could hide a second drawing, so it counts as unread.
            reader.found = []
        print(json.dumps([number, reader.found]), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], [int(n) for n in sys.argv[2:]])
