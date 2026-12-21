"""FSRS-7 parameter optimizer in pure Python, following fsrs-rs's FSRS-7 recipe:

- every review after a card's first is a training item (same-day ones included),
- items are weighted by recency (0.25 + 0.75 * rank^3, oldest to newest),
- loss = weighted binary cross-entropy + L2 pull toward the defaults scaled by
  fsrs-rs's PARAMS_STDDEV (weight 0.3333),
- Adam (lr 0.0118, betas 0.7/0.98), parameters clipped to fsrs-rs's bounds after
  every step,
- initial stabilities w0..w3 are first fitted per first rating,
- the result is kept only if its log loss beats the current parameters.

Gradients are exact (forward-mode dual numbers), like fsrs-rs's Dual35 trainer.
fsrs-rs's optional scheduling penalties are not included.
"""
import math
import random

from . import fsrs7
from .fsrs7 import Dual

MS_PER_DAY = 86_400_000
L2_WEIGHT = 0.3333
LR = 0.0118
BETA1, BETA2, EPS = 0.70, 0.98, 1e-8
PARAMS_STDDEV = [
    9999.0, 9999.0, 9999.0, 9999.0, 0.523, 0.2528, 0.4329, 0.2966, 0.2139, 0.2889, 0.1862, 0.175,
    0.3812, 0.3013, 0.9104, 0.3234, 0.2448, 0.3273, 0.1842, 0.1735, 0.4608, 0.311, 0.864, 0.0418,
    0.2596, 0.0798, 0.0682, 0.1282, 0.1397, 0.1407, 0.1489, 0.2, 0.15, 0.15,
]
INIT_S_MAX = 100.0


class Cancelled(Exception):
    pass


def clip(p):
    def c(x, lo, hi):
        if not math.isfinite(x):
            x = lo
        return min(max(x, lo), hi)
    s_min = fsrs7.S_MIN
    p[0] = c(p[0], s_min, INIT_S_MAX / 2)
    p[1] = c(p[1], p[0], INIT_S_MAX)
    p[2] = c(p[2], p[1], INIT_S_MAX)
    p[3] = c(p[3], p[2], INIT_S_MAX)
    bounds = {
        4: (1, 10), 5: (0.001, 4), 6: (0.1, 4),
        7: (0, 4), 8: (0, 1.2), 9: (0.3, 3), 10: (0.01, 1.5), 11: (0.1, 1), 12: (0, 3.5),
        13: (0, 1), 14: (1, 7),
        15: (0, 4), 16: (0, 2), 17: (0.5, 6), 18: (0.001, 1.5), 19: (0.001, 1), 20: (0, 5),
        21: (0, 1), 22: (1, 7),
        23: (0.01, 0.25), 24: (0.01, 0.95), 25: (0.2, 0.85),
        27: (0.01, 1), 28: (0.1, 1), 29: (0, 0.9), 30: (0.1, 1.1), 31: (0, 1),
        32: (0, 0.6), 33: (0, 0.6),
    }
    for i, (lo, hi) in bounds.items():
        p[i] = c(p[i], lo, hi)
    p[26] = c(p[26], max(p[25], 0.5), 0.99)
    return p


def build_dataset(histories, max_reviews=None, seed=42):
    """[(ratings, deltas, weights)] for complete histories with >= 2 reviews."""
    cards = []
    for h in histories.values():
        if h["complete"] and len(h["revs"]) >= 2:
            cards.append(h["revs"])
    rng = random.Random(seed)
    if max_reviews:
        rng.shuffle(cards)
        kept, n = [], 0
        for revs in cards:
            if n >= max_reviews:
                break
            kept.append(revs)
            n += len(revs) - 1
        cards = kept
    # recency rank over all items, oldest first
    stamps = sorted(rid for revs in cards for rid, _ in revs[1:])
    count = len(stamps)
    rank = {rid: i for i, rid in enumerate(stamps)}
    denom = max(count - 1, 1)
    data = []
    for revs in cards:
        ratings = [e for _, e in revs]
        deltas = [0.0] + [(revs[i][0] - revs[i - 1][0]) / MS_PER_DAY for i in range(1, len(revs))]
        weights = [0.0] + [0.25 + 0.75 * (rank[revs[i][0]] / denom) ** 3 for i in range(1, len(revs))]
        data.append((ratings, deltas, weights))
    return data


