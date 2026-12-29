# FRep PCB Design System

Functional representation PCB design system (MIT CBA / Neil Gershenfeld). Python design scripts generate string-based geometry expressions → JSON → `frep.py` evaluates over numpy grids → PNG.

## MCP Tools (frep-pcb server)

- **`render_pcb(code, dpi=100)`** — Execute design code and return rendered PNG
- **`validate_design(code)`** — Check syntax/execution/outputs without rendering
- **`get_template()`** — Minimal working design script to start from
- **`get_example()`** — Full ATtiny44 board example with MCU, vias, crystal, headers, and complex wiring
- **`get_dsl_reference()`** — Full DSL reference (shapes, transforms, CSG, wiring, output modes, etc.)
- **`list_components()`** — All 166 available components with signatures

## Design Workflow

1. Call `get_template()` for starter code (or `get_example()` for a complex reference board)
2. Write design code using the DSL
3. Call `validate_design(code)` to check for errors
4. Call `render_pcb(code)` to see the result
5. Iterate on the design

## Key Conventions

- **Units**: inches (`mm_per_unit = 25.4`)
- **Layers**: `zt = 0` (top copper), `zb = -0.06` (bottom copper)
- **CRITICAL**: Define `mask = 0.004` before placing any components — `PCB.add()` uses a bare `mask` variable from scope
- **Pads**: 1-indexed (`pad[0]` is dummy origin point)
- **Reassignment**: `pcb = comp.add(pcb, x, y)` and `pcb = wire(pcb, w, ...)` — always reassign
- **Wiring**: `wire(pcb, w, point1, point2, ...)` routes copper traces between pad locations
- **Multi-segment wiring**: Use intermediate `point()` for L-shaped or complex routing
- **Bottom-layer wiring**: Use `point(x, y, zb)` with explicit z=zb for bottom copper
- **Vias**: `via(zb, zt, rv, rp, 'label')` — `pad[1]` is top, `pad[2]` is bottom
- **Rotated placement**: `comp.add(pcb, x, y, angle=90)` for rotated components
- **Component-relative positioning**: Place components relative to IC pads (e.g., `IC1.pad[14].x + 0.08`)
- **Output dict**: Must have keys `function`, `layers`, `xmin`, `xmax`, `ymin`, `ymax`, `mm_per_unit`, `type`

## Files

- `pcb.py` — DSL library (shapes, transforms, CSG, PCB class, 166 components). Importable as `import pcb`
- `frep.py` — Renderer. Reads JSON from stdin, evaluates numpy expressions, writes PNG
- `mcp_server.py` — MCP server exposing design tools to Claude Code
