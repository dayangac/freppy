# Research feed

## 2026-12-29

Covers about 2026-12-01 to 2026-12-29. No outside tool was run. "Tested" means that freppy's own code was run on scratch copies or on small made-up circuits.

### 1. Checks go silent when net names or references are unusual: build

- **Complaint:** kicad-happy returned nothing, with no warning, on a 4-layer board whose nets are named `<GND>` and `<+3V3>` and whose parts are named `U_MCU_1` and `C_EMMC_1`. "There was no warning, so the report read as clean."
- **Who:** a user, [kicad-happy #72](https://github.com/aklofas/kicad-happy/issues/72), 2026-12-07. The maintainer confirmed both causes on 2026-12-08. Version 3.0.3 fixed the net names. The user reported on 2026-12-21 that ground-plane errors (GP-001) fell from 289 to 15 on four boards, and that the decoupling check was still empty with their references.
- **freppy today:** has the same two gaps. Tested:
  - `is_ground("<GND>")` is false and `supply("<+3V3>")` finds no rail (`src/freppy/checks/names.py`).
  - A 3.6 V part on 5 V gives a `supply-voltage-limit` error with `+5V` and `GND`, and nothing with `<+5V>` and `<GND>`. An SDA line pulled to ground behaves the same way.
  - A chip without a capacitor gives `decoupling-missing` as `U1` and nothing as `U_MCU_1`. `_find_kind` in `src/freppy/checks/circuit.py` needs a digit straight after the letters. Parts from KiCad's standard libraries are often recognised by library name instead, so private libraries are hit hardest.
- **Could freppy resolve it:** yes. Remove one pair of enclosing brackets before matching, accept a separator after the reference letters, and report a gap when a board has no recognised ground, chip or capacitor.
- **Cheapest test:** run the existing check tests a second time with bracketed nets and with `U_X_1` references. The findings must be the same.

### 2. Boards from KiCad 10 lose content in a repaired copy: build

- **Change:** KiCad tagged [10.0.9](https://gitlab.com/kicad/code/kicad/-/tags/10.0.9) on 2026-12-11 and [11.0.0-rc1](https://gitlab.com/kicad/code/kicad/-/tags/11.0.0-rc1) on 2026-12-15. Their board format numbers are [20260206](https://gitlab.com/kicad/code/kicad/-/raw/10.0.9/pcbnew/pcb_io/kicad_sexpr/pcb_io_kicad_sexpr.h) and [20261031](https://gitlab.com/kicad/code/kicad/-/raw/11.0.0-rc1/pcbnew/pcb_io/kicad_sexpr/pcb_io_kicad_sexpr.h).
- **Who:** a forum user expects a wave of "the plug-in I was using no longer works in the new Kicad" once version 11 is in use ([KiCad forum](https://forum.kicad.info/t/hide-ai-llm-posts-via-tags/72864), 2026-12-19). This is a prediction about plugins in general. No complaint about freppy exists.
- **freppy today:** reads version 10 boards, but `src/freppy/export/source.py` accepts source files only up to 20241229 when it carries content over. `docs/PARTS.md` states this limit. Tested on the `enable_low` test board with only its format number changed to 20260206: the export left out the board's plot settings and half of the footprint fields (14 of 28), and shrank from 36.0 kB to 27.2 kB. A note says that drawings, text and settings are left out. The output is always a version 9 file.
- **Could freppy resolve it:** yes for version 10, with work on the format differences. Version 11 is still a candidate, so refuse it clearly for now. Until then, a repaired copy of a version 10 board should not be offered as a finished board.
- **Cheapest test:** open and export three real version 10 boards, then compare drawings, fields and settings with the source. This needs KiCad 10, and 9.0.7 is installed here. The test above changed a number only and used no real version 10 file.

### 3. Agent layouts pass DRC but miss basic engineering rules: build

- **Evidence:** in the [DeepPCB benchmark](https://arxiv.org/abs/2612.22897) (preprint, 2026-12-14), 652 of 672 layouts were connected and passed KiCad's DRC, but 206 met every engineering criterion. Named faults are decoupling capacitors far from their pins, unmatched memory traces and thermal vias outside their pads. One capacitor was 31 mm from its pin. The authors defined the criteria themselves. The HTML version is cut off after section 3.1, and the PDF was not opened, so the thresholds were not read.
- **Second case:** the maker of a 377-part audio board designed by agents says a review step caught two capacitors routed 11 and 22 mm from their pins, "which DRC was happy with" ([KiCad forum](https://forum.kicad.info/t/72820), 2026-12-16, self-reported).
- **freppy today:** partly. `decoupling-far` warns beyond 10 mm in a straight line, or 25 mm for through-hole chips. In a build, `src/freppy/author/evaluate.py` rejects a candidate only for errors, so a board with this warning can win. `score.py` uses the mean distance, which can hide one distant capacitor. No thermal via check was found.
- **Could freppy resolve it:** yes for capacitor distance, because pads and nets are known. Length matching belongs to high-speed work, which the plan leaves out.
- **Cheapest test:** build one candidate by hand with nine capacitors close and one 31 mm away. It should lose to the same board with all ten close, and the report should name the capacitor. Then count this warning on the winners of existing builds.

### 4. Generated designs are hard for a person to take over: watch

- **Complaint:** about the same audio board, "The schematics are basically unreadable", and changing the design by hand later is "nearly impossible". The maker agreed that readability was never checked.
- **Who:** one forum member, [KiCad forum](https://forum.kicad.info/t/72820), 2026-12-16.
- **freppy today:** no. Builds produce a board and no schematic file, and the plan puts schematic drawings out of scope. A user would have even less to read.
- **Could freppy resolve it:** not soon. [GUARD](https://arxiv.org/abs/2612.40264) (preprint, 2026-12-24) draws schematics from netlists with a fixed engine and checks the result against the netlist; it passed on all 152 of its circuits. Those are analog circuits for Cadence, not KiCad boards. Only the abstract was read.
- **Cheapest test:** give three people a freppy board with its netlist and ask them to change one part. Reopen the scope decision if they ask for a schematic first.

### Not checked

- Reddit refused access (HTTP 403), and so did KiCad's December blog address.
- The changelog pages of [Quilter](https://www.quilter.ai/changelog) and [Flux](https://www.flux.ai/p/changelog) opened. No December entry was seen in the parts that were read.
- For JITX and DeepPCB (the InstaDeep product, unrelated to the benchmark above) only a landing page was read.

## 2026-12-29, second pass

Four entries. All links were opened directly unless marked. Entries already covered in this folder are left out.

### 5. Solder mask opened by a zone gets past KiCad's rule check: build

- **Complaint:** a zone on `F.Mask` or `B.Mask` bares the copper under it, so solder can bridge from a pad to its neighbour. KiCad 10.0.4 reports `solder_mask_bridge` for a filled rectangle and nothing for a zone of the same shape. On a real board with bare strips it "was only noticed in a rendered picture".
- **Who:** a user, [kicad-happy #85](https://github.com/aklofas/kicad-happy/issues/85), 2026-12-25, open, no reply yet.
- **freppy today:** has the same gap, because it relies on KiCad here. Tested with KiCad 9.0.7 on a made-up board, two resistors with a ground track beside each and an opening over one of them:

| Opening on `F.Mask` | KiCad 9.0.7 | `freppy ci` |
|---|---|---|
| Filled rectangle | 2 `solder_mask_bridge` errors | the same 2 errors |
| Zone, same shape | nothing about the mask | nothing about the mask |

  The exported mask Gerber has the opening in both cases. `freppy order` says nothing about the mask either.
- **Could freppy resolve it:** yes. In the temporary copy that goes to KiCad, add each filled mask zone as a filled polygon on the same layer. Tested by hand: KiCad then reports both bridges, and reports none when all the copper there is on one net. That second result matters, because bare areas are often deliberate.
- **Cheapest test:** the three boards above as a failing test: zone with two nets, rectangle with two nets, zone with one net. Expected: 2, 2 and 0 mask errors.

### 6. The turn of a part depends on the part number, not on the package name: watch

- **Change:** a proposed patch for Fabrication-Toolkit compares KiCad's pads with the supplier's own footprint drawing for each part number. On its author's board of 169 placements, a table keyed by footprint name was wrong for several parts: two `SOT-23-6` parts needed 270° instead of 180°, and one QFN-20 needed 0° instead of 90°.
- **Who:** a contributor, [Fabrication-Toolkit #264](https://github.com/bennymeg/Fabrication-Toolkit/pull/264), 2026-12-02. They closed it unmerged on 2026-12-25 without giving a reason. The figures are their own.
- **freppy today:** `order` ships no table of turns. It saves a turn that the user has checked, under package, part number and side (`turn_key` in `src/freppy/features/order/ready.py`). That fits this evidence. Do not add a table keyed by package name. When a part has no number, the value takes its place, so the risk remains there.
- **Could freppy resolve it:** partly. A lookup would fill in the turns, but it sends every part number to the supplier's site. That is the open decision in `part_lookup.md`.
- **Cheapest test:** if the user allows the lookup, compare its answer with JLCPCB's preview for 10 parts with polarity, on both sides. Stop at the first wrong turn that is called certain.

### 7. Flux now joins several boards in one project: watch

- **Change:** boards of one Flux project share a schematic and a netlist, and Flux "knows which connector carries which net" ([Flux](https://www.flux.ai/p/blog/multi-board-pcb-design), 2026-12-14). This is a vendor claim. The page gives no error rate, and Flux was not run.
- **Why it matters here:** feature 7 in `next_features.md` ("What plugs in here?") says that neither Flux nor tscircuit has it. That now holds only for a board, module or cable made outside the project; the page does not mention checking those.
- **Could freppy resolve it:** yes, as already planned. Aim feature 7 at bought modules, cables and existing KiCad boards, and not at two boards designed together.
- **Cheapest test:** the one already set for feature 7, with every mating part taken from outside the project.

### 8. Flux calls a board manufacturable on its own rule check: skip

- **Change:** Flux gave one model the same brief in Flux and in a coding agent with KiCad ([Flux](https://www.flux.ai/p/blog/flux-vs-codex-pcb-design-benchmark), 2026-12-14). It calls its own result "a manufacturable board" because it is fully routed with no rule errors. The run took about 10 hours, against 2 h 48 min for the other.
- **Who:** the vendor, with one board and one run each. The page mentions no outside judge and no board that was built. The other run left 20 checks open and was stamped "do not fabricate".
- **Could freppy resolve it:** nothing to fix. A six-layer board with a processor and Ethernet is outside the plan. Do not cite it as a success rate.
- **Cheapest test:** none.

### Looked at, no entry

- **mods and home milling:** no new complaint found. The [mods tracker](https://gitlab.fabcloud.org/pub/project/mods/-/issues) has had no new issue since 2026-04-26. That one, [issue 43](https://gitlab.fabcloud.org/pub/project/mods/-/work_items/43), says that sending pictures to a Carvera program from another page loads the same file into both inputs. The last commit is from 2026-10-15.
- **Bottom parts:** [tscircuit's placement export #41](https://github.com/tscircuit/circuit-json-to-pnp-csv/issues/41) (2026-11-20, open) is one more case of the known disagreement about the sign. No order was placed to settle it. Nothing new was found for PCBWay.
- **JLCONE:** users say that JLCPCB's desktop program refuses the parts list from Fabrication-Toolkit ([KiCad forum](https://forum.kicad.info/t/72131), 2026-10-22 to 2026-11-10). freppy uses the columns from JLCPCB's help pages, but its files were not tried in JLCONE.
- **KiCad 10 design blocks:** no new complaint in December in the forum search. The older threads came up as search results and were not opened.
- **Releases:** kicad-happy has nothing after 3.0.3. [kicad-tools 0.38.0](https://github.com/2AMLogic/kicad-tools/releases/tag/v0.38.0) (2026-12-27) removed its MCP server in favour of the command line. [atopile 0.16.24](https://atopile.io/blog/atopile-0-16-24) (2026-12-04) dropped VS Code and added a simulation of voltage drop on supply rails. No December release was found for Quilter or DeepPCB.
- **Correction to "Not checked" above:** Flux's changelog showed no December entry, but its [blog](https://www.flux.ai/p/blog) has several.

## 2026-12-30

Three entries, for about 2026-12-20 to 2026-12-30. "Tested" means freppy's own code on scratch copies or made-up circuits. No outside tool was run.

### 9. KiCad 11 has no `pcbnew` module, and freppy fills zones with it: done

- **Done on 2026-12-30:** freppy was tested with 11.0.0-rc1 and repaired; see "KiCad 10 and 11" in `docs/PARTS.md`.

- **Change:** KiCad's [developer page](https://dev-docs.kicad.org/en/apis-and-binding/pcbnew/index.html) (no date, read 2026-12-30) says that the old Python bindings "have been removed in KiCad 11". The folder `pcbnew/python/swig` exists in the source of 10.0.9 and is gone in 11.0.0-rc1.
- **Who:** everyone who moves to version 11. One user reports that [Fabrication-Toolkit #267](https://github.com/bennymeg/Fabrication-Toolkit/issues/267) (2026-12-26, open) cannot be installed there for this reason. No complaint about freppy exists.
- **freppy today:** will break. `fill_zones` in `src/freppy/export/fill.py` runs a script that imports `pcbnew`. Builds, `order`, `finish` and the recheck of a repair all call it. Tested with a Python that lacks the module: "KiCad could not fill the zones: ModuleNotFoundError: No module named 'pcbnew'". This comes on top of the file format limit in entry 2.
- **Could freppy resolve it:** yes. `kicad-cli pcb drc` has `--refill-zones` and `--save-board` in the source of 10.0.9 and 11.0.0-rc1. The installed 9.0.7 does not offer them, so keep the present way for version 9. Until then, name the KiCad version in the error.
- **Cheapest test:** on a machine with KiCad 10, fill five boards both ways and compare the filled areas. Then repeat the command line way with 11.0.0-rc1. The command also runs the rule check, so measure the extra time.

### 10. A crystal wired to its metal lid passes every check: build

- **Complaint:** in tscircuit, a crystal with a four-pad footprint gets a two-pin layout, so its second pin lands on pad 2. On most such crystals pads 1 and 3 are the crystal, and pads 2 and 4 are the lid, which is grounded. "So wiring the crystal by `X1`/`X2` and grounding the lid shorts XTAL_OUT to GND."
- **Who:** one contributor, [core #6437](https://github.com/tscircuit/core/pull/6437), 2026-12-29, with a failing test. A [fix](https://github.com/tscircuit/core/pull/6438) is open.
- **freppy today:** has no check for it. Tested without datasheet facts, on a microcontroller with an 8 MHz crystal in KiCad's footprint `Crystal_SMD_3225-4Pin_3.2x2.5mm`, as a KiCad and as a tscircuit design:

| Wiring | Findings |
|---|---|
| Right: pads 1 and 3, lid grounded | none |
| Two-pin symbol, signal on pad 2 | none |
| Four-pin symbol, signal on pad 2, pads 3 and 4 grounded | none |
| Oscillator output joined to ground | none |

  `crystal-load` stops as soon as fewer than two nets of the crystal are not ground. `pin-pad-mismatch` looks for pins without a pad, not for pads without a pin. The review by the model was not run.
- **Could freppy resolve it:** yes. Warn when a four-pad crystal has its two signals on neighbouring pads, or has a two-pin symbol. Report an error when an oscillator pin of a chip is on ground while a crystal is fitted. Keep the first a warning: KiCad also has a symbol with ground on pins 2 and 3, so only the datasheet settles the order.
- **Cheapest test:** the four circuits above as a failing test, with 0, 1, 1 and 1 findings expected. Then run the rule on the boards in `bench/corpus` and read every hit.

### 11. Rules kept from earlier builds doubled the finished boards: watch

- **Evidence:** in [Pallas14](https://arxiv.org/abs/2612.23474) (preprint, 2026-12-15), an agent built 15 training boards in KiCad and wrote down 53 rules. On 15 new boards, built twice each, 16 of 30 runs passed every required check with the rules and 8 of 30 without (p = 0.035). The median cost was $10.82 against $9.80.
- **Limits:** one model, and the new boards were chosen to resemble the training boards. Rules did not help with unconnected pads, because the agent's own check does not report them. The authors planned one pass and added the second after seeing the first.
- **Who:** the two authors, about their own tool. The HTML version was read in parts.
- **freppy today:** a search of `src/freppy` found no store of lessons between builds. Many of the most cited rules are about running KiCad, such as saving after a refill. freppy's code does those steps itself, so the gain may be smaller here.
- **Could freppy resolve it:** yes, with a short file of rules that a person approves. A check in code is better wherever one is possible.
- **Cheapest test:** list why the existing benchmark builds failed. If the same cause that a model could avoid appears in at least three of them, write five rules by hand and rebuild those boards with and without them. Otherwise drop the idea.

### Looked at, no entry

- **kicad-happy:** [#87](https://github.com/aklofas/kicad-happy/issues/87) and [#83](https://github.com/aklofas/kicad-happy/pull/83) (2026-12-25) join nets at bus entries that KiCad keeps apart. freppy takes its netlist from `kicad-cli`, so its own code does not decide this. [#84](https://github.com/aklofas/kicad-happy/issues/84) reports a false error for missing I2C pull-ups on a board with one chip and a connector. freppy's rule already skips that case.
- **Two parts on one footprint:** a contributor wants a quantity field, because a fuse holder made of two clips is ordered as one ([Fabrication-Toolkit #265](https://github.com/bennymeg/Fabrication-Toolkit/pull/265), 2026-12-22). `order` has no such field either. This is one report.
- **Older format from KiCad 11:** `kicad-cli project downgrade` could feed version 11 boards to freppy later. In rc1 it [breaks library paths](https://gitlab.com/kicad/code/kicad/-/issues/26402) and still exits with 0 (2026-12-29, open).
- **New tool:** [PCB/DC](https://news.ycombinator.com/item?id=51018192) (2026-12-23) turns Python into a placed and routed KiCad board and lets KiCad check it. Its maker calls the examples "definitely not professional-grade". No results were given.
- **Releases:** no KiCad tag after 11.0.0-rc1. atopile's tracker showed no new issue since 2026-12-20. Flux's blog shows one later post, a model update (2026-12-21). No later dated post was seen for Quilter. The JITX, DeepPCB and tscircuit blog pages gave no dates that could be read. Reddit was not tried again.

## 2026-12-30, second pass

Three entries, for about 2026-12-26 to 2026-12-30. All three start from one source: the owner of the router [KiCadRoutingTools](https://github.com/drandyhaas/KiCadRoutingTools/issues/2321) routed 650 boards and compared 639 of them with the designers' own (2026-12-29). By their count 175 could go to a fab as they were, and 232 had a place that an engineer would redraw. The figures are theirs, about their own tool, and were not repeated here. "Tested" means freppy's own code on made-up boards. No outside tool was run.

### 12. A capacitor sits beside its pin, but the copper takes a long way round: watch

- **Complaint:** a signal is laid between a capacitor and the pin it serves, so the supply reaches the capacitor "8 to 21 mm round or through two vias". Between 18.2% of the capacitors and their pins lay a foreign track, against 3.8% on the designers' boards. This covers 264 capacitors on supplies without a poured area.
- **Who:** the router's owner, [KiCadRoutingTools #2314](https://github.com/drandyhaas/KiCadRoutingTools/issues/2314), 2026-12-29. They report 5% instead of 16% on 44 boards after the short piece was reserved before the signals.
- **freppy today:** has the same gap, and does not see it. `decoupling-far` and the `decoupling` term in `src/freppy/author/score.py` both measure a straight line. Entry 3 was about distance, not about the way the copper takes. On two layers freppy pours ground, but supplies are tracks. Tested with freppy's router on 24 made-up boards, each with a 32-pin chip, four capacitors 3 to 4 mm from their pins and three 8-pin headers:

| Copper from capacitor to its pin | Capacitors |
|---|---|
| All, on 24 complete boards | 96 |
| Longer than 10 mm | 6, on 6 boards |
| Longest | 23.4 mm, at 3.7 mm in a straight line |

  On that worst board the pin's nearest capacitor by copper is another one, 17.0 mm away. `run_checks` gave no decoupling finding on any of the six boards. The boards are crowded on purpose and did not go through the scoring of a build, so 6 of 96 is not a rate for real builds.
- **Could freppy resolve it:** yes. Measure the way along tracks and vias, use it in the check and in the score, and name the capacitor. After that, let the router lay the short piece from pin to capacitor first.
- **Cheapest test:** two boards with the same placement, one with a direct track and one with a 20 mm detour. The second must get the finding and the lower score. Then count the finding on the winners of existing builds before touching the router.
- **Counted on real builds, 2026-12-30:** the way along tracks, vias and filled areas, centre to centre, from each capacitor to the nearest supply pin of a chip on its net. A long way is over 10 mm, or over three times the straight line and at least 3 mm more. Trial circuits and swapped parts were left out, and so were three boards that KiCad had rejected as not connected.

| Best layout of stored builds | Capacitors | Long way | Supply pins without a capacitor near by copper |
|---|---|---|---|
| One board per circuit, 22 circuits | 22, on 14 boards | 1 (4.5%) | 0 of 14 |
| All 81 boards of these circuits | 134 | 17 (12.7%) | 0 of 70 |

  The one case is the second capacitor of an LED board, 18.4 mm by copper and already 13.5 mm in a straight line; its pin has another one at 7.6 mm. Of the 17, 15 are the second capacitor of one night light, laid out again and again (57.9 mm at most, on one layer). Another capacitor was near by copper each time, so the planned finding would not have fired on any of these boards.
- **Verdict:** watch. Nothing was built. The sample is small, and one board per circuit is just under the limit of 1 in 20 that was set before the count; other layouts of the same circuits give more. Count again when there are builds with larger chips and several supply pins, where the made-up boards above showed the fault.

### 13. A high voltage gets no more room than any other net: build the check

- **Complaint:** the same router laid a 180 V net 0.13 mm from other copper where the designer's net class asks for 0.75 mm ([#2312](https://github.com/drandyhaas/KiCadRoutingTools/issues/2312), 2026-12-29). Ground was poured across isolation barriers: 0.13 mm from the other side on a board with 600 V relays, where the designer keeps 13.6 mm ([#2311](https://github.com/drandyhaas/KiCadRoutingTools/issues/2311)). The owner asks people not to use such boards without checking them.
- **Who:** the router's owner. No accident and no complaint about freppy was found.
- **freppy today:** partly. The plan warns about mains, and about supplies above 60 V, that "freppy does not check the distances and insulation it needs". `finish` keeps the net classes of a KiCad project. A build knows the volts of a net (`Plan.volts`), but no use of them for spacing was found, and `pour.py` sets one clearance for all nets. Tested: on a small board with a net named `+180V`, freppy's router laid ground 0.20 mm from it. The router, the machine check and the circuit checks gave no finding.
- **Could freppy resolve it:** the check, yes: compare the smallest gap around a net of known voltage with a published table, and say "not checked" when the voltage is unknown. A pass must not be called safe, because insulation also depends on the parts, dirt and the standard that applies. Mains boards stay a case for an expert.
- **Cheapest test:** the board above as a failing test, the same board with `+5V` as the clean case, and a relay with its contacts on mains and its coil on 5 V. Expected: a finding, none, and a finding. Take the distances from the standard itself, not from this entry.

### 14. One tiny via can make the whole board dearer: watch

- **Complaint:** 223 of 603 routed boards had holes under 0.2 mm where the designer had none, and on 45 of them it was a single via. "A fab prices the whole board by its finest feature."
- **Who:** the router's owner, [KiCadRoutingTools #2320](https://github.com/drandyhaas/KiCadRoutingTools/issues/2320), closed 2026-12-29. No bill or quote is shown.
- **freppy today:** its own router is not affected, because its vias start at a 0.3 mm hole. For a board brought in from KiCad, `order` does not mention it. Tested: one via with a 0.15 mm hole passes the check for `jlcpcb-2layer` without a remark, although the source note in that profile says that such holes cost more.
- **Could freppy resolve it:** yes, with a line under Look: how many holes are in the dearer range, and where. The limits have to become numbers in the machine profiles first. No price should be named.
- **Cheapest test:** count such holes on the KiCad boards that people bring in. Build the line if at least one board in ten has five or fewer of them. If boards have none or hundreds, nobody gains.

### Looked at, no entry

- **Other points from the same comparison:** thin supply tracks ([#2310](https://github.com/drandyhaas/KiCadRoutingTools/issues/2310)), missing ground vias ([#2317](https://github.com/drandyhaas/KiCadRoutingTools/issues/2317)) and pours that join plated pins solid ([#2318](https://github.com/drandyhaas/KiCadRoutingTools/issues/2318)). freppy's code already has widths from known currents, joining vias and thermal spokes. How well they do was not measured again.
- **New benchmark:** [28 agent layouts of one six-layer module](https://github.com/mfiumara/pcb-routing-benchmark) (created 2026-12-15). All 20 made with KiCad scripts or a KiCad tool server passed KiCad's rule check, and 3 of 8 made with tscircuit did. The author says that the tscircuit group had stricter rules and an extra conversion. The judges were two models, there is one design, and nothing was built. Six layers are outside the plan.
- **tscircuit:** [core #6442](https://github.com/tscircuit/core/issues/6442) puts ground vias through a 3.3 V inner plane, and [core #6445](https://github.com/tscircuit/core/issues/6445) shorts a hand-drawn track to a pour (both 2026-12-30, one user, open). In both, one of its own checks misses what another finds. Not tried on freppy.
- **Repeated references:** a user's order stopped because three logos were all called `REF**`, and the message did not say which ([kicad-jlcpcb-tools #986](https://github.com/Bouni/kicad-jlcpcb-tools/issues/986), 2026-12-29). `order` also names only the reference, not the place or the footprint. Add that when the file is next changed.
- **New tools:** [PCBL](https://github.com/dberget/pcbl) (2026-12-21), a language for boards with a separate checker that its maker calls proved; [fabPlane](https://forum.kicad.info/t/72956) (2026-12-25), KiCad tools for coding agents. Neither was run.
- **Releases and papers:** kicad-tools reached 0.40.0; its notes were read only up to 0.39.0. kicad-happy is still at 3.0.3. An arXiv listing for circuit boards showed no new paper on board design agents after GUARD (entry 4).
- **Not reached:** a search for Reddit threads gave none, and Reddit itself was not tried. Searches for new complaints about Flux, Quilter and DeepPCB gave only older or vendor pages.


## 2026-12-30, third pass

Three entries. Little was new after four hours, so this pass looked at older complaints in places that were not read before: Quilter's own user forum, Elektor, and the forums and trackers of people who mill boards. "Tested" means freppy's own code on made-up boards. No outside tool was run.

### 15. A milled board that is not flat passes the check and comes out with joined nets: build

- **Complaint:** "raw PCB material is almost always warped by as much as a 1mm", even when clamped. The user cuts deeper to be sure of getting through the copper, and the V-bit then cuts the tracks narrower than wanted.
- **Who:** the owner of a Shapeoko 5 Pro, [Carbide 3D forum](https://community.carbide3d.com/t/107767), 2026-10-19. Another Shapeoko owner cannot reach fine detail and asks about probing ([FlatCAM Evo #108](https://github.com/MariusAdrian88/FlatCAM_Evo/issues/108), 2026-12-19). For the Carvera, a contributor proposes showing the measured heights before the first cut ([#986](https://github.com/Carvera-Community/Carvera_Controller/pull/986), 2026-12-24, open).
- **freppy today:** assumes a flat board. The steps say "Fix the copper clad flat", and nothing in `make` mentions probing or how flat is flat enough. The check asks only whether the surface of the copper is cut, not whether the cut goes through it. Tested with `one_sided` from the tests of `make`, GRBL and the standard depth of 0.1016 mm, by moving the copper up or down in the simulation. The copper is 0.035 mm thick:

| Tool, gap between tracks | Report today | Copper 0.05 mm lower | 0.07 mm lower | 0.1 mm higher |
|---|---|---|---|---|
| 1/64 inch flat, 0.4 mm | 3 of 3 nets right | 3 of 3 | 0 of 3, all joined | 3 of 3 |
| 40° V-bit, 0.3 mm | 3 of 3 | 3 of 3 | 0 of 3, all joined | 3 of 3, cuts 0.04 mm into tracks |
| 60° V-bit, 0.4 mm | 3 of 3 | 3 of 3 | 0 of 3, all joined | 3 of 3, cuts 0.06 mm into tracks |

  The room for error is the depth less the copper, here 0.067 mm. The warp that the user describes is fifteen times that.
- **Could freppy resolve it:** yes, without driving a machine. Judge the cut at the bottom of the copper, and repeat the check for a board that lies lower and higher by an amount the user sets. Say in the steps how far the copper may be off, and that above this the program that sends the file has to probe the surface. For a flat tool a deeper cut gives more room and does not widen the gap; for a V-bit it does.
- **Cheapest test:** the table above as a failing test. Then mill one board with a measured low corner, and compare the nets that stay joined with those that were named. The second part needs a person with a mill.

### 16. Two connectors side by side leave no room for the plugs: build

- **Complaint:** Quilter placed two SMA connectors so close "that one cannot be used properly" once cables are attached.
- **Who:** an engineer at Elektor, in a demonstration in which they left the connectors free on purpose ([Elektor](https://www.elektormagazine.com/news/ai-pcb-layout-quilter), 2026-11-03). They now place connectors by hand. This is one board.
- **freppy today:** has the same gap. It turns connectors to face the edge, but no code was found that knows the size of a plug. Tested with the placement solver alone: two USB-C sockets with the size of KiCad's courtyard (10.64 mm wide) on one 50 mm edge, sharing two nets, 20 seeds. Their centres were 11.0 to 11.1 mm apart every time, with room to spare on the edge. `run_checks` said nothing. The scoring of a full build was not run.
- **How wide a plug is:** not settled. One user's product takes USB-C plugs of up to 12.5 mm, and their cable fitted with less than 1 mm to spare ([DigiKey forum](https://forum.digikey.com/t/70874), 2026-07-27). If that is its width, two such cables do not fit at 11.0 mm. The USB specification was not opened.
- **Could freppy resolve it:** yes for common families such as USB, SMA and barrel jacks: a short table of plug widths, each with its source, used as extra room between neighbours on an edge and as a warning on boards brought in. Where the family is unknown, say nothing.
- **Cheapest test:** read the widths for USB-C, micro USB and SMA from the standard or a maker's drawing. Then count neighbours that are too close on the boards of stored builds and on boards that people finished themselves. Build only if finished boards rarely trip it, since a designer may accept one plug at a time.

### 17. The sense line of a current shunt shares copper with the load: watch

- **Complaint:** Quilter has "no knowledge of Kelvin connections and no way to express that, so any current measurement stuff has to be done by hand".
- **Who:** a self-described advanced hobbyist, [Quilter forum](https://community.quilter.ai/t/408), 2026-12-24, no reply yet. They finished two boards and call it "an open question" whether the tool saves time.
- **freppy today:** has no notion of it either; a search for Kelvin found nothing in the code. Tested with freppy's router on 20 made-up boards, each with a shunt, two terminals and an amplifier with two sense pins. On 6 of 40 nets the sense line shared 3.1 to 8.1 mm of track with the load. By calculation, 8.1 mm of 0.2 mm track in 0.035 mm copper is about 20 mΩ, a fifth of a 100 mΩ shunt. Load tracks in a real build are wider when the current is known, so the error is smaller there. No check reported it.
- **Could freppy resolve it:** yes. Where a low-value resistor sits between a load and the sense pins of a chip, route the sense lines from the pad of the resistor by themselves, and warn when they share copper with the load.
- **Cheapest test:** count the designs in stored builds that measure current through a resistor. Build it when the block for current measurement (number 23 in `next_features.md`) is made, because none of the present blocks has a shunt.

### Looked at, no entry

- **Net classes and project files at Quilter:** users say that net classes are ignored, on one board so badly that it "would result in a fire" ([2026-08-29](https://community.quilter.ai/t/396)), and that the returned project file had lost all global buses ([2026-08-05](https://community.quilter.ai/t/388)). According to `docs/features/finish.md`, `finish` reads the net classes. Keep that promise tested; there is nothing new to build.
- **kicad-tools 0.40.0** (2026-12-28, [changelog](https://github.com/2AMLogic/kicad-tools/blob/main/CHANGELOG.md)): needs Python 3.11.5, checks solder mask openings on boards with custom rules, no longer reports overlaps between pads with the same number, and can add test headers to a schematic. No entry here depends on it.
- **Milling programs:** a user of CopperCAM cannot get hatched areas right with KiCad's files ([2026-07-16](https://forum.kicad.info/t/70449)). pcb2gcode cut a line between tracks where the tool should have been lifted ([#961](https://github.com/pcb2gcode/pcb2gcode/issues/961), 2026-12-26, closed). freppy reads each trace file back and compares the nets, which is the right kind of check for the second. Another tool left out slots on 6 of 12 boards, mostly for USB-C and barrel jacks ([makera-pcb #12](https://github.com/sthamann/makera-pcb/issues/12), 2026-12-24); `make` mills slots.
- **More programs from KiCad to G-code:** [K2G](https://forum.kicad.info/t/71613) (2026-09-12), FlatCAM Evo, a revived FlatCAM ([2026-11-11](https://forum.kicad.info/t/72366)), and import of Gerber files in LightBurn 2.2 ([2026-10-19](https://forum.lightburnsoftware.com/t/193274)). These are their makers' descriptions. Making tool paths alone is no longer rare; the check of what the tool leaves is the part to keep strong.
- **From the comparison behind entries 12 to 14:** foreign tracks between the pads of 24% of crystals, against 2% on the designers' boards ([#2316](https://github.com/drandyhaas/KiCadRoutingTools/issues/2316)), and tracks closer than 0.2 mm to 34% of soldered pins, against 4% ([#2319](https://github.com/drandyhaas/KiCadRoutingTools/issues/2319)). The figures are the owner's. freppy's router was not measured on either; do that before the next work on it.
- **First boards that did not work:** searches gave general lists and threads about bring-up, but no recent report with a proven cause that `known_mistakes.md` lacks. The ESP32 forum refused automated reading, and Reddit was not tried.
- **Releases:** no KiCad tag after 11.0.0-rc1, and kicad-happy has no issue after 2026-12-25. New issues at tscircuit and KiCadRoutingTools since the last pass concern their own code.
- **Not read:** Bantam's and mods' user forums. A search for complaints about DeepPCB gave only vendor and trade pages.


## 2026-12-30, fourth pass

Two entries, for the hours since the third pass and for Quilter's forum posts of 2026-12-24 that entry 17 did not use. "Tested" means freppy's own code on made-up circuits, with KiCad 9.0.7.

### 18. A schematic with a missing sheet passes as complete: built

- **Complaint:** when the file of a child sheet is gone, KiCad's rule check on the main sheet still succeeds, and "the violations of the child are simply gone. No field says that a sheet of the project was not read." Measured there with `kicad-cli` 10.0.9.
- **Who:** the maintainer of a small board tool, about their own tool, [boardproof #821](https://github.com/TotallyNotAHackerTrustMeIAmADolphin/boardproof/issues/821), 2026-12-30, open. This is one report from testing, not from a lost board.
- **freppy today:** has the same gap. `sheet_children` in `src/freppy/ingest/kicad_files.py` skips a sheet whose file is not there and says nothing. Tested with `freppy ci` on a main sheet that holds one child sheet, without a board file:

| Project | Result | Exit code |
|---|---|---|
| All files present | 2 errors, both in the child sheet | 1 |
| Child file removed | "0 new", "Passed: 1 design" | 0 |

  When the sheet has pins, KiCad reports "Sheet pin IN has no matching hierarchical label inside the sheet", which does not name the cause. With a board file, some parts can also show up as extra footprints. A review by the model was not run. With `--base`, `docs/features/ci.md` says that a file of a design that went out of sight is noticed; that was not tried here.
- **Could freppy resolve it:** yes. Name each sheet file that a schematic refers to and that cannot be read, with the sheet that refers to it. `freppy ci` should then answer "not checked", exit code 2, as it does for a broken file. The same list should reach the report of a review.
- **Cheapest test:** the table above as a failing test, expecting exit code 2 and the file name in the second row. Add one sheet with pins, and one file that is there but is not a schematic. Then run it on the open designs in `bench/corpus`: drop or soften the rule if complete projects trip it.
- **Built, 2026-12-30:** each sheet file that is missing, is not a schematic, or is a link out of the project is named, and the design counts as not checked (exit code 2, or 1 if there are other new errors). Run on 1,310 schematics, copies included, of which 341 have sheets: 5 were named, and in all 5 the file was really missing.

### 19. The coil of a switching regulator can sit far from its chip: watch

- **Complaint:** on a board with several SEPIC regulators, automatic placement put "an inductor [...] far away from the other parts of the circuit". The user wants the tool to take such rules from the datasheets.
- **Who:** a Quilter user, [Quilter forum](https://community.quilter.ai/t/406), 2026-12-24, no reply yet. One person, no picture or distance given.
- **freppy today:** partly. The blocks `buck-5v` and `buck-3v3` place the coil and the capacitors with `near` rules. Without a block, the layout made from the netlist has such rules for capacitors only, and the rest depends on what the model proposes. No check looks at the distance. Tested: a buck converter with its coil and output capacitor about 40 mm from the chip gave no finding from `run_checks`, with and without datasheet facts, the same as with the coil close by.
- **Could freppy resolve it:** yes. The pin names `SW`, `LX` and `PH` are already known to the checks. Warn when the coil on such a pin is far away, and add the same rule to the layout made from the netlist. The limit has to come from datasheets or finished boards, not from this entry.
- **Cheapest test:** measure the distance from switch pin to coil on finished open boards and on stored builds that have a converter without a block. Build it if at least one stored build lies clearly outside the range of the finished boards. If blocks already cover nearly all converters, drop it.

### Looked at, no entry

- **Net names:** a tool maker found that 17 of 30 spellings of the same nets hid a fault ([SilkRein #853](https://github.com/gchen19/SilkRein/issues/853), 2026-12-25). Of 12 names from that report, freppy's `names.py` reads 11 as wanted. `VDD33` is not recognised as a supply. Add it when that file is next changed; the idea is already in entry 1.
- **Order of routing and layers per net:** a Quilter user asks to say which nets go first and on which layers they may run ([forum](https://community.quilter.ai/t/407), 2026-12-24). One request, for an HDMI board, which is outside the plan.
- **Net ties:** a router crossed the copper drawing of a net tie ([kinection #30](https://github.com/toyoshim-i/kinection/issues/30), 2026-12-30). freppy has a test for this case, `tests/route/test_route_drawings.py`.
- **KiCad:** the rule check in the window and on the command line gave different results for one project ([#26406](https://gitlab.com/kicad/code/kicad/-/issues/26406), 2026-12-30, closed). There the command line matched the netlist, and freppy uses the command line.
- **New tools:** several agent skills for EasyEDA Pro appeared between 2026-12-22 and 2026-12-28, for example [huashu-hardware](https://github.com/alchaincyf/huashu-hardware). freppy does not read EasyEDA projects. No user asking for it was looked for. Only the listing was read.
- **Releases and papers:** KiCadRoutingTools 0.25.4 (2026-12-30), notes not read. No KiCad tag after 11.0.0-rc1, and no new kicad-happy release or issue. An arXiv search for circuit boards gave no new paper on board design agents.
- **Not read:** Reddit refused access (HTTP 403). The Hacker News search worked, but its results for circuit boards were almost all unrelated. Flux's blog was checked for dates only and showed none after 2026-12-21.
