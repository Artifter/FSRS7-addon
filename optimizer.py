"""FSRS-7 parameter optimizer in pure Python, following fsrs-rs's FSRS-7 training
(src/training.rs, training_v7.rs at the revision JSchoreels/anki pins):

- every review after a card's first is a training item (same-day ones included),
  no outlier filter, at most 256 reviews of history per item;
- items are weighted by recency in review-time order:
  0.0667 + 0.9333 * (i / n) ** 11.25 (0-based i, n items);
- no pre-training: it starts from the default parameters;
- batches: whole cards sorted by length, up to 512 predictions each, in a
  shuffled order every epoch; 9 epochs;
- per batch: the summed weighted binary cross-entropy plus an L2 pull toward
  the starting parameters, scaled by fsrs-rs's PARAMS_STDDEV, weight 0.3333 and
  batch size / dataset size;
- Adam (betas 0.7/0.98) with a cosine-annealed learning rate from 0.0118 over
  all steps; parameters clipped to fsrs-rs's bounds after every step;
- the result is kept only if its log loss beats the current parameters.

Gradients are exact (forward-mode dual numbers). fsrs-rs's optional schedule
penalties are off, as in the Anki fork. The random batch order differs from
fsrs-rs's, so results agree closely but not to the last digit.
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
EPOCHS = 9
BATCH_ITEMS = 512
MAX_SEQ_LEN = 256
P_CLAMP = 1e-5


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
    cards = [revs[:MAX_SEQ_LEN] for revs in cards]
    # recency over all items in review-time order (fsrs-rs fsrs7_recency_weight)
    stamps = sorted(rid for revs in cards for rid, _ in revs[1:])
    count = max(len(stamps), 1)
    rank = {rid: i for i, rid in enumerate(stamps)}
    data = []
    for revs in cards:
        ratings = [e for _, e in revs]
        deltas = [0.0] + [(revs[i][0] - revs[i - 1][0]) / MS_PER_DAY for i in range(1, len(revs))]
        weights = [0.0] + [recency_weight(rank[revs[i][0]], count) for i in range(1, len(revs))]
        data.append((ratings, deltas, weights))
    return data


def recency_weight(index, count):
    return 0.0667 + 0.9333 * (index / max(count, 1)) ** 11.25


def _card_loss(w, card):
    """Weighted BCE summed over one card's items (works for floats or Duals)."""
    ratings, deltas, weights = card
    st = fsrs7.init_state(w, ratings[0])
    loss = 0.0
    for i in range(1, len(ratings)):
        r = fsrs7.retrievability(w, deltas[i], st)
        r = min(max(r, P_CLAMP), 1 - P_CLAMP)
        y = ratings[i] > 1
        loss = loss - weights[i] * fsrs7.dlog(r if y else 1 - r)
        st = fsrs7.step(w, st, deltas[i], ratings[i])
    return loss


def evaluate(w, data):
    """Weighted log loss."""
    total = sum(_card_loss(w, c) for c in data)
    wsum = sum(sum(c[2]) for c in data)
    return total / wsum if wsum else float("nan")


def _batches(data, batch_items=BATCH_ITEMS):
    """fsrs-rs build_windowed_batches: whole cards sorted by length (stable), a
    batch closed before it would exceed `batch_items` predictions."""
    order = sorted(range(len(data)), key=lambda i: len(data[i][0]))
    batches, current, n = [], [], 0
    for i in order:
        k = len(data[i][0]) - 1
        if current and n + k > batch_items:
            batches.append((current, n))
            current, n = [], 0
        current.append(i)
        n += k
    if current:
        batches.append((current, n))
    return batches


class _CosineLR:
    """fsrs-rs CosineAnnealingLR (eta_min 0): step() gives the rate for each step."""

    def __init__(self, t_max, init_lr):
        self.t_max, self.init_lr, self.count, self.lr = float(t_max), init_lr, -1.0, init_lr

    def step(self):
        self.count += 1.0
        t, T = self.count, self.t_max
        if t == 0:
            self.lr = self.init_lr
        elif (t - 1 - T) % (2 * T) == 0:
            self.lr = self.init_lr * (1 - math.cos(math.pi / T)) / 2
        else:
            self.lr = (1 + math.cos(math.pi * t / T)) / (1 + math.cos(math.pi * (t - 1) / T)) * self.lr
        return self.lr


def optimize(data, start=None, epochs=EPOCHS, batch_items=BATCH_ITEMS, progress=None, seed=42):
    """Returns (params, loss_before, loss_after, used_new)."""
    if not data:
        raise ValueError("not enough review history to optimize")
    start = list(start or fsrs7.DEFAULT_PARAMETERS)
    loss_before = evaluate(start, data)

    w = list(fsrs7.DEFAULT_PARAMETERS)  # FSRS-7 has no pre-training
    anchor = list(w)
    total_items = sum(len(c[0]) - 1 for c in data)
    batches = _batches(data, batch_items)
    schedule = _CosineLR(len(batches) * epochs, LR)
    m = [0.0] * 34
    v = [0.0] * 34
    t_step = 0
    rng = random.Random(seed)
    order = list(range(len(batches)))
    done_items, all_items = 0, total_items * epochs

    for _ in range(epochs):
        rng.shuffle(order)
        for b in order:
            members, n = batches[b]
            wd = [Dual.var(x, i) for i, x in enumerate(w)]
            grad = [0.0] * 34
            for idx in members:  # summed weighted BCE, as fsrs-rs windowed_grad
                l = _card_loss(wd, data[idx])
                if isinstance(l, Dual):
                    for i, g in enumerate(l.g):
                        grad[i] += g
            scale = L2_WEIGHT * n / max(total_items, 1)
            for i in range(34):
                grad[i] += 2 * (w[i] - anchor[i]) / PARAMS_STDDEV[i] ** 2 * scale
            lr = schedule.step()
            t_step += 1
            for i in range(34):
                g = grad[i] if math.isfinite(grad[i]) else 0.0
                m[i] = BETA1 * m[i] + (1 - BETA1) * g
                v[i] = BETA2 * v[i] + (1 - BETA2) * g * g
                mh = m[i] / (1 - BETA1 ** t_step)
                vh = v[i] / (1 - BETA2 ** t_step)
                w[i] -= lr * mh / (math.sqrt(vh) + EPS)
            w = clip(w)
            done_items += n
            if progress and progress(done_items, all_items) is False:
                raise Cancelled()

    w = [round(x, 4) for x in w]
    loss_after = evaluate(w, data)
    if loss_after < loss_before:
        return w, loss_before, loss_after, True
    return start, loss_before, loss_after, False
