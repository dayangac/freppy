# Edit a board by hand

The tab "Edit" changes a finished layout or your own KiCad board in the page. Drag a part and only the tracks it affects are routed again. No model is called, so it costs nothing.

## Use

| | |
|---|---|
| Move | drag, or arrow keys. Parts snap to the grid and to each other |
| Turn, flip, lock | `R`, `F`, `L` |
| Several parts | Shift and click, or draw a box |
| Undo, redo | without limit, also after a restart |
| Tracks | delete those of a net, or route a net again |
| Board | add and move holes, change the edge |
| Clean up | suggests a better layout, with before, after and score. Nothing changes until you take it |

A locked part is not moved by you or by "Clean up". In the chat: "move R3 2 mm to the right and save it as a version".

## What the board says

After each change the list shows what still stands between the board and a finished one: open connections, distances, edge and holes, overlaps, the placement rules of the plan, copper too thin for a known current, and copper areas that hold a pad badly. A board with one of these is never called finished.

"Checking the copper" means that the slow checks still run. You can go on working. On your own KiCad board the saved copper areas are old after a change; KiCad then fills them again and its DRC is part of the verdict.

## Save

- A layout made here is saved as a new version of its build. KiCad's DRC judges the file.
- Your own board is saved as a copy in a new folder. The original is only read. Its schematic is not changed.

If parts, holes or the edge moved, the copy is written as a new file. That loses some things of the original, and the page lists them before you save.

If you change the board, its limits or its rules in KiCad while you have edits here, the page says so. Then nothing is saved until you choose: start again from the file, or keep your edits as a copy of the older board. In the chat, editing and saving wait for that choice too.

## Boards with copper on one side

Tracks are laid on that side only, without vias. Wire links stay, count as connections and are drawn as lines. A part cannot go to the other side.

## Limits

- Boards without an outline, or with pins in the netlist that have no pad, are refused with a message.
- When a net finds no way within its time, it stays open and is listed.
- Tracks are laid with straight pieces and 45 degree corners. There is no push and shove, no length matching and no drawing of single tracks.
- "Clean up" often finds nothing better on a board that is already good.

## Proof

KiCad 9.0.7 judged boards after random sequences of 200 operations, every tenth step.

| | Boards | Checks | Error that Edit missed | Undo gives the first board back |
|---|---|---|---|---|
| Finished boards | 15 | 300 | 0 | on all |
| Boards left broken on purpose | 8 | 100 | 0 | on all |
| KiCad files of a user, saved as a copy | 5 | 96 | 0 | on all, files unchanged |

These are the last runs. Earlier ones found misses, all repaired since: a copper area with too few spokes, a track that only touches a pad, the edge limit of a mill, the room that a footprint asks for, and 0.0002 mm at the board edge. After the last two repairs only the board that showed them ran again; both only make the verdict stricter.

Speed on 14 boards with 6 to 39 parts, in ms. The goal was 50 for the check while dragging and 400 for a drop.

| | Median, by board | Worst |
|---|---|---|
| Check while dragging | 7 to 45 | 105; over 50 on 4 boards |
| Drop where the part fits | 31 to 228 | 2356; over 400 on 5 boards |
| Drop onto other parts | 40 to 572 | 3493 |

The slow drops are on boards with one copper side or with wide tracks for a known current. There the check of the copper after a drop brought one of them to 11 s in all; the page can be used meanwhile.

Trial: the boards in these tests have at most 39 parts, or are small boards exported to KiCad. Large boards of other people were opened, changed and saved, but not judged with long sequences. Touch was tried in a simulated browser, not on a device.
