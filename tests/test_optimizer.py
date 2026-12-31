"""The whole way from the review log to new parameters: which cards and reviews are used
(against Anki's own optimizer), unusual histories and settings, and training against
fsrs-rs. Usage: python tests/test_optimizer.py ADDON"""
import calendar
import hashlib
import json
import math
import os
import random
import struct
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
pkg = types.ModuleType("fsrs7_sync")
pkg.__path__ = [os.path.abspath(sys.argv[1])]
sys.modules["fsrs7_sync"] = pkg

import dual  # noqa: E402
from anki.collection import Collection  # noqa: E402
from fsrs7_sync import collection_ops as ops, comparison, fsrs7, optimizer, training  # noqa: E402

rng, checks, DAY, W = random.Random(), 0, 86400, fsrs7.DEFAULT_PARAMETERS
LEARN, REVIEW, RELEARN, FILTERED, MANUAL, RESCHEDULED = range(6)


def check(cond, *what):
    global checks
    checks += 1
    assert cond, what


def new_col():
    col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
    col.set_config("fsrs", True)
    return col


used_ids = set()


def log(col, cid, t, ease, kind=REVIEW, ivl=3, factor=2500):
    rid = int(t * 1000)
    while rid in used_ids:
        rid += 1
    used_ids.add(rid)
    col.db.execute("insert into revlog values (?,?,-1,?,?,1,?,5000,?)", rid, cid, ease, ivl, factor, kind)


def card(col, did, tags=()):
    n = col.new_note(col.models.by_name("Basic"))
    n["Front"], n.tags = str(rng.random()), list(tags)
    col.add_note(n, did)
    c = n.cards()[0]
    c.type, c.queue, c.ivl, c.due = 2, 2, rng.randint(1, 30), 5
    col.update_card(c)
    return c.id


def preset(col, name, **options):
    conf = col.decks.add_config(name)
    conf.update(options)
    col.decks.update_config(conf)
    return conf


# ------------------------------------------------------------------ the cards and reviews, against Anki's own optimizer
SEARCHES = ["", "", "  ", "-is:suspended", "deck:*", "is:suspended", "tag:good", "-tag:good -is:suspended", "prop:ivl>9 or tag:good",
            "-deck:Two", "deck:nothing"]


def messy(seed):
    """A collection with everything that happens to review logs."""
    rng.seed(seed)
    col, now = new_col(), time.time()
    presets = [preset(col, name, weightSearch=rng.choice(SEARCHES), ignoreRevlogsBeforeDate=rng.choice(["", "", "nonsense", time.strftime("%Y-%m-%d", time.gmtime(now - rng.randint(5, 300) * DAY))]))
               for name in ("P one", "P two", "P::3")] + [col.decks.get_config(1)]
    decks = [col.decks.id(n) for n in ("One", "One::Sub", "Two", "Three", "Default")]
    for did in decks:
        d = col.decks.get(did)
        d["conf"] = rng.choice(presets)["id"]
        col.decks.save(d)
    cids = []
    for _ in range(170):
        cid = card(col, rng.choice(decks), ["good"] if rng.random() < 0.4 else [])
        cids.append(cid)
        t = now - rng.uniform(1, 400) * DAY
        for k in range(rng.choice([0, 1, 2, 5, 12, 30])):
            kind = rng.choices(range(6), (4, 8, 2, 1.5, 0.5, 0.5))[0] if k or rng.random() < 0.3 else LEARN
            log(col, cid, t, 0 if kind in (MANUAL, RESCHEDULED) else rng.randint(1, 4), kind, rng.choice([-60, -600, -90000, 0, 1, 3, 40]),
                rng.choice([0, 0, 2500, 700]) if kind in (FILTERED, MANUAL) else rng.choice([2500, 550]))
            t += rng.choice([rng.uniform(5, 3000), rng.uniform(3000, 90000), rng.uniform(1, 30) * DAY])
            if t > now + rng.choice([0, 0, 0, 3 * DAY]):  # rarely answers from the future: a clock was wrong
                break
    col.sched.suspend_cards(rng.sample(cids, 20))
    f = col.decks.new_filtered("Filtered")
    for cid in rng.sample(cids, 20):
        c = col.get_card(cid)
        c.odid, c.did, c.odue = c.did, f, 5
        col.update_card(c)
    gone = rng.sample(cids, 8)
    for cid in gone:  # their answers stay in the log
        col.db.execute("delete from cards where id = ?", cid)
    return col


