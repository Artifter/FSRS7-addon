"""FSRS-7 maths in Python: a 1:1 port of fsrs-rs src/model_v7.rs (rev 9fb03928).

Used to replay review histories and to check the optimizer, whose gradient code
(optimizer.batch_loss_grad) is the same model written out for speed.
"""
import math

S_MIN, S_MAX, D_MIN, D_MAX = 0.0001, 36500.0, 1.0, 10.0
N_PARAMS = 34
DEFAULT_PARAMETERS = [
    0.1104, 2.2395, 3.9221, 11.7841, 6.1686, 0.6457, 3.6807, 1.9795, 0.0, 1.3826, 0.7024, 0.5999,
    0.8146, 0.6398, 1.0, 1.3207, 0.6707, 3.8668, 0.4416, 0.0934, 1.8631, 0.6162, 1.0869, 0.1567,
    0.0801, 0.2421, 0.9464, 0.1433, 0.7145, 0.0, 0.5667, 0.3734, 0.5333, 0.3048,
]


# tests/dual.py swaps these two for versions that also carry derivatives
dexp, dlog = math.exp, math.log


def _c(x, a, b):
    return min(max(x, a), b)


def _init_d(w, r):
    return w[4] - dexp(w[5] * (r - 1)) + 1


def _next_d(w, d, r, ret):
    dd = -w[6] * (r - 3)
    if r == 1:
        dd = dd * (ret + 0.1)
    nd = d + (10 - d) * dd / 9
    return _c(_init_d(w, 4) * 0.01 + nd * 0.99, D_MIN, D_MAX)


def _stab(w, s, d, ret, r, k):
    hard = w[k + 6] if r == 2 else 1.0
    easy = w[k + 7] if r == 4 else 1.0
    s_fail = w[k + 3] * ((s + 1) ** w[k + 4] - 1) * dexp((1 - ret) * w[k + 5])
    pls = min(s, s_fail)
    sinc = (dexp(w[k] - 1.5) * (11 - d) * s ** (-w[k + 1])
            * (dexp((1 - ret) * w[k + 2]) - 1) * hard * easy + 1)
    return _c(max(pls, s * sinc) if r > 1 else pls, S_MIN, S_MAX)


def _fast_recall(w, t, sf):
    sf = _c(sf, S_MIN, S_MAX)
    dec = -_c(w[23] * sf ** (w[33] - 0.3), 0.01, 0.95)
    f1 = dexp(min(dlog(w[25]) / dec, 60)) - 1
    return (1 + f1 * (max(t, 0) / sf)) ** dec


def retrievability(w, t, st):
    s, sf, d = max(st[0], S_MIN), max(st[1], S_MIN), _c(st[2], D_MIN, D_MAX)
    t = max(t, 0)
    r1 = _fast_recall(w, t, sf)
    dec2 = -_c(w[24], 0.01, 0.95)
    f2 = w[26] ** (1 / dec2) - 1
    r2 = (1 + f2 * dexp((d - 5) * (w[32] - 0.3)) * (t / s)) ** dec2
    w1 = w[27] * sf ** (-w[29])
    w2 = w[28] * s ** w[30] * dexp((d - 5) * (w[31] - 0.5))
    return (w1 * r1 + w2 * r2) / (w1 + w2) * (1 - 2e-5) + 1e-5


def init_state(w, r):
    s = _c(w[r - 1], S_MIN, S_MAX)
    return (s, _c(s * 0.8, S_MIN, S_MAX), _c(_init_d(w, r), D_MIN, D_MAX))


def step(w, st, t, r):
    """st is (s_slow, s_fast, d) or None for a new card; t in (fractional) days."""
    if st is None:
        return init_state(w, r)
    st = (_c(st[0], S_MIN, S_MAX), _c(st[1], S_MIN, S_MAX), _c(st[2], D_MIN, D_MAX))
    t = max(t, 0)
    ret = retrievability(w, t, st)
    ns = _stab(w, st[0], st[2], ret, r, 7)
    nf = _stab(w, st[1], st[2], _fast_recall(w, t, st[1]), r, 15)
    if r == 1:
        nf = min(nf, ns * 0.8)
    return (ns, _c(nf, S_MIN, S_MAX), _next_d(w, st[2], r, ret))


def interval(w, st, dr):
    """Days until retrievability falls to dr."""
    dr = _c(dr, 0.0001, 0.9999)
    lo, hi = 0.0, max(st[0], st[1], 1.0)
    while retrievability(w, hi, st) > dr and hi < S_MAX:
        hi = min(hi * 2, S_MAX)
    for _ in range(60):
        mid = (lo + hi) / 2
        if retrievability(w, mid, st) > dr:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def rising(dr, st):
    """The desired retention for one card if it rises with stability: 3 points more for ten
    times the long-term stability, `dr` itself at 50. Never pushed below 60% or above 97%."""
    return _c(dr + 0.03 * math.log10(max(st[0], 0.01) / 50), min(dr, 0.6), max(dr, 0.97))


def s90(w, st):
    return interval(w, st, 0.9)


def apart(w, st):
    """Days until the long-term and the short-term memory alone fall to 90%. The state's
    own two numbers can't be compared: at t = s the slow curve is at w[26], at t = f the
    fast one at w[25]."""
    s, sf, d = _c(st[0], S_MIN, S_MAX), _c(st[1], S_MIN, S_MAX), _c(st[2], D_MIN, D_MAX)
    slow, fast = -_c(w[24], 0.01, 0.95), -_c(w[23] * sf ** (w[33] - 0.3), 0.01, 0.95)

    def days(dec, base, s):
        factor = math.exp(min(math.log(base) / dec, 60)) - 1
        return _c(s * (0.9 ** (1 / dec) - 1) / factor, 0, S_MAX)

    return days(slow, w[26], s / math.exp((d - 5) * (w[32] - 0.3))), days(fast, w[25], sf)


def alone(w, t, st):
    """The chance to remember by the long-term and by the short-term memory alone;
    `retrievability` is their weighted mean."""
    s, sf, d = max(st[0], S_MIN), max(st[1], S_MIN), _c(st[2], D_MIN, D_MAX)
    slow = -_c(w[24], 0.01, 0.95)
    factor = w[26] ** (1 / slow) - 1
    return (1 + factor * math.exp((d - 5) * (w[32] - 0.3)) * (max(t, 0) / s)) ** slow, _fast_recall(w, t, sf)


def from_s90(w, target, d=5.0):
    """State with the initial slow/fast shape whose 90% interval is `target`."""
    target = _c(target, S_MIN, S_MAX)
    d = _c(d, D_MIN, D_MAX)
    lo, hi = math.log(S_MIN), math.log(S_MAX * 10)
    for _ in range(60):
        m = (lo + hi) / 2
        k = math.exp(m)
        # recall already below 90% at `target` means the state's 90% interval is shorter
        if retrievability(w, target, (_c(k, S_MIN, S_MAX), _c(0.8 * k, S_MIN, S_MAX), d)) < 0.9:
            lo = m
        else:
            hi = m
    k = math.exp((lo + hi) / 2)
    return (_c(k, S_MIN, S_MAX), _c(0.8 * k, S_MIN, S_MAX), d)
