# Finish: the rest of a half-done board

The tab Finish, the command `freppy finish` and the chat action `finish_board` take a KiCad board, or a board that freppy built, and do up to three things on a copy:

| Switch | Does |
|---|---|
| Routes | lays the connections that are still open, all or chosen nets |
| Ground vias | joins ground areas along the board edge and across the board, and adds a via near ground pads of chips |
| Texts | moves reference texts that lie on a pad, a hole or another text, stick out over the edge, or are upside down |

Everything that was there stays. No model is called and nothing leaves the computer.

```
freppy finish BOARD --out DIR [--routes] [--vias] [--texts]
freppy finish BOARD --out DIR --look
```

Without a switch all three run. `--look` only lists what is open. More: `--net NAME` (can be repeated), `--ground`, `--spacing` in mm, `--under-parts`, `--both-sides`, `--thinnest`, `--seconds`. The folder must be new or empty. The exit code is 1 if something stays open or KiCad finds a new error, 2 if nothing could be written.

In the tab, "Preview" shows the result over the board. "Undo" goes back to the preview before. "Write a copy" makes a new folder `<board>-finished` beside your board; nothing is overwritten. For a board that freppy built, "Save as version" stores a new version of the build. It is refused, with the reason, if the board breaks a rule that the editor would name too, such as copper too thin for its current. KiCad's check comes on top. A version does not keep moved texts; the download does.

## Which rules hold

- The net classes, patterns and limits in the `.kicad_pro` file, with the larger clearance of two classes, as in KiCad.
- The clearance that a footprint asks for around its own pads.
- Rule areas, also those that forbid only vias. Copper to edge, hole to hole and hole to copper.
- New tracks take the width that the net already has, or that of its class. If that does not fit, narrower down to the thinnest track on the board; the result names such nets.
- Ground vias stay out from under parts and out of areas of other nets, unless you allow the first with "Under parts".

- If all copper so far is on one side of a two-layer board, new tracks stay on that side and get no vias. The result says so, and "Use both sides" (`--both-sides`) allows the other side.

For a board that freppy built, more is known:

- A board for a machine with one copper side gets tracks on that side only. Wire links count as connections. KiCad counts them as open, and the result says that.
- A net whose current the plan names gets tracks wide enough for it, narrower only on the last 2 mm to a small pad. If there is no room, it stays open and the result names the width and the current.
- Tracks have to join every pin, also where a poured area already does. Such pins are listed as open.

If the board file or its rules change after a preview, that preview is never handed out. The tab says so and makes a new one.

KiCad checks every result before it is shown. Copper that it objects to is taken out again, and another way is tried. The result lists anything new that is left.

## What stays open

Each connection that cannot be laid is listed with what blocks it, where, and ways out: a thinner track, a smaller via, another layer, moving a part, or letting named tracks be laid again. "Tried, works" means that a search with this one change found a way. The others are guesses.

Routing can cut a ground area in two. Those pieces are joined again, or listed as open.

## What is proven

- Unchanged: a separate reader compares the file before and after, item by item, and stops if anything but new copper, area fills or moved reference texts differs. In the trials KiCad's own list of items was compared as well.
- Rules: KiCad's design rules check before and after, on the same file.

The trial removes 20% of the track pieces with a fixed seed and lets Finish put the rest back. A board counts as complete if no more is open than on the original, nothing else changed and KiCad finds no new error.

| Boards | Complete |
|---|---|
| 13 boards built by freppy, 3 seeds, the third with vias and texts | 39 of 39 |
| 9 built boards with a chip whose footprint asks for its own clearance, 2 seeds | 18 of 18 |
| 7 public boards made by people, 3 seeds, the third with vias and texts | 17 of 21 |

The last public row and the first row were measured before the rule for a footprint's own clearance was added. After it, only the three hardest public boards were run again, with two seeds.

- Built boards took 2 to 12 s, public boards 5 s to about 4 minutes. The computer was busy with other work, so the times are rough.
- Track length on built boards was mostly 0 to 9% below the original, at most 18% above. On public boards it was mostly between 7% below and 22% above; one run was 55% above.
- The four misses are on two boards, 816-v2 and NixiePM. One or two connections stay open there, mostly ground pads that a cut-up area no longer reaches with enough spokes.
- On 816-v2, the largest board, the last run with vias and texts left 1 of 163 connections open. KiCad also gave two new warnings "track has unconnected end". Both are on tracks of the original board, so Finish leaves them.
- 12 real builds with their plans, 20% of the tracks removed: all 12 could be saved as a version that passes, with routes only and again with vias and texts.
- KiCad's own area fill sometimes crashes, on NixiePM in 2 of 24 equal tries. It is now tried up to three times. A missing font in the board does no harm.

`tests/features/finish/trial.py` repeats the trial on any board.

## What is a trial, and limits

- Ground vias and texts keep the rules, but nobody has measured that the vias improve a board.
- New tracks go on the outer layers. An inner layer is used only for short bridges, and only if it carries tracks already.
- No length matching, no differential pairs, no impedance. Route such nets by hand and choose the others.
- Rules in a `.kicad_dru` file are known only to KiCad's check, so a track that breaks them is taken out again. Net class patterns written as regular expressions are not read; the result says so.
- KiCad may warn about a free end of one of your own tracks, if the connection was made elsewhere.
- Only reference texts move, and only faulty ones. Texts of locked parts stay.
