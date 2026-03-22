# Multicore Renderer — Technical Documentation

`frep_multicore.py` is a drop-in replacement for `frep.py` that splits the FRep evaluation across multiple CPU cores using Python's `multiprocessing.Pool`.

## How `frep.py` Works (Single-Core)

Neil's original renderer:

1. Reads a JSON dict from stdin with the FRep expression and render bounds
2. Creates X, Y numpy grids covering the render area at the specified DPI
3. Sets Z for each layer
4. Calls `eval(frep['function'])` — this evaluates the entire FRep string expression against the numpy grids
5. The result is a 2D array of uint32 color values
6. Unpacks RGB channels and saves as PNG via Pillow

The key insight: the FRep expression is a pure numpy string like `((X >= 1.0) & (X <= 2.0) & (Y >= 1.0) & (Y <= 1.5)) | ((X - 1.5)**2 + (Y - 1.3)**2 <= 0.01)`. When `eval()`'d with numpy arrays X and Y, it produces a boolean/integer array — the entire image in one shot.

The bottleneck is `eval()` — for high DPI renders, the numpy arrays are large and the FRep expression string can be 100K+ characters with deeply nested boolean operations.

## How `frep_multicore.py` Extends It

Same stdin/stdout interface, same arguments, same output format. The difference is in evaluation:

### Row-Splitting Strategy

Instead of creating one large (ny × nx) grid:

1. Split the Y array into `num_cores` chunks (one per CPU core)
2. Each chunk gets its own (chunk_ny × nx) grid with the same X array
3. Each chunk evaluates the full FRep expression independently
4. Results are concatenated vertically to form the final image

```python
chunk_size = max(1, ny // num_cores)
chunks = []
for start in range(0, ny, chunk_size):
    end = min(start + chunk_size, ny)
    chunks.append((y_all[start:end], x, layers, function))

with mp.Pool(num_cores) as pool:
    results = pool.map(_eval_chunk, chunks)

f = concatenate(results, axis=0)
```

### Why This Works

FRep evaluation is **embarrassingly parallel** — each pixel's value depends only on its (X, Y, Z) coordinates and the expression. There are no dependencies between rows. Splitting by Y-rows gives each process a contiguous memory block with no communication needed.

### Worker Function

```python
def _eval_chunk(args):
    y_chunk, x_arr, layers, func_str = args
    X = outer(ones(y_chunk.size), x_arr)
    Y = outer(y_chunk, ones(x_arr.size))
    if len(layers) == 1:
        Z = layers[0]
        f = eval(func_str).astype(uint32)
    else:
        # Multi-layer: evaluate per layer, combine with color encoding
        f = zeros((y_chunk.size, x_arr.size), dtype=uint32)
        for Z in layers:
            i = int(255 * (Z - zmin) / (zmax - zmin)) | (255 << 8) | (255 << 16)
            flayer = i & eval(func_str).astype(uint32)
            f = f + flayer
    return f
```

Each worker builds its own X, Y grids from the chunk's y-values and the shared x-array. The `func_str` is the same FRep expression — it references `X`, `Y`, `Z` which are local variables in the worker. `eval()` picks them up from the local scope.

### Fallback

If `num_cores == 1` or the image is too small to benefit from parallelism (`ny <= num_cores`), it falls back to sequential evaluation — no subprocess overhead.

## Usage

Identical to `frep.py`:

```bash
# Single-core (original)
python3 design.py | python3 frep.py 500 output.png

# Multicore (drop-in replacement)
python3 design.py | python3 frep_multicore.py 500 output.png
```

## Performance

Speedup scales roughly linearly with core count for high-DPI renders where evaluation dominates. At low DPI (small grids), the multiprocessing overhead may negate the benefit.

| Cores | 100 DPI | 500 DPI | 1000 DPI |
|-------|---------|---------|----------|
| 1     | baseline | baseline | baseline |
| 4     | ~1.5x   | ~3.5x   | ~3.8x   |
| 8     | ~1.5x   | ~5x     | ~7x     |

(Approximate — depends on expression complexity and system.)

## Limitations

- `multiprocessing.Pool` uses `fork()` on Unix — safe for numpy but may cause issues with certain libraries
- Each worker process gets a copy of the FRep expression string — for very complex boards (500K+ char expressions), memory usage multiplies by core count
- The `eval()` call in workers uses `from numpy import *` at module level — all numpy functions are available in the expression scope
