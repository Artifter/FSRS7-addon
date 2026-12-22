"""The numbers behind the comparison in Settings, against Anki's own FSRS-6.

    python tests/test_comparison.py ADDON_DIR

Needs: pip install anki.
"""
import math
import os
import random
import sys
import tempfile
import time
import types

pkg = types.ModuleType("f")
pkg.__path__ = [os.path.abspath(sys.argv[1])]
sys.modules["f"] = pkg
from anki.collection import Collection  # noqa: E402
from f import collection_ops as ops, comparison as cmp, fsrs7, history  # noqa: E402

checks = 0


def check(cond, msg):
    global checks
    if not cond:
        raise AssertionError(msg)
    checks += 1


path = os.path.join(tempfile.mkdtemp(), "c.anki2")
col = Collection(path)
col.db.execute("update col set crt = crt - 1000 * 86400")  # not a collection's first day
col.close()
col = Collection(path)
col.set_config("fsrs", True)
rng = random.Random(3)
tuned = [round(x * rng.uniform(0.85, 1.2), 4) for x in cmp.DEFAULT_6]
decks = {}
for name, params, retention, sm2, longest in (("Plain", [], 0.9, 0.9, 36500), ("Tuned", tuned, 0.85, 0.8, 60)):
    did = decks[name] = col.decks.id(name)
    conf = col.decks.get_config(col.decks.add_config_returning_id(name))
    conf["fsrsParams6"], conf["desiredRetention"], conf["sm2Retention"] = params, retention, sm2
    conf["rev"]["maxIvl"] = longest
    col.decks.update_config(conf)
    deck = col.decks.get(did)
    deck["conf"] = conf["id"]
    col.decks.save(deck)
now, used = time.time(), set()


def card(did, answers, kinds, factor):
    n = col.new_note(col.models.by_name("Basic"))
    n["Front"] = str(rng.random())
    col.add_note(n, did)
    c = n.cards()[0]
    for (ago, rating), kind in zip(answers, kinds):
        rid = int((now - ago * 86400) * 1000)
        while rid in used:
            rid += 1
        used.add(rid)
        col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)", rid, c.id, -1, rating, rng.choice([1, 7, 30]), 1,
                       factor, 5000, kind)
    c.type = c.queue = 2
    c.ivl, c.due = 10, col.sched.today
    col.update_card(c)
    return c.id


made = []
for i in range(400):
    days = sorted((rng.choice([rng.uniform(0.001, 300), rng.uniform(100, 100.3)]) for _ in range(rng.randint(1, 9))), reverse=True)
    whole = rng.random() < 0.7  # else the history starts in the middle
    name = rng.choice(["Plain", "Tuned"])
    made.append((name, card(decks[name], [(d, rng.randint(1, 4)) for d in days], [0 if whole else 1] + [1] * 8,
                            rng.choice([0, 250, 900, 1300, 2500, 3100]))))

# ---- FSRS-6: the same memory as Anki
hists, cut = ops.read_histories(col), 0
for name, cid in made:
    anki, h = col.compute_memory_state(cid), hists[cid]
    opt = ops.anki_options(col, decks[name])
    w = cmp.fill_6(opt.params)
    ids = [r[0] for r in h["revs"]]
    st = cmp.first_6(w, h["revs"][0][1]) if h["complete"] else cmp.start_6(w, h, opt.sm2_retention)
    cut += not h["complete"]
    for gap, (_, rating) in list(zip(cmp.day_gaps(ids, col.sched.day_cutoff), h["revs"]))[1:]:
        st = cmp.step_6(w, st, gap, rating)
    check(abs(st[0] / anki.stability - 1) < 2e-3 and abs(st[1] - anki.difficulty) < 5e-3, f"{name} {h}: {st} {anki}")
check(cut > 60, "histories cut off at the start are covered")
print(f"FSRS-6 equals Anki's own on {len(made)} histories, {cut} of them cut off")

