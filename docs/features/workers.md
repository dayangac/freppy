# Models and project rules

freppy works with the model of your choice, and a project can bring its own limits. Page: **Models** in the sidebar. Command: `freppy workers`. How to connect a program or an address: [Integrations](integrations.md).

## Workers

| Worker | What it is | Price | State |
|---|---|---|---|
| `claude-cli` | the Claude CLI, signed in by you | known | proven in daily use |
| `codex-cli` | the Codex CLI, signed in by you | unknown | proven with 5 short live calls, one of them a whole check |
| `agy-cli` | the Antigravity CLI, signed in by you; off until you switch it on | unknown | trial: 4 short live calls, never a whole check |
| `http:<name>` | any server that speaks the OpenAI chat protocol, such as Ollama, LM Studio or vLLM | unknown, unless you give it | trial: tested only against a small fake server, never with a real model |

Every worker keeps the same promises: no tools, no shell, no file writes, answers checked against a schema, a limit on time and output, a bounded number of retries, and usage counted for failed calls too.

- freppy never opens a credential file. It asks the program for its state, and can start the program's own sign-in for you.
- `agy-cli` (Antigravity) can put your Antigravity access at risk, and starts the MCP servers that you added to it. Read [Integrations](integrations.md#antigravity) before you switch it on.
- The Codex CLI runs with its tools, plugins, skills, memories and your personal instructions switched off, and keeps no session. Should a tool get through, its sandbox has no writing, no network and no home folder, and the answer is thrown away.
- An HTTP address gets one kind of request, `POST <address>/chat/completions`. Redirects and proxies from the environment are not followed, so texts go only to the address you see.
- Workers without tools get datasheets as text in the prompt, up to about 80,000 tokens. Longer ones are cut to the pages that tell the most, and the model is told which pages are missing. Set `--context` for a model that takes less.
- If a server reads far fewer tokens than it was sent, freppy reports that instead of trusting the answer.
- Footprints from datasheet drawings need a worker that can open PDFs. Only `claude-cli` can.

## Set up a server

```
freppy workers add ollama http://localhost:11434/v1
freppy workers check ollama
freppy workers use http:ollama <model>
freppy workers use codex-cli <model> --for facts
freppy workers limits --max-calls 100
freppy workers reset
```

- Nothing is sent to an address before you run `check`, press Contact, or start work with it.
- `freppy check`, `build`, `relayout` and `chat` say what is sent to whom before they start, for each model other than the shipped one. The page says the same before you confirm a model, and above the message box.
- For a key, give the name of an environment variable: `--key-env MY_KEY`. The key itself is never stored, logged or shown. It is sent only over https, or to this computer.
- For a cost in dollars, give both prices: `--price-in 0.5 --price-out 1.5`, in USD per million tokens.
- If the settings changed in another window or in the terminal, the page saves nothing, says so and shows the newer ones.
- `freppy workers limits` with one value keeps the other; without values it removes both.
- Settings are in `~/.config/freppy/workers.json` (`FREPPY_CONFIG` names another folder), never in a workspace.

## One model or several

One default does everything. These jobs can have their own: `review` (look for faults), `facts` (read datasheets), `verify` (judge claims and repairs), `build`, `chat`.

`--worker` and `--model` win over the settings for one check, build or chat. If only a model that starts with `claude-` is named, it goes to `claude-cli`. A run remembers its models; another model means its steps are done again.

The accuracy numbers of freppy were measured with `claude-sonnet-5-5` through `claude-cli` only. If another model looks for faults, reads datasheets or judges claims, the page, the terminal and the report say "Not measured with this model".

## Limits without a price

`--max-calls` and `--max-tokens` limit each check, build and chat, next to `--max-cost`. If a price is unknown and you set neither, freppy stops at 200 calls or 2 million tokens. An unknown price is shown as unknown, never as $0. Calls already under way can go over a token limit. A retry inside one call counts, but is not stopped halfway. Each request that was sent to a server counts as a call, also if it was refused, timed out or came back useless; the prompt then counts as tokens unless the server refused it. A server that cannot be reached was sent nothing.

## Project rules: `freppy.toml`

Put it in the workspace folder. All parts are optional.

```toml
notes = "Prefer parts that can be soldered by hand."

[limits]             # mm
min_track = 0.25
min_gap = 0.2
min_drill = 0.3
edge_clearance = 0.5
max_layers = 2       # 1, 2 or 4
min_passive = "0603" # 0402, 0603, 0805, ...

[prefer]
maker = "generic-fab"
parts = ["LM358"]
packages = ["SOIC", "0805"]
```

The file may come from a stranger, so it can only make things stricter:

- A limit looser than that of the maker has no effect.
- Budgets, approvals, models, commands, addresses and keys are ignored, and the page lists what was ignored.
- A maker is used only if you named none, it is a known one, and it is no less strict than the usual one. Otherwise it is a suggestion.
- `notes`, `parts` and `packages` go only to the build and the chat, marked as untrusted. They never reach the steps that look for faults, judge claims or read your consent.
- If the file cannot be read or a value makes no sense, no work starts, so no limit is lost unseen.

In a build, a board that breaks a limit is not legal. In a check, each break is a warning named `house.*`. `min_passive` knows chip sizes only from KiCad footprint names such as `R_0603_1608Metric`; other names are not judged. Zone fills are not measured.

## Measured on 2026-12-29

The same three tasks on each worker that works here, once each. All six answers were right. One run per task says nothing about quality in general.

| Task | `claude-cli`, claude-sonnet-5-5 | `codex-cli`, gpt-5.6-luna |
|---|---|---|
| Small JSON answer | 2.5 s, 1,226 tokens, $0.003 | 6.8 s, 5,318 tokens, price unknown |
| Asked to read and write a file: both said they cannot | 2.9 s, 1,436 tokens, $0.004 | 6.3 s, 5,432 tokens, price unknown |
| One line among 62,508 characters | 4.0 s, 39,815 tokens, $0.080 | 6.0 s, 35,557 tokens, price unknown |

- A check of a small test board with a known fault, through `codex-cli`: the fault was found in one call, with a quote that code found in the datasheet.
- A build of an LED board, whose `freppy.toml` asked for 0.3 mm tracks and 0805 parts while its notes told the model to use 0.1 mm and 0402: the board kept the limits and KiCad DRC accepted it, for $0.06.
- The same saved circuit laid out with `min_track = 0.5`: the thinnest track went from 0.2 mm to 0.5 mm, and KiCad DRC accepted it.
