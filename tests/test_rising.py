"""Desired retention that rises with stability: the script, Python and moved cards against the
formula written out here, and the settings around it. Needs node.

    python tests/test_rising.py ADDON_DIR
"""
import importlib
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import time
import types

ADDON = os.path.abspath(sys.argv[1])
os.environ.pop("ANKI_TEST_MODE", None)
from anki.collection import Collection  # noqa: E402

pkg = types.ModuleType("addon")
pkg.__path__ = [ADDON]
sys.modules["addon"] = pkg
ops, fsrs7, history, training, insights, comparison, record = (importlib.import_module("addon." + m) for m in (
    "collection_ops", "fsrs7", "history", "training", "insights", "comparison", "settings_record"))
rng, W, DAY = random.Random(3), fsrs7.DEFAULT_PARAMETERS, 86400


def check(ok, *what):
    assert ok, what


def wanted(dr, s):
    """Written differently from fsrs7.rising on purpose."""
    x = dr + 3 / 100 * (math.log(max(s, 1 / 100)) - math.log(50)) / math.log(10)
    return sorted((min(dr, 0.6), x, max(dr, 0.97)))[1]


def ON(**more):
    return dict(ops.DEFAULT_CONFIG, **{"risingRetention": True, "fuzz": False, **more})


# ---- the formula
for dr in (0.5, 0.6, 0.7, 0.85, 0.9, 0.97, 0.99):
    all_of_them = [fsrs7.rising(dr, (10 ** (k / 10), 1, 5)) for k in range(-40, 46)]
    check(all_of_them == sorted(all_of_them) and min(all_of_them) >= min(dr, 0.6) and max(all_of_them) <= max(dr, 0.97), dr)
    check(all(abs(fsrs7.rising(dr, (s, 1, 5)) - wanted(dr, s)) < 1e-12 for s in (0.0001, 0.02, 1, 49, 700, 36500)))
check(abs(fsrs7.rising(0.85, (50, 1, 5)) - 0.85) < 1e-12 and abs(fsrs7.rising(0.85, (500, 1, 5)) - 0.88) < 1e-12)

# ---- the script against Python, on review and learning cards
cases = []
for _ in range(300):
    s = 10 ** rng.uniform(-2, 3)
    cases.append(dict(dr=round(rng.uniform(0.7, 0.96), 2), on=rng.random() < 0.8, learning=rng.random() < 0.3,
                      s=s, f=s * 10 ** rng.uniform(-1, 1), d=rng.uniform(1, 10), t=round(max(s * rng.uniform(0.3, 2), 0.001) * DAY)))
js = """
const fs = require('fs'), [dir, file] = process.argv.slice(2);
const code = fs.readFileSync(dir + '/fsrs7_core.js', 'utf8') + fs.readFileSync(dir + '/fsrs7_glue.js', 'utf8');
const {params, cases} = JSON.parse(fs.readFileSync(file)), now = 1800000000; Date.now = () => now * 1000;
console.log(JSON.stringify(cases.map(c => {
  const cfg = {enabled: true, params, retention: c.dr, maxInterval: 36500, fuzz: false, minLearningSecs: 1, decks: []};
  if (c.on) cfg.risingRetention = true;
  const rv = () => ({review: {scheduledDays: 5, elapsedDays: Math.round(c.t / 86400), easeFactor: 2.5, lapses: 0, leeched: false}});
  const ln = () => ({learning: {remainingSteps: 1, scheduledSecs: 60, elapsedSecs: c.t}});
  const st = c.learning ? ln : rv, names = ['again', 'hard', 'good', 'easy'], states = {current: {normal: st()}}, customData = {};
  for (const n of names) { states[n] = {normal: st()}; customData[n] = {s7: c.s, f7: c.f, d7: c.d, t7: now - c.t}; }
  const ctx = {deckName: 'Default', seed: 1}, console = {error(...a) { throw new Error(a.join(' ')); }};
  new Function('FSRS7_CONFIG', 'states', 'customData', 'ctx', 'console', code)(cfg, states, customData, ctx, console);
  return names.map(n => { const x = states[n].normal; return x.review ? x.review.scheduledDays : (x.learning || x.relearning.learning).scheduledSecs / 86400; });
})));
"""
folder = tempfile.mkdtemp()
with open(os.path.join(folder, "run.js"), "w") as f:
    f.write(js)
with open(os.path.join(folder, "cases.json"), "w") as f:
    json.dump(dict(params=W, cases=cases), f)
got = json.loads(subprocess.run(["node", os.path.join(folder, "run.js"), ADDON, os.path.join(folder, "cases.json")],
                                capture_output=True, text=True, check=True).stdout)
differ = 0
for c, days in zip(cases, got):
    exact = []
    for rating in (1, 2, 3, 4):
        st = fsrs7.step(W, (c["s"], c["f"], c["d"]), c["t"] / DAY, rating)
        exact.append(fsrs7.interval(W, st, wanted(c["dr"], st[0]) if c["on"] else c["dr"]))
        differ += c["on"] and abs(exact[-1] / fsrs7.interval(W, st, c["dr"]) - 1) > 0.05
    # never sooner than after a worse answer, as in the script
    want = [max(exact[:i + 1]) for i in range(4)] if c["learning"] else list(exact)
    want = [max(1, math.floor(x + 0.5)) if x >= 1 or (i and not c["learning"]) else max(1, round(x * DAY)) / DAY for i, x in enumerate(want)]
    for i in (2, 3):  # whole days: hard < good < easy
        if want[i] >= 1 and want[i - 1] >= 1 and want[i] <= want[i - 1]:
            want[i] = min(want[i - 1] + 1, 36500)
    check(all(abs(a - b) <= (1.01 / DAY if b < 1 else 0) for a, b in zip(days, want)), c, days, want)
