from __future__ import annotations

from .model import Open, Pin, Report, Shut


def _pin(p: Pin) -> str:
    return f"{p.ref}.{p.pin}" if p.ref else f"a loose track at {p.x:.2f}, {p.y:.2f}"


def link(o: Open) -> str:
    return f"{o.net}: {_pin(o.a)} to {_pin(o.b)}"


def shut(s: Shut) -> list[str]:
    where = f" at {s.x:.2f}, {s.y:.2f}" if s.x is not None else ""
    lines = [f"still open  {link(s.link)}", f"  blocked by {s.obstacle}{where}"]
    return lines + [f"  {'works' if w.tried else 'maybe'}: {w.text}" for w in s.ways]


def summary(r: Report) -> list[str]:
    """What was done, what was not, and what KiCad says about it."""
    lines = []
    if "routes" in r.steps:
        lines.append(f"routes      {len(r.open) - len(r.left)} of {len(r.open)} open connections closed, "
                     f"{len(r.tracks)} tracks and {len(r.track_vias)} vias added")  # fmt: skip
    if "vias" in r.steps:
        lines.append(f"ground vias {len(r.ground_vias)} added" + (f" on {r.ground}" if r.ground else ""))
        lines += [f"  {n} places left out: {why}" for why, n in r.skipped.items()]
    if "texts" in r.steps:
        moved = sum(t.after is not None for t in r.texts)
        lines.append(f"texts       {moved} of {len(r.texts)} faulty reference texts moved")
        lines += [f"  no room for {t.ref} ({t.why})" for t in r.texts if t.after is None]
    for s in r.left:
        lines += shut(s)
    j, p = r.judged, r.proof
    lines.append(f"KiCad       open {j.open_before} before, {j.open_after} now; {len(j.new)} new faults")
    lines += [f"  new {f.severity}: {f.text}" for f in j.new[:20]]
    if not j.agrees:
        lines.append("  KiCad and freppy do not count the same open connections")
    lines.append(f"unchanged   {p.same} items of the file are as they were")
    return lines + [f"note: {n}" for n in r.notes]
