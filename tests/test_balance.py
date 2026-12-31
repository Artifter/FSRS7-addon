"""Load balancing: against Anki's own, the script against Python, and all cards at once.
Needs node.

    python tests/test_balance.py ADDON_DIR
"""
import importlib
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import types
from collections import Counter

ADDON = os.path.abspath(sys.argv[1])
os.environ.pop("ANKI_TEST_MODE", None)
from anki.collection import Collection  # noqa: E402

pkg = types.ModuleType("addon")
pkg.__path__ = [ADDON]
sys.modules["addon"] = pkg
ops, balance = importlib.import_module("addon.collection_ops"), importlib.import_module("addon.balance")
rng = random.Random(5)


def new_col():
    col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
    col.set_config("fsrs", True)
    return col


def preset(col, did, **changes):
    conf = col.decks.add_config(f"p{did}")
    conf["easyDaysPercentages"] = changes.pop("easy", [1.0] * 7)
    conf["rev"].update(changes)
    col.decks.update_config(conf)
    deck = col.decks.get(did)
    deck["conf"] = conf["id"]
    col.decks.save(deck)
    return conf["id"]


def fill(col, did, days, nid=None):
    """Review cards due on these days from today."""
    last = col.db.scalar("select max(id) from cards") or 10 ** 12
    col.db.executemany(
        "insert into cards values (?,?,?,0,1,0,2,2,?,10,2500,5,0,0,0,0,0,'{}')",
        [(last + 7 * i + 7, nid or last + 7 * i, did, col.sched.today + d) for i, d in enumerate(days)])


# ------------------------------------------------------------------ what Anki itself chooses
def anki_days(easy, load, bury, sibling, stability):
    """How often Anki picks each day for Hard (Good has to be later than Hard), over many cards with the same memory."""
    col = new_col()
    did = col.decks.id("A")
    preset(col, did, easy=easy, bury=bury)
    fill(col, did, [d for d, n in enumerate(load) for _ in range(n)])
    last = int(time.time()) - 10 * 86400
    many = 1200
    first = 2 * 10 ** 12
    data = json.dumps({"s": stability, "d": 5, "dr": 0.9, "decay": 0.5, "lrt": last}).replace(" ", "")
    col.db.executemany("insert into cards values (?,?,?,0,1,0,2,2,?,10,2500,5,0,0,0,0,0,?)",
                       [(first + i * 13, 5000 + i, did, col.sched.today, data) for i in range(many)])
    if sibling is not None:
        other = col.decks.id("B")
        preset(col, other)
        col.db.executemany("insert into cards values (?,?,?,0,1,0,2,2,?,10,2500,5,0,0,0,0,0,'{}')",
                           [(3 * 10 ** 12 + i, 5000 + i, other, col.sched.today + sibling) for i in range(many)])
    col.decks.select(did)
    col.sched.get_queued_cards()  # Anki counts the cards now
    found = Counter()
    for i in range(many):
        found[col._backend.get_scheduling_states(first + i * 13).hard.normal.review.scheduled_days] += 1
    load_seen = balance.for_script(col, col.get_card(first), 0)
    return found, load_seen, many


for case in range(6):
    easy = [[1.0] * 7, [1.0, 0.5, 1.0, 1.0, 0.0, 1.0, 1.0], [0.5] * 7][case % 3]
    load = [0] + [rng.randint(3, 12) for _ in range(95)]
    if case == 5:
        load[44] = 0  # (then nothing else is chosen)
    sibling = 45 if case in (1, 4) else None
    found, seen, many = anki_days(easy, load, sibling is not None, sibling, 30.0)
    lo, hi = min(found), max(found)
    assert seen["counts"][1:96] == load[1:], "counted as many as there are"
    assert seen["siblings"] == ([sibling] if sibling is not None else []), seen["siblings"]
    best = None
    if not load[44]:
        assert found[44] > many * 0.9, 'an empty day'
        assert balance.weights(40, load[40:49], [1] * 9)[4] > 0.9 * sum(balance.weights(40, load[40:49], [1] * 9))
        continue
    # Anki's exact interval isn't told; its range is one of a few around the days it chose
    for first in range(lo - 2, lo + 1):
        for last in range(hi, hi + 3):
            if not 5 <= last - first <= 12:
                continue
            days = range(first, last + 1)
            w = balance.weights(first, [seen["counts"][d] for d in days], [seen["easy"][(seen["weekday"] + d) % 7] for d in days])
            for i, d in enumerate(days):
                if sibling is not None and load[d] and abs(d - sibling) < 5:
                    w[i] *= abs(d - sibling) / 5 or 0.000001
            off = sum(abs(found[d] / many - x / sum(w)) for d, x in zip(days, w)) / 2
            best = min(best or (9, 0, 0), (off, first, last))
    assert best and best[0] < 0.05, f"case {case}: Anki chose {sorted(found.items())}, off by {best}"
