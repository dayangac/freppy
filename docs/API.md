# HTTP API

JSON bodies use the models in `src/freppy/models.py`. The server binds to 127.0.0.1 only.

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/api/health` | | `{version, workers: [str], kicad: bool}` |
| GET | `/api/designs` | | `[{path, name, format}]` found under the workspace |
| GET | `/api/designs/design` | `?path=` | `Design`, for a design that was never checked; fills left out as below |
| POST | `/api/designs` | multipart: one or more files of one project | `{path, name, format, dropped: [str]}`; stored in a new folder under `<workspace>/uploads/` |
| GET | `/api/runs/{id}/datasheets/{ref}` | | the cached PDF used for that part |
| GET | `/api/runs` | | `[Run]`, newest first |
| POST | `/api/runs` | `{design_path, config?: RunConfig}` | `Run` |
| GET | `/api/runs/{id}` | | `Run` |
| POST | `/api/runs/{id}/cancel` | | `Run` |
| POST | `/api/runs/{id}/resume` | optional `{deep: bool}` | `Run`; `deep: true` keeps the finished review and reads datasheets for every chip |
| POST | `/api/runs/{id}/approvals/{finding_id}` | `{approve: bool}` | `Run` |
| POST | `/api/runs/{id}/findings/{finding_id}/dismiss` | `{reason: str}` | `Finding` |
| GET | `/api/runs/{id}/design` | `?version=original\|repaired` | `Design` |
| GET | `/api/runs/{id}/facts` | | `{ref: PartFacts}` |
| GET | `/api/runs/{id}/report.md` | | markdown |
| GET | `/api/runs/{id}/events` | `?after=<seq>` | SSE; each `data:` is one `Event`, `id:` is `seq`; replays history then streams |
| GET | `/api/machines` | | `[Machine]`, for the build form |
| GET | `/api/builds` | | `[Build]`, newest first, with `candidates: []` |
| POST | `/api/builds` | `{spec: str, config?: BuildConfig}` | `Build` |
| GET | `/api/builds/{id}` | | `Build`; every candidate has `design: null` |
| GET | `/api/builds/{id}/candidates/{candidate_id}/design` | | `Design`; 404 if that candidate has none |
| GET | `/api/builds/{id}/board.kicad_pcb` | | the best board; 404 if none |
| POST | `/api/builds/{id}/cancel` | | `Build` |
| POST | `/api/builds/{id}/stop` | | `Build`; ends the search and keeps the boards found so far |
| POST | `/api/builds/{id}/resume` | | `Build` |
| POST | `/api/builds/{id}/relayout` | `{outline?: Outline, layers?: 1 \| 2 \| 4, machine?: str, candidates?: int}` | a new `Build` with `parent: id` |
| GET | `/api/builds/{id}/events` | `?after=<seq>` | SSE, same rules as runs |
| GET | `/api/fields` | `?layer=&px=` and a design | `FieldMap` |
| GET | `/api/fields/picture` | `?px=&box=x0,y0,x1,y1&layers=&fills=` and a design | PNG |
| GET | `/api/fields/program` | a design | `FieldProgram` |
| GET | `/api/fields/part` | `?ref=` and a design | `PartField` |
| GET | `/api/chats` | | `[Chat]`, last used first, with `items: []` |
| POST | `/api/chats` | `{config?: ChatConfig, design_path?: str, run_id?: str, build_id?: str}` | `Chat`; with an id it starts with that run's or build's finished `action` item, 404 if there is none |
| GET | `/api/chats/{id}` | | `Chat` |
| PATCH | `/api/chats/{id}` | `{title?, config?, design_path?}` | `Chat`; 409 for another config or design while a check or a build of this chat runs |
| DELETE | `/api/chats/{id}` | | 204; its runs and builds stay |
| POST | `/api/chats/{id}/messages` | `{text: str, about?: Pointed}` | `Chat`; 409 while the model is answering. Possible while a check or a build runs |
| POST | `/api/chats/{id}/stop` | | `Chat`; ends the turn, a check is cancelled and a build keeps its boards |
| GET | `/api/chats/{id}/events` | `?after=<seq>` | SSE; each `data:` is one `ChatEvent`, `id:` is `seq` |
| GET | `/api/bench` | | newest `bench/results/summary.json`, or `null` |

Errors: `{detail: str}` with 4xx. `design_path` must resolve inside the workspace root.

Event `data` by type: `finding` -> `{finding: Finding}`; `worker_started` -> `{label}`; `worker_finished` -> `{label, usage, error?}`; `stage_finished` -> `{status, seconds, summary}`; `approval_requested` -> `{finding_id, fix: Fix}`; `approval_resolved` -> `{finding_id, approve}`; `log` -> `{message}`; `run_finished` -> `{status, usage}`.

`Run.needs_repairs` is true when a pass depends on repairs the user has not applied in their CAD tool yet. A resumed run appends to the same event log, so a `run_finished` event is not always the last one.

`Finding.is_gap` marks missing coverage, not a board fault. `Run.repairs` lists every repair attempt; log text is for people only. `bench/results/summary.json` is documented in `bench/README.md`.

A default run reads datasheets only for parts that a finding names, and for at most two chips whose control pin sits on a rail with a polarity that its name leaves open.

`Finding.proof` says what a finding rests on: `code` (a check, ERC or DRC found it, or agrees with the model on the same pins), `datasheet` (a quote that code found again on the cited page), or `model` (only a model says so, whatever its confidence). A repair of a `model` finding is never applied without the user's own approval of that repair. `--yes` does not count; the attempt ends as `needs_human`. People are shown the words "Only the model says so".

A `datasheet` finding has a quote on the cited page, but nobody has checked that the quote supports the claim. With `--yes` its repair needs one confirmation by a second model call right before it, again with an accepted quote; otherwise it ends as `needs_human` too. When the user approves repairs, the question shows quote and page. A check run makes no second call for any claim.

`Run.faults` groups finding ids that describe one fault, worst first. Counts shown to people use groups, not raw findings.

## Builds

`Build.best` is the id of the winning candidate, or null if none is legal. Every other candidate carries `lost_because`. A candidate's `legal` covers our own checks only. `Build.status` is `passed` when the best board is legal, fully routed and accepted by KiCad DRC after export; `failed` when no board gets that far, with the causes in `reasons`; `error` when the build stopped early, for example on budget. Without KiCad, a legal board still ends as `failed` with that reason and `kicad_checked: false`. A pass does not prove that the circuit does what the description asked.

Resume starts the build again with the same seed and reuses the model replies already paid for. Events are `run_started`, `author`, `log` and `run_finished`; `author` data is one event from `src/freppy/author/EVENTS.md`, whose own `seq` is separate from the outer one. Text in those events is untrusted.

### Board edge and layers

`outline` and `layers` in `BuildConfig` and `ChatConfig` are the user's choice and win over the description; a conflict becomes an `author.assumption` finding that names both. `null` leaves them to the description. If that says nothing either, the edge is `fit` and a fab board has two layers.

- `fit`: a rectangle with rounded corners, `margin` mm away from the outermost courtyard, pad or track on every side. A connector that opens sideways keeps its place at the edge.
- `rect` (`width`, `height`, `corner`), `circle` (`width` is the diameter) and `polygon` (`points`, y down, in order) are kept exactly. A polygon that crosses itself is refused with 422. If the parts do not fit, the build ends as `failed` with that reason; the edge is never changed silently.
- `layers: 1` puts all copper on one side, without vias. Crossings that cannot be routed become wire links, which are parts of the design and are counted in the report. `layers: 4` uses the inner layers as a ground plane and a supply plane.
- A layer count that the maker does not offer is refused with 422. `jlcpcb-2layer` with 4 layers uses the rules of `jlcpcb-4layer`.

`relayout` places and routes the circuit of a finished build again with another edge, layer count or machine. It makes no model call and costs nothing. Fields left out keep the value of the parent build. The answer is 409 if the parent has no saved circuit, as with builds from before this feature.

`stop` ends the search, then ranks what was found and runs KiCad DRC as usual, so the build can still pass. `cancel` ends everything and keeps no candidate designs.

`GET /api/runs/{id}/design` and `GET /api/builds/{id}/candidates/{candidate_id}/design` leave zone fills out: every zone has `filled: {}`, which does not mean the zone is empty. Add `?fills=true` to get them; the reply can be 20 MB or more. No other endpoint or event contains fills.

`POST /api/designs` accepts relative file names such as `sheets/power.kicad_sch`, up to 8 levels deep. One bad name refuses the whole upload.

While a build runs, `Build.candidates` lists candidates in the order they finish. Designs can be read while the build runs. Every candidate that led is kept, plus the best 50 others; the rest answer 404, so a design that was available can disappear later. `Build.best` can differ from `ranking.best` in the author events, because KiCad DRC may reject the first choice.

Uploads may hold KiCad schematics, boards, projects, rules, symbols, footprints and library tables, plus `.circuit.json`. `dropped` lists the libraries left out of a table because they point outside the upload. That text is untrusted.

`Run.not_checked` lists what no datasheet covered, most important first, with the file to add. That text is untrusted.

A run with an unverified claim of error severity ends as `failed`, and `Run.error` says how many there are.

By default a run reads datasheets only for parts that a claim or an open check names; `RunConfig.deep` reads them for every chip. `Run.unchecked_parts` holds the refs of parts without datasheet facts, for any reason, without passives, connectors and mechanical parts. The headline count is its length. `Run.results` gives usage, seconds and finding ids per stage; a finding that appears, changes or goes away only because of a datasheet counts for `facts`.

## Chats

A chat is a conversation with an agent that can only use freppy's own actions: list and open designs, check a design, build a board from a description, build again with a change, lay a built circuit out again with another edge or layer count, look up a finding, part or net, and show something in the side panel. It has no shell, no file access and no network. The page is chat first; runs and builds are what the agent starts and the side panel shows.

- Items are appended in order. `action` items are sent again as they progress; a check has `run_id` and a build has `build_id`, whose own event streams carry the detail.
- `ask` is a question to the user, with `options` as buttons. An answer is a normal message.
- Repairs are approved only by the user, through `/api/runs/{id}/approvals/{finding_id}`. The agent cannot approve, and a typed "yes" does not approve either.
- `Pointed` is what the user chose on the board: `{source: Source, refs, nets, pin?}`, at most 500 parts and 50 nets; `pin` belongs to the one part in `refs`. Words like "this" in the message mean it, its board becomes the active one, and the model gets the facts about it. The `user` item keeps it as its only target; that target does not move the panel.
- While a check or a build runs, a message is answered beside it, one at a time. Actions that only look things up or write files of their own work; a second job, an edit of the board or a finish is refused by code, with what is running. The model gets the progress as facts, without a time that is left. The first `say`, `ask` or `error` after such a message is its whole answer; the result of the job follows as its own item. A tenth of what is left of the money, calls and tokens (at most 0.25 dollars, 10 calls, 200000 tokens) is kept for the chat when a job starts, and answers stop when it is used up.
- A call that is refused before it runs is kept in `refused.jsonl` beside the chat's events, with name, arguments and reason; it is no item. After a call in a wrong form the model gets the right form and at least one more step, if steps are left.
- Parts and nets that a message names come with their facts in the model's state (`user_names`), read by code at each step: the first three in full, 30 more in short. They are taken from the board the chat works on, or from the one pointed at if a running job keeps another one active.
- `Chat.status` is `waiting` when a repair needs an approval or an `ask` needs an answer.
- `targets` are links into the side panel. The newest `action` or `say` item with targets decides what the panel shows, unless the user has pinned a tab.
- A target with `design_path` and no `run_id` shows a design that was never checked.
- A check that the user asked for without repairs runs with `RunConfig.repair` false.
- What an existing run or build cost before the chat began does not count towards `Chat.usage` or its budget.
- Budget: `ChatConfig.max_cost_usd` covers the whole chat. What is left caps each check and build.

## Fields

The FRep view shows the board as the functions that freppy calculates with, not as a drawing. A design is named by `design_path`, by `run_id` with optional `version`, or by `build_id` with `candidate_id`; `machine` is optional and sets `min_gap`. `px` is the width of the grid, at most 1600, default 900.

- The picture is the main view, in the colours of the first freppy: board black, outside white, copper tan (125, 90, 60), copper of the far side darker, holes blue. It holds no text; the page adds part names and values in green and pin names in red, because text has to stay readable at every zoom. `box` is in millimetres: each zoom level is calculated anew from the functions, so edges stay sharp. `fills` is false by default.
- The distance grid is an overlay that the user switches on.
- `distance` is the distance to the nearest copper of the layer, `nearest` is that copper's net, and `other` is the distance to the nearest copper of any other net. Between two nets the gap at a point is at most `distance + other`, so the page can mark every place narrower than a chosen value without asking the server again.
- Saved zone fills contain slits of zero width. They are closed before sampling, so that they do not show up as edges.

## Features

A feature is an add-on in its own folder. Nothing else has to be edited to add one.

- Python: `src/freppy/features/<name>/__init__.py` (or `<name>.py`) with `feature = Feature(name, title, about, router, commands, actions)`. Imports of other freppy modules belong inside the callables or in submodules, so that loading stays fast and free of cycles.
- `router(engine) -> APIRouter`: served under `/api/x/<name>`, no prefix of its own. `GET /api/x` lists `{features: [{name, title, about}], broken: {name: reason}}`.
- `commands(app)`: adds typer commands. `actions() -> dict[str, Action]`: actions for the chat agent; `job=True` if one starts long work, `free=True` if it costs nothing. A built-in action cannot be replaced.
- `Source` and `load_source(engine, source)` name and load one design: `design_path`, or `run_id` with `version`, or `build_id` with `candidate_id`. As a query: `Annotated[Source, Query()]`.
- `engine.builds.adopt(build_id, candidate) -> Build`: stores a ready, finished board as a new version of a build. KiCad DRC decides whether it passes; no search and no model call.
- Files that a feature makes go to `<workspace>/.freppy/<name>/`. Source designs are never changed.
- Page: `gui/src/features/<name>/index.tsx` exports `feature: Feature` (`registry.ts`) with `Tab` (a tab of the side panel, for one design), `Page` (a page of its own at `#/x/<name>`, linked in the sidebar), or both. Styles in the same folder, colours only from the variables in `style.css`. `features/api.ts` has the fetch helpers.
- `Target.tab` may be `x-<name>`, so the chat agent can open a feature's tab.
- Installed packages can add features with an entry point in the group `freppy.features`. Code is never loaded from a workspace, because its files are untrusted.
- A feature that fails to load is left out, and listed under `broken`; freppy goes on without it.

