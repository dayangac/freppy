"""Cut 20% of the tracks out of finished boards, finish them, and let KiCad judge.

    python tests/features/finish/trial.py OUT [--nets] [--seed N] [--extras] BOARD...
"""

import argparse
import json
import math
import random
import shutil
import subprocess
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from freppy.export.fill import _python
from freppy.export.sexpr import node, nodes
from freppy.export.spans import Edits, parse_spans
from freppy.features.finish.board import SUFFIXES, bring, drc, open_board, read
from freppy.features.finish.model import Options
from freppy.features.finish.run import finish
from freppy.ingest import kicad_environment

# KiCad's own reader lists every item, so the proof does not rest on our comparison alone.
_LIST = """
import sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
rows = []
text = open(sys.argv[1], errors='replace').read()
def add(kind, i, *more):
    p = i.GetPosition()
    own = i.m_Uuid.AsString()
    # KiCad makes up an id for an item that has none in the file, a new one each time.
    rows.append("|".join(map(str, (kind, own if own in text else "", p.x, p.y, *more))))
for t in b.GetTracks():
    s, e = t.GetStart(), t.GetEnd()
    add("track", t, s.x, s.y, e.x, e.y, t.GetWidth(t.GetLayer()) if t.Type() == pcbnew.PCB_VIA_T else t.GetWidth(), t.GetLayer(), t.GetNetname())
for f in b.GetFootprints():
    add("part", f, f.GetOrientationDegrees(), f.GetLayer(), f.GetReference(), f.GetValue())
    for p in f.Pads():
        s = p.GetSize()
        add("pad", p, s.x, s.y, p.GetNumber(), p.GetNetname())
    for d in f.GraphicalItems():
        add("drawing", d, d.GetLayer(), d.GetClass())
    if len(sys.argv) < 4:
        add("ref", f.Reference())
for d in b.GetDrawings():
    add("drawing", d, d.GetLayer(), d.GetClass())
for z in b.Zones():
    o = z.Outline()
    add("zone", z, z.GetNetname(), o.TotalVertices(), z.GetLocalClearance())
open(sys.argv[2], "w").write("\\n".join(sorted(rows)))
"""


def listed(board: Path, out: Path, texts: bool) -> list[str]:
    with kicad_environment() as env:
        args = [_python(), "-I", "-c", _LIST, str(board), str(out), *(["x"] if texts else [])]
        subprocess.run(args, env=env, check=True, capture_output=True, timeout=300)
    return out.read_text().splitlines()


def cut(source: Path, target: Path, seed: int, whole_nets: bool, share: float = 0.2):
    """A copy with a share of the track pieces gone, picked piece by piece or net by net."""
    text = read(source)
    root = parse_spans(text)
    edits, dice = Edits(text), random.Random(seed)
    pieces = list(nodes(root, "segment", "arc"))
    count = round(share * len(pieces))
    if whole_nets:
        by_net = defaultdict(list)
        for item in pieces:
            by_net[str(node(item, "net")[1])].append(item)
        names = sorted(by_net)
        dice.shuffle(names)
        gone, picked = [], set()
        for name in names:
            if len(gone) >= count:
                break
            gone += by_net[name]
            picked.add(name)
        gone += [v for v in nodes(root, "via") if str(node(v, "net")[1]) in picked]
    else:
        gone = dice.sample(pieces, count)
    for item in gone:
        edits.delete((item.start, item.end))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(edits.apply().encode("utf-8", "surrogateescape"))
    for suffix in SUFFIXES[1:]:
        if source.with_suffix(suffix).is_file():
            shutil.copyfile(source.with_suffix(suffix), target.with_suffix(suffix))
    return len(pieces), len(gone)


def length(board: Path) -> float:
    tracks = open_board(board).board.tracks
    return round(sum(math.dist((t.x1, t.y1), (t.x2, t.y2)) for t in tracks), 1)


def one(job) -> dict:
    source, out, args = job
    name = f"{source.parent.name[-6:]}" if source.stem == "board" else source.stem
    work = out / f"{name}-{'nets' if args.nets else 'pieces'}-{args.seed}"
    shutil.rmtree(work, ignore_errors=True)
    row: dict = {"board": name, "seed": args.seed, "cut_by": "net" if args.nets else "piece"}
    try:
        whole = bring(source, work / "whole")
        row["was_open"] = len(drc(whole).open)
        broken = work / "cut" / source.name
        row["pieces"], row["removed"] = cut(whole, broken, args.seed, args.nets)
        before = broken.read_bytes()
        began = time.monotonic()
        options = Options(vias=args.extras, texts=args.extras, seconds=args.seconds)
        report = finish(broken, work / "out", options)
        row["seconds"] = round(time.monotonic() - began, 1)
        done, judged = Path(report.file), report.judged
        old = listed(broken, work / "a.txt", args.extras)
        new = listed(done, work / "b.txt", args.extras)
        lost = Counter(old) - Counter(new)
        row |= {
            "open": judged.open_before, "ours": len(report.open), "left": judged.open_after,
            "changed": lost.total(), "input_untouched": broken.read_bytes() == before,
            "new_faults": len(judged.new), "new_kinds": judged.new_kinds, "agrees": judged.agrees,
            "tracks": len(report.tracks), "vias": len(report.track_vias),
            "ground_vias": len(report.ground_vias), "skipped": report.skipped,
            "texts": f"{sum(1 for t in report.texts if t.after)}/{len(report.texts)}",
            "mm_original": length(whole), "mm_cut": report.length_before,
            "mm_now": report.length_after,
            "why": [f"{s.link.net}: {s.obstacle} | {'; '.join(w.text for w in s.ways)}" for s in report.left],
            "faults": [f"{f.severity} {f.kind}: {f.text}" for f in judged.new][:5],
        }  # fmt: skip
        row["complete"] = (
            judged.open_after <= row["was_open"] and not lost and not judged.new_kinds
            and not [f for f in judged.new if f.severity == "error"]
        )  # fmt: skip
    except Exception as exc:  # noqa: BLE001
        row |= {"complete": False, "error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(row, ensure_ascii=False), flush=True)
    return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("boards", nargs="+", type=Path)
    parser.add_argument("--nets", action="store_true")
    parser.add_argument("--extras", action="store_true")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--seconds", type=float, default=300)
    given = parser.parse_args()
    with ProcessPoolExecutor(3) as pool:
        rows = list(pool.map(one, [(b, given.out, given) for b in given.boards]))
    print(f"{sum(r['complete'] for r in rows)} of {len(rows)} complete with nothing else changed")
