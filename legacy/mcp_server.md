# MCP Server — Technical Documentation

`mcp_server.py` exposes the FRep PCB design system as an MCP (Model Context Protocol) server, letting Claude Code design, validate, and render PCBs through natural language.

## Architecture

```
Claude Code ←→ MCP (stdio) ←→ mcp_server.py ←→ pcb.py / frep.py / drc.py
```

The server uses `FastMCP` from the `mcp` Python package. It communicates over stdio — Claude Code launches the Python process and sends/receives JSON-RPC messages.

## Namespace Execution Model

Design code from the user runs inside an `exec()` call with a custom namespace that contains all 166 components, DSL functions, and helpers from `pcb.py`. This is handled by `_build_namespace()`.

### The Mask Propagation Problem

`PCB.add()` in `pcb.py` references a bare `mask` variable from module-level scope. When user code sets `mask = 0.004`, it writes to the exec namespace dict — but `pcb.py`'s module globals don't see it. This causes `NameError: name 'mask' is not defined`.

**Solution**: `_ModuleProxyDict` — a `dict` subclass that intercepts `__setitem__` and propagates writes of `mask` (and any other keys in `_PROPAGATE`) to the actual `pcb` module via `setattr()`.

```python
class _ModuleProxyDict(dict):
    _PROPAGATE = {'mask'}

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        if key in self._PROPAGATE:
            setattr(self._pcb_module, key, value)
```

This is the same problem that standalone scripts solve with `import pcb as _pcb_module; _pcb_module.mask = mask`.

## Tools

### `render_pcb(code, dpi=100) → Image`

1. Builds namespace via `_build_namespace()`
2. `exec(code, ns)` — executes user design code
3. Validates `outputs` dict has all required keys
4. Writes the FRep JSON to a temp file
5. Spawns `frep.py` as a subprocess: `python frep.py <dpi> <tempfile.png>`
6. Reads the PNG bytes, deletes the temp file
7. Returns `Image(data=png_bytes, format="png")` — displayed inline in Claude Code

The subprocess approach is necessary because `frep.py` uses `from numpy import *` which pollutes the global namespace. Running it in-process would conflict with `pcb.py`'s own globals.

### `validate_design(code) → str`

Runs 4 checks in sequence:

1. **Syntax** — `compile(code, '<design>', 'exec')` catches `SyntaxError` with line numbers
2. **Execution** — `exec(code, ns)` with DRC-instrumented namespace. `ZeroDivisionError` is caught specially with a clear message about zero-length wire segments
3. **Output dict** — checks for all 8 required keys, validates types and bounds
4. **Auto-DRC** — if any `wire()` calls were made, runs `drc.check_drc()` and appends results

The DRC instrumentation is injected via `drc.instrument_namespace(ns)` BEFORE the exec, so all `wire()`/`wirer()` calls are captured transparently.

### `check_drc(code, min_clearance=0.008) → str`

Standalone DRC — same mechanism as validate_design's auto-DRC but callable independently. The `min_clearance` parameter (in inches) controls the minimum edge-to-edge gap between different-net traces.

### `search_components(query) → str`

Filters all `part` subclasses in `pcb.py` by case-insensitive name match. Uses `inspect.getmembers()` to enumerate classes. Returns matching names with constructor signatures.

### `list_components() → str`

Same enumeration as `search_components` but returns all 166 components.

### `get_template() → str`

Returns a hardcoded minimal design script string. Includes a resistor, LED, wire, and text — enough to render something immediately.

### `get_example() → str`

Returns the full ATtiny44 reference board from `pcb.py`'s `__main__` block. Includes MCU, 7 vias, crystal, ISP header, FTDI header, pull-up resistor, bypass cap, multi-segment wiring, and bottom-layer routing.

### `get_dsl_reference() → str`

Returns a comprehensive DSL reference string covering shapes, CSG, transforms, colors, PCB class, component placement, wiring patterns, via patterns, output modes, and critical notes.

## Adding New Tools

```python
@mcp.tool()
def my_new_tool(param: str) -> str:
    """Docstring becomes the tool description in Claude Code."""
    ns = _build_namespace()
    # ... do something ...
    return "result string"
```

The decorator `@mcp.tool()` registers it. Restart the MCP connection (`/mcp` in Claude Code) to pick up new tools. Type annotations on parameters become the tool's input schema.