## Models

- `RunConfig`, `BuildConfig` and `ChatConfig` have `worker` (`claude-cli`, `codex-cli` or `http:<name>`), `model`, `max_calls`, `max_tokens` (both `int | null`) and `jobs: {review | facts | verify | build | chat: {worker, model}}`. Fields that are left out come from the user's settings.
- `Usage.unpriced`: how many of `calls` have no known price. If it is not 0, `cost_usd` is only the known part and must not be shown as the full cost. If a price is unknown and neither limit is set, work stops at 200 calls or 2,000,000 tokens.

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/x/workers` | `?fresh=true` asks every program again, `?waiting=true` only those that are not ready | `{workers, settings, shipped, presets, programs}`; contacts no address. Each worker has `state`, the words that the page shows; `programs` has the install and sign-in commands, the commands for another account, notes and terms of each program |
| GET | `/api/x/workers/account` | `?worker=` | `{account}`: what the program itself reports about its account or plan, or an empty text; never saved or logged |
| POST | `/api/x/workers/check` | `{worker, address}` | the worker's state; asks the address, which must equal the saved one |
| GET | `/api/x/workers/kicad` | | `{state, version, path, problem}` of KiCad on this computer |
| GET | `/api/x/workers/signin` | | `{worker, running, problem, address}` of the last sign-in; `address` is the maker's own sign-in page, only while it is open and only for `codex-cli` |
| POST | `/api/x/workers/signin` | `{worker}` | starts the program's own sign-in command if nobody is signed in; 409 if another one is open. Of its output only `address` is used |
| POST | `/api/x/workers/signin/cancel` | | like GET; stops it |
| POST | `/api/x/workers/settings` | `{default, jobs, endpoints, max_calls, max_tokens, antigravity, revision}` | like GET; replaces all settings. `antigravity` is the user's consent to use `agy`. `revision` is the one from GET; 409 if the settings changed since. `key_env` is the name of a variable, never a key |
| GET | `/api/x/workers/rules` | | the active rules of `freppy.toml`, their source, and what was ignored |
| GET | `/api/x/watch` | | the states of all watched designs; `gone` is true if the file is no longer there |
