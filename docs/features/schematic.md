# Schematic

Draws a KiCad schematic for a board that has none, and shows the sheets of a design that has its own. Code decides the drawing. No model is called, and the same design always gives the same files.

![A schematic that freppy drew for a fan controller](../pictures/schematic.jpg)

## Use

- Page: the tab "Schematic" beside a build, a check or a design. Drag to pan, scroll or `+` and `-` to zoom, `0` to fit. Click a part or a net to mark it, or type its name under "Part or net". The choice stays when you open the tab "Board". "KiCad project" downloads the project.
- Command: `freppy schematic BUILD --out DIR`. `BUILD` is a build id, or a board without KiCad sheets. `--zip` writes one zip. The exit code is 0 when KiCad agrees with the drawing, 1 when it does not (the files are still written) and 2 when no files could be made. A file that exists is never overwritten.
- Chat: ask to see the schematic, or a part in it. The action is `show_schematic`.

KiCad must be installed, with its symbol libraries. The tab shows your own KiCad sheets as they are, with a choice of sheet, and never changes them. After a repair it shows the repaired copy of your sheets. If the repair could not be written into them, freppy draws a sheet and says so.

## The project

| File | Content |
|---|---|
| `NAME.kicad_sch` | the drawing; a large circuit has `NAME-1.kicad_sch` and so on below it |
| `NAME.kicad_pcb` | a copy of the board, with links to the sheet and KiCad's names of the nets |
| `NAME.kicad_pro` | the rules of the board |
| `freppy.kicad_sym`, `sym-lib-table` | only when a part has no fitting library symbol |

Symbols come from KiCad's libraries when their pins agree with the part. A part that no symbol fits gets a plain box with its pins. Local labels join pins inside a block and global labels join blocks. `PWR_FLAG` marks where a supply comes in.

## What is proven

For each project KiCad itself is asked, in a temporary folder:

- Its netlist of the drawing has the same pins on the same nets as the design, pin by pin.
- ERC reports nothing that the drawing caused. Messages about the circuit are shown as notes: a supply pin without a source, two pin types that KiCad does not like together, a net with one pin.
- DRC with schematic parity finds no difference between sheet and board.
- Each footprint points to its symbol, and outline, pads, tracks, vias and zones are the same as before.

So "Update PCB from Schematic" should have nothing to change. The parity check says so; the button itself was not pressed.

Tried on 2026-12-30 with KiCad 9.0.7: 13 different boards that freppy built (3 to 19 parts, 6 to 62 pins, one with wire links) pass all four points. 15 of KiCad's own templates pass the first two; their boards were not linked. A circuit of 16 chips with 42 pins each comes out on several sheets and passes the first two.

A correct drawing of a wrong circuit is still a wrong circuit. This feature does not judge the circuit.

## How it reads

This part is a trial. Eight numbers are read from the finished file by a reader that also works on sheets drawn by people:

| Number | Meaning | Good |
|---|---|---|
| overlaps | symbols, texts and labels that lie on each other | 0 |
| wires over | wires through a symbol or a text | 0 |
| crossings | wires that cross without joining | low |
| off grid | pins off the 1.27 mm grid | 0 |
| upright | share of supplies that point up and grounds that point down | 1 |
| flow | share of wired outputs that stand left of the input they drive | 1 |
| wired | share of signal connections drawn as a wire instead of by name | high |
| corners | corners per connection | low |

Overlaps, wires over and off grid are 0 and upright is 1 on all boards below. A dash means that there is nothing to count.

| Board | Parts | Crossings | Flow | Wired | Corners |
|---|---|---|---|---|---|
| LED indicator | 3 | 0 | - | 1.0 | 0.20 |
| ATtiny412 blinker | 6 | 0 | - | 0.67 | 0.15 |
| 12 V power splitter | 6 | 0 | - | 1.0 | 0.31 |
| Status light | 9 | 0 | - | 0.50 | 0.33 |
| USB-C supply, 3.3 V | 9 | 0 | - | 1.0 | 0.50 |
| Night light, first | 11 | 0 | 1.0 | 1.0 | 0.50 |
| Motor driver DRV8833 | 12 | 1 | - | 0.57 | 0.58 |
| Night light, second | 13 | 0 | 1.0 | 0.90 | 0.59 |
| Night light, one layer | 16 | 0 | 1.0 | 0.86 | 0.64 |
| USB-C fan control | 19 | 0 | 1.0 | 0.77 | 0.41 |

KiCad's templates, the same netlist drawn by freppy and by a person:

| Template | Crossings | Wired | Corners |
|---|---|---|---|
| Raspberry Pi HAT | 27, person 33 | 0.67, person 0.60 | 0.71, person 0.60 |
| BeagleBone cape | 41, person 108 | 0.54, person 0.75 | 0.69, person 0.82 |
| STM32H7 DevEBox | 0, person 1 | 1.0, person - | 0.56, person 0.73 |

By eye, on these three: the person's sheet is still the better one for the small memory circuit on the HAT and the cape. It hangs all pull-ups on one supply line, where freppy gives each its own supply symbol. On the cape the person keeps the address switch and the chip together, and freppy splits them into two blocks. The long connectors read about equally well. freppy's block frames and names help; its `PWR_FLAG` symbols are clutter that the person did without.

## Limits

- Pull-ups are not gathered on a common line, and there are no buses.
- The largest real board tried has 19 parts. Larger circuits were only tried as made-up ones.
- A build does not record which library symbol a part came from, so the symbol is found again by pins and value. A look-alike with the same pins can be chosen.
- The drawing in the page leaves out pictures that you placed on your own sheets, and says so. Colours of your own are not shown.
