# Router

`src/freppy/route` connects the nets of a placed board on one or two copper layers and judges the result from its geometry.

`route(design, machine, *, seed=0, timeout=60, nets=None, jumpers=False, widths=None) -> RouteResult`

Copper already on the board stays exactly as it is. The search stops after `WORK` steps, so the same seed gives the same board on any machine. `timeout` is a safety stop; when it fires, a `route.timeout` finding says so.

## Method

1. `join_close_pads` joins pads of one net that no other track could pass between.
2. `Negotiator` routes every net with A* on a grid. Nets may overlap at a price that rises each round; the last conflicts are then removed one net at a time.
3. `lay_copper` snaps paths to pads, straightens them and widens supply nets where there is room.
4. `faulty_tracks` drops new copper that breaks a limit: a missing link beats a short.
5. If links are missing, `_attempts` gives the next sizes and grid, until the work is used up or the board is proven hopeless. One copper layer gets many short tries, because nets cannot cross there.

`verify` sets `complete`. It measures exact shapes and shares neither grid nor search with the router.

With `nets`, only those nets get copper, and the result speaks about them alone. Their saved fills count as connections, and a via may be placed to reach an inner plane.

## Findings

| Rule | Meaning |
|---|---|
| `route.unrouted` | A link is missing. |
| `route.refill` | New copper passes through or beside a pour of another net, so its saved fill was dropped. If it names a routed net, check that net again after the refill. |
| `route.hopeless` | Tracks alone can never finish this placement on this machine. |
| `route.jumpers` | Wire links that complete a one-layer board: how many, which nets, where. |
| `route.timeout` | The time limit stopped the search. |

`machine.hole_gap` comes from `check_machine`: an error against a published limit, a warning against KiCad's 0.25 mm default otherwise. The router keeps that distance in both cases.

`widths` maps nets to their narrowest track in mm. These nets are routed first, widest first, with tracks and vias that carry the current of that width. Only the last 2 mm to a pad may be narrower, as wide as that pad, and only where the pad leaves no room. If there is no such way the net is routed like any other and `route.narrow` names it. Supply nets without a width get up to 1 mm where there is room.

Wire links are added only with `jumpers=True`, as parts `W1`, `W2` and so on with `joined=[["1", "2"]]`. Each end has a 0.8 mm hole. KiCad does not know the wire and reports one unconnected item for each.

## Measured on 2026-12-29

Generated boards with random placements, one seed each:

| Boards | Complete | Notes |
|---|---|---|
| Two layers, 10 to 60 parts, `jlcpcb-2layer` | 80 of 80 | |
| One layer, 4 or 6 parts, `mill-1-64` | 30 of 40 | 40 of 40 with links |
| One layer, 8 to 16 parts, `mill-1-64` | 3 of 100 | 96 of 100 with links; median 3 links at 8 parts, 9 at 16, at most 13 |

On 24 one-layer boards KiCad DRC found no violation, and one unconnected item per wire link. Of 32 placements of one 9-part design, 2 complete without links and 27 with them; seven times the work found no third.

KiCad demo boards, the whole GND net removed and routed again (`nets=["GND"]`): complete on kit-dev-coldfire, one link missing on tinytapeout, four on video. KiCad counted the same missing links after a refill.

## Limits and what is not checked

- New tracks use the two outer layers only. There is no length matching, impedance control or differential pair routing.
- A footprint's own clearance is kept only if the caller gives it as `own_gaps`, by part and pin.
- Net classes and custom rules of a KiCad project are not read. The router keeps the machine's limits, so KiCad may report clearance errors against a stricter net class.
- Zone fills are not checked against the machine, and a dropped fill must be made again by KiCad.
- An incomplete board without `route.hopeless` may still be possible; the search is no proof.
- Current, heat and signal quality are not judged.
