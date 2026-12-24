"""How reviewing goes, for "My progress": what FSRS-7 expected and what was remembered,
and how many cards are known, now and before (reads only)."""
import math
import random
import time
from types import SimpleNamespace

from . import collection_ops as ops
from . import fsrs7, history

DAY = 86400
SPANS = (1, 7, 30)  # days, today included
LONGEST = 90  # days in the graph
MAX_CARDS = 20000  # more than that: the graph uses a part of them


def days_before(first, cutoff):
    """The days of the graph, e.g. [90, 87, ... 3, 0]: from the first answer on, about 30 of them."""
    ago = min(LONGEST, max(0, int((cutoff - first) // DAY)))
    step = max(1, math.ceil(ago / 30))
    return list(range(ago - ago % step, -1, -step))


def progress(col, cfg, report=None, now=None):
    """answers: {days: (answers, share FSRS-7 expected to be right, share that was, how far apart
    these are for chance alone)} for SPANS, over all answers but the first on a new card;
    new: cards first answered today;
    cards, known: studied cards, and how many of them would be remembered now;
    days, known_then, cards_then: the same at the end of earlier days (the last one: now).
    Counts the cards in decks FSRS-7 is used for, each with its deck's current parameters."""
    now, cutoff = now or time.time(), col.sched.day_cutoff
    names, decks = {d.id: d.name for d in col.decks.all_names_and_ids()}, {}
    hists, cards = ops.read_histories(col), []
    for cid, did in col.db.all("select id, (case when odid then odid else did end) from cards where type != 0"):
        if did not in decks:
            decks[did] = ops.settings_for(cfg, names.get(did, ""))
        if cid in hists and decks[did].covered:
            cards.append((hists[cid], decks[did].params))
    days = days_before(min((h["revs"][0][0] for h, _ in cards), default=now * 1000) / 1000, cutoff)
    ends = [cutoff - d * DAY for d in days[:-1]] + [now]
    known, studied, every = [0.0] * len(ends), [0] * len(ends), math.ceil(len(cards) / MAX_CARDS)
    # above that many a part at random: every second card could always be the same side of a note
    chosen = set(random.Random(1).sample(range(len(cards)), MAX_CARDS)) if every > 1 else range(len(cards))
    spans, new, unseen, total = {n: [0, 0.0, 0, 0.0] for n in SPANS}, 0, 0, 0.0
    for n, (h, w) in enumerate(cards):
        if report and n % 200 == 0:
            report(n, len(cards))
        at, state, last = 0, None, 0.0
        for i, (rid, rating) in enumerate(h["revs"]):
            t = rid / 1000
            ago = int((cutoff - t) // DAY)
            if n in chosen:
                while at < len(ends) - 1 and ends[at] < t:
                    if state:
                        known[at] += fsrs7.retrievability(w, (ends[at] - last) / DAY, state)
                        studied[at] += 1
                    at += 1
            if state is None:
                new += h["complete"] and ago < 1
                unseen += not h["complete"] and ago < 1
                state = history.replay(fsrs7, w, dict(h, revs=h["revs"][:1]))
            else:
                if ago < SPANS[-1]:
                    chance = fsrs7.retrievability(w, (t - last) / DAY, state)
                    for span, sums in spans.items():
                        if ago < span:
                            for k, x in enumerate((1, chance, rating > 1, chance * (1 - chance))):
                                sums[k] += x
                state = fsrs7.step(w, state, (t - last) / DAY, rating)
            last = t
        total += fsrs7.retrievability(w, (now - last) / DAY, state)
        if n in chosen:
            for k in range(at, len(ends)):
                known[k] += fsrs7.retrievability(w, (ends[k] - last) / DAY, state)
                studied[k] += 1
    if every > 1:  # what the part of the cards says about all of them; exact for now
        known = [x * total / known[-1] for x in known]
        studied = [round(x * len(cards) / studied[-1]) for x in studied]
    return SimpleNamespace(
        answers={span: (n, p / n, right / n, math.sqrt(var) / n) if n else (0, None, None, None)
                 for span, (n, p, right, var) in spans.items()},
        new=new, unseen=unseen, cards=len(cards), known=total, days=days, known_then=known, cards_then=studied, sampled=every > 1)