def as_fsrs_6(cards, cutoff, w):
    """(answers on a later day, FSRS-6's log loss on them) like Anki reports it: later answers count more."""
    items = []
    for revs in cards:
        state = None
        for (rid, rating), gap in zip(revs, comparison.day_gaps([rid for rid, _ in revs], cutoff)):
            if state is None:
                state = comparison.first_6(w, rating)
                continue
            if gap > 0:
                p = min(max(comparison.recall_6(w, gap, state[0]), 0.0001), 0.9999)
                items.append((rid, -math.log(p if rating > 1 else 1 - p)))
            state = comparison.step_6(w, state, gap, rating)
    n = len(items)
    weights = [0.25 + 0.75 * (i / max(n - 1, 1)) ** 3 for i in range(n)]
    return n, sum(k * x for k, (_, x) in zip(weights, sorted(items))) / sum(weights) if n else 0


compared = searched = 0
for seed in range(26):
    col = messy(seed)
    before = col.mod, col.db.all("select * from cards"), col.db.scalar("select count() from revlog")
    cutoff, home = col.sched.day_cutoff, dict(col.db.all("select id, (case when odid then odid else did end) from cards"))
    ours = ops.training_histories(col, ops.DEFAULT_CONFIG)
    w6 = [x * rng.uniform(0.9, 1.1) for x in comparison.DEFAULT_6]
    w6[20] = min(w6[20], 0.8)
    whole = 0
    for conf in col.decks.all_config():
        own = (conf["weightSearch"] or "").strip()
        search = f'preset:"{conf["name"]}" ({own or "-is:suspended"})'
        try:
            ignore = calendar.timegm(time.strptime(conf["ignoreRevlogsBeforeDate"], "%Y-%m-%d")) * 1000
        except ValueError:
            ignore = 0
        mine = optimizer.usable({cid: h for cid, h in ours.items() if ops.preset_of(col, home[cid])["id"] == conf["id"]})
        n, loss = as_fsrs_6(mine, cutoff, w6)
        theirs = col._backend.compute_fsrs_params(search=search, current_params=[], ignore_revlogs_before_ms=ignore, num_of_relearning_steps=1, health_check=False)
        check(theirs.fsrs_items == n, "as many reviews as Anki's own optimizer", seed, search, ignore, theirs.fsrs_items, n)
        if n:
            anki = col._backend.evaluate_params_legacy(params=w6, search=search, ignore_revlogs_before_ms=ignore).log_loss
            check(abs(anki - loss) < 1e-3 * max(1, loss), "the same reviews, ratings and gaps", seed, search, anki, loss)
            compared, searched = compared + n, searched + bool(own) * n
        whole += n
    check(whole == as_fsrs_6(optimizer.usable(ours), cutoff, w6)[0], "nothing besides")
    check(before == (col.mod, col.db.all("select * from cards"), col.db.scalar("select count() from revlog")), "it only reads")
    col.close()
check(compared > 1500 and searched > 500, compared, searched)
print(f"the cards and reviews are those of Anki's own optimizer: {compared} reviews in 26 collections")


# ------------------------------------------------------------------ simulated users
def user(seed, cards, most, spread=0.25):
    """({card: history}, the parameters this memory follows)"""
    r = random.Random(seed)
    true, out = optimizer.clip([x * math.exp(r.gauss(0, spread)) for x in W]), {}
    for cid in range(cards):
        t, rating = 1_700_000_000_000 + r.randint(0, 300 * DAY * 1000), r.choices([1, 2, 3, 4], (3, 1, 5, 1))[0]
        revs, st = [(t, rating)], fsrs7.init_state(true, rating)
        for _ in range(r.randint(1, most)):
            days = min(max(fsrs7.interval(true, st, r.choice([0.85, 0.9, 0.95])) * math.exp(r.gauss(0, 0.5)), 0.0007), 700)
            t += int(days * DAY * 1000)
            rating = 1 if r.random() > fsrs7.retrievability(true, days, st) else r.choices([2, 3, 4], (1, 6, 1))[0]
            revs.append((t, rating))
            st = fsrs7.step(true, st, days, rating)
        out[cid] = {"revs": revs, "complete": True}
    return out, true


