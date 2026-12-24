"""FSRS-7 parameter optimizer in pure Python, following fsrs-rs's FSRS-7 training
(src/training.rs, training_v7.rs as of e289a7a, with the settings introduced in
d069258 on 13 December 2026):

- every review after a card's first is a training item (same-day ones included),
  no outlier filter, at most 1024 reviews of history per item;
- items are weighted by recency in review-time order:
  0.0667 + 0.9333 * (i / n) ** 11.25 (0-based i, n items);
- no pre-training: it starts from the default parameters;
- batches: whole cards sorted by length, up to 192 predictions each, in a
  shuffled order every pass;
- at most 400 steps (one per batch) and at most 9 passes, whichever ends first;
- per batch: the summed weighted binary cross-entropy, plus the schedule
  penalties below scaled by batch size / dataset size;
- NAdam (betas 0.7/0.98) with a cosine-annealed learning rate from 0.024 over
  all steps, and a decoupled pull toward the starting parameters (weight decay
  0.0008 / PARAMS_STDDEV ** 2); parameters clipped to fsrs-rs's bounds after
  every step;
- the result is judged by its log loss as fsrs-rs's `evaluate` reports it
  (recency weights 0.25 + 0.75 * x ** 3).

The random batch order differs from fsrs-rs's, so with more than one batch the
results are close but not identical. With the same order they are, except that a
parameter exactly at its bound keeps its gradient here: fsrs-rs loses it by
rounding (tests/test_optimizer.py).
"""
import math
import random

from . import fsrs7

MS_PER_DAY = 86_400_000
LR = 0.024
WEIGHT_DECAY = 8e-4
BETA1, BETA2, EPS = 0.70, 0.98, 1e-8
PARAMS_STDDEV = [
    9999.0, 9999.0, 9999.0, 9999.0, 0.523, 0.2528, 0.4329, 0.2966, 0.2139, 0.2889, 0.1862, 0.175,
    0.3812, 0.3013, 0.9104, 0.3234, 0.2448, 0.3273, 0.1842, 0.1735, 0.4608, 0.311, 0.864, 0.0418,
    0.2596, 0.0798, 0.0682, 0.1282, 0.1397, 0.1407, 0.1489, 0.2, 0.15, 0.15,
]
INIT_S_MAX = 100.0
EPOCHS = 9
MAX_STEPS = 400
BATCH_ITEMS = 192
MAX_SEQ_LEN = 1024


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


def usable(histories, max_reviews=None, seed=42):
    """The answers of the cards to train on: complete histories with >= 2 reviews, a
    random part of them if there are more reviews than max_reviews."""
    cards = [h["revs"] for h in histories.values() if h["complete"] and len(h["revs"]) >= 2]
    if max_reviews and sum(len(revs) - 1 for revs in cards) > max_reviews:
        random.Random(seed).shuffle(cards)
        kept, n = [], 0
        for revs in cards:
            if n >= max_reviews:
                break
            kept.append(revs)
            n += len(revs) - 1
        cards = kept
    return cards


def build_dataset(histories, max_reviews=None, seed=42):
    """[(ratings, days since the previous review, training weights, evaluation
    weights)] for the usable histories."""
    cards = usable(histories, max_reviews, seed)
    # recency: position of each item among all items in review-time order
    stamps = sorted(rid for revs in cards for rid, _ in revs[1:])
    n = len(stamps)
    train = dict(zip(stamps, (recency_weight(i, n) for i in range(n))))
    evaluation = dict(zip(stamps, (0.25 + 0.75 * (i / max(n - 1, 1)) ** 3 for i in range(n))))
    data = []
    for revs in cards:
        ids = [rid for rid, _ in revs[:MAX_SEQ_LEN]]
        data.append(([rating for _, rating in revs[:MAX_SEQ_LEN]],
                     [0.0] + [(b - a) / MS_PER_DAY for a, b in zip(ids, ids[1:])],
                     [0.0] + [train[rid] for rid in ids[1:]],
                     [0.0] + [evaluation[rid] for rid in ids[1:]]))
    return data


def recency_weight(index, count):
    """fsrs-rs fsrs7_recency_weight."""
    return 0.0667 + 0.9333 * (index / max(count, 1)) ** 11.25


