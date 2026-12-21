"""Forward-mode derivatives of fsrs7.py, an independent reference for the
optimizer's hand-written gradient. Slow: every operation carries 34 derivatives."""
import math

N_PARAMS = 34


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


def loss_and_grad(fsrs7, w, card):
    """Weighted log loss of one card's items and its 34 derivatives."""
    saved = fsrs7.dexp, fsrs7.dlog
    fsrs7.dexp, fsrs7.dlog = dexp, dlog
    try:
        wd = [Dual.var(x, i) for i, x in enumerate(w)]
        ratings, deltas, weights = card[0], card[1], card[2]
        st, loss = fsrs7.init_state(wd, ratings[0]), 0.0
        for i in range(1, len(ratings)):
            r = fsrs7.retrievability(wd, deltas[i], st)
            loss = loss - weights[i] * dlog(r if ratings[i] > 1 else 1 - r)
            st = fsrs7.step(wd, st, deltas[i], ratings[i])
        return loss.v, loss.g
    finally:
        fsrs7.dexp, fsrs7.dlog = saved
