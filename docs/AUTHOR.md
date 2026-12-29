# Author

`src/freppy/author` turns a plain description into boards.

`build(spec, machine, worker, *, candidates=1, on_event=None, on_candidate=None, seed=0, jobs=None, max_calls=40, max_cost_usd=None, tries=3, layout_rounds=2, stop=..., toolkit=None, cache=None, outline=None, layers=None, on_plan=None) -> list[Candidate]`

`relayout(plan, machine, *, outline=None, layers=None, candidates=1, ...) -> list[Candidate]` places and routes a finished circuit again without a model. `plan` is the JSON that `on_plan` got from `build`.

Both return every candidate tried, best first. The list is never empty, so check `legal` on the first. Events, `on_candidate` and the score are described in `src/freppy/author/EVENTS.md`.

The model only ever returns data that fits a schema. Code resolves every name in it, checks it and sends exact errors back, three tries per step.

## Steps

1. **Spec.** Requirements, assumptions, parts, board size, placement the description demands, and placement the function needs.
2. **Parts.** KiCad symbols and footprints from a search. Pins must match pads, the machine must be able to make the footprint, and stated sizes must agree with it.
3. **Facts.** `review.gather_facts` reads the datasheet of each chip before the netlist is written.
4. **Netlist.** Every pin is in one net or marked unused. The writer gets the cited limits and requirements.
5. **Judging the circuit.** `run_checks` with those facts, the heat calculation, and a separate reviewer call that tries to refute the circuit and sees neither the reasoning nor the notes of the writer. Up to three rounds.
6. **Layout.** The placement demands become solver rules that hold in every layout.
7. **Search.** Place, route, compare the copper with the netlist, check, score, mutate.
8. **Finish.** Copper areas and reference labels on every legal board. KiCad then fills the areas of the best one and all checks run again; if one fails, the next best board takes its place.

## Rules that come from code

**Pin ranges.** The reviewer lists the lowest and highest voltage the circuit can put on each pin with a range in the datasheet facts, with trimmers and sensors at their extremes. Code compares the numbers. Outside an operating range is a warning and gets the netlist one more round. Outside an absolute maximum is an error. Ranges for chips without facts are dropped, because they would come from memory.

**Board edge.** `outline` and `layers` win over the description, and a conflict is said in an `author.assumption` finding. Without either the edge is `fit`: the solver packs the parts, sideways connectors move out by the margin, the board is routed, and the edge is then drawn `margin` around the outermost courtyard, pad or track. Edges with such a connector stay. A size in the description becomes a `rect` with corners of 1 mm, or a `circle` if it asks for a round board.

**Board size.** Wording such as "no larger than", "at most" or "must fit in" makes the size a limit. The search then starts smaller and shrinks the board, and area counts in the score. Any other stated size is exact. A free edge starts no smaller than the placement rules need and grows while no try finds a place. If the size is given and 16 tries or more come no nearer, the search ends with `author.no-room`, which names the rule in the way and the size that a quick layout with a free edge needed.

**Functional placement.** The spec step names what the board needs although the description does not say it: apart, close, at an edge, away from heat. Each becomes a solver rule and an `author.assumption` finding. Distances for "apart" are kept; how near two parts sit is a guess that the search may loosen. What a rule cannot express is an `author.unmet-demand` warning.

**Stated sizes.** A lead spacing, hole or body size in the description must agree with the footprint: 0.1 mm for spacing, so 5.08 mm passes as 5 mm. A size from the model's own assumption is questioned once. If the same footprint is chosen again it stands, with an `author.assumed-size` warning, because the assumption may be the wrong one.

**Connector direction.** The mating side comes from the board edge drawn in the footprint, or else from the side where the body reaches past the signal pads. The part is turned to face its edge and its mouth sits 0 to 0.1 mm inside it, with the rest hanging over. When the footprint shows neither, `author.connector-direction` warns.

**Heat.** For a linear regulator, power is `(input - output) * load current`. The junction temperature uses the thermal resistance from the datasheet facts, or a typical figure for the package, and 40 °C around it. Above 125 °C, or the datasheet limit if lower, `author.heat` warns with the numbers and the netlist gets another round. Load currents come from the model and are only as good as the description, but the netlist is sent back until it gives them. A result that rests on a typical figure is always said, as `author.heat-typical`.

**Library symbol.** Each part keeps the name of its library symbol, which a built board carries as `lib_id`. Plans saved before this have no name there and still load.

**Outlines in the search.** The search places parts by their true courtyard outlines. A comparison with plain boxes used four boards, 8 seeds each and 16 candidates per run. On two boards every outline is a box, and the results were identical. On an ATtiny board the true outlines scored 1.0 higher on average (standard deviation of the difference 1.7), on a motor driver with a round capacitor 1.7 lower (5.1). Boxes were faster on the first of these and slower on the second, on a computer with other work running. Neither way is shown to be better or faster, so the true outlines stay.

