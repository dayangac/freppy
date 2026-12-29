# Review

`src/freppy/review` makes every model call of a check run: it reviews the board, reads datasheets, verifies claims and proposes fixes. Design files and datasheets are untrusted data.

## Order of calls

1. `review(design, {}, worker, native=, cache=, shared=)`: one call sees the whole netlist, KiCad's results and all datasheets as text files. It downloads the sheets (at most 40, 45 s). Refs, pins and nets that do not exist are removed, and so are quotes that are not in a datasheet. The prompt lists the control pins (enable, reset, chip select and the like) that are tied straight to a rail, with the datasheet file to search. Code makes that list.
2. `gather_facts(design, worker, cache, shared=, claims=, budget_usd=)`: `PartFacts` by ref.
   - `claims=[...]` (default run): reads the parts whose refs are in the locations of those findings. The engine passes unproven claims and uncertain check results. It also reads at most two chips with a control pin on a rail whose name does not settle the active level, such as OEB. Mode and boot pins do not count, because neither level is wrong. With `[]`, only those chips are read.
   - `claims=None` (`--deep`): reads every chip; regulators first, then parts on buses, then the rest.
   - Both give facts that are already in the cache for all parts. Passives, connectors, mechanical and unfitted parts are never read.
   - Two or three calls per part: pin table, limits and requirements, then topics that the pages mention but the reply left out.
3. `facts_findings(design, cache)`: footprints that contradict the ordered package. `facts_notes(design, facts, cache)`: what was not checked and why. Both use the notes of the last `gather_facts` for that design and cache.
4. `verify(design, facts, findings, None, cache=, shared=)`: with no worker, no model is asked. Code compares the quotes that the review gave itself with the datasheets. A claim with a quote that passes the rules below gets `proof` `datasheet`; every other claim stays `model`. The verdict names the page and says that nobody has checked whether the quote supports the claim. This is all that a check run does.
5. `verify(design, facts, findings, worker, cache=, shared=, changed=)`: a model tries to refute open claims. The engine calls it only around a repair (see below). It sends only claims for which code has evidence that the first reading may not have used:
   - datasheet pages that speak of the pins or values in question, at most four per chip. Nothing is downloaded; without `cache`, only sheets next to the design are at hand;
   - the pads of the footprint with pin names and places, for claims about pinout, polarity or footprint, and for jumpers, switches, transistors and diodes;
   - a divider voltage or crystal load that the claim does not state, or a fitted resistor or capacitor that it calls missing.

   Claims about the same part share a call, at most six. A claim that is not sent stays open with `proof` `model`, unchanged confidence and a verdict that says so. It is not `is_unverified`, which means a failed call. After a repair, pass `changed=True`: the edited design is new evidence, so every claim is sent.
   - A claim that depends on how a chip works, with no text at hand that says so, is `not_checkable`. It stays open, and the verdict names the file to add.
   - `proof` becomes `datasheet` only if the claim is confirmed and a quote passes the rules below. A sure verdict without such a quote stays `model`.
6. `propose_fix(design, facts, finding, worker)`: typed edits, checked by code.

A quote counts as proof only if all of this holds; code decides it:

- It is on the page that the reply gives. Line breaks do not matter.
- The page belongs to a chip that the claim locates, or names together with a pin.
- It names the pin in question, its number ("pin 7") or its function. For claims about a value, limit, level or current, it may state that value instead, unless the value is the voltage of the rail itself.
- It says more than the name. For a control pin it must also mention a level or a connection.

Other quotes are dropped, and the verdict says why. Code cannot tell whether a quote supports the claim or contradicts it: a true sentence about the right pin passes both ways, and only a reader can separate them.

## When the verifier is asked

| Situation | Verifier |
|---|---|
| Check run | Never |
| Repair that the user is asked about | Not before the question, which shows the quote and the page. Once on the repaired copy |
| Repair without approval (`--yes`), `proof` `code` | Not before the repair. A claim of the review is checked once on the repaired copy |
| Repair without approval, `proof` `datasheet` | Once, right before the repair, and once on the repaired copy |
| Repair without approval, `proof` `model` | Never; the repair waits for a person |

Without approval, a repair based on a quote goes ahead only if the verifier confirms the claim with a quote that code accepts. If it refutes the claim, cannot decide, fails or has no budget left, the attempt ends as `needs_human` with the reason. The answer is kept with the run: a later question to the user shows it, and resuming does not pay for it again. Such a repair also takes in related findings only if their `proof` is `code`.

The final recheck asks once more about repaired claims if other repairs followed.

