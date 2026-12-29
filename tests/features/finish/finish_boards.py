from __future__ import annotations

import itertools
import json
import shutil

import pytest

needs_kicad = pytest.mark.skipif(
    not (shutil.which("kicad-cli") or shutil.os.path.exists("/Applications/KiCad/KiCad.app")),
    reason="KiCad is not installed",
)


class Page:
    """Writes small KiCad boards. Every item gets an id, as KiCad gives them."""

    def __init__(self, size=(30, 20)):
        self.size, self.items, self.count = size, [], itertools.count(1)
        self.nets = [""]
        self.shape([(0, 0), (size[0], 0), size, (0, size[1])], "Edge.Cuts", closed=True)

    def id(self):
        return f'(uuid "00000000-0000-4000-8000-{next(self.count):012d}")'

    def net(self, name):
        if name not in self.nets:
            self.nets.append(name)
        return self.nets.index(name)

    def shape(self, points, layer, closed=False):
        ends = zip(points, points[1:] + points[:1], strict=True) if closed else itertools.pairwise(points)
        for (a, b), (c, d) in ends:
            self.items.append(
                f'(gr_line (start {a} {b}) (end {c} {d}) (stroke (width 0.05) (type solid)) '
                f'(layer "{layer}") {self.id()})'
            )

    def part(self, ref, x, y, pads, text=(0, -2, 0), yard=None, clearance=None):
        """`pads` is a list of (number, net, dx, dy, w, h) or with a drill at the end."""
        rows = []
        for number, net, dx, dy, w, h, *drill in pads:
            name = f'(net {self.net(net)} "{net}")' if net else ""
            kind = "thru_hole circle" if drill else "smd rect"
            layers = '"*.Cu" "*.Mask"' if drill else '"F.Cu" "F.Mask" "F.Paste"'
            hole = f"(drill {drill[0]})" if drill else ""
            rows.append(f'(pad "{number}" {kind} (at {dx} {dy}) (size {w} {h}) {hole} '
                        f"(layers {layers}) {name} {self.id()})")  # fmt: skip
        if yard:
            a, b = yard
            rows.append(f'(fp_rect (start {-a} {-b}) (end {a} {b}) (stroke (width 0.05) (type solid)) '
                        f'(fill no) (layer "F.CrtYd") {self.id()})')  # fmt: skip
        tx, ty, turn = text
        self.items.append(
            f'(footprint "Lib:{ref}" (layer "F.Cu") {self.id()} (at {x} {y})\n'
            f'  (property "Reference" "{ref}" (at {tx} {ty} {turn}) (layer "F.SilkS") {self.id()} '
            f"(effects (font (size 1 1) (thickness 0.15))))\n"
            f'  (property "Value" "v" (at 0 0 0) (layer "F.Fab") (hide yes) {self.id()} '
            f"(effects (font (size 1 1) (thickness 0.15))))\n  (attr smd)\n  "
            + (f"(clearance {clearance})\n  " if clearance else "")
            + "\n  ".join(rows) + ")"
        )  # fmt: skip

    def track(self, net, *points, width=0.25, layer="F.Cu"):
        for (a, b), (c, d) in itertools.pairwise(points):
            self.items.append(f'(segment (start {a} {b}) (end {c} {d}) (width {width}) '
                              f'(layer "{layer}") (net {self.net(net)}) {self.id()})')  # fmt: skip

    def zone(self, net, layer, box, keepout=""):
        (a, b), (c, d) = box
        corners = " ".join(f"(xy {x} {y})" for x, y in ((a, b), (c, b), (c, d), (a, d)))
        about = f'(net {self.net(net)}) (net_name "{net}")' if net else '(net 0) (net_name "")'
        fill = "(fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3))"
        self.items.append(f'(zone {about} (layer "{layer}") {self.id()} (hatch edge 0.5) '
                          f"(connect_pads (clearance 0.2)) (min_thickness 0.2) {keepout} {fill} "
                          f"(polygon (pts {corners})))")  # fmt: skip

    def text(self):
        return (
            '(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0")\n'
            "(general (thickness 1.6)) (paper \"A4\")\n"
            '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user "F.Silkscreen") '
            '(1 "F.Mask" user) (3 "B.Mask" user) (13 "F.Paste" user) (25 "Edge.Cuts" user) '
            '(31 "F.CrtYd" user "F.Courtyard") (35 "F.Fab" user))\n'
            "(setup (pad_to_mask_clearance 0))\n"
            + "\n".join(f'(net {i} "{n}")' for i, n in enumerate(self.nets)) + "\n"
            + "\n".join(self.items) + "\n(embedded_fonts no)\n)\n"
        )  # fmt: skip

    def save(self, folder, name="half", classes=(), patterns=()):
        folder.mkdir(parents=True, exist_ok=True)
        board = folder / f"{name}.kicad_pcb"
        board.write_text(self.text(), encoding="utf-8")
        default = {"name": "Default", "clearance": 0.2, "track_width": 0.25, "via_diameter": 0.6,
                   "via_drill": 0.3}  # fmt: skip
        project = {
            "board": {"design_settings": {"rules": {
                "min_clearance": 0.15, "min_track_width": 0.15, "min_via_diameter": 0.5,
                "min_through_hole_diameter": 0.3, "min_copper_edge_clearance": 0.3,
            }}},
            "net_settings": {
                "classes": [default, *classes],
                "netclass_patterns": [{"netclass": c, "pattern": p} for c, p in patterns],
            },
        }  # fmt: skip
        board.with_suffix(".kicad_pro").write_text(json.dumps(project), encoding="utf-8")
        return board


