# Geometry core (`freppy.frep`)

## What is described as functions

A shape is a signed distance function: the distance from any point to the shape in millimetres,
negative inside, with y pointing down.

- Pads, vias, tracks and drills are rounded, rotated boxes. Zone fills, outlines and courtyards are
  polygons. `nodes.py` joins them with union, intersection, difference, offset and moves.
- `from_design` turns a `Design` into a `BoardField`: copper with net and pin, zones, drills and the
  outline. `check_field` reports shorts, clearance, board edge, unconnected nets and loose copper.
- `render` draws a layer and `contours` traces one.
- `BoardProgram` states parts, nets and placement rules. The rules are penalties with gradients, and
  `solve` looks for positions where all of them are zero. `PlacementError` names what stays broken.

Distances between boxes and polygons are exact and need no grid. Inside a union, and outside an
intersection or difference, the value is a lower bound, so it never overstates a distance. Gaps
between other trees, such as a difference, use a sampled search.

A saved zone fill counts as copper and is only as fresh as the file. A zone without a saved fill is
never counted; `frep_zone_fill` says so.

## What the kernel is good for

Measured against `kicad-cli` 9.0.7 on copies of 18 boards by one designer, with footprints moved at
random to create faults, limits of 0.2 mm, and KiCad's track nets copied over first:

| Case | Both | Only KiCad | Only `frep` |
| --- | --- | --- | --- |
| Shorts and clearance, zones removed | 2,149 | 1 | 1 |
| Board edge, zones removed | 456 | 1 | 0 |
| Unconnected nets, zones removed | 2,246 | 0 | 0 |
| Shorts and clearance, saved fills kept | 1,145 | 0 | 0 |
| Board edge, fills kept | 92 | 0 | 0 |
| Unconnected nets, fills kept | 457 | 0 | 0 |

- Every gap that both report agrees within 0.002 mm.
- `frep` also reports copper wholly outside the board, 228 and 55 cases, which KiCad does not.
- 2,000 pads, 5,000 tracks and 600 vias take 34 ms of processor time to read and 0.38 s with all
  checks; four times as much copper takes 1.9 s. The machine was busy.

So it serves as a fast check while a board is built or repaired. KiCad still has the last word.

## What is not proven

- That true part shapes place boards better than bounding boxes. On made-up boards they won only at
  60% of the original area. The test in `docs/PLAN.md` decides this, on boards nobody tuned for. A
  pass would credit true shapes, not gradient search and not the kernel, because all three methods
  share annealing.
- Agreement with KiCad on boards by other designers, and with vias or drawings on copper: the 18
  boards have no vias and few drawings, so only unit tests cover those.
- Shorts when a file's track nets are out of date. KiCad derives them again and `frep` does not:
  with fills kept, 7 were found only by KiCad and 29 only by `frep`.
- That no layout exists when `solve` finds none. It is a search. Only a note that starts with
  "Impossible" is a proof, by area.
