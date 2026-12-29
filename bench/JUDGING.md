# How findings are judged

Written on 2026-12-29 before the judging of the dev runs of that day. At that point the judge had read
one run of each arm on r19; the other claims were unread.

## Sheet

1. Take every finding of severity error or warning that is not a gap, from all arms and repeats.
2. Drop id, rule, origin, confidence, verdict, evidence, severity, arm and repeat. Keep the case, title,
   detail, parts, pins and nets. Severity is dropped because arms use it differently.
3. Shuffle with a fixed seed. Findings that report the same defect at the same place, with the same
   remedy, become one claim. A finding that reports several defects is judged by the one in its title.
4. Findings from code checks have fixed wording and can be recognised. This cannot be hidden. The
   result per rule is therefore listed apart.

## Verdicts

Each claim is checked against the netlist, the board and the datasheet. A quoted page is opened.

| Verdict | When |
|---|---|
| `fault` | The stated facts are right, and the design breaks a datasheet requirement or limit, cannot do what it is drawn to do, or would be ordered or built wrong |
| `harmless` | The stated facts are right, but no requirement is broken and the function is not affected: a preference, a small margin, an unused option |
| `false` | A fact that the claim needs is wrong, or the stated effect cannot happen in this circuit |
| `open` | It depends on something that is neither in the design files nor in a public datasheet, such as firmware or what is plugged in |

- A right observation with a wrong reason is `false` if the remedy would not help, else judged by the
  observation.
- "Should", "recommended" and "typical" in a datasheet make a claim `harmless`, unless the function
  then fails. "Must", "required", "do not float" and limits make it a `fault`.
- A CMOS input left open is a `fault` if the datasheet forbids it or the pin controls a function in
  use; an input of an unused function is `harmless`.
- A decoupling distance is a `fault` only if the datasheet of the part gives a placement rule that the
  board breaks. Otherwise it is `harmless` when the distance is right and `false` when it is not.
- When two verdicts seem possible, the reason for each is written down and the milder one for the
  design is taken: `harmless` before `fault`, `open` before `false`.

## Figures

Only after every claim has a verdict are arm and severity joined again. For each arm and severity:

- precision = `fault` / (`fault` + `harmless` + `false`), over reported findings, with counts;
- the count of `open`, which is in no denominator, and the bounds if all of them were faults or none;
- the same by distinct claim, so that a repeat does not count twice.

Faults of the answer key are included and also counted apart. One judge made the verdicts, so there is
no figure for agreement between judges.

# Result: dev runs of 2026-12-29

Boards r19 to r23 and i20 to i22, two runs per arm, claude-sonnet-5-5. The freppy arm was the review, its
verifier and the code checks, without datasheet facts, so it is not the full product. 125 findings, 42
claims. One run of each arm on i22 found nothing and is included.

| Precision over findings | plain | freppy |
|---|---|---|
| errors | 24 of 25 (96%) | 28 of 31 (90%) |
| warnings | 11 of 21 (52%), 3 open | 14 of 39 (36%), 6 open |
| both | 35 of 46 (76%), 3 open | 42 of 70 (60%), 6 open |
| both, if every open one were wrong or right | 71% to 78% | 55% to 63% |
| both, by distinct claim | 19 of 26 (73%) | 19 of 36 (53%) |
| code checks alone | | 6 of 18 (33%), 2 open |
| freppy without the code checks | | 36 of 52 (69%), 4 open |

Errors and warnings of the answer key are in these numbers: 14 findings of plain, 16 of freppy. Reports of
one fault by a check and by the review count twice; there are six, all true.

Difference in precision, freppy minus plain, 95% interval from resampling the 7 boards:

| Findings | difference | interval | |
|---|---|---|---|
| errors | -6 points | -26 to +9 | includes zero: no difference shown |
| warnings | -16 points | -33 to +6 | includes zero: no difference shown |
| both | -16 points | -31 to -1 | excludes zero, barely: freppy was less precise on these runs |
| both, freppy without the code checks | -7 points | -17 to +5 | includes zero: no difference shown |

