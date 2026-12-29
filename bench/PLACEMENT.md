# Boards for the FRep placement test

The protocol and pass mark are in `docs/PLAN.md`, "Does FRep earn its place". This file fixes how the
20 boards are chosen. It was written on 2026-12-29, before any candidate was looked at.

## Selection rule

1. Pool: public GitHub repositories returned by these repository searches, first 100 results each,
   most stars first: `topic:kicad`, `topic:kicad-pcb`, `topic:open-hardware kicad`.
2. Drop forks, archived mirrors, repositories without an MIT, BSD, Apache, CC-BY, CC0, Unlicense or
   CERN-OHL-P licence, component libraries, and any repository used in the fault benchmark.
3. Order the rest by `sha256("freppy-placement-1:" + owner/name)`.
4. In each repository take the `.kicad_pcb` files at the default branch head, ordered by the same
   hash of their path. Take the first that meets every condition:
   - KiCad 6 to 9 format, read by `freppy.ingest.load` and by KiCad 9 DRC;
   - 10 to 100 footprints with pads, fiducials, test points, logos and mounting holes not counted;
   - a closed outline, and at least 90% of those footprints have a courtyard;
   - at least 5 nets with two or more pads, and tracks present, so the board was finished.
5. At most one board per owner. The first 20 that pass are the test set. The next 3 are practice.
6. `awkward` is set by code: the outline fills less than 90% of its bounding box, or at least 10% of
   the footprints have a round courtyard.

No board is swapped out later. If a board breaks every method, it stays in and counts as a failure
for every method.

Amendment, 2026-12-29, before any placement was run: the first pool held only 19 boards that pass.
Results 101 to 300 of the same searches form a second pool, taken after the first in the same hash
order. The 19 boards stay.

Amendment, 2026-12-29, before any placement was run on a test board: one test board was a copy of a
KiCad demo board, and the electrical checks had been run on KiCad's demos. It is listed under
`withdrawn`, and the next board in the same order took its place. The solvers had not used it.

Limits in the code, set before the first run: at most 25 boards tried per repository, and no board
file over 30 MB. `bench/placement.py` applies the rule and records why each candidate failed.

## Inputs

Tracks, vias and zones are removed. Every footprint except connectors (`J`, `P`, `CN`, `X`, `USB`)
moves to a grid outside the outline. The outline, connector positions, design rules, courtyards and
nets stay. All methods get the same file. The list stays out of reach of whoever tunes the solvers
until they say the solvers are frozen.

## Judging

Some stripped boards already have DRC errors, inside one footprint or between fixed connectors. No
solver can remove those. KiCad DRC is run on the stripped board first, and errors whose items all
belong to one footprint or to fixed footprints are ignored for every method. A placement is legal
when no other error of these types remains: `courtyards_overlap`, `clearance`, `shorting_items`,
`copper_edge_clearance`, `hole_clearance`, `hole_to_hole`, `solder_mask_bridge`,
`npth_inside_courtyard`, `pth_inside_courtyard`. Every movable footprint must also lie inside the
outline. Unrouted nets are expected and ignored.

## Freeze

Solver and runner were frozen on 2026-12-29, before any method had run on the 20 boards. SHA-256:

```
d47e2cdd34b5b87fa639fc333a00d59d01f9201b3e08bf65edd5f12cacd923da  bench/sexp.py
bbd3854321b7b54b5e9a51bc0866deadd833dbd74e6a92774de66a586627f8f6  src/freppy/frep/__init__.py
6182c03bac34269ea10d0759e894926be5dbae3f1daf2e72ece5a6ff685fbf00  src/freppy/frep/anneal.py
ba64a33f10b7c7cee8d8b54903a2809a5aabaabc5924bb8ece6f4ecb397e8bd7  src/freppy/frep/board.py
bdc85531687a18648a6b59bab548f2509a5ecfc5a80970e69edfdef69104cc0f  src/freppy/frep/boxes.py
5d25b3a492406c750fa0138443da12b143e667e759efd9dc09237ab6ea08c4f3  src/freppy/frep/check.py
2627ff45e2cf35acd4ae8b7a2032059b81312e2d1c2713fc87262cf8c5582427  src/freppy/frep/cover.py
1d5f4e6e0a36a4457ab877a3b562e4a42e449d5ff1303bb06614c68a53909c48  src/freppy/frep/grid.py
95ff139069b304d9303097bea65140b6dd474333a68d3429bcc54492cf89b883  src/freppy/frep/nodes.py
3acd89adabb8a21d20cbbadbc3d987756154955d1d1cc899f4ba99502b4bff8d  src/freppy/frep/program.py
855bcebc5ae8e2920802b84c408f60caa897afc5171e12572141bdfc2c4c366c  src/freppy/frep/render.py
c1b0940553245e5243ea4c8a32df0c2ede4b32a340ac61455cc205b5f8a9f1a1  src/freppy/frep/solve.py
d8502124ccd0ce9e8e5c22bb3def0b661d56c634d58e3f9be45b947ecdb34f3c  tests/frep/compare.py
6a8581c45999663a4313e10dd7d4009d6a10a338f058a606247e4e353671a9a8  uv.lock
```

The runner stores a hash of all code, the board list, the boards and the settings with its results,
and does not continue a run when one of them has changed. Changes to the solver after this point do
not belong to the test.

Practice, before the freeze, on the 3 practice boards: 90 attempts, no crash. One board failed for
every method. The other two were legal for every method, and fixed parts collided after 0 and 2
steps of shrinking, so boards like these say little about area.
