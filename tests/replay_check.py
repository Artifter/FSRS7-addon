"""Replay real review histories through real Anki + the add-on's scheduling script
and check every decision against an independent Python FSRS-7.

    python tests/replay_check.py ADDON_DIR DATA... [--cards N] [--seed S]

DATA: user files of open-spaced-repetition/anki-revlogs-10k (parquet with
card_id, rating, elapsed_seconds, ...) or CSV files with the same columns.
Needs: pip install anki pyarrow; node.

For each sampled card the reviews are answered in order with the dataset's
ratings, through Anki's own scheduling states and answer path. Before each
answer the card's whole timeline (due date, last review time, review log, FSRS-7
state) is moved into the past by the dataset's real gap, so Anki and the script
both see that much time pass. Each answer runs
in several setups (FSRS on/off, Anki's default steps / no steps, FSRS-7 steps
on/off, a filtered deck, cards started before the add-on). Checked every time:
  - the script runs, its output is accepted by Anki, Anki's memory state is untouched;
  - stored FSRS-7 state == Python FSRS-7 replay of the same history;
  - the chosen kind and delay follow the documented rules (FSRS-7 decides
    learning/relearning below one day, review at one day or more, fuzz range,
    max interval, hard <= good < easy);
  - customData stays within Anki's 100-byte limit;
  - the card Anki stores matches the state the script chose.
"""
import argparse
import collections
import csv
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import time
import types

ap = argparse.ArgumentParser()
ap.add_argument("addon")
ap.add_argument("data", nargs="+")
ap.add_argument("--cards", type=int, default=300)
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--max-reviews", type=int, default=40, help="per card")
args = ap.parse_args()

ADDON = os.path.abspath(args.addon)
HERE = os.path.dirname(os.path.abspath(__file__))
pkg = types.ModuleType("fsrs7_sync")
pkg.__path__ = [ADDON]
sys.modules["fsrs7_sync"] = pkg

from anki.collection import Collection  # noqa: E402
from anki.scheduler_pb2 import CardAnswer, SchedulingStates  # noqa: E402
from google.protobuf.json_format import MessageToDict, ParseDict  # noqa: E402

from fsrs7_sync import collection_ops as ops  # noqa: E402
from fsrs7_sync import fsrs7  # noqa: E402

RATINGS = ("again", "hard", "good", "easy")
ANKI_RATING = {1: CardAnswer.AGAIN, 2: CardAnswer.HARD, 3: CardAnswer.GOOD, 4: CardAnswer.EASY}


# ------------------------------------------------------------------ data
def load(paths):
    rows = []
    for path in paths:
        if path.endswith(".parquet"):
            import pyarrow.parquet as pq

            t = pq.read_table(path)
            rows += [(path, r) for r in t.to_pylist()]
        else:
            with open(path, newline="") as f:
                rows += [(path, r) for r in csv.DictReader(f)]
    cards = collections.OrderedDict()
    for path, r in rows:
        rating = int(r["rating"])
        if not 1 <= rating <= 4:
            continue
        es = r.get("elapsed_seconds")
        gap = int(es) if es not in (None, "") else int(r["elapsed_days"]) * 86400
        cards.setdefault((path, int(r["card_id"])), []).append((gap, rating))
    return [revs for revs in cards.values()]


