# Author events

`build(..., on_event=fn)` calls the plain function `fn(dict)` on the event loop thread, in order, never from another thread. Every event has `type`, `seq` (1, 2, 3, ...) and `t` (seconds since the build began). A listener that raises is logged and ignored.

All values are JSON-ready. Text that came from the model or a library (`title`, `value`, `errors`, ...) is untrusted: escape it before showing it.

| type | fields | when |
|---|---|---|
| `build_started` | `machine` (as asked for), `candidates`, `seed` | once, first |
| `step_started` | `step`: `spec`, `parts`, `netlist`, `facts`, `layout` or `search`; `round` for the last two; `count` for `search` | a step begins; the next `step_started` or `build_finished` ends it. `facts` runs inside `netlist` and ends with the `facts` event |
| `model_started` | `step` | a model call begins; `step` can also be `refute`. Calls of step `facts` overlap |
| `model_finished` | `step`, `seconds`, `usage` (`Usage`), `error` or null | a model call ends |
| `retry` | `step`, `attempt`, `errors: [str]` | a reply was rejected; the errors go back to the model |
| `requirements` | `title`, `requirements`, `assumptions`, `questions`, `impossible`, `placement` (demands about where parts sit), `functional` (placement assumed from what the board does), `width`, `height` (0 = free), `size_is` (`exact` or `at most`), `pours` (`wanted`, `not wanted` or `unstated`) | the description was read |
| `board` | `outline` (`Outline`), `layers`, `machine` (the rules used, which can be another profile of the same maker), `width`, `height` (0 = free), `size_limit` (they are an upper limit) | the edge and layer count are settled |
| `parts` | `parts: [{ref, value, role, footprint, pads, warnings}]` | library parts were chosen |
| `facts` | `parts: [{ref, mpn, source, pins, limits, requirements}]` (the last three are counts), `missing: [str]` | datasheets of the chosen chips were read; again when parts change |
| `netlist` | `attempt`, `parts: [{ref, value, footprint, pins: {number: name}}]`, `nets: {name: [pin]}`, `not_connected: [pin]` | every pin name was resolved |
| `review` | `attempt`, `findings: [Finding]`, `dropped` | circuit checks and the independent reviewer ran; `dropped` counts objections that named nothing real |
| `ideas` | `ideas: [{name, rationale, rules, width, height}]` | layouts to explore; `baseline` is made without the model |
| `assumptions` | `changed: [str]`, `assumptions: [str]` (the whole list as it now stands) | the finished circuit differs from an assumption of the first step; left out if none does |
| `layout_fallback` | `reason` | the layout call failed, so only `baseline` is used |
| `candidate` | see below | a variant was placed, routed and checked |
| `generation` | `generation`, `tried`, `left`, `legal`, `best` (id or null), `score` | a batch of the search ended |
| `search_finished` | `reason`, `tried`, `legal` | the search ended |
| `repair` | `round`, `failures: [str]` | nothing was legal; the failures go into the next layout request, if a round is left |
| `ranking` | `best` (id or null), `candidates: [{id, legal, score, lost_because}]`, best first | the final order of every candidate tried |
| `build_finished` | `legal`, `best`, `score`, `reasons: [str]`, `usage` | once, last, unless cancelled |
| `build_cancelled` | `usage` | last, when the task was cancelled |

`search_finished.reason`: `legal` (first legal board, when `candidates=1`), `count` (all tried), `levelled` (the best score stopped rising), `stuck` (nothing legal and no longer getting closer), `no room` (the parts do not fit the size asked for; `author.no-room` names one that works), `crashed` (every candidate hit an internal error), `stopped` (the `stop` callback, which is also asked before each model call).

## `candidate`

