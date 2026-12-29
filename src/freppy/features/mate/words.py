from __future__ import annotations

from .model import Fit, Tried

CLEAR = "No fault found."
NOT_COMPARED = "Not compared: height, outline, current. Try it with a current limit first."
ANSWER = {"yes": "no fault found", "no": "does not fit", "unknown": "cannot be known"}


def origin(tried: Tried) -> str:
    """Where the pin order comes from."""
    read = f", read {tried.read_on}" if tried.read_on else ""
    more = " Makers differ: compare it with the print on yours." if tried.compare else ""
    return f"Pin order: {tried.source}{read}.{more}"


def said(fit: Fit) -> str:
    about = f"{fit.ref} and {fit.title}"
    if fit.state == "yes":
        return f"{about}: {fit.headline[:1].lower()}{fit.headline[1:]}"
    return f"{about}: {ANSWER[fit.state]}. {fit.headline}"


def report(fit: Fit) -> str:
    lines = [said(fit)]
    for tried in fit.tried:
        lines += ["", f"{tried.title}: {ANSWER[tried.state]}"]
        if len(fit.tried) > 1 and tried.headline:
            lines.append(f"  {tried.headline}")
        lines += [f"  - {r.text}" for r in tried.reasons if r.text != tried.headline]
        lines += [
            f"  {pair.number:>2} {pair.name:<12} {fit.ref}.{pair.pin or '-':<3} "
            f"{pair.net or 'not connected':<24} {pair.why if pair.state == 'yes' else ANSWER[pair.state]}".rstrip()
            for pair in tried.pairs
        ]
        if tried.not_compared:
            lines.append(f"  {tried.not_compared}")
        lines.append(f"  {origin(tried)}")
        if tried.remark:
            lines.append(f"  {tried.remark}")
    return "\n".join(lines)
