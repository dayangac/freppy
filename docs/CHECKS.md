# Electrical checks

`freppy.checks.run_checks(design, facts)` runs 34 rules that need no model. "Severity" is the highest one; a rule reports less when its proof is weaker. A warning is something a careful engineer would act on; the rest is info. "Facts" are cited datasheet facts, "names" are net names, and "pins" are pin names or types.

| Rule | Finds | Severity | Needs |
|---|---|---|---|
| `control-pin-inactive` | enable, reset or similar pin held at its off level | error | names, pins; facts help |
| `crystal-load` | crystal load capacitors unequal, wrong or missing; info if both are missing | warning | values |
| `crystal-pads` | four-pad crystal with its signals on neighbouring pads, so one is on the metal lid; a pin order from the datasheet, the pin names or a symbol such as `Crystal_GND23` wins over the usual 1 and 3 | warning | board or footprint name; facts help |
| `crystal-pin-grounded` | oscillator pin on ground while a crystal is on the other pin of the same oscillator; silent for oscillator modules and for pins whose function is not known | error | pins, pin functions |
| `decoupling-far` | nearest decoupling capacitor over 10 mm away (25 mm for through-hole). One info for the board; a warning for a switching regulator input, a radio part, a clock from 30 MHz, or a datasheet that asks for it | warning | board, pins; facts help |
| `decoupling-missing` | supply pin without a capacitor; info for parts that rarely switch, such as reset chips | warning | pins |
| `feedback-divider` | divider that sets another voltage than the net name | error | facts, names, values |
| `feedback-tied` | feedback pin tied to a rail | error | facts, names |
| `i2c-pullup-missing` | I2C line without a pull-up | error | pins |
| `input-undriven` | net that joins only inputs | error | facts |
| `led-no-resistor` | LED without current limiting | error | names, pins |
| `net-function-mismatch` | net name asks for a function the pin lacks | warning | names, pin functions |
| `net-name-typo` | single-pin net that looks like a misspelt name | warning | names |
| `output-capacitor-missing` | regulator without an output capacitor | error | facts |
| `output-contention` | two push-pull outputs on one net | error | facts |
| `package-mismatch` | order code and footprint are different packages | error | order code |
| `pair-crossed` | differential pair crossed | error | names, pins |
| `pin-lacks-function` | controller pin without the needed function | error | pin functions |
| `pin-pad-mismatch` | symbol pin without a pad; warning for an extra pad that the datasheet uses or a track reaches | error | board or footprint name; facts help |
| `pinout-mismatch` | symbol contradicts the datasheet pinout | error | facts |
| `polarity-reversed` | diode, LED or polarised capacitor backwards | error | names, pins |
| `power-pin-wrong-rail` | supply and ground pins mixed up | error | names, pins |
| `required-level-floating` | pin that needs a level is open | error | facts |
| `sd-pullup-missing` | SD card line without a pull-up | warning | pins |
| `serial-reversed` | TX and RX swapped at the controller | error | pin functions |
| `shorted-part` | both sides of a part on one net | error | nothing |
| `signal-above-supply` | signal above the receiving chip's supply | warning | names, pins |
| `supply-marked-unused` | supply pin marked no-connect | warning | pins |
| `supply-voltage-limit` | rail outside a pin's limits | error | facts, names |
| `track-too-thin` | track too thin for a known current | warning | board, fuse value or facts |
| `transceiver-in-standby` | CAN transceiver stuck in standby | error | names, pins |
| `uart-not-crossed` | TX wired to TX | error | pins |
| `usb-c-cc` | USB-C CC pin without a valid resistor | error | pins, values |
| `usb-data-swapped` | USB D+ and D- swapped | error | pins |

## When names are not understood

A part's kind comes from its symbol, pins, footprint, value and reference; a net is a rail only by its name. Brackets, sheet paths and forms such as `U_MCU_1` or `GND_1` are understood. If not, one `is_gap` finding each says so: `ground-not-recognised`, `supply-not-recognised` (only on designs with chips) and `parts-not-recognised`. If one ground or supply is recognised, another rail with a strange name is not reported.

## What the checks cannot see

- An extra pad without such a reason is not reported; an open thermal pad is info.
- Rules that need facts do not run without them, and trust the symbol's pin names where no facts exist.
- Firmware, timing, signal integrity, noise, heat, EMC and safety distances.
- Whether a value suits the purpose, except for the cases above.
- Faults inside modules, and intent: unfitted parts count as absent.
- No finding means that these rules found nothing, not that the board works.