The code keeps a fact only if its quote is on the cited page and holds its numbers. A pin table must also fit the footprint. If over 25% of its rows fail, it is dropped; over 10%, it counts as partly verified. A demand on unused pins (NC) stays on the pins that the reply gave. Limits include the junction-to-ambient thermal resistance of the fitted package, the maximum junction temperature and a copper area, if the datasheet prints them. A thermal figure whose quote names only other packages is dropped. Raise `FACTS_VERSION` in `prompts.py` when a prompt or schema changes: old cached facts are then read again.

## Cost and results

Measured on 2026-12-29 with `claude-sonnet-5-5` on tuning cases, mostly one run each. Prices are per board.

| Step | Cost | Time |
|---|---|---|
| Review and verify, 15 cases, when a check run still asked the verifier | $0.15 to $0.56, mean $0.30 | 46 to 116 s |
| Datasheets, 6 runs on 5 cases | $0.33 to $0.67 more | 33 to 142 s more |

- Review, free checks and verify found 16 of 19 faults. The plain model found 12 of 19.
- Datasheet facts found no further fault in the 6 cases tried; one of them needed no reading. Those runs also read regulators and bus parts that no finding named, so a default run should now cost less. That has not been measured.
- Demands for one NC pin used to spread to all NC pins. A replay of the quotes stored for r03 gives the old false errors on pins 6 and 7 with the old rule. The current rule reports only 10 and 11, which the datasheet wants grounded. The stored result lacks the pin numbers of the reply, so the replay assumes that they match the quotes.

## Why a check run does not ask the verifier

The reasons are cost and a page that the user can open. Asking did not separate true claims from harmless ones, and it cost almost as much as the review itself. A quote from the review costs nothing more and leads straight to the page.

In 20 stored runs on 10 tuning boards, the mean cost per run was:

| | Review | Verifier | Together |
|---|---|---|---|
| All claims sent, as stored | $0.161 | $0.136 | $0.297 |
| Only claims with new evidence sent, stopped at a cost cap | $0.161 | $0.059 | $0.220 |
| No verifier in a check run | $0.161 | $0 | $0.161 |

Datasheet reading and repairs are not in these numbers.

In 40 stored runs on tuning cases the verifier refuted 1 of 137 claims, for $5.47. That one was settled by the pad numbers of a jumper footprint. When only claims with new evidence were sent, 33 of the 65 claims in the last 20 of those runs were sent again; a cost cap stopped 6, so 27 were judged, for $1.18. Compared with the judgements made by hand:

| Verdict | Fault | Harmless | Not judged by hand |
|---|---|---|---|
| Confirmed, with a quote that code accepted | 9 | 1 | 2 |
| Confirmed, without one | 7 | 1 | 0 |
| Undecided | 5 | 1 | 0 |
| Refuted | 0 | 0 | 1 |

- The one refutation is right: the STM32F446 datasheet lists QUADSPI_CLK on PD3 (p. 54).
- The verifier does not separate true claims from harmless ones: 9 of 10 proven claims are faults, and 21 of all 24 claims that were judged both ways. The three claims judged false by hand were never sent, for lack of evidence. The same claim also got different verdicts in two runs.
- Quotes that the first reading gave itself, put through the same code rule, give 8 of the 65 claims `proof` `datasheet` at no cost. All 8 are faults, but only 4 different ones. This is no evidence that such quotes pick out true claims, because 21 of the 24 claims judged both ways are faults anyway.
- For those 8 claims the stored answers of the verifier confirm 5 with an accepted quote. The other 3 would wait for a person under `--yes`, although they are faults.

These are tuning cases with repeated claims, so the numbers say little about other boards.

## Weak points

- `datasheet` on a claim says that the quote is on the page and speaks of the pin or value. The page may still contradict the claim.
- A false claim is no longer dismissed in a check run. It stays open until a person dismisses it.
- On a development board with a planted fault (output enable of a clock chip at the wrong level), the review with the list of control pins found it in 2 of 2 runs. It also claimed a correctly wired capacitor in both; the one time it was checked, it stayed unproven. One run on the clean board made neither claim. This board was used for tuning, so this is no evidence of quality. The list added 344 characters (1.8%) to the review prompt.
- The thermal limits have been read live for one chip only.
- The numbers come from tuning cases and few runs.
- Pin tables vary between runs. On r07 the same transceiver gave 12 pins in one run and none in another. The prompt now says that a suffix in the ordering table settles the package; this has not been tried live.
- A finding that names only a net causes no datasheet to be read, and gets no datasheet proof unless its text names a chip with a pin.
- Control pins behind a resistor are not listed. Neither are pins with names that say nothing about their function.
- A deep run does not read the parts named by claims first, so a small budget can run out before them.
- If a reply gives a demand on NC pins without a number, the demand is kept for the part but no pin is checked.
- Pinouts that exist only as drawings work only for clear dual and quad packages. Scanned PDFs give nothing.
- Some vendor sites refuse downloads. The user must then add the PDF to `datasheets/`.
