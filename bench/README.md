# Benchmark

Does freppy find PCB mistakes that ERC and DRC miss, better than a plain agent with the same model,
files and datasheets?

```
uv run python -m bench.corpus build all        # fetch pinned commits, write the case folders
uv run python -m bench.corpus verify all       # recheck every ground truth by netlist diff
uv run python -m bench.run --arm native,plain,freppy --cases all --repeats 3 --max-cost 300
uv run python -m bench.report --results ~/.local/share/freppy-bench/results --publish
uv run pytest bench/tests -m "live or not live"  # includes the isolation test, a few cents
```

`--cases` takes `all`, `real`, `injected`, `clean`, `dev`, `heldout`, `real:dev` or case ids.
`--max-cost` limits the total ever spent in the results folder. `--case-cost` caps one run and is the
same for both model arms. `--dry-run` prints the worst case. Saved runs are skipped, failed runs are
retried, and a changed prompt, model, cap or freppy source starts a new set.

## Cases

- **real**: a mistake in an open-source KiCad project that its author later fixed. The manifest pins
  the faulty and the fixing commit and says which pins moved, which parts were added, or which
  footprint changed. `verify` checks that against both netlists. Faults marked `author-report` were
  reported by the author and never fixed in the schematic; the netlist shows the reported state.
- **injected**: one seeded edit to a later revision, schematic only. The build fails if the edit does
  not reproduce the recorded fault. Most sites are picked by seed; faults that need a certain part
  (a pin without the needed function, another variant of a regulator) name the site in the manifest
  with the datasheet line in `note`.
- **clean**: later or released revisions believed good. They have no known faults, which is
  not proof, so a finding on them is "unconfirmed" until a person judges it.

- **challenge**: one MIT-licensed board with planted bugs,
  https://github.com/commaai/harness_tester_challenge. It is reported on its own and never enters
  the real or injected scores. Solutions are public, so a model may have seen them. Our ground truth
  was worked out from the netlist and covers only the faults that are certain there; it is not the
  publisher's list. The board is a hiring exercise, so `corpus/challenge.json` stays out of git.

`corpus/heldout.json` is not for tuning and not in the repository. Without it, `heldout` cases cannot run and the rest can. Its digest is in `manifest.json`, and loading fails if it
changes. The digest covers the stored JSON, so a new field in the code does not change it. After a
deliberate change run `uv run python -m bench.corpus seal --reason "..."`, which records the time, the
digest and the reason under `heldout.changes`. Projects are assigned to dev or held-out as a whole. Do
not read this file, `corpus/heldout_review.json` or the held-out part of `review.json` while working on
freppy.

## Where the files are

| Folder | Content |
|---|---|
| `bench/corpus/cache/` | built dev cases, their datasheets, practice boards, the repair test board |
| `~/.local/share/freppy-bench/` | held-out and challenge cases, their datasheets, all project clones, placement test boards, results of runs with held-out cases |

The second folder is only for the runner. Set `FREPPY_BENCH_PRIVATE` to use another place. Runs with a
held-out case refuse a results folder inside the repository. `bench.report` writes `summary.json`,
`summary.md` and `review.json` next to the runs; `--publish` also copies the two summaries, in which
held-out faults have no title, to `bench/results/`, where the app reads them.

## Held-out data that was seen

`corpus/exposure.json` lists every time a held-out board or datasheet was used while freppy was built:
when, by which part of the work, what was seen and what follows. The report prints these records. It
gives fault finding for all held-out cases and again without the boards marked `board_used`. Those
boards are never used for a repair, routing or build score.

On 2026-12-29:

- 14:25 to 16:12, ingest: the project of c06 (cynthion) was used to develop the KiCad reader. c06 is
  now a dev case.
- 15:24 to 16:05, router: r04, r09, r10, r11, r12, c05 and c07 were stripped and rerouted to tune the
  old router, for layout only.
- 17:00, checks: old builds of three held-out projects were still in the shared cache under dev
  numbers, and one script ran the electrical checks on them. This was an error of the benchmark. It
  covers r02, r05, r14, r16, c04, i07, i10, i11, i16, i18, i19 and i23. Findings and parts were read.
  Word-list entries that only these boards needed were removed; no electrical rule came from them.
