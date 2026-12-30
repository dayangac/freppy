# Firmware against the board

The tab "Firmware" reads the pins out of a firmware project and holds them against the board. It answers whether the code uses the pins that the board has. The code is only read, never run. No model is asked and nothing costs money.

```
freppy firmware                                   the projects in the workspace
freppy firmware fw                                the pins of one project (--json)
freppy firmware fw board.kicad_pcb                the answer (--ref U1, --board esp32dev, --json)
freppy firmware fw build:ID                       the same against a stored build
freppy firmware fw --text                         the pins as a description for a new board
freppy build "$(freppy firmware fw --text)"       start a build from firmware (this costs money)
```

The project must lie in the workspace. The command ends with 1 if the code does not match and with 2 if something is asked wrongly. In a chat: "does my code in fw match this board?"

## What is read

- **Arduino and PlatformIO**: `#define`, constants, enums, structures, classes, `pinMode` and its relatives, `Wire`, `SPI`, serial ports, common libraries, AVR port registers.
- **ESP-IDF, Pico SDK, STM32 HAL**: pin functions, pin masks and configuration structures.
- **MicroPython and CircuitPython**: `Pin(5)`, `board.D5`, buses, also from other files of the project.
- **STM32CubeMX**: the `.ioc` file. It is taken as the source, and the C code beside it is not read.
- **Zephyr**: only the overlay. The board file of Zephyr may use more pins.

A pin that is computed, comes from a missing file, or differs between boards in an `#ifdef` is listed as not read, with the reason. It is never guessed.

## Three ways to count pins

An Arduino number, a GPIO number and a package pin number are different things. A number in the code becomes a pin of the chip only through one of these:

- The chip's own names in the design, such as GPIO4 or PA5.
- A table of an installed Arduino core. `tables.json` holds 16 boards and names the file each table comes from. `tests/features/firmware/make_tables.py` writes it.
- The name printed on a module, such as D5. If the program uses GPIO numbers and the design does not say which module it is, such as a XIAO socket, name the board, for example `--board seeed_xiao_esp32s3`. Its table then says which GPIO each printed name is.

Without one of them the answer is "Cannot be known". The table in use is shown. Two traps are handled: `PB2` in an AVR sketch is the number 2, and `analogRead(4)` on an AVR is A4, not pin 4.

## The answers

- **Does not match**: a pin is not connected, is tied to ground or a supply, or is not on the chip. The code drives a pin that an output drives too, or reads one that nothing drives. SDA and SCL, TX and RX, or SPI lines are exchanged. One pin is used in two ways. The code is for another chip, or another net has exactly the name that the code uses. Each fault names pin, line and net.
- **Cannot be known**: something was not read, no table exists, or nothing shows that this net is the one the code means. A pin without a name on a net with an LED is such a case. So is `BTN_A` on a board with the nets SW1 and SW2. An equal name counts more than a word that means the same: LED belongs to the net led, also when there is a net ws2812b.
- **No fault found**: every pin was read, has its place, and its role or name fits its net better than any other net of the chip. That is no promise that the program works.

Nets of the chip that the code never uses are listed and change nothing. With several controllers you say which one runs the code.

Not compared: voltage levels, pull-ups, addresses, speeds, which timer or bus block a pin can use, and whether the program does what you want. `Serial` without pins is only compared on an Uno, Nano or Mega.

## What was measured

Reading. The truth is what the same program did when it was compiled and run, or run as a script, against dummy headers that only write down each call. There was no hardware, and nothing was loaded onto a chip.

| Programs | Pins | Read correctly |
|---|---|---|
| 16 untidy ones, written before the reader | 149 | 149, after repairs |
| 51 examples of the installed Arduino cores | 140 | 139 at the first count |

The examples are the 51 of 122 candidates that the simple test headers could compile, so harder ones are missing. In all 900 examples that were read without that check, 185 hold at least one place that is listed as not read.

Comparing. The boards use the symbols of KiCad, and the pin pairs were written by hand from them.

| Set | Cases | No fault found | Cannot be known | Does not match |
|---|---|---|---|---|
| Right, 17 kinds of chip and code | 17 | 17 | 0 | 0 |
| Wrong, made from those | 2466 | 0 | 159 | 2307 |
| Right, random boards, clear names | 1500 | 794 | 706 | 0 |
| Wrong, random boards, clear names | 1500 | 0 | 245 | 1255 |
| Right, random boards, poor names | 1500 | 160 | 1340 | 0 |
| Wrong, random boards, poor names | 1500 | 0 | 287 | 1213 |

- These are the numbers after repairs. The first run of the wrong set gave "No fault found" 81 times. Some of those cases turned out to be the same program or an impossible file and were taken out, the others were repaired. The first random run called 109 of 400 right programs wrong.
- The random boards were drawn with a new seed for the last count, but by the same generator that the repairs were made with.
- 13 of the untidy programs were also held against boards wired for them, and against the same boards with every pair of nets exchanged. None of the exchanged ones got "No fault found".
- A generic XIAO socket with a named XIAO ESP32S3: of all 7920 ways to put four signals on its eleven pins, only the right one got "No fault found".
- The pin tables that the tab "Bring-up" writes for firmware come back with the same package pins, for 10 pairs of chip and language.

All boards and wrong programs here are made up. No program was loaded onto a real board to confirm an answer. Clear names on nets and in the code decide how often the answer can be known.