def evaluate(w, data):
    """Log loss as fsrs-rs's `evaluate` reports it."""
    log, retrievability, step = math.log, fsrs7.retrievability, fsrs7.step
    loss = total = 0.0
    for ratings, deltas, _, weights in data:
        st = fsrs7.init_state(w, ratings[0])
        last = len(ratings) - 1
        for i in range(1, last + 1):
            p = min(max(retrievability(w, deltas[i], st), 0.0001), 0.9999)
            loss -= weights[i] * log(p if ratings[i] > 1 else 1 - p)
            total += weights[i]
            if i < last:
                st = step(w, st, deltas[i], ratings[i])
    return loss / total if total else float("nan")


def batch_loss_grad(w, cards):
    """Summed weighted log loss of `cards` and its gradient (34 floats).

    Reverse mode, like fsrs-rs's analytic_v7.rs `reverse`: one forward sweep per
    card that keeps the intermediate values, one backward sweep that turns them
    into all 34 derivatives at once. Written out flat with local variables
    because function calls and attribute lookups dominate in pure Python.
    `fsrs7.py` is the readable version of the same formulas; tests/test_math.py
    checks this against it (forward-mode derivatives) and against fsrs-rs.
    """
    exp, log = math.exp, math.log
    s_min, s_max = fsrs7.S_MIN, fsrs7.S_MAX
    (_, _, _, _, w4, w5, w6, w7, w8, w9, w10, w11, w12, w13, w14, w15, w16, w17, w18, w19, w20,
     w21, w22, w23, w24, w25, w26, w27, w28, w29, w30, w31, w32, w33) = w
    g_init = [0.0, 0.0, 0.0, 0.0]
    (g4, g5, g6, g7, g8, g9, g10, g11, g12, g13, g14, g15, g16, g17, g18, g19, g20, g21, g22, g23,
     g24, g25, g26, g27, g28, g29, g30, g31, g32, g33) = (0.0,) * 30

    # the same for every review
    e31, e32, e33 = w31 - 0.5, w32 - 0.3, w33 - 0.3
    log25, log26 = log(w25), log(w26)
    dec2 = -min(max(w24, 0.01), 0.95)
    p26 = exp(log26 / dec2)
    factor2 = p26 - 1.0
    pre_slow, pre_fast = exp(w7 - 1.5), exp(w15 - 1.5)
    exp3w5 = exp(3.0 * w5)
    d_base = (w4 - exp3w5 + 1.0) * 0.01
    first = []  # (slow, fast, d, slow open, fast open, d open, exp) per first rating
    for r in range(1, 5):
        s0, x = w[r - 1], exp(w5 * (r - 1))
        d0 = w4 - x + 1.0
        first.append((min(max(s0, s_min), s_max), min(max(s0 * 0.8, s_min), s_max), min(max(d0, 1.0), 10.0),
                      s_min <= s0 <= s_max, s_min <= s0 * 0.8 <= s_max, 1.0 <= d0 <= 10.0, x))

    loss = 0.0
    for card in cards:
        ratings, deltas, weights = card[0], card[1], card[2]
        s, f, d = first[ratings[0] - 1][:3]
        last = len(ratings) - 1
        tape = []
        for i in range(1, last + 1):
            r, t = ratings[i], deltas[i]
            # retrievability: fast and slow curve, mixed by state-dependent weights
            ln_f = log(f)
            f_pow = exp(e33 * ln_f)
            dec1 = w23 * f_pow
            open1 = 0.01 <= dec1 <= 0.95
            dec1 = -dec1 if open1 else (-0.01 if dec1 < 0.01 else -0.95)
            q1 = log25 / dec1
            open_q = q1 <= 60.0
            e1 = exp(q1) if open_q else exp(60.0)
            tf = t / f
            b1 = tf * (e1 - 1.0) + 1.0
            ln_b1 = log(b1)
            r1 = exp(dec1 * ln_b1)
            d5 = d - 5.0
            d_ts = exp(d5 * e32)
            ts = t / s
            b2 = ts * factor2 * d_ts + 1.0
            ln_b2 = log(b2)
            r2 = exp(dec2 * ln_b2)
            p29 = exp(-w29 * ln_f)
            m1 = w27 * p29
            ln_s = log(s)
            pd = exp(w30 * ln_s + d5 * e31)
            m2 = w28 * pd
            m = m1 + m2
            mix = (m1 * r1 + m2 * r2) / m
            ret = mix * 0.99998 + 1e-5
            if r > 1:
                loss -= weights[i] * log(ret)
                g_loss = -weights[i] / ret
            else:
                loss -= weights[i] * log(1.0 - ret)
                g_loss = weights[i] / (1.0 - ret)
            curve = (g_loss, t, s, f, d5, ln_f, f_pow, open1, dec1, open_q, e1, tf, b1, ln_b1, r1,
                     d_ts, ts, b2, ln_b2, r2, p29, m1, ln_s, pd, m2, m, mix, ret)
            if i == last:
                tape.append((curve, None))
                break

            # next state. path 0: stability unchanged, 1: failure formula, 2: success formula
            miss, miss1 = 1.0 - ret, 1.0 - r1
            if r > 1:
                bb = 11.0 - d
                a_s = pre_slow * bb * exp(-w8 * ln_s)
                x_s = exp(miss * w9)
                a_f = pre_fast * bb * exp(-w16 * ln_f)
                x_f = exp(miss1 * w17)
                if r == 2:
                    c_s, c_f = a_s * w13, a_f * w21
                elif r == 4:
                    c_s, c_f = a_s * w14, a_f * w22
                else:
                    c_s, c_f = a_s, a_f
                ns = s * (c_s * (x_s - 1.0) + 1.0)
                nf = f * (c_f * (x_f - 1.0) + 1.0)
                path_s = path_f = 2
                if ns <= s and w10 * ((s + 1.0) ** w11 - 1.0) * exp(miss * w12) >= s:
                    path_s = 0
                if nf <= f and w18 * ((f + 1.0) ** w19 - 1.0) * exp(miss1 * w20) >= f:
                    path_f = 0
                aux = (a_s, x_s, c_s, a_f, x_f, c_f)
                relearn = False
                dd = w6 * (3 - r)
            else:
                ln_s1, ln_f1 = log(s + 1.0), log(f + 1.0)
                q_s, q_f = exp(w11 * ln_s1), exp(w19 * ln_f1)
                x_s, x_f = exp(miss * w12), exp(miss1 * w20)
                ns = w10 * (q_s - 1.0) * x_s
                nf = w18 * (q_f - 1.0) * x_f
                path_s = path_f = 1
                if s <= ns:
                    ns, path_s = s, 0
                if f <= nf:
                    nf, path_f = f, 0
                relearn = nf > ns * 0.8
                if relearn:
                    nf = ns * 0.8
                aux = (ln_s1, q_s, x_s, ln_f1, q_f, x_f)
                dd = 2.0 * w6 * (ret + 0.1)
            nd = d_base + (d + (10.0 - d) * dd / 9.0) * 0.99
            tape.append((curve, (r, miss, miss1, path_s, path_f, relearn, aux, d, dd,
                                 s_min <= ns <= s_max, s_min <= nf <= s_max, 1.0 <= nd <= 10.0)))
            s = min(max(ns, s_min), s_max)
            f = min(max(nf, s_min), s_max)
            d = min(max(nd, 1.0), 10.0)

        # backward: ds, df, dd_ are the loss derivatives with respect to the state
        ds = df = dd_ = 0.0
        for curve, nxt in reversed(tape):
            (g_ret, t, s, f, d5, ln_f, f_pow, open1, dec1, open_q, e1, tf, b1, ln_b1, r1,
             d_ts, ts, b2, ln_b2, r2, p29, m1, ln_s, pd, m2, m, mix, ret) = curve
            g_r1 = 0.0
            if nxt is not None:
                r, miss, miss1, path_s, path_f, relearn, aux, d, dd, open_s, open_f, open_d = nxt
                hs = ds if open_s else 0.0
                hf = df if open_f else 0.0
                hd = dd_ if open_d else 0.0
                if relearn:
                    hs += hf * 0.8
                    hf = 0.0
                ds = df = 0.0
                # difficulty
                g4 += hd * 0.01
                g5 -= hd * 0.03 * exp3w5
                hd *= 0.99
                dd_ = hd * (1.0 - dd / 9.0)
                hd *= (10.0 - d) / 9.0
                if r == 1:
                    g6 += hd * 2.0 * (ret + 0.1)
                    g_ret += hd * 2.0 * w6
                else:
                    g6 += hd * (3 - r)
                # slow stability
                if path_s == 2:
                    a_s, x_s, c_s = aux[0], aux[1], aux[2]
                    core = c_s * (x_s - 1.0)
                    ds += hs * (core + 1.0)
                    hs *= s
                    h = hs * core
                    g7 += h
                    dd_ -= h / (11.0 - d)
                    g8 -= h * ln_s
                    ds -= h * w8 / s
                    h = hs * c_s * x_s
                    g9 += h * miss
                    g_ret -= h * w9
                    if r == 2:
                        g13 += hs * a_s * (x_s - 1.0)
                    elif r == 4:
                        g14 += hs * a_s * (x_s - 1.0)
                elif path_s == 1:
                    ln_s1, q_s, x_s = aux[0], aux[1], aux[2]
                    h = hs * (q_s - 1.0) * x_s
                    g10 += h
                    h *= w10
                    g12 += h * miss
                    g_ret -= h * w12
                    h = hs * w10 * x_s * q_s
                    g11 += h * ln_s1
                    ds += h * w11 / (s + 1.0)
                else:
                    ds += hs
                # fast stability
                if path_f == 2:
                    a_f, x_f, c_f = aux[3], aux[4], aux[5]
                    core = c_f * (x_f - 1.0)
                    df += hf * (core + 1.0)
                    hf *= f
                    h = hf * core
                    g15 += h
                    dd_ -= h / (11.0 - d)
                    g16 -= h * ln_f
                    df -= h * w16 / f
                    h = hf * c_f * x_f
                    g17 += h * miss1
                    g_r1 -= h * w17
                    if r == 2:
                        g21 += hf * a_f * (x_f - 1.0)
                    elif r == 4:
                        g22 += hf * a_f * (x_f - 1.0)
                elif path_f == 1:
                    ln_f1, q_f, x_f = aux[3], aux[4], aux[5]
                    h = hf * (q_f - 1.0) * x_f
                    g18 += h
                    h *= w18
                    g20 += h * miss1
                    g_r1 -= h * w20
                    h = hf * w18 * x_f * q_f
                    g19 += h * ln_f1
                    df += h * w19 / (f + 1.0)
                else:
                    df += hf

            # retrievability
            g_num = g_ret * 0.99998 / m
            h = g_num * (r2 - mix) * m2  # weight of the slow curve
            g28 += h / w28
            g30 += h * ln_s
            ds += h * w30 / s
            g31 += h * d5
            dd_ += h * e31
            h = g_num * (r1 - mix) * m1  # weight of the fast curve
            g27 += h / w27
            g29 -= h * ln_f
            g_ln_f = -h * w29
            g_r1 += g_num * m1
            h = g_num * m2 * r2  # slow curve
            g_dec2 = h * ln_b2
            h *= dec2 / b2
            g_p = h * ts * d_ts
            g26 += g_p * p26 / (dec2 * w26)
            g24 -= g_dec2 - g_p * p26 * log26 / (dec2 * dec2)
            h *= ts * factor2 * d_ts
            g32 += h * d5
            dd_ += h * e32
            ds -= h / s
            h = g_r1 * r1  # fast curve
            g_dec1 = h * ln_b1
            h *= dec1 / b1
            df -= h * tf * (e1 - 1.0) / f
            if open_q:
                h *= tf * e1 / dec1
                g25 += h / w25
                g_dec1 -= h * log25 / dec1
            if open1:
                g23 -= g_dec1 * f_pow
                h = g_dec1 * dec1
                g33 += h * ln_f
                g_ln_f += h * e33
            df += g_ln_f / f

        # first answer
        r = ratings[0]
        _, _, _, open_s, open_f, open_d, x = first[r - 1]
        g_init[r - 1] += (ds if open_s else 0.0) + (df * 0.8 if open_f else 0.0)
        if open_d:
            g4 += dd_
            g5 -= dd_ * x * (r - 1)
    if not 0.01 <= w24 <= 0.95:
        g24 = 0.0
    return loss, g_init + [
        g4, g5, g6, g7, g8, g9, g10, g11, g12, g13, g14, g15, g16, g17, g18, g19, g20, g21, g22,
        g23, g24, g25, g26, g27, g28, g29, g30, g31, g32, g33]