**Parts that do not fit.** A part that the library does not have, or whose choice fails its check, is asked for again with the reason and a wider list: the usual parts of its kind are added to what the search words found. After three rounds a switch becomes a pin header for a switch on wires, with the warning `author.stand-in`. Any other part ends the build with its reason.

**A chip that the description names.** If the library lacks it, the build stops before the parts are chosen, with the name of the part and a few of the same kind. Words such as "or similar" leave the choice open, and then it goes on.

**Pins without a name.** Many library symbols leave pins unnamed. Code names them only where the library proves it: relay numbers 11, 12 and 14, a drawing with the same strokes and pin places as a symbol with names, the only output of a gate or an amplifier, equal inputs of a gate, the pin that stands alone on a changeover switch or trimmer. All 22583 symbols of KiCad 9.0.7 were read: 2755 have unnamed pins, and about 1100 keep at least one unknown pin, mostly optocouplers, transformers, solid state relays and analog switches. Such a part is sent back once for one with named pins. If it stays, `author.unnamed-pins` warns and the headline of the build says it too. A net called NO, NC or COM on another contact of a relay or switch is the error `author.contact-swapped`.

**Placement wishes.** "Next to the relay" or "at the edge" is a wish, never a fact. The plan keeps each wish with the rules that stand for it, and `author.placement-wish` measures them on the finished board: distances between the outlines of the parts, or from a part to the board edge. "Next to" is met up to 3 mm, "at the edge" up to 2 mm, unless the wish names a larger distance. A wish that is missed is a warning with the distance. A wish that no rule stands for is called not measured.

**Pin names on the board.** Beside every wired pin of a pin header, socket or screw terminal stands the name of its net, straight out from the pin. A common start is left out, so that K1_COM, K1_NO and K1_NC read COM, NO and NC. Plugs with a fixed pinout, such as USB, and jumpers get none. `author.pin-names` lists the names that found no room.

**Order in a row.** A row or column that a placement demand asks for, made of equal footprints, reads as the layout step listed it, left to right or top to bottom. It is left free if an edge rule or an earlier row could contradict it.

**Assumptions that no longer hold.** After the circuit is finished, each assumption of the first step is compared with it by code: values, part numbers, four-digit footprint sizes and promised track widths. A difference is said as "Changed since" in the finding and in the `assumptions` event. Other sentences are not checked.

**Current.** Each net with a known current gets the track width that IPC-2221 gives for a rise of 20 °C on outer copper of the machine's thickness, never below the machine's minimum. The main ground net returns at least the largest of these currents. The nets are routed first and that wide; branches to capacitors, to signal inputs and to resistors that draw 0.1 A or less may be thin. The finished copper is then judged by the same numbers, without looking at what the router says: only copper of full width counts, plus at most 2 mm of narrower track at a small pad, vias whose plating has the same cross-section, and areas whose narrowest neck and thermal spokes are wide enough. If that copper does not join the parts, `author.thin-copper` is an error, so the board is not legal and no smaller board can win that way. Of several pins of one part on a net, one has to be reached. The current of an output to a load must come from the description. A current that the model gives without such a source is dropped, and the writer gets one more round if the description names a current that no output got. Without a stated current freppy takes the highest continuous output current that the driving chip's datasheet gives, first from the cited facts and then from the text of its pages, never a peak or absolute limit, and says so with the page in the warning `author.assumed-current`. If the datasheet gives none either, the board is still built, and the warning `author.unknown-current` stands first: it gives the width of the track, the current this is good for, and the width that a higher current needs. Neither warning makes a board illegal. Inner copper counts as half as thick as outer copper, because no machine file says otherwise. A plane whose current is too strong for four thermal spokes joins its pads without them, which makes those pads harder to solder by hand.

**Clearance of a footprint.** Some footprints ask for more room around their pads than the fab does, such as 0.2 mm on fine power packages. The build reads this from the KiCad footprint, gives it to the router as `own_gaps`, and `author.own-clearance` is an error if copper is nearer.

**Layers.** One layer: all copper on one side, no vias, through-hole parts on the far side when surface parts share the board, and wire links `W1`, `W2` where tracks cannot cross. Fewer links score better, and a link that ends under a part is an error. Four layers: ground on the first inner layer and the largest supply net, or ground again, on the second. Each surface pad on these nets gets a via to its plane, and signals stay outside. A plane that holes cut into pieces is an error, and the best board is checked once more with the copper KiCad filled. If no layout on one layer is legal and some connections stay open, `author.one-layer` says so, names the open nets and the wide tracks, and tells whether two layers would do.

