# Does it fit?

The tab "Does it fit?" compares a connector of the board with the thing that plugs in, before the board is ordered: the order of the pins, the direction, the voltage, TX and RX, and the place where the board file gives it. It is made by code from the circuit and the board file. No model is asked and nothing costs money.

```
freppy mate board.kicad_pcb                          the connectors
freppy mate board.kicad_pcb J3                       the things that are known
freppy mate board.kicad_pcb J3 qwiic                 the answer (--variant, --side, --json)
freppy mate board.kicad_pcb J3 --pins "1 GND, 2 VCC 3.3V, 3 SCL, 4 SDA"
```

With `--pins`, `--gives` says that the thing brings the supply. The command ends with 1 if it does not fit, and with 0 for "no fault found" and "cannot be known". In a chat: "does a Qwiic sensor fit J3?".

## The answers

- **No fault found**, which is not a promise that it fits: every pin of the thing has a reason that shows it is right: the supply arrives and has an allowed voltage, the ground is the one the chips use, the signal does the right job at an allowed level. The page, the command and the chat give one line with the reason for each pin, and then: "Not compared: height, outline, current. Try it with a current limit first." What rests only on the name of a net stands above that list. Pins that are not used or go nowhere are named as such. A pin without a reason makes the answer "cannot be known".
- **Does not fit**, with the first reason, and "only turned by 180 degrees" or "only on the other side" if that is what is wrong.
- **Cannot be known**: something is missing, and the answer says what. Examples: a net without a known voltage, a chip whose supply is not known, a supply net that nothing on the board feeds, a connector ground that nothing joins to the ground of the chips, a signal that no name and no chip pin explains, no board file, or several kinds of the same module. In the last case the tab lists the kinds and asks which one it is.

## What is compared

- Cables with a plug that goes in one way are compared by pin number. Modules, adapters and computers are compared by the position of the pads.
- Ground, supply and signal on each pin; supply voltage against what the thing takes or gives; missing connections; two supplies on one net.
- The way of the supply, back to a regulator, a battery, a power plug or a module that makes it. A chip that runs from the net is no source, and neither is a plain connector. If no source is found, the answer is "cannot be known". If the voltage of the source is not the one in the name of the net, it does not fit. If a regulator gets its input from a plain connector, that is a note. Behind an open solder jumper or a diode that blocks, the thing gets nothing: does not fit. A switch, or a diode that takes some of the voltage, is a note.
- SDA and SCL, TX and RX (they must cross), MOSI and MISO, SWDIO and SWCLK, TRIG and ECHO. A chip pin that can do only one of the two decides. For names of the line itself (SDA, SCL, MOSI, MISO, SCK, CS, D+, D-, TRIG, ECHO) the name of the net comes second, and then the answer has a note.
- Who sends. People name a net RX or TX from either side, so that name decides nothing, and neither do CTS, RTS, DIN, DOUT, SDI and SDO. The chip pin decides: its name, the functions in the data sheet facts or in the KiCad symbol, and for chips that are not controllers the drawn direction. Two senders or two receivers do not fit. If the pin can do both, or nothing is known, the answer is "cannot be known" and says which pin table to look at. Some controllers can swap TX and RX in software; that is not looked at. On nets without a telling name TRIG and ECHO are "cannot be known" too, because the firmware decides. A data input such as DIN on a free controller pin, on a net without such a name, is accepted.
- Signal voltage against the supply of the chip and the voltage of the pull-ups. If a stated higher voltage reaches a chip, the answer is no, unless the datasheet facts call the pin 5 V tolerant in a plain sentence. A sentence with a negation, a condition or another pin does not count, and more than 5.5 V is never covered. If the signal voltage of the thing is not stated, its supply counts as the possible voltage, and a higher one than the chip has is an open point. So is a pull-up above the supply of a thing whose limit is not stated.
- Not compared: whether 3.3 V from a chip is enough for the inputs of a 5 V thing. The answer says so. If only the name of a net says SDA or SCL, a swap at the chip itself is not found; the answer has a note.
- Pitch, number of rows and pins, and the family of the plug if it has one.
- Raspberry Pi: the side of the board, and the four holes. Arduino Uno: the other three sockets and the four holes, all within 0.3 mm. A socket of the right size in another place does not fit, and neither does a hole up to 5 mm off. A missing socket makes the answer "cannot be known"; missing holes are a note. Each answer covers the pins of one socket, so pick all four.

