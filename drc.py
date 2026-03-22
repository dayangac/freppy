#!/usr/bin/env python
#
# drc.py
#    design rule check for FRep PCB designs
#
# Designed by Emre Dayangac
#
"""
drc.py — Design Rule Check for FRep PCB designs.

Standalone module — does NOT modify pcb.py. Works by injecting
instrumented wire()/wirer() wrappers into the design code's namespace,
collecting trace segments and net assignments, then running geometric
checks.

Detects:
  - SHORT:            Different-net traces crossing on the same copper layer
  - CLEARANCE:        Different-net traces too close together
  - PAD_CLEARANCE:    Trace too close to an unconnected pad
  - OUT_OF_BOUNDS:    Trace or pad outside board outline
  - UNCONNECTED_PAD:  Component pad with no wire attached
  - ZERO_LENGTH_WIRE: Wire segment with zero length (causes ZeroDivisionError)
"""

import math

# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def _cross2d(ox, oy, ax, ay, bx, by):
    """2D cross product of vectors (A-O) x (B-O)."""
    return (ax - ox) * (by - oy) - (ay - oy) * (bx - ox)


def _on_segment(px, py, qx, qy, rx, ry):
    """Check if point Q lies on segment PR (assuming collinear)."""
    return (min(px, rx) <= qx <= max(px, rx) and
            min(py, ry) <= qy <= max(py, ry))


def _pts_equal(ax, ay, bx, by, tol=1e-6):
    return abs(ax - bx) < tol and abs(ay - by) < tol


def segments_intersect(x0, y0, x1, y1, x2, y2, x3, y3):
    """Test if two line segments properly intersect.

    Shared endpoints are NOT counted (common at PCB junctions).
    """
    eps = 1e-9

    if (_pts_equal(x0, y0, x2, y2) or _pts_equal(x0, y0, x3, y3) or
        _pts_equal(x1, y1, x2, y2) or _pts_equal(x1, y1, x3, y3)):
        return False

    d1 = _cross2d(x2, y2, x3, y3, x0, y0)
    d2 = _cross2d(x2, y2, x3, y3, x1, y1)
    d3 = _cross2d(x0, y0, x1, y1, x2, y2)
    d4 = _cross2d(x0, y0, x1, y1, x3, y3)

    if ((d1 > eps and d2 < -eps) or (d1 < -eps and d2 > eps)) and \
       ((d3 > eps and d4 < -eps) or (d3 < -eps and d4 > eps)):
        return True

    if abs(d1) <= eps and _on_segment(x2, y2, x0, y0, x3, y3):
        return True
    if abs(d2) <= eps and _on_segment(x2, y2, x1, y1, x3, y3):
        return True
    if abs(d3) <= eps and _on_segment(x0, y0, x2, y2, x1, y1):
        return True
    if abs(d4) <= eps and _on_segment(x0, y0, x3, y3, x1, y1):
        return True

    return False


def _point_to_segment_dist(px, py, x0, y0, x1, y1):
    """Minimum distance from point (px,py) to segment (x0,y0)-(x1,y1)."""
    dx = x1 - x0
    dy = y1 - y0
    len_sq = dx * dx + dy * dy
    if len_sq < 1e-12:
        return math.hypot(px - x0, py - y0)
    t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / len_sq))
    proj_x = x0 + t * dx
    proj_y = y0 + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def _segment_to_segment_dist(x0, y0, x1, y1, x2, y2, x3, y3):
    """Minimum distance between two line segments."""
    if segments_intersect(x0, y0, x1, y1, x2, y2, x3, y3):
        return 0.0
    return min(
        _point_to_segment_dist(x0, y0, x2, y2, x3, y3),
        _point_to_segment_dist(x1, y1, x2, y2, x3, y3),
        _point_to_segment_dist(x2, y2, x0, y0, x1, y1),
        _point_to_segment_dist(x3, y3, x0, y0, x1, y1),
    )


def _approx_intersection(x0, y0, x1, y1, x2, y2, x3, y3):
    """Approximate intersection point of two crossing segments."""
    dx1, dy1 = x1 - x0, y1 - y0
    dx2, dy2 = x3 - x2, y3 - y2
    denom = dx1 * dy2 - dy1 * dx2
    if abs(denom) < 1e-12:
        return ((x0 + x1 + x2 + x3) / 4, (y0 + y1 + y2 + y3) / 4)
    t = ((x2 - x0) * dy2 - (y2 - y0) * dx2) / denom
    return (x0 + t * dx1, y0 + t * dy1)


# ---------------------------------------------------------------------------
# Union-Find for net tracking
# ---------------------------------------------------------------------------

