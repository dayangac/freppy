# How real cases are selected

Written on 2026-12-29, before the second neutral search was run. The first round broke this rule and
is marked below.

## Rule

1. **Search.** GitHub commit search, first 100 hits for each query, forks dropped, commit dates from
   2022-01-01 to 2026-06-30. Queries describe the event, never the kind of mistake:
   `kicad errata`, `kicad bodge`, `kicad next revision`, `kicad rev B`, `kicad v1.1 board`,
   `kicad v2 board`, `kicad bring-up`, `kicad after testing`, `kicad prototype issue`,
   `schematic errata`, `schematic mistake`, `schematic bug`, `schematic error`,
   `pcb respin`, `hardware bug schematic`, `fix schematic`.
2. **Filter by code.** Keep a commit if it changes a `.kicad_sch`, KiCad 9 exports both the parent and
   the commit, the design has at most 400 parts, and the netlist diff is small: at most 6 parts
   added or removed, 6 changed and 16 pins moved, but not empty.
3. **Read.** Accept a commit if its message, an issue or an erratum says that the old state was wrong,
   the diff shows it, and the fault can be found from the design and public datasheets. Reject new
   features, preferences, renames, optimisations and unfinished sheets.
4. **At most two cases per project**, the earliest first.
5. **Record** every commit that reached step 3 in `corpus/candidates.json` with its queries, the
   search date and the reason. Accepted held-out cases appear there by case id only.

6. **Split.** The cluster of a later project is its repository name in lower case. It goes to dev if
   sha256 of `freppy-split-1:` and that name is 0 modulo 3.

## Second round, 2026-12-29

944 commits, 254 of them touch a schematic:

| Result of the filter | Commits |
|---|---|
| No earlier version to compare, mostly because the commit adds the schematic as a new file | 90 |
| KiCad 9 cannot open it | 49 |
| No netlist change | 31 |
| Netlist change too large | 31 |
| No project file, over 400 parts, or a clone error | 22 |
| Passed, read by hand | 31 |

Of the 31, 6 became new cases (5 dev, 1 held-out), one was already a case and 24 were rejected, with
reasons in `corpus/candidates.json`. Unfinished sheets were rejected even when the message named a
mistake.

The filter misses projects on KiCad 10, projects that keep each revision in its own folder, and
anything past the first four KiCad projects near a changed file.

## Third round, rules written before the search on 2026-12-29

The second round left 5 real and 1 clean held-out designs unseen. Aim: at least 12 real and 4 clean.
Steps 1 to 5 above hold, with these differences, which only change how much is searched:

- **Search.** The same 16 queries, each run apart for 2022, 2023, 2024, 2025 and January to June 2026,
  first 100 hits each. Commits of the second round are dropped.
- **Order.** Commits are sorted by sha256 of `freppy-round-3:` and the commit id and handled in batches
  of 300 commits that touch a schematic. After each batch every commit that passed the filter is read.
  The round ends after the batch in which the aim is met, or when no commits are left. The last batch
  is read to its end.
- **Split.** Everything accepted goes to held-out, so step 6 does not apply. A project that already has
  a dev case is skipped, since a project must not be in both parts.
- **No earlier version.** A commit that only adds schematic files is dropped before cloning; the
  second round found the same after cloning.
- **Datasheets.** An accepted case needs a public datasheet for each part that its fault depends on.

Clean designs had no written rule before. From now on: go through the projects of the third round in
the same order, take the newest commit up to 2026-06-30, and accept the design if KiCad 9 exports it, it
has a board, at most 400 parts and 3 to 12 different active parts, a public datasheet can be had for
every active part, and the project says that this revision was built or released. At most one per
project, and not the project of a real case of this round. It counts for false positives only after the
datasheet review.

### Result

1871 hits, 472 of them touch a schematic. Without the commits of the second round and merge commits
202 were left, which fit in one batch, so the round is complete.

| Result of the filter | Commits |
|---|---|
| Only adds schematic files | 37 |
| No netlist change | 18 |
| Netlist change too large | 46 |
| No project file | 16 |
| Not readable, mostly because the folder did not exist in the parent | 16 |
| Over 400 parts | 10 |
| KiCad 9 cannot open it | 2 |
| Passed, read by hand | 57 |

Of the 57, 11 became held-out cases and 46 were rejected, with reasons under `third_round` in
`corpus/candidates.json`. One was rejected only because no public datasheet exists for the part its
fault depends on. One rejected project is not named there, because it would point to a secret case.
None of the 11 authors' statements was checked on hardware by us.

Three clean designs were added. They are the first three in the order that met the rule, and the scan
stopped there. One detail was not in the rule: in a project with several boards, the first in
alphabetical order that qualifies is taken. The review found an open temperature input on one of the
three, which is recorded as a known issue.

All designs of the rejected and filtered projects of this round, and the rejected ones of the second
round, were compared with the secret boards by netlist, or by part values where KiCad could not export
them. Three public projects contain the design of a secret case. The guard forbids them. Their names
are only in the private folder. No development file on this machine matches them. Other public copies
may exist, so a model may have seen these two designs.

Unseen held-out designs are now 16 real, 5 injected and 4 clean. The aim of 12 real and 4 clean is met.

## Size of the held-out set

Set on 2026-12-29 after the audit below, because no minimum had been written down before: at least 10
real, 10 injected and 4 clean designs. If a move to dev goes below this, projects are added by the rule
above.

## Changes of split

- One held-out planted case was retired on 2026-12-29, before any arm had run on it: its edit has no effect on
  the board as built. 12 planted cases are left in held-out, 5 of them unseen.
- c06 (clean) moved from held-out to dev on 2026-12-29. Its project had been used to develop the KiCad
  reader. No model had run on any held-out case.

`heldout.changes` in the manifest lists every digest. The first seven are from the hours in which the
set was assembled; the reasons for six of them were not kept.

## Bias in the first round

The first 17 cases came from searches with fault words such as "swapped", "pull-up" and "reversed",
or from vendor revision lists. This over-samples pin-order faults. The exact query for each case was
not kept. `selection` in the manifest is `fault-words`, `change-log` or `neutral`, and the report
gives real-fault recall for all cases and without the `fault-words` ones.

Some projects have three cases, which rule 4 now forbids. They stay, and intervals are resampled by
project.

These counts describe this set. They do not show how common each kind of mistake is, and the share
that ERC and DRC catch here is not a rate for real boards in general.