KEEP_VIAS = "(keepout (tracks allowed) (vias not_allowed) (pads allowed) (copperpour allowed) (footprints allowed))"


def half_done() -> Page:
    """Three nets of which A is laid, B is half laid and GND is poured on both sides."""
    page = Page()
    small = 0.9, 0.95
    page.part("R1", 6, 6, [("1", "A", -1, 0, *small), ("2", "B", 1, 0, *small)])
    page.part("R2", 20, 6, [("1", "A", -1, 0, *small), ("2", "GND", 1, 0, *small)])
    page.part("R3", 20, 14, [("1", "B", -1, 0, *small), ("2", "GND", 1, 0, *small)])
    page.track("A", (5, 6), (5, 3), (19, 3), (19, 6))
    page.track("B", (7, 6), (7, 9))
    page.zone("GND", "F.Cu", ((1, 1), (29, 19)))
    page.zone("GND", "B.Cu", ((1, 1), (29, 19)))
    return page


def shut_in() -> Page:
    """The pad B of R2 stands inside a closed ring of A on the front, and vias are kept out of it."""
    page = Page()
    page.part("R1", 5, 10, [("1", "B", 0, 0, 0.9, 0.9)])
    page.part("R2", 20, 10, [("1", "B", 0, 0, 0.9, 0.9)])
    ring = [(17, 7), (23, 7), (23, 13), (17, 13), (17, 7)]
    page.track("A", *ring)
    page.part("J1", 17, 7, [("1", "A", 0, 0, 0.8, 0.8)])
    page.zone(None, "F.Cu", ((17, 7), (23, 13)), KEEP_VIAS)
    return page


def fine_package() -> Page:
    """An HTSSOP-16 whose footprint asks for 0.2 mm, with a net to be led past its pads.

    The class asks for less, so only the footprint keeps the track away.
    """
    page = Page()
    pads = [(str(i + 1), f"P{i + 1}", -2.8625, -2.275 + 0.65 * i, 1.475, 0.4) for i in range(8)]
    pads += [(str(16 - i), f"P{16 - i}", 2.8625, -2.275 + 0.65 * i, 1.475, 0.4) for i in range(8)]
    pads.append(("17", "GND", 0, 0, 2.46, 2.3))
    page.part("U1", 15, 10, pads, clearance=0.2)
    page.part("R1", 9, 6.955, [("1", "P1", 0, 0, 0.6, 0.6)])
    page.part("R2", 21, 7.725, [("1", "P1", 0, 0, 0.6, 0.6)])
    return page
