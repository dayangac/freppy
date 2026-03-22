# Run Script — Technical Documentation

`run.py` is a CLI runner that executes PCB design scripts and renders them to PNG. It solves two problems that make raw `python3 design.py | python3 frep.py` painful:

1. **Import path** — design scripts in subfolders can't find `pcb.py`
2. **Mask propagation** — `pcb.py`'s `PCB.add()` reads a bare `mask` variable from module scope

## Usage

```bash
python3 run.py <design.py> [dpi]
```

- `design.py` — path to a PCB design script (can be anywhere)
- `dpi` — render resolution (default 500)

## Output

Two PNGs are created **in the same folder** as the design file:

| File | Contents |
|------|----------|
| `design.png` | Full render — copper (Tan), labels (Red/Green), exterior (White), holes (Blue) |
| `design_traces.png` | Copper traces (Tan) + user text (White) only — no component labels |

The traces-only render is useful for documentation and clean board images.

## How It Works

### 1. Namespace Setup

Same `_ModuleProxyDict` pattern as the MCP server — builds a dict with all `pcb.py` exports and propagates `mask` writes to the pcb module.

### 2. PCB Subclass for User Text Tracking

Component labels (Red/Green text like "R1", "VCC", "PA6") and user text (White text from `pcb.text()`) are both stored in `pcb.labels` — a single combined FRep string. They can't be separated after the fact.

The runner subclasses `PCB` to intercept `pcb.text()` calls and store user text separately in `pcb.user_text`:

```python
class _TrackedPCB(OrigPCB):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user_text = false

    def text(self, s, x, y, line=0.01, color=White):
        super().text(s, x, y, line=line, color=color)
        self.user_text = add(self.user_text,
            text(s, x, y, line=line, color=color).shape)
```

The traces render uses `pcb.board` + `pcb.user_text`, skipping `pcb.labels`.

### 3. Code Stripping

Design scripts may contain `from pcb import *`, `import json`, `json.dump(outputs, sys.stdout)`, etc. The runner strips these lines before `exec()` since it provides its own namespace and handles output directly.

### 4. Rendering

Spawns `frep.py` as a subprocess, piping the `outputs` dict as JSON to stdin:

```python
subprocess.run(
    [sys.executable, frep_py, dpi, filename],
    input=json.dumps(out_dict), text=True
)
```

This is done twice — once for the full render, once for traces-only.

## Design Script Format

Scripts used with `run.py` should be minimal:

```python
from pcb import *

mask = 0.004
pcb = PCB(1, 1, 0.8, 0.6, mask)

R1 = R_1206('R1\n10k')
pcb = R1.add(pcb, 1.3, 1.3)

# ... wiring ...

outputs = {}
outputs["function"] = add(color(Tan, pcb.board), pcb.labels)
outputs["layers"] = [0]
# ... bounds ...
```

The `from pcb import *` and any `json.dump` lines are stripped automatically. The script just needs to define `pcb` and `outputs`.
