"""Pictures made by KiCad and librsvg, which share no code with freppy."""

import re
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

import numpy as np

from freppy.ingest import run_kicad_cli

RSVG = shutil.which("rsvg-convert")


def read_png(data: bytes):
    """Pixels as (h, w, channels) and the pHYs values, for depths 1 and 8."""
    at, idat, phys = 8, b"", None
    while at < len(data):
        (size,), name = struct.unpack(">I", data[at : at + 4]), data[at + 4 : at + 8]
        body = data[at + 8 : at + 8 + size]
        assert struct.unpack(">I", data[at + 8 + size : at + 12 + size])[0] == zlib.crc32(
            name + body
        )
        if name == b"IHDR":
            wide, high, depth, colour = struct.unpack(">IIBB", body[:10])
        elif name == b"pHYs":
            phys = struct.unpack(">IIB", body)
        elif name == b"IDAT":
            idat += body
        at += 12 + size
    raw = np.frombuffer(zlib.decompress(idat), np.uint8)
    each = {0: 1, 2: 3, 6: 4}[colour]
    line = (wide * each * depth + 7) // 8
    raw = raw.reshape(high, line + 1)
    kinds, rows = raw[:, 0], raw[:, 1:].copy()
    before = np.zeros(line, np.uint8)
    for r in range(high):
        row = rows[r]
        if kinds[r] == 1:
            for k in range(each):
                row[k::each] = np.cumsum(row[k::each], dtype=np.uint8)
        elif kinds[r] == 2:
            row += before
        elif kinds[r] in (3, 4):
            values, up = row.tolist(), before.tolist()
            for i in range(line):
                a = values[i - each] if i >= each else 0
                b, c = up[i], up[i - each] if i >= each else 0
                if kinds[r] == 3:
                    guess = (a + b) // 2
                else:
                    p = a + b - c
                    d = abs(p - a), abs(p - b), abs(p - c)
                    guess = a if d[0] <= d[1] and d[0] <= d[2] else b if d[1] <= d[2] else c
                values[i] = (values[i] + guess) & 255
            row[:] = values
        before = row
    if depth == 1:
        return np.unpackbits(rows, axis=1)[:, :wide, None] * 255, phys
    return rows.reshape(high, wide, each), phys


def kicad_mask(board: Path, layer: str, x0, y0, step, wide, high) -> np.ndarray:
    """Copper of `layer` on a grid of cells, (x0, y0) is the outer corner in board millimetres."""
    with tempfile.TemporaryDirectory() as tmp:
        svg, out = Path(tmp) / "k.svg", Path(tmp) / "k.png"
        run_kicad_cli(
            ["pcb", "export", "svg", "--layers", layer, "--black-and-white",
             "--exclude-drawing-sheet", "--page-size-mode", "0", "--mode-single",
             "--drill-shape-opt", "0"], board, svg,
        )  # fmt: skip
        box = f"{x0:.6f} {y0:.6f} {wide * step:.6f} {high * step:.6f}"
        text = re.sub(
            r'width="[\d.]+mm" height="[\d.]+mm" viewBox="[^"]+"',
            f'width="{wide}px" height="{high}px" viewBox="{box}"', svg.read_text(), count=1,
        )  # fmt: skip
        assert box in text
        svg.write_text(text)
        subprocess.run([RSVG, "-o", out, svg], check=True)
        pixels, _ = read_png(out.read_bytes())
    assert pixels.shape[:2] == (high, wide)
    return pixels[..., -1] >= 128


def drawn_cut(lines, width: float, size, step: float) -> np.ndarray:
    """What a round tool removes, drawn by librsvg as wide lines. Rows go up as on the machine."""
    wide, high = size
    with tempfile.TemporaryDirectory() as tmp:
        svg, out = Path(tmp) / "c.svg", Path(tmp) / "c.png"
        paths = "".join(
            f'<polyline points="{" ".join(f"{x:.4f},{y:.4f}" for x, y in line)}"/>'
            for line in lines
        )
        svg.write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{wide}px" height="{high}px" '
            f'viewBox="0 0 {wide * step:.6f} {high * step:.6f}"><g fill="none" stroke="#000" '
            f'stroke-width="{width:.5f}" stroke-linecap="round" stroke-linejoin="round">'
            f"{paths}</g></svg>"
        )
        subprocess.run([RSVG, "--unlimited", "-o", out, svg], check=True)
        pixels, _ = read_png(out.read_bytes())
    return pixels[..., -1] >= 128


def cut_lines(text: str):
    """Lines cut below the surface, read from G-code or RML with nothing but regular expressions."""
    lines, now = [], None
    if text.startswith("PA;"):
        for part in re.findall(r"(?<!!P)(PU|Z)(-?\d+),(-?\d+)(?:,(-?\d+))?", text):
            x, y = int(part[1]) / 100, int(part[2]) / 100
            if part[0] == "PU":
                now = None
            elif int(part[3]) < 0:
                if now is None:
                    now = []
                    lines.append(now)
                now.append((x, y))
        return lines
    at = {"X": 0.0, "Y": 0.0, "Z": 1.0}
    for line in text.splitlines():
        if not re.match(r"G[01] ", line):
            continue
        at |= {k: float(v) for k, v in re.findall(r"([XYZ])(-?[\d.]+)", line)}
        if at["Z"] < 0:
            if now is None:
                now = []
                lines.append(now)
            now.append((at["X"], at["Y"]))
        else:
            now = None
    return lines


def kicad_holes(board: Path) -> list[tuple[float, float, float, float, float]]:
    """Diameter, start and end of each hole or slot from KiCad's own drill files, y down."""
    found = []
    with tempfile.TemporaryDirectory() as tmp:
        run_kicad_cli(
            ["pcb", "export", "drill", "--format", "excellon", "--excellon-units", "mm",
             "--drill-origin", "absolute", "--excellon-zeros-format", "decimal"], board, f"{tmp}/",
        )  # fmt: skip
        for path in Path(tmp).glob("*.drl"):
            sizes, size = {}, 0.0
            for line in path.read_text().splitlines():
                if m := re.fullmatch(r"T(\d+)C([\d.]+)", line):
                    sizes[m[1]] = float(m[2])
                elif m := re.fullmatch(r"T(\d+)", line):
                    size = sizes.get(m[1], 0.0)
                elif m := re.fullmatch(r"X([-\d.]+)Y([-\d.]+)(?:G85X([-\d.]+)Y([-\d.]+))?", line):
                    x, y = float(m[1]), -float(m[2])
                    found.append((size, x, y, float(m[3] or x), -float(m[4] or -y)))
    return found


def discs(holes, x0, y0, step, wide, high) -> np.ndarray:
    out = np.zeros((high, wide), bool)
    x = x0 + (np.arange(wide) + 0.5) * step
    y = y0 + (np.arange(high) + 0.5) * step
    for size, ax, ay, bx, by in holes:
        long = max((bx - ax) ** 2 + (by - ay) ** 2, 1e-12)
        k = np.clip(((x[None] - ax) * (bx - ax) + (y[:, None] - ay) * (by - ay)) / long, 0, 1)
        out |= np.hypot(x[None] - ax - k * (bx - ax), y[:, None] - ay - k * (by - ay)) <= size / 2
    return out


def shrunk(mask: np.ndarray, by: int = 1) -> np.ndarray:
    for _ in range(by):
        inner = mask.copy()
        inner[1:] &= mask[:-1]
        inner[:-1] &= mask[1:]
        inner[:, 1:] &= mask[:, :-1]
        inner[:, :-1] &= mask[:, 1:]
        mask = inner
    return mask