def _card_loss(w, card):
    """Weighted BCE summed over one card's items (works for floats or Duals)."""
    ratings, deltas, weights = card
    st = fsrs7.init_state(w, ratings[0])
    loss = 0.0
    for i in range(1, len(ratings)):
        r = fsrs7.retrievability(w, deltas[i], st)
        r = min(max(r, 1e-6), 1 - 1e-6)
        y = ratings[i] > 1
        loss = loss - weights[i] * fsrs7.dlog(r if y else 1 - r)
        st = fsrs7.step(w, st, deltas[i], ratings[i])
    return loss


def evaluate(w, data):
    """Weighted log loss."""
    total = sum(_card_loss(w, c) for c in data)
    wsum = sum(sum(c[2]) for c in data)
    return total / wsum if wsum else float("nan")


def _fit_initial_stability(w, data):
    """Grid-fit w0..w3 on each card's second review (like fsrs-rs's pretrain)."""
    w = list(w)
    grid = [10 ** (k / 20) for k in range(-40, 41)]  # 0.01 .. 100 days
    for r in range(1, 5):
        items = []
        for ratings, deltas, weights in data:
            if ratings[0] == r:
                items.append((deltas[1], ratings[1] > 1, weights[1]))
        if len(items) < 20:
            continue
        d0 = min(max(fsrs7._init_d(w, r), 1), 10)
        best, best_loss = w[r - 1], float("inf")
        for s in grid:
            st = (s, 0.8 * s, d0)
            loss = 0.0
            for t, y, wt in items:
                p = min(max(fsrs7.retrievability(w, t, st), 1e-6), 1 - 1e-6)
                loss -= wt * math.log(p if y else 1 - p)
            if loss < best_loss:
                best, best_loss = s, loss
        w[r - 1] = best
    return clip(w)


def optimize(data, start=None, epochs=5, batch_items=512, progress=None, seed=42):
    """Returns (params, loss_before, loss_after, used_new)."""
    if not data:
        raise ValueError("not enough review history to optimize")
    start = list(start or fsrs7.DEFAULT_PARAMETERS)
    loss_before = evaluate(start, data)
    defaults = fsrs7.DEFAULT_PARAMETERS

    w = _fit_initial_stability(list(defaults), data)
    total_items = sum(len(c[0]) - 1 for c in data)
    m = [0.0] * 34
    v = [0.0] * 34
    t_step = 0
    rng = random.Random(seed)
    order = list(range(len(data)))
    done_items, all_items = 0, total_items * epochs

    for _ in range(epochs):
        rng.shuffle(order)
        batch, n = [], 0
        for idx in order + [None]:
            if idx is not None:
                batch.append(data[idx])
                n += len(data[idx][0]) - 1
                if n < batch_items:
                    continue
            if not batch:
                break
            wd = [Dual.var(x, i) for i, x in enumerate(w)]
            grad = [0.0] * 34
            wsum = 0.0
            for card in batch:
                l = _card_loss(wd, card)
                if isinstance(l, Dual):
                    for i, g in enumerate(l.g):
                        grad[i] += g
                wsum += sum(card[2])
            grad = [g / max(wsum, 1e-9) for g in grad]
            # L2 toward defaults, spread over the whole dataset
            for i in range(34):
                grad[i] += L2_WEIGHT * 2 * (w[i] - defaults[i]) / PARAMS_STDDEV[i] ** 2 / total_items
            t_step += 1
            for i in range(34):
                g = grad[i] if math.isfinite(grad[i]) else 0.0
                m[i] = BETA1 * m[i] + (1 - BETA1) * g
                v[i] = BETA2 * v[i] + (1 - BETA2) * g * g
                mh = m[i] / (1 - BETA1 ** t_step)
                vh = v[i] / (1 - BETA2 ** t_step)
                w[i] -= LR * mh / (math.sqrt(vh) + EPS)
            w = clip(w)
            done_items += n
            if progress and progress(done_items, all_items) is False:
                raise Cancelled()
            batch, n = [], 0

    w = [round(x, 4) for x in w]
    loss_after = evaluate(w, data)
    if loss_after < loss_before:
        return w, loss_before, loss_after, True
    return start, loss_before, loss_after, False