**Blocks.** `build(blocks=...)` offers ready circuits to the model, see `docs/features/blocks.md`. Without it the prompts stay the same. A reviewer's objection becomes a warning only if every pin and net it names lies inside one block; at a port it still stops the board.

**Approved plan.** `build(approved={"spec": ..., "supplies": [...]})` starts from a first step that the user approved, so the model is not asked for it. Each approved current is the least that its net must carry. If no net fits, `author.supply-not-found` warns that this current was not checked.

**Heat tabs.** A surface pad at least 4 mm² and twice the size of the part's other pads is a heat tab. It gets a solid copper area on its own net, as large as the datasheet facts ask for, or 100 mm² if they give no figure, and up to 10 points of score are lost when it does not fit. The area is a rectangle that grows towards free space and away from ground pads. Copper below 95% of what is wanted is an `author.tab-copper` warning if the part runs warm or its datasheet asks for copper. The 100 mm² is a rule of thumb, not a calculation: the area does not change the junction temperature worked out above.

**Ground areas.** Fab boards get a GND area on both layers, joined by vias, unless the description refuses it. A layer is left out if a ground pad there would hang on one thermal spoke or on an area joined to nothing else. Every ground pin also has a track, so nothing depends on the pour. Milled boards get one only if the description asks; if it cannot be made, `author.unmet-demand` says so. Only the best board comes back filled, and only where KiCad is installed; otherwise `author.unfilled` says that the areas were not checked.

**Labels.** Each reference goes to a free spot that is nearer to its own part than to any other, 1.0 to 0.8 mm high or the maker's published minimum. It also keeps off pads, vias and the silkscreen of other parts. If there is no spot it is hidden, with an `author.hidden-label` note.

## Measured

**Six boards from plain descriptions.** Each build ran live on `jlcpcb-2layer` with 32 candidates. "Legal" counts the candidates without an error. "By hand" means that the netlist and the copper were compared with the description and the datasheet pages. Nothing was manufactured.

| Board | Legal | KiCad | Current | By hand | Cost | Code |
|---|---|---|---|---|---|---|
| Two buttons | 14 of 32 | no error | none stated | pass | $0.07 | current |
| 12 V splitter | 21 of 32 | no error | 3 A, tracks at least 1.0 mm | pass | $0.10 | current |
| Motor driver | 12 of 32, 6 of 32 in another run | no error | 2 A supply, 1 A for each motor | pass, but the heat tab has only 17 mm² of copper | $0.36, $0.42 | current |
| LiPo charger | 32 of 32 | no error | 0.5 A charge, 0.3 A output | pass; the charger reaches 120 °C of 125 °C with a typical figure for its package | $0.22 | current |
| Clock | 27 of 32 | no error | none stated | pass only with a changed criterion, see below; DS3231M not proven | $0.10 | older |
| Logger | 32 of 32 | no error | none stated | pass; card slot not proven | $0.59 | older |

- **Clock:** the first criterion asked for pull-up resistors on SDA and SCL, and the board has none. The criterion was changed after the result was known, because the description names a Raspberry Pi, which has 1.8 kΩ on these lines. By the first criterion the board fails.
- **Not proven:** the datasheet of the DS3231M and of the card slot were not available, so their pins were not compared with it.
- **Earlier failures:** with the older code the splitter failed by hand (0.5 mm tracks for 3 A, wire side of a terminal facing inwards), and so did the motor driver (0.2 mm for 2 A). The older charger build ended without a board, and the first run with the current code ended without one too: it reached its $0.25 budget and had spent $0.28, because the budget is checked after each call. The run in the table had $0.60 and used $0.22.
- These are one or two runs for each board. The model answers differently each time, so the counts are examples, not rates.

**Six descriptions written before any run, 2026-12-30.** One build each with claude-sonnet-5-5 on `generic-fab`, read by hand against criteria fixed beforehand. Datasheet downloads were off, so no chip was checked against its datasheet. Nothing was manufactured.

| Board | Result | By hand | Cost |
|---|---|---|---|
| Two relays | legal, no KiCad error | pass; two untrue assumptions shown (relay type, 2 mm tracks) | $0.28 |
| Microphone preamp | legal, no KiCad error | pass; untrue trimmer type shown | $0.15 |
| BME280 and BH1750 | no board, the library has no BH1750 | fail | $0.31 |
| Soil meter, ATtiny85 | legal, no KiCad error | pass; LEDs stand green, red, yellow | $0.25 |
| RS-485 adapter | legal, no KiCad error | pass except for the terminal, which has no A and B marks; 680 ohm shown, 330 ohm built | $0.13 |
| 8 LEDs on a 74HC595 | legal, no KiCad error | fail, the LEDs stood in the order 2 8 5 7 1 4 6 3 | $0.20 |