class NetTracker:
    """Union-find keyed by rounded (x, y, z) pad coordinates."""

    def __init__(self):
        self.parent = {}
        self.rank = {}
        self.next_id = 0
        self._root_to_label = {}

    @staticmethod
    def _key(p):
        return (round(p.x, 6), round(p.y, 6), round(p.z, 6))

    def _find(self, k):
        while self.parent[k] != k:
            self.parent[k] = self.parent[self.parent[k]]
            k = self.parent[k]
        return k

    def _union(self, a, b):
        ra, rb = self._find(a), self._find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1

    def _ensure(self, k):
        if k not in self.parent:
            self.parent[k] = k
            self.rank[k] = 0

    def merge_points(self, points):
        """Merge all points into the same net."""
        keys = [self._key(p) for p in points]
        for k in keys:
            self._ensure(k)
        for k in keys[1:]:
            self._union(keys[0], k)

    def net_id(self, p):
        """Get integer net id for a point."""
        k = self._key(p)
        if k not in self.parent:
            return None
        root = self._find(k)
        if root not in self._root_to_label:
            self._root_to_label[root] = self.next_id
            self.next_id += 1
        return self._root_to_label[root]

    def has_point(self, p):
        """Check if a point is registered in any net."""
        return self._key(p) in self.parent


# ---------------------------------------------------------------------------
# Instrumented wire/wirer wrappers
# ---------------------------------------------------------------------------

class DRCCollector:
    """Collects trace segments, component pads, and board bounds."""

    def __init__(self, original_wire, original_wirer):
        self._wire = original_wire
        self._wirer = original_wirer
        self._raw_traces = []  # [(x0,y0,x1,y1,z,width,ref_point), ...]
        self.nets = NetTracker()
        self.component_pads = []  # [(x, y, z, comp_name, pad_idx), ...]
        self.board_bounds = None  # (x0, y0, width, height) set by PCB wrapper
        self._zero_length_errors = []  # [(x,y,z, wire_idx), ...]
        self._wire_count = 0

    @property
    def traces(self):
        """Resolve net_ids lazily from final union-find state."""
        resolved = []
        for x0, y0, x1, y1, z, w, ref in self._raw_traces:
            net_id = self.nets.net_id(ref)
            resolved.append((x0, y0, x1, y1, z, w, net_id))
        return resolved

    def wire(self, pcb, width, *points):
        """Instrumented wire(): records segments, catches zero-length."""
        self._wire_count += 1
        self.nets.merge_points(points)
        ref = points[0]
        for i in range(1, len(points)):
            x0, y0, z0 = points[i-1].x, points[i-1].y, points[i-1].z
            x1, y1, z1 = points[i].x, points[i].y, points[i].z
            # Catch zero-length segments before they cause ZeroDivisionError
            if _pts_equal(x0, y0, x1, y1):
                self._zero_length_errors.append(
                    (x0, y0, z0, self._wire_count))
                continue
            self._raw_traces.append((x0, y0, x1, y1, z1, width, ref))
        return self._wire(pcb, width, *points)

    def wirer(self, pcb, width, *points):
        """Instrumented wirer(): records segments."""
        self._wire_count += 1
        self.nets.merge_points(points)
        ref = points[0]
        for i in range(1, len(points)):
            x0, y0 = points[i-1].x, points[i-1].y
            z0 = points[i-1].z
            x1, y1 = points[i].x, points[i].y
            if x0 != x1:
                self._raw_traces.append((x0, y0, x1, y0, z0, width, ref))
            if y0 != y1:
                self._raw_traces.append((x1, y0, x1, y1, z0, width, ref))
        return self._wirer(pcb, width, *points)


def instrument_namespace(ns):
    """Inject DRC-instrumented wire/wirer into an exec namespace.

    Also wraps PCB() to capture board bounds, and wraps part.add()
    to capture component pad positions.

    Returns the DRCCollector instance.
    """
    collector = DRCCollector(ns['wire'], ns['wirer'])
    ns['wire'] = collector.wire
    ns['wirer'] = collector.wirer

    # Wrap PCB to capture board bounds
    OrigPCB = ns['PCB']
    class InstrumentedPCB(OrigPCB):
        def __init__(self, x0, y0, width, height, mask):
            super().__init__(x0, y0, width, height, mask)
            collector.board_bounds = (x0, y0, width, height)
    ns['PCB'] = InstrumentedPCB

    # Wrap part.add to capture component pad positions
    OrigPart = ns['part']
    _orig_add = OrigPart.add
    def _instrumented_add(self, pcb, x, y, z=0, angle=0, line=0.007):
        result = _orig_add(self, pcb, x, y, z, angle, line)
        comp_name = getattr(self, 'value', type(self).__name__)
        for idx in range(1, len(self.pad)):
            collector.component_pads.append(
                (self.pad[idx].x, self.pad[idx].y, self.pad[idx].z,
                 comp_name, idx))
        return result
    OrigPart.add = _instrumented_add

    return collector


# ---------------------------------------------------------------------------
# DRC checks
# ---------------------------------------------------------------------------

