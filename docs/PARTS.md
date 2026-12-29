# Parts and export

`src/freppy/parts` turns any component into a `PartShape` and a field. `src/freppy/export` writes new KiCad 9 boards and patches existing ones.

## Parts

- `load_part(source)`: a `.kicad_mod` file, `Library:Footprint`, `legacy:Name`, or a circuit-json or `.kicad_pcb` file with `#REF`.
- `search_parts(query, limit)`: installed KiCad libraries and the legacy parts. Descriptions are cached in `footprints.json` in the user cache folder (`FREPPY_CACHE` moves it). The key covers the path, time and size of every footprint file. With the cache the index takes 0.15 s instead of 1.5 s.
- `to_field(shape)`: field tree. Kernel angles turn the other way from `Pad.rotation`, so the sign changes.
- `legacy_parts.json` was made once by `convert_legacy.py`, which is run by hand and never at runtime.
- Library text and datasheets are untrusted data. KiCad's libraries are CC-BY-SA: read them from the user's install, never copy them into the repository.
- Boards have their own pad reader in `ingest/pad_shapes.py`. `test_board_and_library_readers_agree` keeps the two equal.

## Datasheets

`part_from_datasheet(pdf, package, worker)` sends page text and up to four drawing pages. The model reads; the code decides:

- every number needs a quote that is on the page. `quotes.py` ignores drawing symbols and spaces, but compares numbers whole;
- pad sizes, spans and thermal pads must come from the land pattern, not from the package outline;
- a thermal pad that is mentioned but not read, or a dimension without proof, raises `PartError`;
- with a thermal pad, a KiCad footprint that agrees with the reading replaces the generated pads (`prefer_library`), and a warning names it. Its thermal pad is within 0.02 mm; its other pads may differ more. Remove this when enough sheets have been tried.

Live results, 2026-12-29, `claude-sonnet-5-5`, compared with the printed land pattern:

| Sheet | Exact | Refused | Wrong |
|---|---|---|---|
| TI TSSOP-16 | 1 | 0 | 0 |
| TI VQFN-24, thermal pad | 2 | 1 | 0 |
| Skyworks QFN-20, thermal pad | 3 | 0 | 0 |
| Diodes SOT-23 | 1 | 0 | 0 |
| TI SOT-223 | 1 | 0 | 0 |
| Espressif QFN-32, land pattern only linked | 0 | 1 | 0 |

The refused VQFN-24 run gave pin 7 two names. A run of `tests/parts/test_datasheet_live.py -m live` costs about $0.80 and needs the PDFs in the bench cache. BGA, DFN, QFP, chip and header packages have not been tried on real sheets. When a sheet is refused, check first which pages `choose_pages` and `_drawing_pages` picked: that was the cause more than once.

## Export

A repaired board is a patch of the user's file; a built board is written new.

### Patching a source board

`patch_kicad_pcb(design, path, original=None, machine=None)` copies the board at `design.source` to the new file `path` with only the edits put in (`patch.py`). `original` is the design as it was loaded; without it the source is loaded again, which runs KiCad for the netlist. Then call `refill_zones(source, target)` with `.kicad_pro` and `.kicad_dru` beside the source.

- `spans.py` reads the file with the position of every item. All other text stays byte for byte: order, line breaks, unknown items, ids.
- Patched in: tracks, arcs and vias that come or go; the net of a pad; new net declarations; a value; a replaced or added footprint from a library; zone fills. With no edit the result is identical.
- Added items follow the last item of their kind. A changed arc becomes straight pieces, because the model holds only those. Groups lose the ids of removed items.
- The file keeps its own net names, also where the design has the schematic's name. So compare a loaded result by position, not by net name.
- A zone loses its fill when an edit comes within 1 mm, or when a zone beside it does. `refill_zones` takes KiCad's fill only for zones without one, unlike `fill_zones`, which lets KiCad save the whole file.
- A teardrop goes with the track or via it was drawn for, and a note says so. KiCad draws new ones on the next edit.
- The result is read again and compared with the design before it is written.
- `ExportError` instead of lost content: moved parts, removed parts, changed outline, layers or zones, locked copper, tuned tracks, copper drawn in footprints, a footprint that no library has, a name that means two nets, a file that changed since it was read.
- Formats: KiCad 6 to 11 (20211014 to 20261031). New footprints need KiCad 8 or newer. A file keeps the form of the version that saved it. An older KiCad cannot open a newer file, so such a patch is checked by our own reader only, and its zones can only be filled by a KiCad that reads it.
- The schematic needs its own patch, below. Without it, "Update PCB from Schematic" undoes the repair.

### Patching the schematic

`patch_kicad_sch(design, folder, original=None)` writes every sheet of the source project into `folder`, with the edits put in (`schematic.py`, `sheets.py`). It returns `SchematicPatch(files, changed, notes)`. Sheets without an edit are exact copies. When it raises `ExportError`, nothing is written: show the reason and `schematic_steps(original, design)`, the list of changes to make by hand.

