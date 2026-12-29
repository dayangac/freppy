# Known board mistakes

Mistake classes seen on real boards, written so that rules and test cases can be built from them. Checked 2026-12-29.

## How far to trust this

- **No survey with a cause breakdown was found.** Published figures cover only the number and cost of respins: about 2.9 per project at $44,000 (Lifecycle Insights, 2018, [quoted by a vendor](https://www.cadstrom.io/resources/the-hidden-cost-of-pcb-respins-why-90-of-first-prototypes-fail)), and 2.8 at about $46,000 ([quoted in PCBUnit](https://arxiv.org/abs/2612.27211)). The original reports were not read. Percentages by cause on vendor blogs give no source and are not used here.
- **The cases below are a convenience sample**, mostly GitHub issues from small open projects. Some searches used words such as "swapped" and "reversed", which favours wiring and connector faults. The sample shows that a class happens, not how often.
- **A fairer subset** is the 10 projects found with neutral words (errata, bodge, hardware bug, next revision). It is too small to rank:

| Class | Projects out of 10 |
|---|---|
| Connector or footprint pin order wrong | 3 |
| Pin lacks the needed function | 3 |
| Required pin left unconnected or at the wrong level | 3 |
| Support circuit missing or wrong | 3 |
| Signals miswired | 2 |
| Wrong package or land pattern | 1 |
| Wrong supply voltage | 1 |
| Fails under dynamic load | 1 |

A project can count in several rows. The ten are Hybrid25_ECU, PMD, sinara VHDCI, sinara analog template, bramble, MyGenWashy, ot-IPR, Phone-exchange, Wifydra and OpenSkyhawk, all linked below. Classification was done by one reader from the issue text.

## Classes

"Rule today" refers to `src/freppy/checks/rules/` as read on 2026-12-29. That code was changing at the time.

### 1. Part pin map disagrees with the datasheet
- **Cases:** VBAT and VADC inverted on two ICs ([Current-Measurement-Board](https://github.com/jpfutalef/Current-Measurement-Board/issues/8)). Wrong transistor pinout, MPS2222 against 2N4401 ([Mule-Machine](https://github.com/estods3/Mule-Machine/issues/9)). VDD and GND swapped on a motion sensor ([Photon](https://toaster.llc/blog/pcb/)). About 35 of about 120 parts in one tool's library disagreed with the datasheet ([circuit-weaver](https://github.com/mattpainter701/circuit-weaver/issues/41), self-reported and not yet all fixed).
- **Check:** compare pin number and name with the datasheet table for the exact part number and package. Then compare symbol pins with footprint pads.
- **Needs:** exact part number, package, datasheet pin table.
- **False alarm to avoid:** pin names can mislead when the numbers are right. In an independent test, a plain agent ranked a BAV199DW clamp fault first from KiCad pin names. Two runs that read the datasheet found the real package clamps correctly ([test notes](https://github.com/devbisme/ai-circuit-design-tests/tree/master/null-tests)).
- **Rule today:** `pinout-mismatch`, `pin-pad-mismatch`.

### 2. Connector mirrored, reversed or numbered in another order
- **Cases:** motor connector rows swapped ([mm_legend_v2](https://github.com/ucgosupl/mm_legend_v2/issues/1)). Power and ground reversed against the display it plugs into ([PMD](https://github.com/PubInv/PMD_-pseudo-medical-device-aka-Homework2-/issues/50)). LCD connector mirrored ([sonata](https://github.com/newaetech/sonata-pcb/issues/3)). VIN and GND swapped between stacked boards ([HaLo](https://github.com/CircuitMonkey/solstice-halo-aurora-pcb)). Header numbered by column instead of zigzag, passed by DRC and Gerber review ([GigaShield](https://tinycomputers.io/posts/how-a-pin-numbering-bug-killed-a-pcb.html)). Male and female DB9 pin order ([Hybrid25_ECU](https://github.com/UC-Aerospace/Hybrid25_ECU/issues/1)).
- **Check:** let the user declare what plugs in (module, cable, sister board) and compare pin by pin, including mating side. Without a declaration, compare pad numbering order with the connector family's standard order.
- **Needs:** the mating part's pinout, which is normally not in the design. Ask for it; do not guess.
- **Limit:** a datasheet can itself be wrong ([LibreCom](https://github.com/PKCubed/LibreCom/issues/9)).
- **Rule today:** none found for mating.

### 3. Pin lacks the needed function
- **Cases:** LED data on a pin with no suitable timer output ([bramble](https://github.com/erikbeerepoot/bramble/issues/118)). Thermistor on a pin with no ADC ([MyGenWashy](https://github.com/mayermakes/MyGenWashy/issues/20)). Bias voltage available only on AIN0 to AIN5 ([Hybrid25_ECU](https://github.com/UC-Aerospace/Hybrid25_ECU/issues/1)).
- **Check:** infer the needed function from net name or connected part, then look for it in the pin's function table.
- **Needs:** alternate-function table. The inferred need is a guess, so report it as a warning unless the design states it.
- **Rule today:** none found.

### 4. Two outputs joined, or RX and TX swapped
- **Cases:** CAN transceiver RX and TX swapped on three boards ([Hybrid25_ECU](https://github.com/UC-Aerospace/Hybrid25_ECU/issues/1)). MCU TX wired to a breakout's `TX-O` output ([deepsea-light](https://github.com/keenanjohnson/deepsea-light-pcba/issues/8)).
- **Check:** use pin direction from the datasheet. Flag output to output, and an input with no driver. Do not match on names alone: a transceiver's TXD is an input and goes to the MCU's TX, while a module may label pins from its own side.
- **Needs:** pin direction.
- **Rule today:** `uart-not-crossed` skips transceivers, so it misses both cases.

### 5. Required pin floating or at the wrong level
- **Cases:** transceiver standby pin not pulled low ([Hybrid25_ECU](https://github.com/UC-Aerospace/Hybrid25_ECU/issues/1)). Bias pin floating ([ot-IPR](https://github.com/edward62740/ot-IPR/issues/5)). Charge pump ground not connected to ground; confirmed in the schematic, effect only suspected ([Phone-exchange](https://github.com/ondfrukt/Phone-exchange/issues/108)).
- **Check:** every pin the datasheet says must be tied, is.
- **Needs:** per-pin requirement with page.
- **Rule today:** `required-level-floating`, `power-pin-wrong-rail`.

### 6. Package or land pattern does not match the ordered part
- **Cases:** ADC footprint wrong for the ordered part ([Hybrid25_ECU](https://github.com/UC-Aerospace/Hybrid25_ECU/issues/1)). Header with the wrong pitch ([ALS318A adapter](https://github.com/VintageProject/ALS318A_Adapter/issues/1)). Capacitors that needed a larger size ([daisy-studio](https://github.com/squeedee/daisy-studio/issues/2)).
- **Check:** decode the package from the part number's suffix, then compare pin count, pitch, body size and exposed pad.
- **Needs:** ordering table and package drawing. Drawings are often images, so an extracted dimension needs a second check.
- **Rule today:** pin count only, inside `pin-pad-mismatch`.

### 7. Wrong supply voltage or rating
- **Cases:** 3.3 V supplied to a module that needs 5 V ([PMD](https://github.com/PubInv/PMD_-pseudo-medical-device-aka-Homework2-/issues/49)). Isolator powered at 5 V on a 3.3 V logic bus ([vendor article](https://www.electronicdesign.com/technologies/eda/article/55417978/e-sharp-ab-ai-design-review-why-generative-models-alone-cant-check-a-schematic)). 10 V capacitors on a 5 V rail, which the owner wanted at 25 V ([daisy-studio](https://github.com/squeedee/daisy-studio/issues/2)).
- **Check:** rail against operating range and absolute maximum; driver VOH and VOL against receiver VIH and VIL; capacitor rating against rail with a stated margin.
- **Needs:** rail voltage, limits, logic thresholds.
- **Rule today:** `supply-voltage-limit`. No logic-level or capacitor-rating rule found.
- **Warning:** kicad-happy's logic-level rule dropped from 14,294 to 3,335 errors on its corpus after one release fixed false crossings ([README](https://github.com/aklofas/kicad-happy)). This check is easy to get wrong.

### 8. Support circuit missing or wrong
- **Cases:** voltage dividers missing and a filter value wrong by a factor of ten ([Hybrid25_ECU](https://github.com/UC-Aerospace/Hybrid25_ECU/issues/1)). Balun not AC-coupled ([sinara template](https://github.com/sinara-hw/sinara/issues/229)). Crystal load capacitors not returned to ground ([OpenSkyhawk](https://github.com/OpenSkyHawk/OpenSkyhawk/issues/352)). HackRF One bootstrap capacitor on the output instead of the switch node (reported by [PCBUnit](https://arxiv.org/abs/2612.27211), preprint).
- **Check:** compare the parts around each IC with the datasheet's required external parts, then recompute the value.
- **Needs:** required externals with formulas.
- **Rule today:** `feedback-divider`, `crystal-load`, `decoupling-missing`, `i2c-pullup-missing`, `usb-c-cc`. Bootstrap capacitor not covered.

### 9. Signal connected to the wrong net, or left out
- **Cases:** module supply wired to an enable pin ([Wifydra](https://github.com/lozaning/The_Wifydra/issues/4)). One SDRAM address line missing ([CMM2-JLC](https://github.com/Manawyrm/CMM2-JLC)).
- **Check:** complete numbered buses; supply pins must reach a rail; single-pin nets.
- **Rule today:** `power-pin-wrong-rail`, `net-name-typo`. No bus-completeness rule found.

### 10. Layout passes DRC but fails physically
- **Evidence:** in PrimePCB, 44.1% of agent layouts that passed DRC failed physical rules, and cut ground return paths were the largest cause at 30.7% ([preprint](https://arxiv.org/abs/2612.31262)). These are agent-made layouts, not human ones.
- **Check:** fast nets crossing gaps in the reference plane, connector access, decoupling loop.
- **Needs:** filled zones and stackup. Net speed must be known or stated.
- **Rule today:** `decoupling-far`, `track-too-thin`. No return-path rule found.

### 11. Out of reach from files alone
Supply collapse under load ([Hybrid25_ECU](https://github.com/UC-Aerospace/Hybrid25_ECU/issues/1)), wrong datasheets, unstated intent and assembly faults. Report these as "not checked".

## Suggested rule order

1. Pin direction conflicts (class 4). Two real cases sit in a gap of an existing rule, and the check is small.
2. Exact-package pin table (class 1). Most later checks depend on it.
3. Pin function (class 3).
4. Declared connector mates (class 2).
5. Bootstrap and other required externals (class 8).

## Test material

- [comma.ai harness tester](https://github.com/commaai/harness_tester_challenge) (MIT, KiCad 8): planted schematic and layout bugs. Claimed answers are public, so a model may have seen them.
- [kicad-review-bench](https://github.com/haiha-ux/kicad-review-bench) (MIT): 118 injected faults on 14 boards. The author says many faults were placed where the rules look.
- The projects above, where the faulty and fixed revisions both exist in Git. This was not checked for each one, and neither were their licences.
