"""FSRS-7 Sync next to FSRS Helper, using FSRS Helper's own code.

    QT_QPA_PLATFORM=offscreen python tests/test_helper_compat.py ADDON_DIR HELPER_DIR

HELPER_DIR: a checkout of open-spaced-repetition/fsrs4anki-helper.
Needs: pip install anki aqt pyqt6 pyqt6-webengine

The collection holds cards with months of review history (written straight
into the review log). Helper's Reschedule, its auto reschedule after sync,
Disperse siblings and Clear custom data run unmodified; Remedy Hard misuse is
reproduced with Helper's own SQL. Checked:
- without the compatibility patch, Helper's Reschedule replaces FSRS-7
  intervals (the conflict);
- with it, every interval Helper sets is FSRS-7's (within Helper's fuzz);
  Helper's own data ("v" in customData, Anki's memory state) is as usual;
- with FSRS-7 paused or never switched on, Helper behaves exactly as without
  FSRS-7 Sync;
- states wiped by Clear custom data come back identical;
- after Remedy edits ratings, the edit is detected and states follow the new
  history; ordinary new reviews are not mistaken for edits;
- Helper's customData writes stay under Anki's 100-byte limit;
- an answer the scheduling script didn't see makes the stored state stale:
  detected, not used for Helper's intervals, repaired from the review log.
"""
import concurrent.futures
import importlib
import json
import math
import os
import random
import sys
import tempfile
import time
import types

ADDON = os.path.abspath(sys.argv[1])
HELPER = os.path.abspath(sys.argv[2])
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from anki.collection import Collection  # noqa: E402
import anki.lang  # noqa: E402
from anki.cards import FSRSMemoryState  # noqa: E402
import aqt  # noqa: E402
from aqt.qt import QApplication, QMainWindow  # noqa: E402

app = QApplication([])
anki.lang.set_lang("en_US")  # Helper's i18n reads Anki's translations at import
col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
col.set_config("fsrs", True)

HELPER_PKG = "fsrs_helper_under_test"
with open(os.path.join(HELPER, "config.json")) as f:
    helper_config = json.load(f)


class AddonManager:
    def addonFromModule(self, module):
        return module.split(".")[0]

    def getConfig(self, module):
        return dict(helper_config) if module == HELPER_PKG else {}

    def writeConfig(self, module, conf):
        pass

    def setConfigUpdatedAction(self, *a):
        pass

    def addonsFolder(self, module=None):
        return tempfile.gettempdir()


class Taskman:
    def run_on_main(self, fn):
        fn()

    def run_in_background(self, task, on_done=None, **kw):
        fut = concurrent.futures.Future()
        try:
            fut.set_result(task())
        except Exception as e:  # noqa: BLE001
            fut.set_exception(e)
        if on_done:
            on_done(fut)
        return fut


class Progress:
    def start(self, *a, **k): pass
    def update(self, *a, **k): pass
    def finish(self, *a, **k): pass
    def want_cancel(self): return False


mw = QMainWindow()
mw.state = "deckBrowser"
mw.col = col
mw.addonManager = AddonManager()
mw.taskman = Taskman()
mw.progress = Progress()
mw.pm = types.SimpleNamespace(meta={"defaultLang": "en"}, name="test", profile={})
mw.reset = lambda *a, **k: None
aqt.mw = mw

# FSRS-7 Sync's collection code and Helper's scheduling modules (without its GUI __init__)
for name, path in (("fsrs7_sync", ADDON), (HELPER_PKG, HELPER)):
    pkg = types.ModuleType(name)
    pkg.__path__ = [path]
    sys.modules[name] = pkg
from fsrs7_sync import collection_ops as ops  # noqa: E402
from fsrs7_sync import fsrs7, helper_compat, history  # noqa: E402

resched = importlib.import_module(f"{HELPER_PKG}.schedule.reschedule")
disperse_mod = importlib.import_module(f"{HELPER_PKG}.schedule.disperse_siblings")
reset_mod = importlib.import_module(f"{HELPER_PKG}.schedule.reset")
hutils = importlib.import_module(f"{HELPER_PKG}.utils")
reset_mod.askUser = lambda *a, **k: True
tooltips = []
for m in (resched, disperse_mod, reset_mod):
    m.tooltip = lambda *a, **k: tooltips.append(a)

checks = 0


