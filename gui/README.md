# freppy GUI

A local chat workspace over `docs/API.md`: React, TypeScript and Vite. `freppy gui <workspace>` serves `gui/dist`, so run `npm run build` after every change.

## Run and build

| Command | Use |
|---|---|
| `npm install` | first setup |
| `npm run build` | type check and build `dist` |
| `npm run dev` | dev server on a real backend; start that with `uv run freppy gui <workspace> --port 8000 --dev-origin http://localhost:5173` |
| `npm run mock` | dev server with example chats and no backend; options in the query string: `?speed=6`, `?empty`, `?bench` |

`npm run build` also writes `dist/licences.txt`, the licences of the fonts and libraries in the page, from the installed packages (`scripts/licences.mjs`). It stops if one has no licence file.

`uv build --wheel` packs `dist` into the wheel as `freppy/page`. If `dist` is missing or older than its sources, `hatch_build.py` builds it first with npm; without npm there is no wheel. A checkout always serves `gui/dist`.

## Web demo

`npm run build:demo` makes `dist-demo`: the same page for a web server that has only files, with finished boards to click through. `.github/workflows/web.yml` puts it on GitHub Pages after each push to `main` that changes `gui`.

| Command | Use |
|---|---|
| `npm run record:demo` | record the answers again, after a change of the page or of the API; needs uv, KiCad and Google Chrome, takes several minutes, and writes `demo/data` |
| `npm run build:demo` | build `dist-demo` from the recorded answers |
| `npm run demo` | open every view of the built demo in three widths, under `/freppy/`; fails on console errors, failed requests and requests to other hosts. Screenshots are in `shots/demo` |

- `demo/boards` is the workspace that is recorded: three builds, one chat and the check of `freppy demo`, whose model replies are scripted.
- `src/demo` answers `fetch` and `EventSource` from `demo/data`. What was not recorded gets the note "This needs freppy on your computer." The normal build contains none of it.
- The recorder runs in `/tmp/freppy-demo`, where no model program is found, and stops if an answer holds a path, an email address or a key. `tests/demo-data.test.mjs` checks the files again.
- Pictures have 256 colours, and the distance view has a coarser grid (520 points wide) than the real page (1600). Distances are recorded only for the best layout of each build, and other machines and tools in Make only for the fan controller.
- `Finish` is not recorded.

## Layout

- `src/screens/Workspace.tsx`: chat list, conversation and side panel. `#/run/<id>` and `#/build/<id>` open one job that no chat started; the first message there starts a chat about it.
- `src/ui/cards.tsx`: checks, repairs, builds and questions in the conversation.
- `src/ui/Panel.tsx`: the tabs Board, FRep, Circuit, Findings, Layouts, Report and Steps, and those of the features. `src/lib/tabs.ts` orders them; what does not fit is under More.
- `src/screens/Start.tsx`: message box, first questions, pictures of boards and builds. `#/design/<path>` opens a board without a chat.
- `src/ui/kit.tsx`: shared pieces, documented in `docs/features/kit.md`; `#/kit` in the mock build shows them.
- `src/lib/commands.ts` and `src/ui/Palette.tsx`: the command palette. `src/lib/selection.ts`: the part or net chosen in all tabs.
- `src/ui/NowBar.tsx`: the running step, time, cost and Stop, always above the message box. `src/lib/attention.ts`: title and icon of the browser tab.
- `src/ui/FrepView.tsx`: the picture from `/api/fields/picture` with our names on it, the board as code, distances and gaps. It shares zoom and pan with the Board tab.
- `src/lib/edge.ts`: the board edge being edited: shapes, dragging, what lies outside. `src/ui/EdgeEditor.tsx` is its bar, `src/ui/EdgeLayer.tsx` its handles.
- `src/lib`: state and logic without React where possible. `src/style.css`: both themes.

Shortcuts: Cmd/Ctrl+K go to or do, `?` all keys, Cmd/Ctrl+Shift+O new chat, Cmd/Ctrl+B sidebar, Cmd/Ctrl+J panel, `/` filter findings.

## Test

The scripts use an installed Google Chrome. `SHOTS_DIR` sets the screenshot folder.

| Command | Use |
|---|---|
| `npm test` | unit tests in `tests/` |
| `npm run build:mock && npm run shots` | screenshots in both themes; fails on console errors or sideways scroll |
| `npm run build:mock && npm run flow` | clicks through the workspace on example data |
| `npm run live -- http://127.0.0.1:<port>/` | a chat on `uv run python -m freppy.chat.demo --port <port>` |
| `uv run python gui/scripts/serve-chat.py <workspace> <port>` | server with scripted replies for checks and builds, no model |
| `npm run live-build -- http://127.0.0.1:<port>/` | a build on `uv run python gui/scripts/serve-build.py <empty folder> <port>`, started from the repository root |

## Keep

- Show design, datasheet and model text as text, never as HTML.
- Never state more than was checked. The result line uses the words of `src/freppy/engine/report.py`. Change them together.
- The saved record wins over events that it already holds.
- Use only the colour variables of `src/style.css`. The accent marks actions and the edge being edited, red marks errors and always has a mark beside it, yellow marks the selection. Pictures of copper have their own colours.
- A new pipeline stage needs an entry in `STAGES` and `STAGE_LABEL`.

## Not tested

- A chat, check or build with a real model, seen through the GUI.
- A dropped folder, and filled copper on a very large board.
