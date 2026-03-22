from pcb import *

# Hall Effect Sensor Board — 1x6 connector + SOT23 Hall sensor
width = 0.8
height = 0.75
x = 1
y = 1
zt = 0
zb = -0.06
w = 0.015
mask = 0.004
border = 0.05

pcb = PCB(x, y, width, height, mask)

# 1x6 connector at bottom, horizontal
J1 = header_FTDI('J1\nconn')
pcb = J1.add(pcb, x + 0.35, y + 0.15, angle=90)

# SOT23 Hall effect sensor top-right
H1 = Hall_SOT23('H1\nhall')
pcb = H1.add(pcb, x + 0.55, y + 0.5)

# Connector pin 1 (leftmost) → Hall VCC (pin 1)
pcb = wire(pcb, w, J1.pad[1],
    point(J1.pad[1].x, H1.pad[1].y),
    H1.pad[1])

# Connector pin 4 (middle-right) → Hall GND (pin 2)
pcb = wire(pcb, w, J1.pad[4],
    point(J1.pad[4].x, H1.pad[2].y),
    H1.pad[2])

# Connector pin 6 (rightmost) → Hall OUT (pin 3) via U-route
pcb = wire(pcb, w, J1.pad[6],
    point(J1.pad[6].x, y + 0.05),
    point(x + 0.7, y + 0.05),
    point(x + 0.7, H1.pad[3].y),
    H1.pad[3])

pcb.text('HALL', x + 0.12, y + 0.67, line=0.012, color=White)
pcb.text('EFFECT', x + 0.38, y + 0.67, line=0.012, color=White)

# --- Output ---
outputs = {}
outputs["function"] = add(add(color(Tan, pcb.board), pcb.labels),
    add(color(White, pcb.exterior), color(Blue, pcb.holes)))
outputs["layers"] = [zb, zt]
outputs["xmin"] = x - border
outputs["xmax"] = x + width + border
outputs["ymin"] = y - border
outputs["ymax"] = y + height + border
outputs["mm_per_unit"] = 25.4
outputs["type"] = "RGB"
