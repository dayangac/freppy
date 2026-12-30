# Electrical checks

`freppy.checks.run_checks(design, facts)` runs 38 rules that need no model. "Severity" is the highest one; a rule reports less when its proof is weaker. A warning is something a careful engineer would act on; the rest is info. "Facts" are cited datasheet facts, "names" are net names, and "pins" are pin names or types.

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
| `mains-not-checked` | mains on the board; always says that freppy cannot check it | warning | names or the plan |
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
| `voltage-not-known` | copper of unknown voltage, or an unfilled area, beside a net above 30 V; one info for the board | info | board, names or the plan |
| `contact-spacing` | contacts of a relay, triac, optotriac or mains switch whose voltage nobody stated, with the voltage that the smallest gap beside them is good for | warning | board and pins |
| `voltage-spacing` | copper closer than the voltage between two nets asks for | warning | board, names or the plan |

## Gaps beside high voltages

`voltage-spacing` compares the smallest gap between two nets with IPC-2221 table 6-1 as it is commonly printed. It measures tracks, pads, vias, drawn copper and saved fills on each layer, and names the worst place of each pair of nets. It is silent up to 30 V, where the table asks for no more than ordinary boards have.

| Volts up to | Inner layers (B1) | Outer layers, no coating (B2) | Bare component leads (A6) |
|---|---|---|---|
| 50 | 0.1 mm | 0.64 mm | 0.4 mm |
| 100 | 0.1 mm | 0.64 mm | 0.5 mm |
| 150 | 0.2 mm | 0.64 mm | 0.8 mm |
| 170, 250, 300 | 0.2 mm | 1.25 mm | 0.8 mm |
| 500 | 0.25 mm | 2.5 mm | 1.5 mm |
| each volt above 500 | + 0.0025 mm | + 0.005 mm | + 0.00305 mm |

- **Source:** the standard itself is not free and was not read. The numbers are those that four pages print for revision B: [sfcircuits.com](https://www.sfcircuits.com/pcb-school/pcb-line-spacing), [ema-eda.com](https://www.ema-eda.com/ema-resources/blog/pcb-clearance-and-creepage-distance-table/), [help.altair.com](https://help.altair.com/pollex/topics/pollex/verification/dfe_ipc_material_r.htm) and [philipmcgaw.com](https://philipmcgaw.com/creepage-and-clearance/), read on 2026-12-30. They agree in these columns but for one cell: B2 for 251 to 300 V is 1.25 mm on three of them, which is used here, and 2.5 mm on the last. B2 from 31 to 150 V is 0.6 mm on all four; [a program library](https://docs.rs/crate/pcb-toolkit/latest/source/src/spacing.rs) that names revision C has 0.64 mm, and the larger value is used. Check the table against the standard before you rely on it.
- **Above 500 V:** the value per volt counts for the part above 500 V and is added to the value for 500 V, as [zaponchina.com](https://zaponchina.com/pcb-creepage-clearance/) states. philipmcgaw.com prints a plain product of all volts. That is the same on outer layers, but more on inner layers (1.5 mm instead of 0.5 mm at 600 V) and slightly more for leads.
- **Column:** outer copper counts as uncoated (B2, up to 3050 m above the sea). Solder mask is not a proven coating, and the pages disagree on whether it counts. Two pads of one part use the column for leads (A6).
- **Volts:** the plan first, then what the supply checks know, then a name that says nothing but a voltage (`+180V`, `HV_400V`). AC counts with its peak, 1.41 times the stated value. `HV_400V_SENSE` counts as unknown. Two grounds both count as 0 V, also when they are isolated from each other.
- **Mains:** nets such as `MAINS_L`, `230VAC` or the pair `AC_L` and `AC_N` always give `mains-not-checked`, also when the gaps are wide. Creepage, clearance and insulation follow from the safety standard of the product.
- The table is about function. No finding does not mean that a board is safe.

A build keeps the gap of the outer layers: parts on such a net stand that far from the others, the router lays the net first, and a poured area stays away. If the router finds no way, the board is finished with ordinary gaps and gets the finding and a lower score. The exported project has a net class with the gap, so KiCad's rule check judges it too. A class knows no difference between pads and tracks, so it asks for no more than the closest pads of one part on that net leave; a poured area is cut back to the full gap there. Projects that come from elsewhere keep their own classes.

### Contacts of relays and other load switches

People put mains on relay contacts, so `contact-spacing` reads the table backwards from the smallest gap beside them: "The contacts of K1 are 0.20 mm from GND: only for up to 30 V". It is a warning up to 50 V and info above, and always says that mains needs an expert. It is silent where the voltage is known, also when a contact is on a supply of the board such as `+12V`. A contact on ground says nothing about the load, so the finding stays.

- **Which pins:** all pins of a relay but its coil, both ends of a triac, the output side of an optotriac or solid state relay, and a switch whose value names 125 V or 230 to 250 V. A coil is known by its pin names (`A1`, `A2`), else by the diode or the driver at it; if neither helps, the relay is skipped without a finding.
- **When it is silent:** a voltage is known for one of the contacts, or all of them are on supply or ground nets.
- **In a build** such nets keep 2.5 mm from other copper where that fits, else as much as fits: other placements, then 1.25 mm and 0.64 mm are tried, and last the ordinary gap. 2.5 mm is what the table asks for up to 500 V, so for function also at the peak of 230 V. It is not a safety distance for mains. Ground and supply areas keep the 2.5 mm in any case on outer layers, and on inner layers unless a pin or via of the plane stands nearer, or the plane would be cut into pieces or too narrow for its current. The finding then names the smaller gap. Pads of one part stay where its footprint has them. The exported project has no net class for this gap.

## When names are not understood

A part's kind comes from its symbol, pins, footprint, value and reference; a net is a rail only by its name. Brackets, sheet paths and forms such as `U_MCU_1` or `GND_1` are understood. If not, one `is_gap` finding each says so: `ground-not-recognised`, `supply-not-recognised` (only on designs with chips) and `parts-not-recognised`. If one ground or supply is recognised, another rail with a strange name is not reported.

## What the checks cannot see

- An extra pad without such a reason is not reported; an open thermal pad is info.
- Rules that need facts do not run without them, and trust the symbol's pin names where no facts exist.
- Firmware, timing, signal integrity, noise, heat, EMC, and the distances that safety asks for.
- Whether a value suits the purpose, except for the cases above.
- Faults inside modules, and intent: unfitted parts count as absent.
- No finding means that these rules found nothing, not that the board works.
