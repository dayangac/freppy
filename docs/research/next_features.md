# Next features

Checked on 2026-12-29. This does not repeat `docs/PLAN.md` or the other files in this folder.

How to read the evidence:

- **[measured]**: counted or tested, by us or by the named source.
- **[vendor]**: the seller says so. Not tested by us.
- **[user]**: one person's report. It shows that a problem exists, not how common it is.
- **[judgement]**: our own opinion. All rankings, effort figures and kill limits are judgement.

Effort is in agent hours: code, tests and one review round. It leaves out benchmark runs and the time a person needs to check circuits. These are rough guesses, not measurements.

## The short answer

[judgement] A longer feature list will not beat Flux. On paper Flux already has blocks, sourcing, model choice, rules, ordering, bring-up plans and enclosures ([changelog](https://www.flux.ai/p/changelog)) [vendor]. freppy can win on three things:

1. The board is right more often, and the user can see why.
2. It runs locally on the user's own KiCad files.
3. A failed attempt costs little, and the cost is known beforehand.

Features 1 to 3 below serve the first point and come before everything else.

## Ranked features

| # | What | For whom | Why Flux and tscircuit leave room | Effort | Cheapest test that would kill it |
|---|---|---|---|---|---|
| 1 | **Proven circuit blocks.** Parts, values, placement, track widths and the datasheet page for each value. The model picks and connects blocks and only designs what no block covers. | Anyone who starts from a description | Flux has blocks [vendor], but only inside its cloud. tscircuit has only small registries of shared circuits. We found no published pass rate for either. | 8 for the mechanism and 6 blocks, then about 0.5 per block | Build the six known descriptions with and without 6 blocks, same model, three runs each. Stop if good boards do not rise by more than the spread between runs. |
| 2 | **Local parts catalogue.** Download the whole file, search it offline, prefer basic parts, compare package with footprint, show the age of each stock figure. | Anyone who orders assembled boards | Flux has live price and stock [vendor], online. tscircuit's search is an online service, so queries leave the machine. | 6 | Take the parts of the six boards. Stop if the catalogue finds fewer than 80% of them or finds no wrong package or missing part. |
| 3 | **Check of the finished order files.** Read Gerbers, drill, parts list and placement back. Compare them with the circuit. Show pass, fail or not checked, with a reason for each leftover. | Everyone, just before paying | tscircuit lists seven gaps between its own checks and the maker's. Flux claims manufacturing checks [vendor] but shows no error rate. | 8 | Plant 10 faults in good order files (turned connector, thin supply, missing hole, swapped pin 1). Stop if the present checks already find 9. |
| 4 | **Plan and price before work starts.** One page: parts, blocks, board size, layers, open questions, highest cost. The user changes or approves it. | Everyone, above all people who left Flux over cost | Flux charges for unhelpful answers too. tscircuit leaves cost to the user's own agent. | 4 | Write plans by hand for the six descriptions. Stop if they expose no wrong assumption that later spoiled a board. |
| 5 | **Safe part swap.** Offer replacements, compare pins, package and limits in code, then change the circuit and reroute only that area. | People with an out-of-stock or costly part | Flux offers alternates [vendor]. tscircuit's maintainer names part swapping as something still to come. | 8, after 2 | Try 20 swaps with known answers. Stop if even one unsafe swap is called safe. |
| 6 | **Finish my board.** Take a half-done KiCad board, keep what is there, route the rest, add ground vias, tidy labels. | KiCad users, who would not start over elsewhere | Flux imports KiCad, but its export list has no KiCad project. tscircuit works from code. | 10 | Remove 20% of the tracks from 5 permitted boards. Stop if fewer than 4 come back complete with nothing else moved. |
| 7 | **What plugs in here?** The user names the mating part or cable. Code compares pin order, direction, voltage and mounting holes. | Shields, adapters, sensor and display boards | We found this in neither tool. | 5 | Run it on the known connector faults and 10 correct pairs. Stop if it misses one fault or raises more than one false alarm. |
| 8 | **Bring-up sheet.** Test points, expected voltages, order of first tests, pin table for the firmware. | People holding their first board | Flux claims a bring-up plan [vendor]. We found none in tscircuit. | 4 | Give the sheet to one person with a real board. Stop if it finds or explains nothing. |
| 9 | **Undo per step.** Every change is a named state that can be compared and restored without a model call. | Everyone who works in the chat | Common in coding agents. Flux and tscircuit were not tested for it. | 5 | Count how often testers want to go back in 10 sessions. Stop if fewer than 3 do. |
| 10 | **Point and ask.** Click a part or draw a box, then ask or give an order about that area. Questions work while a build runs. | People who cannot name the part or net | Flux has markup and side questions [vendor]. This closes a gap and is no lead. | 5 | Compare 10 requests typed and pointed. Stop if pointing saves no follow-up questions. |
| 11 | **Say why routing failed.** Name the blocked nets, the obstacle and the cheapest way out: move a block, add a layer, enlarge the board. | People with dense boards | Open request in tscircuit's router. Flux not tested. | 4 | Take 5 failed layouts. Stop if following the advice solves fewer than 3. |
| 12 | **Start from firmware.** Read the pin table in a firmware project and use it as the requirement. | People who made a prototype on a development board | We found this in neither tool. | 5 | Use 5 permitted projects with code and board. Stop if fewer than 90% of the pins are read correctly. |

### Evidence for each feature

**1. Blocks**

- The tscircuit maintainer ordered about 15 designs made by agents. The top faults were turned connectors, endless routing and unreadable schematics. The same comment asks for checks such as "trace width closely matches reference design for chip" ([2026-09-17](https://news.ycombinator.com/item?id=49736506)) [user, but well placed].
- tscircuit's router turned wide motor tracks into 0.15 mm ones ([issue 1721](https://github.com/tscircuit/tscircuit-autorouter/issues/1721), 2026-07-21, closed). That is the same fault as our thin supply tracks.
- KiCad users ask an assistant for "a USB C 5V VBUS to 3.3V Buck design block" ([forum, Oct to Dec 2026](https://forum.kicad.info/t/71888)) [user].
- "Wire up the same ESP32 + BME280 + OLED circuit for the fifth time" ([2026-03-12](https://news.ycombinator.com/item?id=47353748)) [user].
- The first layout of an analogue synthesizer improved strongly once its maker asked for a floor plan that follows the functional blocks ([2026-11-14](https://cpldcpu.github.io/2026/11/14/touchsynth/)) [user].

**2. Parts catalogue**

- One maker found two wrong packages only when uploading to the assembly service, and some parts were unavailable ([discussion, 2026-09-14](https://news.ycombinator.com/item?id=49695689)) [user].
- Another board came back with one capacitor in the wrong size ([2026-10-30](https://news.ycombinator.com/item?id=50299361)) [user].
- One user calls part shopping more useful than routing, because it covers price, stock and datasheet quirks ([2026-09-17](https://news.ycombinator.com/item?id=49740445)) [user].
- Agents choose parts from memory. One sentence about cost moved one maker's share from 88% to 6% ([Socket Index, December 2026](https://socketindex.com/)) [measured by them, 96 designs].

**3. Order files**

- tscircuit designs pass its own checks and then fail the maker's, with seven named gaps ([issue 5559](https://github.com/tscircuit/tscircuit/issues/5559), open, 2026-10-11).
- "Pre manufacturing 'confidence'… You dont know what you dont know" ([KiCad forum, post 84, 2026-05-11](https://forum.kicad.info/t/68747)) [user].
- One maker had six designs manufactured. A connector faced into the board and supply nets kept the default width. They would keep the netlist round trip if they could keep only one check ([2026-08-16, updated 2026-11-15](https://mouro.ai/blog/pcb-design-with-ai/)) [user].

**4. Plan and price**

- Flux answers "Are ACUs used when a response is not useful?" with "Yes". An extra unit costs $2 ([docs](https://docs.flux.ai/account/copilot-credits)) [vendor].
- Several people in one thread spent $50 to $140 with little result ([1](https://news.ycombinator.com/item?id=48368721), [2](https://news.ycombinator.com/item?id=48368798), [3](https://news.ycombinator.com/item?id=48370685), 2026-06-02) [user].
- A satisfied Flux user still built a way to do the research outside Flux to save money ([2026-12-28](https://news.ycombinator.com/item?id=51080392)) [user].
- 60% of 1,100 people block system changes they have not approved ([survey of April 2026](https://stackoverflow.blog/2026/12/24/agents-on-a-leash-agentic-ai-remains-mostly-monitored-at-work/)) [measured, software work].
- freppy already has a cost limit for a chat and approval of repairs. The new part is the plan before a build.

**5. Part swap**

- KiCad users ask how to record substitutes ([2026-11-20](https://forum.kicad.info/t/72489)) and call an alternates field "a real need" ([2026-11-11](https://forum.kicad.info/t/72360)) [user].
- One user says the best part of their agent setup is that it redesigns and reroutes when a part is out of stock ([2026-10-17](https://news.ycombinator.com/item?id=50130212)) [user].

**6. Finish my board**

- Via stitching has 99 votes and is the most wanted open KiCad request. Tidying tracks after routing has 27 ([forum tally, 2026-05-14](https://forum.kicad.info/t/68747), votes read on GitLab 2026-12-29) [measured].
- One user's board sat at 90% for six months and was then finished quickly by an agent and a router ([2026-09-19](https://news.ycombinator.com/item?id=49768092)) [user].
- Flux's exports include Gerber, ODB++, IPC-2581 and STEP, but no KiCad project ([docs](https://docs.flux.ai/reference/data-portability)) [vendor].
- [KiCadRoutingTools](https://github.com/drandyhaas/KiCadRoutingTools) is MIT, has 1,019 stars and changed today. Test it before writing more routing code.

**7. Mating parts**

- Turned connectors are first in the tscircuit maintainer's list, and one of the six designs above had one too.
- The reversed pin order on a shield is already in our own reports.

**8. Bring-up**

- The synthesizer maker added a path from the audio output back to the controller. After first manual tests, the rest of bring-up ran automatically ([2026-11-14](https://cpldcpu.github.io/2026/11/14/touchsynth/)) [user].
- An engineer lists design for test among the things that need reliable automation, next to connector placement and part management ([2026-09-17](https://news.ycombinator.com/item?id=49738202)) [user].

**9 and 10. Undo, point and ask**

- 63% of the 1,100 people rarely or never let agents run fully alone (same survey as in 4) [measured].
- "I would have done a better layout for these three components faster than typing that prompt" ([2026-08-27](https://forum.kicad.info/t/71403)) [user].
- The author of a KiCad assistant added placement blocks that the user can move ([forum](https://forum.kicad.info/t/71888)) [user].

**11. Routing failure**

- tscircuit: [router issue 3130](https://github.com/tscircuit/tscircuit-autorouter/issues/3130) asks for a report of what cannot be routed. In [issue 2868](https://github.com/tscircuit/tscircuit-autorouter/issues/2868) a six-layer board never finishes.
- The synthesizer failed on two layers. It needed four layers and several hints about moving blocks [user].

**12. Firmware**

- The maker of the six designs calls firmware the best source of requirements [user]. This is the thinnest evidence in the table.

## Position against others

- **Flux price:** Build $100, Pro $250 and Teams $500 a month, according to a [third-party tracker](https://pricingsaas.com/companies/flux) read 2026-12-28. The tracker and Flux's docs disagree on the allowance.
- **tscircuit:** MIT, 3,266 stars, 710 issues opened across its organisation since 2026-06-01 [measured]. This is an active project. People report working boards ([2026-06-03](https://news.ycombinator.com/item?id=48378186)) [user].
- **atopile** moved new projects to a browser product. It admits that some valid local projects could no longer pick parts ([2026-08-06](https://atopile.io/blog/atopile-v16)). [judgement] Its local users are a group freppy can win.

## Do not build now

All of this is [judgement].

- **Field simulation.** It has 96 votes in KiCad, but it is a product of its own and would not fix our weak boards.
- **Enclosures and firmware writing.** Flux covers them on paper, and general coding agents write firmware.
- **Another general KiCad tool server.** One forum user already jokes about "4 million other KiCad MCP things".
- **A router for large or fast boards.** A company that makes such boards says the tools it tried could not cope ([2026-09-17](https://news.ycombinator.com/item?id=49737311)).
- **Accounts and shared cloud editing.** They would remove the local advantage.
- **Scraping shops.** The catalogue in the next section avoids it.
- **A large block library at once.** Six checked blocks are worth more than 60 drafts.

## Parts and prices without revealing the design

Downloading a whole catalogue tells the server nothing about the design. Searching online does.

| Source | Size | Age on 2026-12-29 | Licence |
|---|---|---|---|
| [CDFER/jlcpcb-parts-database](https://github.com/CDFER/jlcpcb-parts-database), SQLite of parts in stock | 516 MB | File dated today, rows not checked | MIT for the project |
| Same source, basic and preferred parts (CSV) | 1.3 MB, 1,586 rows | File current, but **rows fetched 2026-09-21 to 2026-11-20**, half before 2026-10-10 | MIT for the project |
| [yaqwsx/jlcparts](https://github.com/yaqwsx/jlcparts) | First volume 23.6 MB, total not measured | 2026-12-22. Updates have failed since then ([issue 167](https://github.com/yaqwsx/jlcparts/issues/167)) | MIT for the project |
| [Bouni/kicad-jlcpcb-tools](https://github.com/Bouni/kicad-jlcpcb-tools) | 891 MB in 12 volumes | 2026-12-21 | Not checked for the data |

What follows from this:

- A fresh file date does not mean fresh stock. Read the age of each row and show it.
- The small CSV has the AMS1117-3.3, TP4056, BSS138 and STM32F103C8. It lacks RP2040, ESP32-S3-WROOM, USBLC6, CH340, DRV8833, AP2112K and MCP73831 [measured by name search]. The large file is needed for whole boards.
- These licences cover the projects. We found no permission from the shop for its catalogue data. Let each user download the file and do not ship it with freppy.
- Use the catalogue to choose. Offer one live check of the final list just before ordering, only after the user agrees.
- All four cover one supplier group. We found no offline catalogue for Digi-Key or Mouser.

## The 25 blocks

The order is [judgement]: how often the part appears, how much damage a mistake does, and how well blocks combine.

**Files** is the number of KiCad schematic files on GitHub that mention the part name (code search, 2026-12-29) [measured, approximate]. It includes copies and embedded libraries. It is not a count of finished boards. All links opened on 2026-12-29 unless marked.

| # | Block | Files | Official source |
|---|---|---|---|
| 1 | USB-C 5 V input with CC resistors | 10,416 (receptacle) | [TI USB-C primer](https://www.ti.com/lit/wp/slly021/slly021.pdf), [USB-IF specification](https://www.usb.org/document-library/usb-type-cr-cable-and-connector-specification-release-25) |
| 2 | 3.3 V linear regulator | 4,800 AMS1117, 2,232 AP2112K | [AP2112](https://www.diodes.com/assets/Datasheets/AP2112.pdf), [AMS1117](http://www.advanced-monolithic.com/pdf/ds1117.pdf) |
| 3 | RP2040 with flash, crystal and USB | 6,056 | [Design guide](https://datasheets.raspberrypi.com/rp2040/hardware-design-with-rp2040.pdf), [KiCad files, MIT](https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip) |
| 4 | ESP32-S3 module | 2,524 | [Espressif checklist](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32s3/schematic-checklist.html), [module datasheet](https://documentation.espressif.com/esp32-s3-wroom-1_wroom-1u_datasheet_en.pdf) |
| 5 | USB data lines with surge protection | 4,488 USBLC6-2 | [ST USBLC6-2](https://www.st.com/resource/en/datasheet/usblc6-2.pdf) |
| 6 | Buck converter, 12 or 24 V to 5 V | 1,098 LM2596, 325 MP1584, 131 TPS54331 | [TI TPS54331](https://www.ti.com/lit/ds/symlink/tps54331.pdf), [TI LM2596](https://www.ti.com/lit/ds/symlink/lm2596.pdf) |
| 7 | Supply input with fuse and reverse protection | Not countable by name | [TI SLVA139](https://www.ti.com/lit/an/slva139/slva139.pdf) |
| 8 | ESP32-C3 module | 632 MINI, 537 WROOM | [Espressif checklist](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32c3/schematic-checklist.html) |
| 9 | ESP32 module | 2,432 | [Espressif checklist](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32/schematic-checklist.html) |
| 10 | Lithium cell charger | 1,184 TP4056, 1,016 MCP73831 | [Microchip MCP73831](https://ww1.microchip.com/downloads/en/DeviceDoc/MCP73831-Family-Data-Sheet-DS20001984H.pdf) |
| 11 | Battery and USB power sharing | 169 BQ24075 | [TI BQ24075](https://www.ti.com/lit/ds/symlink/bq24075.pdf) |
| 12 | I2C bus with pull-ups and sensor or display header | 2,080 SSD1306 | [TI SLVA689, pull-up values](https://www.ti.com/lit/an/slva689/slva689.pdf) |
| 13 | 3.3 V to 5 V level shift for I2C | 2,648 BSS138 | [onsemi BSS138](https://www.onsemi.com/pdf/datasheet/bss138-d.pdf) for the part. NXP AN10441, for the circuit, did not open. |
| 14 | Addressable LED output with 5 V buffer | 3,032 WS2812B, 332 74AHCT125 | [TI SN74AHCT125](https://www.ti.com/lit/ds/symlink/sn74ahct125.pdf), [WS2812B datasheet, shop copy](https://cdn-shop.adafruit.com/datasheets/WS2812B.pdf) |
| 15 | Brushed motor driver | 482 TB6612, 459 DRV8833, 118 DRV8871 | [TI DRV8833](https://www.ti.com/lit/ds/symlink/drv8833.pdf), [TI DRV8871](https://www.ti.com/lit/ds/symlink/drv8871.pdf) |
| 16 | Stepper driver or driver module socket | 1,264 A4988, 455 TMC2209, 274 DRV8825 | [Allegro A4988](https://www.allegromicro.com/-/media/files/datasheets/a4988-datasheet.pdf), [TI DRV8825](https://www.ti.com/lit/ds/symlink/drv8825.pdf) |
| 17 | STM32F103 minimum system | 892 | [ST AN2586](https://www.st.com/resource/en/application_note/an2586-getting-started-with-stm32f10xxx-hardware-development-stmicroelectronics.pdf) |
| 18 | RP2350 minimum system | 2,380 | [Design guide](https://datasheets.raspberrypi.com/rp2350/hardware-design-with-rp2350.pdf), [KiCad files, MIT](https://datasheets.raspberrypi.com/rp2350/Minimal-KiCAD.zip) |
| 19 | USB to serial with automatic reset | 1,900 CH340, 1,232 CP2102, 275 FT232RL | **None verified.** WCH did not answer; Silicon Labs and FTDI refused access. |
| 20 | microSD card | 1,832 | [Espressif pull-up requirements](https://docs.espressif.com/projects/esp-idf/en/latest/esp32/api-reference/peripherals/sd_pullup_requirements.html) |
| 21 | Relay, solenoid or load switch with flyback diode | 451 ULN2003 | [TI ULN2003A](https://www.ti.com/lit/ds/symlink/uln2003a.pdf) |
| 22 | CAN interface | 767 SN65HVD230, 412 TJA1051 | [TI SN65HVD230](https://www.ti.com/lit/ds/symlink/sn65hvd230.pdf) |
| 23 | Current and voltage measurement | 818 ADS1115, 604 INA219 | [TI INA219](https://www.ti.com/lit/ds/symlink/ina219.pdf), [TI ADS1115](https://www.ti.com/lit/ds/symlink/ads1115.pdf) |
| 24 | ATmega328P minimum system | 1,496 | [Microchip AN2519](https://ww1.microchip.com/downloads/en/Appnotes/AN2519-AVR-Microcontroller-Hardware-Design-Considerations-00002519B.pdf) |
| 25 | RS-485 interface | 364 MAX485 | [TI THVD1450](https://www.ti.com/lit/ds/symlink/thvd1450.pdf) |

Next in line: nRF52840 (1,106, [Nordic](https://docs.nordicsemi.com/bundle/ps_nrf52840/page/ref_circuitry.html)), op-amp stage (1,544 LM358, [TI](https://www.ti.com/lit/ds/symlink/lm358.pdf)), BME280 (748, [Bosch](https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf)), real-time clock and I2S amplifier.

**Start with blocks 1 to 6** [judgement]. They cover input, supply, controller and USB, where a mistake kills the whole board.

### What may be copied

This is our reading, not legal advice.

| Source | Use |
|---|---|
| Raspberry Pi minimal KiCad files | MIT licence inside the ZIP. May be copied with the notice. The PDF guide is CC BY-ND, so do not adapt its drawings. |
| [atopile/packages](https://github.com/atopile/packages) | MIT, about 120 packages, last change 2026-04-29. A good second opinion on values. |
| [Crossprobe design blocks](https://github.com/Crossprobe-AI/kicad-design-blocks) | Apache-2.0, 6 blocks with page citations. The project calls them drafts until a person has reviewed them. |
| [espressif/esp-dev-kits](https://github.com/espressif/esp-dev-kits) | Apache-2.0 |
| TI documents | Allowed for developing with TI parts; other reproduction is prohibited. Use facts and cite the page. Do not copy drawings. |
| Other makers' datasheets | Same approach: draw our own circuit from the facts. |
| Olimex designs | GPL-3.0. Do not use. |

Blocks need a status: draft, checked by a person, or built and measured. Show it to the user. [judgement]

## What makes an agent pleasant, applied to boards

The surveys show what people use and how closely they watch it. They do not say why they like a tool. The choice below is [judgement].

- **Show the plan first.** Changing a plan is cheap, changing a finished layout is not.
- **Show cost before and during a job, and stop at the limit.**
- **Make every step reversible.**
- **Answer questions while a long job runs.**
- **Let people move a block by hand and continue from there.**
- **Report evidence, not confidence.** "14 passed, 1 failed, 2 not checked" is more useful than "looks good".
- **Keep the reasons for rejected parts,** so that the next run does not propose them again.

Leave out personalities, voice and several agents talking to each other. In the April survey 68% preferred predictable setups with one agent.

## Traps in the features now being built

Already sent to the agents concerned.

- **Order files:** the rotation sign for bottom parts differs between two popular tools ([one](https://github.com/bennymeg/Fabrication-Toolkit/issues/101), [other](https://github.com/Bouni/kicad-jlcpcb-tools/issues/636)). KiCad's command line exports positions in inches by default.
- **Milling files:** mods assumes 72 DPI when a PNG does not state its resolution.
- **Schematics:** `(power global)` is KiCad 10 syntax and older versions cannot open it ([issue 922](https://github.com/tscircuit/circuit-json-to-kicad/issues/922)).
- **Converter:** an old-style arc can turn into a silkscreen path metres wide ([issue 407](https://github.com/tscircuit/kicad-to-circuit-json/issues/407)).
- **CI:** treat files from a pull request as untrusted and take the rules from the base branch.

## Looked for and not found

- **An independent success rate for Flux.** We found only vendor claims and single reports.
- **A benchmark for complete boards made from a description.** [EEBench](https://eebench.org/blog/can-ai-design-circuit-boards-yet/) covers 13 circuit tasks in simulation, and its best score was 61.6% (2026-09-01). It does not test layout or manufacture, and the atopile team runs it. [judgement] A published freppy pass rate with failures would therefore stand out.
- **Direct access to Reddit, Trustpilot and G2.** Trustpilot and G2 refused access, and a search for Reddit threads found none. No claim here rests on them.
- **A paid tscircuit plan.** We found none, only a search summary saying that nothing can be paid for at present.
- **Official KiCad blocks.** The [repository](https://gitlab.com/kicad/libraries/kicad-design-blocks) has folders but no circuits yet (last activity 2026-11-16).
- **How often each block appears in finished boards.** The file counts are the closest we got.
- **Permission to redistribute the parts catalogue,** and an offline catalogue from other distributors.
- **Proof that block libraries raise the pass rate.** Nobody seems to have published it. Feature 1 rests on indirect evidence, so run its test first.

One source is described without a link: a parts maker's blog (JLCPCB, 2026-11-20) in which an engineer corrected three misread reference connections and rejected the first placement. The board had not been made. Its address names a product that our rules keep out of files.