Seven boards are few for this kind of interval, which then tends to be too narrow, so the last line is
weak evidence. Faults of the answer key caught over both runs: plain 12 of 16, freppy 14 of 16. The interval of
that difference includes zero for real and for injected faults.

## i20, corrected after the runs

i20 was recorded as an analog signal moved to a pin without an ADC. That is wrong. The sensor divider is wired
straight to PA2 and stays there. What the edit breaks is the extras connector: J3 pin 2 is now tied to the
divider, and PD1 is connected to nothing. So the fault stands and its record was corrected. The design files did
not change. Hits on the three planted faults over two runs:

| Counting | plain | freppy |
|---|---|---|
| automatic, old record | 3 of 6 | 3 of 6 |
| automatic, corrected record | 3 of 6 | 4 of 6 |
| by hand, verdicts given before the arms were known | 4 of 6 | 5 of 6 |
| without i20 | 3 of 4 | 3 of 4 |

The record was corrected after the results were known, so the last line is the one to quote. Over the seven boards
that remain: plain 11 of 14, freppy 12 of 14.

# Reuse of the verdicts

`corpus/judgements.json` keeps every claim of the table below with its verdict, reason, place and the
keys of the findings judged. Dev boards only; verdicts on held-out boards stay in the results folder.
The report applies them to every arm in the same way:

1. A finding with the same text and places gets the verdict given to it.
2. Else a finding that hits a fault of the answer key or a `known` issue is a fault.
3. Else a finding that matches a stored claim by the rule used for hits (place and kind) gets its
   verdict. If it matches claims with different verdicts, or only the place or the kind agrees, it goes
   to `review.json` with the claims it resembles.

Test: each of the 125 findings was held back in turn and matched without its text. 109 got their own
verdict, 16 were left to a person and none got a wrong one. The claims and the test come from the same
runs, so expect more work by hand on new runs. A new claim is judged by the rules above and added.

