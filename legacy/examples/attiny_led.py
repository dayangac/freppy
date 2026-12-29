from pcb import *

# ATtiny412 + LED — DRC-clean design
width = 0.9
height = 0.8
x = 1
y = 1
zt = 0
zb = -0.06
w = 0.015
mask = 0.004
border = 0.05

pcb = PCB(x, y, width, height, mask)

# IC rotated 90° — VCC/GND on left side for clean cap routing
IC1 = ATtiny412('ATtiny412')
pcb = IC1.add(pcb, x + 0.45, y + 0.38, angle=90)

# Decoupling cap left of IC, vertical — directly bridging VCC and GND
C1 = C_1206('C1\n1uF')
pcb = C1.add(pcb, x + 0.12, y + 0.38, angle=90)

# Current-limiting resistor below IC
R1 = R_1206('R1\n330')
pcb = R1.add(pcb, x + 0.5, y + 0.1)

# LED right of R1
LED1 = LED_1206('LED1\nred')
pcb = LED1.add(pcb, x + 0.75, y + 0.1)

# UPDI programming header top-right
J1 = header_UPDI('J1\nUPDI')
pcb = J1.add(pcb, x + 0.75, y + 0.62)

# --- Wiring ---
# C1 top → GND (pin 8)
pcb = wire(pcb, w, C1.pad[2], IC1.pad[8])

# C1 bottom → VCC (pin 1)
pcb = wire(pcb, w, C1.pad[1], IC1.pad[1])

# PA6 (pin 2) down to R1
pcb = wire(pcb, w, IC1.pad[2],
    point(IC1.pad[2].x, R1.pad[1].y),
    R1.pad[1])

# R1 → LED
pcb = wire(pcb, w, R1.pad[2], LED1.pad[1])

# LED cathode → GND: up above UPDI route, left, down to pin 8
pcb = wire(pcb, w, LED1.pad[2],
    point(LED1.pad[2].x, IC1.pad[8].y + 0.14),
    point(IC1.pad[8].x, IC1.pad[8].y + 0.14),
    IC1.pad[8])

# UPDI (pin 7) → header: right then up
pcb = wire(pcb, w, IC1.pad[7],
    point(J1.pad[1].x, IC1.pad[7].y),
    J1.pad[1])

# Board label
pcb.text('ATtiny LED', x + 0.25, y + 0.73, line=0.009, color=White)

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