check(differ > 300, "the option matters", differ)
print("the script gives the intervals of the formula: OK")

# ---- a collection
col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
col.set_config("fsrs", True)
other, now = col.decks.id("Other"), int(time.time())
for i in range(150):
    note = col.new_note(col.models.by_name("Basic"))
    note["Front"] = str(i)
    col.add_note(note, other if i % 3 == 0 else 1)
    cid, days = note.cards()[0].id, sorted((rng.uniform(0.2, 200) for _ in range(rng.randint(2, 7))), reverse=True)
    for k, ago in enumerate(days):
        col.db.execute("insert into revlog values (?,?,-1,?,1,1,2500,4000,?)", int((now - ago * DAY) * 1000) + i, cid, rng.choice([1, 2, 3, 3, 3, 4]), 1 if k else 0)
    col.db.execute("update cards set type=2, queue=2, ivl=5, reps=3, factor=2500, due=? where id=?", col.sched.today, cid)
own = [{"deck": "Other", "retention": 0.8, "maxInterval": 60}]
off = ON(risingRetention=False, retention=0.88, decks=own)
ops.save_settings(col, off)
ops.rebuild_states(col, off, True)
plain, states = dict(col.db.all("select id, ivl from cards")), dict(col.db.all("select id, data from cards"))
on = ON(retention=0.88, decks=own)
ops.save_settings(col, on)
check('"risingRetention": true' in col.get_config(ops.SCRIPT_KEY), "the script knows")
check(dict(col.db.all("select id, ivl from cards")) == plain, "cards keep their dates until they are moved")
told = ops.effect_of_moves(ops.planned_moves(col, on))
out = ops.rebuild_states(col, on, True)
check(told.earlier + told.later == out.moved > 50, "the move window tells what happens", told, out)
moved = dict(col.db.all("select id, ivl from cards"))

def without_mark(rows):
    """i7 is the interval, which does change."""
    out = {cid: json.loads(json.loads(data).get("cd") or "{}") for cid, data in rows.items() if data}
    return {cid: {k: v for k, v in cd.items() if k != "i7"} for cid, cd in out.items()}


check(without_mark(dict(col.db.all("select id, data from cards"))) == without_mark(states), "states don't depend on it")
hists, shorter, longer = ops.read_histories(col), 0, 0
for cid, h in hists.items():
    dr, most = (0.8, 60) if col.get_card(cid).did == other else (0.88, 36500)
    st = history.replay(fsrs7, W, h)
    ivl = fsrs7.interval(W, st, wanted(dr, st[0]))
    check(moved[cid] == min(max(1, round(ivl)), most), cid, moved[cid], ivl)
    shorter, longer = shorter + (moved[cid] < plain[cid]), longer + (moved[cid] > plain[cid])
    check(not (st[0] < 50 and moved[cid] < plain[cid]) and not (st[0] > 50 and moved[cid] > plain[cid]), "young cards wait longer, mature ones less")
    info = ops.card_fsrs7_info(col, col.get_card(cid), on)
    check(abs(info["retention"] - wanted(dr, st[0])) < 1e-4 and abs(ops.card_fsrs7_interval(col, col.get_card(cid)) - min(ivl, most)) < 0.01 * ivl + 1e-6)
    m = insights.memory(col, cid, on)
    check(len(m.wanted) == len(m.x) and abs(m.wanted[-1] - wanted(dr, st[0])) < 1e-9, "the line in the graph")
check(longer > 20 and shorter > 0, longer, shorter)
check(ops.rebuild_states(col, on, True).moved == 0, "moving twice changes nothing")
found = ops.check_collection(col)
check(not (found.problems or found.wrong or found.missing), found)
for name, d in found.decks.items():
    check(abs(d.wanted / (d.reviews + d.learning) - d.retention) < 0.15 and d.wanted != d.retention * d.reviews, name, d)
average = sum(wanted(0.8 if col.get_card(c).did == other else 0.88, history.replay(fsrs7, W, h)[0]) for c, h in hists.items()) / len(hists)
check(abs(comparison.on_reviews(col, on).retention_7 - average) < 1e-9, "the average in the comparison")
s = ops.settings_for(on, "")
check(abs(training.first_good(W, s) - max(fsrs7.interval(W, fsrs7.init_state(W, r), wanted(0.88, fsrs7.init_state(W, r)[0])) for r in (1, 2, 3))) < 1e-9)
ops.rebuild_states(col, off, True)
check(dict(col.db.all("select id, ivl from cards")) == plain, "and back")
print("cards, windows and checks use it: OK")

# ---- settings
check(ops.validate(on) is None and "risingRetention" in ops.validate(ON(risingRetention=1)))
old = {k: v for k, v in off.items() if k != "risingRetention"}
col.set_config(ops.CONFIG_KEY, dict(old, schemaVersion=8))
check(ops.get_config(col)["risingRetention"] is False)
ops.migrate(col)
check(col.get_config(ops.CONFIG_KEY)["risingRetention"] is False and col.get_config(ops.CONFIG_KEY)["schemaVersion"] == ops.SCHEMA_VERSION)
check("rises with stability on" in record.differences(on, old) and record.differences(off, old) == "other settings", record.differences(on, old))
print("settings from before stay as they were: OK")