def usable_params(w):
    """Allowed, and every interval they give is a sensible one."""
    check(len(w) == 34 and ops._params_problem(w) is None and w == [round(x, 4) for x in w], w)
    for first in (1, 2, 3, 4):
        st = fsrs7.init_state(w, first)
        for rating in (1, 3, 3, 2, 3, 4, 1, 1, 3, 3):
            days = fsrs7.interval(w, st, 0.9)
            check(0 < days <= fsrs7.S_MAX and all(map(math.isfinite, st)), w, st, days)
            st = fsrs7.step(w, st, days, rating)


# ------------------------------------------------------------------ whole trainings with many batches against fsrs-rs, digit by digit
class Order:
    """Visits the batches in the order fsrs-rs did."""
    def __init__(self, orders):
        self.orders = list(orders)

    def shuffle(self, order):
        order[:] = self.orders.pop(0)


def single(w):
    return [struct.unpack("f", struct.pack("f", x))[0] for x in w]


exact, Random = optimizer.batch_loss_grad, random.Random
with open(os.path.join(HERE, "fsrs_rs_trained.json"), encoding="utf-8") as f:
    for q in json.load(f):
        h, true = user(q["seed"], q["cards"], q["most"])
        check(hashlib.sha256(json.dumps([h[c]["revs"] for c in h]).encode()).hexdigest() == q["sha256"], "the same reviews as then")
        data = optimizer.build_dataset(h)
        theirs = optimizer.evaluate(q["params"], data)

        def fit():
            optimizer.random.Random = lambda seed: Order(q["orders"])
            try:
                return optimizer.optimize(data, penalties=q["penalties"])
            finally:
                optimizer.random.Random = Random

        # fsrs-rs keeps parameters in 32 bits: one at its limit, e.g. 0.01, is a little below it and gets no gradient
        optimizer.batch_loss_grad = lambda w, cards: exact(single(w), cards)
        w = fit()[0]
        optimizer.batch_loss_grad = exact
        off = max(abs(a - b) for a, b in zip(w, q["params"]))
        check(off < 2e-3, "the same parameters as fsrs-rs", q["seed"], off)
        # the add-on takes the true gradient there, which is no worse
        w, before, after, better = fit()
        check(after < theirs + 1e-3, q["seed"], after, theirs)
        w, before, after, better = optimizer.optimize(data, penalties=q["penalties"])
        usable_params(w)
        check(abs(before - optimizer.evaluate(W, data)) < 1e-12 and abs(after - optimizer.evaluate(w, data)) < 1e-12 and better == (after < before))
        if sum(len(c[0]) - 1 for c in data) > 3000:  # enough to find the memory they came from
            check(after < optimizer.evaluate(true, data) + 0.005 < before, before, after)
        check(optimizer.optimize(data, penalties=q["penalties"])[0] == w, "the same again")
print("whole trainings match fsrs-rs")

# ------------------------------------------------------------------ extreme parameters and histories: no errors, right derivatives
LOW, HIGH = optimizer.clip([-1e9] * 34), optimizer.clip([1e9] * 34)
rng.seed(5)
for i in range(400):
    w = optimizer.clip([rng.choice([a, b, rng.uniform(a, b)]) for a, b in zip(LOW, HIGH)])
    some = []
    for _ in range(4):
        k, again = rng.choice([2, 3, 8, 40]), rng.choice([0, 0.3, 1])
        some.append(([1 if rng.random() < again else rng.choice([2, 3, 4]) for _ in range(k)],
                     [0.0] + [rng.choice([1.2e-8, 1e-4, 0.01, 1, 30, 4000, 20000]) * rng.uniform(1, 1.5) for _ in range(k - 1)],
                     [0.0] + [rng.uniform(0.07, 1) for _ in range(k - 1)], [1.0] * k))
    loss, grad = optimizer.batch_loss_grad(w, some)
    value, push = optimizer.schedule_penalty(w)
    check(all(map(math.isfinite, [loss, value, optimizer.evaluate(w, some)] + grad + push)), w)
    if i % 8 == 0:
        refs = [dual.loss_and_grad(fsrs7, w, c) for c in some]
        check(all(abs(sum(r[1][k] for r in refs) - grad[k]) < 1e-6 * max(1, abs(grad[k])) for k in range(34)), w)