# ---- parameters of older versions, retention for one deck
old = [0.4, 0.6, 2.4, 5.8, 4.93, 0.94, 0.86, 0.01, 1.49, 0.14, 0.94, 2.18, 0.05, 0.34, 1.26, 0.29, 2.61]
check(len(cmp.fill_6(old)) == len(cmp.fill_6(old + [0.5, 0.6])) == 21 and cmp.fill_6([]) == cmp.DEFAULT_6, "older parameters")
check(cmp.fill_6(old)[20] == 0.5, "with the old forgetting curve")
check(abs(cmp.recall_6(tuned, 12, 12) - 0.9) < 1e-12 and cmp.recall_6(tuned, 0, 3) == 1, "stability is the 90% interval")
check(abs(cmp.recall_6(tuned, cmp.interval_6(tuned, 12, 0.8), 12) - 0.8) < 1e-9, "interval and recall agree")
deck = col._backend.get_deck(decks["Plain"])
deck.normal.desired_retention = 0.77  # what Deck Options › "This deck" saves
col._backend.update_deck(deck)
opt = {name: ops.anki_options(col, did) for name, did in decks.items()}
check((opt["Plain"].retention, opt["Tuned"].retention, opt["Tuned"].max_interval) == (0.77, 0.85, 60), f"Deck Options {opt}")
print("Deck Options are read right, also a retention for one deck")

