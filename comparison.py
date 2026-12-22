"""FSRS-6 and FSRS-7 side by side, for the comparison in Settings (reads only).

The FSRS-6 formulas are a port of fsrs-rs src/model_v6.rs; tests/test_comparison.py
checks them against Anki's own FSRS-6.
"""
import math
import random
from types import SimpleNamespace

from . import collection_ops as ops
from . import fsrs7, history

DEFAULT_6 = [0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796, 1.4835,
             0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542]
S_MIN, S_MAX = 0.001, 36500.0
MAX_CARDS = 20000  # more than that: a random sample
DAY = 86400
# time since the last answer, in days
BUCKETS = [("under 10 min", 10 / 1440), ("10–60 min", 1 / 24), ("1–24 h", 1), ("1–3 days", 3), ("3–7 days", 7),
           ("1–3 weeks", 21), ("3–8 weeks", 56), ("over 8 weeks", math.inf)]


# ---------------------------------------------------------------- FSRS-6

def fill_6(p):
    """FSRS-4.5 and FSRS-5 parameters as FSRS-6 ones; none: the defaults."""
    p = [float(x) for x in p]
    if len(p) == 17:
        p[4] = p[5] * 2 + p[4]
        p[5] = math.log(p[5] * 3 + 1) / 3
        p[6] += 0.5
        return p + [0.0, 0.0, 0.0, 0.5]
    if len(p) == 19:
        return p + [0.0, 0.5]
    return p if len(p) == 21 else list(DEFAULT_6)


def _s(x):
    return min(max(x, S_MIN), S_MAX)


def _d(x):
    return min(max(x, 1.0), 10.0)


def recall_6(w, days, s):
    """Chance of recall after whole days; the same day counts as certain."""
    factor = 0.9 ** (1 / -w[20]) - 1
    return (1 + factor * days / max(s, S_MIN)) ** -w[20]


def interval_6(w, s, retention):
    factor = 0.9 ** (1 / -w[20]) - 1
    return min(max(s, S_MIN) / factor * (retention ** (1 / -w[20]) - 1), S_MAX)


def first_6(w, rating):
    return _s(w[rating - 1]), _d(w[4] - math.exp(w[5] * (rating - 1)) + 1)


def step_6(w, state, days, rating):
    s, d = state
    if days == 0:
        grow = math.exp(w[17] * (rating - 3 + w[18])) * s ** -w[19]
        new = s * (max(grow, 1.0) if rating >= 2 else grow)
    else:
        r = recall_6(w, days, s)
        if rating == 1:
            new = min(w[11] * d ** -w[12] * ((s + 1) ** w[13] - 1) * math.exp((1 - r) * w[14]),
                      s / math.exp(w[17] * w[18]))
        else:
            new = s * (math.exp(w[8]) * (11 - d) * s ** -w[9] * (math.exp((1 - r) * w[10]) - 1)
                       * (w[15] if rating == 2 else 1) * (w[16] if rating == 4 else 1) + 1)
    d += (10 - d) / 9 * -w[6] * (rating - 3)
    return _s(new), _d(w[7] * (w[4] - math.exp(w[5] * 3) + 1) + (1 - w[7]) * d)


def start_6(w, hist, sm2_retention):
    """The state an incomplete history starts from, like Anki's memory_state_from_sm2."""
    factor = 0.9 ** (1 / -w[20]) - 1
    s = hist["start_ivl"] * factor / (sm2_retention ** (1 / -w[20]) - 1)
    if hist["start_ease"] <= 1.1:  # an answer given with FSRS on
        return _s(s), _d(hist["start_d"])
    grow = math.exp(w[8]) * s ** -w[9] * (math.exp((1 - sm2_retention) * w[10]) - 1)
    return s, _d(11 - (hist["start_ease"] - 1) / grow)


