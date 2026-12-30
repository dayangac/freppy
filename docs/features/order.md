# Order files

From a finished board to the files a maker accepts, with a check that the files show the same board. freppy never orders or uploads anything, and it shows no prices.

## Use

- Page: the tab "Order" beside a build, a check or a design. It has the views Files, 3D and Makers.
- Command: `freppy order BOARD --maker jlcpcb --out DIR`. `BOARD` is a board file, a project folder or a build id. `--maker` is `jlcpcb`, `pcbway` or `plain`, and `--compare` also lists the makers. The exit code is 0 when nothing stops the order, 1 when something does (the zip is still written) and 2 when no files could be made. A file that exists is never overwritten.
- Chat: ask for the order files of a board. The action is `prepare_order`.

KiCad must be installed. The work is done on a copy, and the board itself is not changed.

## The zip

| File | Use |
|---|---|
| `NAME-gerbers.zip` | Gerbers and drill files, zones filled |
| `NAME-parts.csv` | parts list, for assembly |
| `NAME-placement.csv` | placement file, for assembly |
| `read-me.txt` | what each file is for, and what is still open |

The page downloads exactly the files that it shows. If the board, its schematic or a saved rotation changed since then, the answer is 409 with "The board has changed, look at the list again". The address `/api/x/order/files` therefore needs `order`, the `id` that `/api/x/order` gives.

Two parts share a line of the parts list only if value, footprint, maker's number and manufacturer's part number are all equal. The lists for JLCPCB and for any maker have the extra column `Manufacturer Part #`. JLCPCB's page does not mention it, and no file was sent there to try it.

Parts marked as not fitted, excluded from the bill of materials or excluded from the placement file are in neither list. The page names each with the reason.

Boards with 1, 2 and 4 copper layers were tried. Wire links of a one-layer board are not in the lists, because you solder them by hand.

## Where the formats come from

All pages were read on 2026-12-29.

