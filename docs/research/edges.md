# Where freppy could win

Checked 2026-12-29. No tool below was run for this report; repositories, papers and pages were read. The Flux, NextPCB, Trustpilot and Cadence AuraStack entries rest on search summaries, not a full read of the page. Labels: **vendor** (company claim), **preprint**, **self-reported**, **independent**, **opinion**.

"Not found" means a handful of searches found nothing. It does not prove that nothing exists, least of all for unreleased or internal tools.

## Verdict

| Claim | Status |
|---|---|
| Datasheet-based review of KiCad designs | **Taken** by [kicad-happy](https://github.com/aklofas/kicad-happy), free and local |
| Code decides, not the model | **Shared** with PCBUnit, copperhead, kicad-tools and yapnr |
| Repair with an outside recheck, for DRC faults | **Taken** by kicad-tools and yapnr |
| Placement and routing for a chosen fab | **Taken** by yapnr and Quilter |
| Gradient-based PCB placement | **Taken**, in research and in open source |
| Board held as signed distance fields | No PCB tool built this way was found, apart from MIT's older `pcb.py`. It is a method and not a user benefit |
| Repair a circuit fault, carry it through the copper, then recheck outside | **Looks open.** PCBEditor is nearest |
| Move a finished board to another fab with the fewest changes | **Looks open** in open source. Cadence advertises something similar |

**FRep alone is not an edge.** It becomes one only if it makes the last two rows work better than ordinary geometry does. That has not been measured.

## Competitors

### Open source

| Tool | Checks | Repairs and rechecks | Accuracy published |
|---|---|---|---|
| [kicad-happy](https://github.com/aklofas/kicad-happy) (MIT, 2,190 stars, v3.0.3 on 2026-12-20) | Schematic, layout, Gerber, datasheets with quotes checked against the PDF, SPICE, EMC, GitHub Action | Analysis scripts are read-only. Suggests values and compares runs | No recall or precision found. Its README says the 6,130-project corpus "does not prove the output is correct" |
| [PCBUnit](https://arxiv.org/abs/2612.27211) (preprint, 2026-12-16; code "coming soon") | KiCad board against quoted datasheet limits, by simulation with error bands | Repair loop is future work | 42 of 45 violations on HackRF One were real, per the authors. Compared with a bare agent on 15 boards |
| [DiodeBug-core](https://github.com/giulioea/DiodeBug-core) (AGPL-3.0, on HN 2026-12-28) | Netlist and datasheets; schematic only | None in its README | The author mentions a benchmark and "some false positives" |
| [kicad-review-bench](https://github.com/haiha-ux/kicad-review-bench) (MIT, 1 star) | KiCad ERC/DRC plus about ten rules, no datasheets | No | Yes: 114 of 118 injected faults, with limits stated |
| [kicad-tools](https://github.com/2AMLogic/kicad-tools) (MIT, 86 stars) | ERC, DRC, manufacturing, electrical lint | Yes, for ERC, DRC and via faults, with rollback | Not found |
| [yapnr](https://github.com/Studio-Fug/yapnr) (AGPL-3.0, alpha, 6 stars) | KiCad DRC, fab rules, power paths | Yes, for layout; a failed move is undone | Its own board tests, judged by KiCad DRC |
| [copperhead](https://github.com/copperheadhq/copperhead) (Apache-2.0) | ERC, DRC and drift from documents, with no model in the check | Agent edits until ERC and DRC pass; loop "not yet proven" | Not found |
| [@tscircuit/checks](https://github.com/tscircuit/checks) | Geometry, connectivity, pin declarations | No | Not found; no datasheet checks in its list |

### Commercial (vendor claims)

| Tool | Checks | Edits the design | Price seen |
|---|---|---|---|
| [AllSpice DRCY](https://allspice.io/pricing) | Schematic against datasheets | No | Platform from $34,800 a year |
| [Cadstrom](https://www.cadstrom.io/ai-schematic-review), maker of Underline | Schematic, live in KiCad, Altium and OrCAD; rules confirm findings | No | [$20, $200 and $500 per user a month](https://www.cadstrom.io/pricing) |
| [Traceformer](https://traceformer.io/) | KiCad and Altium schematics, page citations | Not stated | One free review a month; $20; $50 a seat |
| [Circuit Mind AVE](https://siliconangle.com/2026/10/28/circuit-mind-lands-25m-and-puts-ai-agents-to-work-checking-circuit-board-schematics/) (October 2026) | Schematic, with a self-critique step | Not stated | Not found |
| [E-Sharp AB](https://www.electronicdesign.com/technologies/eda/article/55417978/e-sharp-ab-ai-design-review-why-generative-models-alone-cant-check-a-schematic) (article, 2026-11-10) | Schematic, BOM and datasheets; cite or abstain | Not established | Not found |
| [Diode](https://blog.diode.computer/hardware-review) (2026-06-08) | Internal reviewer; found 22 bugs in the comma.ai challenge and won its prize | Not stated | Internal tool |
| [Flux](https://www.flux.ai/p/blog/introducing-the-ai-design-review-tab) | Review tab inside Flux; AI reviews use paid credits | Agent can edit in Flux | Usage-based |
| [PCBEditor](https://pcbeditor.com/ai-pcb-review) | DRC, electrical checks and a datasheet pass | Yes, on request; reroutes only the changed nets | [Free, $39, $79 a seat](https://pcbeditor.com/pricing) |
| [CopperPilot](https://www.electronicsforu.com/news/ai-tool-checks-circuit-errors-beyond-pcb-design-rules) | Schematic, placement and routing | Can correct errors; no recheck described | Not found |
| [NextPCB Design Validator](https://www.nextpcb.com/blog/nextpcb-ai-schematic-validator-intro) | Schematic | Recommends fixes | Free quota plus subscription |

- **DRCY is not silent on results.** AllSpice publishes no general accuracy rate, but one customer trial reports 26 issues flagged, 4 legitimate ones that people had missed, and every injected error found ([vendor](https://allspice.io/post/how-hardware-engineering-teams-evaluate-drcy)). The status of the other 22 is not given.
- **Quilter** does layout and assumes the schematic is right ([third-party review](https://maxlab.io/blogs/2026/can-ai-design-a-pcb/)).
- **Cadence** announced AuraStack in July 2026 for availability during 2026. Search summaries say it routes, checks DRC and retargets to new manufacturing processes. The pages refused automated reading, so this is unconfirmed.
- **Siemens** says its Fuse agent [automates DRC analysis and resolution through Calibre](https://iconnect007.com/article/149238/siemens-launches-fuse-eda-ai-agent-for-chip-and-pcb-workflows/149235/ein), its chip sign-off tool. For PCBs the text says only that it "aids" layout and analysis.

## Prior art for the FRep core

### Placement

- **Gradient placement is established.** NVIDIA's [Cypress](https://github.com/NVlabs/Cypress) (ISPD 2025, Apache-2.0) does it for PCBs on a GPU, and NVIDIA has a [pending patent application](https://patents.google.com/patent/US20260044660A1/en) on PCB placement. Nobody has checked whether freppy falls within its claims. [arXiv 2502.14012](https://arxiv.org/abs/2502.14012) also places PCB modules with rotation.
- **It is already in an open KiCad tool.** yapnr [describes](https://github.com/Studio-Fug/yapnr/blob/main/docs/references.md) gradient descent on wire length plus overlap, outline and keep-out penalties, followed by a legal placement step.
- **Signed distance is used in parts.** Both yapnr and kicad-tools compute signed distances in some pad and clearance checks. No PCB placer built on a distance-field tree was found.
- **MIT got there first on the representation.** Its [`pcb.py`](https://gitlab.cba.mit.edu/pub/libraries/-/tree/66caea7bf8e01b7f4cc47c525e24218a7aa4a11d/python) is titled "FRep PCB design". No placement solver was found in it, but its source was not read in full.
- **Small boards may not need gradients.** In [diffplace-lab](https://github.com/eljandoubi/diffplace-lab), simulated annealing matched or beat the default gradient placer at 50 and 100 parts. A better starting point closed much of the gap. This is one new, self-reported project on synthetic boards.

freppy's solver today also measures gaps between rotated boxes (`frep/solve.py`). At that level it resembles its rivals, and any gain from true shapes is still to be shown.

### Repair with a recheck

- **kicad-tools** states that "success is never self-reported". [`fix-drc`](https://github.com/2AMLogic/kicad-tools/blob/main/src/kicad_tools/cli/fix_drc_cmd.py) rechecks with its own rules, and also with KiCad's DRC when the violations came from KiCad or a report file and KiCad is installed. Its ERC repair covers power flags and no-connect marks, not wrong circuits.
- **yapnr** [compares each candidate with the original board](https://github.com/Studio-Fug/yapnr/blob/main/hardware/pnr/pnr/shove/gates.py) and discards the whole move if KiCad's DRC reports a new violation.
- **PCBEditor** fixes circuit mistakes when a person describes the change. In its [own six-board test](https://pcbeditor.com/ai-pcb-design), one edit fixed three faults and disconnected MISO, and a person had to notice. It tells users to review again after each edit.
- **Why the outside check matters.** In [PCBA-Bench](https://arxiv.org/abs/2612.43456) (preprint, 2026-12-27), 118 of 148 labelled failures that passed the agent's own test did so because the test shared the design's mistake.

### Building for a chosen fab

- **yapnr** [routes and checks under a fab profile](https://github.com/Studio-Fug/yapnr/blob/main/docs/fab-and-ordering.md): OSH Park and JLCPCB active, PCBWay in draft. Every value carries a source and the date it was read.
- **Quilter** has [built-in profiles](https://docs.quilter.ai/design-parameters/fabricators) for JLCPCB, MacroFab and CircuitHub.
- **JITX** turns a fab's stackup report [into tested code](https://docs.jitx.com/en/latest/jumpstart-kits/js1-stackup-components/part1-stackup/index.html), so a new report shows what changed.
- **Mills and lasers** were not listed by any of these three. That is less contested, and probably a much smaller market.

## The building side, judged the same way

**No single step of freppy's build pipeline is new.** The combination is close to yapnr's, which is further along: it reports [eight small boards](https://github.com/Studio-Fug/yapnr/blob/main/docs/regression-ladder.md) fully routed with no KiCad DRC findings (self-reported).

| Step | Who already does it | What is left for freppy |
|---|---|---|
| Describe a board | [PCBEditor](https://pcbeditor.com/ai-pcb-design) and Flux from a prompt; [tscircuit](https://github.com/tscircuit/tscircuit) and [atopile](https://github.com/atopile/atopile) from code (both MIT); yapnr through an agent guide | Nothing distinct found |
| Relative constraints | tscircuit has [flex, grid and pack layout](https://docs.tscircuit.com/guides/tscircuit-essentials/automatic-pcb-layout), marked beta; yapnr has [line groups, edge parts and reusable blocks](https://github.com/Studio-Fug/yapnr/blob/main/docs/constraints-and-hierarchy.md) | A smaller format may be easier for a model to write. Untested |
| Distance-field solver | Gradient placement: Cypress and yapnr. No field-based PCB placer found | Real shapes instead of boxes, if that helps |
| Router | Freerouting, tscircuit, kicad-tools, yapnr, Quilter and DeepPCB | Nothing. Writing another is cost, not advantage |
| Chosen fab limits | yapnr, Quilter and JITX; kicad-tools has rule sets for four fabs | Mill and laser profiles |
| Large local search | yapnr runs many starts and [spreads campaigns over local, cloud or cluster machines](https://github.com/Studio-Fug/yapnr/blob/main/docs/cloud-experiments.md); Quilter says it explores thousands of candidates | Nothing distinct found |

**The cheapest test that could kill it** needs no model and no router:

1. Take 20 finished open boards of 10 to 100 parts. Keep the outline, connectors and part list, and discard the other positions.
2. Place each one with the current box solver, with true shapes, and with simulated annealing on boxes. Use the same time limit and five seeds.
3. Export and count courtyard, clearance and edge errors with KiCad DRC. Ignore unrouted nets.

**Stop leading with FRep if true shapes do not produce legal placements on at least 3 more boards than the better box method, or the same number in at least 10% less area.** These limits are judgement calls, so fix them before running. If the box methods already pass nearly every board, true shapes have nothing left to win.

Passing this test shows only that the solver helps. The longer comparison under "Does FRep earn its place?" must still show that whole boards come out better.

## Reuse or rebuild

| Part of the plan | [kicad-tools](https://github.com/2AMLogic/kicad-tools) (MIT) | [yapnr](https://github.com/Studio-Fug/yapnr) (AGPL-3.0) | Recommendation |
|---|---|---|---|
| Placement | Force-directed, genetic and CMA-ES | Gradient, then legal placement | **Keep ours**, as the thing being tested. Use both as baselines |
| Routing | A* with an optional C++ backend; can route [selected nets](https://github.com/2AMLogic/kicad-tools#readme) | Its own router, on KiCad 10 | **Try `kct route --nets` with `--preserve-existing` first** for local rerouting. Keep our router only if it does better |
| DRC and via repair | `fix-drc`, `fix-vias`, with rollback | Undoes a failed move | **Reuse kicad-tools.** Do not write our own |
| Fab limits | JLCPCB, OSH Park, PCBWay, Seeed | OSH Park and JLCPCB; PCBWay in draft; each value sourced | **Keep our profiles**, because mills need them. Compare values with kicad-tools and take each number from the fab's own page |
| Outside judge | Its own DRC, plus KiCad's | KiCad DRC | **Use KiCad directly.** A tool that made the repair must not be its only judge |
| Fab files | Gerbers, parts list and placement file | Bundles and order cards | **Reuse kicad-tools** if this is ever needed |
| Circuit fault to netlist edit | Power flags and no-connects only | Not found | **Build.** This is freppy's own part |

- **kicad-tools:** MIT allows use as a dependency or copying with its notice kept. It is a beta that was still changing on 2026-12-29, so pin a version and call it through one small adapter.
- **yapnr:** copy no code, tests or data files. Exchange `.kicad_pcb` files and run it as a separate program, for comparison only. Get advice before shipping or hosting anything that includes it.
- **Before adopting either:** none of these commands was run. Try `kct route --nets` and `fix-drc` on copies of three boards first, including one with copper pours. yapnr supports KiCad 10 only, and the version installed here is 9.0.7.

## What kills boards

No survey ranks the causes. A small sample of real errata, its bias and the resulting rules are in [known_mistakes.md](known_mistakes.md). Pin order, pin function, unconnected required pins and support circuits each appeared in 3 of 10 projects. Most need the datasheet, and connector faults also need the pinout of whatever plugs in.

## What users say

These are individual comments, so they show themes and not frequency.

- **Noise costs trust.** "When you're expecting a human to work as a signal to noise filter, there has to be a lot of trust that there's value in the signal" ([KiCad forum, 2025](https://forum.kicad.info/t/an-automatic-schematic-reviewer/64016)).
- **Too many tools.** "It now takes more effort to evaluate the usefulness of software than it does to create it" ([KiCad forum, December 2026](https://forum.kicad.info/t/boulder-hardware-open-source-claude-skills-that-generate-and-review-kicad-10-boards-feedback-wanted/72601)).
- **Local and read-only matter to some.** One user wanted comments only: "I do not want the LLM to drive KiCad or anything on my computer" ([KiCad forum, September 2026](https://forum.kicad.info/t/how-to-review-a-schematic-with-a-local-ai-llm/71692)). A Traceformer prospect asked to [run everything locally](https://news.ycombinator.com/item?id=46492601).
- **Handing over fixes is distrusted.** The same forum thread warns that the odds of major flaws slipping through are "still huge" if a model is told to remove the errors by itself.
- **Volunteers are tired of unread agent boards** ([HN, September 2026](https://news.ycombinator.com/item?id=49584072)). PrimePCB measured the cause: agents declared success in 74.7% of failed trials ([preprint](https://arxiv.org/abs/2612.31262)).
- **Flux:** complaints centre on credits spent for little result ([HN](https://news.ycombinator.com/item?id=48368721), [Trustpilot](https://au.trustpilot.com/review/flux.ai)). Reviewers choose themselves, so this is weak evidence.
- **tscircuit:** issues describe silent or confusing part errors, such as an LED whose chosen part has the opposite pin 1 ([core #5565](https://github.com/tscircuit/core/issues/5565)).

## Ideas

### The five to keep

**1. Fix the circuit and finish the board.** Take a confirmed fault such as a swapped pin, edit the netlist, move and reroute only what is affected, then have KiCad check a copy. Show both results and prove that everything else is unchanged.
- *Who wants it:* people with a routed board and a list of findings. Demand is unproven.
- *Why rivals lack it:* reviewers stop at the finding, and kicad-tools and yapnr repair layout rather than wrong circuits. PCBEditor needs a person to state the fix and to look again.
- *What FRep adds:* the gap and the direction to move come from one model, which suits small local moves. Ordinary geometry can do this too.
- *Kill test:* 20 known circuit faults on routed boards, against a plain agent told to fix and rerun `kicad-cli`. Stop if correct repairs with no new fault are within rerun noise. KiCad DRC cannot tell that the circuit is right, so score that against the designer's own fix.
- *Effort:* large. *Copied in:* months; PCBEditor and yapnr are closest.

**2. Move a board to another fab.** Change the profile and get the smallest set of moves that makes the board legal, or a clear list of what cannot be made there.
- *Who wants it:* people changing supplier, or taking an open design to their local fab. No user request was found.
- *Why rivals lack it:* yapnr says a board routed for one vendor rarely passes another's rules and advises routing for that vendor first. `kct fix-vias` handles vias only.
- *Kill test:* 10 open boards from JLCPCB to OSH Park. Compare with `kct fix-vias` plus `fix-drc`, and with a full yapnr reroute. Stop if either gets as many boards through KiCad DRC with no more copper moved.
- *Effort:* medium once the router works. *Copied in:* weeks by yapnr.

**3. A public set of real mistakes with their fixes.** Faulty and fixed revisions from open hardware, each with cause and evidence, plus a scorer any tool can run.
- *Who wants it:* tool makers and sceptical users. One reviewer's author [wanted such a benchmark](https://forum.kicad.info/t/an-automatic-schematic-reviewer/64016) in 2025. It is also the test for idea 1.
- *Why rivals lack it:* it is slow manual work, and vendors gain little from a neutral score.
- *Kill test:* one week of collecting. Stop if fewer than 20 faults have both revisions, a clear cause and a usable licence.
- *Effort:* medium. *Copied in:* a day once public; the value is in being the reference.

**4. Refuse with a reason.** When no legal placement exists, name the parts, the rule and the missing distance, such as "0.12 mm short between J1 and U3 at this fab".
- *Who wants it:* agents and beginners stuck on a failed layout.
- *Why rivals lack it:* not established. PCBEditor refused one change and suggested a larger board, so part of this exists.
- *What FRep adds:* the shortfall and direction are already computed. A failed search is not proof that no solution exists, so the message must say which one it is.
- *Kill test:* 20 boards made impossible on purpose. Stop if the named conflict is wrong in more than 2, or if an agent recovers no faster than with raw DRC output.
- *Effort:* small. *Copied in:* weeks.

**5. Boards for mills and lasers.** Use the real cutter width as a design rule during placement and routing, so the board can be made on the machine in the room.
- *Who wants it:* fab labs, schools and people prototyping in a day.
- *Why rivals lack it:* the layout tools above target board houses. Existing milling software was not surveyed, so check it before building.
- *What FRep adds:* the strongest natural fit, because a tool path is an offset of the copper field.
- *Kill test:* ask 10 fab lab users, then mill 3 boards. Stop if fewer than 3 would switch, or if KiCad with a wide clearance rule does as well.
- *Effort:* small to medium. *Copied in:* weeks, though few are likely to try.

### Useful, but not because of FRep

- **Verified part facts:** an open store of pin tables and limits with page and PDF hash. One library had about 35 wrong pin maps in about 120 parts ([self-reported](https://github.com/mattpainter701/circuit-weaver/issues/41)). It feeds idea 1.
- **A datasheet gate for tscircuit:** its own checks do not read datasheets, and kicad-happy does not list tscircuit input.
- **Check what plugs in:** the user names the mating part on each connector, and code compares pinouts and voltage.

### Does FRep earn its place?

Run this only if the cheaper placement test above passes. Use the same board programs, router and time limit, and let KiCad DRC judge.

1. freppy with true shapes
2. freppy with plain rotated boxes
3. simulated annealing on the same boxes
4. yapnr
5. the same model writing tscircuit

Include boards of 10 to 100 parts with round, L-shaped and overhanging parts, where true shapes should help most. Report boards passed, area, wire length and time. **If 1 does not beat 2 and 3, keep FRep as an internal format and stop presenting it as the reason to choose freppy.**

### Considered and dropped

| Idea | Why not |
|---|---|
| 6. Hardware regression tests in CI | PCBUnit has the concept and kicad-happy has CI and run comparison. Keep only as a feature: a confirmed finding becomes a saved test |
| 7. Simulation-backed findings | kicad-happy and PCBUnit already do it |
| 8. Another KiCad review skill or MCP server | Crowded |
| 9. Live checks inside the editor | Cadstrom ships it |
| 10. Fully local model mode | Wanted by some, but it is an option and not a product. Quality is untested |
| 11. Combine findings from several reviewers | Useful input for idea 1; weak alone |
| 12. Bench test plan for bring-up | PCBUnit does it with a safety planner |
| 13. Watch datasheet and errata changes | Real need, but hard to get users to return for it |
| 14. Safe part substitution check | A forum user asked how to [avoid "dumb pin differences"](https://forum.kicad.info/t/testing-kicad-ai-tools/71769). Good follow-on to verified part facts |
| 15. Firmware pin map against schematic | Promising, but adds a second language problem |
| 16. Signed review report for clients | No demand evidence found |
| 17. Learn from dismissed findings | Any reviewer can add it |
| 18. Ask the designer about intent before reviewing | Cheap, and Diode argues that review is mostly intent recovery. Add it to the product |

## What to change in the plan

1. **Make the recheck truly outside.** When read on 2026-12-29, `engine/repair.py` declined to repair any ERC or DRC finding because KiCad could not be rerun on the edited copy. Other repairs were judged by freppy's own checks and, for model findings, a second model pass. Do not claim an independent recheck until KiCad judges the exported copy.
2. **Let repairs reach the copper.** The edit list had netlist operations only, with no move or reroute.
3. **Add kicad-tools to the repair comparison and yapnr to the build comparison.**
4. **Change the position line.** "FRep engine plus independent recheck" describes a method that others partly share. Lead with the result: a faulty board goes in, a corrected and checked board comes out.
5. **Keep limits visible.** Copper pours are not modelled, yet [PrimePCB](https://arxiv.org/abs/2612.31262) (preprint) names cut ground return paths (30.7%) as a primary reason DRC-passing layouts fail its physical rules. Quilter [lists a check for them](https://docs.quilter.ai/physics-rule-checks-prcs/interrupted-return-path).
6. **Reuse before rebuilding.** Try kicad-tools for local rerouting and DRC repair, and copy nothing from yapnr. See "Reuse or rebuild".

The plan's "First proof" now covers items 1 and 2.

## The strongest argument against building freppy

**Most of freppy's pipeline already exists in two open projects, and the part that does not is the hardest and has no proven demand.** yapnr places with gradients, routes for a chosen fab and lets KiCad judge. kicad-tools repairs and rechecks under an MIT licence. kicad-happy covers review and has 2,190 stars. A new engine must first catch up with all three before its own idea can show.

FRep does not change that. Most faults in the [small errata sample](known_mistakes.md) were wrong pins, missing connections or missing support parts, which geometry cannot detect or correct. It helps only with the layout work after a circuit fix.

A cheaper route would be to build idea 1 as a thin layer: findings from kicad-happy, netlist edits from freppy, and layout repair from existing tools. **If FRep loses the comparison above, that is the better project.** If a plain agent told to fix and recheck does as well on idea 1, publish the mistake set and stop.