def check(cond, msg):
    global checks
    if not cond:
        raise AssertionError(msg)
    checks += 1


# ------------------------------------------------------------------ fixture: months of history
rng = random.Random(7)
W = fsrs7.DEFAULT_PARAMETERS
today, cutoff = col.sched.today, col.sched.day_cutoff
model = col.models.by_name("Basic (and reversed card)")
now = time.time()
cids = []
for i in range(40):
    note = col.new_note(model)
    note["Front"], note["Back"] = f"q{i}", f"a{i}"
    col.add_note(note, 1)
    for card in note.cards():
        t = now - rng.uniform(80, 300) * 86400
        st, rows, lapses, ivl = None, [], 0, 0
        while True:
            r = rng.choice([3, 3, 3, 4]) if st is None else (
                1 if rng.random() > fsrs7.retrievability(W, (t - rows[-1][0]) / 86400, st)
                else rng.choice([2, 3, 3, 3, 4]))
            st = fsrs7.init_state(W, r) if st is None else fsrs7.step(W, st, (t - rows[-1][0]) / 86400, r)
            last_ivl = ivl
            ivl = max(1, round(fsrs7.interval(W, st, 0.9) * rng.uniform(0.7, 1.4)))
            rtype = 0 if not rows else (2 if r == 1 else 1)
            lapses += r == 1 and len(rows) > 0
            rows.append((t, r, ivl, last_ivl, rtype))
            nxt = t + ivl * 86400
            if nxt > now - 86400:
                break
            t = nxt
        for k, (ts, r, iv, liv, rtype) in enumerate(rows):
            col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",
                           int(ts * 1000) + k, card.id, -1, r, iv, liv, 2500, 6000, rtype)
        last_ts = rows[-1][0]
        card.type, card.queue, card.ivl = 2, 2, rows[-1][2]
        card.due = today - int((cutoff - last_ts) // 86400) + rows[-1][2]
        card.factor, card.reps, card.lapses = 2500, len(rows), lapses
        card.last_review_time = int(last_ts)
        col.update_card(card)
        cids.append(card.id)
for cid in cids:  # Anki's own FSRS-6 memory state, as Anki computes it
    card = col.get_card(cid)
    cms = col.compute_memory_state(cid)
    card.memory_state = FSRSMemoryState(stability=cms.stability, difficulty=cms.difficulty)
    col.update_card(card)

cfg = dict(ops.DEFAULT_CONFIG, retention=0.85)
ops.save_settings(col, cfg)
ops.rebuild_states(col, cfg, reschedule=False)
states_before = {cid: ops.card_state(col.get_card(cid)) for cid in cids}
check(all(states_before.values()), "fixture: every card has an FSRS-7 state")
print(f"fixture: {len(cids)} cards ({len(cids) // 2} notes x 2 siblings), "
      f"{col.db.scalar('select count() from revlog')} reviews")


def fuzz_bounds(ivl):
    """Anki's fuzz range around a rounded interval (what Helper applies)."""
    ivl = max(1, round(ivl))
    if ivl < 2.5:
        return ivl, ivl
    delta = 1.0
    for lo, hi, f in ((2.5, 7, 0.15), (7, 20, 0.1), (20, math.inf, 0.05)):
        delta += f * max(min(ivl, hi) - lo, 0)
    return max(2, round(ivl - delta)) - 1, round(ivl + delta) + 1


def fsrs7_mismatches():
    bad = []
    for cid in cids:
        card = col.get_card(cid)
        lo, hi = fuzz_bounds(ops.card_fsrs7_interval(col, card, cfg))
        if not lo <= card.ivl <= hi:
            bad.append((cid, card.ivl, lo, hi))
    return bad


def run_reschedule(**kw):
    args = dict(did=None, recent=False, filter_flag=False, filtered_cids={},
                easy_specific_due_dates=[], apply_easy_days=False, auto_reschedule=False)
    args.update(kw)
    resched.reschedule_background(**args)


# ------------------------------------------------------------------ 1. the conflict, unpatched
snapshot = {cid: col.db.first("select * from cards where id = ?", cid) for cid in cids}
run_reschedule()
unpatched_ivls = {cid: col.get_card(cid).ivl for cid in cids}
conflicts = fsrs7_mismatches()
check(len(conflicts) > len(cids) // 2,
      f"without the patch Helper sets FSRS-6 intervals ({len(conflicts)} of {len(cids)} outside FSRS-7)")
print(f"1. unpatched Helper Reschedule: {len(conflicts)}/{len(cids)} cards moved off FSRS-7 intervals (the conflict)")
col.undo()
check({cid: col.db.first("select * from cards where id = ?", cid) for cid in cids} == snapshot,
      "Helper's reschedule undone")

# ------------------------------------------------------------------ 2. patched Reschedule
patched = helper_compat.patch(lambda: mw.col, [HELPER_PKG, "fsrs7_sync"])
check(patched == [HELPER_PKG], f"Helper found and patched: {patched}")
helper_compat.patch(lambda: mw.col, [HELPER_PKG])  # patching twice is harmless
run_reschedule()
bad = fsrs7_mismatches()
check(not bad, f"patched Reschedule keeps FSRS-7 intervals; off: {bad[:5]}")
for cid in cids:
    card = col.get_card(cid)
    cd = json.loads(card.custom_data)
    check(cd.get("v") == "reschedule" and ops.card_state(card) == states_before[cid],
          "Helper's 'v' written, FSRS-7 state kept")
    check(len(card.custom_data.encode()) <= 100, "customData within Anki's limit after Helper")
print(f"2. patched Helper Reschedule: all {len(cids)} intervals are FSRS-7's (Helper's fuzz/load balancing on top)")
col.undo()

# ------------------------------------------------------------------ 3. auto reschedule after sync
run_reschedule(filter_flag=True, filtered_cids=set(cids), auto_reschedule=True)
check(not fsrs7_mismatches(), "auto reschedule after sync keeps FSRS-7 intervals")
for cid in cids:
    card = col.get_card(cid)
    cms = col.compute_memory_state(cid)
    check(abs(card.memory_state.stability - cms.stability) < 1e-3,
          "Helper's recomputed memory state is Anki's own")
print("3. Helper auto reschedule after sync: FSRS-7 intervals kept, Anki's memory state as Anki computes it")

# ------------------------------------------------------------------ 4. disperse siblings
original_range = disperse_mod.get_due_range._fsrs7_sync_original
differs = 0
for cid in cids:
    card = col.get_card(cid)
    args = (cid, card.memory_state.stability, card.due, 0.9, 36500)
    (lo_due, hi_due), last_review = disperse_mod.get_due_range(*args)
    differs += original_range(*args)[0] != (lo_due, hi_due)
    lo, hi = fuzz_bounds(ops.card_fsrs7_interval(col, card, cfg))
    check(lo_due == hi_due or (lo - 1 <= lo_due - last_review and hi_due - last_review <= hi + 1),
          f"disperse window around FSRS-7's interval: {lo_due - last_review}..{hi_due - last_review} vs {lo}..{hi}")
check(differs > len(cids) // 2, f"Helper's own windows would differ ({differs})")
dues_before = {cid: col.get_card(cid).due for cid in cids}
moved_cards, _ = disperse_mod.disperse_siblings_background(None)
moved = sum(col.get_card(cid).due != dues_before[cid] for cid in cids)
check(moved_cards > 0 and moved > 0, f"Disperse siblings did something ({moved_cards}, {moved})")
bad = fsrs7_mismatches()
check(not bad, f"siblings dispersed within FSRS-7's fuzz range; off: {bad[:5]}")
print(f"4. Helper Disperse siblings: {moved} due dates moved, windows ({differs} differ from Helper's own) "
      "and results within FSRS-7's fuzz range")

# ------------------------------------------------------------------ 5. FSRS-7 paused: Helper unchanged
col.undo()
col.undo()
ops.pause(col)
run_reschedule()
check({cid: col.get_card(cid).ivl for cid in cids} == unpatched_ivls,
      "paused: Helper gives exactly its own FSRS-6 intervals")
col.undo()
saved = col.get_config(ops.CONFIG_KEY)
col.remove_config(ops.CONFIG_KEY)
run_reschedule()
check({cid: col.get_card(cid).ivl for cid in cids} == unpatched_ivls,
      "installed but never switched on, so there are no settings: the same")
col.undo()
col.set_config(ops.CONFIG_KEY, dict(saved, enabled=True))
run_reschedule()
check({cid: col.get_card(cid).ivl for cid in cids} == unpatched_ivls,
      "settings that say on, but the script is gone: FSRS-7 doesn't schedule, so the same")
col.undo()
ops.save_settings(col, dict(cfg, enabled=True))
run_reschedule()
check(not fsrs7_mismatches(), "switched on again: FSRS-7's at once")
col.undo()
print("5. FSRS-7 paused or never switched on: Helper's results identical to running without FSRS-7 Sync")

# ------------------------------------------------------------------ 6. Clear custom data
reset_mod.clear_custom_data(None)
check(all(col.get_card(c).custom_data == "" for c in cids), "Helper cleared all customData")
missing = ops.missing_state_cids(col)
check(set(cids) <= set(missing), "wiped states detected")
ops.restore_states(col, cfg, missing)
check({cid: ops.card_state(col.get_card(cid)) for cid in cids} == states_before,
      "restored states identical to before")
print("6. Helper Clear custom data: FSRS-7 states restored identically from the review history")

# ------------------------------------------------------------------ 7. Remedy Hard misuse
_, _, snapshot = ops.cards_to_repair(col, ops.get_config(col), None)
snapshot.params = {**snapshot.params}
# an ordinary new review, and synced reviews with older ids, are not edits
col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",
               int(time.time() * 1000), cids[0], -1, 3, 10, 5, 2500, 5000, 1)
card = col.get_card(cids[0])
card.custom_data = json.dumps(dict(json.loads(card.custom_data), t7=int(time.time()) - 5), separators=(",", ":"))  # as the script does
col.update_card(card)
looked_at, _, snapshot = ops.cards_to_repair(col, ops.get_config(col), snapshot)
check(not looked_at and snapshot.answered == {cids[0]}, "a new review isn't an edit")
hard = col.db.list("select id from revlog where ease = 2")
check(len(hard) > 0, "fixture has Hard reviews")
col.db.execute(f"UPDATE revlog SET ease = 1, usn = -1 WHERE id IN ({','.join(map(str, hard))})")  # Helper's SQL
with_hard = set(col.db.list(f"select distinct cid from revlog where id in ({','.join(map(str, hard))})"))
edited, _, _ = ops.cards_to_repair(col, ops.get_config(col), snapshot)
edited = set(edited)
check(edited == with_hard and len(edited) < len(cids), f"exactly the remedied cards are recomputed: {len(edited)} of {len(cids)}")
ops.restore_states(col, cfg, edited | {cids[0]})  # cids[0]: the answer added above
for cid in cids:
    rows = col.db.all("select cid, id, ease, type, ivl, lastIvl, factor from revlog where cid = ? order by id", cid)
    expected = history.replay(fsrs7, cfg["params"], history.card_histories(rows)[cid])
    got = ops.card_state(col.get_card(cid))[0]
    check(all(abs(a - b) <= 0.03 * max(1, abs(b)) for a, b in zip(got, expected)),
          "state follows the remedied history")
print("7. Helper Remedy Hard misuse: edit detected, states recomputed from the new ratings")

# ------------------------------------------------------------------ 8. Helper's own customData writer
card = col.get_card(cids[0])
card.custom_data = json.dumps({"s7": 0.00012346, "f7": 0.00012346, "d7": 1.2346, "t7": int(time.time())},
                              separators=(",", ":"))
for v in ("reschedule", "postpone", "disperse", "flatten", "advance"):
    hutils.write_custom_data(card, "v", v)
    col.update_card(card)  # Anki would refuse over 100 bytes
check(len(col.get_card(cids[0]).custom_data.encode()) <= 100, "Helper's writes fit next to ours")
print("8. Helper's customData writes (spaced JSON + 'v') fit next to the largest FSRS-7 state")
state = {"s7": 37.257, "f7": 393.52, "d7": 1.0, "t7": int(time.time())}
for other, left in (({"s": 12.3, "d": 5.12, "seed": 4321}, True), ({"s": 12.3, "d": 5.12, "seed": 4321, "m": 1}, True), ({"note": "x" * 55}, False)):
    for write in {resched.write_custom_data, disperse_mod.write_custom_data, hutils.write_custom_data}:
        card.custom_data = json.dumps(dict(other, **state), separators=(",", ":"))
        write(card, "v", "reschedule")
        col.update_card(card)  # one card Anki refuses stops all of Helper's Reschedule
        saved = json.loads(col.get_card(cids[0]).custom_data)
        check(saved["v"] == "reschedule" and all(saved[k] == v for k, v in other.items()), f"Helper's and other tools' entries stay: {saved}")
        check(("s7" in saved) == left and (not left or abs(saved["s7"] / 37.257 - 1) < 0.01 and saved["t7"] == state["t7"]), f"FSRS-7 gives way: {saved}")
card.custom_data = '{"note":"' + "x" * 80 + '"}'
hutils.write_custom_data(card, "v", "reschedule")
check(len(card.custom_data) > 100, "without FSRS-7's data it's left to Helper")
print("   also next to data of other tools: FSRS-7's state gets shorter or makes room")

# ------------------------------------------------------------------ 9. an answer the script didn't see
# (a client without custom scheduling, or FSRS-7 paused): the stored state is stale
check(not ops.stale_state_cids(col), "no stale states yet")
cid = cids[3]
card = col.get_card(cid)
stored = ops.card_state(card)
col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",
               int(time.time() * 1000), cid, -1, 3, 30, card.ivl, 2500, 5000, 1)
