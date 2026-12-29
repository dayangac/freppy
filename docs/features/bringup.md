# Bring-up: the first test of a board

The tab "Bring-up" gives one sheet for one board: what to look at before power, what to measure, and which number to expect. It also gives the pin table for the firmware. Everything is worked out by code from the circuit, the board file and the datasheet facts that a check has already read. No model is asked and nothing costs money.

```
freppy bringup board.kicad_pcb                  the sheet as text
freppy bringup board.kicad_pcb -o sheet.html    the page to print (--letter for US paper)
freppy bringup board.kicad_pcb -o pins.h        C header (--arduino for a sketch)
freppy bringup board.kicad_pcb -o pins.py       MicroPython constants
freppy bringup run:ID -o pins.csv               the table, for the design of a check
```

In a chat: "how do I test this board the first time?" and "give me the pin header".

## The order

1. Look before power: errors that the checks still report, pin 1, diodes, plus sides, solder between supply pads up to 1 mm apart, jumpers, and pads where the board file differs from the circuit.
2. Resistance between each supply and its ground, power off.
3. Power with a current limit, for each way in.
4. Each supply: where to touch, the value, the range, and where both come from.
5. Reset, boot and enable pins, and clocks.
6. Programming connectors.
7. Buses, LEDs and connector signals.

## Where a number comes from

Every line says "from the circuit", "from the datasheet" with the page, or "not known".

- A voltage comes from the name of the net, the number in the part number of a fixed regulator, a feedback divider with a reference from the datasheet, or USB. A number in a part number counts only for families where the KiCad 9 library calls it the fixed output, such as `AMS1117-3.3`, and for 78xx. In `MP2307-23V` or `LT3045 20V 500mA` it may be a rating, so the voltage is not known.
- If a linear regulator would give as much as it gets or more, less the drop when a datasheet states it, no voltage is given. The line then names the two resistors and their values, because one of them is probably wrong.
- For a divider the pins decide what the reference is measured against: ground if the part has a feedback pin and a ground pin, the output if it has only input, output and ADJ (LM317 and its kin). In every other case the line gives no voltage and says that it is not certain.
- A net such as `3V3_FB`, `5V_EN` or `24V_MON` is a signal and no supply, unless a chip runs from it. The same holds for a longer name, such as `3V3_LEVEL`, on a port of the controller.
- A range comes only from a datasheet: the output accuracy of the regulator, or else the range that the parts on the net accept.
- Without a range the line says so. A reading more than 10 % away (at least 0.3 V) is then called "far off". Both limits, and the 10 Ω below which a resistance is called a possible short, are freppy's own and are named so.
- The current of the board is never given, because the circuit does not state it.

## Entries

Ticks and values are kept in `.freppy/bringup/` of the workspace, one file for each board. If the design changes afterwards, the tab says that the entries are older. A wrong value names the parts and nets to look at, and the first wrong step in order is marked, because later ones often follow from it.

## Pins

- Names come from the nets, made valid and unique. In C and Arduino they start with `BOARD_`, so that they do not clash with names of the cores.
- A direction is given only with its reason: the datasheet, the symbol, an LED, a switch, or the pin at the other end.
- Boot, flash and input-only pins are marked only when the datasheet facts say so. If the pins of the chip were not read, the table says that nothing is marked.
- Arduino numbers exist for ATmega48 to 328, STM32, ESP32, RP2040 and XIAO boards; MicroPython names for STM32, ESP32 and RP2040. Other chips get the C header and the table.
- A wired pin of the controller that gets no name is listed with the reason, in every file and on the page. Pins named as supply or ground are not listed.
- If one package pin carries several ports, such as PB7, PB8, PB9 and PC14, the first one gets the name and the others are named next to it.
- There is no Zephyr overlay. Whether one is right depends on the board definition and driver bindings of the Zephyr tree, and nothing here can prove that.

## What was measured

- A second script that shares no code with freppy read 14 KiCad boards itself and compared the sheets with them: places, nets, sides, pull resistors, LED directions, supply values, connector pins and controller pins. 3149 comparisons, none wrong at the end. On the way it found missing USB connectors on one board.
- After the repairs below, the 11 of these boards that were still at hand were compared again: 3007 right, none wrong.
- Those comparisons did not cover how a regulator with a divider is calculated, ratings in a value, nets named after a supply, boards that had been checked before, or pins that the header leaves out. An outside tester found errors in all five places, in two rounds. They are repaired and each has a test, on small circuits made for that purpose. For the divider these are parts with only IN, OUT and ADJ, parts with FB and ground, and four uncertain ones.
- To test that script, 470 single errors were planted in the sheets. It noticed 462.
- The C header is compiled with the system compiler with all warnings as errors, the Arduino header against a stand-in for `Arduino.h`, and the MicroPython file is run in Python.

## What is a trial

- No sheet has been used on a real board yet.
- The numbers were compared with the circuit, not with a meter. The limits of 10 % and 10 Ω are chosen, not measured.
- Warnings for mains, lithium and heat come from part names, net names and symbols. A board without such names gets no warning, so a missing warning does not mean that the board is safe.
- The Arduino header was not compiled with the real cores.