for bad in (float("nan"), float("inf"), float("-inf")):
    check(ops._params_problem(optimizer.clip([bad] * 34)) is None, "clip gives usable numbers")

# one-sided and strange histories still give usable parameters
T = 1_700_000_000_000
day = DAY * 1000


def cards_of(n, ratings, gaps):
    return {cid: {"revs": [(T + cid * 7 + sum(gaps[:i]), r) for i, r in enumerate(ratings)], "complete": True} for cid in range(n)}


strange = {
    "always remembered": cards_of(100, [3] * 6, [day, 3 * day, 9 * day, 30 * day, 90 * day]),
    "always forgotten": cards_of(100, [1] * 6, [day] * 5),
    "always Easy": cards_of(100, [4] * 6, [5 * day] * 5),
    "only on the same day": cards_of(100, [1, 1, 3, 3, 3], [60_000, 600_000, 3_600_000, 9_000_000]),
    "a millisecond apart": cards_of(100, [3, 1, 3, 1, 3], [1] * 4),
    "ten years apart": cards_of(100, [3, 1, 3, 3, 1], [3650 * day] * 4),
    "one card": cards_of(1, [3, 1, 3, 3] * 400, [day] * 1599),
    "two answers each": cards_of(450, [3, 1], [day]),
}
for name, h in strange.items():
    for penalties in (True, False):
        w, before, after, better = optimizer.optimize(optimizer.build_dataset(h), penalties=penalties)
        usable_params(w)
        check(math.isfinite(before) and math.isfinite(after) and better == (after < before), name, before, after)
        check(better or penalties, "without the penalties it always fits these better", name, before, after)
try:
    optimizer.optimize([])
    check(False, "nothing to train on")
except ValueError as e:
    check("not enough" in str(e))
print("extreme parameters and one-sided histories OK")

# ------------------------------------------------------------------ the largest number of reviews, passes and steps
h, _ = user(8, 300, 9)
every = sum(len(q["revs"]) - 1 for q in h.values())
longest = max(len(q["revs"]) - 1 for q in h.values())
for limit in (1, 50, 400, every - 1, every, every + 1, None):
    cards = optimizer.usable(h, limit)
    n = sum(len(revs) - 1 for revs in cards)
    check(n == every if limit is None or limit >= every else limit <= n < limit + longest, limit, n, every)
    check(len({id(revs) for revs in cards}) == len(cards) and all(any(revs is q["revs"] for q in h.values()) for revs in cards), "whole cards, each once")
    check(cards == optimizer.usable(h, limit), "the same choice again")
check(optimizer.usable({1: {"revs": [(T, 3), (T + day, 3)], "complete": False}, 2: {"revs": [(T, 3)], "complete": True}}) == [], "no incomplete histories, no single answers")
data = optimizer.build_dataset(h)
batches = len(optimizer._batches(data))
for epochs in (1, 9, 100):
    seen = []
    usable_params(optimizer.optimize(data, epochs=epochs, progress=lambda done, total: seen.append((done, total)))[0])
    check(seen == [(i + 1, min(400, batches * epochs)) for i in range(min(400, batches * epochs))], "every step is reported", epochs, seen[-1])
for stop in (1, 5, batches):
    seen = []
    try:
        optimizer.optimize(data, epochs=1, progress=lambda done, total: seen.append(done) or done < stop)
        check(False, "not stopped")
    except optimizer.Cancelled:
        check(seen[-1] == stop, "stops at once")
