"""What each desired retention would cost: the next year of the user's own cards, played
through with FSRS-7 as the memory and the answer times of their own reviews (reads only)."""
import copy
import random
import time
from types import SimpleNamespace

from . import collection_ops as ops
from . import fsrs7, history

DAY, YEAR = 86400, 365
LEVELS = (0.7, 0.75, 0.8, 0.85, 0.9, 0.95)
PACE, LATELY = 90, 30  # days that show how many new cards are learned; and how much time is spent now
SAMPLE, SAMPLE_NEW = 1000, 500  # cards played through; the result is scaled up
PASSED, FORGOTTEN = 100, 20  # days with an answer needed to know what it costs


def levels(now):
    """The levels to compare: the usual ones and the retention that is set."""
    return sorted([x for x in LEVELS if abs(x - now) > 0.02] + [now])


def groups(cfg):
    """[deck or None]: None for the cards with the shared retention, then every listed deck with its own."""
    return [None] + [r["deck"] for r in cfg["decks"] if "retention" in r]


def _decks(col, cfg, group):
    """{deck id: its settings} for the decks of a group."""
    out = {}
    for d in col.decks.all_names_and_ids():
        # a listed deck without its own retention uses the shared one, not that of the deck above it
        rule, deck = ops.deck_rule(cfg, d.name), ops.settings_for(cfg, d.name)
        if deck.covered and (rule["deck"] if rule and "retention" in rule else None) == group:
            out[d.id] = deck
    return out