## The pin orders

All sources were read on 2026-12-29.

| Thing | Source |
|---|---|
| Qwiic, STEMMA QT | SparkFun and Adafruit pages. SparkFun gives the order without pin numbers |
| STEMMA with 4 pins on JST PH | Adafruit page. The other way round than STEMMA QT |
| Grove (I2C, UART, digital) | Seeed wiki, which says of itself that it may be outdated |
| OLED, 4 pins I2C and 8 pins SPI | DFRobot DFR0486 and Waveshare 0.96inch OLED (A) |
| BME280, three kinds | AZ-Delivery sheet, Getting Started with GY-BME280, Waveshare wiki |
| DHT22 module with 3 pins, bare DHT with 4 | Waveshare and Adafruit. Pin 2 is ground on one and data on the other |
| HC-SR04 | Data sheet at SparkFun, page 2 |
| Servo | Pololu. Power is in the middle. No pin 1 is defined, so the tab asks on which side the ground is |
| SWD 10 pins, TC2030 | Tag-Connect sheet TC2030-CTX. The 10 pins agree with the symbol in the KiCad 9 library |
| Raspberry Pi, 40 pins | Raspberry Pi documentation, pinout.xyz and the HAT drawing |
| Arduino Uno | Arduino data sheet A000066, page 9; positions measured in the Uno template of KiCad 9 |

Makers of small modules use different orders. For OLED, BME280, DHT and HC-SR04 the answer therefore reads "no fault found, if the print on yours reads ...".

**Not in the list, because no page that could be read states the whole order:** the 6-pin USB serial cable (FTDI), Pmod, and OLED boards that start with GND. Type their pins from the print or the data sheet of yours. For the FTDI cable Adafruit names the colours: black ground, blue CTS, red VCC, orange TX, green RTS. A typed order may name voltages, such as `TXD 3.3V`; TX and RX are meant as seen from the thing.

## What was measured

- 21 right pairs made by code, on turned boards and both sides, on a board with a USB connector and a regulator: all "no fault found". Without these two parts 17 of them are "cannot be known", because nothing shows what feeds the supply.
- 130 wrong pairs made from them (two pins swapped, turned, mirrored, shifted by one pin, another voltage, wrong pitch or count): 128 "does not fit", none "no fault found". The other 2 are a Raspberry Pi header with swapped rows and legs through the board. The answer there is "cannot be known", because it could fit if the Pi sits on the other side, and it says which side. With the side given, it is a plain no.
- The same pairs with nets that have no telling name: 18 right pairs "no fault found" and 3 "cannot be known" (SWO on two debug plugs, TRIG and ECHO); of the wrong pairs 127 "does not fit", 3 "cannot be known", none "no fault found". The chip on these boards lists the functions of its serial pins. A chip that lists none gives "cannot be known" for TX and RX.
- An outside test found circuits that do not work, or can be damaged, without a fault being said. They are repeated in `tests/features/mate`: `test_mate_critic.py`, `test_mate_third.py` and `test_mate_direction.py`. More of that kind may exist, so the answer does not promise a fit.
- The Uno and Raspberry Pi HAT templates of KiCad: every socket "no fault found", all holes in place.
- One example board has an FTDI header with TX on pin 4 and RX on pin 5 of its own controller. With the order GND, CTS, VCC, TXD, RXD, RTS typed in, the tab finds TX on TX and RX on RX.

A cable or module that is not in the list was typed in, as a person would do it. The pairs and the pin orders in that script were written separately, but by the same author and from the same pages. An error in a page would not be found.

## What is a trial

- No real module was plugged into a real board.
- Height, the space around a module and the outline of the thing are not compared.
- Current is not compared. A servo or a display may need more than the supply gives.
- Makers change pin orders without notice. The print next to the pins of your module decides.