| Maker | Page | Used for |
|---|---|---|
| JLCPCB | [Gerber and drill files in KiCad 9](https://jlcpcb.com/help/article/how-to-generate-gerber-and-drill-files-in-kicad-9), 2026-11-10 | layers, file names, X2, 4.6 mm, drill format |
| JLCPCB | [Parts list](https://jlcpcb.com/help/article/bill-of-materials-for-pcb-assembly), 2026-09-09 | columns |
| JLCPCB | [Placement file](https://jlcpcb.com/help/article/pick-place-file-for-pcb-assembly), 2026-09-09 | columns, mm, turn counter-clockwise |
| PCBWay | [Gerbers from KiCad](https://www.pcbway.com/blog/help_center/Generate_Gerber_file_from_Kicad.html), 2017-07-03 | file names, no X2 |
| PCBWay | [Assembly files](https://www.pcbway.com/assembly-file-requirements.html), no date | columns, from the sample files |

PCBWay's advice against X2 is old. Its newer KiCad 9 page shows the options only as pictures, so the written advice is followed. No files were sent to a maker to see if they are accepted.

## Files read back

freppy reads the Gerbers and drill files with its own reader, which shares no code with KiCad, and compares the drawn areas with the board it holds.

| What | Compared | Allowed difference |
|---|---|---|
| Copper | the whole area, both ways | 0.01 mm |
| Holes | place, size, plated or not | 0.01 mm |
| Outline | the line, both ways | 0.1 mm, because freppy draws arcs with short straight lines |
| Mask and paste | each pad that needs an opening has one, and it leaves at least 50% (mask) or 20% (paste) of the pad free | share of each pad |
| Text in copper | touches no copper of a net | not compared with the board |
| Outline | also that every line end meets another | 0.01 mm |
| Pad names | the part and pin that the copper files name at each round or simple pad, against the board | must be equal |
| Parts list | each part once, with its footprint, number, value and quantity | must be equal |
| Placement file | place against the footprint anchor, side, angle | 0.01 mm, 0.01 degrees |
| Placement file | also against KiCad's own placement file | 0.002 mm, 0.002 degrees |
| Silkscreen | only that the file can be read and is the right layer | not checked |
| Rotation against the maker's drawing | nothing in the files can prove it | not checked |

Each line on the page is pass, fail or not checked, with the reason. All files use millimetres and the same origin, KiCad's absolute one.

### Ten planted faults

Each fault was planted alone in good files of a built two-layer board with a part on the bottom. The same test runs on a small board in `tests/features/order/test_ten_faults.py`. KiCad's rule check and freppy's other checks do not read order files, so they find none of these there. Six of the faults were also planted in the board itself, before the files were made.

| Fault | In the files: this check | In the board: KiCad's rule check | In the board: freppy's other checks | In the board: this list |
|---|---|---|---|---|
| Turned connector | found | found, it touched the edge | found | Stop |
| Thin supply track | found | not found | found, if the current is known | Stop |
| Missing hole | found | found | found | Stop |
| Swapped pin 1 | found, by the pad names | not found | found, if the circuit is known | Stop |
| Missing layer | found | | | |
| Mirrored layer | found | | | |
| Unfilled zone | found | | | |
| Part missing in the parts list | found | not found | not found | Look |
| Wrong side in the placement file | found | | | |
| Outline not closed | found | found | not found | Stop |

This is one planted case of each kind, not an error rate. The check compares files with the board, so a mistake that is already in the board and breaks no rule is not found. A connector that is turned and also routed that way is such a mistake.

Measured on 34 boards (built boards, own designs and KiCad's templates): copper, holes, parts list and placement matched on all 34, with a largest difference of 0.0043 mm in copper and 0.0007 mm in holes. The outline matched on 33. For the template `STM32H7_DevEBox` freppy finds no closed outline, says so, and marks the board as not ready.

## Ready to order?

Each line is Stop, Look or Fine, and "Show" opens the place on the board. A board with a Stop can still be downloaded.

The list covers the files read back, nets that are not routed, KiCad's rule check, the limits of the maker, copper width against the known currents, the state of the circuit, parts without a maker's number, rotation, wire links, and the stack-up of a four-layer board.

- **Muted rules.** A project can silence KiCad's rules. In the copy for this check the rules for open nets, shorts, crossings, clearance, holes and the outline are switched on again and count as errors. A rule that the project lowers to a warning stays a warning. Other silenced rules stay silent and are named under Look.
- **Excluded messages.** What you excluded in KiCad is shown under Look with its text, not as Stop.
- **Open nets and shorts, read twice.** freppy also finds both from the copper itself, so a rules file cannot hide them. On 46 boards its count of open connections was the same as KiCad's on every board (wire links, which KiCad does not know, are taken into account), and it reported no short where KiCad had none.
- **Parts of the schematic.** A part that the schematic has and the board lacks is a Stop, unless it is marked as not fitted or not on the board. Parts that share a reference, such as three logos called `REF**`, are a Stop too, each named with its footprint and place.
- **Small mask openings.** Less than half of a pad free is a Stop. Between 50% and 90% is a Look, because some footprints want it.
- **Text in copper.** freppy does not hold it. KiCad marks it in the files, so it is taken out of the comparison and shown under Look.
- **Small gaps without a maker.** With "Any maker", different nets nearer than 0.05 mm are a Stop and nearer than 0.1 mm a Look. A solder jumper that joins its own pads is left out.
- **Pieces.** An outline with more than one separate piece is a Look.
- **Values.** The parts list has the value of the schematic. Parts whose board shows another value are a Look.
- **Solder mask.** KiCad's rule check skips a zone on `F.Mask` or `B.Mask`, though it opens the mask like a drawing and solder can then join two nets. freppy draws each filled mask zone of the board as a polygon in the temporary copy that KiCad checks, so the bridge is reported with the name of the zone. A zone inside a footprint is left out, because KiCad 9.0.7 plots no opening for it.
- **Rotation.** A maker can draw a part turned against KiCad's drawing, and then it is soldered on turned. Neither maker publishes a rule for this, so freppy does not guess. Compare each part with the maker's preview, enter the turn if there is one, and choose "I compared it". freppy remembers it for this maker, footprint, part number (or value) and side.
- **Rotation on the bottom.** This stays open even after a comparison. The file has KiCad's own angle. Two tools for JLCPCB use opposite signs ([one](https://github.com/bennymeg/Fabrication-Toolkit/issues/101), [other](https://github.com/Bouni/kicad-jlcpcb-tools/issues/636)), and in the second report users say that the preview looked right while the maker asked for another angle. Ask the maker to confirm these parts.
- **Board against circuit.** For a build the copper is compared with the planned circuit, and for a KiCad project the nets with the schematic. Without either, the line says that this was not checked.
- **Current.** Only currents recorded in the plan of a build are used. For other boards the line says that this was not checked.
- **Circuit.** Passing the rule checks does not prove that a circuit works.

## 3D

The view is made by KiCad and drawn with three.js, which is loaded only when the view is opened. Drag or use the arrow keys to turn, and the wheel or `+` and `-` to zoom. Parts without a 3D model are listed with the reason. A green solder mask is drawn dark.

The first picture took 2.0 s and 2.3 s on two small boards and 0.8 s when it was made before. KiCad needs 6.4 s for the export of a larger board with a 16 MB model, so there it takes longer than 5 s.

## Makers

The board is checked against every machine profile in freppy. For a machine that cannot make it, the list says what is too small and where. Poured areas are not measured here. On a built board "Lay out again" makes a new layout for that machine without a model call, and the old one stays. If the board has more layers than the machine can make, the button names the lower number and the new layout uses it. Tried on three builds: one with four layers became boards of 2 layers and of 1 layer, and two others became boards of 1 layer. All four new builds passed their checks. They took 32 to 94 s on a busy computer (load 20 to 46).
