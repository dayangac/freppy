#include <math.h>
#include <stdint.h>

#define EXPORT __attribute__((visibility("default")))
#ifdef _WIN32
#undef EXPORT
#define EXPORT __declspec(dllexport)
#endif

enum { NONE = 0, FOUND = 1, PAUSED = 2, FULL = 3 };

typedef struct {
    double f, g;
    int64_t cell, head;
} Entry;

static int less(const Entry *a, const Entry *b) {
    if (a->f != b->f) return a->f < b->f;
    if (a->g != b->g) return a->g < b->g;
    if (a->cell != b->cell) return a->cell < b->cell;
    return a->head < b->head;
}

static int64_t push(Entry *heap, int64_t size, Entry e) {
    int64_t k = size;
    while (k) {
        int64_t up = (k - 1) >> 1;
        if (!less(&e, &heap[up])) break;
        heap[k] = heap[up];
        k = up;
    }
    heap[k] = e;
    return size + 1;
}

static int64_t pop(Entry *heap, int64_t size, Entry *top) {
    *top = heap[0];
    Entry last = heap[--size];
    int64_t k = 0;
    for (;;) {
        int64_t low = 2 * k + 1;
        if (low >= size) break;
        if (low + 1 < size && less(&heap[low + 1], &heap[low])) low++;
        if (!less(&heap[low], &last)) break;
        heap[k] = heap[low];
        k = low;
    }
    heap[k] = last;
    return size;
}

static double guess(int64_t cell, int64_t n, int64_t width, int64_t gx, int64_t gy, double weight) {
    const double k = sqrt(2.0) - 2;
    int64_t c = cell % n, dx = c % width - gx, dy = c / width - gy;
    if (dx < 0) dx = -dx;
    if (dy < 0) dy = -dy;
    return weight * ((double)(dx + dy) + k * (double)(dx < dy ? dx : dy));
}

/* The loop of find_path, at most `budget` cells at a time. state keeps the heap size, the cell
   where the search ended, and the budget left. */
EXPORT int64_t search(
    const double *cost, const double *via, int64_t n, int64_t width, const int64_t *starts,
    const double *start_costs, int64_t start_count, const int64_t *goals, int64_t goal_count,
    int64_t gx, int64_t gy, const int64_t *offsets, const double *lengths, const int64_t *dirs,
    const double *turns, const int64_t *counts, double weight, Entry *heap, int64_t room,
    double *best, int64_t *parent, uint8_t *done, uint8_t *target, int64_t *state, int64_t budget) {
    int64_t size = state[0];
    if (size < 0) {
        size = 0;
        for (int64_t a = 0; a < goal_count; a++) target[goals[a]] = 1;
        for (int64_t a = 0; a < start_count; a++) {
            Entry e = {start_costs[a] + guess(starts[a], n, width, gx, gy, weight), start_costs[a],
                       starts[a], 8};
            best[starts[a]] = start_costs[a];
            size = push(heap, size, e);
        }
    }
    while (size) {
        if (size + 9 >= room || budget == 0) {
            state[0] = size;
            state[2] = budget;
            return budget == 0 ? PAUSED : FULL;
        }
        Entry top;
        size = pop(heap, size, &top);
        int64_t i = top.cell;
        if (done[i]) continue;
        done[i] = 1;
        if (target[i]) {
            state[1] = i;
            state[2] = budget;
            return FOUND;
        }
        budget--;
        int64_t row = (i < n ? 0 : 9) + top.head;
        for (int64_t m = row * 8; m < row * 8 + counts[row]; m++) {
            int64_t j = i + offsets[m];
            double c = cost[j];
            if (c == INFINITY || done[j]) continue;
            double fresh = top.g + lengths[m] * c + turns[m];
            if (fresh < best[j]) {
                best[j] = fresh;
                parent[j] = i;
                Entry e = {fresh + guess(j, n, width, gx, gy, weight), fresh, j, dirs[m]};
                size = push(heap, size, e);
            }
        }
        if (via) {
            double c = via[i % n];
            if (c != INFINITY) {
                int64_t j = i >= n ? i % n : i % n + n;
                double fresh = top.g + c;
                if (!done[j] && cost[j] != INFINITY && fresh < best[j]) {
                    best[j] = fresh;
                    parent[j] = i;
                    Entry e = {fresh + guess(j, n, width, gx, gy, weight), fresh, j, 8};
                    size = push(heap, size, e);
                }
            }
        }
    }
    state[2] = budget;
    return NONE;
}
