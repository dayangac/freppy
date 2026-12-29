#!/usr/bin/env python
#
# mcp_server.py
#    MCP server for FRep PCB design
#
# Designed by Emre Dayangac
#
"""
MCP server for FRep PCB design.

Provides tools for Claude Code to design PCBs using the FRep
functional representation system (MIT CBA / Neil Gershenfeld).
"""

import json
import sys
import subprocess
import tempfile
import inspect
import math
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.utilities.types import Image

FREPPY_DIR = Path(__file__).parent.resolve()
sys.path.insert(0, str(FREPPY_DIR))

mcp = FastMCP("frep-pcb")


class _ModuleProxyDict(dict):
    """Dict subclass that propagates certain key writes to pcb module globals.

    PCB.add() references bare `mask` from the pcb module's global scope.
    When design code sets `mask = 0.004`, we must propagate that into the
    pcb module so PCB.add() can find it.
    """
    _PROPAGATE = {'mask'}

    def __init__(self, pcb_module, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._pcb_module = pcb_module

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        if key in self._PROPAGATE:
            setattr(self._pcb_module, key, value)


def _build_namespace():
    """Build exec namespace with all pcb DSL exports."""
    import pcb as pcb_module
    ns = _ModuleProxyDict(pcb_module)
    ns.update(vars(pcb_module))
    ns['math'] = math
    ns['json'] = json
    ns['sys'] = sys
    return ns


@mcp.tool()
def render_pcb(code: str, dpi: int = 100) -> Image:
    """Execute FRep PCB design code and render it to a PNG image.

    The code should use the pcb.py DSL (all functions/classes are available
    in scope). It must produce an `outputs` dict with keys: function, layers,
    xmin, xmax, ymin, ymax, mm_per_unit, type.

    Args:
        code: Python design code using the FRep PCB DSL.
        dpi: Resolution in dots per inch (default 100).

    Returns:
        The rendered PCB as a PNG image.
    """
    ns = _build_namespace()
    exec(code, ns)

    if 'outputs' not in ns:
        raise ValueError(
            "Design code must define an 'outputs' dict. "
            "See get_template() for an example."
        )

    outputs = ns['outputs']
    required = ['function', 'layers', 'xmin', 'xmax', 'ymin', 'ymax',
                'mm_per_unit', 'type']
    missing = [k for k in required if k not in outputs]
    if missing:
        raise ValueError(f"outputs dict missing keys: {missing}")

    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as f:
        outpath = f.name

    json_str = json.dumps(outputs)
    result = subprocess.run(
        [sys.executable, str(FREPPY_DIR / 'frep.py'), str(dpi), outpath],
        input=json_str, capture_output=True, text=True, timeout=120,
        cwd=str(FREPPY_DIR)
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"frep.py failed:\nstdout: {result.stdout}\nstderr: {result.stderr}"
        )

    png_bytes = Path(outpath).read_bytes()
    Path(outpath).unlink(missing_ok=True)
    return Image(data=png_bytes, format="png")


@mcp.tool()
def list_components() -> str:
    """List all available PCB components with their constructor parameters.

    Returns a formatted list of component names and __init__ signatures.
    """
    import pcb as pcb_module
    classes = [
        (name, cls)
        for name, cls in sorted(inspect.getmembers(pcb_module, inspect.isclass))
        if issubclass(cls, pcb_module.part) and cls is not pcb_module.part
    ]

    lines = [f"{len(classes)} components available:\n"]
    for name, cls in classes:
        sig = inspect.signature(cls.__init__)
        params = [p for p in sig.parameters if p != 'self']
        lines.append(f"  {name}({', '.join(params)})")

    return '\n'.join(lines)


@mcp.tool()
def get_template() -> str:
    """Return a minimal working PCB design script with explanatory comments.

    Use this as a starting point for simple designs. For a complex real-world
    example with an MCU, vias, multi-point wiring, and multiple components,
    call get_example() instead.
    """
    return '''# Board parameters
width = 1.0    # board width (inches)
height = 0.8   # board height (inches)
x = 1          # x origin
y = 1          # y origin
zt = 0         # top z layer
zb = -0.06     # bottom z layer
w = 0.015      # wire width
rv = 0.016     # via hole radius
rp = 0.03      # via pad radius
mask = 0.004   # solder mask expansion (MUST be defined before placing components)
border = 0.05  # render border

# Create PCB
pcb = PCB(x, y, width, height, mask)

# Place a component (example: 1206 resistor)
R1 = R_1206('R1\\n10k')
pcb = R1.add(pcb, x + 0.3, y + 0.4)

# Place an LED
LED1 = LED_1206('LED1\\nred')
pcb = LED1.add(pcb, x + 0.6, y + 0.4)

# Wire them together
pcb = wire(pcb, w,
    R1.pad[2],
    LED1.pad[1])

# Add board text
pcb.text('my board', x + 0.1, y + 0.1, line=0.01, color=White)

# Build output dict — selects what to render
outputs = {}
outputs["function"] = add(add(color(Tan, pcb.board), pcb.labels),
    add(color(White, pcb.exterior), color(Blue, pcb.holes)))
outputs["layers"] = [zb, zt]
outputs["xmin"] = x - border
outputs["xmax"] = x + pcb.width + border
outputs["ymin"] = y - border
outputs["ymax"] = y + pcb.height + border
outputs["mm_per_unit"] = 25.4
outputs["type"] = "RGB"
'''


@mcp.tool()
def get_example() -> str:
    """Return a complete real-world PCB design: ATtiny44 board with ISP header,
    FTDI header, crystal, resistor, capacitor, 7 vias, and multi-point wiring.

    This is the reference example from pcb.py showing all major DSL features:
    MCU placement, vias for layer transitions, multi-segment wire routing using
    intermediate points, component-relative positioning, and bottom-layer wiring.

    Study this to understand proper component placement and wiring patterns.
    """
    return '''############################################################
# define board
############################################################

width = 1.02 # board width
height = .87 # board height
x = 1 # x origin
y = 1 # y origin
zt = 0 # top z
zb = -0.06 # bottom z
w = .015 # wire width
rv = 0.016 # via radius
rp = 0.03 # pad radius
mask = .004 # solder mask size
border = 0.05 # image render border

pcb = PCB(x,y,width,height,mask)

# --- MCU ---
IC1 = ATtiny44_SOICN('IC1\\nt44')
pcb = IC1.add(pcb,x+.49,y+.56)

# --- Via V1: VCC near IC1 pin 14 ---
V1 = via(zb,zt,rv,rp,'V1')
pcb = V1.add(pcb,IC1.pad[14].x+.08,IC1.pad[14].y+.02)

pcb = wire(pcb,w,
   V1.pad[1],
   IC1.pad[14])

# --- ISP header ---
J1 = header_ISP('J1\\nISP')
pcb = J1.add(pcb,IC1.x+.05,IC1.pad[7].y-.22,angle=90)

# Wire IC1 to ISP header (MOSI, MISO, SCK, RST)
pcb = wire(pcb,w,
   IC1.pad[8],
   point(J1.pad[1].x,IC1.pad[8].y),
   J1.pad[1])

pcb = wire(pcb,w,
   IC1.pad[9],
   point(J1.pad[3].x,IC1.pad[9].y),
   J1.pad[3])

pcb = wire(pcb,w,
   IC1.pad[7],
   point(IC1.pad[7].x,J1.y+.02),
   point(IC1.pad[7].x+.04,J1.y-.02),
   point(J1.pad[4].x,J1.y-.02),
   J1.pad[4])

pcb = wire(pcb,w,
   IC1.pad[4],
   point(J1.pad[5].x,IC1.pad[4].y),
   J1.pad[5])

# --- Via V2: VCC for ISP ---
V2 = via(zb,zt,rv,rp,'V2')
pcb = V2.add(pcb,J1.pad[2].x+.075,J1.pad[2].y)

pcb = wire(pcb,w,
   V2.pad[1],
   J1.pad[2])

# --- Via V3: GND for ISP ---
V3 = via(zb,zt,rv,rp,'V3')
pcb = V3.add(pcb,J1.pad[6].x-.075,J1.pad[6].y)

pcb = wire(pcb,w,
   V3.pad[1],
   J1.pad[6])

# Bottom-layer GND bus: V3 to V1
pcb = wire(pcb,w,
   V3.pad[2],
   V1.pad[2])

# --- FTDI header ---
J2 = header_FTDI('J2 FTDI')
pcb = J2.add(pcb,x+width-.22,IC1.y-.0,angle=0)

# Wire IC1 TX/RX to FTDI
pcb = wire(pcb,w,
   IC1.pad[13],
   point(IC1.pad[13].x+.105,IC1.pad[13].y),
   point(IC1.pad[13].x+.105,J2.pad[4].y),
   J2.pad[4])

pcb = wire(pcb,w,
   IC1.pad[12],
   point(IC1.pad[12].x+.07,IC1.pad[12].y),
   point(IC1.pad[12].x+.07,J2.pad[5].y+.04),
   point(IC1.pad[12].x+.11,J2.pad[5].y),
   J2.pad[5])

# --- Via V4: GND for FTDI ---
V4 = via(zb,zt,rv,rp,'V4')
pcb = V4.add(pcb,J2.pad[3].x+.1,J2.pad[3].y)

pcb = wire(pcb,w,
   V4.pad[1],
   J2.pad[3])

# Bottom-layer VCC bus: V2 to V4
pcb = wire(pcb,w,
   V2.pad[2],
   V4.pad[2])

# --- Crystal ---
XTAL1 = XTAL_EFOBM('XTAL1\\n20 MHz')
pcb = XTAL1.add(pcb,IC1.pad[4].x-.2,IC1.pad[13].y+.003,angle=-90)

pcb = wire(pcb,w,
   IC1.pad[2],
   point(XTAL1.x+.12,IC1.pad[2].y),
   point(XTAL1.x+.12,XTAL1.pad[1].y),
   XTAL1.pad[1])

pcb = wire(pcb,w,
   IC1.pad[3],
   XTAL1.pad[3])

# --- Via V5: GND for crystal ---
V5 = via(zb,zt,rv,rp,'V5')
pcb = V5.add(pcb,XTAL1.x-.12,XTAL1.y)

pcb = wire(pcb,w,
   XTAL1.pad[2],
   V5.pad[1])

# Bottom-layer GND bus: V3 to V5
pcb = wire(pcb,w,
   V3.pad[2],
   V5.pad[2])

# --- Pull-up resistor ---
R1 = R_1206('R1\\n10k')
pcb = R1.add(pcb,IC1.pad[1].x,IC1.pad[1].y+.1)

pcb = wire(pcb,w,
   R1.pad[1],
   IC1.pad[1])

pcb = wire(pcb,w,
   R1.pad[2],
   point(J1.pad[5].x,R1.y),
   J1.pad[5])

# --- Via V6: VCC for pull-up ---
V6 = via(zb,zt,rv,rp,'V6')
pcb = V6.add(pcb,R1.pad[1].x-.08,R1.y)

pcb = wire(pcb,w,
   V6.pad[1],
   R1.pad[1])

# Bottom-layer VCC bus: V4 to V6
pcb = wire(pcb,w,
   V4.pad[2],
   point(V4.x,V6.y,zb),
   V6.pad[2])

# --- Bypass capacitor ---
C1 = C_1206('C1\\n1uF')
pcb = C1.add(pcb,IC1.pad[14].x,R1.y)

pcb = wire(pcb,w,
   J2.pad[1],
   C1.pad[2])

pcb = wire(pcb,w,
   C1.pad[2],
   V1.pad[1])

# --- Via V7: GND for bypass cap ---
V7 = via(zb,zt,rv,rp,'V7')
pcb = V7.add(pcb,C1.pad[1].x-.025,C1.y-.06)

pcb = wire(pcb,w,
   V7.pad[1],
   C1.pad[1])

# Bottom-layer GND bus: V6 to V7
pcb = wire(pcb,w,
   V6.pad[2],
   point(V7.x,V6.y,zb),
   V7.pad[2])

# --- Board label ---
pcb.text('pcb.py',x,V3.y,line=0.01,color=White)

############################################################
# output
############################################################

outputs = {}
outputs["function"] = add(add(color(Tan,pcb.board),pcb.labels),
   add(color(White,pcb.exterior),color(Blue,pcb.holes)))
outputs["layers"] = [zb,zt]
outputs["xmin"] = x-border
outputs["xmax"] = x+pcb.width+border
outputs["ymin"] = y-border
outputs["ymax"] = y+pcb.height+border
outputs["mm_per_unit"] = 25.4
outputs["type"] = "RGB"
'''


@mcp.tool()
def get_dsl_reference() -> str:
    """Return a reference for the FRep PCB design DSL.

    Covers shapes, transforms, CSG operations, colors, PCB API,
    component placement, wiring, and output configuration.
    """
    return '''# FRep PCB DSL Reference

## Shapes (all return string expressions, evaluated over numpy X,Y,Z grids)
  circle(x, y, r)
  rectangle(x0, x1, y0, y1)
  line(x0, y0, x1, y1, z, width)
  right_triangle(x, y, h)
  triangle(x0, y0, x1, y1, x2, y2)  — clockwise order
  cylinder(x, y, z0, z1, r)
  cone(x, y, z0, z1, r)
  sphere(x, y, z, r)
  cube(x0, x1, y0, y1, z0, z1)

## CSG Operations
  add(part1, part2)       — union
  subtract(part1, part2)  — difference
  intersect(part1, part2) — intersection

## Transforms
  move(part, dx, dy)
  translate(part, dx, dy, dz)
  rotate(part, angle)           — arbitrary angle in degrees
  rotate_90(part) / rotate_180(part) / rotate_270(part)
  reflect_x(part, x0) / reflect_y(part, y0)
  scale_x(part, x0, sx) / scale_y(part, y0, sy) / scale_xy(part, x0, y0, sxy)

## Colors (bit-packed uint32)
  color(colorval, part) — apply color to a shape
  Red, Green, Blue, Gray, White, Teal, Pink, Yellow, Brown, Navy, Tan

## PCB Class
  pcb = PCB(x, y, width, height, mask)
  pcb.add(part)          — add copper shape (auto-expands solder mask)
  pcb.text(str, x, y, line=0.01, color=White) — add label
  pcb.board              — combined copper shapes
  pcb.labels             — combined label shapes
  pcb.exterior           — board outline (inverted)
  pcb.interior           — board fill
  pcb.holes              — drill holes
  pcb.mask               — solder mask

## Component Placement
  comp = ComponentClass('label')          — instantiate
  pcb = comp.add(pcb, x, y, angle=0)     — place on board, returns pcb
  comp.pad[1], comp.pad[2], ...           — pad locations (1-indexed, pad[0] is origin)
  comp.x, comp.y                          — component center (set after add)

## Wiring
  pcb = wire(pcb, width, point1, point2, ...)   — route copper trace
  pcb = wirer(pcb, width, point1, point2, ...)  — route with right-angle segments
  point(x, y, z=0)                              — arbitrary point for routing

## Vias
  v = via(zb, zt, rv, rp, 'label')
  pcb = v.add(pcb, x, y)
  v.pad[1] — top pad (z=zt), v.pad[2] — bottom pad (z=zb)

## Output Dict (required keys)
  outputs["function"]     — string: the FRep expression to evaluate
  outputs["layers"]       — list: z values to render, e.g. [zt] or [zb, zt]
  outputs["xmin/xmax"]    — float: render bounds
  outputs["ymin/ymax"]    — float: render bounds
  outputs["mm_per_unit"]  — float: 25.4 for inches
  outputs["type"]         — str: "RGB"

## Common Output Modes
  # Top + labels + exterior + holes (most useful for design review)
  outputs["function"] = add(add(color(Tan, pcb.board), pcb.labels),
      add(color(White, pcb.exterior), color(Blue, pcb.holes)))
  outputs["layers"] = [zb, zt]

  # Top traces only (for manufacturing)
  outputs["function"] = color(White, pcb.board)
  outputs["layers"] = [zt]

  # All available output modes:
  #   "top, labels, and exterior"              — layers=[zt]
  #   "top, labels, and holes"                 — layers=[zt]
  #   "top, labels, holes, and exterior"       — layers=[zt]
  #   "top, bottom, labels, and exterior"      — layers=[zb,zt]
  #   "top, bottom, labels, holes, and exterior" — layers=[zb,zt]  (best for design review)
  #   "top traces"                             — layers=[zt]  (manufacturing)
  #   "top traces and exterior"                — layers=[zt]
  #   "bottom traces"                          — layers=[zb]
  #   "bottom traces reversed"                 — layers=[zb]  (for milling)
  #   "bottom traces reversed and exterior"    — layers=[zb]
  #   "holes"                                  — layers=[zb]
  #   "interior" / "exterior"                  — layers=[zt]
  #   "top solder mask" / "bottom solder mask" — layers=[zt]/[zb]
  #   "labels" / "labels minus top mask"       — layers=[zt]

## Wiring Patterns
  # Direct pad-to-pad
  pcb = wire(pcb, w, comp1.pad[2], comp2.pad[1])

  # Multi-segment with intermediate points (L-shaped routing)
  pcb = wire(pcb, w,
      IC1.pad[8],
      point(J1.pad[1].x, IC1.pad[8].y),   # horizontal then vertical
      J1.pad[1])

  # Complex multi-segment with jogs (4+ points)
  pcb = wire(pcb, w,
      IC1.pad[7],
      point(IC1.pad[7].x, J1.y+.02),
      point(IC1.pad[7].x+.04, J1.y-.02),
      point(J1.pad[4].x, J1.y-.02),
      J1.pad[4])

  # Bottom-layer wiring through vias (specify z=zb)
  pcb = wire(pcb, w,
      V4.pad[2],
      point(V4.x, V6.y, zb),   # note z=zb for bottom layer
      V6.pad[2])

## Via Patterns (layer transitions)
  # Create via and place it near a component pad
  V1 = via(zb, zt, rv, rp, 'V1')
  pcb = V1.add(pcb, IC1.pad[14].x+.08, IC1.pad[14].y+.02)
  # Wire top side to component
  pcb = wire(pcb, w, V1.pad[1], IC1.pad[14])
  # Wire bottom side to other vias (GND/VCC bus)
  pcb = wire(pcb, w, V3.pad[2], V1.pad[2])

## Critical Notes
  - mask = 0.004 MUST be defined before component placement (PCB.add uses it)
  - Units are inches (mm_per_unit = 25.4)
  - Pads are 1-indexed (pad[0] is a dummy origin point)
  - component.add() returns modified pcb — always reassign: pcb = comp.add(pcb, x, y)
  - wire() returns modified pcb — always reassign: pcb = wire(pcb, w, ...)
  - Use component-relative positioning: place components relative to IC pads
  - For bottom-layer wiring, use point(x, y, zb) with z=zb
  - Via pad[1] = top (zt), pad[2] = bottom (zb)
  - Rotated components: angle=90, angle=-90, angle=180
'''


@mcp.tool()
def validate_design(code: str) -> str:
    """Validate FRep PCB design code without rendering.

    Checks syntax, executes the code, verifies the outputs dict,
    and automatically runs DRC (design rule checks) to catch shorts,
    clearance violations, out-of-bounds traces, and unconnected pads.

    Args:
        code: Python design code using the FRep PCB DSL.

    Returns:
        Validation result with DRC summary.
    """
    import drc as drc_module

    # Syntax check
    try:
        compile(code, '<design>', 'exec')
    except SyntaxError as e:
        return f"SYNTAX ERROR at line {e.lineno}: {e.msg}"

    # Build namespace with DRC instrumentation
    ns = _build_namespace()
    collector = drc_module.instrument_namespace(ns)

    # Execution check — catch zero-length wire with better message
    try:
        exec(code, ns)
    except ZeroDivisionError:
        return (
            "EXECUTION ERROR: ZeroDivisionError in wire() — "
            "two consecutive points in a wire() call have the same "
            "coordinates, creating a zero-length segment. Check that "
            "intermediate point() values differ from adjacent endpoints."
        )
    except Exception as e:
        return f"EXECUTION ERROR: {type(e).__name__}: {e}"

    # Outputs check
    if 'outputs' not in ns:
        return "ERROR: Code must define an 'outputs' dict."

    outputs = ns['outputs']
    required = ['function', 'layers', 'xmin', 'xmax', 'ymin', 'ymax',
                'mm_per_unit', 'type']
    missing = [k for k in required if k not in outputs]
    if missing:
        return f"ERROR: outputs dict missing keys: {missing}"

    if not isinstance(outputs['function'], str) or not outputs['function']:
        return "ERROR: outputs['function'] must be a non-empty string."

    if not isinstance(outputs['layers'], list) or not outputs['layers']:
        return "ERROR: outputs['layers'] must be a non-empty list of z values."

    if outputs['xmin'] >= outputs['xmax']:
        return "WARNING: xmin >= xmax, render will be empty."
    if outputs['ymin'] >= outputs['ymax']:
        return "WARNING: ymin >= ymax, render will be empty."

    # Auto-run DRC
    result_parts = [
        f"VALID. Output expression length: {len(outputs['function'])} chars, "
        f"layers: {outputs['layers']}, "
        f"bounds: x[{outputs['xmin']:.3f}, {outputs['xmax']:.3f}] "
        f"y[{outputs['ymin']:.3f}, {outputs['ymax']:.3f}]"
    ]

    if collector.traces or collector._zero_length_errors:
        violations = drc_module.check_drc(collector)
        drc_result = drc_module.format_violations(violations)
        result_parts.append("")
        result_parts.append(drc_result)

    return '\n'.join(result_parts)


@mcp.tool()
def search_components(query: str) -> str:
    """Search for PCB components by name or function.

    Filters the 166 available components by a search term.
    Examples: 'LED', 'header', 'USB', 'regulator', 'ATtiny', 'SOT23'

    Args:
        query: Search term (case-insensitive). Matches component names.

    Returns:
        Matching components with signatures.
    """
    import pcb as pcb_module
    classes = [
        (name, cls)
        for name, cls in sorted(inspect.getmembers(pcb_module, inspect.isclass))
        if issubclass(cls, pcb_module.part) and cls is not pcb_module.part
    ]

    q = query.lower()
    matches = []
    for name, cls in classes:
        if q in name.lower():
            sig = inspect.signature(cls.__init__)
            params = [p for p in sig.parameters if p != 'self']
            matches.append(f"  {name}({', '.join(params)})")

    if not matches:
        return f"No components matching '{query}'. Use list_components() to see all."

    return f"{len(matches)} component(s) matching '{query}':\n\n" + '\n'.join(matches)


@mcp.tool()
def check_drc(code: str, min_clearance: float = 0.008) -> str:
    """Run Design Rule Checks on PCB design code.

    Detects short circuits (same-layer trace crossings between different
    nets), clearance violations, and trace-to-pad clearance issues.
    Does NOT modify pcb.py — uses namespace injection to intercept
    wire()/wirer() calls and collect trace geometry.

    Args:
        code: Python design code using the FRep PCB DSL.
        min_clearance: Minimum edge-to-edge trace spacing in inches
                       (default 0.008 = 8 mil).

    Returns:
        DRC results: either "DRC PASSED" or a list of violations.
    """
    import drc as drc_module

    ns = _build_namespace()

    # Inject instrumented wire/wirer before executing design code
    collector = drc_module.instrument_namespace(ns)

    try:
        exec(code, ns)
    except Exception as e:
        return f"EXECUTION ERROR: {type(e).__name__}: {e}"

    if not collector.traces:
        return "WARNING: No wire() calls found in design code."

    violations = drc_module.check_drc(collector, min_clearance)
    return drc_module.format_violations(violations)


if __name__ == "__main__":
    mcp.run()