stamps = sorted((rid, weight) for revs, c in zip(optimizer.usable(h), data) for (rid, _), weight in list(zip(revs, c[2]))[1:])
check([x for _, x in stamps] == sorted(x for _, x in stamps) and abs(stamps[0][1] - 0.0667) < 1e-12, "newer reviews count more")

# ------------------------------------------------------------------ from a collection
def study(col, dids, histories, tags=()):
    """Cards in these decks with these reviews."""
    out = []
    for h in histories.values():
        cid = card(col, rng.choice(dids), tags)
        out.append(cid)
        for i, (rid, rating) in enumerate(h["revs"]):
            log(col, cid, rid / 1000, rating, REVIEW if i else LEARN)
    return out


def train(deck=None, stop=lambda: False, **settings):
    shown = []
    r = training.train(col, dict(ops.DEFAULT_CONFIG, **settings), deck, stop, lambda *a: shown.append(a))
    check(all(used == r.used and 0 < done <= total and left >= 0 for used, done, total, left in shown))
    return r


def fails(text, deck=None, **settings):
    try:
        train(deck, **settings)
    except ValueError as e:
        return check(text in str(e), str(e), text)
    check(False, "no message", text)


col = new_col()
main, old = col.decks.id("Main"), col.decks.id("Old")
good, _ = user(21, 130, 8)
crammed, _ = user(22, 130, 8, 0.9)  # quite another memory
study(col, [main], good)
bad = study(col, [old], crammed, ["crammed"])
state = col.mod, col.db.all("select * from cards")
n = {name: sum(len(q["revs"]) - 1 for q in h.values()) for name, h in (("good", good), ("both", {**good, **{-1 - c: q for c, q in crammed.items()}}))}
alone = optimizer.optimize(optimizer.build_dataset(good))[0]
both = train()
check(both.used.startswith(f"{n['both']:,} reviews of 260 cards (including ") and both.used.endswith("same-day reviews)"), both.used)
check(both.params != alone and not both.same)
rule = [{"deck": "Main"}]
check(train("Main", decks=rule).params == alone == train(onlyListedDecks=True, decks=rule).params == train(decks=[{"deck": "Old", "params": W}]).params,
      "one deck, only the listed ones, all but one with its own")
again = train(params=alone, onlyListedDecks=True, decks=rule)
check(again.same and again.params == alone and again.before == again.after and not again.better and "gave the same ones" in training.up_to_date(again))
worse = train("Main", decks=[{"deck": "Main", "params": both.params}])
check(abs(worse.before - optimizer.evaluate(both.params, optimizer.build_dataset(good))) < 1e-12, "compared with the deck's own parameters, not the shared ones")

# long intervals that no reviews back up: under 1,000 reviews the default parameters, above that a question
long_ones = [*W[:2], W[2] * 3, *W[3:]]
at85 = ops.settings_for(dict(ops.DEFAULT_CONFIG, retention=0.85), "")
usual, far = training.first_good(W, at85), training.first_good(long_ones, at85)
check(1.5 * usual < far, usual, far)


def waits(n, days, then=3, first=3):
    return [[(0, first), (int(days * training.DAY), then)]] * n


def backed(cards, params=long_ones, s=at85):
    return training.tried(params, cards, s)


check(backed([]) == backed(waits(500, 10)) == (False, 0) == backed(waits(500, far, first=1)) == backed(waits(500, far, first=4)), "nobody waited long after a first Good")
check(backed(waits(19, far / 2 + 1) + waits(90, far / 2 - 1)) == (False, 19) and backed(waits(20, far / 2 + 1)) == (True, 20), "20 did")
check(backed(waits(19, 2, 1) + waits(900, 0.01, 1)) == (False, 0) and backed(waits(20, 2, 1)) == (True, 0) and backed(waits(12, 2, 1) + waits(8, far)) == (True, 8), "or were forgotten, but not within minutes")
check(backed([], W)[0] and backed([], [*W[:2], W[2] * 1.05, *W[3:]])[0], "usual intervals need nothing")
check(backed([], s=types.SimpleNamespace(retention=0.85, rising=False, max_interval=int(usual)))[0] and backed([], s=types.SimpleNamespace(retention=0.99, rising=False, max_interval=36500))[0], "nor short ones")
hard = [W[0], W[2] * 3, *W[2:]]
check(training.first_good(hard, at85) == fsrs7.interval(hard, fsrs7.init_state(hard, 2), 0.85) > usual, "a long Hard makes Good as long, as in the script")
days = f"{far:,.0f} days"
for cards, text in (([], "None of these cards has"), (waits(1, far), "Only 1 of these cards has"), (waits(2, far), "Only 2 of these cards have")):
    check(training.guess(long_ones, cards, at85) == f"New cards you answer Good would come back after {days}. {text} waited even half that long after a first Good, so this is a guess.")

