# DRC Module — Technical Documentation

`drc.py` performs design rule checks on FRep PCB designs. It works entirely standalone — **does not modify `pcb.py`**. Instead, it injects instrumented wrappers into the execution namespace to intercept `wire()`/`wirer()` calls and collect trace geometry.

## Design Principle: Namespace Injection

The FRep DSL stores all copper geometry as a single combined string expression (`pcb.board`). Individual wire segments are not recoverable from this string. DRC needs structured data — segment coordinates, widths, and net assignments.

**Solution**: before `exec(code, ns)`, replace `wire` and `wirer` in the namespace with wrapper functions that record every segment, then call the originals.

```python
collector = drc.instrument_namespace(ns)
exec(code, ns)  # wire() calls now go through the wrapper
violations = drc.check_drc(collector)
```

This is completely transparent to the design code — it calls `wire()` as normal and gets the same result.

## Components

### `NetTracker` (Union-Find)

Tracks which pads belong to the same electrical net using a union-find data structure.

**Key**: each pad is identified by `(round(x, 6), round(y, 6), round(z, 6))` — coordinates rounded to 6 decimal places to handle floating-point noise.

**Operations**:
- `merge_points(points)` — called once per `wire()`, merges all endpoints into the same net
- `net_id(point)` — returns integer net label for a point
- `has_point(point)` — checks if a point is registered in any net

**Lazy resolution**: net IDs are resolved at check time, not at wire-call time. This is critical — if wire A connects pads X-Y (net 0) and wire B connects pads Z-W (net 1), then wire C connects Y-Z, nets 0 and 1 must merge. If net IDs were captured eagerly at wire-call time, traces from wires A and B would have stale IDs.

The `DRCCollector.traces` property resolves all net IDs from the final union-find state every time it's accessed.

### `DRCCollector`

Wraps `wire()` and `wirer()` to collect:

- **`_raw_traces`** — list of `(x0, y0, x1, y1, z, width, ref_point)` tuples. The `ref_point` is the first point of the wire call, used for lazy net resolution.
- **`nets`** — `NetTracker` instance
- **`component_pads`** — list of `(x, y, z, comp_name, pad_idx)` from instrumented `part.add()` calls
- **`board_bounds`** — `(x0, y0, width, height)` from instrumented `PCB()` constructor
- **`_zero_length_errors`** — wire segments where consecutive points have identical coordinates

### `instrument_namespace(ns)`

Injects three wrappers into the exec namespace:

1. **`wire` / `wirer`** — replaced with `collector.wire` / `collector.wirer`
2. **`PCB`** — subclassed to capture board bounds in `__init__`
3. **`part.add`** — monkey-patched to capture component pad positions after placement

Returns the `DRCCollector` instance.

## Checks Performed

### SHORT (segment intersection)

Tests every pair of trace segments on the same z-layer from different nets. Uses the cross-product method:

1. Compute cross products `d1, d2` of segment B's direction against segment A's endpoints
2. Compute `d3, d4` for segment A's direction against B's endpoints
3. If signs differ for both pairs → proper intersection
4. Also handles collinear overlap

Shared endpoints are explicitly skipped (common at pad junctions where multiple wires meet).

The intersection point is approximated using parametric line math for the violation report.

### CLEARANCE (minimum distance)

For non-intersecting trace pairs on the same layer from different nets:

1. Compute center-to-center minimum distance between the two line segments
2. Subtract half-widths of both traces → edge-to-edge distance
3. If less than `min_clearance` (default 8 mil) → violation

Minimum segment-to-segment distance is computed as the minimum of 4 point-to-segment distances (each endpoint projected onto the other segment).

### OUT_OF_BOUNDS

Checks every trace endpoint and component pad against the board rectangle `(x0, y0, x0+width, y0+height)` with 1 mil tolerance. Catches components or wires placed outside the board outline.

### UNCONNECTED_PAD

For each component pad captured by the instrumented `part.add()`, checks if the pad coordinates exist in the `NetTracker`. If not → no wire was connected to that pad.

Note: pad[0] (dummy origin) is excluded — only pads 1+ are checked.

### ZERO_LENGTH_WIRE

Caught during the instrumented `wire()` call. If two consecutive points in a wire call have identical coordinates (within 1e-6 tolerance), the segment is skipped (to avoid the downstream `ZeroDivisionError` in `pcb.line()`) and recorded as a violation.

## Geometry Functions

| Function | Purpose |
|----------|---------|
| `_cross2d(ox,oy, ax,ay, bx,by)` | 2D cross product (A-O) × (B-O) |
| `_on_segment(p, q, r)` | Is Q on segment PR (collinear case) |
| `_pts_equal(a, b, tol)` | Point equality within tolerance |
| `segments_intersect(...)` | Full segment intersection test |
| `_point_to_segment_dist(...)` | Min distance from point to segment |
| `_segment_to_segment_dist(...)` | Min distance between two segments |
| `_approx_intersection(...)` | Approximate crossing point of two segments |

## Performance

The check is O(n²) in the number of trace segments. For typical boards (10-100 segments) this is instant. For very complex boards (1000+ segments), a spatial index (R-tree or grid) could be added, but hasn't been needed.
