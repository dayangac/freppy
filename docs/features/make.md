# Make: a board on a desktop mill or laser

The tab Make, the command `freppy make` and the chat action `mill_board` write the files for a board that is milled or lasered at home. freppy only writes files. It never talks to a machine and never changes the design.

Feeds, speeds and depths are starting values. Check them for your own machine, tool and material before you cut.

## What you get

| File | For |
|---|---|
| `<board>-traces-top.png`, `-traces-bottom.png` | mods: white copper stays, black is milled. The bottom is mirrored left to right |
| `<board>-holes.png` | mods: holes black on white |
| `<board>-outline.png` | mods: board white on black |
| `.rml` | Roland SRM-20, own tool paths |
| `.nc` | GRBL mills, own tool paths as G-code |
| `<board>-steps.txt` | order of work, result of the check, source of each starting value |

All files of a board share one frame, so X and Y zero stay the same for the whole job: the lower left corner of the frame, which is the board plus a margin. Z zero is the top of the copper, and cuts have a negative Z.

## mods

[mods](https://modsproject.org) comes from the MIT Center for Bits and Atoms. "Open in mods" opens the program for the chosen machine in a new window and hands over the picture. This happens only on the click. The picture goes from your browser to that window, freppy sends nothing itself. If mods does not answer within 30 seconds, the picture is downloaded and the page names the buttons to press.

The address can be changed to a mods copy on your own computer, such as `https://localhost:8081/`. The README of mods describes the install.

Do not trust the presets in mods blindly. Its G-code program once listed the 1/64 inch tool as 0.0312 in instead of 0.0156 in ([work item 41](https://gitlab.fabcloud.org/pub/project/mods/-/work_items/41), now closed), and an old local copy may still do so. The page and `<board>-steps.txt` give tool width, depth and picture size in mm for each picture, to compare before you press "calculate". For a V-bit the tool width is the width of the cut at the surface.

Machines with a program in mods: Roland SRM-20, MDX and iModela, GRBL and other G-code mills, Makera Carvera, Carvera Air and Z1, Carbide Nomad, Bantam Tools, ShopBot, and laser cutters from Epilog, Trotec and others. freppy writes own tool paths only for the SRM-20 and for GRBL.

## The check

freppy reads each finished trace file back, removes the cut width from a grid with 0.02 mm cells (coarser above 120 x 120 mm) and counts the pieces of copper that are left. The page lists:

- nets that stay joined, with each gap that is too narrow for the tool,
- nets that are cut in pieces or milled away,
- tracks that end up thinner than the profile of the machine allows (0.4 mm for a 1/64 inch mill).

If a gap is too narrow, take a finer tool, let the tool cut into the tracks ("Cut into tracks", `--bite`), or lay the board out again for the mill. The last one is free and only possible for boards that freppy laid out.

For a machine with no own tool paths the check uses freppy's paths for the same tool. What mods makes from the picture can differ a little.

A file is thrown away with an error if the tool would move fast below the surface, leave the frame, go deeper than asked, or enter the material without the spindle.

Where one layer is not enough, freppy bridges nets with parts of the value "wire link". The check counts such a link as a connection, and the steps say which links to solder in and where. Only a net that stays open even with its links is reported as being in pieces.

## Limits that protect the tool

freppy refuses to write files, and names the allowed range, when a setting or the board does not fit.

- Board thickness: the file is only believed from 0.4 to 3.2 mm. Anything else must be set by you ("Board thickness", `--thickness`), after measuring.
- Holes and outline may not go deeper than the cutter can cut. For the 1/32 inch cutter that is 2.36 mm, for others three times the width, unless you give the real length ("Cutting length" of an own tool, `--cutter-length`).
- Cut and lift together must fit the up and down travel of the machine: 60.5 mm for the SRM-20, 40 mm where nothing is known. An SRM-20 job must fit 203.2 x 152.4 mm.
- One pass goes at most as deep as the cutter is wide. Without a setting of yours, thin cutters take smaller steps, and flat tools under 1/64 inch a slower feed.
- Feed and plunge: 0.1 mm/s up to 20 tool widths a second, at most 10 mm/s for a V-bit and 30 mm/s for any tool. If two tools are used, the thinner one counts.
- Spindle: 1000 to 60000 rpm for G-code. The SRM-20 takes its speed from VPanel.
- Trace depth: at least 0.035 mm, the usual copper thickness, at most the width of a flat tool and half of the board.
- Lift: 0.5 to 20 mm above the copper.

The command, the page and the chat use the same check. These limits catch gross mistakes. They do not prove that a value is good for your machine.

## Command

```
freppy make BOARD --machine srm-20 --tool 1/64 --out DIR
```

`--tool` takes `1/64`, `10mil`, `v60`, `v40`, `v30`, `laser`, a diameter in mm such as `0.3`, or a V-bit as `v<angle>/<tip in mm>`. The folder must be new or empty. The exit code is 0 if every net comes out right, 1 if not, and 2 if no files could be made.

## What is proven

Measured on 2026-12-29 on 16 single-sided boards of one person and two small two-sided test boards. The judges are KiCad's own exports, drawn by librsvg, which share no code with freppy.

- Trace pictures at 1000 dpi: on 14 of 16 boards no pixel is off by more than one pixel at an edge. The other two hold copper text, see below.
- Holes: all 27 holes and slots on the three boards that have some match KiCad's drill files with no differing pixel. Outlines never leave KiCad's edge line.
- Tool paths, SRM-20 with a 1/64 inch mill and GRBL with a 40 degree V-bit: the cut was drawn by librsvg from the file text and laid over KiCad's copper. Each net kept its pieces and no two nets were joined, except on the two boards where freppy names the same joined nets itself.
- Hand-over: a copy of mods on this computer took the picture in Chrome and showed the right size (26.11 x 32.41 mm) and 1000 dpi.
- Hand-over to modsproject.org itself, in Chrome: the SRM-20 PCB program opened and took the traces picture of a one-sided board, 857 x 1491 pixels, 21.768 x 37.871 mm at 999.998 dpi. No paths were calculated there. For the other machines only the addresses of the programs were checked.
- Paths that the local copy of mods made from these pictures: all nets separate on 6 of 6 boards at 1000 dpi. At 2000 dpi two of six boards had two nets joined, so 1000 is the starting value.

## What is a trial

- No file has run on a real machine yet.
- Boards with two sides: nothing checks that the turned board lies in the right place. There are no alignment pins.
- Lasers: only pictures for mods. The laser settings in mods are yours to choose.

## Limits

- Text and drawings on copper layers are missing from the files. The page says so.
- Zones need a saved fill.
- Milled holes have no copper inside. Vias need a wire or a rivet.
- Holes smaller than the cutter are left out and named.
- Inner layers are left out.
- Times leave out acceleration, so the real job takes longer.

## Sources

All read on 2026-12-29.

- Address of a program, hand-over by `postMessage`, local install: [README of mods](https://gitlab.fabcloud.org/pub/project/mods)
- Polarity and resolution: `modules/read/png.js` and `modules/processes/mill raster/2D.js` in the same project
- Tools, trace depth, hole and outline steps, SRM-20 speed: `modules/defaults/PCB defaults.js`; G-code speeds, spindle and lift: `modules/path/formats/g-code.js`; V-bit: `modules/defaults/vbit calculator.js`; beam width: `modules/processes/cut/raster.js`
- RML-1: Roland "RML-1 Programming Guideline", in the folder `reference` of the same project; travel and resolution: [SRM-20](https://www.rolanddga.com/products/3d/srm-20-small-milling-machine)
- G-code: [GRBL 1.1 commands](https://github.com/gnea/grbl/wiki/Grbl-v1.1-Commands)
- Limits of a 1/64 inch mill: [Fab Academy 2026, Winam](https://fabacademy.org/2026/labs/winam/group_assignment/week8/)
- Cutting length of a 1/32 inch cutter: [Kyocera series 1660](https://www.kyoceraprecisiontools.com/pcb/end-mills/pcb_end_mills_series1660.html), 0.80 mm end mill
- Chosen for freppy, with no published source: the limits above unless a source is named, depth below the board 0.2 mm, tabs, and the fast speed used for the GRBL time

No code from mods is used, only its formats and its starting values.
