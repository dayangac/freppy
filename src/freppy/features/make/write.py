from __future__ import annotations

import itertools

import numpy as np

from .paths import Job
from .setup import Setup

SUFFIX = {"gcode": ".nc", "rml": ".rml"}
RML_UNITS = 100


def _plain(text: str) -> str:
    """Board names are untrusted and must not end a comment early."""
    return "".join(c if c.isascii() and (c.isalnum() or c in " .,/-_") else "_" for c in text)[:60]


def gcode(job: Job, setup: Setup, title: str) -> str:
    """G-code as GRBL 1.1 reads it: millimetres, absolute, feed per minute, Z zero on the copper."""
    feed, plunge = (60 * setup.speed(n, job.tool) for n in ("feed", "plunge"))
    up = f"Z{setup.lift:.3f}"
    lines = [
        f"({_plain(title)}, {_plain(job.name)})",
        f"(tool {_plain(job.tool.name)}, {job.tool.diameter:.4f} mm)",
        "(zero: lower left corner of the job, Z zero on top of the copper)",
        "(check feed, speed and depth for your own machine)",
        "G21", "G17", "G90", "G94", "G54",
        f"G0 {up}",
        f"M3 S{round(setup.speed('spindle'))}",
        "G4 P2",
    ]  # fmt: skip
    for run in job.runs:
        points = np.round(run.points, 3) + 0.0
        x, y, z = points[0]
        lines += [f"G0 X{x:.3f} Y{y:.3f}", f"G1 Z{z:.3f} F{plunge:.0f}"]
        slow = True
        for (ax, ay, az), (bx, by, bz) in itertools.pairwise(points):
            if (ax, ay, az) == (bx, by, bz):
                continue
            down = (ax, ay) == (bx, by) and bz < az
            words = [w for w, a, b in zip(
                (f"X{bx:.3f}", f"Y{by:.3f}", f"Z{bz:.3f}"), (ax, ay, az), (bx, by, bz), strict=True
            ) if a != b]  # fmt: skip
            speed = f" F{plunge if down else feed:.0f}" if down != slow else ""
            lines.append(f"G1 {' '.join(words)}{speed}")
            slow = down
        lines.append(f"G0 {up}")
    lines += ["M5", "G0 X0.000 Y0.000", "M30"]
    return "\n".join(lines) + "\n"


def _number(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def rml(job: Job, setup: Setup) -> str:
    """RML-1 for the SRM-20: steps of 0.01 mm from the origin set in VPanel, speeds in mm/s.

    `Z` cuts at the !VZ speed, `PU` lifts to the second !PZ height and moves there.
    """
    feed, plunge = (_number(setup.speed(n, job.tool)) for n in ("feed", "plunge"))
    lift = round(setup.lift * RML_UNITS)
    out = [f"PA;PA;VS{feed};!VZ{plunge};!PZ0,{lift};!MC1;"]
    for run in job.runs:
        points = np.rint(run.points * RML_UNITS).astype(int).tolist()
        x, y, z = points[0]
        out += [f"PU{x},{y};", f"Z{x},{y},{z};"]
        now = plunge
        for (ax, ay, az), (bx, by, bz) in itertools.pairwise(points):
            if (ax, ay, az) == (bx, by, bz):
                continue
            speed = plunge if (ax, ay) == (bx, by) and bz < az else feed
            change = f"!VZ{speed};" if speed != now else ""
            out.append(f"{change}Z{bx},{by},{bz};")
            now = speed
        change = f"!VZ{plunge};" if now != plunge else ""
        out.append(f"{change}PU{points[-1][0]},{points[-1][1]};")
    out.append("!MC0;PU0,0;")
    return "\n".join(out) + "\n"


def write(job: Job, setup: Setup, title: str) -> str:
    form = setup.place.writes
    if form is None:
        raise ValueError(f"freppy writes no files for the {setup.place.title}; use mods")
    return rml(job, setup) if form == "rml" else gcode(job, setup, title)


def seconds(job: Job, setup: Setup) -> float:
    """Path lengths over speeds. Speeding up and slowing down is left out, so it takes longer."""
    feed, plunge, fast = (
        setup.speed("feed", job.tool), setup.speed("plunge", job.tool), setup.place.fast
    )  # fmt: skip
    total, at = 0.0, np.zeros(2)
    for run in job.runs:
        p = run.points
        total += float(np.hypot(*(p[0, :2] - at))) / fast + setup.lift / fast
        total += (setup.lift - p[0, 2]) / plunge
        leg = np.diff(p, axis=0)
        long = np.sqrt((leg**2).sum(axis=1))
        down = (leg[:, :2] == 0).all(axis=1) & (leg[:, 2] < 0)
        total += float((long / np.where(down, plunge, feed)).sum())
        at = p[-1, :2]
    return total
