# Design: does an FRep board program help a model author boards?

Status: design only. Nothing here has been run.

## Question

With the same model, specification and budget, does writing an FRep `BoardProgram` give more correct
boards than writing tscircuit or raw coordinates?

## Arms

| Arm | The model writes | Placement comes from |
|---|---|---|
| `frep` | `BoardProgram` JSON with relative constraints | freppy's solver |
| `tscircuit` | tscircuit TSX with its layout properties | tscircuit |
| `raw` | JSON: each part's x, y, rotation and side | the model |

All arms use `claude-sonnet-5-5`, get the same specification and the same format help: a reference of
at most 3,000 tokens and two worked examples of the same two boards. tscircuit appears in training
data and the other formats do not, so a result in its favour may be familiarity. Report that; do not
correct for it.

## Tasks

Ten boards of 5 to 30 parts, written before any arm is tried: LED and button on a coin cell, USB-C
5 V breakout, 3.3 V linear regulator, buck converter, I2C sensor with pull-ups, ATtiny programmer
header, ESP32-C3 minimal board, RS-485 node, N-channel motor switch, round board with an LED ring.

Each specification gives the parts, exact footprints, full netlist, outline, fixed connector
positions and 5 to 10 checkable placement needs, such as "C1 within 3 mm of U1 pin 4" or "antenna at
the edge with 5 mm of clear board". The netlist is given, so the test measures layout, not circuit
knowledge. Two people read each specification before it is frozen. Three other boards are for
developing prompts and never count.

## Budget and feedback

- One first attempt and up to three corrections, at most $1.00 a board and arm, same for all.
- Feedback has one form for every arm: the judge's errors as text, with refs and distances, at most
  40 lines. No arm sees feedback from its own toolchain beyond parse and build errors.
- Solver and build time is limited to 120 seconds an attempt and reported.
- Five repeats of each board and arm: 10 x 3 x 5 = 150 sessions, at most $150.

## Making the comparison fair

- Placement is scored alone. Every arm's result is converted to a `.kicad_pcb` with the same
  footprints, outline, nets and rules, and without tracks. tscircuit's autorouter is off, and any
  tracks are dropped.
- The conversion uses one writer that takes only part, x, y, rotation and side. A round trip on the
  development boards must keep every pad within 0.01 mm before the test starts.
- A second, separate score routes every placement with one external router and the same settings.
  It never replaces the placement score.

## Judge

KiCad 9 DRC through `freppy.ingest.run_kicad_cli`, plus a small script over the KiCad file for the
placement needs. Neither uses freppy's fields or checks.

- **Main score:** share of boards that are legal, meaning no DRC placement error, every part present
  once, connectors where the specification puts them, and all placement needs met.
- **Also reported:** legal at the first attempt, needs met, attempts used, board area in use, routed
  share from the second score, cost, time, and replies that did not parse.

## Analysis

The board is the unit. Report the paired difference in legal share between `frep` and the better
other arm, with a 95% interval from resampling boards. FRep helps if the interval lies above zero.
With ten boards only a large effect can be seen, so an interval that contains zero means "not shown".

## Threats

- freppy's authors wrote the format and the examples. A person outside the work should review them.
- The needs may suit relative constraints. Half of them must be expressible as plain coordinates, and
  results are split by type.
- `frep` has a solver and `raw` does not. The test compares whole methods. A fourth arm, raw
  coordinates followed by freppy's solver, would separate the format from the solver.
