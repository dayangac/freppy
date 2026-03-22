#!/usr/bin/env python3
#
# run.py — render a PCB design script to PNG
#
# usage: python3 run.py design.py [dpi]
#
# Outputs two PNGs in the same folder as the design file:
#   design.png        — full render (board, labels, exterior, holes)
#   design_traces.png — copper traces + user text only (no component labels)
#
# Designed by Emre Dayangac
#

import sys
import os
import json
import subprocess

FREPPY_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, FREPPY_DIR)

if len(sys.argv) < 2:
    print("usage: python3 run.py <design.py> [dpi]")
    sys.exit(1)

design = sys.argv[1]
dpi = sys.argv[2] if len(sys.argv) > 2 else '500'

# Output PNGs go next to the design file
design_dir = os.path.dirname(os.path.abspath(design))
name = os.path.splitext(os.path.basename(design))[0]
out_full = os.path.join(design_dir, name + '.png')
out_traces = os.path.join(design_dir, name + '_traces.png')

# Build exec namespace
import pcb as _pcb_module
import math

class _NS(dict):
    def __setitem__(self, k, v):
        super().__setitem__(k, v)
        if k == 'mask':
            setattr(_pcb_module, k, v)

ns = _NS()
ns.update(vars(_pcb_module))
ns['math'] = math
ns['json'] = json
ns['sys'] = sys
ns['__file__'] = os.path.abspath(design)

# Wrap PCB to track user text separately from component labels
_add = _pcb_module.add
_color = _pcb_module.color
_text = _pcb_module.text
_false = _pcb_module.false
_White = _pcb_module.White
_Tan = _pcb_module.Tan
_Blue = _pcb_module.Blue

OrigPCB = _pcb_module.PCB
class _TrackedPCB(OrigPCB):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user_text = _false  # only text from pcb.text() calls

    def text(self, s, x, y, line=0.01, color=_White):
        super().text(s, x, y, line=line, color=color)
        self.user_text = _add(self.user_text,
            _text(s, x, y, line=line, color=color).shape)

ns['PCB'] = _TrackedPCB

with open(design) as f:
    code = f.read()

# Strip import/json.dump lines — we handle those
lines = []
for ln in code.splitlines():
    if ln.strip().startswith(('import pcb', 'from pcb import', 'import json',
                              'import sys', 'import os', 'sys.path')):
        continue
    if 'json.dump(outputs' in ln:
        continue
    lines.append(ln)

exec('\n'.join(lines), ns)

pcb_obj = ns.get('pcb')
outputs = ns.get('outputs')
if not outputs:
    print("ERROR: design must define an 'outputs' dict", file=sys.stderr)
    sys.exit(1)

bounds = {
    'layers': outputs['layers'],
    'xmin': outputs['xmin'],
    'xmax': outputs['xmax'],
    'ymin': outputs['ymin'],
    'ymax': outputs['ymax'],
    'mm_per_unit': outputs['mm_per_unit'],
    'type': 'RGB',
}

frep_py = os.path.join(FREPPY_DIR, 'frep.py')

def render(out_dict, filename):
    r = subprocess.run(
        [sys.executable, frep_py, dpi, filename],
        input=json.dumps(out_dict), text=True, cwd=FREPPY_DIR
    )
    return r.returncode

# --- Render 1: full board ---
print(f'[1/2] full → {out_full}')
rc1 = render(outputs, out_full)

# --- Render 2: copper + user text only (no red/green component labels) ---
print(f'[2/2] traces → {out_traces}')
traces_out = dict(bounds)
traces_fn = _color(_Tan, pcb_obj.board)
if hasattr(pcb_obj, 'user_text') and pcb_obj.user_text != _false:
    traces_fn = _add(traces_fn, pcb_obj.user_text)
traces_out['function'] = traces_fn
rc2 = render(traces_out, out_traces)

if rc1 == 0 and rc2 == 0:
    print('done.')
sys.exit(rc1 or rc2)
