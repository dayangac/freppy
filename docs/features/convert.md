# Parts converter

Takes a component footprint from almost anywhere and writes it in the format you need. Every file it writes is read back and compared with the source, pad by pad.

## Use

- Page: "Parts" in the sidebar. Search the installed libraries or drop a file. The views are Part, Code, Checks and Compare. The address keeps the part.
- Command: `freppy convert SOURCE --to FORMAT`. `SOURCE` is `Library:Part`, a library such as `Package_SO`, a file or a folder.
- Chat: "convert Package_TO_SOT_SMD:SOT-23 to tscircuit", or the reference of a part of the open board. The action `convert_part` writes a new file in `converted/` and never replaces one.

```
freppy convert Package_TO_SOT_SMD:SOT-23 --to tscircuit
freppy convert Package_SO --to tscircuit --out DIR
freppy convert LIB.lbr --part NAME --check --symbol Device:LED
freppy convert Package_TO_SOT_SMD:SOT-23 --compare Package_TO_SOT_SMD:SOT-23-5
freppy convert LIB.lbr --part NAME --save MY_NAME
```

With a whole library, a part that fails never stops the others, and the end lists what failed. A file that exists is never overwritten. The exit code is 0 when every part is exact, 1 when some differ, are not proven or were refused, and 2 for an error.

## Inputs

| Format | Read by | What is not read |
|---|---|---|
| KiCad `.kicad_mod`, `.kicad_pcb` | own reader | texts, 3D models; from a board also the silkscreen |
| Eagle `.lbr`, version 6 or newer | own reader | texts, keep-out areas, own mask and paste areas, 3D models |
| EasyEDA component JSON | own reader | silkscreen arcs, texts, 3D models |
| Altium `.PcbLib` | KiCad's own importer, so KiCad must be installed | what KiCad leaves out |
| tscircuit `.tsx`, circuit-json | own reader | pads that are not written out, such as `footprint="soic8"` or pads from a loop |
| SVG-PCB part | own reader | pads made by code |
| `pcb.py` class of the first freppy | own reader | parts that need more than its drawing functions |
| FRep program, Python or JSON | own reader | mask, paste and silkscreen |

Files are data. No code in them is run: Python is read as a syntax tree, and JavaScript only as plain values. XML with entities is refused, a file may have 30 MB, and a part 3000 pads.

An Eagle pad without a size gets Eagle's default ring, and a warning says so.

## Outputs

| Format | Refused | Left out |
|---|---|---|
| `kicad` | nothing so far | texts, 3D models |
| `frep`, `frep-json` | nothing so far | mask and paste openings, silkscreen |
| `tscircuit` | slots at a slant, copper around an unplated hole | own mask and paste sizes |
| `svg-pcb` | inner layers | paste, courtyard, silkscreen |
| `pcb.py` | inner layers, very complex outlines | courtyard, silkscreen, mask and paste |
| `svg` | nothing so far | mask and paste openings |

The page and the summary name what was left out of each file.

## Proof

"The copper is the same" means that no edge of any pad or hole lies more than 0.002 mm from the source, measured both ways, and that no pad is missing, added or renamed. Curves are cut into straight pieces that stay within 0.0005 mm.

- `kicad`: KiCad itself reads the file.
- All others: a second reader in freppy that shares no code with the writer. That is weaker than the real tool, so a sample was also given to the real tools, below.
- A file that cannot be read back is marked "not proven". Without KiCad, or with KiCad 11, which has no Python to measure with, that is every `kicad` output.

The proof covers copper, holes and pad numbers. For `kicad` it also covers which pads have mask and paste. It does not cover silkscreen, courtyard, or whether the source itself is right.

### Measured

2026-12-29, KiCad 9.0.7, up to 5 random footprints from each of the 155 installed libraries.

728 footprints were picked. 13 have no pads, so 715 were converted.

| Format | Exact | Differs | Refused | Read back by |
|---|---|---|---|---|
| `kicad` | 715 | 0 | 0 | KiCad |
| `frep` | 715 | 0 | 0 | second reader |
| `frep-json` | 715 | 0 | 0 | second reader |
| `tscircuit` | 711 | 0 | 4 | second reader |
| `svg-pcb` | 715 | 0 | 0 | second reader |
| `pcb.py` | 715 | 0 | 0 | second reader |
| `svg` | 715 | 0 | 0 | second reader |

This compares each file with the part as freppy read it. When KiCad reads both the library's own file and the one written by freppy, 700 of 715 agree within 0.002 mm. The other 15 differ by at most 0.0056 mm, all on pads with a free outline.

Lines drawn with a pen of less than about 0.0002 mm are dropped from KiCad pads when they are read. One part of the sample needed this.

Judged from outside:

- `tscircuit`: the real renderer drew 575 parts, up to 4 from each library, and all were exact. For 6 of them it also reported its own clearance errors.
- Eagle: 942 parts from 9 libraries of one maker, compared with KiCad's Eagle importer: 932 exact, 0 differ, 9 could not be matched by name, and 1 has no pads.

- `pcb.py`: a part with every kind of pad is drawn by the real functions of `legacy/pcb.py` in the tests. The FRep program is run there as well.
- EasyEDA: one file made for the tests, with nine kinds of pads and holes, agrees with KiCad's importer. No file from EasyEDA itself was tried.
- Altium: 8 libraries of one collection were read by KiCad and shown. Nothing else judged them.
- SVG-PCB files were not opened in SVG-PCB itself.

Repeat with `FREPPY_CONVERT_SAMPLE=5 pytest tests/features/convert/test_formats.py -k sample -s`.

## Checks

They look for a missing courtyard, mask or paste, holes drilled twice, and pin numbers that run clockwise from above. With a KiCad symbol they also compare the number of pins, the pin names, and plus and minus. "Wrong" is sure; "look at this" is for you to decide.

Tried on KiCad's own libraries. Of 2558 chip packages, 6 run clockwise, and all 6 say so in their names. Of 2997 symbols with their own footprint, 19 have pins without a pad, 119 have pads without a pin, mostly unconnected ones, and none has plus and minus swapped.

## My parts

"Add to my parts" writes a KiCad file to `.freppy/parts/project.pretty` in the workspace. `search_parts` finds it at once as `project:NAME`. It never replaces a library part, and one of yours only when you say so. A part that KiCad reads differently is not saved.

## Datasheets (a trial)

Drop a PDF and name the package. The page first shows the price range; nothing is sent before you click. The PDF goes to the maker of the model. The result stays "not confirmed", also in the saved file, until you tick that you compared it.

Two sheets were read through the page: a VQFN-24 for $0.12 and a QFN-20 for $0.12. In both, the pads came from a KiCad footprint that agrees with the reading, and the page says so. The price range is an estimate and not a limit.

## Licences

KiCad's libraries are CC-BY-SA 4.0 with an exception for finished designs. They are read from your install and are not part of freppy. If you pass a converted KiCad part on by itself, name KiCad and keep the licence. The page and the command say this too.
