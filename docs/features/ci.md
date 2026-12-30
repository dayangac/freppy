# Checks in a pull request

`freppy ci PATH...` runs the free checks on designs or folders and fails only for findings you have not accepted. No model is called and nothing costs money.

```
freppy ci hw                                        # everything counts
freppy ci hw --base origin/main                     # only what is newer than main counts
freppy ci hw --accept native-94460237d330 --reason "Test pad, never fitted"
freppy ci hw --accept all --reason "Before we used freppy"
```

| Exit code | |
|---|---|
| 0 | passed |
| 1 | new findings |
| 2 | not checked: a wrong call, a broken file, a sheet file that is missing, a design that went out of sight, or KiCad is missing |

| Option | |
|---|---|
| `--fail-on error\|warning\|info` | the mildest finding that fails; `error` if not given |
| `--json`, `--junit`, `--sarif`, `--markdown PATH` | also write these; `-` prints one instead of the text. An existing file is replaced only if it is an earlier report of the same kind, and a link is followed only to such a report |
| `--baseline FILE` | default is `freppy-baseline.json` at the top of the repository |
| `--own-baseline` | with `--base`: use the baseline of this branch |

## Accepted findings

`freppy-baseline.json` lists each accepted finding with its reason. Commit it. A finding is still the same after its part or net moved; if it becomes more severe it counts again. Entries that are no longer needed are named in the output.

With `--base`, the file is read from the base revision. A pull request therefore cannot accept its own findings: accept them in a change of their own, or use `--own-baseline` where you trust the branch.

## Designs that are not there any more

With `--base`, freppy also lists the designs that the base revision had in the named folders. Each one that is not checked now is named:

| What happened to the design | Result |
|---|---|
| It, one of its files or a folder above it became a link, also to a place in the repository | not checked, exit code 2 |
| It moved to a place that is not checked: a skipped folder such as `backup`, a hidden name, or outside the named folders | not checked, 2 |
| It is still there, but no longer found as a design | not checked, 2 |
| It was deleted | a note, and the result reads `Passed: 1 design; gone since the base: 1`; 0 if the rest passes |
| It was renamed to a place that is checked | the same note, and every finding of the new design counts; 1 if there are any |
| No design is left | not checked, 2 |

- A design counts as moved if a new design file that is not checked has its file name or its content, or lies in the named folder. So a pull request that deletes one design and adds another to `backup` also gets a 2: make it two pull requests.
- Exit code 1 is only for findings. If there are findings as well, it wins over 2, and the missing design is still named.
- One file of a design counts too, such as its board.
- A design with a file that is a link out of the repository is never read; that gives 2, also without `--base`.
- Without `--base` there is nothing to compare with, so a missing design is not noticed.
- A design that was renamed beyond recognition, for example to `a.txt`, reads as deleted. Look at the note.

## GitHub Actions

freppy is not published as a package yet, so the example has two placeholders and does not run until you fill them in:

- `OWNER`: the GitHub account that holds the copy of freppy you use. The job must be able to read it without a secret.
- `FULL_COMMIT_ID`: the 40 characters of the commit you want, from `git rev-parse HEAD` in that copy. A branch or tag name could change later.

Also replace `hw` by the folder of your designs.

```yaml
name: Board checks

on:
  pull_request:
  push:
    branches: [main]

permissions: {}

jobs:
  check:
    runs-on: ubuntu-24.04
    timeout-minutes: 30
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 2
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.13"
      - name: Install KiCad 9
        run: |
          sudo add-apt-repository --yes ppa:kicad/kicad-9.0-releases
          sudo apt-get install --yes --no-install-recommends kicad kicad-symbols kicad-footprints
          mkdir -p ~/.config/kicad/9.0
          cp /usr/share/kicad/template/{sym,fp}-lib-table ~/.config/kicad/9.0/
      - name: Install freppy
        working-directory: ${{ runner.temp }}
        run: pip install "freppy @ git+https://github.com/OWNER/freppy@FULL_COMMIT_ID"
      - name: Check
        env:
          OUT: ${{ runner.temp }}
        run: |
          base=()
          if [ "$GITHUB_EVENT_NAME" = pull_request ]; then base=(--base HEAD^1); fi
          status=0
          freppy ci hw "${base[@]}" --junit "$OUT/freppy.xml" --sarif "$OUT/freppy.sarif" --markdown "$OUT/freppy.md" || status=$?
          if [ -f "$OUT/freppy.md" ]; then cat "$OUT/freppy.md" >> "$GITHUB_STEP_SUMMARY"; fi
          exit "$status"
      - uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2
        if: always()
        with:
          name: freppy
          path: |
            ${{ runner.temp }}/freppy.xml
            ${{ runner.temp }}/freppy.sarif

  code-scanning:
    if: always() && github.event_name == 'push'
    needs: check
    runs-on: ubuntu-24.04
    permissions:
      security-events: write
      contents: read
      actions: read
    steps:
      - uses: actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2
        with:
          name: freppy
          path: results
      - uses: github/codeql-action/upload-sarif@536ab0cf61cdc964bbc218ac93b5274e7c297b2c # v4.39.7
        with:
          sarif_file: results/freppy.sarif
```

The second job is optional and shows findings under "Code scanning"; leave it out if your repository has no code scanning. In a pull request, `HEAD^1` is the newest state of the target branch, because GitHub checks out the merge. On `main` there is no base, so everything outside the baseline counts.

## Pull requests from strangers

The design files, and the workflow file itself, come from the author of the pull request.

- Use `pull_request`, never `pull_request_target` or `workflow_run` with a checkout of the pull request. For a fork, `pull_request` gives a token that can only read, and no secrets.
- Keep `permissions` as small as above, and `persist-credentials: false`, so that no token stays in the checkout.
- Give the job no secrets. KiCad can fill in `${NAME}` in texts from the environment, and reports show texts.
- Use a machine of GitHub that is thrown away, not one of your own.
- Install freppy from a fixed commit, never from the pull request.
- Pin actions to a commit.
- In "Settings, Actions", ask for approval before workflows of new contributors run.
- Do not post the summary as a comment from this job: that needs a token that can write. The step summary needs none.

With `--base`, a weaker limit, severity, net class clearance, pin conflict or custom rule, or a new exclusion, fails too, until the baseline of the base revision accepts it; stricter ones pass, a custom rule that freppy cannot judge counts as weaker, and a design that is new has no older rules to compare with.

freppy treats names in a design as untrusted: they cannot open links, mention people, give commands to the build server or break the XML, JSON or tables. Links that lead out of the named folder are left out; if one takes the place of a design, see above.

## Proof

- SARIF validates against the 2.1.0 schemas of OASIS and SchemaStore, JUnit against the Jenkins and the Apache Ant schema, for a real board and for a report full of hostile names.
- A public board with 348 parts and 472 findings, compared with its own commit: 0 new. 10 s for both versions on an Apple silicon laptop.
- The workflow follows GitHub's published workflow schema and its scripts pass a shell syntax check.

Trial: the workflow has not run on GitHub, freppy has not run on Linux here, and the package source has KiCad 9.0.9 while the tests used 9.0.7. How GitHub shows the SARIF file has not been seen.

The schemas in `tests/features/ci/schemas` are copies from SchemaStore (Apache 2.0), the Jenkins xUnit plugin (MIT) and Windy Road (Apache 2.0).