- A value or footprint is replaced in its field, in every unit of the part.
- A changed connection: the wire is cut back from the pin to the next junction, label or pin. Labels and power symbols that served only this pin go. Then the pin gets a copy of a power symbol of the net from the same sheet, or a label, with a short wire if the space at the pin is taken. A disconnected pin gets a no-connect mark.
- Proof: KiCad's netlist before and after may differ in the edited pins and fields only. The names of unnamed nets may change; a note says so when that happens.
- Refused: sheets used more than once, added or removed parts, a pin in the middle of its net or on another part's pin, hidden pins, a net that this sheet cannot name with a label, no free room.
- Room is checked against wires, symbols, labels and sheets, not against free text and field texts.
- Formats: KiCad 6 up to the installed version, because that KiCad has to read the result. Power symbols are copied from KiCad 7 files on; older ones get labels.
- KiCad turns a symbol first and mirrors it after that.
- `new_erc(source, folder)` runs ERC on both and returns only what is new in `folder`. It leaves out remarks about symbol libraries.
- A run puts its accepted repairs through this into `schematic/` in the run folder (`engine/schematic.py`); the report names the changed sheets, or gives the reason and the steps.

### Writing a new board

`write_kicad_pcb(design, path, machine=None)` returns notes on what could not be kept. It never replaces a file. Zones are written unfilled: put `.kicad_pro` and `.kicad_dru` beside the board, then call `fill_zones(source, target)`.

- The model decides outline, pads, tracks, vias, zone areas and nets. Everything else comes from the board at `design.source`: footprint drawings (`footprints.py`), board drawings, groups, title block, setup and layers (`carry.py`), zone settings (`zones.py`). Footprints fall back to the installed library, then to a plain form with a note.
- Files from KiCad 8 and 9 are read this way (`source.py`). A newer board goes through KiCad 11's own converter to version 9 first, and the notes name what that leaves out. Without KiCad 11 it is refused. Use this for an edited source board only when a patch is refused, and say what the notes list as lost.
- `Part.label` places the reference text. `silkscreen(design)` lists footprint silkscreen lines in board coordinates.
- `Machine.min_hole_gap` becomes `min_hole_clearance`, which in KiCad means copper to hole.
- `Machine.min_text` and `min_text_width` become `min_text_height` and `min_text_thickness`, which KiCad applies to silkscreen.

Facts about KiCad 9.0.7 that cost time:

- It ignores a Default net class without `"priority": 2147483647`.
- A pad's angle in a board file includes the footprint's rotation. Moving a footprint to the back negates y and the angle.
- Pads may list all 32 copper layers on a 2-layer board, so holes must not add layers to the stack.
- DRC gives a stray track the net of the only pad it touches, so that short is not reported.
- DRC misses a pad beside another pad's hole when the drilled pad comes first in the file. It also stays silent about holes near a track that already has another fault, so `machine.hole_gap` can report more than KiCad.
- It reports `RaspberryPi_Pico_Common_Unspecified` as a library mismatch even when KiCad placed it.
- Some KiCad 9 releases save pad teardrops with `(curved_edges no)filter_ratio 0.9)`, without the opening bracket.
- Plain runs of `kicad-cli` or `pcbnew` rewrite the user's settings. Use `run_kicad_cli` or `kicad_environment`.

### KiCad 10 and 11

Tested on 2026-12-30 with 11.0.0-rc1, which was removed again afterwards. The tests normally run with KiCad 9.0.7.

| What is new | What freppy does |
|---|---|
| A placed footprint says `(transform (translate x y) (rotate r) (scale 1 1))` in place of `(at x y r)` | Both parsers read it as `at`; new parts are written in the form of the file. A scaled part is refused. |
| Pin names in netlists and boards carry the pin number, `SDA_5`, since version 10 | `take_numbers_off` in `ingest/nets.py` |
| A saved footprint file is wrapped in `(kicad_footprint_lib ...)` | `unpacked` in `ingest/sexpr.py` |
| There is no Python, so no `pcbnew` | Zones are filled by `kicad-cli pcb drc --refill-zones --save-board`. Only the fill is taken over, because KiCad saves the file in its newest form. |
| Filling draws teardrops anew and drops those the settings do not ask for | A teardrop without a match is filled to its outline, which is what KiCad 9 did in 607 of 610 cases. The other three were up to 4 % smaller. |
| The command line works without library tables, but then reports every part as unknown | The tables that KiCad ships are used until the user has some |
| The shield of USB-C connectors is `SH`, not `S1` | Blocks follow the installed library |

Measured: 59 real boards read the same before and after KiCad 11 saved them, apart from nets that it gives to drawings on copper and the order of two parts with one name. 4,049 pins of the example projects have the same names, nets and types. Of 170 filled zones, 164 have the same area within 0.2 % and six on one board are 0.2 to 0.6 % larger.

Gaps with KiCad 11: the parts converter cannot let KiCad measure the pads of a `kicad` file, so that file is marked "not proven". KiCad 11 no longer reports text with a thin stroke; freppy's own check does. The final version 11 has not been tried.

Known gaps of new exports: arc tracks become straight pieces and leave their groups; keep-outs without a stored match forbid tracks, vias and pour only; copper drawn as graphics is copied but not seen by our own checks, and a note says so.

## Parts of a workspace

`load_part` and `search_parts` also know `project:NAME` from `.freppy/parts/project.pretty` after `use_project(workspace)`; the engine calls it. Pin names, MPN and Status are read from the file. The Parts page and `freppy convert --save` write there.
