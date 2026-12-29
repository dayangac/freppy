from __future__ import annotations

import io
import json
import re
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from ...export.sexpr import Raw, dump, n, node, nodes, parse
from ...ingest import load, run_kicad_cli
from ...models import Design
from .judge import Pin, Verdict, board_names, judge, said, support_files, write_files
from .sheet import Schematic, draw

_FIXED = (1980, 1, 1, 0, 0, 0)
_KEPT = {"Reference", "Value", "Footprint"}


@dataclass
class Project:
    """A KiCad project whose files belong together. `parity` is what DRC says against the sheet,
    `changed` what differs from the board that it was made from."""

    name: str
    files: dict[str, str]
    schematic: Schematic
    verdict: Verdict
    parity: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    drc: list[str] = field(default_factory=list)
    board: bool = True

    @property
    def ok(self) -> bool:
        return self.verdict.ok and not self.parity and not self.changed

    def write(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        for name in self.files:
            if (folder / name).exists() or (folder / name).is_symlink():
                raise FileExistsError(f"{folder / name} already exists")
        for name, text in self.files.items():
            with (folder / name).open("x", encoding="utf-8", newline="\n") as f:
                f.write(text)

    def zipped(self) -> bytes:
        """The same project always gives the same bytes."""
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as pack:
            for name in sorted(self.files):
                info = zipfile.ZipInfo(f"{self.name}/{name}", _FIXED)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                pack.writestr(info, self.files[name])
        return out.getvalue()


def _reference(footprint: list) -> str:
    return next((str(p[2]) for p in nodes(footprint, "property") if p[1] == "Reference"), "")


def linked_board(text: str, schematic: Schematic, names: dict[Pin, str]) -> str:
    """The board with the sheet's net names and links. Copper, places and rules stay as they are."""
    tree = parse(text)
    rename: dict[str, str] = {}
    for item in nodes(tree, "footprint"):
        ref = _reference(item)
        for pad in nodes(item, "pad"):
            net = node(pad, "net")
            wanted = names.get((ref, str(pad[1])))
            if net and wanted:
                rename[str(net[2])] = wanted
    numbers = {}
    for net in nodes(tree, "net"):
        if len(net) > 2:
            net[2] = rename.get(str(net[2]), str(net[2]))
            numbers[net[2]] = str(net[1])
    for item in nodes(tree, "zone"):
        if (own := node(item, "net_name")) and len(own) > 1:
            own[1] = rename.get(str(own[1]), str(own[1]))
    following = max((int(v) for v in numbers.values()), default=0) + 1
    fresh = []
    files = [f for f in schematic.files]
    pages = {
        p.name: files[i + 1] if len(files) > 1 else files[0] for i, p in enumerate(schematic.pages)
    }
    for item in nodes(tree, "footprint"):
        ref = _reference(item)
        for pad in nodes(item, "pad"):
            own = node(pad, "net")
            wanted = names.get((ref, str(pad[1])))
            if own:
                own[2] = rename.get(str(own[2]), str(own[2]))
            elif wanted and "np_thru_hole" not in pad:
                if wanted not in numbers:
                    numbers[wanted] = str(following)
                    fresh.append(n("net", Raw(str(following)), wanted))
                    following += 1
                pad.insert(_before_ids(pad), n("net", Raw(numbers[wanted]), wanted))
        if ref in schematic.links:
            _link(item, ref, schematic, pages)
    last = max(i for i, x in enumerate(tree) if isinstance(x, list) and x[0] == "net")
    tree[last + 1 : last + 1] = fresh
    return dump(tree) + "\n"


def _before_ids(pad: list) -> int:
    for i, item in enumerate(pad):
        if isinstance(item, list) and item[0] in ("pinfunction", "pintype", "uuid", "tstamp"):
            return i
    return len(pad)


def _link(item: list, ref: str, schematic: Schematic, pages: dict[str, str]) -> None:
    path, prefix, _ = schematic.links[ref]
    part = schematic.circuit.parts[ref]
    drawing = schematic.circuit.drawings[ref]
    about = next((x[2] for x in nodes(drawing.tree, "property") if x[1] == "Description"), "")
    fields = {"Datasheet": part.datasheet or "", "Description": about}
    if part.mpn:
        fields["MPN"] = part.mpn
    fields |= {k: v for k, v in part.fields.items() if k not in fields and k not in _KEPT}
    side = "B" if (layer := node(item, "layer")) and str(layer[1]).startswith("B") else "F"
    here = [i for i, x in enumerate(item) if isinstance(x, list) and x[0] == "property"]
    made = []
    for key, value in fields.items():
        old = next((item[i] for i in here if item[i][1] == key), None)
        if old:
            old[2] = value
        else:
            made.append(
                n("property", key, value, n("at", 0, 0, 0), n("unlocked", Raw("yes")),
                  n("layer", f"{side}.Fab"), n("hide", Raw("yes")),
                  n("effects", n("font", n("size", 1, 1), n("thickness", 0.15)),
                    *([n("justify", Raw("mirror"))] if side == "B" else [])))
            )  # fmt: skip
    for old in [
        x for x in item if isinstance(x, list) and x[0] in ("path", "sheetname", "sheetfile")
    ]:
        item.remove(old)
    file = pages.get(prefix.strip("/"), next(iter(schematic.files)))
    made += [n("path", path), n("sheetname", prefix), n("sheetfile", file)]
    spot = max(i for i, x in enumerate(item) if isinstance(x, list) and x[0] == "property") + 1
    item[spot:spot] = made


def rules_file(text: str | None, schematic: Schematic) -> str:
    """The board's own rules, with the list of sheets that KiCad keeps beside them."""
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["meta"] = {"filename": f"{schematic.name}.kicad_pro", "version": 3}
    root = re.search(r'\(uuid "([^"]+)"\)', schematic.text)[1]
    data["sheets"] = [[root, "Root"]] + [
        [m[1], page.name] for page, m in zip(
            schematic.pages if len(schematic.pages) > 1 else [],
            re.finditer(r'\(fill\s*\(color 0 0 0 0\)\s*\)\s*\(uuid "([^"]+)"\)', schematic.text),
            strict=False,
        )
    ]  # fmt: skip
    return json.dumps(data, indent=2) + "\n"


def make_project(
    design: Design,
    board: Path | None,
    *,
    name: str | None = None,
    titles: dict[str, str] | None = None,
    schematic: Schematic | None = None,
) -> Project:
    """Sheets, board and rules for one built board, checked by KiCad in a throwaway folder."""
    schematic = schematic or draw(design, name=name, titles=titles)
    rules = board.with_suffix(".kicad_pro") if board else None
    text = rules.read_text(encoding="utf-8") if rules and rules.is_file() else None
    with tempfile.TemporaryDirectory(prefix="freppy-") as temp:
        root = write_files(schematic, Path(temp) / "project")
        verdict = judge(design, schematic, root)
        files = {**schematic.files, **support_files(schematic)}
        files[f"{schematic.name}.kicad_pro"] = rules_file(text, schematic)
        project = Project(schematic.name, files, schematic, verdict, board=board is not None)
        if board is None:
            return project
        files[f"{schematic.name}.kicad_pcb"] = linked_board(
            board.read_text(encoding="utf-8"),
            schematic,
            board_names(design, schematic, verdict.names),
        )
        project.write(Path(temp) / "whole")
        project.changed = unlinked(files[f"{schematic.name}.kicad_pcb"], verdict) + moved(
            board, Path(temp) / "whole" / f"{schematic.name}.kicad_pcb"
        )
        report = drc(Path(temp) / "whole" / f"{schematic.name}.kicad_pcb")
    project.parity = [said(v) for v in report.get("schematic_parity", [])]
    project.drc = [said(v) for k in ("violations", "unconnected_items") for v in report.get(k, [])]
    return project


def unlinked(text: str, verdict: Verdict) -> list[str]:
    """Footprints whose path is not the path of their symbol in KiCad's netlist."""
    found = {_reference(f): node(f, "path") for f in nodes(parse(text), "footprint")}
    return [
        f"{ref} on the board does not point to its symbol"
        for ref, paths in sorted(verdict.paths.items())
        if ref in found and (found[ref] is None or str(found[ref][1]) not in paths)
    ]


def moved(before: Path, after: Path) -> list[str]:
    """What the copy of the board changed besides the names of its nets."""
    a, b = (load(p).board for p in (before, after))
    names: dict[str | None, str | None] = {}
    problems = []
    for kind in ("outline", "layers", "thickness"):
        if getattr(a, kind) != getattr(b, kind):
            problems.append(f"the {kind} of the board changed")
    for kind in ("pads", "tracks", "vias", "zones", "copper"):
        ours, theirs = getattr(a, kind), getattr(b, kind)
        plain = [[x.model_copy(update={"net": None}) for x in side] for side in (ours, theirs)]
        if plain[0] != plain[1]:
            problems.append(f"the {kind} of the board changed")
            continue
        for x, y in zip(ours, theirs, strict=True):
            if x.net is not None and names.setdefault(x.net, y.net) != y.net:
                problems.append(f"net {x.net} was split")
    if len({v for v in names.values()}) != len(names):
        problems.append("two nets of the board were joined")
    return problems


def drc(board: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="freppy-") as temp:
        report = run_kicad_cli(
            ["pcb", "drc", "--schematic-parity", "--format", "json", "--severity-error",
             "--severity-warning"], board, Path(temp) / "drc.json",
        )  # fmt: skip
        return json.loads(report.read_text(encoding="utf-8"))