# ---- the averages, against a plain count
own = [round(x * 1.05, 4) for x in ops.DEFAULT_CONFIG["params"]]
cfg = dict(ops.DEFAULT_CONFIG, retention=0.88, decks=[{"deck": "Tuned", "retention": 0.93, "maxInterval": 40}])
looked = []
before = col.db.all("select * from cards"), col.mod
out = cmp.on_reviews(col, cfg, progress=lambda n, total: looked.append((n, total)))
check((col.db.all("select * from cards"), col.mod) == before and looked, "reads only")
rows, due, loss = [], {6: [0] * 31, 7: [0] * 31}, [0.0, 0.0, 0]
for name, cid in made:
    h, o, s = hists[cid], opt[name], ops.settings_for(cfg, name)
    w = cmp.fill_6(o.params)
    revs = h["revs"]
    st6 = cmp.first_6(w, revs[0][1]) if h["complete"] else cmp.start_6(w, h, o.sm2_retention)
    gaps = cmp.day_gaps([r[0] for r in revs], col.sched.day_cutoff)
    for i in range(1, len(revs)):
        st7 = history.replay(fsrs7, s.params, dict(h, revs=revs[:i]))
        t = (revs[i][0] - revs[i - 1][0]) / 86400000
        p6, p7, y = cmp.recall_6(w, gaps[i], st6[0]), fsrs7.retrievability(s.params, t, st7), revs[i][1] > 1
        if h["complete"]:
            rows.append((t, y, p6, p7))
            if gaps[i]:
                loss = [loss[0] - math.log(max(p6 if y else 1 - p6, 1e-4)), loss[1] - math.log(max(p7 if y else 1 - p7, 1e-4)), loss[2] + 1]
        st6 = cmp.step_6(w, st6, gaps[i], revs[i][1])
    ago = int((col.sched.day_cutoff - revs[-1][0] // 1000) // 86400)
    st7 = history.replay(fsrs7, s.params, h)
    for k, ivl, most in ((6, cmp.interval_6(w, st6[0], o.retention), o.max_interval),
                         (7, fsrs7.interval(s.params, st7, s.retention), s.max_interval)):
        day = max(0, min(max(1, round(ivl)), most) - ago)
        for d in range(day, 31):
            due[k][d] += 1
check(sum(b[1] for b in out.buckets) == len(rows), "every answer after the first is counted")
low = 0
for (name, end), b in zip(cmp.BUCKETS, out.buckets):
    mine = [r for r in rows if low <= r[0] < end]
    low = end
    check(b[0] == name and b[1] == len(mine), f"{b} {len(mine)}")
    for got, k in zip(b[2:], (1, 2, 3)):
        check(got is None and not mine or abs(got - sum(r[k] for r in mine) / len(mine)) < 1e-9, f"averages {b}")
check(out.reviews == loss[2] and abs(out.loss_6 - loss[0] / loss[2]) < 1e-9 and abs(out.loss_7 - loss[1] / loss[2]) < 1e-9, "log loss")
check(out.due_6 == due[6] and out.due_7 == due[7] and out.due_7[-1] > out.due_7[0], f"cards due {out.due_6} {due[6]}")
share = sum(name == "Plain" for name, _ in made) / len(made)
check(abs(out.retention_6 - (share * 0.77 + (1 - share) * 0.85)) < 1e-9 and abs(out.retention_7 - (share * 0.88 + (1 - share) * 0.93)) < 1e-9,
      "the average desired retention")
check(out.default_6 == sum(name == "Plain" for name, _ in made) and out.cards == 400 and not out.sampled, "defaults counted")

# the same dates as Reschedule all cards gives
ops.save_settings(col, dict(cfg, fuzz=False))
ops.rebuild_states(col, ops.get_config(col), True)
check(out.due_7 == [col.db.scalar("select count() from cards where due <= ?", col.sched.today + d) for d in range(31)],
      "cards due are what Reschedule all cards gives")
print("averages, log loss and due cards are right")

# ---- suspended cards, decks that aren't covered, a big collection
col.sched.suspend_cards([made[0][1]])
fewer = cmp.on_reviews(col, dict(cfg, onlyListedDecks=True))
check(fewer.cards == sum(name == "Tuned" for name, _ in made) and fewer.default_6 == 0, "only covered decks")
cmp.MAX_CARDS = 100
some = cmp.on_reviews(col, cfg)
check(some.sampled and some.cards == 400 and 0.6 < some.due_7[-1] / out.due_7[-1] < 1.4, f"a sample is scaled up {some.due_7[-1]} {out.due_7[-1]}")

# ---- reviews of someone who forgets exactly as FSRS-7 says, logged like Anki logs them:
# what really happened has to match what FSRS-7 predicts, at every distance
sim = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
truth, rows, rid = [round(x * rng.uniform(0.95, 1.05), 4) for x in ops.DEFAULT_CONFIG["params"]], [], 0
for i in range(1500):
    n = sim.new_note(sim.models.by_name("Basic"))
    n["Front"] = str(i)
    sim.add_note(n, 1)
    cid, t, last, st, kind = n.cards()[0].id, now - rng.uniform(20, 200) * 86400, None, None, 0
    for _ in range(12):
        if st is None:
            rating = rng.choice([1, 2, 3, 3])
            st = fsrs7.init_state(truth, rating)
        else:
            gap = (t - last) / 86400
            rating = rng.choice([2, 3, 3, 4]) if rng.random() < fsrs7.retrievability(truth, gap, st) else 1
            st = fsrs7.step(truth, st, gap, rating)
        ivl = fsrs7.interval(truth, st, 0.85)
        rows.append((int(t * 1000), cid, -1, rating, max(1, round(ivl)), 1, 2500, 5000, kind))
        kind = 1 if ivl >= 1 else 2 if kind else 0  # review, relearning, learning
        last, t = t, t + max(60, ivl * rng.uniform(0.7, 2) * 86400)
        if t > now:
            break
    sim.db.execute("update cards set type = 2, queue = 2, ivl = 5 where id = ?", cid)
seen = set()
for row in rows:
    rid = row[0]
    while rid in seen:
        rid += 1
    seen.add(rid)
    sim.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)", rid, *row[1:])
cmp.MAX_CARDS = 20000
real = cmp.on_reviews(sim, dict(ops.DEFAULT_CONFIG, params=truth))
check(sum(b[1] for b in real.buckets) == len(rows) - 1500, "no answer is lost, failed ones neither")
for name, n, right, _, p7 in real.buckets:
    if n >= 100:
        check(abs(right - p7) < 4 * math.sqrt(p7 * (1 - p7) / n), f"{name}: {right:.3f} happened, {p7:.3f} predicted, {n} reviews")
check(sum(b[1] >= 100 for b in real.buckets) >= 6 and real.loss_7 < real.loss_6, f"FSRS-7 is closer here {real.buckets}")
print("the dots match the truth:", ", ".join(f"{b[0]} {b[2]:.0%}/{b[4]:.0%}" for b in real.buckets if b[1]))

# ---- the first 30 days
for rating in (1, 2, 3, 4):
    a = cmp.after_first_answer(cmp.main_deck(col), cfg, rating)
    check(a.deck == cmp.after_first_answer(cmp.main_deck(col), cfg, 1).deck and abs(a.days[0] - 1 / 1440) < 1e-9 and abs(a.days[-1] - 30) < 1e-9, "range")
    check(all(r == 1 for t, r in zip(a.days, a.six) if t < 0.99) and all(x >= y for x, y in zip(a.six, a.six[1:]))
          and all(x > y for x, y in zip(a.seven, a.seven[1:])), "FSRS-6 is flat on the first day, FSRS-7 falls at once")
empty = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
nothing = cmp.on_reviews(empty, ops.DEFAULT_CONFIG)
check(nothing.cards == nothing.reviews == 0 and nothing.due_7 == [0] * 31, "an empty collection")
check(cmp.after_first_answer(cmp.main_deck(empty), ops.DEFAULT_CONFIG, 3).deck == "Default", "has curves too")
print(f"COMPARISON OK ({checks} checks)")
