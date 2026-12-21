"""FSRS-7 maths in Python: a 1:1 port of fsrs-rs src/model_v7.rs (rev 9fb03928).

The functions work on plain floats and on `Dual` numbers (forward-mode
gradients), so the same code serves state replay and the optimizer.
"""
import math

S_MIN, S_MAX, D_MIN, D_MAX = 0.0001, 36500.0, 1.0, 10.0
N_PARAMS = 34
DEFAULT_PARAMETERS = [
    0.1104, 2.2395, 3.9221, 11.7841, 6.1686, 0.6457, 3.6807, 1.9795, 0.0, 1.3826, 0.7024, 0.5999,
    0.8146, 0.6398, 1.0, 1.3207, 0.6707, 3.8668, 0.4416, 0.0934, 1.8631, 0.6162, 1.0869, 0.1567,
    0.0801, 0.2421, 0.9464, 0.1433, 0.7145, 0.0, 0.5667, 0.3734, 0.5333, 0.3048,
]


class Dual:
    """Value plus gradient with respect to the 34 parameters."""
    __slots__ = ("v", "g")

    def __init__(self, v, g):
        self.v, self.g = v, g

    @staticmethod
    def var(v, i):
        g = [0.0] * N_PARAMS
        g[i] = 1.0
        return Dual(v, g)

    def __add__(a, b):
        if isinstance(b, Dual):
            return Dual(a.v + b.v, [x + y for x, y in zip(a.g, b.g)])
        return Dual(a.v + b, a.g)
    __radd__ = __add__

    def __neg__(a):
        return Dual(-a.v, [-x for x in a.g])

    def __sub__(a, b):
        return a + (-b)

    def __rsub__(a, b):
        return (-a) + b

    def __mul__(a, b):
        if isinstance(b, Dual):
            av, bv = a.v, b.v
            return Dual(av * bv, [bv * x + av * y for x, y in zip(a.g, b.g)])
        return Dual(a.v * b, [b * x for x in a.g])
    __rmul__ = __mul__

    def __truediv__(a, b):
        if isinstance(b, Dual):
            return a * b.recip()
        return a * (1.0 / b)

    def __rtruediv__(a, b):
        return a.recip() * b

    def recip(a):
        r = 1.0 / a.v
        k = -r * r
        return Dual(r, [k * x for x in a.g])

    def __pow__(a, b):
        if isinstance(b, Dual):
            return dexp(b * dlog(a))
        r = a.v ** b
        k = b * a.v ** (b - 1)
        return Dual(r, [k * x for x in a.g])

    def __rpow__(a, b):  # float ** Dual
        return dexp(a * math.log(b))

    def __lt__(a, b): return a.v < _v(b)
    def __le__(a, b): return a.v <= _v(b)
    def __gt__(a, b): return a.v > _v(b)
    def __ge__(a, b): return a.v >= _v(b)
    def __float__(a): return float(a.v)


def _v(x):
    return x.v if isinstance(x, Dual) else x


def dexp(x):
    if isinstance(x, Dual):
        e = math.exp(x.v)
        return Dual(e, [e * y for y in x.g])
    return math.exp(x)


def dlog(x):
    if isinstance(x, Dual):
        return Dual(math.log(x.v), [y / x.v for y in x.g])
    return math.log(x)


def _c(x, a, b):
    # min/max keep the Dual (and its gradient) of whichever side wins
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
    """Days until retrievability falls to dr (floats only)."""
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


def s90(w, st):
    return interval(w, st, 0.9)


def from_s90(w, target, d=5.0):
    """State with the initial slow/fast shape whose 90% interval is `target`."""
    target = _c(target, S_MIN, S_MAX)
    d = _c(d, D_MIN, D_MAX)
    lo, hi = math.log(S_MIN), math.log(S_MAX * 10)
    for _ in range(60):
        m = (lo + hi) / 2
        k = math.exp(m)
        if s90(w, (_c(k, S_MIN, S_MAX), _c(0.8 * k, S_MIN, S_MAX), d)) < target:
            lo = m
        else:
            hi = m
    k = math.exp((lo + hi) / 2)
    return (_c(k, S_MIN, S_MAX), _c(0.8 * k, S_MIN, S_MAX), d)
