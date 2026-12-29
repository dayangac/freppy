#!/usr/bin/env python3
#
# frep_multicore.py
#    functional representation solver (multicore)
#
# usage:
#    pcb.py | frep_multicore.py [dpi [filename]]
#
# Designed by Emre Dayangac
#

import json, sys, os
import multiprocessing as mp
from numpy import *
from PIL import Image

#
# read input
#

frep = json.load(sys.stdin)

#
# check arguments
#

if frep['type'] != 'RGB':
    print('types other than RGB not (yet) supported')
    sys.exit(1)

if len(sys.argv) == 1:
    print('output to out.png at 100 DPI')
    filename = 'out.png'
    dpi = 100
elif len(sys.argv) == 2:
    dpi = int(sys.argv[1])
    filename = 'out.png'
    print(f'output to out.png at {dpi} DPI')
elif len(sys.argv) >= 3:
    dpi = int(sys.argv[1])
    filename = sys.argv[2]
    print(f'output to {filename} at {dpi} DPI')

#
# evaluate — split rows across cores
#

num_cores = os.cpu_count() or 1
print(f'evaluating ({num_cores} cores)')

xmin = frep['xmin']
xmax = frep['xmax']
ymin = frep['ymin']
ymax = frep['ymax']
units = float(frep['mm_per_unit'])
delta = (25.4 / dpi) / units

x = arange(xmin, xmax, delta)
y_all = flip(arange(ymin, ymax, delta), 0)
ny = y_all.size
nx = x.size

# Split y-rows into chunks for each core
def _eval_chunk(args):
    y_chunk, x_arr, layers, func_str = args
    X = outer(ones(y_chunk.size), x_arr)
    Y = outer(y_chunk, ones(x_arr.size))
    if len(layers) == 1:
        Z = layers[0]
        f = eval(func_str).astype(uint32)
    else:
        f = zeros((y_chunk.size, x_arr.size), dtype=uint32)
        zmin = min(layers)
        zmax = max(layers)
        for Z in layers:
            i = int(255 * (Z - zmin) / (zmax - zmin)) | (255 << 8) | (255 << 16)
            flayer = i & eval(func_str).astype(uint32)
            f = f + flayer
    return f

# Build chunks
chunk_size = max(1, ny // num_cores)
chunks = []
for start in range(0, ny, chunk_size):
    end = min(start + chunk_size, ny)
    chunks.append((y_all[start:end], x, frep['layers'], frep['function']))

if num_cores > 1 and ny > num_cores:
    with mp.Pool(num_cores) as pool:
        results = pool.map(_eval_chunk, chunks)
else:
    results = [_eval_chunk(c) for c in chunks]

for Z in frep['layers']:
    print("   z =", Z)

f = concatenate(results, axis=0)

#
# construct image
#

m = zeros((ny, nx, 3), dtype=uint8)
m[:, :, 0] = (f & 255)
m[:, :, 1] = ((f >> 8) & 255)
m[:, :, 2] = ((f >> 16) & 255)
im = Image.fromarray(m, 'RGB')
im.save(filename, dpi=[dpi, dpi])
print(f'saved: {filename}')
