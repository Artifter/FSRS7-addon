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
# Answers are collected in narrow steps of time and joined into groups for the graph.
# One step is a quarter of a factor e; an edge lies at exactly one day.
STEP = 0.25
GROUPS = 20  # about as many groups as fit a graph
BANDS = 8  # the same for ranges of predictions
FEW = 30  # fewer answers in a group say nothing
ALL, FIRST = 0, 5  # kinds of answers: all; 1-4: by the answer before; those after a new card's first answer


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
    """Whole days between answers as Anki counts them: by the start of its day. Answers from
    the future (a clock was wrong) count as today's."""
    ago = [max(0, int((cutoff - rid // 1000) // DAY)) for rid in ids]
    return [0] + [a - b for a, b in zip(ago, ago[1:])]


# ---------------------------------------------------------------- the comparisons

def expected(settings):
    """Recall in the first 30 days after each first answer on a new card, on average.
    settings: [(cards, FSRS-6 parameters, FSRS-7 parameters)] of all decks."""
    lo, hi = math.log(1 / 1440), math.log(30)
    days = {math.exp(lo + (hi - lo) * i / 200) for i in range(200)}  # day 30 comes with the whole days
    days = sorted(days | {d - e for d in range(1, 31) for e in (0, 1e-6)})  # FSRS-6 drops once a day
    total, out = sum(n for n, _, _ in settings), []
    for rating in (1, 2, 3, 4):
        six, seven = [0.0] * len(days), [0.0] * len(days)
        for n, w6, w7 in settings:
            s6, st7 = first_6(w6, rating)[0], fsrs7.init_state(w7, rating)
            for i, t in enumerate(days):
                six[i] += recall_6(w6, math.floor(t), s6) * n / total
                seven[i] += fsrs7.retrievability(w7, t, st7) * n / total
        out.append(SimpleNamespace(days=days, six=six, seven=seven))
    return out


def joined(steps):
    """Groups [(days, answers, recalled, FSRS-6's prediction, FSRS-7's)] with averages, of
    neighbouring steps {number: [answers, recalled, sums of both predictions, sum of log days]}."""
    enough = max(FEW, sum(s[0] for s in steps.values()) / GROUPS)
    groups, now, start = [], None, 0
    for k in sorted(steps):
        # not across a wide gap (wider while there are few), and not across one day: FSRS-6 starts to count there
        if now is None or now[0] >= enough or (k - start) * STEP >= (1 if now[0] >= FEW else 2) or start < 0 <= k:
            now, start = [0, 0, 0.0, 0.0, 0.0], k
            groups.append(now)
        for i, x in enumerate(steps[k]):
            now[i] += x
    return [(math.exp(log / n), n, right / n, p6 / n, p7 / n) for n, right, p6, p7, log in groups if n >= FEW]


def said(percents):
    """Groups [(average prediction, answers, share recalled)] of answers with similar
    predictions, from {whole percent: [answers, recalled, sum of predictions]}."""
    enough, groups = max(FEW, sum(b[0] for b in percents.values()) / BANDS), []
    for k in sorted(percents):
        if not groups or groups[-1][0] >= enough:
            groups.append([0, 0, 0.0])
        groups[-1] = [a + b for a, b in zip(groups[-1], percents[k])]
    if len(groups) > 1 and groups[-1][0] < enough:
        last = groups.pop()
        groups[-1] = [a + b for a, b in zip(groups[-1], last)]
    return [(total / n, n, right / n) for n, right, total in groups if n >= FEW]


def on_reviews(col, cfg, progress=None, seed=1):
    """What both versions predicted for the answers in all decks, what really happened, and
    when the cards would come due if all were rescheduled now.

    times: for each kind of answers (ALL, 1-4, FIRST) what joined() returns;
    said_6, said_7: what said() returns, for answers after a day or more;
    reviews, loss_6, loss_7: how many those are, and the log loss;
    due_6, due_7: cards that will have come due by day 0 (today) to 30;
    retention_6, retention_7: the desired retention of those cards on average;
    default_6, default_7: how many of the cards use the default parameters;
    decks: how many decks the cards are in; expected: see expected()."""
    cutoff, options, names = col.sched.day_cutoff, {}, {d.id: d.name for d in col.decks.all_names_and_ids()}
    hists = ops.read_histories(col)
    cards = [(cid, did, ctype, queue) for cid, did, ctype, queue in col.db.all(
        "select id, (case when odid then odid else did end), type, queue from cards where type != 0")
        if cid in hists and ops.settings_for(cfg, names.get(did, "")).covered]
    total, decks = len(cards), len({did for _, did, _, _ in cards})
    if total > MAX_CARDS:
        cards = random.Random(seed).sample(cards, MAX_CARDS)
    times, percents = [{} for _ in range(FIRST + 1)], ({}, {})
    due_6, due_7, wanted = [0] * 31, [0] * 31, []
    out = SimpleNamespace(cards=total, reviews=0, loss_6=0.0, loss_7=0.0, default_6=0, default_7=0, sampled=total > MAX_CARDS,
                          decks=decks)

    def of_deck(did):
        if did not in options:
            anki = ops.anki_options(col, did)
            options[did] = fill_6(anki.params), anki, ops.settings_for(cfg, names.get(did, ""))
        return options[did]

    for n, (cid, did, ctype, queue) in enumerate(cards):
        if progress and n % 200 == 0:
            progress(n, len(cards))
        w6, anki, deck = of_deck(did)
        w7, h = deck.params, hists[cid]
        out.default_6 += not anki.params
        out.default_7 += deck.params == ops.DEFAULT_CONFIG["params"]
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
                log = math.log(max(t, 1 / 86400))
                for kind in (ALL, ratings[i - 1]) + ((FIRST,) if i == 1 else ()):
                    b = times[kind].setdefault(math.floor(log / STEP), [0, 0, 0.0, 0.0, 0.0])
                    b[0] += 1
                    b[1] += right
                    b[2] += p6
                    b[3] += p7
                    b[4] += log
                if gaps[i] >= 1:
                    out.reviews += 1
                    for own, x in zip(percents, (p6, p7)):
                        b = own.setdefault(min(int(x * 100), 99), [0, 0, 0.0])
                        b[0] += 1
                        b[1] += right
                        b[2] += x
                    out.loss_6 -= math.log(min(max(p6 if right else 1 - p6, 1e-4), 1))
                    out.loss_7 -= math.log(min(max(p7 if right else 1 - p7, 1e-4), 1))
            st6, st7 = step_6(w6, st6, gaps[i], ratings[i]), fsrs7.step(w7, st7, t, ratings[i])
        if ctype == ops.TYPE_REVIEW and queue != ops.QUEUE_SUSPENDED:
            ago = int((cutoff - ids[-1] // 1000) // DAY)
            wanted.append((anki.retention, ops.retention_for(deck, st7)))
            for due, ivl, most in ((due_6, interval_6(w6, st6[0], anki.retention), anki.max_interval),
                                   (due_7, ops.interval_for(deck, st7), deck.max_interval)):
                day = max(0, min(max(1, round(ivl)), most) - ago)
                if day <= 30:
                    due[day] += 1
    out.retention_6, out.retention_7 = (sum(x) / len(wanted) for x in zip(*wanted)) if wanted else (0, 0)
    scale = total / len(cards) if cards else 1
    out.default_6, out.default_7 = round(out.default_6 * scale), round(out.default_7 * scale)
    for name, due in (("due_6", due_6), ("due_7", due_7)):
        setattr(out, name, [round(sum(due[:d + 1]) * scale) for d in range(31)])
    out.times, (out.said_6, out.said_7) = [joined(steps) for steps in times], map(said, percents)
    same = {}  # decks with the same parameters
    for did, n in col.db.all("select (case when odid then odid else did end), count() from cards group by 1"):
        w6, _, deck = of_deck(did)
        if deck.covered:
            key = tuple(w6), tuple(deck.params)
            same[key] = same.get(key, 0) + n
    out.expected = expected([(n, *key) for key, n in same.items()] or [(1, DEFAULT_6, cfg["params"])])
    if out.reviews:
        out.loss_6 /= out.reviews
        out.loss_7 /= out.reviews
    return out
