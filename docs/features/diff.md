# Changes between two versions

`freppy diff` and the tab "Changes" compare two versions of a design. Costs nothing, and changes no file.

```
freppy diff board.kicad_pro                     # the last commit against the file now
freppy diff HEAD~3 board.kicad_pro              # an older revision against the file now
freppy diff v1.0:hw/a.kicad_pro v1.1:hw/a.kicad_pro
freppy diff old.kicad_pro new.kicad_pro
freppy diff run:ID                              # the original against the repaired copy
freppy diff build:ID:c0001 build:ID:c0002       # two layouts
```

`--json` prints everything, `--no-findings` skips KiCad's ERC and DRC, `--exit-code` exits with 1 if anything differs. In the chat: "what changed since the last commit?"

## What is compared

| | |
|---|---|
| Parts | added, removed, moved, turned, other side, value, footprint, pads, new ref |
| Nets | pins that came or went, new name |
| Copper | tracks, vias and zones, per layer |
| Edge | outline and holes |
| Rules | limits, severities, net classes, custom rules, hidden messages |
| Board | thickness, stackup, mask settings, the whole board moved on its sheet |
| Findings | new, gone, same, from KiCad's ERC and DRC and the code checks |

- A net or part with the same connections under another name is renamed, not changed.
- A track cut in two, or drawn the other way round, is no change.
- A finding that became more severe counts as new.
- Net names that KiCad invents, such as `Net-(R1-Pad1)`, are not reported when they change.

Not compared: silkscreen, texts, 3D models, and how the schematic is drawn. The text of zone fills is not compared either; the zone and its settings are.

Findings are kept in memory until the server ends, and used again only if nothing that decides them has changed: the files, the limits in `freppy.toml`, the machine of a layout, the KiCad version, and your library tables and path variables in KiCad. What is inside the libraries of KiCad itself is not looked at.

## Git

Old versions are read with `git show` into a temporary folder. Nothing is checked out, and no hooks, filters or text converters run. A version is limited in size and number of files. Files kept with Git LFS are refused with a message.

## Proof

- 40 cases with 39 known edits on 6 boards, made with KiCad's own Python or in the text of the project files. `diff` named exactly these. Six of the cases are boards that KiCad only opened and saved: empty result. This judges the structure, not the list of findings.
- 32 boards (19 KiCad templates, 12 built boards, one public board with 348 parts) opened and saved by KiCad 9.0.7: no change, no new finding, none gone.

Trial: these tests save the board and project, not the schematic, because KiCad has no command for that. A schematic saved again by the schematic editor has not been measured. Defaults are those of KiCad 9.0.7; another version may fill in other values.