def measure(histories, took, cutoff):
    """What answers cost. took: {review id: ms} of the last year.
    All the time a card takes on one day counts together, by the first answer of that day.
    passed, forgot, first: seconds (first: the day a card is new); ratings: how often Hard,
    Good and Easy; starts: [(card, answers on its first day)]."""
    passed, forgot, first, ratings, starts = [], [], [], [0, 0, 0], []
    for cid, h in histories.items():
        days = {}
        for rid, rating in h["revs"]:
            days.setdefault((rid / 1000 - cutoff) // DAY, []).append((rid, rating))
        for i, day in enumerate(days.values()):
            if day[0][0] not in took:
                continue
            seconds = sum(took.get(rid, 0) for rid, _ in day) / 1000
            if i == 0:
                if h["complete"]:
                    starts.append((cid, len(day)))
                    if seconds:
                        first.append(seconds)
                continue
            rating = day[0][1]
            if rating > 1:
                ratings[rating - 2] += 1
            if seconds:  # imported reviews can lack it
                (passed if rating > 1 else forgot).append(seconds)
    return SimpleNamespace(passed=passed, forgot=forgot, first=first, ratings=ratings, starts=starts)


def read(col, cfg, group=None, now=None, seed=1):
    """Everything `play` needs, from the collection."""
    now, cutoff = now or time.time(), col.sched.day_cutoff
    decks = _decks(col, cfg, group)
    cards = {cid: (did, ctype, queue) for cid, did, ctype, queue in col.db.execute(
        "select id, (case when odid then odid else did end), type, queue from cards") if did in decks}
    histories = {cid: h for cid, h in ops.read_histories(col).items() if cid in cards}
    took = dict(col.db.all("select id, time from revlog where id >= ? and ease > 0", int(cutoff - YEAR * DAY) * 1000))
    cost = measure(histories, took, cutoff)
    rng = random.Random(seed)

    def pick(found, n):
        return rng.sample(found, n) if len(found) > n else found

    def state(cid, answers=None):
        h = histories[cid]
        return history.replay(fsrs7, decks[cards[cid][0]].params, dict(h, revs=h["revs"][:answers]))

    active = [cid for cid in histories if cards[cid][1] != 0 and cards[cid][2] != ops.QUEUE_SUSPENDED]
    old = [(decks[cards[cid][0]], state(cid), max(0, now - histories[cid]["revs"][-1][0] / 1000) / DAY) for cid in pick(active, SAMPLE)]
    since = (cutoff - PACE * DAY) * 1000
    learned = sum(h["complete"] and h["revs"][0][0] >= since for h in histories.values())
    waiting = sum(ctype == 0 and queue != ops.QUEUE_SUSPENDED for _, ctype, queue in cards.values())
    new = [(decks[cards[cid][0]], state(cid, answers), None) for cid, answers in pick(cost.starts, SAMPLE_NEW)]
    if new:
        new = [new[i % len(new)] for i in range(SAMPLE_NEW)]
    lately = sum(took.get(rid, 0) for h in histories.values() for rid, _ in h["revs"] if rid >= (cutoff - LATELY * DAY) * 1000)
    return SimpleNamespace(old=old, new=new, cards=len(active), cost=cost, lately=lately / 60000 / LATELY,
                           coming=min(waiting, round(learned * YEAR / PACE)) if new and cost.first else 0,
                           retention=cfg["retention"] if group is None else ops.settings_for(cfg, group).retention)


def one_card(deck, st, gone, rng, cost, days=YEAR):
    """Play one card through. gone: days since its last answer. Returns ([(day, seconds)] of its
    reviews, a function: the chance to remember it on a day). Reviews are on time, the first
    one today if the card is overdue; a forgotten card is learned again on the same day."""
    w, last, reviews, states = deck.params, -gone, [], []
    while True:
        states.append((last, st))
        wait = min(max(1, round(ops.interval_for(deck, st))), deck.max_interval)
        day = max(0, last + wait)
        if day >= days:
            break
        gap = day - last
        if rng.random() < fsrs7.retrievability(w, gap, st):
            st = fsrs7.step(w, st, gap, rng.choices((2, 3, 4), cost.ratings)[0])
            reviews.append((day, cost.pass_seconds))
        else:
            st = fsrs7.step(w, fsrs7.step(w, st, gap, 1), 10 / 1440, 3)
            reviews.append((day, cost.forgot_seconds))
        last = day

    def chance(day):
        at, state = next(q for q in reversed(states) if q[0] <= day)
        return fsrs7.retrievability(w, day - at, state)
    return reviews, chance


def play(data, progress=None, seed=1):
    """The result for every level, or None with too few reviews.
    rows: retention, minutes and reviews a day, known: cards remembered in a year, extra: minutes
    for one more known card than on the level before; price: minutes in its first year for one
    more known card by learning new ones (None without new cards)."""
    c = data.cost
    if len(c.passed) < PASSED or len(c.forgot) < FORGOTTEN or not data.old:
        return None

    def mean(x):
        return sum(x) / len(x)

    cost = SimpleNamespace(ratings=c.ratings, pass_seconds=mean(c.passed), forgot_seconds=mean(c.forgot))
    first = mean(c.first) if c.first else 0
    now, rows = data.retention, []
    steps = levels(now)
    for n, level in enumerate(steps):
        decks = {}

        def at_level(deck):
            if id(deck) not in decks:
                decks[id(deck)] = copy.copy(deck)
                decks[id(deck)].retention = level
            return decks[id(deck)]

        seconds = reviews = known = 0
        for i, (deck, st, gone) in enumerate(data.old):
            if progress and i % 50 == 0:
                progress(n, len(steps))
            done, chance = one_card(at_level(deck), st, gone, random.Random(f"{seed} {i}"), cost)  # the same luck on every level
            share = data.cards / len(data.old)
            seconds += share * sum(s for _, s in done)
            reviews += share * len(done)
            known += share * chance(YEAR)
        whole = year = 0
        for i, (deck, st, _) in enumerate(data.new):
            if progress and i % 50 == 0:
                progress(n, len(steps))
            done, chance = one_card(at_level(deck), st, 0, random.Random(f"{seed} new {i}"), cost)
            whole += first + sum(s for _, s in done)
            year += chance(YEAR)
            here = YEAR * (i + 0.5) / len(data.new)  # learned evenly over the year, so many days are left
            share = data.coming / len(data.new)
            seconds += share * (first + sum(s for day, s in done if day < here))
            reviews += share * sum(day < here for day, _ in done)
            known += share * chance(here)
        rows.append(SimpleNamespace(retention=level, minutes=seconds / 60 / YEAR, reviews=reviews / YEAR, known=known, extra=None,
                                    price=whole / 60 / year if data.new and c.first else None))
    for a, b in zip(rows, rows[1:]):
        more = b.known - a.known
        b.extra = (b.minutes - a.minutes) * YEAR / more if more > 0 else None
    return SimpleNamespace(rows=rows, now=now, cards=data.cards + data.coming, coming=data.coming, lately=data.lately)