```json
{"type": "candidate", "id": "c0007", "parent": "c0002", "generation": 0, "note": "left header", "step": "done",
 "variant": {"idea": 0, "seed": 81, "slack": 1.0, "spacing": 0.25, "width": 30, "height": 20,
             "rotations": {"R1": 90}, "bottom": ["C1"]},
 "legal": true, "score": 63.2,
 "metrics": {"wire_mm": 36.1, "vias": 0, "area_mm2": 600, "slack": 1, "decoupling_mm": 2.4, "unrouted": 0},
 "lost_because": "", "errors": [], "leads": true}
```

- Ids restart as `r1c0000` in a repair round. `parent` is null for a first-generation layout.
- `step` is how far it got: `program`, `place`, `route`, `check`, or `done` for a legal board.
- `lost_because` is one plain sentence. It is set at once for an illegal candidate. A legal one gets its reason in `ranking`, when the winner is known; the winner's stays empty.
- `leads` is true when this candidate beats every earlier one. It can be overtaken: `ranking.best` names the winner.
- `note` is the name of the layout idea, plus any machine limit the maker does not publish.
- The design is never in an event. Take it from `on_candidate`, or from the list that `build` returns, which holds every candidate by the same id.
- Candidates of one batch arrive in the order they finish, which can differ between runs. Ids, scores and the returned list do not.
- `metrics` describe the routed board before the ground pour, so vias that only join ground areas are not counted. `tab_copper` (0 to 1) is there only when a chip needs copper on its tab: the share it got.
- An illegal candidate has `score: null`. If placement failed, `metrics` holds only `placement_off_mm`.
- `legal` here covers geometry and code checks. If the reviewer's objections still stand, or a placement demand could not be applied, the returned candidates are illegal even though these events said legal; `ranking` and `build_finished` are the final word.

## `relayout`

The same events, without `requirements`, `parts`, `facts`, `netlist`, `review` and every `model_*` event: `build_started`, `board`, `step_started` (`layout`), `ideas`, then the search. `usage` is all zeros.

## `on_plan`

`build(..., on_plan=fn)` calls the plain function `fn(dict)` with the JSON that `relayout` needs, just after the `ideas` event, and again if a repair round makes new ideas: keep the last one. It holds the circuit with its footprints and datasheet facts, the layout ideas with the placement demands in them, the findings to carry along, the edge and the layer count. `relayout` reads it as untrusted and raises `ValueError` when it is not such a plan.

## `on_candidate`

`build(..., on_candidate=fn)` calls the plain function `fn(Candidate)` with the full candidate, design included, just before its `candidate` event, on the same thread and in the same order. If it raises, that is logged and ignored.

- It is called directly, so it holds up the event loop: keep it short, and hand slow work such as disk writes to a queue or thread.
- Treat the object as read-only. It is the one the search ranks and `build` returns.
- Its zones are unfilled. Before `ranking`, KiCad fills the areas of the best board and every check runs again. If that fails, the board becomes illegal and the next best is tried.
- It is not final. `ranking` can still set `lost_because` and make the candidate illegal, and those changes appear on this same object.
- `design` is null when the variant failed before anything was placed. Id `none`, returned when a build stops early, has no event and no call.

## Score

0 to 100, higher is better, legal boards only: `100 * sum(weight * term)`, each term in 0..1 except `tabs`.

| term | weight | value |
|---|---|---|
| wire | 0.30 | `c / (c + track_mm / 8)`, `c` = pin-to-pin links the netlist needs |
| vias | 0.15 | `c / (c + 2 * vias)` |
| area | 0.20 | `min(1, 2 * courtyard_area / board_area)` |
| slack | 0.15 | smallest ratio of drawn size to machine limit, minus 1, held to 0..1; covers gaps between parts and tracks, tracks and vias to the board edge, and track width. A limit the maker does not publish is left out |
| tabs | 0.10 | `tab_copper - 1`, so 0 or a loss of up to 10 points; 0 when no tab needs copper |
| decoupling | 0.20 | `2 / (2 + mm)`, `mm` = mean centre distance from each supply pin to the nearest capacitor pad on its net; 1 when there is none |

The score compares boards made from one description. It says nothing about whether the circuit is right.