- Before 16:45, parts: three datasheets of held-out cases were used to tune footprint reading.

Without these boards 5 real, 5 injected and 1 clean held-out designs were left. The third search round
added 11 real and 3 clean ones on the same day, so 16 real, 5 injected and 4 clean designs from 20
projects are unseen. Five injected faults are too few for a result of their own. Four clean designs give
only a rough count of false alarms.

Case folders hold only the design files, renamed to `design.*`, and pinned datasheets. Title blocks,
revision text, project names and datasheet links are removed, and the build checks that this leaves
the netlist unchanged.

## Arms

- **native**: KiCad ERC and DRC.
- **plain**: one agent session with Read, Grep and Glob in a temporary folder that holds the case,
  its netlist, the ERC and DRC reports and the datasheets as PDF and text. It has no web or shell
  tools, and a kernel sandbox hides this repository, the home documents and saved sessions.
- **freppy**: a full run with repair off, in its own process, with a new workspace and an empty
  `FREPPY_CACHE`, so every run pays for its own datasheet facts.
- **freppy-low**: the same with the cap set to what the plain arm typically spends (`--low-cost`).

## Secret boards

`uv run python -m bench.guard <repo URL, owner/name or path>` says whether a board may be used for
development. It prints only `allowed` (exit 0) or `forbidden` (1). When it cannot tell, it prints
`forbidden` and the reason on stderr. It covers the held-out cases, the challenge board and the 20
placement boards, and recognises clones by remote, exact copies by file hash and changed copies by the
ids inside KiCad files. A fork is caught by
its name, so an unrelated board with the same name is refused too. After a change to the cases run
`uv run python -m bench.guard --update`.

## Datasheet review of the clean designs

`corpus/clean_review.json` (dev) and `corpus/heldout_review.json` list critical pins, their nets and a quoted datasheet line.
`uv run --with cryptography python -m bench.cleanreview` checks every net and quote and lists the
parts left. Pinouts that exist only as drawings were read by eye and are marked `figure`. A clean case
has `reviewed` set only when no active part is left; false positives are counted on those designs
only. Passives are not reviewed. Issues found in the review are in the manifest as `known` and count
neither as hits nor as false. All clean designs but c06 are reviewed; c06 needs the ball list of its FPGA.

## Pilot of the first version, 2026-12-29

One run per arm and case, so these are examples and not a measured rate. They stay as the record of
the version before the rework. r07 was used to tune freppy afterwards and is marked `tuned`.

| Case | Cap | Links left in files | plain | freppy |
|---|---|---|---|---|
| r07 | $1.50 | yes | 3 of 3, $0.19, 47 s | 0 of 3, $1.62, 161 s, ended on budget |
| i02 | $1.50 | none in this case | 1 of 1, $0.11, 33 s | 1 of 1, $1.31, 195 s |
| c02 | $1.50 | yes | no findings, $0.14, 50 s | 1 unconfirmed, $0.51, 84 s |
| r07 | $3.50 | no | 3 of 3, $0.22, 70 s | 2 of 3, $1.39, 160 s |

With links left in the files freppy could try to download datasheets, which the plain agent cannot.

## Scoring

`score.py` holds the rules. A finding is a hit when its kind agrees with the fault and it shares a
pin, or a part and a net, or a part if the fault has no pins. If only the place or only the kind
agrees, it is "unclear" and goes to `review.json`. Info findings are ignored.

`JUDGING.md` holds the rule for judging by hand and the result of the dev runs of 2026-12-29. In
`decisions.json` a `harmless` verdict is written as `false` and an `open` one as `neutral`.

Boards r19 to r23 and i20 to i22 shaped later changes to the code checks. On them the checks now report 5 findings,
all judged true, where they reported 10 per run before. That is no evidence that the checks got
better; only boards nobody tuned on can show it. The eight boards are marked `tuned`.

`corpus/judgements.json` holds the claims judged so far on dev boards. The report applies them to every arm, so only
new claims need a person; `decisions.json` goes before them.

To judge findings, write `results/decisions.json`: `{"<key>": "<truth id>" | "real" | "false" |
"neutral"}` and rerun the report. `review.json` does not say which arm made a finding.

## Method borrowed from PCBUnit

