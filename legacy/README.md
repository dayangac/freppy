# FRep PCB — MCP Server for AI-Assisted PCB Design

An MCP (Model Context Protocol) server that lets Claude Code design, validate, and render PCBs using the FRep functional representation system.

Built on top of `pcb.py` by **Neil Gershenfeld** (MIT Center for Bits and Atoms).

## Installation

### Prerequisites

- Python 3.x (arm64 on Apple Silicon)
- A virtual environment is recommended

```bash
cd /path/to/freppy
python3 -m venv .venv
source .venv/bin/activate
pip install numpy Pillow mcp
```

### Register the MCP Server in Claude Code

Add the server to your Claude Code MCP settings. Run inside Claude Code:

```
/mcp
```

Then add a new server with:

- **Name**: `frep-pcb`
- **Type**: `stdio`
- **Command**: `/path/to/freppy/.venv/bin/python`
- **Args**: `["/path/to/freppy/mcp_server.py"]`

Or manually create/edit `.mcp.json` in your project root:

```json
{
  "mcpServers": {
    "frep-pcb": {
      "command": "/path/to/freppy/.venv/bin/python",
      "args": ["/path/to/freppy/mcp_server.py"]
    }
  }
}
```

Replace `/path/to/freppy` with the actual path (e.g., `/Users/you/frep/freppy`).

### Verify Connection

In Claude Code, run `/mcp` — you should see `frep-pcb` listed as connected. Then ask Claude to call any tool, e.g., "list PCB components".

## MCP Tools

### `render_pcb(code, dpi=100)`

Execute PCB design code and return a rendered PNG image inline.

```
"render this board at 300 DPI"
```

The code must define an `outputs` dict with keys: `function`, `layers`, `xmin`, `xmax`, `ymin`, `ymax`, `mm_per_unit`, `type`.

### `validate_design(code)`

Validate design code without rendering. Checks:

1. **Syntax** — catches Python syntax errors
2. **Execution** — catches runtime errors, including clear messages for zero-length wire segments (`ZeroDivisionError`)
3. **Output dict** — verifies all required keys exist
4. **Auto-DRC** — automatically runs design rule checks:
   - **SHORT** — different-net traces crossing on the same copper layer
   - **CLEARANCE** — traces too close together (default 8 mil)
   - **OUT_OF_BOUNDS** — traces or pads outside the board outline
   - **UNCONNECTED_PAD** — component pads with no wire attached
   - **ZERO_LENGTH_WIRE** — coinciding points in a wire() call

Example output:

```
VALID. Output expression length: 116121 chars, layers: [-0.06, 0], ...

DRC FAILED. 7 violation(s) found:

  SHORT CIRCUITS (7):
    - Net 2 crosses net 3 at (1.8150, 1.5141)
    ...
```

### `check_drc(code, min_clearance=0.008)`

Run DRC independently from validation. Same checks as above. The `min_clearance` parameter sets the minimum edge-to-edge trace spacing in inches (default 8 mil).

### `search_components(query)`

Search the 166 available components by name. Case-insensitive.

```
"search for LED components"     → LED_1206, LED_3014_1100, LED_RGB
"find regulators"               → regulator_SOT223, regulator_SOT23
"what ATtiny chips are there"   → ATtiny412, ATtiny44_SOICN, ATtiny45_SOIC, ...
"search USB"                    → USB_A_plug, USB_micro_AMP, ...
"hall sensor"                   → Hall_SOT23
```

### `list_components()`

List all 166 available components with their constructor signatures.

### `get_template()`

Returns a minimal working design script — good starting point for simple boards.

### `get_example()`

Returns a complete ATtiny44 board with MCU, 7 vias, crystal, ISP header, FTDI header, resistor, capacitor, and multi-segment wiring. Study this to learn the DSL.

### `get_dsl_reference()`

Returns the full DSL reference: shapes, transforms, CSG operations, colors, PCB class, component placement, wiring patterns, via patterns, and output modes.

## Typical Workflow in Claude Code

1. **Ask Claude** to design a board: *"design a simple ATtiny412 board with an LED"*
2. Claude calls `get_template()` or `get_dsl_reference()` for context
3. Claude writes the design code
4. Claude calls `validate_design(code)` — catches errors + runs DRC
5. If DRC fails, Claude fixes routing and re-validates
6. Claude calls `render_pcb(code)` to show the result
7. Iterate until the board looks right

Claude handles all tool calls automatically — just describe what you want in plain English.

## Rendering PNGs

### Runner script (recommended)

Handles imports, mask propagation, and outputs two PNGs to the same folder as the design file:

```bash
python3 run.py examples/hall.py 500
```

Output:
- `examples/hall.png` — full render (copper, labels, outline, holes)
- `examples/hall_traces.png` — copper + user text only (no red/green labels)

