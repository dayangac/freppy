# Blocks

A block is a small circuit that is finished: parts, values, connections, placement and track widths, with the document and the page behind each number. A build picks blocks by name and joins their ports. The model designs only what no block covers, and it cannot change the inside of a block.

## What is proven and what is a trial

- **Checked by code** means: the pins exist in KiCad's symbol and footprint, each quoted number stands on the cited page, values are standard sizes, ratings have margin, the circuit checks find nothing, and a small board of the block alone passes KiCad's DRC on two layers at two makers.
- It does not mean that the block was built. No block has been built or measured yet, and no person has read one against its sources. Only a person can set those two states.
- It is not shown that blocks make builds better. The test was stopped early and counts as not passed; see [Result](#result).

## The blocks

| Block | What it does | Limits |
|---|---|---|
| `usb-c-5v` | 5 V from USB-C, no data | up to 3 A if the source gives it |
| `usb-c-data` | 5 V and USB 2.0 data with surge protection | as above; line impedance is not calculated |
| `ldo-3v3-ap2112k` | 3.3 V, small | 6 V in; 0.27 A from 5 V, 0.5 A from a lithium cell |
| `ldo-3v3-ap7361c` | 3.3 V, 1 A type | 6 V in; 0.45 A from 5 V |
| `buck-5v` | 5 V from 7 to 28 V | 1.5 A |
| `buck-3v3` | 3.3 V from 5.5 to 28 V | 1.5 A |
| `rp2040` (draft) | RP2040 with flash, crystal, BOOT button | needs 3.3 V, 0.2 A; not offered to builds |
| `esp32-s3` | ESP32-S3-WROOM-1 with BOOT and RESET | needs 3.3 V, 0.5 A for a moment |

`oshpark-2layer` cannot make the module's 0.2 mm holes, so `esp32-s3` is checked at `jlcpcb-2layer` and `pcbway-2layer`, and a build for OSH Park is not offered it.

`rp2040` is a draft. Alone it passes at `jlcpcb-2layer` (9 of 12 layouts legal, KiCad accepts one). At `oshpark-2layer`, with tracks and gaps of 0.1524 mm, the router finished none of 64 layouts in four placements; the best left one flash line open. Two makers are the rule, so it is not offered.

## In a build

Blocks are off in the chat, on the page and on the command line. A build gets one only when a person asks for it. In the chat, name the block (`add_block`); on the command line, use `--block <id>`, or `--block all` for every checked one. A build with blocks starts without a plan first, and a plan cannot take blocks.

1. The model sees each block with its ports, ranges and parameters, and names the ones it wants as B1, B2 and so on.
2. A block is known by its id, or by its exact title if only one block has it. Code works out the values. A block outside its range is refused with the reason, and the model tries again.
3. The netlist joins ports, such as `B1.VOUT`. Code adds the inner nets, open pins, currents and placement rules.
4. Code compares voltage and current on each net that joins blocks: too much load, a wrong voltage, or two supplies on one net are sent back.
5. The board then goes through the same checks as any other.

The reviewer still sees everything. An objection that touches only the inside of one block becomes a warning, because the netlist cannot act on it.

## Add a block

1. Collect the maker's documents. Draw the circuit from their facts. Copy only from a source whose licence allows it, and then fill in `notice`.
2. Write `src/freppy/features/blocks/data/<id>.json`; the form is in `model.py`, and an existing file is the best example. A string such as `$load_a` refers to a parameter or a calculated value. Formulas come from the list in `formulas.py`; a new one needs a test with a value worked out by hand.
3. Give each part, port and parameter a fact with source, page and the exact words, or a choice with your reason.
4. Run `freppy blocks check <id>` until it passes, then again with `--save`. This writes the record that makes it "checked by code". Any later change to the block makes it a draft again.
5. A person who has read the block against its sources writes name and date into `person` of `records/<id>.json`. After a board was built and measured, `measured` says which one.

## The test

Written on 29 December 2026, before any counted run. The first plan compared all six known descriptions. Four of them cannot use any block, so it would have measured mostly chance. The lead replaced it before a counted run and wrote the four new descriptions.

**Question.** Do builds get better when they may use blocks?

**Same for both arms.** The default build model, seed 0, 32 layouts, `jlcpcb-2layer`, the same code. The only difference is `build(blocks=...)`. Without it, prompts and schemas are the same to the byte as before the feature. The arms run mixed. At most $0.90 per run and $12 in all, trial runs included. Only blocks that passed their checks are offered, so `rp2040`, a draft, is not. A run above $0.40 stops the rest until a person has decided.

**Main set, gives the verdict.** `lipo`, `logger`, `pico`, `wireless`, `cabinet` and `car`, word for word in `tests/features/blocks/trial/descriptions.json`. Two rounds, 24 runs. A round counts only when it is complete.

**Harm check, not part of the verdict.** `buttons`, `power12`, `clock` and `motors`, once each with blocks on offer. It shows whether a block is forced in where none belongs.

**Good** means all of these:
- freppy finds a legal layout and KiCad's DRC gives no error on it. As in the app, the best layout that KiCad accepts counts.
- The copper carries the currents that follow from the description (charger 0.5 A, module 0.5 A, cabinet 2 A) at most 20 °C warmer by IPC-2221. The numbers are the same for both arms.
- Each line of the checklist holds. The checklist is code: `tests/features/blocks/trial/checklist.py`. It follows the descriptions and the datasheets, and asks about pin names and values, never about blocks.

**Verdict.** Blocks pass if at least 3 more of 12 boards are good than without, and no description gets worse in more than one run. Otherwise they do not pass.

**Blind judging.** `judge.py blind` gives the boards random numbers, hides net names that only a block makes, and writes its verdicts before `judge.py open` tells which arm made which board. Someone who knows the blocks could still guess from the parts; the verdict comes from code, so a guess cannot change it.

**Unknown chips.** If a board uses a regulator or converter that the checklist does not know, its numbers are looked up in the datasheet and added while the judging is still blind, and every board is judged again. The numbers of the known chips that decide a verdict are checked against the datasheet too.

**Limits set by reading, before the runs:**
- `cabinet` takes 24 V plus 10 %. `buck-5v` stops at 1.5 A and the Raspberry Pi needs 2 A, so the honest use is no block.
- `car` counts 14.4 V as normal. Surges must be clamped below what the regulator takes for a moment, or it must take 40 V. No block does this, and none was changed for it.
- `pico` needs two rows at opposite sides with at least 20 GPIO together.
- For `lipo`, "battery polarity is marked" and "heat was considered" cannot be read from a netlist and are left out.

**Trial runs.** One `lipo` run per arm was started before this plan was settled, to learn the price: $0.345 without and $0.380 with blocks. They are not counted.

**Change of the price limit.** At 23:33 on 29 December 2026 the limit for one run went from $0.40 to $0.80, for both arms and all descriptions, because an older `logger` run had cost $0.59. This was before any counted `logger` run and without looking at results; only the prices were known. The hard stop for everything stays at $11. The frozen code is unchanged: the limit is set from outside, and no finished run is repeated.

**Pause.** The series stood still from 23:35 to 00:02 after round 1 of `cabinet` with blocks. The first three runs went through the queue for heavy jobs, the others ran beside other work on the computer. The two arms of a description always follow each other.

**Frozen code.** All counted runs use one copy of `src` and `trial`. SHA-256 over the sorted list of its files and their SHA-256: `aa1efe8d0e99916e8a5cf215b3791115960c0497e54eade7a2b4064f6bfc068e`.

## Result

**Not passed. Stopped early, after 9 of 24 runs.** The ninth run cost $0.93, above the limit of $0.80, so the series stopped itself. The lead then ended it on 30 December 2026 after seeing the interim numbers: the boards without blocks were already good in most descriptions, so 3 more good boards of 12 could hardly be reached, and the remaining money would only have confirmed that. That count was 4 of 5; by the rules fixed beforehand it is 3 of 5, so the goal was less out of reach than it seemed. Whether blocks help is open, not answered. No round is complete, so by the rule above none counts. `pico` with blocks, all of `logger`, the second round and the harm check never ran.

| Description | Blocks | Good | Why not | Blocks used | Cost | Time |
|---|---|---|---|---|---|---|
| `lipo` | without | yes | | | $0.38 | 372 s |
| `lipo` | with | yes | | `usb-c-5v`, `ldo-3v3-ap2112k` | $0.31 | 237 s |
| `cabinet` | with | yes | | none | $0.30 | 204 s |
| `cabinet` | without | no | the switch node carries 2 A on a 0.2 mm track | | $0.62 | 592 s |
| `wireless` | without | yes | | | $0.53 | 214 s |
| `wireless` | with | yes | | `usb-c-data`, `ldo-3v3-ap7361c`, `esp32-s3` | $0.13 | 251 s |
| `car` | with | no | no board, see below | none | $0.26 | 87 s |
| `car` | without | no | SDA and SCL end at the plug, see below | | $0.17 | 129 s |
| `pico` | without | yes | | | $0.93 | 984 s |

Good: 3 of 5 without blocks, 3 of 4 with. The nine runs cost $3.62, and the two trial runs $0.72 more. These are single runs. They do not show that blocks make boards better, cheaper or faster. The good `cabinet` board with blocks on offer used no block at all.

**Read by hand afterwards:**
- `car` without blocks has all that the description asks for: input, 3.3 V, four-pin plug with pull-ups, LED and a surge clamp. It fails one line only, that SDA and SCL go on to a controller or another connector. The description names no controller, so that line is a strict reading of ours. Without it the count is 4 of 5. The line was fixed before the runs, so the table keeps it.
- `pico` without blocks is good. The flash, crystal, USB, core supply, buttons and both pin rows are joined as they should be.
- `cabinet` without blocks is legal for KiCad, but the only copper from the converter to the coil is 0.2 mm wide, so it stays not good.

**Not blind in one point.** `wireless` without blocks used an AP2114H-3.3, which the checklist did not know. Its numbers were added from the datasheet (1 A, dropout at most 750 mV at 1 A, 4.7 µF at both ends) after the arms had been opened, not before as planned. All boards were judged again; only this verdict changed, from not good to good.

**The lost `car` board.** The model named the block by its title, "3.3 V from 12 or 24 V (buck converter)", because the netlist step showed it only the title. That was refused, and with a second correction of `vin_v` the tries ran out. The exact title is now accepted. The run was not repeated.