def day_gaps(ids, cutoff):
    """Whole days between answers as Anki counts them: by the start of its day."""
    ago = [int((cutoff - rid // 1000) // DAY) for rid in ids]
    return [0] + [a - b for a, b in zip(ago, ago[1:])]


# ---------------------------------------------------------------- the three comparisons

def main_deck(col):
    """Name and Deck Options of the deck with the most cards that aren't suspended."""
    rows = col.db.all("select (case when odid then odid else did end), count() from cards "
                      "where queue != -1 group by 1 order by 2 desc limit 1")
    did = rows[0][0] if rows and col.decks.get(rows[0][0], default=False) else 1
    return SimpleNamespace(name=col.decks.name(did), anki=ops.anki_options(col, did))


def after_first_answer(main, cfg, rating):
    """Recall over the first 30 days after the first answer on a new card of main_deck()."""
    deck = ops.settings_for(cfg, main.name)
    w6, w7 = fill_6(main.anki.params), deck.params
    s6, st7 = first_6(w6, rating)[0], fsrs7.init_state(w7, rating)
    lo, hi = math.log(1 / 1440), math.log(30)
    days = [math.exp(lo + (hi - lo) * i / 240) for i in range(241)]
    return SimpleNamespace(
        days=days, six=[recall_6(w6, math.floor(t + 1e-9), s6) for t in days],
        seven=[fsrs7.retrievability(w7, t, st7) for t in days], target=deck.retention, deck=main.name)


def on_reviews(col, cfg, progress=None, seed=1):
    """What both models predicted for your answers, what really happened, and when
    your cards would come due if all were rescheduled now.

    buckets: [(name, reviews, recalled, FSRS-6's prediction, FSRS-7's)] with averages;
    reviews, loss_6, loss_7: log loss on answers after a day or more;
    due_6, due_7: cards that will have come due by day 0 (today) to 30;
    retention_6, retention_7: the desired retention of those cards on average;
    default_6: how many of the cards use FSRS-6's default parameters."""
    cutoff, options, names = col.sched.day_cutoff, {}, {d.id: d.name for d in col.decks.all_names_and_ids()}
    hists = ops.read_histories(col)
    cards = [(cid, did, ctype, queue) for cid, did, ctype, queue in col.db.all(
        "select id, (case when odid then odid else did end), type, queue from cards where type != 0")
        if cid in hists and ops.settings_for(cfg, names.get(did, "")).covered]
    total = len(cards)
    if total > MAX_CARDS:
        cards = random.Random(seed).sample(cards, MAX_CARDS)
    sums = [[0, 0, 0.0, 0.0] for _ in BUCKETS]
    due_6, due_7, wanted = [0] * 31, [0] * 31, []
    out = SimpleNamespace(cards=total, reviews=0, loss_6=0.0, loss_7=0.0, default_6=0, sampled=total > MAX_CARDS)
    for n, (cid, did, ctype, queue) in enumerate(cards):
        if progress and n % 200 == 0:
            progress(n, len(cards))
        if did not in options:
            anki = ops.anki_options(col, did)
            options[did] = fill_6(anki.params), anki, ops.settings_for(cfg, names.get(did, ""))
        w6, anki, deck = options[did]
        w7, h = deck.params, hists[cid]
        out.default_6 += not anki.params
        ids, ratings = [r[0] for r in h["revs"]], [r[1] for r in h["revs"]]
        gaps = day_gaps(ids, cutoff)
        if h["complete"]:
            st6, st7 = first_6(w6, ratings[0]), fsrs7.init_state(w7, ratings[0])
        else:
            st6, st7 = start_6(w6, h, anki.sm2_retention), history.replay(fsrs7, w7, dict(h, revs=h["revs"][:1]))
        for i in range(1, len(ids)):
            t, right = (ids[i] - ids[i - 1]) / 1000 / DAY, ratings[i] > 1
            if h["complete"]:  # where a history is cut off, both would only be guessing
                p6, p7 = recall_6(w6, gaps[i], st6[0]), fsrs7.retrievability(w7, t, st7)
                b = sums[next(k for k, (_, end) in enumerate(BUCKETS) if t < end)]
                b[0] += 1
                b[1] += right
                b[2] += p6
                b[3] += p7
                if gaps[i] >= 1:
                    out.reviews += 1
                    out.loss_6 -= math.log(min(max(p6 if right else 1 - p6, 1e-4), 1))
                    out.loss_7 -= math.log(min(max(p7 if right else 1 - p7, 1e-4), 1))
            st6, st7 = step_6(w6, st6, gaps[i], ratings[i]), fsrs7.step(w7, st7, t, ratings[i])
        if ctype == ops.TYPE_REVIEW and queue != ops.QUEUE_SUSPENDED:
            ago = int((cutoff - ids[-1] // 1000) // DAY)
            wanted.append((anki.retention, deck.retention))
            for due, ivl, most in ((due_6, interval_6(w6, st6[0], anki.retention), anki.max_interval),
                                   (due_7, fsrs7.interval(w7, st7, deck.retention), deck.max_interval)):
                day = max(0, min(max(1, round(ivl)), most) - ago)
                if day <= 30:
                    due[day] += 1
    out.retention_6, out.retention_7 = (sum(x) / len(wanted) for x in zip(*wanted)) if wanted else (0, 0)
    scale = total / len(cards) if cards else 1
    for name, due in (("due_6", due_6), ("due_7", due_7)):
        setattr(out, name, [round(sum(due[:d + 1]) * scale) for d in range(31)])
    out.buckets = [(name, n, right / n, p6 / n, p7 / n) if n else (name, 0, None, None, None)
                   for (name, _), (n, right, p6, p7) in zip(BUCKETS, sums)]
    if out.reviews:
        out.loss_6 /= out.reviews
        out.loss_7 /= out.reviews
    return out