# ---------------------------------------------------------------- schedule penalties
# fsrs-rs training_v7.rs, on by default for FSRS-7: they keep parameters from
# giving schedules people dislike. Both look at a new card always answered Good:
# 1. the largest jump between consecutive intervals of a day or more, squared
#    (at 90% retention);
# 2. same-day intervals averaging under 10 minutes (at 99% retention).

PENALTY_REVIEWS = 10
PENALTY_GROWTH, PENALTY_SHORT = 0.5, 0.0015
MIN_T, MAX_T = 1 / 86400, 36500.0
TEN_MINUTES = 600 / 86400


def _curve(w, t, s, f, d):
    """The two forgetting curves and their mix, with what _curve_back needs."""
    dec1 = -min(max(w[23] * f ** (w[33] - 0.3), 0.01), 0.95)
    q1 = min(math.log(w[25]) / dec1, 60.0)
    a1 = (math.exp(q1) - 1.0) / f
    dec2 = -min(max(w[24], 0.01), 0.95)
    p26 = w[26] ** (1.0 / dec2)
    a2 = (p26 - 1.0) * math.exp((d - 5.0) * (w[32] - 0.3)) / s
    m1 = w[27] * f ** -w[29]
    m2 = w[28] * s ** w[30] * math.exp((d - 5.0) * (w[31] - 0.5))
    b1, b2 = a1 * t + 1.0, a2 * t + 1.0
    r1, r2 = b1 ** dec1, b2 ** dec2
    return t, s, f, d, dec1, q1, a1, dec2, p26, a2, m1, m2, b1, b2, r1, r2, (m1 * r1 + m2 * r2) / (m1 + m2)