# ------------------------------------------------------------------ script runner
class Runner:
    def __init__(self):
        self.p = subprocess.Popen(["node", os.path.join(HERE, "runjs_server.js")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def run(self, payload):
        self.p.stdin.write(json.dumps(payload) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())


runner = Runner()


# ------------------------------------------------------------------ helpers
def normal_of(s):
    if s.HasField("normal"):
        return s.normal
    if s.HasField("filtered") and s.filtered.HasField("rescheduling"):
        return s.filtered.rescheduling.original_state
    return None


def normal_json(sj):
    if "normal" in sj:
        return sj["normal"]
    f = sj.get("filtered", {})
    if "rescheduling" in f:
        return f["rescheduling"]["originalState"]
    return None


def kind_of(nj):
    for k in ("review", "relearning", "learning", "new"):
        if nj is not None and k in nj:
            return k
    return None


def mem_of(n):
    if n is None:
        return None
    kind = n.WhichOneof("kind")
    parts = {"review": [n.review], "learning": [n.learning],
             "relearning": [n.relearning.review, n.relearning.learning]}.get(kind, [])
    for p in parts:
        if p.HasField("memory_state"):
            return (round(p.memory_state.stability, 4), round(p.memory_state.difficulty, 4))
    return None


def fuzz_range(ivl, fuzz_on):
    if not fuzz_on or ivl < 2.5:
        r = round(ivl)
        return r, r
    delta = 1.0
    for lo, hi, f in ((2.5, 7, 0.15), (7, 20, 0.1), (20, math.inf, 0.05)):
        delta += f * max(min(ivl, hi) - lo, 0)
    return max(2, round(ivl - delta)), round(ivl + delta)


def rel_close(a, b, tol=2e-3):
    return abs(a - b) <= tol * max(1.0, abs(b))


class Failures:
    def __init__(self):
        self.by_kind = collections.defaultdict(list)

    def add(self, kind, detail):
        self.by_kind[kind].append(detail)


fails = Failures()
stats = collections.Counter()


# ------------------------------------------------------------------ setups
def make_setup(name, fsrs_on, fsrs_steps, deck_steps, filtered=False, late_start=False, fuzz=True):
    col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
    col.set_config("fsrs", fsrs_on)
    did = 1
    if not deck_steps:
        did = col.decks.id("NoSteps")
        conf = col.decks.add_config_returning_id("no steps")
        c = col.decks.get_config(conf)
        c["new"]["delays"] = []
        c["lapse"]["delays"] = []
        col.decks.update_config(c)
        d = col.decks.get(did)
        d["conf"] = conf
        col.decks.save(d)
    cfg = dict(ops.DEFAULT_CONFIG, fsrsLearningSteps=fsrs_steps, fuzz=fuzz)
    ops.save_settings(col, cfg)
    return types.SimpleNamespace(name=name, col=col, did=did, cfg=cfg, filtered=filtered,
                                 late_start=late_start, script=col.get_config("cardStateCustomizer"))


SETUPS = [
    dict(name="fsrs-on/anki-default-steps/fsrs7-steps", fsrs_on=True, fsrs_steps=True, deck_steps=True),
    dict(name="fsrs-off/no-deck-steps/fsrs7-steps", fsrs_on=False, fsrs_steps=True, deck_steps=False),
    dict(name="fsrs-on/anki-default-steps/anki-steps", fsrs_on=True, fsrs_steps=False, deck_steps=True),
    dict(name="fsrs-off/no-deck-steps/anki-steps/no-fuzz", fsrs_on=False, fsrs_steps=False,
         deck_steps=False, fuzz=False),
    dict(name="fsrs-on/filtered-deck/fsrs7-steps", fsrs_on=True, fsrs_steps=True, deck_steps=True, filtered=True),
    dict(name="fsrs-on/started-before-addon", fsrs_on=True, fsrs_steps=True, deck_steps=True, late_start=True),
]


def age(col, cid, gap):
    """Move the card's whole timeline `gap` seconds into the past."""
    if gap <= 0:
        return
    c = col.get_card(cid)
    last = c.last_review_time or (col.db.scalar("select max(id) from revlog where cid = ?", cid) or 0) // 1000
    start = col.sched.day_cutoff - 86400

    def day(x):
        return col.sched.today + math.floor((x - start) / 86400)

    days = day(last) - day(last - gap)
    if c.queue in (1, 4):  # intraday (re)learning, preview: due is a timestamp
        c.due -= gap
        if c.odid and c.odue:
            c.odue -= gap
    elif c.queue in (2, 3) or c.type in (2, 3):
        if c.odid:
            if c.due == c.odue:
                c.due -= days
            c.odue -= days
        else:
            c.due -= days
    if c.last_review_time:
        c.last_review_time -= gap
    cd = json.loads(c.custom_data or "{}")
    if "t7" in cd:
        cd["t7"] -= gap
        c.custom_data = json.dumps(cd, separators=(",", ":"), ensure_ascii=False)
    col.update_card(c)
    for (rid,) in col.db.all("select id from revlog where cid = ? order by id", cid):
        new = rid - gap * 1000
        while col.db.scalar("select 1 from revlog where id = ?", new):
            new -= 1
        col.db.execute("update revlog set id = ? where id = ?", new, rid)


# ------------------------------------------------------------------ one answer
def answer(setup, cid, rating, py_state, use_script=True):
    """Answer with the script. Returns the new Python state (None when the script
    is not used)."""
    col = setup.col
    now = int(time.time())
    card = col.get_card(cid)
    card.start_timer()
    states = col._backend.get_scheduling_states(cid)
    states.current.custom_data = card.custom_data
    where = f"{setup.name} card={cid} rep={card.reps} rating={rating}"
    if not use_script:
        col.sched.answer_card(col.sched.build_answer(card=card, states=states, rating=ANKI_RATING[rating]))
        return None

    sj = MessageToDict(states, always_print_fields_with_no_presence=True)
    stored_cd = json.loads(card.custom_data or "{}")
    out = runner.run({
        "states": sj,
        "customData": {k: dict(stored_cd) for k in RATINGS},
        "ctx": {"deckName": col.decks.name(card.odid or card.did),
                "seed": str((cid * 2654435761 + card.reps) % 2**64)},
        "script": setup.script,
        "now": now * 1000,
    })
    if "error" in out:
        fails.add("script threw", f"{where}: {out['error'][:300]}")
        return py_state
    new = SchedulingStates()
    try:
        ParseDict(out["states"], new)
    except Exception as e:  # noqa: BLE001
        fails.add("output rejected by Anki's schema", f"{where}: {e}")
        return py_state
    for k in RATINGS:
        cd_text = json.dumps(out["customData"][k], separators=(",", ":"), ensure_ascii=False)
        getattr(new, k).custom_data = cd_text
        if len(cd_text.encode()) > 100:
            fails.add("customData over 100 bytes", f"{where} {k}: {cd_text}")
        if mem_of(normal_of(getattr(states, k))) != mem_of(normal_of(getattr(new, k))):
            fails.add("Anki memory state changed", f"{where} {k}")

    cur_kind = kind_of(normal_json(sj["current"]))
    bootstrapped = cur_kind != "new" and "s7" not in stored_cd
    w, dr, cfg = setup.cfg["params"], setup.cfg["retention"], setup.cfg
    elapsed = 0.0 if not stored_cd.get("t7") else (now - stored_cd["t7"]) / 86400

    # what FSRS-7 says for each rating
    expected = {}
    for i, k in enumerate(RATINGS):
        cd = out["customData"][k]
        got = (cd.get("s7"), cd.get("f7"), cd.get("d7"))
        if None in got or not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in got):
            fails.add("bad stored FSRS-7 state", f"{where} {k}: {cd}")
            continue
        if cd.get("t7") != now:
            fails.add("t7 not the answer time", f"{where} {k}: {cd.get('t7')} vs {now}")
        if cur_kind == "new":
            exp = fsrs7.init_state(w, i + 1)
        elif bootstrapped:
            exp = got  # bootstrapped from Anki's own data; checked for sanity only
        else:
            exp = fsrs7.step(w, py_state, elapsed, i + 1)
        if not all(rel_close(a, b) for a, b in zip(got, exp)):
            fails.add("FSRS-7 state differs from Python replay",
                      f"{where} {k}: script {got} python {tuple(round(x, 5) for x in exp)} elapsed={elapsed:.5f}")
        expected[k] = got

    # the decision rules
    steps_mode = cfg["fsrsLearningSteps"]
    in_steps = cur_kind in ("new", "learning", "relearning")
    review_days = {}
    for i, k in enumerate(RATINGS):
        if k not in expected:
            continue
        before_n = normal_json(sj[k])
        after_n = normal_json(out["states"][k])
        if before_n is None:  # preview filtered deck: must be untouched
            if out["states"][k] != sj[k]:
                fails.add("preview state changed", f"{where} {k}")
            continue
        k_before, k_after = kind_of(before_n), kind_of(after_n)
        ivl = fsrs7.interval(w, expected[k], dr)
        if abs(ivl - 1) < 1e-3:
            # on the one-day boundary JS and Python may round differently: only
            # note a 1-day review, for the ordering check below
            if k_after == "review":
                review_days[k] = (after_n["review"]["scheduledDays"], 1, 1)
            continue
        decides = steps_mode and (in_steps or k_before in ("learning", "relearning")
                                  or (k_before == "review" and k == "again"))
        if decides:
            if ivl >= 1:
                want = "review"
            else:
                want = "learning" if (k_before == "learning" or cur_kind in ("new", "learning")) else "relearning"
        elif k_before == "review":
            want = "review"
        else:
            want = k_before
            if after_n != before_n:
                fails.add("Anki step changed in Anki-steps mode", f"{where} {k}: {before_n} -> {after_n}")
        if k_after != want:
            fails.add("wrong kind", f"{where} {k}: got {k_after}, want {want} (FSRS-7 ivl {ivl:.4f}d, Anki proposed {k_before})")
            continue
        if want == "review":
            days = after_n["review"]["scheduledDays"]
            # the stored state has 5 significant digits; the script used full precision
            lo, hi = fuzz_range(ivl * (1 - 1e-4), cfg["fuzz"])[0], fuzz_range(ivl * (1 + 1e-4), cfg["fuzz"])[1]
            review_days[k] = (days, max(1, min(lo, cfg["maxInterval"])), max(1, min(hi, cfg["maxInterval"])))
            stats["review"] += 1
        elif decides:
            ln = after_n["learning"] if want == "learning" else after_n["relearning"]["learning"]
            secs = ln["scheduledSecs"]
            exp_secs = max(cfg["minLearningSecs"], round(ivl * 86400))
            if abs(secs - exp_secs) > max(2, 1e-3 * exp_secs):
                fails.add("learning delay != FSRS-7 interval", f"{where} {k}: {secs}s vs {exp_secs}s")
            stats["fsrs7 step"] += 1
            stats["step <10min" if secs < 600 else "step <2h" if secs < 7200 else "step >=2h"] += 1
    # fuzz range, then Anki's ordering hard <= good < easy
    if review_days:
        prev = None
        for k in ("hard", "good", "easy"):
            if k not in review_days:
                continue
            days, lo, hi = review_days[k]
            bumped = prev is not None and days == min(prev + 1, cfg["maxInterval"])
            if not (lo <= days <= hi) and not bumped:
                fails.add("interval outside fuzz range", f"{where} {k}: {days} not in [{lo},{hi}]")
            if days > cfg["maxInterval"] or days < 1:
                fails.add("interval outside 1..max", f"{where} {k}: {days}")
            if prev is not None and days < prev + (0 if k == "hard" else 1) and days < cfg["maxInterval"]:
                fails.add("hard <= good < easy violated", f"{where} {k}: {days} after {prev}")
            prev = days

    # answer and check what Anki stored
    chosen = RATINGS[rating - 1]
    try:
        col.sched.answer_card(col.sched.build_answer(card=card, states=new, rating=ANKI_RATING[rating]))
    except Exception as e:  # noqa: BLE001
        fails.add("Anki rejected the answer", f"{where}: {e}")
        return py_state
    c = col.get_card(cid)
    k_after = kind_of(normal_json(out["states"][chosen]))
    want_type = {"review": 2, "learning": 1, "relearning": 3}.get(k_after)
    if want_type is not None and c.type != want_type:
        fails.add("stored card type differs from chosen state", f"{where}: type {c.type} for {k_after}")
    if k_after == "review" and c.ivl != normal_json(out["states"][chosen])["review"]["scheduledDays"]:
        fails.add("stored interval differs", f"{where}: {c.ivl}")
    if json.loads(c.custom_data or "{}").get("t7") != now:
        fails.add("customData not saved with the answer", f"{where}")
    stats["answers"] += 1
    return expected.get(chosen)


# ------------------------------------------------------------------ main
cards = load(args.data)
random.Random(args.seed).shuffle(cards)
# Each card's history is moved into the past from today, so one spanning more
# than 50 years would start before 1970, which Unix time (and Anki) can't hold.
MAX_SPAN = 50 * 365 * 86400
too_long = sum(1 for c in cards if sum(max(g, 0) for g, _ in c[1: args.max_reviews]) > MAX_SPAN)
cards = [c[: args.max_reviews] for c in cards
         if len(c) >= 2 and sum(max(g, 0) for g, _ in c[1: args.max_reviews]) <= MAX_SPAN][: args.cards]
if too_long:
    print(f"skipped {too_long} card(s) whose history spans more than 50 years")
n_reviews = sum(len(c) for c in cards)
print(f"{len(cards)} cards, {n_reviews} reviews sampled from {len(args.data)} file(s)")

for spec in SETUPS:
    setup = make_setup(**spec)
    col = setup.col
    if setup.filtered:
        fdid = col.decks.new_filtered("Filtered")
    for revs in cards:
        note = col.new_note(col.models.by_name("Basic"))
        note["Front"] = "x"
        col.add_note(note, setup.did)
        cid = note.cards()[0].id
        py_state = None
        split = len(revs) // 2 if setup.late_start else 0
        for j, (gap, rating) in enumerate(revs):
            if j:
                age(col, cid, max(gap, 0))
            if setup.filtered and j == len(revs) // 2:
                # move the card into a rescheduling filtered deck halfway through
                fd = col.decks.get(fdid)
                fd["terms"] = [[f"cid:{cid}", 100, 0]]
                fd["resched"] = True
                col.decks.save(fd)
                col.sched.rebuild_filtered_deck(fdid)
            py_state = answer(setup, cid, rating, py_state, use_script=j >= split)
        if setup.filtered:
            col.sched.empty_filtered_deck(fdid)
    print(f"  {setup.name}: done")

print(f"\n{stats['answers']} answers checked; {stats['fsrs7 step']} FSRS-7 learning/relearning delays "
      f"({stats['step <10min']} under 10 min, {stats['step <2h']} 10 min-2 h, {stats['step >=2h']} 2 h+), "
      f"{stats['review']} review intervals")
if not fails.by_kind:
    print("NO PROBLEMS FOUND")
else:
    for kind, items in sorted(fails.by_kind.items(), key=lambda x: -len(x[1])):
        print(f"\n{kind}: {len(items)}")
        for d in items[:5]:
            print("   ", d)
    sys.exit(1)
