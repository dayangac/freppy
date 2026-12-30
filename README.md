# freppy

**Describe a circuit board and get one that KiCad has checked, or have the mistakes found in a board you already have.**

freppy runs on your own computer, in your browser. Write what a board should do, and it plans the circuit, picks the parts, places them and routes the tracks. Or give it a KiCad board: it looks for mistakes, tries repairs on a copy and checks again. It knows the limits of the machine that will make the board, a board house or a small mill at home. Your own files are never changed.

![A chat on the left with a finished build, and the copper of the board on the right](docs/pictures/build.jpg)

*A USB-C fan controller with 19 parts, built from a description in under two minutes for $0.32. It passes KiCad's rule check. Nobody has made it yet, and freppy says so.*

## Install and start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which also fetches Python 3.12 or newer. To install from this repository you also need [git](https://git-scm.com/downloads) and [Node.js](https://nodejs.org) 20.19 or newer.

```
uv tool install git+https://github.com/dayangac/freppy
mkdir boards
freppy gui boards
```

The page opens in your browser. `boards` is the folder for your designs; any folder will do. Ctrl-C in the terminal stops freppy.

- **With a wheel file** you need neither git nor Node.js: write the path of the file after `uv tool install`.
- **If the terminal does not find `freppy`**, run `uv tool update-shell` and open a new terminal.

Two more things make it complete. freppy starts without them and says what is missing.