# a Manual entry (Set due date) or cramming isn't an answer
col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",
               int(time.time() * 1000) + 5, cids[4], -1, 0, 10, 5, 2500, 0, 4)
col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",
               int(time.time() * 1000) + 6, cids[5], -1, 3, 0, 0, 0, 0, 3)
check(ops.stale_state_cids(col) == [cid], f"stale state found: {ops.stale_state_cids(col)}")
rows = col.db.all("select cid, id, ease, type, ivl, lastIvl, factor from revlog where cid = ? order by id", cid)
replayed = history.replay(fsrs7, cfg["params"], history.card_histories(rows)[cid])
check(abs(ops.card_fsrs7_interval(col, card, cfg) - fsrs7.interval(cfg["params"], replayed, 0.85)) < 1e-6
      and abs(ops.card_fsrs7_interval(col, card, cfg) - fsrs7.interval(cfg["params"], stored[0], 0.85)) > 0.5,
      "Helper's interval comes from the full history, not the stale state")
ops.restore_states(col, cfg, ops.stale_state_cids(col))
check(not ops.stale_state_cids(col), "stale state repaired")
got = ops.card_state(col.get_card(cid))[0]
check(all(abs(a - b) <= 1e-4 * max(1, abs(b)) for a, b in zip(got, replayed)), "repaired state = replay")
print("9. answer made without the script: stale state detected, Helper uses the full history, upkeep repairs it")

