# Swap a part

The tab "Swap a part" compares a part of the board with another one that you have, and makes a new version of the board with it. The comparison is made by code from the circuit, the board file, KiCad's libraries and what you type. No model is asked and nothing costs money. The original is never changed.

```
freppy swap board.kicad_pcb                                    the parts
freppy swap --find AMS1117-3.3                                 search the libraries
freppy swap board.kicad_pcb R1 --value "10k 1%"                the answer (--json)
freppy swap board.kicad_pcb U2 Regulator_Linear:AZ1117-3.3 --facts "input to 15V, dropout 1.3V"
freppy swap board.kicad_pcb U2 --value LDO33 --pins "1 VI, 2 GND, 3 VO"
freppy swap build:ID R1 --value "5.1k 1%" --make               a new version (--anyway)
```

The new part is a symbol or a footprint of the libraries, a part of the project (`project:Name`, also one from the converter), or only another value. In a chat: "I have no 10uF 0805, only 0603".

The command ends with 1 if the part does not fit or KiCad rejects the version, and with 2 if something is asked wrongly.

## The answers

- **No fault found**, which is not a promise that it fits. Every pin has a reason, and every point of the list below is shown or has a note. Below it stands: "Not compared: height, heat, noise and what the firmware expects. Prices and stock are not known here."
- **Does not fit**, with the first reason. No version can be made.
- **Cannot be known**, with what is missing. If a rating settles it, the answer names an example, and a click puts it in the field. A version is made only with "Make it anyway".

A rating that you state counts as true and is marked "you say". One that no rule looks at is named, and the answer is then "cannot be known".

## What is compared

- **Pins**: by their job, not by their number. Another pin order moves the nets. The bar over a name counts, so EN and active-low EN differ. Pins with the same name in two halves of a chip are not mixed. A pin without a name settles nothing.
- **Pads**: the same pads keep the tracks. If only a value is given, the old footprint is assumed, and a note says so.
- **Resistors**: value, tolerance, power. **Capacitors**: value, voltage against the nets, material, plus side, smaller case. **Fuses, inductors, crystals**: value and what is stated about them.
- **Diodes and LEDs**: kind, direction, voltage, current, colour. **Transistors**: kind, pins, voltage, current, gate voltage against what drives it.
- **Regulators**: output, input range, dropout, current, enable pin. **Other chips**: only the same order code counts as the same job. Supply range and signal level are compared if they are known.
- **Connectors**: family, rows, pins and pitch from the name of the footprint.

The ratings come, in this order, from what you type, the value, the entries of the part, stored datasheet facts and the text of KiCad's library. The usual power of a resistor size is used if none is stated, and the answer says "usual".

## The new version

- With the same pads every track stays. With others the new footprint goes to the same spot, and the router of the tab Edit lays its nets again.
- A build gets a new version, which KiCad judges like any other. Its saved circuit holds the new part.
- Your own board gets a copy in a new folder beside it. Old order codes of the part are emptied in the copy. The schematic is not changed, so change the part there too.
- If there is no room at the spot, nothing is saved, and the answer says which parts overlap or how many connections find no way. Other parts are not moved. Use the tab Edit for that.

## What was measured

On five stored builds and four open-source boards. A swap is "wrong" if the board could fail with it or if nothing shows that it is safe.

| Set | Swaps | No fault found | Cannot be known | Does not fit | Refused |
|---|---|---|---|---|---|
| Right, picked by hand | 53 | 42 | 11 | 0 | 0 |
| Wrong, picked by hand | 220 | 0 | 114 | 93 | 13 |
| Wrong, made by code from every part | 3496 | 3 | 1668 | 1714 | 111 |

- The 3 in the last row are right answers: 1 mW is enough for 100k at 3.3 V, and 2.5 V for a capacitor on 1.2 V.
- These are the numbers after repairs. New sets found wrong answers when they first ran: 1 of 40, then 2 of 49, then two kinds of mistake with connectors. Another set may find more.
- A sweep through the symbols of KiCad's library that share a package found one more kind of mistake: a general diode symbol took over the order code of the old part. It is repaired.
- Each mistake has a test in `tests/features/swap/`.
- Making: in 18 tries on real boards, 14 versions or copies were made and KiCad found no new error in them, 3 were refused for lack of room and 1 because the part does not fit. No original file changed.

## What cannot be known

- Whether another chip does the same job. Only its data sheet says that.
- Whether a regulator is stable with the capacitors on the board.
- The current through an LED, a coil or a fuse, and the heat in another package.
- Connectors whose footprint name does not tell the family, the pins and the pitch.

No board with a swapped part was built and powered.