real_optimize = optimizer.optimize
near = [*W[:4], W[4] * 0.99, *W[5:]]


def outcome(result, cards_in, start=W, deck=None, **settings):
    """train() when the training itself gives `result`"""
    optimizer.optimize = lambda data, start, **k: (result, optimizer.evaluate(start, data), optimizer.evaluate(result, data), optimizer.evaluate(result, data) < optimizer.evaluate(start, data))
    training.ops.training_histories, kept = lambda *a: cards_in, training.ops.training_histories
    try:
        return train(deck, params=start, retention=0.85, **settings)
    finally:
        optimizer.optimize, training.ops.training_histories = real_optimize, kept


def people(cards, then, wait=3):
    """Every card: Good, then after a few days `then`, then Good again and again within the day."""
    return {c: {"revs": [(c, 3), (c + int(wait * training.DAY), then), *[(c + int((wait + 1 + k) * training.DAY), 3) for k in range(8)]], "complete": True} for c in range(cards)}


few, many = people(60, 3), people(200, 3)  # 540 and 1,800 reviews
r = outcome(long_ones, few)
check(r.params == W and r.same and not training.question(r) and training.up_to_date(r) ==
      f"Nothing was changed. Optimized on {r.used}. {training.guess(long_ones, [], at85)} With so few reviews, the default parameters are used instead: they give {usual:.0f} days.", training.up_to_date(r))
r = outcome(long_ones, few, start=long_ones)
check(r.params == W and not r.same and not training.question(r) and "the default parameters are used instead" in r.instead, "long ones from before go too")
better, worse = sorted(([*W[:2], W[2] * k, *W[3:]] for k in (0.9, 1.1)), key=lambda w: optimizer.evaluate(w, optimizer.build_dataset(few)))
r = outcome(long_ones, few, start=better)
check(r.params == better and r.same and "your current parameters are used instead" in r.instead and not training.question(r), "current ones that fit better than the default ones stay")
r = outcome(long_ones, few, start=worse)
check(r.params == W and not r.same and r.after < r.before and "the default" in r.instead)
r = outcome(long_ones, few, deck="Main", decks=[{"deck": "Main", "params": long_ones}])
check(r.params == W and r.instead)
r = outcome(long_ones, people(60, 1))
check(r.params == long_ones and not r.instead and not r.doubt, "many forgotten: these long ones are not a guess")
r = outcome(long_ones, many)
check(r.params == long_ones and not r.instead and f"after {days} instead of {usual:.0f} days." in r.doubt and r.doubt in training.question(r) and training.question(r).endswith("Use the new ones anyway?" if r.better else "deleted cards."), training.question(r))
r = outcome(long_ones, many, start=[*W[:2], W[2] * 2.9, *W[3:]])
check(not r.doubt, "it asks once, not every month")
r = outcome(near, few)
check(r.params == near and not r.instead and not r.doubt)
check(1000 > len(few) * 9 and len(many) * 9 > 1000)

# the search in Deck Options picks the cards, as in Anki
conf = col.decks.get_config(1)
for search in ("-deck:Old", "-tag:crammed", "  deck:Main -is:suspended "):
    col.decks.update_config(dict(conf, weightSearch=search))
    r = train()
    check(r.params == alone and r.used.startswith(f"{n['good']:,} reviews of 130 cards (") and r.used.endswith("; cards picked by the search in Deck Options)"), search, r.used)