print("the same days as Anki's own load balancer OK")

# ------------------------------------------------------------------ the script chooses what Python does
HARNESS = r"""
const fs = require('fs'), [dir, file] = process.argv.slice(2);
const core = fs.readFileSync(dir + '/fsrs7_core.js', 'utf8'), glue = fs.readFileSync(dir + '/fsrs7_glue.js', 'utf8');
const run = new Function('FSRS7_CONFIG', 'states', 'customData', 'ctx', 'window', 'console', core + glue);
const out = JSON.parse(fs.readFileSync(file)).map(c => {
  const rv = d => ({normal: {review: {scheduledDays: d, elapsedDays: 10, easeFactor: 2.5, lapses: 0, leeched: false}}});
  const states = {current: rv(10), again: rv(1), hard: rv(9), good: rv(12), easy: rv(20)};
  const cd = {s7: c.s, f7: c.s, d7: 5, t7: Math.floor(Date.now() / 1000) - 864000};
  const customData = {again: {...cd}, hard: {...cd}, good: {...cd}, easy: {...cd}};
  const exact = {}, F = new Function(core + '; return FSRS7;')();
  ['again', 'hard', 'good', 'easy'].forEach((n, i) => exact[n] = F.interval(c.cfg.params, F.step(c.cfg.params, {s: c.s, f: c.s, d: 5}, 10, i + 1), c.cfg.retention));
  const window = {fsrs7Load: c.load};
  run(c.cfg, states, customData, {deckName: 'A', seed: BigInt(c.seed)}, window, {error() {}});
  if (window.fsrs7SyncError) throw new Error(window.fsrs7SyncError);
  return {exact, got: ['hard', 'good', 'easy'].map(n => states[n].normal.review.scheduledDays), x: (v => v - Math.floor(v))(Math.sin(Number(String(c.seed).slice(-9)) + 1) * 10000)};
});
console.log(JSON.stringify(out));
"""
folder = tempfile.mkdtemp()
open(os.path.join(folder, "h.js"), "w").write(HARNESS)


def scripts_choice(cases):
    path = os.path.join(folder, "cases.json")
    json.dump(cases, open(path, "w"))
    return json.loads(subprocess.run(["node", os.path.join(folder, "h.js"), ADDON, path], capture_output=True, text=True, check=True).stdout)


def python_choice(ivl, least, longest, load, x):
    if int(ivl) > 90 or least > 90:
        return None
    least = min(least, longest)
    lo, hi = (min(max(d, least), longest) for d in ops.fuzz_range(min(max(ivl, least), longest)))
    if lo == hi and 2 < hi < longest:
        hi += 1
    days = range(lo, hi + 1)
    w = balance.weights(lo, [load["counts"][d] for d in days], [load["easy"][(load["weekday"] + d) % 7] for d in days])
    for i, d in enumerate(days):
        for s in load["siblings"]:
            if load["counts"][d] and abs(d - s) < 5:
                w[i] *= abs(d - s) / 5 or 0.000001
    return lo + balance.pick(w, x)


cases = []
for i in range(3000):
    seed = rng.randrange(10 ** 12, 2 * 10 ** 12)
    cases.append({"s": 10 ** rng.uniform(-0.5, 2), "seed": str(seed), "cfg": dict(ops.DEFAULT_CONFIG, enabled=True, maxInterval=rng.choice([36500, 36500, 40, 7])), "load": {
        "seed": str(seed), "counts": [rng.choice([0, rng.randint(1, 30)]) for _ in range(balance.DAYS)], "easy": rng.choices([1, 0.5, balance.MINIMUM], [4, 1, 1], k=7),
        "weekday": rng.randrange(7), "siblings": rng.sample(range(99), rng.choice([0, 1, 3]))}})
balanced = 0
for c, r in zip(cases, scripts_choice(cases)):
    least, longest = 1, c["cfg"]["maxInterval"]
    for name, got in zip(("hard", "good", "easy"), r["got"]):
        want = python_choice(r["exact"][name], least, longest, c["load"], r["x"])
        assert 1 <= got <= longest, got
        if want is not None:
            balanced += 1
            assert got == max(1, want), (name, got, want, r, c)
        assert got >= min(least, longest), "Hard before Good before Easy"
        least = got + 1
