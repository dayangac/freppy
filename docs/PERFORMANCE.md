# Performance

`uv run python -m perf.run` measures everything; add names to run a few (`... perf.run router solver`).

- `--check` exits 1 on a problem: a benchmark that no longer runs, a budget exceeded, a regression, a worse board, or a test that fails, disappears or becomes skipped.
- `--save-baseline` updates `perf/baseline.json` for the benchmarks just run. Look at the printed problems first: a removed or renamed test shows up there once and should have a reason.
- `--repeat-tests N` runs the test suite N times. The default is one, because the suite is long. It uses the parallel command from `CONTRIBUTING.md`.
- `FREPPY_PERF_BOARD=<file.kicad_pcb>` measures ingest on another board. The default is the Arduino Mega template that ships with KiCad.
- A benchmark that is over 3 times faster than its baseline is pointed out, because it often hits a new cache or does less work.

Each run is stored in `perf/results/` (ignored by git) with machine details, commit, and a digest of the source tree.

## How to read the numbers

- CPU time includes child processes. Wall time is printed too but depends on what else is running.
- A busy machine also makes CPU time longer; the same work has taken about twice as long here. `pace` times a fixed piece of work before and after each benchmark, and the change column and regression check divide by it. This reduces the noise but does not remove it. It only ever excuses a slower machine. So a baseline taken under load can hide a later regression: save a new one when the machine is quieter.
- A regression must be 25% and 20 ms slower than the baseline median, and its fastest run slower than the slowest baseline run, all after the pace correction.
- `output differs` means the result itself changed. Expected when a module changes behaviour; not acceptable for a pure optimisation.
- The router stops after a fixed amount of work, so its result does not depend on the load. The solver's `seconds` option still stops on wall time.
- For the solver, router and author build, `quality` is stored beside the time: legal boards, wire length, unrouted connections, vias, score. More than 5% worse than the baseline is a problem, however fast it is.
- For the test suite, only tests present in both results are compared, so new tests do not count as a regression.
- Benchmarks use a temporary `FREPPY_CACHE`, never the user's own.

## Budgets

Limits are in `perf/budgets.json` and are CPU time, because wall time on a loaded machine says little. The fastest run is compared. If `pace` shows a machine slower than the one the limits were set on, the value is corrected for it; a faster machine gets no correction.

`goals` are printed when missed but never fail `--check`. The only one is 30 s wall time for the test suite. It is not met: 65 s at a load average above 100.

## Rules

- Never delete, skip or weaken a test, check or tolerance to gain time.
- An optimisation needs identical results on the existing tests and on real input.
- Drop changes that gain under about 10% and add complexity.

## Baseline, 2026-12-29

Apple silicon, 18 cores, load average 70 to 215 from other work, so these are pessimistic. Medians.

| Benchmark | CPU s | Wall s |
|---|---|---|
| `import freppy` | 0.021 | 0.024 |
| `freppy --help` | 0.277 | 0.304 |
| first symbol search in a process | 0.997 | 1.47 |
| first footprint search, empty cache | 2.18 | 1.79 |
| first footprint search, filled cache | 0.509 | 0.572 |
| field build, 2,000 pads and 5,000 tracks | 0.086 | 0.107 |
| field build and check, same board | 0.284 | 0.383 |
| ingest `load`, Arduino Mega template | 0.368 | 0.549 |
| ingest `native_checks`, same board | 1.55 | 1.21 |
| engine demo run, scripted model, real KiCad | 2.12 | 3.68 |
| solver, 24 parts at 45 mm2 each, 3 seeds | 3.35 | 7.97 |
| solver, 40 parts at 30 mm2 each, 3 seeds | 5.49 | 15.3 |
| router, 24 parts with 8 pads | 1.78 | 5.51 |
| author build, 9 candidates in one process | 9.10 | 9.99 |
| GUI type check and build | 1.82 | 2.08 |
| default test suite, 4 workers, 2,061 tests | 227 | 65 |

GUI code is 111 KiB gzipped.

The engine demo run took 0.37 s before it checked its repair with KiCad. It now fills zones three times and runs DRC twice, each on a different board, so nothing in it can be shared.

## Where the time goes

- An author candidate (5 parts): `solve` 86%, routing 8%, all checks together under 5%, from one profiled run.
- Extra starts in one solver descent are cheap. With 5 parts, 4 starts take 0.39 s of CPU and 128 take 1.34 s; with 24 parts, 0.54 s and 5.71 s.
- Test suite: 74 KiCad DRC calls take 60 s of wall time over four workers.
- A board that cannot be routed uses the router's full work budget, about 9.5 s of CPU. Three tests do that, one `route` call each.

## Solver rewrite, old against new

26 programs with 12 to 48 parts, same seeds, both results judged by the same checks. All 52 boards are legal. CPU 367 s before, 45 s after. Wire length new over old: median 1.000, mean 0.992, range 0.858 to 1.085. The 16 loose programs give the same wire length; only the tight ones differ.

## Compiled path search, a prototype in `perf/router`

Not used by the product. It answers 1,820 searches from five routing runs, and the same searches cut off at half their work, with the same paths and the same work count as Python.

| | Python | C | numba |
|---|---|---|---|
| all searches of those runs, CPU s | 1.81 | 0.26 | 0.28 |
| whole `route`, 24 parts, CPU s | 1.31 | 0.88 | 0.87 |
| `tests/route/test_route.py`, CPU s | 16.5 | 6.3 | not measured |
| author build, CPU s, two runs | 9.0, 8.0 | 8.7, 9.4 | not measured |
| first call in a process | none | none | 1.5 s of CPU, 0.2 s once cached |
| installed size | none | 17 KB | 143 MB |

numba 0.68.1 needs numpy below 2.6 and has no wheel for Intel Macs. A C extension needs our own wheels, or a compiler at install, with the Python search as the fallback.

## Tried and dropped

- Router `find_path` with a flat list in place of the `best` and `done` containers: same output, about 10% faster, within the noise of the runs.
- Sharing DRC results between tests: 9 of 64 calls repeat a board, and most of those repeats are what the test checks (same findings twice, order of calls, source left untouched).
- Router `Copper.room` with stored boxes and fewer array passes: identical on 15,246 calls, `lay_copper` 42% faster, but `route` only 8 to 10%. Worth another look if the path search is ever compiled.
