# Why it failed

The tab "Why it failed" says in plain words why connections of a board stay open or why no layout was found, points at the spot, and offers changes that it has tried. Code does all of it. No model is asked and nothing costs money. The board that is looked at is never changed.

```
freppy why build:ID                          the layout of a failed build that came nearest
freppy why build:ID:LAYOUT --seconds 120     one layout, with more time
freppy why board.kicad_pcb --machine mill-1-64
freppy why build:ID --take 1                 makes the first offer a new version (--json)
```

In a chat: "why did it fail?", then "take the second one". The command ends with 1 if there is a cause and no offer, and with 2 if something is asked wrongly.

## The cause

For each open connection, up to six, freppy takes one thing at a time away from the board, in thought only, and looks whether a way opens: a keep-out area, a hole, the tracks of one net, a part, the board edge. What opens the way is named, with the place, the room that a track needs on the chosen machine and the room that there is. Other answers are:

- **There is a free way, but no track was laid.** The search ended too early.
- **Needs a wider track.** A thin track would fit, but not one for the current that was stated.
- **Has to cross another net.** There is one copper layer, and the other net finds no other way either.
- **No room.** The parts do not fit, or one is longer than the board.
- **The machine cannot make the pads of a part.** No layout mends that, so none is tried.
- **A fault of the circuit, or a part that the project does not allow.** No layout mends that either.
- **No track was laid on this layout.** It was never routed, so its open connections are not listed one by one.
- **A fault that KiCad found**, one line each, such as two nets that are too close, with the gap.

If several things shut the way together, all are named.

## The offers

Tried in short turns until the time limit, 60 s unless you choose another: route again, move or turn one part, exchange two, place all anew, a larger board, another copper layer. On a machine with one layer the router may add wire links; each is counted as a cost. For your own board a thinner track than its net class asks for is tried too, and said.

- An offer is shown only if the whole board passed freppy's checks and KiCad's DRC. What was not tried is not offered.
- Each offer names its price: mm, layers, wire links. The cheapest is first.
- If an offer goes against something you asked for, such as the board size or the place of a part, it says "Gives up" and what.
- A limit of the machine or a width for a stated current is never loosened.
- "Use this" makes a new version of a build, which KiCad judges again. Of your own board it writes a copy in a new folder.
- On your own board, holes and connectors at the edge are not moved, because nothing in the file says why they sit there. Only a rectangular board without rounded corners is made larger.

## What was measured

Boards made to fail for a reason known beforehand, on `jlcpcb-2layer`, its one-layer form and `mill-1-64`. Each was first laid out by the normal search, which failed, and again with the cause taken away, which passed. They are in `tests/features/why/failing_boards.py`.

| Set | Boards | True cause named first | Solved, DRC clean | Marked "works", refused by KiCad |
|---|---|---|---|---|
| Used while writing this | 13 | 13 | 11 | 0 |
| Made afterwards, run once | 4 | 4 | 4 | 0 |
| Board files with one open connection | 2 | 2 | 2 | 0 |

- The first run on the 13 boards named 8 causes rightly (one of the other 5 was a mistake in the test board, which did have a way). The faults were repaired and the same boards run again, so the 13 say less than the 4.
- Most of these small boards were solved by 2 mm more height. The parts were held in place on purpose, which leaves few other ways.
- Not solved: a chip whose pads are closer than the tool, which no layout can solve, and 13 parts on 20 x 16 mm for the mill, where 60 s are too short.
- Time to the first offer: 1.6 to 34 s for the 13 boards and 7 to 23 s for the 4, on a laptop with its lid closed, slowed by the system, at a load of about 4.

No board was milled or ordered.