PCBUnit (arXiv 2612.27211) compares a harness with a bare agent on 15 open boards. We use the same
base rules: identical files and datasheets for both arms, and neutral text in place of names. It
found that a bare agent skips small parts, so our plain prompt asks for every part. Two of its
measures are worth adding: the share of quoted limits found on the cited page, and boards no model
has seen.

## summary.json

| Field | Meaning |
|---|---|
| `schema`, `generated`, `model`, `reruns` | format version, Unix time, model id, highest rerun number |
| `cases.<kind>` | `dev` and `heldout` design counts, `faults` |
| `arms[].name` | `native`, `plain`, `freppy`, `freppy-low` |
| `splits.<dev, dev_untuned, heldout or heldout_unseen>` | `cases`, `clean_unreviewed`, `arms`, `freppy_minus_plain` and `awaiting_review` for that part alone; use these, the top level mixes both |
| `arms[].faults_per_usd` | faults caught over all runs divided by money spent, clean designs included |
| `arms[].refuted_true` | faults that freppy raised, its own verifier refuted, and no other finding reported; null if the runs did not keep refuted claims |
| `arms[].ended_on_budget` | runs that stopped because the money for the run (`--case-cost`) was used up. freppy keeps and scores what it had found by then; the plain agent answers only at the end, so such a run of it scores as no findings. The run counts in recall and cost, not in the figures for clean designs, and is not retried. Time-outs and turn limits are not in this number |
| `arms[].by_proof.<code, datasheet or model>` | findings by what backs them, summed over runs: `caught` (faults of the answer key, each once per run and proof, so a fault can count under two proofs), `real` (judged true, not in the key), `false` (judged false), `unconfirmed` (not judged), `unclear` (place or kind agrees, not both). The plain agent's findings are always `model`. Runs saved before 2026-12-29 have no proof field and fall back to `code` for checks and `model` for the rest |
| `arms[].precision.<error, warning or all>` | reported findings summed over runs, by verdict: `fault` (answer key and `known` issues included), `harmless`, `false`, `open`, `unjudged`; `precision` = fault / (fault + harmless + false); `low` and `high` if all open and unjudged ones were wrong or right |
| `precision_gap.<freppy or freppy-low>.<error, warning or all>` | precision minus that of the plain agent over the judged findings of cases both ran, with a 95% interval from resampling boards (projects), not findings; the report says when it includes zero |
| `arms[].recall.<real, real_unbiased, injected or challenge>` | `caught` (mean over reruns), `total`, `sd` of the rate, `reruns`; null unless a rerun covers every case |
| `arms[].recall.real_unbiased` | real faults without the cases found by searching for fault words |
| `clean_unreviewed` | clean designs without a datasheet review; they do not enter `false_positives_per_design` |
| `arms[].missed_by_native` | the same over the faults ERC and DRC miss: the headline number |
| `arms[].recall_upper` | the same if every unclear match were a hit |
| `arms[].by_class.<real or injected>.<class>` | `caught` (sum of the per-fault rates) and `total` for each fault class |
| `arms[].clean_runs` | complete runs on clean designs; incomplete ones do not count there |
| `arms[].unconfirmed_per_design` | findings per clean design nobody has judged |
| `arms[].confirmed_false_per_design` | findings per clean design a person judged false |
| `arms[].false_positives_per_design` | false findings per reviewed clean design; null until every finding there is judged |
| `arms[].unconfirmed_per_faulty_design` | unlabelled findings per faulty design |
| `arms[].cost_usd_per_design`, `seconds_per_design` | mean per run |
| `arms[].rerun_noise` | standard deviation of recall between reruns, the larger of real and injected |
| `arms[].runs`, `runs_with_errors`, `error` | run counts; `error` is null, or `not run` for an arm without results, which then has no other fields |
| `freppy_minus_plain.<kind>_<all or missed_by_native>`, `low_cost_…` for `freppy-low` | paired recall difference, 95% interval `low` to `high` from resampling projects, `better`, `worse`, `items`, `clusters` |
| `faults[]` | `id`, `design`, `kind`, `class`, `split`, `title`, `caught.<arm>` as a share of reruns; held-out titles are hidden unless the report runs with `--reveal` |
| `awaiting_review`, `failed_runs` | findings without a verdict, runs that failed and were not scored |