def _curve_back(w, c, g_mix, g_r1, grad):
    """Adds the parameter derivatives to `grad`; returns those for t, s, f, d."""
    t, s, f, d, dec1, q1, a1, dec2, p26, a2, m1, m2, b1, b2, r1, r2, mix = c
    g = g_mix / (m1 + m2)
    d5, ln_s, ln_f = d - 5.0, math.log(s), math.log(f)
    h = g * (r2 - mix) * m2
    grad[28] += h / w[28]
    grad[30] += h * ln_s
    grad[31] += h * d5
    ds, dd = h * w[30] / s, h * (w[31] - 0.5)
    h = g * (r1 - mix) * m1
    grad[27] += h / w[27]
    grad[29] -= h * ln_f
    df = -h * w[29] / f
    # slow curve
    h = g * m2 * r2
    g_dec2 = h * math.log(b2)
    h *= dec2 / b2 * t  # derivative for a2
    dt = h * a2 / t
    h *= a2
    ds -= h / s
    grad[32] += h * d5
    dd += h * (w[32] - 0.3)
    h *= p26 / (p26 - 1.0)
    grad[26] += h / (dec2 * w[26])
    if 0.01 <= w[24] <= 0.95:
        grad[24] -= g_dec2 - h * math.log(w[26]) / (dec2 * dec2)
    # fast curve
    h = (g * m1 + g_r1) * r1
    g_dec1 = h * math.log(b1)
    h *= dec1 / b1
    dt += h * a1
    h *= t
    df -= h * a1 / f
    if q1 < 60.0:
        h *= (a1 * f + 1.0) / (f * dec1)
        grad[25] += h / w[25]
        g_dec1 -= h * math.log(w[25]) / dec1
    if 0.01 < -dec1 < 0.95:
        h = g_dec1 * dec1
        grad[23] += h / w[23]
        grad[33] += h * ln_f
        df += h * (w[33] - 0.3) / f
    return dt, ds, df, dd