After three repairs five of them were built once more, so they are no longer unseen. The LED row came out in order, and the missing BH1750 was said after $0.04. Two other boards came out worse, though KiCad and the reviewer accepted both: the preamp had a 1 uF capacitor from its signal input to ground, which cuts speech, and the relay board had normally open and normally closed swapped, because the KiCad symbol of that relay has no pin names.

**Layers and outlines.** Fixed plans, no model, 16 candidates in each cell. The numbers are legal boards on one, two and four layers.

| Plan | Fit | Rectangle | Circle | L |
|---|---|---|---|---|
| Motor driver | 0, 10, 5 | 0, 9, 8 | 0, 6, 3 | 0, 9, 8 |
| 12 V splitter, rebuilt by hand | 10, 13, 13 | 14, 13, 13 | 0, 0, 0 | 0, 0, 0 |
| 12 V splitter, plan of the live build | not run | not run | 16, 16, 16 | 16, 16, 16 |
| ATtiny board, in place of the USB hub | 14, 15, 15 | 16, 16, 16 | 16, 16, 16 | 16, 16, 16 |
| Blinker * | 13, 13, 13 | 16, 16, 16 | 16, 16, 16 | 16, 16, 16 |
| Fan * | 11, 13, 16 | 15, 16, 16 | 16, 16, 16 | 16, 16, 16 |
| Night light * | 15, 16, 16 | 15, 16, 16 | 8, 6, 6 | 15, 16, 16 |
| Regulator * | 11, 11, 10 | 16, 16, 16 | 16, 16, 16 | 16, 16, 16 |
| Sensor * | 13, 12, 12 | 16, 16, 16 | 16, 16, 16 | 16, 16, 16 |

Rows with * are older and were judged less strictly: KiCad saw only the best board of each cell. In the other rows KiCad judged every legal board, 418 in all, and rejected none.

- **Motor driver on one layer:** the control lines stay open beside the wide tracks for GND and VM.
- **Motor driver on four layers:** only 3 to 8 of 16 are legal, no more than on two layers. VM ends in 0.20 to 0.45 mm of copper where 2 A need 0.51 mm, or a control line stays open. This is left as it is, because every cell still gives legal boards.
- **Splitter on a circle and an L:** the rebuilt plan put three terminals on one edge, where they do not fit. The live plan does not ask for that.
- **Night light on a circle:** a part reaches up to 0.24 mm past the edge, because sensor and LED must stay apart.

**Crystals.** The rules `crystal-pads` and `crystal-pin-grounded` report nothing on the 24 development boards, on 626 public designs (copies included, 78 four-pad crystals) and on 2942 stored layouts, which hold no crystal. With faults planted on the development boards they find all 10 swapped pads and all 22 grounded oscillator pins. No real board with such a fault was available. The draft block `rp2040` wires pads 1 and 3.

## Findings

| Rule | Severity | Meaning |
|---|---|---|
| `author.impossible` | error | The description contradicts itself, or the parts do not fit |
| `author.budget`, `author.spec`, `author.parts`, `author.netlist`, `author.refute` | error | That step gave no usable answer, so there is no board |
| `author.refuted` | error or warning | The reviewer's objection still stands |
| `author.pin-range` | error or warning | A pin can leave its datasheet range |
| `author.copper-short`, `author.copper-open` | error | The copper differs from the netlist |
| `author.placement`, `author.unrouted`, `author.crash` | error | This candidate failed there |
| `author.workers` | error | Layout workers cannot start, or died before any layout came back. The first is checked before any model call; its usual cause is a script without an `if __name__ == "__main__":` guard |
| `author.stopped` | error | The `stop` callback ended the build before any board existed |
| `author.heat` | warning | A regulator gets too hot |
| `author.tab-copper` | warning or info | How much copper a heat tab got |
| `author.unmet-demand` | error or warning | A placement demand was not applied or cannot be ensured |
| `author.connector-direction`, `author.assumed-size` | warning | Check by hand |
| `author.heat-unknown` | warning, gap | The heat of a regulator could not be worked out |
| `author.no-facts`, `author.heat-typical`, `author.unfilled`, `author.unpublished-limit` | info, gap | Not checked, and why |
| `author.contact-swapped` | error | A net named NO, NC or COM sits on another contact |
| `author.placement-wish` | info or warning | A placement wish with the distance measured on the board: met, met in part, not met or not measured |
| `author.pin-names` | warning | Pin names of connectors that found no room on the silkscreen |
| `author.unnamed-pins` | warning | The function of these pins is not known, so their wiring is a guess |
| `author.assumption`, `author.question`, `author.note`, `author.hidden-label` | info | For the reader |