assert balanced > 5000
# about another card, nothing at all (a phone), or damaged: as without load balancing
without = [dict(c, load=None) for c in cases[:300]]
plain = [r["got"] for r in scripts_choice(without)]
for change in (lambda c: dict(c["load"], seed="1"), lambda c: dict(c["load"], counts=[])):
    assert [r["got"] for r in scripts_choice([dict(c, load=change(c)) for c in cases[:300]])] == plain
off = [dict(c, cfg=dict(c["cfg"], fuzz=False)) for c in cases[:300]]
assert [r["got"] for r in scripts_choice(off)] == [r["got"] for r in scripts_choice([dict(c, load=None) for c in off])], "switched off"
print("script and Python agree, and nothing changes without the counts OK")

# ------------------------------------------------------------------ what is counted
col = new_col()
dids = [col.decks.id(n) for n in ("A", "A::B", "C")]
one = preset(col, dids[0], bury=True)
deck = col.decks.get(dids[1])
deck["conf"] = one
col.decks.save(deck)
preset(col, dids[2])
fill(col, dids[0], [0, 3, 3, 98, 99, -2])
fill(col, dids[1], [3, 5])
fill(col, dids[2], [3, 7, 7])
col.db.execute("update cards set type = 0, queue = 0 where due = ?", col.sched.today + 5)  # a new card's position
ids = col.db.list("select id from cards order by id")
nid = col.get_card(ids[0]).nid
col.db.execute("update cards set nid = ? where id in (?, ?)", nid, ids[-1], ids[1])
load = balance.for_script(col, col.get_card(ids[0]), 77)
assert (load["counts"][:9], load["counts"][98], sum(load["counts"])) == ([0, 0, 0, 3, 0, 0, 0, 0, 0], 1, 4), load
assert sorted(load["siblings"]) == [3, 7] and load["seed"] == "77"
col.sched.suspend_cards([ids[1]])
col.sched.bury_cards([ids[2]])
assert balance.for_script(col, col.get_card(ids[0]), 0)["counts"][3] == 2, "suspended cards don't come back, buried ones do"
col.sched.unsuspend_cards([ids[1]])
f = col.sched.get_or_create_filtered_deck(0)
f.config.search_terms[0].search = f"cid:{ids[1]}"
col.sched.add_or_update_filtered_deck(f)
assert col.get_card(ids[1]).odid and balance.for_script(col, col.get_card(ids[0]), 0)["counts"][3] == 3, "in a filtered deck"
assert balance.for_script(col, col.get_card(ids[1]), 0)["counts"][3] == 2, "without the card itself"
assert balance.is_on(col, {"fuzz": True}) and not balance.is_on(col, {"fuzz": False})
col.load_balancer_enabled = False
assert not balance.is_on(col, {"fuzz": True}), "Anki's own switch"
print("counting OK")

# ------------------------------------------------------------------ all cards at once
col = new_col()
did = col.decks.id("A")
today_is = balance.weekday(col)
easy = [1.0] * 7
easy[(today_is + 3) % 7] = 0.0
preset(col, did, easy=easy)
fill(col, did, [12] * 300)  # stays: a day that is full already
b = balance.Balancer(col)
cards = [(10 + i, did, *ops.fuzz_range(rng.uniform(8, 28)), rng.randint(0, 6)) for i in range(3000)]
got = b.place(cards)
assert all(lo <= got[cid] <= hi for cid, _, lo, hi, _ in cards), "near FSRS-7's interval"
assert got == b.place(cards[::-1]) and got == balance.Balancer(col).place(cards), "always the same"
random_days = Counter(random.Random(c).randint(lo, hi) - since for c, _, lo, hi, since in cards)
days = Counter(got[c[0]] - c[4] for c in cards)
rough = lambda n: sum((n[d] - n[d + 1]) ** 2 for d in (4, 5, 7, 8, 13, 14, 15, 18, 19, 20))
assert rough(days) < rough(random_days) / 2, (sorted(days.items()), sorted(random_days.items()))
assert days[12] < random_days[12] / 3, "avoids the full day"
assert days[10] + days[17] < 0.1 * (random_days[10] + random_days[17]), "an easy day"
late = b.place([(1, did, 9, 11, 30), (2, did, 9, 11, 10), (3, did, 400, 440, 10)])
assert 9 <= late[1] <= 11 and late[2] in (10, 11) and 400 <= late[3] <= 440, "overdue stays overdue, but no new date is in the past"
started = time.time()
b.place([(10 + i, did, *ops.fuzz_range(rng.uniform(2, 400)), rng.randint(0, 100)) for i in range(20000)])
print(f"all cards at once OK (20,000 cards: {time.time() - started:.1f} s)")
