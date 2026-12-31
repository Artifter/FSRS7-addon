"""What each retention costs, counted again in another way: the answer times straight from the
review log, and the year day by day with other luck. Usage: python tests/test_advisor.py ADDON"""
import math
import os
import random
import sys
import tempfile
import time
import types

ADDON = os.path.abspath(sys.argv[1])
pkg = types.ModuleType("fsrs7_sync")
pkg.__path__ = [ADDON]
sys.modules["fsrs7_sync"] = pkg

from anki.collection import Collection  # noqa: E402
from fsrs7_sync import advisor, collection_ops as ops, fsrs7  # noqa: E402

rng, checks, DAY = random.Random(3), 0, 86400
D = ops.DEFAULT_CONFIG["params"]


def check(cond, *what):
    global checks
    checks += 1
    assert cond, what


def near(a, b, far=1e-9):
    return abs(a - b) <= far * max(abs(a), abs(b), 1e-9)


# ------------------------------------------------------------------ a collection
col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
cutoff, now, used = col.sched.day_cutoff, time.time(), set()
for i in range(700):
    n = col.new_note(col.models.by_name("Basic"))
    n["Front"] = f"card {i}"
    col.add_note(n, col.decks.id(("A", "A::B", "C", "C::D")[i % 4]))
    c = n.cards()[0]
    if i >= 600:
        continue  # new cards
    t = now - rng.uniform(5, 600) * DAY
    for k in range(rng.randint(2, 14)):
        rid = int(t * 1000)
        while rid in used:
            rid += 1
        used.add(rid)
        ease = rng.choices((1, 2, 3, 4), (15, 10, 60, 15))[0]
        col.db.execute("insert into revlog values (?,?,-1,?,5,1,2500,?,?)", rid, c.id, ease, 0 if i % 50 == 0 else rng.randint(2000, 30000), 1 if k else 0)
        if k == 3 and i % 9 == 0:  # cramming doesn't count
            col.db.execute("insert into revlog values (?,?,-1,1,5,1,0,59000,3)", rid + 1, c.id)
            used.add(rid + 1)
        t += rng.uniform(60, 3000) if rng.random() < 0.3 else rng.uniform(1.1, 40) * DAY
        if t > now:
            break
    c.type, c.queue, c.ivl, c.due = 2, -1 if i % 20 == 7 else 2, 5, col.sched.today + 3
    col.update_card(c)
before = col.db.scalar("select mod from col"), col.db.all("select * from cards"), col.db.all("select * from revlog")

# ------------------------------------------------------------------ groups and costs
own = dict(ops.DEFAULT_CONFIG, retention=0.86, decks=[{"deck": "A", "retention": 0.93}, {"deck": "A::B", "maxInterval": 50}, {"deck": "C::D", "retention": 0.8}])
check(ops.validate(own) is None and advisor.groups(own) == [None, "A", "C::D"])
names = {None: ("A::B", "C"), "A": ("A",), "C::D": ("C::D",)}  # A::B has a rule without a retention: the shared one
seen = 0
for cfg, group, decks in [(own, g, names[g]) for g in names] + [(ops.DEFAULT_CONFIG, None, ("A", "A::B", "C", "C::D")),
                                                                (dict(own, onlyListedDecks=True), None, ("A::B",))]:
    data = advisor.read(col, cfg, group)
    here = {cid: q for cid, did, q in col.db.all("select id, did, queue from cards") if col.decks.name(did) in decks}
    passed, forgot, first, ratings, lately, new = [], [], [], [0, 0, 0], 0, 0
    for cid in here:
        log = [q for q in col.db.all("select id, ease, time, type from revlog where cid = ? order by id", cid) if q[3] != 3]
        if not log:
            continue
        lately += sum(q[2] for q in log if q[0] / 1000 >= cutoff - 30 * DAY)
        new += log[0][0] / 1000 >= cutoff - 90 * DAY
        ages = [math.floor((q[0] / 1000 - cutoff) / DAY) for q in log]
        for age in sorted(set(ages)):
            day = [q for q, a in zip(log, ages) if a == age]
            if age < -365:
                continue
            took = sum(q[2] for q in day) / 1000
            if age == ages[0]:
                first += [took] if took else []
                continue
            if day[0][1] > 1:
                ratings[day[0][1] - 2] += 1
            if took:
                (forgot if day[0][1] == 1 else passed).append(took)
    c = data.cost
    for mine, theirs in ((c.passed, passed), (c.forgot, forgot), (c.first, first)):
        check(len(mine) == len(theirs) and all(near(a, b) for a, b in zip(sorted(mine), sorted(theirs))), group, len(mine), len(theirs))
    check(c.ratings == ratings and near(data.lately, lately / 60000 / 30), group, c.ratings, ratings)
    waiting = col.db.scalar(f"select count() from cards where type = 0 and id in {tuple(here)}")
    check(data.coming == min(waiting, round(new * 365 / 90)) > 0, data.coming, waiting, new)
    active = sum(q == 2 for q in here.values())
    check(data.cards == len(data.old) == active, "suspended cards cost nothing", data.cards, active)
    check(data.retention == ops.settings_for(cfg, decks[0]).retention, group)
    seen += 1