- **[KiCad 9](https://www.kicad.org/download/)**, free, to read schematics, check boards and write order files.
- **A model**, for chat, new boards and the search for circuit mistakes. The page "[Integrations](docs/features/integrations.md)" shows which ones are ready:
  - **Claude Code**, signed in with your own account. This is the usual one.
  - **ChatGPT account**, through the Codex CLI.
  - **Antigravity**, through its program `agy`: switched off for now, because Google's terms may not allow this use.
  - **A model on your own computer**, for example with Ollama. This is a trial.

The program of the model does the sign-in. freppy can start it for you, but never asks for a password or a key. The makers have rules for using your account through other programs; [this page](docs/features/integrations.md#terms-of-the-makers) sums them up.

## Three things to try

1. **The demo.** `freppy demo` shows a check from start to end. The answers in it are scripted. It needs no KiCad and no model, and costs nothing.
2. **Your own board.** Drop a KiCad project on the page and open it. Look around, move a part in the tab Edit, or make files in the tab Order. All of that is free. "Check this board" also asks the model, and that costs money.
3. **A new board.** Write "Build a 5 V status light with an ATtiny412, under 40 x 30 mm". You first get a plan with the likely cost. Nothing is built until you press "Build this".

## What costs money

freppy is free. Only calls to a model cost money, or use up what your account with its company includes.

| Free | Asks the model |
|---|---|
| The demo, looking at boards, the free checks (`freppy ci`, `freppy watch`) | Chat |
| Editing, finishing routes, swapping parts, laying out a built board again | A plan: usually $0.03 to $0.07 |
| Order files, files for a mill, schematics, comparing versions | A build: $0.07 to $0.93 for a finished board in our tests |
| Bring-up sheet, plug check, firmware check | A full check: $0.30 on average for 15 test boards, with an older version |

These prices were measured with `claude-sonnet-5-5`. Other models differ. Each chat, check and build has a limit, $5 unless you change it. A call that is already running can go a little over it.

## How it works

```mermaid
flowchart TD
  A[Your description] --> B[Plan, you agree or change it]
  B --> C[Parts and circuit]
  C --> D[Many layouts are tried]
  K[Your KiCad board] --> E
  D --> E[Checks by code]
  E --> F[Checks by the model]
  F -- mistake found --> R[Repair on a copy]
  R --> E
  F --> G[KiCad's rule check]
  G --> H[Files to order or to mill]
```

The diagram is simplified: in a check of your own board, KiCad's rules run first and again after a repair.

- **The model proposes, code decides.** The model suggests parts, connections and repairs. Code measures the result, and the model can never declare its own work a success.
- **Many layouts.** One circuit can be laid out in many ways. Your computer tries them without asking the model again, and only a layout that keeps all rules can win.
- **KiCad has the last word.** A built board passes only if KiCad's own rule check finds no error in it.
- **A finding needs evidence.** It names the parts and pins, and the datasheet page if there is one. If only the model says so, freppy tells you.

### Copper as distances

freppy describes copper as functions, which is called FRep (functional representation). For any point, the function of a pad says how far away the pad is: more than zero outside, zero on the edge, less than zero inside. A picture of a board has pixels, so a gap measured in it is only as good as the pixels. The distance between two pads or tracks is calculated from their shapes, so it needs no grid and the gap is exact. The same idea helps on a mill: the path of the tool is the line at a fixed distance from the copper. More in [docs/FREP.md](docs/FREP.md).

## Features

**Build**

- [Plan](docs/features/plan.md): see what will be built, what is assumed and what it may cost, before anything is built.
- [Ready circuit blocks](docs/features/blocks.md): use a finished piece of circuit, such as a 3.3 V supply, instead of a new design.
- [Why it failed](docs/features/why.md): learn why a layout did not work out, and which changes help.
- [Schematic](docs/features/schematic.md): get a drawn KiCad schematic for a board that has none.

![A schematic that freppy drew for the fan controller](docs/pictures/schematic.jpg)

**Check and repair**

- [Finish](docs/features/finish.md): have the missing tracks of a half-done board laid, on a copy.
- [Does it fit?](docs/features/mate.md): compare a connector with the thing that plugs into it.
- [Firmware](docs/features/firmware.md): see whether your code uses the pins that the board has.
- [Bring-up](docs/features/bringup.md): get a sheet that says what to measure at the first test, and which number to expect.
- [Watch](docs/features/watch.md): run the free checks each time you save in KiCad.
- [Checks in a pull request](docs/features/ci.md): let a build server run the free checks.

**Change**

- [Edit](docs/features/edit.md): drag a part, and only the tracks it touches are routed again.
- [Point and ask](docs/features/point.md): click on something and ask about it, without knowing its name.
- [Swap a part](docs/features/swap.md): see whether the part you have can replace the one on the board.
- [Changes](docs/features/diff.md): see what differs between two versions of a board.

**Make and order**

- [Order](docs/features/order.md): get the files a board house needs, read back and compared with your board.
- [Make](docs/features/make.md): get the files to mill or laser a board at home, with a check of what the tool cannot cut and how flat the board must lie.
- [Convert parts](docs/features/convert.md): turn a footprint into another format, and have the copper compared.

![The tool paths for a small mill, and what the check says about them](docs/pictures/mill.jpg)

**Use it your way**

- [Integrations](docs/features/integrations.md): connect your accounts, models on your own computer, and KiCad.
- [Models and project rules](docs/features/workers.md): choose the model for each job, set limits, and give a project its own rules.
- **In the terminal:** nearly everything on the page is also a command. `freppy --help` lists them.

## What is proven

All of this was measured on a computer. No number in this table comes from a board that was made. "By hand" means that circuit and copper were read and compared with the description, not only tested by code.

| What | Result | How it was measured |
|---|---|---|
| New boards from a description | 6 tried: 5 without a KiCad error. By hand, 3 met every criterion, and a fourth lacked only the marks at its terminal | One build each, with criteria fixed before. Five were built again after repairs, and [two came out worse](docs/AUTHOR.md#measured) |
| Finding mistakes | 16 of 19 known mistakes; the same model alone found 12 | On boards that were also used to tune freppy, mostly one run each, so expect less on yours ([more](docs/REVIEW.md#cost-and-results)) |
| Distances | Each gap found by both freppy and KiCad agrees within 0.002 mm | 18 boards of one designer, with parts moved at random to cause faults ([more](docs/FREP.md)) |
| Finishing a board | 57 of 57 runs on freppy's own boards, 17 of 21 on boards made by people | One in five track pieces removed, then KiCad's rule check before and after ([more](docs/features/finish.md#what-is-proven)) |
| Editing by hand | No error missed in 496 checks on 28 boards | KiCad judged the boards during random edits, after earlier misses were repaired ([more](docs/features/edit.md#proof)) |
| Converting parts | 715 of 715 the same to within 0.002 mm | Footprints picked at random from KiCad's libraries, written by freppy and read back by KiCad ([more](docs/features/convert.md#proof)) |
| Order files | Copper, holes, parts list and placement right on 34 of 34 boards, the outline on 33 | A second reader in freppy, which shares no code with KiCad, compared the files with the board ([more](docs/features/order.md#files-read-back)) |
| Pictures for a mill | 14 of 16 boards right to within one pixel at the edges; the other two have text in copper | Compared with KiCad's own export ([more](docs/features/make.md#what-is-proven)) |

Two hopes did not come true so far. Describing true part shapes did not place parts better than plain boxes ([test](docs/PLAN.md)). And it is not shown that ready blocks make better boards ([test](docs/features/blocks.md#result)).

## A real board

![On the left the copper that freppy drew, on the right the same board milled and soldered](docs/pictures/hall-design-and-board.jpg)

**The first version of freppy designed this Hall effect sensor board.** A model wrote the board as code for `pcb.py` ([hall.py](legacy/examples/hall.py)), and freppy turned it into the pictures for the mill. The author made it at Fab Academy 2026: toolpaths in mods, milled, soldered by hand. It passed the multimeter test. One thing on the drawing was wrong: the Tx and Rx labels of the connector do not fit this board.

![The board in front of a laptop during the code test](docs/pictures/hall-test.gif)

freppy has been rebuilt since then. **No board from the present version has been made yet.** If you make one, please [tell us](https://github.com/dayangac/freppy/issues) how it went, also if it failed.

The other boards from that course were designed by hand in KiCad, without freppy. They show the kind of board it is meant for.

| ![Two milled copper boards with headers](docs/pictures/milled-boards.jpg) | ![Four handheld devices in printed cases](docs/pictures/devices.jpg) |
|---|---|
| Prototypes of a main board and a breakout, designed by hand and milled | Devices from the same final project |

More pictures and the whole story are on the author's [Fab Academy page](https://fabacademy.org/2026/labs/hisar/students/emre-dayangac/).

## What it cannot do

- **It cannot promise that a circuit works.** A board can pass every check and still be wrong. Read the circuit before you pay for a board.
- **It is not made for** high-speed or radio circuits, or for more than four copper layers.
- **It does not know every part.** If KiCad's library lacks one, the build may stop.
- **It answers differently each time.** The same description can give a good board once and a poor one the next time.
- **It was tried on a Mac only.** Windows and Linux are untested.
  - Windows: Ctrl-C ends a build at once instead of keeping the best board so far. Whether the programs of the models start is not known, nor whether KiCad's parts are found if KiCad was installed for one user only.
  - Linux: KiCad from Flatpak is not found. Filling copper areas needs the `pcbnew` module in the Python of the system.

## Safety

- **Mains voltage needs an expert.** freppy cannot judge whether such a board is safe. No warning does not mean no danger. Lithium cells and parts that get hot need care too.
- **First power-on:** use a supply with a current limit, and measure first. The Bring-up sheet says where.
- **Milling and lasers:** speeds and depths are starting values. Check them for your machine, tool and material, and stay beside the machine. Wear eye protection and keep the dust out of your lungs.
- **Ordering:** freppy never orders, uploads or pays for anything. Look at the files in the board house's own viewer before you pay.

## Where your data goes

- Designs, chats and results stay on your computer, in the folder `.freppy` inside your workspace. The page is open only to your own computer.
- What you write, the circuit, its parts and datasheet text go to the model that you chose, and only when you chat, plan, build or check. With a model on your own computer they stay there.
- A check downloads datasheets from the addresses in your design, so those sites see a visit from you.
- "Open in mods" hands a picture of the board to that website, only when you press it.
- Settings are in `~/.config/freppy`. Passwords and keys are never stored.

## How to help

**Report a wrong finding.** This helps the most. Open an [issue](https://github.com/dayangac/freppy/issues) and say what freppy claimed, what is true and how you know, for example the page in the datasheet. Add the report (`freppy report` and the id of the check) and the smallest design that shows it. Issues are public, so leave out what must stay private. A mistake that freppy missed is just as useful.

**Work on the code.**

```
git clone https://github.com/dayangac/freppy
cd freppy
uv sync
npm --prefix gui ci
npm --prefix gui run build
uv run freppy gui boards
```

Run the tests before you send a change. They call no model and cost nothing.

```
uv run pytest -q -n 4 --dist loadfile
npm --prefix gui test
```

`uv build --wheel` makes one file in `dist` that others can install without Node.js. More: [the plan](docs/PLAN.md), [the interface](docs/API.md), [the page](gui/README.md) and [its shared pieces](docs/features/kit.md).

## Licence and thanks

MIT, copyright 2026 Emre Dayangac, see [LICENSE](LICENSE).

Thanks to

- Neil Gershenfeld and the MIT Center for Bits and Atoms for `pcb.py` and `frep.py`, where the idea of a board as functions comes from. Both files are in `legacy` and keep their own notice; [NOTICE](NOTICE) names what freppy took from them.
- the [mods project](https://modsproject.org), which turns pictures of a board into paths for many machines.
- [KiCad](https://www.kicad.org), which freppy reads, writes and trusts with the last check.

The licences of the fonts and libraries in the page are under Settings, "Open licences".