### Direct pipe with `frep.py` (single-core)

Design scripts that include `from pcb import *` and `json.dump(outputs, sys.stdout)` can be piped directly:

```bash
python3 examples/hall.py | python3 frep.py 500 hall.png
```

### Direct pipe with `frep_multicore.py` (all CPU cores)

Drop-in replacement for `frep.py` — same interface, splits evaluation across cores. Significant speedup at high DPI:

```bash
python3 examples/hall.py | python3 frep_multicore.py 500 hall.png
```

### Comparison

| Method | Command | Speed | Notes |
|--------|---------|-------|-------|
| Runner | `python3 run.py design.py 500` | Normal | 2 PNGs, handles imports |
| frep.py | `design.py \| frep.py 500 out.png` | Normal | Single-core, original |
| frep_multicore.py | `design.py \| frep_multicore.py 500 out.png` | ~4-7x faster | Multicore, high DPI |

## Technical Documentation

Detailed docs for each module are in `docs/`:

- **[docs/mcp_server.md](docs/mcp_server.md)** — MCP server architecture, namespace execution model, mask propagation problem, tool implementations, how to add new tools
- **[docs/drc.md](docs/drc.md)** — DRC design, namespace injection, union-find net tracking, lazy resolution, all 5 geometric checks, performance
- **[docs/run.md](docs/run.md)** — Runner script internals, user text tracking, code stripping, dual-render output
- **[docs/frep_multicore.md](docs/frep_multicore.md)** — How `frep.py` works, row-splitting parallelism strategy, worker function, performance benchmarks, limitations

## Project Structure

```
freppy/
├── pcb.py              # DSL library — 166 components (Neil Gershenfeld)
├── frep.py             # Renderer (Neil Gershenfeld)
├── frep_multicore.py   # Multicore renderer
├── mcp_server.py       # MCP server — 8 tools
├── drc.py              # Design rule checker
├── run.py              # CLI runner
├── CLAUDE.md           # Claude Code project instructions
├── docs/
│   ├── mcp_server.md   # MCP server technical docs
│   ├── drc.md          # DRC module technical docs
│   ├── run.md          # Runner script technical docs
│   └── frep_multicore.md  # Multicore renderer technical docs
├── examples/
│   ├── attiny_led.py   # ATtiny412 + LED blinker
│   ├── attiny_led.png
│   ├── hall.py         # Hall effect sensor breakout
│   └── hall.png
└── README.md
```

## How the DRC Works

The DRC module (`drc.py`) works **without modifying `pcb.py`**. It injects instrumented wrappers around `wire()` and `wirer()` into the design code's execution namespace:

1. **Namespace injection** — `instrument_namespace(ns)` replaces `wire`/`wirer` with wrappers that record every trace segment (coordinates, layer, width) before calling the originals
2. **Union-find net tracking** — each `wire()` call merges its endpoints into the same electrical net. Lazy resolution ensures later merges don't create stale net IDs
3. **Geometric checks** — after execution, all trace pairs are checked for segment intersection (cross product method) and minimum distance (point-to-segment projection)
4. **Board bounds** — wraps `PCB()` to capture board dimensions, checks all traces/pads are within
5. **Connectivity** — wraps `part.add()` to capture component pad positions, checks each pad appears in at least one wire call

## Acknowledgments

The core PCB design DSL (`pcb.py`) and renderer (`frep.py`) were created by **Neil Gershenfeld** at the **MIT Center for Bits and Atoms**.

- [MIT CBA](https://cba.mit.edu/)
- [How to Make (almost) Anything](https://fab.cba.mit.edu/classes/863.24/)
- Original source: [gitlab.cba.mit.edu/pub/libraries](https://gitlab.cba.mit.edu/pub/libraries)

## CAM

The supported cam workflow for this platform currently is mods. Spesifically using the PNG option in workflows such as mill 2D PCB for the SRM 20

```bibtex
@inproceedings{2018mods,
  author    = {Peek, Nadya and Gershenfeld, Neil},
  title     = {Mods: Browser-Based Rapid Prototyping Workflow Composition},
  booktitle = {Proceedings of the 37th Annual Conference of the Association for Computer Aided Design in Architecture (ACADIA)},
  year      = {2018}
}
```

## License

`pcb.py` and `frep.py` — (c) Massachusetts Institute of Technology. May be reproduced, modified, distributed, performed, and displayed for any purpose, but must acknowledge the project. Copyright is retained and must be preserved. Provided as is with no warranty. `frep_multicore.py` is based on `frep.py`, so the same notice applies to what it takes from there.

All other files — Designed by Emre Dayangac, under the MIT licence in [LICENSE](../LICENSE).