def _penalty_interval(w, s, f, d, target):
    """(days until the mix falls to `target`, its curve, dR/d(ln t))."""
    _, _, _, _, dec1, _, a1, dec2, _, a2, m1, m2 = _curve(w, 1.0, s, f, d)[:12]
    lo, hi = math.log(MIN_T), math.log(MAX_T)
    u = math.log(s)
    for _ in range(7):  # Newton in ln t
        t = math.exp(min(max(u, lo), hi))
        b1, b2 = a1 * t + 1.0, a2 * t + 1.0
        p1, p2 = m1 * b1 ** dec1, m2 * b2 ** dec2
        slope = (p1 * dec1 * a1 / b1 + p2 * dec2 * a2 / b2) / (m1 + m2) * t
        u = min(max(u, lo), hi) - ((p1 + p2) / (m1 + m2) - target) / min(slope, -1e-12)
    t = math.exp(min(max(u, lo), hi))
    c = _curve(w, t, s, f, d)
    slope = min((c[10] * c[14] * dec1 * a1 / c[12] + c[11] * c[15] * dec2 * a2 / c[13]) / (m1 + m2) * t, -1e-9)
    u = math.log(t) - (c[16] - target) / slope
    return math.exp(min(max(u, lo), hi)), c, slope, lo <= u <= hi


