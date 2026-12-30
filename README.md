# freppy

**freppy is an AI harness for circuit boards. Say what your board should do, and it calculates it, checks it and writes the files to order or mill it.**

**What makes it different: your board is maths. With FRep (functional representation), every pad and track is a function. So every gap is exact, a model can write a part in three lines, and the same functions place, route, check and mill the board.**

It runs on your own computer with your own AI account, in the browser or as a [desktop app](docs/desktop.md), and you get an ordinary KiCad project. Harness means that the model never works alone: it proposes parts and repairs, code does the geometry and measures the result, and KiCad has the last word.

![The copper of a board that freppy built, drawn as distances](docs/pictures/frep.jpg)

*A real design by freppy: 8 LEDs that an Arduino controls with three wires. Orange is the copper. The thin lines show that freppy knows the distance to it at every point, so nothing ends up too close.*

**[Try the demo in your browser](https://dayangac.github.io/freppy/)**: finished boards to click through, nothing to install.

## Install

### [Download freppy for Mac](https://github.com/dayangac/freppy/releases/latest/download/freppy-mac-arm64.dmg)

1. Open the file and drag freppy to Applications.
2. Open freppy. If macOS blocks it, go to System Settings > Privacy & Security and click **Open Anyway**.
3. Click **Integrations** and sign in with Claude, ChatGPT or Antigravity.

For Macs with an M1 chip or newer. You also need [KiCad 9](https://www.kicad.org/download/), which is free. macOS asks in step 2 because the app is not signed by Apple.

<details>
<summary>In the browser, on Windows or on Linux</summary>

This needs [uv](https://docs.astral.sh/uv/getting-started/installation/), [git](https://git-scm.com/downloads) and [Node.js](https://nodejs.org) 20.19 or newer. Windows and Linux are not tested yet.

```
uv tool install git+https://github.com/dayangac/freppy
freppy gui boards
```

</details>

freppy is free. The model is not: a finished board cost $0.07 to $0.93 in our tests, and you see an estimate before anything is built. The maker's own program does the sign-in, so freppy never sees your password. [Read this before you use Antigravity](docs/features/integrations.md#antigravity).

## Why FRep

Each function gives the distance from any point to the copper, negative inside. A whole SOT-23 footprint is this:

```python
Union((
    Rect(-0.9375, -0.95, 1.475, 0.6, radius=0.15, tag=Tag(pin="1")),
    Rect(-0.9375,  0.95, 1.475, 0.6, radius=0.15, tag=Tag(pin="2")),
    Rect( 0.9375,  0,    1.475, 0.6, radius=0.15, tag=Tag(pin="3")),
))
```

| Advantage | What it means |
|---|---|
| **Exact** | The gap between pins 1 and 3 above is 0.655 mm, by formula, not from pixels or a grid. |
| **Made for models** | A part is a few lines of maths that a model can write and code can measure. |
| **Solvable** | A distance has a direction, so the solver knows which way to move a part that is too close. |
| **Ready for machines** | The path of a milling tool is the line at a fixed distance from the copper. |
| **Works with your parts** | Footprints from KiCad, Eagle, Altium, EasyEDA and tscircuit become FRep. |

**It runs through the whole tool.** Placing, routing, checks, edits by hand, milling and part conversion all use the same functions. More in [docs/FREP.md](docs/FREP.md).

## Examples

| <img src="docs/pictures/example-hall.jpg" width="260" alt="A milled and soldered sensor board"> | <img src="docs/pictures/example-shift.png" width="260" alt="A board with eight red LEDs"> | <img src="docs/pictures/example-soil.png" width="260" alt="A small board with a chip and headers"> |
|:---:|:---:|:---:|
| **[Hall effect sensor](legacy/examples/hall.py)**<br>Milled, soldered, tested<br>first version of freppy | **[8-LED shift register](examples/shift-register)**<br>Built in 1 minute for $0.16<br>3D render | **[Soil moisture meter](examples/soil-meter)**<br>Built in 2 minutes for $0.25<br>3D render |

## What it does

![A chat on the left with a finished build, and the copper of the board on the right](docs/pictures/build.jpg)

| You want to | freppy |
|---|---|
| **Build** a board | [plans it with you](docs/features/plan.md), tries many layouts, and says [why](docs/features/why.md) if one does not fit |
| **Check** a board | finds mistakes and tries repairs on a copy, never on your files |
| **Finish** a board | [lays the missing tracks](docs/features/finish.md) and [draws the schematic](docs/features/schematic.md) |
| **Change** a board | lets you [drag parts](docs/features/edit.md), [point and ask](docs/features/point.md), [swap a part](docs/features/swap.md) and [compare versions](docs/features/diff.md) |
| **Order** it | writes the [files for JLCPCB or PCBWay](docs/features/order.md) and reads them back |
| **Mill** it | writes [files for mods, G-code and Roland](docs/features/make.md), and says what your tool cannot cut |
| **Bring it to life** | checks your [firmware's pins](docs/features/firmware.md) and [plugs](docs/features/mate.md), and lists [what to measure first](docs/features/bringup.md) |
| **Convert** parts | [between formats](docs/features/convert.md), and proves that the copper is the same |
| **Automate** it | checks [on every save](docs/features/watch.md) or [pull request](docs/features/ci.md); nearly everything is also a command |

## Measured

| What | Result |
|---|---|
| Six boards from a description | 5 without a KiCad error, 3 met every criterion [by hand](docs/AUTHOR.md#measured) |
| Known mistakes, on boards also used for tuning | [16 of 19 found](docs/REVIEW.md#cost-and-results); the same model alone found 12 |
| Gaps, compared with KiCad | [the same to 0.002 mm](docs/FREP.md) on 18 boards |
| Converted footprints | [715 of 715 the same](docs/features/convert.md#proof) |
| Order files, read back | [copper and holes right on 34 of 34 boards](docs/features/order.md#files-read-back) |

## More

[Work on the code](CONTRIBUTING.md) · [Limits, safety, cost and your data](docs/LIMITS.md) · [Report a mistake](https://github.com/dayangac/freppy/issues)

MIT, copyright 2026 Emre Dayangac. The idea of a board as functions comes from `pcb.py` and `frep.py` by Neil Gershenfeld and the MIT Center for Bits and Atoms ([NOTICE](NOTICE)). Thanks also to [mods](https://modsproject.org) and [KiCad](https://www.kicad.org).