| Verdict | Claim | plain | freppy | Reason |
|---|---|---|---|---|
| fault | i20 CAN TXD/RXD crossed | 2 | 4 | TCAN1046 p.4: TXD1 input, RXD1 output; PB8=FDCAN1_RX, PB9=FDCAN1_TX in STM32G0B1 pin table |
| fault | i20 STB1 held high | 2 | 4 | TCAN1046AV: STB=VIO is standby; only R7 to +3V3 on the net |
| fault | i20 MIPA_B on /E1, PD1 left alone (key) | 1 | 2 | netlist |
| fault | i20 J5 6-pin MPN on 5-pin footprint | 2 | 2 | MPN field B6B-PH-K-S, footprint B5B 1x05 |
| fault | i21 UART2.TX on PA1 (key) | 2 | 2 | PA1 has no USART2_TX |
| fault | i21 USER_LED1 net split (key) | 2 | 2 | netlist: two one-pin nets; a side effect of the seeded edit |
| fault | stlinux PDR_ON at GND, no supervisor | 3 | 3 | STM32F446 p.25: device must be kept in reset below 1.7 V; nothing on NRST does |
| fault | i22 LD1117STR adjustable, ADJ at GND (key) | 1 | 1 | LD1117 order table |
| fault | r19 flash WE# open (key) | 2 | 2 | SST39SF020: WE# must be VIH for read |
| fault | r19 7805 pins 1 and 3 exchanged | 2 | 0 | TO-220 7805: 1=IN, 3=OUT (TI LM340/LM7805 pin table); pad 1 is on VCC. Same in the later revision |
| fault | r19 5 V bus on Pico | 2 | 2 | sheet says Pico 2: most GPIO take 5.5 V, but PH2 is on GPIO26, limit IOVDD+0.5 V (RP2350 table) |
| fault | r19 Y2 1.8342 MHz | 2 | 2 | W65C51 needs 1.8432 MHz; value would be ordered wrong |
| fault | r20 U17 VDDA open | 2 | 4 | supply pin without net |
| fault | r20 U7 PDR_ON open | 2 | 2 | STM32F746: must be high or at VSS |
| fault | r20 32 MHz crystal on LSE pins | 2 | 2 | PC14/PC15 is the 32.768 kHz oscillator; order code is a 32 MHz part |
| fault | r20 U3 CANH/CANL crossed (key) | 2 | 2 | netlist against U19 and J6 |
| fault | r21 D6/D7 crossed (key) | 1 | 2 | erratum A.1 |
| fault | r22 /SS without pull-up | 0 | 1 | author's erratum 2: programming fails without it |
| fault | r22 flash package against footprint (key) | 1 | 1 | author's erratum 1; the package named in the claim is wrong, the remedy is right |
| fault | r23 595 MR# open (key) | 2 | 2 | 74HC595 clear input |
| harmless | i20 blue LED headroom | 1 | 1 | about 1-3 mA at Vf 2.7-3.0 V; dimmer, still lights |
| harmless | r19 ACIA ~DSR open | 2 | 2 | status bit unused, ~IRQ pin not connected, datasheet sets no rule |
| harmless | r19 Y1 capacitor distance | 0 | 2 | distance right, no placement rule |
| harmless | r19 U11 capacitor distance | 0 | 2 | distance right, W65C51 gives no rule |
| harmless | r19 U12 capacitor distance | 0 | 2 | distance right, reset chip, no rule |
| harmless | r20 4.3 pF load at Y4 | 1 | 1 | below the 'recommended' 5-25 pF; frequency shifts, start is not shown to fail |
| harmless | r21 BBSY* pulled to GND | 2 | 1 | sheet note: the board is arbiter and never grants the bus; kept in rev B |
| harmless | r21 U204 capacitor distance | 0 | 2 | distance right, reset chip, no rule |
| harmless | r21 no capacitor on +5Vsb | 0 | 2 | fact right; on/off controller, unchanged in rev B, no required value found |
| harmless | r22 FPGA centre pad open | 2 | 2 | both GND pins connected; no requirement found in the datasheet; author joined it in v2 |
| harmless | r22 +2V5 without capacitor | 1 | 1 | fact right; no required value found; kept in v2 |
| harmless | r22 button on /SDI | 0 | 1 | weak pull-up in the FPGA; only when pressed during start |
| harmless | r23 182 V zener margin | 0 | 2 | 9.5 mA against 8.4 mA; at -10% mains the rail sags about 4 V |
| harmless | r23 16 A fuse | 0 | 2 | fact right; no datasheet limit broken; a short still trips it |
| false | r19 Y1 pads without symbol pin | 0 | 2 | empty socket contacts of a 4-pin oscillator; there is no thermal or ground pad |
| false | r22 CDONE without pull-up | 0 | 1 | iCE40 LP/HX p.40: permanent weak pull-up on CDONE |
| false | r23 hall divider 3.67 V | 2 | 2 | sensor field says 2.5 +/- 2 V, so at most 4.5 V, which gives 3.30 V |
| open | i20 thermocouple bias not fitted | 0 | 1 | facts right for AIN8-11, VBIAS reaches AIN0-5 only (p. VBIAS); a grounded junction would set the level |
| open | r19 ROM A13/A14 at GND | 1 | 0 | depends on the CPLD equations |
| open | r20 LDO heat from 12 V | 1 | 1 | 110 C/W; load depends on firmware clock and the XBee plugged in |
| open | r20 opto outputs without pull-down | 1 | 2 | internal pull-down in firmware would do |
| open | r23 U4 pads 4, 5 without symbol pin | 0 | 2 | stated effect does not apply; they are the current path of the sensor, wired off the board or not at all |

The columns count findings over two runs. The faults outside the key were added to the manifest as
`known`, so they are neutral for every arm from now on.