def _good_intervals(w, target):
    """Intervals of a new card always answered Good exactly when due."""
    s_min, s_max = fsrs7.S_MIN, fsrs7.S_MAX
    s, f, d = fsrs7.init_state(w, 3)
    d_easy = (w[4] - math.exp(3.0 * w[5]) + 1.0) * 0.01
    chain = []
    for _ in range(PENALTY_REVIEWS):
        t, c, slope, free = _penalty_interval(w, s, f, d, target)
        now = _curve(w, t, s, f, d)
        ret, r1 = now[16] * 0.99998 + 1e-5, now[14]
        out = []
        for k, x, r in ((7, s, ret), (15, f, r1)):  # success formula, Good
            base = math.exp(w[k] - 1.5) * (11.0 - d) * x ** -w[k + 1]
            grow = math.exp((1.0 - r) * w[k + 2])
            out.append((k, x, r, base, grow, x * (base * (grow - 1.0) + 1.0)))
        chain.append((t, c, slope, free, now, out, d))
        s = min(max(out[0][5], s_min), s_max)
        f = min(max(out[1][5], s_min), s_max)
        d = min(max(d_easy + d * 0.99, 1.0), 10.0)
    return chain


def _good_intervals_back(w, chain, g_t, grad):
    """Adds to `grad` the parameter derivatives, given those for each interval."""
    s_min, s_max = fsrs7.S_MIN, fsrs7.S_MAX
    x = math.exp(3.0 * w[5])
    d_easy = (w[4] - x + 1.0) * 0.01
    ds = df = dd = 0.0
    for (t, c, slope, free, now, out, d), dt in zip(reversed(chain), reversed(g_t)):
        if ds or df or dd:
            nd = d_easy + d * 0.99
            if 1.0 <= nd <= 10.0:
                grad[4] += dd * 0.01
                grad[5] -= dd * 0.03 * x
                dd *= 0.99
            else:
                dd = 0.0
            back, g_r = [], []
            for (k, y, r, base, grow, new), g in zip(out, (ds, df)):
                if not s_min <= new <= s_max:
                    g = 0.0
                h = g * y * base * (grow - 1.0)
                grad[k] += h
                grad[k + 1] -= h * math.log(y)
                dd -= h / (11.0 - d)
                back.append(g * new / y - h * w[k + 1] / y)
                h = g * y * base * grow
                grad[k + 2] += h * (1.0 - r)
                g_r.append(-h * w[k + 2])
            ds, df = back
            a = _curve_back(w, now, g_r[0] * 0.99998, g_r[1], grad)
            dt, ds, df, dd = dt + a[0], ds + a[1], df + a[2], dd + a[3]
        if dt and free:  # ln t moves by -dR / slope
            a = _curve_back(w, c, -dt * t / slope, 0.0, grad)
            ds, df, dd = ds + a[1], df + a[2], dd + a[3]
    g = (ds if s_min <= w[2] <= s_max else 0.0) + (df * 0.8 if s_min <= w[2] * 0.8 <= s_max else 0.0)
    grad[2] += g
    x = math.exp(2.0 * w[5])
    if 1.0 <= w[4] - x + 1.0 <= 10.0:
        grad[4] += dd
        grad[5] -= dd * 2.0 * x


