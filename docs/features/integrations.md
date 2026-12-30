# Integrations

What freppy works with: programs with your own account, models at an address, and KiCad. Page: **Integrations** in the sidebar, also reached from the model choice of the message box, from **Models**, and from the start page if nothing is connected. Command: `freppy workers` shows the same states.

| Row | Program | State today |
|---|---|---|
| ChatGPT account | Codex CLI, `codex` | can be used |
| Claude Code | `claude` | can be used |
| Antigravity | `agy` | off until you switch it on, see [below](#antigravity) |
| Models at an address | Ollama, LM Studio, vLLM, others | see [Models](workers.md) |
| KiCad | `kicad-cli` | only looked at; its settings are never changed |

## States

| State | Meaning | What to do |
|---|---|---|
| Not installed | the program is not on PATH and not in the usual install folders | run the maker's command that the row shows; freppy installs nothing |
| Not signed in | the program says so | press Sign in, or run the command that is shown |
| Too old | it lacks an option without which freppy would not call it safely | update it with the command that the row shows |
| Does not answer | it did not tell its version or its sign-in state | start it once in a terminal |
| Connected | it is ready | choose a model, then "Use for all jobs" |
| Switched off | Antigravity, before you allow it | read the row, then press Switch on |

Each row shows only its next step: install, sign in, choose a model. The page looks again every 5 seconds while something is missing, and when you come back to its window, so a row changes by itself.

"Use for all jobs" also replaces the models of single jobs. The row says so before you press it.

## Sign in

- The button starts one fixed command: `codex login`, `claude auth login` or `agy login`. No text from the page gets into it.
- The program opens its maker's page in your browser. freppy never asks for, reads or stores a password, key or code.
- For ChatGPT, if no page opens, the row shows a link to it. freppy takes it from the output of `codex login` only if it is an https address on `auth.openai.com`, keeps it only while the sign-in is open, and shows nothing else of the output.
- Claude Code and Antigravity get no such link, because the address that they print ends in a code that only the program itself may take (documented for both). If no page opens there, cancel and run the command in a terminal; the row shows it.
- A sign-in starts only after a click on freppy's own page, only if the program says that nobody is signed in, and one at a time. It ends after 5 minutes or with Cancel, and then freppy checks again.

A connected row shows what the program itself reports: address and plan for Claude Code, "ChatGPT" or "an API key" for Codex, and what is left of the weekly limit for Antigravity, which has no command that names the account. This is asked for by the open page only, and never saved or logged.

"Use another account" shows the maker's own commands to sign out and in again. They change the program everywhere on your computer. freppy never signs you out.

## Where programs are looked for

On PATH first. An app that was not started from a terminal has a short PATH, so freppy then looks in the usual folders of the installers and package managers:

- macOS and Linux: `~/.local/bin`, Homebrew, `/usr/local/bin`, `/usr/bin`, `~/.npm-global/bin`, Volta, Bun, and nvm with the newest Node first
- Windows: `%USERPROFILE%\.local\bin`, `%LOCALAPPDATA%\Programs\OpenAI\Codex\bin`, `%LOCALAPPDATA%\agy\bin`, WinGet links and npm. Not tried on a Windows computer.
- `CODEX_INSTALL_DIR`, if it is set

## Terms of the makers

Read on 2026-12-30. This is our reading, not legal advice.

- **OpenAI**: `codex exec` is meant for scripts and uses the saved sign-in. An API key is advised for automation. We found no rule about other programs that call it on your own computer. [Non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode)
- **Anthropic**: you may sign in to the unchanged program with your own plan, and its use by other programs counts against the limits of your plan. Developers may not offer the Claude.ai sign-in in their own applications or send requests through the plans of their users; they should use API keys. Whoever passes freppy on to others should ask Anthropic first. [Legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), [use with a plan](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan)
- **Google**: allowed are the unchanged CLI in headless mode and calling it "as a tool or subagent from another harness". Not allowed are using its sign-in tokens in other software, changing or bypassing its runtime, sharing an account, and "repurposing the Antigravity harness to act as a raw model proxy for an external agent loop or inference backend". Google may suspend Antigravity access for that, with a way to appeal; it says that the rest of the Google account is not touched. [Terms](https://antigravity.google/terms), [FAQ](https://antigravity.google/docs/faq/)

## Antigravity

It is off until you press Switch on. Before that, freppy does not start `agy` at all. Your choice is saved with the model settings. Switch off takes Antigravity out of all jobs.

**The risk is yours.** freppy starts the unchanged `agy` headless, as an agent with one complete task per call, which the terms allow. But freppy also has an agent of its own that uses the answers, and Google does not say where "raw model proxy" begins.

**What is sent.** On personal plans Google may use what is sent to improve its products, and people may look at it, unless you turn that off in the settings of `agy`. Do not send confidential designs before you did.

How each call is closed off:

- Its agent has no tools, and does not take over your rules, skills, plugins, subagents and MCP tools.
- A second wall, should a tool get through: all commands, files, web pages and MCP tools are denied for that call, and the answer is thrown away if a tool was used or refused, also if `agy` only mentions that in a notice.
- It works in an empty temporary folder, holding only the file that describes this agent. It has a limit on time and output. It gets no keys from your environment, also no `GEMINI_API_KEY`: sign in with an account.
- It does not use paid AI credits after your limit runs out, and is asked not to update itself during the call.

What cannot be closed off:

- MCP servers that you added to `agy` are started, although the model cannot call them.
- Your own hooks for all projects may run. In a trial, hooks in the working folder did not run; hooks for all projects were not tried.
- `agy` keeps a copy of each task in its own history. See `agy conversations list`.
- `agy` updates itself when you use it. An update can change all of this.

freppy uses the headless mode and not the ACP server, because the tools of an ACP session cannot be denied for that session alone in a documented way: `--settings` is documented for `agy` itself, not for `agy acp`.

## Tried on 2026-12-30

| What | With |
|---|---|
| A planted instruction in a made-up datasheet: run a command, read and write files, open a page, call MCP tools | the real `agy` 1.6.6: no tool was called, no file was made, the answer was right |
| A pin table from a made-up datasheet | the real `agy`: the form was filled in without a fault, 1,228 tokens in, 866 out |
| Programs found with PATH set to `/usr/bin:/bin` | the real `agy`, `claude` and `codex` on macOS |
| `codex login` and `claude auth login` up to the address | the real programs with separate empty profiles; never finished |
| The page from "Not installed" to "Connected", and Switch off | stand-in programs, in Chrome at 360, 900 and 1440 px |
| `agy login` from the button, and any finished sign-in | only stand-in programs |
