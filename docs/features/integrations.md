# Integrations

What freppy works with: programs with your own account, models at an address, and KiCad. Page: **Integrations** in the sidebar, also reached from the model choice of the message box, from **Models**, and from the start page if nothing is connected. Command: `freppy workers` shows the same states.

| Row | Program | State today |
|---|---|---|
| ChatGPT account | Codex CLI, `codex` | can be used |
| Claude Code | `claude` | can be used |
| Antigravity | `agy` | switched off, see below |
| Models at an address | Ollama, LM Studio, vLLM, others | see [Models](workers.md) |
| KiCad | `kicad-cli` | only looked at; its settings are never changed |

## States

| State | Meaning | What to do |
|---|---|---|
| Not installed | the program is not on PATH | follow the install page of its maker; freppy installs nothing |
| Not signed in | the program says so | press Sign in, or run the command that is shown |
| Too old | it lacks an option without which freppy would not call it safely | update it |
| Does not answer | it did not tell its version or its sign-in state | start it once in a terminal |
| Connected | it is ready | choose a model, then "Use for all jobs" |
| Switched off | freppy does not use it | the row says why |

"Use for all jobs" also replaces the models of single jobs. The row says so before you press it.

## Sign in

- The button starts one fixed command: `codex login` or `claude auth login`. No text from the page gets into it.
- The program opens its maker's page in your browser. freppy throws away what the program prints, and never asks for, reads or stores a password, key or code.
- It starts only after a click on freppy's own page, only if the program says that nobody is signed in, and one at a time. It ends after 5 minutes or with Cancel, and then freppy checks again.
- Tested with stand-in programs only. If no page opens, use the command in a terminal.

## Terms of the makers

Read on 2026-12-30. This is our reading, not legal advice.

- **OpenAI**: `codex exec` is meant for scripts and uses the saved sign-in. An API key is advised for automation. We found no rule about other programs that call it on your own computer. [Non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode)
- **Anthropic**: you may sign in to the unchanged program with your own plan, and its use by other programs counts against the limits of your plan. Developers may not offer the Claude.ai sign-in in their own applications or send requests through the plans of their users; they should use API keys. Whoever passes freppy on to others should ask Anthropic first. [Legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), [use with a plan](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan)
- **Google**: headless use and calls as a tool of another agent are allowed. Use "as a raw model proxy for an external agent loop or inference backend" is not, and can suspend the account. [Terms](https://antigravity.google/terms), [FAQ](https://antigravity.google/docs/faq/)

## Why Antigravity is switched off

freppy runs its own agent and wants plain answers from a model without tools. Google's terms do not define "raw model proxy" and do not name this case, but it is close enough to put a user's account at risk. Until Google says that it is allowed, freppy has no worker for it, does not start `agy`, and refuses `agy-cli` as a model.

Its documentation also leaves these gaps. None of this was tried with a real call:

- Can be stopped for one call: commands, files, web and MCP tools, with deny rules in `--settings`; slash commands and skills typed in a prompt.
- No documented way to stop for one call: hooks, MCP servers, plugins, memory and instructions that you set up for all projects. They live in its home folder. With an empty home folder it is no longer signed in.
- Starting it, even for a list of models, can make it update itself.