def schedule_penalty(w):
    """(penalty, its 34 derivatives)."""
    value, grad = 0.0, [0.0] * 34
    chain = _good_intervals(w, 0.90)
    ts = [link[0] for link in chain]
    jumps = [(ts[i] / ts[i - 1], i) for i in range(1, len(ts)) if ts[i - 1] >= 1.0]
    if jumps:
        ratio, i = max(jumps, key=lambda j: j[0])
        value += PENALTY_GROWTH * ratio * ratio
        g_t = [0.0] * len(ts)
        g_t[i] = 2.0 * PENALTY_GROWTH * ratio / ts[i - 1]
        g_t[i - 1] = -g_t[i] * ratio
        _good_intervals_back(w, chain, g_t, grad)
    chain = _good_intervals(w, 0.99)
    short = [link[0] for link in chain if link[0] < 1.0]
    if short:
        mean = max(sum(short) / len(short), MIN_T)
        if mean < TEN_MINUTES:
            value += PENALTY_SHORT * (1.0 / mean - 1.0 / TEN_MINUTES)
            g = -PENALTY_SHORT / (mean * mean) / len(short) if mean > MIN_T else 0.0
            _good_intervals_back(w, chain, [g if link[0] < 1.0 else 0.0 for link in chain], grad)
    return value, grad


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


def optimize(data, start=None, epochs=EPOCHS, batch_items=BATCH_ITEMS, max_steps=MAX_STEPS,
             progress=None, seed=42, penalties=True):
    """Returns (new params, log loss of `start`, log loss of the new, whether it is lower)."""
    if not data:
        raise ValueError("not enough review history to optimize")
    start = list(start or fsrs7.DEFAULT_PARAMETERS)
    loss_before = evaluate(start, data)

    w = list(fsrs7.DEFAULT_PARAMETERS)  # FSRS-7 has no pre-training
    anchor = list(w)
    decay = [WEIGHT_DECAY / sd ** 2 for sd in PARAMS_STDDEV]
    total_items = sum(len(c[0]) - 1 for c in data)
    batches = _batches(data, batch_items)
    steps = min(max_steps, len(batches) * epochs)
    schedule = _CosineLR(steps, LR)
    m = [0.0] * 34
    v = [0.0] * 34
    rng = random.Random(seed)
    order = list(range(len(batches)))
    queue = []

    for t in range(1, steps + 1):
        if not queue:  # a new pass over the data
            rng.shuffle(order)
            queue = order[::-1]
        members, n = batches[queue.pop()]
        _, grad = batch_loss_grad(w, [data[i] for i in members])
        if penalties:
            value, penalty_grad = schedule_penalty(w)
            if math.isfinite(value):
                for i in range(34):
                    if math.isfinite(penalty_grad[i]):
                        grad[i] += penalty_grad[i] * n / total_items
        lr = schedule.step()
        for i in range(34):  # NAdam: the momentum looks one step ahead
            g = grad[i] if math.isfinite(grad[i]) else 0.0
            m[i] = BETA1 * m[i] + (1 - BETA1) * g
            v[i] = BETA2 * v[i] + (1 - BETA2) * g * g
            momentum = m[i] / (1 - BETA1 ** (t + 1)) * BETA1 + g * (1 - BETA1) / (1 - BETA1 ** t)
            w[i] -= (lr * momentum / (math.sqrt(v[i] / (1 - BETA2 ** t)) + EPS)
                     + lr * decay[i] * (w[i] - anchor[i]))
        w = clip(w)
        if progress and progress(t, steps) is False:
            raise Cancelled()

    w = [round(x, 4) for x in w]
    loss_after = evaluate(w, data)
    return w, loss_before, loss_after, loss_after < loss_before