# Helper's option to leave cards alone whose interval nearly fits: it compares with Anki's own FSRS
helper_config["reschedule_threshold"] = 0
helper_compat.unpatch([HELPER_PKG])
run_reschedule()  # on Anki's dates
helper_compat.patch(lambda: col, [HELPER_PKG])
anki_dates = len(fsrs7_mismatches())
helper_config["reschedule_threshold"] = 0.2
run_reschedule()
left = [m for m in fsrs7_mismatches() if m[0] != cids[4]]  # (its date was set by hand: Helper keeps that)
check(anki_dates > 5 and not left, f"all on FSRS-7's intervals: {anki_dates} -> {left[:3]}")
helper_config["reschedule_threshold"] = 0
print("   Helper's option “reschedule_threshold” doesn't keep cards on Anki's dates")

helper_compat.unpatch([HELPER_PKG])
check(not hasattr(resched.FSRS.fuzzed_next_interval, helper_compat.PATCHED), "unpatched")
check(not hasattr(resched.reschedule_card, helper_compat.PATCHED), "unpatched")
check(not hasattr(resched.write_custom_data, helper_compat.PATCHED), "unpatched")

# a Helper update that changes what we hook into is left alone, not half-patched
real = resched.FSRS.fuzzed_next_interval
resched.FSRS.fuzzed_next_interval = lambda self, stability, decay, card=None: real(self, stability, decay)
changed = resched.FSRS.fuzzed_next_interval
logged = []
check(helper_compat.patch(lambda: mw.col, [HELPER_PKG], log=logged.append) == [], "changed Helper not patched")
check(resched.FSRS.fuzzed_next_interval is changed and
      not hasattr(disperse_mod.get_due_range, helper_compat.PATCHED) and logged, "left exactly as it was")
resched.FSRS.fuzzed_next_interval = real
print("10. a Helper version with changed internals is left untouched (and the add-on warns)")
print(f"HELPER COMPAT OK ({checks} checks)")