check(seen == 5)


# ------------------------------------------------------------------ the year, day by day
def by_day(data, level, rounds):
    """[minutes a day, reviews a day, known cards], the mean of `rounds` years with other luck."""
    luck, sums = random.Random(99), [0, 0, 0]
    c = data.cost
    good, bad = sum(c.passed) / len(c.passed), sum(c.forgot) / len(c.forgot)
    for _ in range(rounds):
        cards = [[deck, st, -gone, 0] for deck, st, gone in data.old]
        for k in range(data.coming):
            deck, st, _ = luck.choice(data.new)
            cards.append([deck, st, 365 * (k + 0.5) / data.coming, 1])
            sums[0] += sum(c.first) / len(c.first) / 60 / 365
        for deck, st, last, is_new in cards:
            w, start = deck.params, last if is_new else 0
            day = start
            while day < 365:
                gap = day - last
                want = fsrs7.rising(level, st) if deck.rising else level
                # due on the first whole day that is nearest to the moment the chance falls to the wish
                if gap >= 1 and (fsrs7.retrievability(w, gap + 0.5, st) <= want or gap >= deck.max_interval):
                    rating = 1
                    if luck.random() < fsrs7.retrievability(w, gap, st):
                        rating = luck.choices((2, 3, 4), c.ratings)[0]
                    st, last = fsrs7.step(w, st, gap, rating), day
                    if rating == 1:
                        st = fsrs7.step(w, st, 600 / DAY, 3)
                    sums[0] += (good if rating > 1 else bad) / 60 / 365
                    sums[1] += 1 / 365
                day += 1
            sums[2] += fsrs7.retrievability(w, 365 - last, st)
    return [x / rounds for x in sums]


for cfg in (dict(own, risingRetention=False), dict(own, risingRetention=True, retention=0.9)):
    data = advisor.read(col, cfg)
    r = advisor.play(data)
    check([q.retention for q in r.rows] == sorted({0.7, 0.75, 0.8, 0.85, 0.9, 0.95, cfg["retention"]} - ({0.85} if cfg["retention"] == 0.86 else set())), r.rows)
    check(r.cards == data.cards + data.coming and r.now == cfg["retention"])
    for a, b in zip(r.rows, r.rows[1:]):
        check(a.minutes < b.minutes and a.reviews < b.reviews and a.known < b.known, "more retention: more work, more known", a, b)
        check(near(b.extra * (b.known - a.known), (b.minutes - a.minutes) * 365), b)
    for row in r.rows:
        if row.retention in (0.8, r.now):
            again = by_day(data, row.retention, 4)
            for name, mine, theirs, far in zip(("minutes", "reviews", "known"), (row.minutes, row.reviews, row.known), again, (0.08, 0.08, 0.03)):
                check(near(mine, theirs, far), name, cfg["risingRetention"], row.retention, mine, theirs)
    check(advisor.play(data).rows == r.rows, "the same numbers each time")

# ------------------------------------------------------------------ the price of new cards, too few reviews, stopping
data = advisor.read(col, own)
r = advisor.play(data)
data.coming = 0
check(advisor.play(data).rows[0].price == r.rows[0].price > 0 and advisor.play(data).cards == data.cards)
data.new = []
check(all(q.price is None for q in advisor.play(data).rows), "no new cards learned lately")
data.cost.forgot = data.cost.forgot[:19]
check(advisor.play(data) is None, "too few forgotten")
empty = Collection(os.path.join(tempfile.mkdtemp(), "e.anki2"))
check(advisor.play(advisor.read(empty, ops.DEFAULT_CONFIG)) is None)


def stop(done, total):
    raise RuntimeError("outdated")


try:
    advisor.play(advisor.read(col, own), stop)
    check(False)
except RuntimeError:
    pass
check(before == (col.db.scalar("select mod from col"), col.db.all("select * from cards"), col.db.all("select * from revlog")), "it only reads")
print(f"ADVISOR OK ({checks} checks)")