fails("Only 0 usable reviews; at least 400 are needed. The search below the FSRS parameters in Deck Options picks the cards", "Old", decks=[{"deck": "Old"}])
for search in ("(", "rated:x", '"', "deck:Main and", "re:[a"):
    col.decks.update_config(dict(conf, weightSearch=search))
    fails("has a mistake")
    fails("preset “Default”")
conf2 = preset(col, "Second", weightSearch="tag:nothing")
d = col.decks.get(old)
d["conf"] = conf2["id"]
col.decks.save(d)
fails("has a mistake")
col.decks.update_config(dict(conf, weightSearch=""))
r = train()
check(r.params == alone and "picked by" in r.used, "each preset has its own search")
check("picked by" not in train("Main", decks=rule).used, "only that of the decks it is about")
col.decks.update_config(dict(conf2, weightSearch=""))
check(train().params == both.params and state[1] == col.db.all("select * from cards"), "back to all cards")

# suspended cards: left out by Anki's standard search, used if one's own search finds them
col.sched.suspend_cards(bad)
check(train().params == alone, "suspended")
col.decks.update_config(dict(conf2, weightSearch="deck:Old"))
check(train().params == both.params, "but wanted")
col.decks.update_config(dict(conf2, weightSearch=""))

# deleted cards never count, not even with a search for everything
col.decks.update_config(dict(conf, weightSearch="deck:*"))
rows = col.db.scalar("select count() from revlog")
col.remove_notes(col.find_notes("deck:Old"))
check(train().params == alone and col.db.scalar("select count() from revlog") == rows)
col.decks.update_config(conf)

# damaged entries aren't answers: Anki's own optimizer gives up on them
cid = col.db.scalar("select id from cards")
first = col.db.scalar("select min(id) from revlog where cid = ?", cid) / 1000
for ease in (5, 9, -1, 100):
    log(col, cid, first - 3600, ease, LEARN)  # as the very first answer
    log(col, cid, first + 1, ease)
check(train().params == alone, "damaged ratings")
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
ops.rebuild_states(col, ops.get_config(col), False)
for ease in (0, 5):
    log(col, cid, time.time() - 60, ease)  # as the latest entry
check(ops.stale_state_cids(col) == [], "nor do they make a card look out of date, again and again")
log(col, cid, time.time() - 30, 3)
check(ops.stale_state_cids(col) == [cid], "a real answer does")
col.db.execute("delete from revlog where id = (select max(id) from revlog)")

# answers from the future (the clock was wrong), and one from 1970
log(col, card(col, main), 5, 3, LEARN)
strange = card(col, main)
log(col, strange, 6, 3, LEARN)
for days in (-400, 1, 30, 4000):
    log(col, strange, time.time() + days * DAY, 3)
usable_params(train().params)

# stopped at the start, or in the middle
for after in (0, 7):
    asked = []
    try:
        train(stop=lambda: asked.append(1) or len(asked) > after)
        check(False, "not stopped")
    except optimizer.Cancelled:
        check(len(asked) == after + 1)

# or when only the last calculations are left (seconds in a big collection)
asked = []
train(stop=lambda: asked.append(1) and False)
try:
    train(stop=lambda: asked.pop() and not asked)
    check(False, "the last look counts too")
except optimizer.Cancelled:
    check(not asked)

# 400 are enough, 399 aren't; same-day ones count, first answers don't
col = new_col()
for cid in range(100):
    study(col, [1], cards_of(1, [3, 3, 1, 3, 3], [60_000 + cid, day, 60_000, 4 * day]))
usable_params(train().params)
check(train().used == "400 reviews of 100 cards (including 200 same-day reviews)", train().used)
usable_params(train(optimizerEpochs=1).params)
usable_params(train(optimizerEpochs=100, optimizerSchedulingPenalties=False).params)
col.db.execute("delete from revlog where id = (select max(id) from revlog)")
fails("Only 399 usable reviews; at least 400 are needed. Reviews of deleted and suspended cards don't count.")
col.db.execute("delete from revlog")
fails("Only 0 usable reviews")
print("training from a collection OK")
print(f"OPTIMIZER OK ({checks} checks)")
