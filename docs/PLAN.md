# freppy: plan

**Goal.** An AI harness that builds and repairs PCBs natively in FRep. It turns a description into a machine-legal board, and it also takes a PCB design (KiCad or tscircuit), finds the mistakes ERC and DRC miss, repairs them, and rechecks the result before anyone pays for a board.

**Position.** Detection is already crowded: kicad-happy (open source, schematic, layout and datasheets), Traceformer, Cadstrom and AllSpice DRCY. freppy does not compete on rule count. It leads with an FRep geometry engine that places and repairs boards, an independent recheck of every repair, measured accuracy, and support for both KiCad and tscircuit. kicad-happy can serve as an optional source of findings.

## FRep is the core
Board geometry is a tree of signed distance fields that keeps nets, parts and layers on every node. KiCad and tscircuit boards convert into it; boards can also be authored in it.

- The model states intent: parts, nets, relative placement, constraints. It does not pick raw coordinates.
- The field is the maths engine: clearance, overlap, connectivity and gradients that push parts to a legal placement.
- Board programs are data (JSON), never executed code.
- Circuit mistakes (wrong pin, missing pull-up) are not geometry; the netlist checks and review cover those.
- Open question to measure: does this beat the same model writing tscircuit or raw coordinates?

## Build pipeline
`spec -> parts -> BoardProgram -> solve (place) -> route -> check (field, circuit, machine) -> repair -> export .kicad_pcb`

- **Any part to FRep.** KiCad footprints, legacy `pcb.py` parts, tscircuit parts, and datasheet drawings all become a `PartShape`, then a distance field. A part read from a datasheet stays marked unverified until code or a person confirms it.
- **Machine aware.** Placement, routing and checks use the selected `Machine` profile: common fab houses by default, mills and lasers optional.
- **Freppmaxx.** Searches many candidates. The model proposes a few different programs; local maths explores variants of each, so cost grows with ideas, not with candidates. Only legal candidates can win.
- An exported board counts only if KiCad DRC, which freppy does not control, also accepts it.

## Pivot from MCP
The old boolean FRep DSL, renderer, DRC and MCP server live in `legacy/` and are not imported. freppy owns the loop; the model is a replaceable worker. MCP may return later as an adapter over the CLI.

## Pipeline
`ingest -> native (ERC/DRC) -> review (model, whole board) -> facts (datasheets, on demand) -> checks (code) -> verify (model, fresh context) -> repair -> recheck -> report`

- Code picks the stage order and decides pass or fail. The model never declares success.
- Each finding cites a datasheet page or the exact design nodes. A model finding with no evidence is dropped.
- `verify` never sees the reviewer's reasoning, only the claim and the evidence.
- A repair is a list of typed edits applied to a copy. It counts only if the finding is gone and nothing new of equal or higher severity appears.
- Source design files are never modified. Edits need user approval unless `require_approval` is false.
- Every stage writes a snapshot; changing an input marks later stages stale.

## First proof (top priority)
One wrong-pin fault on a routed KiCad board, start to finish with no person naming the fix:
`datasheet finding -> netlist edit -> remove affected tracks -> reroute those nets -> export a copy -> KiCad DRC before and after -> finding gone, nothing new`

- Repair of DRC faults with recheck already exists (kicad-tools, yapnr). Repair of a *circuit* fault carried through to rechecked copper is the claim to prove.
- Do not describe FRep or gradient placement as new. They are how freppy works, not a novelty claim.

## Does FRep earn its place
Same boards, same constraints, same time budget, several seeds, KiCad DRC as judge:
1. true shapes with field gradients (freppy)
2. the same solver with bounding boxes
3. bounding boxes with simulated annealing

Protocol, fixed on 2026-12-29 before any result:
- 20 finished open boards of 10 to 100 parts, positions discarded except connectors, no model and no router involved.
- Equal time, five seeds each. A placement is legal when KiCad DRC reports no placement error on the exported board.
- FRep passes if true shapes give at least 3 more legal boards than the better box method, or the same number in at least 10% less area.
- Boards with awkward outlines and round parts are reported separately and do not change the pass mark.

Details fixed on 2026-12-29, also before any result on the 20 boards:
- A board counts as legal for a method when at least 3 of its 5 seeds are legal.
- Each attempt gets 30 s of processor time, not wall time. Methods take turns on the same machine in random order.
- "Less area" compares the geometric mean of each board's smallest legal area over boards that every compared method solves at full size. The outline shrinks 5% in area at a time until two steps in a row fail. Fixed parts keep their edge and their relative position along it; a step that makes fixed parts collide ends the shrinking for all methods.
- Connectors, mounting holes and parts with only unplated holes stay fixed. Faults inside one footprint, or only between fixed parts, are ignored for all methods.
- The solvers are frozen by file hash in `bench/PLACEMENT.md` before the 20 boards are handed over. One run counts. A crash is a failure for that method unless it hits all methods.
- The pass mark is decided on the ordinary boards only, 12 of the 20. The awkward boards and all 20 together are printed for information.
- The second way to pass reads "at least the same number of legal boards, in at least 10% less area", so that one or two more legal boards cannot turn a pass into a fail. Decided on 2026-12-29, when no method had run on any of the 20 boards.
- All three methods share annealing as a starting point, so a pass credits true part shapes, not gradient search and not the FRep kernel as such.

If it fails, FRep stays an internal detail and the project stops leading with it.

**Result, 2026-12-29: failed.** On the 12 ordinary boards all three methods solved 10, at the same smallest area (0.724 of the original with true shapes and with boxes, 0.728 with annealing). On the 8 awkward boards each solved 5, with 3% less area for true shapes. No crashes; frozen files unchanged. So FRep is not claimed as an advantage in placement. It stays as the geometry core, for pictures, for part conversion, and for making boards, where offsets of a distance field are the tool paths.

## Feature wave, from 2026-12-29
The user asked for many more useful features. Each one is an add-on in its own folder (docs/API.md, section Features), so they can be built side by side.

| Feature | Why it matters against Flux and tscircuit |
|---|---|
| `make`: files for MIT mods, own tool paths, check of what the tool cannot cut | neither is known to serve people with a desktop mill |
| `convert`: any part in, KiCad, FRep, tscircuit or SVG-PCB out, with a proof that the copper is the same | parts are a common complaint in both |
| `order`: Gerbers, drill, parts list, placement file, 3D view, comparison of makers | the step from board to order |
| `schematic`: a drawn KiCad schematic for built boards | without it nobody can take a built board over |
| `edit`: move, turn and lock parts by hand; only the affected tracks are routed again | direct work on the board, at no model cost |
| `harness`: other models, project rules, hooks, CI | Flux is closed; freppy runs locally with the model of your choice |

Rules: every feature is judged by something outside it (KiCad, a second reader, a known file), says what it cannot do, and costs nothing unless it says so first. A feature that is not proven is marked as a trial in the page.

## Go / no-go
Same model (`claude-sonnet-5-5`), same designs, same datasheets:
1. native ERC/DRC alone
2. plain agent with the design and datasheets
3. kicad-happy v3.0.3 with the same model (approved by the user on 2026-12-29; isolated copies, no network)
4. freppy

Report recall on known faults, false positives per clean design, cost, and rerun noise. Continue only if freppy beats the best other arm by more than rerun noise, or matches it for less. Repair is scored separately: share of confirmed faults fixed with no new fault, judged by a checker outside freppy. Injected faults and real faults are reported separately. Failures are published.

## Out of scope for now
High-speed, RF and boards over four layers; driving physical machines; multi-user hosting.