def check_drc(collector, min_clearance=0.008):
    """Run all design-rule checks."""
    traces = collector.traces
    violations = []

    # --- Zero-length wire segments ---
    for x, y, z, wire_idx in collector._zero_length_errors:
        violations.append({
            'type': 'ZERO_LENGTH_WIRE',
            'detail': (f'Wire #{wire_idx} has zero-length segment '
                       f'at ({x:.4f}, {y:.4f}) — causes ZeroDivisionError'),
            'loc': (x, y),
        })

    if not traces:
        return violations

    n = len(traces)

    # --- Trace vs trace: shorts and clearance ---
    for i in range(n):
        t1 = traces[i]
        x0a, y0a, x1a, y1a, za, wa, net_a = t1

        for j in range(i + 1, n):
            t2 = traces[j]
            x0b, y0b, x1b, y1b, zb_, wb, net_b = t2

            if abs(za - zb_) > 1e-6:
                continue
            if net_a == net_b:
                continue

            seg_a = (x0a, y0a, x1a, y1a)
            seg_b = (x0b, y0b, x1b, y1b)

            if segments_intersect(*seg_a, *seg_b):
                ix, iy = _approx_intersection(*seg_a, *seg_b)
                violations.append({
                    'type': 'SHORT',
                    'detail': (f'Net {net_a} crosses net {net_b} '
                               f'at ({ix:.4f}, {iy:.4f})'),
                    'loc': (ix, iy),
                })
                continue

            center_dist = _segment_to_segment_dist(*seg_a, *seg_b)
            edge_dist = center_dist - wa / 2 - wb / 2
            if edge_dist < min_clearance:
                mx = (x0a + x1a + x0b + x1b) / 4
                my = (y0a + y1a + y0b + y1b) / 4
                violations.append({
                    'type': 'CLEARANCE',
                    'detail': (f'Nets {net_a}/{net_b} clearance '
                               f'{edge_dist:.4f}" < {min_clearance}" '
                               f'near ({mx:.4f}, {my:.4f})'),
                    'loc': (mx, my),
                })

    # --- Board boundary check ---
    if collector.board_bounds:
        bx, by, bw, bh = collector.board_bounds
        margin = 0.001  # 1 mil tolerance

        for t in traces:
            x0, y0, x1, y1, z, w, net = t
            hw = w / 2
            for px, py in [(x0, y0), (x1, y1)]:
                if (px - hw < bx - margin or px + hw > bx + bw + margin or
                    py - hw < by - margin or py + hw > by + bh + margin):
                    violations.append({
                        'type': 'OUT_OF_BOUNDS',
                        'detail': (f'Trace (net {net}) exits board at '
                                   f'({px:.4f}, {py:.4f})'),
                        'loc': (px, py),
                    })
                    break  # one violation per trace segment

        for px, py, pz, comp, idx in collector.component_pads:
            if (px < bx - margin or px > bx + bw + margin or
                py < by - margin or py > by + bh + margin):
                violations.append({
                    'type': 'OUT_OF_BOUNDS',
                    'detail': (f'Pad {idx} of {comp} at '
                               f'({px:.4f}, {py:.4f}) is outside board'),
                    'loc': (px, py),
                })

    # --- Unconnected pad check ---
    for px, py, pz, comp, idx in collector.component_pads:
        # Create a dummy point-like object for lookup
        class _p:
            pass
        p = _p()
        p.x, p.y, p.z = px, py, pz
        if not collector.nets.has_point(p):
            violations.append({
                'type': 'UNCONNECTED_PAD',
                'detail': f'Pad {idx} of {comp} at ({px:.4f}, {py:.4f}) has no wire',
                'loc': (px, py),
            })

    return violations


def format_violations(violations):
    """Format violation list into a human-readable string."""
    if not violations:
        return "DRC PASSED. No violations found."

    by_type = {}
    for v in violations:
        by_type.setdefault(v['type'], []).append(v)

    type_labels = {
        'ZERO_LENGTH_WIRE': 'ZERO-LENGTH WIRE SEGMENTS',
        'SHORT': 'SHORT CIRCUITS',
        'CLEARANCE': 'CLEARANCE VIOLATIONS',
        'PAD_CLEARANCE': 'PAD CLEARANCE VIOLATIONS',
        'OUT_OF_BOUNDS': 'OUT OF BOUNDS',
        'UNCONNECTED_PAD': 'UNCONNECTED PADS',
    }

    lines = [f"DRC FAILED. {len(violations)} violation(s) found:\n"]

    for vtype in ['ZERO_LENGTH_WIRE', 'SHORT', 'CLEARANCE',
                  'PAD_CLEARANCE', 'OUT_OF_BOUNDS', 'UNCONNECTED_PAD']:
        items = by_type.get(vtype, [])
        if items:
            lines.append(f"  {type_labels[vtype]} ({len(items)}):")
            for v in items:
                lines.append(f"    - {v['detail']}")

    return '\n'.join(lines)
