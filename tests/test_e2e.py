"""End-to-end checks against the real Anki backend (pip install anki; needs node).

    python tests/test_e2e.py ADDON_DIR

Answers go through the same path as Anki's reviewer: the backend's scheduling
states, the collection's custom scheduling script (run in node), then Anki's
own answer_card. The checks are about leaving no trace:
- every answer keeps Anki's own memory state (FSRS-6, or none when FSRS is
  off), so the review log holds exactly what Anki itself writes;
- the rebuild only adds customData keys, rescheduling only changes intervals and
  due dates, and both can be undone;
- removal restores the user's own scheduling code byte for byte, strips only our
  customData keys, leaves the review log, notes and untouched cards identical;
- after removal, rescheduling with FSRS-6 through Deck Options works and every
  memory state equals what Anki computes from the review log.
"""
import collections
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
HERE = os.path.dirname(os.path.abspath(__file__))
pkg = types.ModuleType("fsrs7_sync")
pkg.__path__ = [ADDON]
sys.modules["fsrs7_sync"] = pkg

from anki.collection import Collection  # noqa: E402  (must come before anki.cards)
from anki.cards import FSRSMemoryState  # noqa: E402
from anki.scheduler.v3 import CardAnswer  # noqa: E402
from anki.scheduler_pb2 import SchedulingStates  # noqa: E402
from google.protobuf.json_format import MessageToDict, ParseDict  # noqa: E402

from fsrs7_sync import collection_ops as ops  # noqa: E402
from fsrs7_sync import fsrs7, history  # noqa: E402

USER_SCRIPT = "  // my own scheduling tweak\nvar mine = 1;\n\n"
RATINGS = ("again", "hard", "good", "easy")
ok_count = 0


def check(cond, msg):
    global ok_count
    if not cond:
        raise AssertionError(msg)
    ok_count += 1


def new_col():
    """An empty collection whose day has just begun, whatever the time is now:
    learning delays that run into the next day are counted in days."""
    path = os.path.join(tempfile.mkdtemp(), "c.anki2")
    col = Collection(path)
    col.set_config("rollover", time.localtime().tm_hour)
    col.close()
    return Collection(path)


def add_card(col, deck_id, front, custom=None):
    n = col.new_note(col.models.by_name("Basic"))
    n["Front"] = front
    col.add_note(n, deck_id)
    card = n.cards()[0]
    if custom is not None:
        card.custom_data = custom
        col.update_card(card)
    return card.id


def normal_of(s):
    if s.HasField("normal"):
        return s.normal
    if s.HasField("filtered") and s.filtered.HasField("rescheduling"):
        return s.filtered.rescheduling.original_state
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


node = subprocess.Popen(["node", os.path.join(HERE, "runjs_server.js")], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, text=True)


def run_script(col, cid):
    """What the reviewer does: scheduling states + stored customData -> script."""
    card = col.get_card(cid)
    states = col._backend.get_scheduling_states(cid)
    states.current.custom_data = card.custom_data
    script = col.get_config("cardStateCustomizer", "") or ""
    if not script:
        return states
    payload = {
        "states": MessageToDict(states, always_print_fields_with_no_presence=True),
        "customData": {k: json.loads(card.custom_data or "{}") for k in RATINGS},
        # like the reviewer: a 64-bit seed (made a BigInt by the runner)
        "ctx": {"deckName": col.decks.name(card.odid or card.did),
                "seed": str((cid * 2654435761 + card.reps) % 2**64)},
        "script": script,
    }
    node.stdin.write(json.dumps(payload) + "\n")
    node.stdin.flush()
    out = json.loads(node.stdout.readline())
    # the script logs and falls back to Anki's own states on any internal error
    check("error" not in out and not out["logged"], f"script error: {str(out)[:500]}")
    new = SchedulingStates()
    ParseDict(out["states"], new)
    for k in RATINGS:
        getattr(new, k).custom_data = json.dumps(out["customData"][k], separators=(",", ":"))
    # the script must never change Anki's own memory state
    for k in RATINGS:
        check(mem_of(normal_of(getattr(states, k))) == mem_of(normal_of(getattr(new, k))),
              f"script changed Anki's memory state for {k}")
    return new


def answer(col, cid, rating):
    card = col.get_card(cid)
    card.start_timer()
    states = run_script(col, cid)
    col.sched.answer_card(col.sched.build_answer(card=card, states=states, rating=rating))
    return col.get_card(cid)


def revlog(col):
    return col.db.all("select * from revlog order by id")


def card_row(col, cid):
    return col.db.first("select * from cards where id = ?", cid)


def notes(col):
    return col.db.all("select id, flds, tags from notes order by id")


def computed(col, cid):
    cms = col.compute_memory_state(cid)
    return None if cms.stability is None else (round(cms.stability, 3), round(cms.difficulty, 3))


def stored(col, cid):
    ms = col.get_card(cid).memory_state
    return None if ms is None else (round(ms.stability, 3), round(ms.difficulty, 3))


def close(x, y):
    """Anki's step-by-step memory updates and its full recompute differ by float noise."""
    if x is None or y is None:
        return x is y
    return all(abs(p - q) <= 2e-3 * max(1.0, abs(q)) for p, q in zip(x, y))


def no_steps_deck(col):
    did = col.decks.id("NoSteps")
    conf = col.decks.add_config_returning_id("no steps")
    c = col.decks.get_config(conf)
    c["new"]["delays"] = []
    c["lapse"]["delays"] = []
    col.decks.update_config(c)
    deck = col.decks.get(did)
    deck["conf"] = conf
    col.decks.save(deck)
    return did


import time  # noqa: E402


def age(col, cid, seconds):
    """Pretend the card's last answer was `seconds` ago (the script times FSRS-7 from t7)."""
    c = col.get_card(cid)
    d = json.loads(c.custom_data)
    d["t7"] -= seconds
    c.custom_data = json.dumps(d, separators=(",", ":"))
    col.update_card(c)


def secs_until_due(c):
    return c.due - time.time()


def has_our_keys(col, cid):
    return any(k in json.loads(col.get_card(cid).custom_data or "{}") for k in ops.CD_KEYS)


# ------------------------------------------------------------------ FSRS on
col = new_col()
col.set_config("fsrs", True)
col.set_config("cardStateCustomizer", USER_SCRIPT)
deck_steps, deck_nosteps = 1, no_steps_deck(col)
a = add_card(col, deck_steps, "a", '{"x":"é","n":1}')
b = add_card(col, deck_nosteps, "b")
untouched = add_card(col, deck_steps, "c", '{"keep":true}')
reset_me = add_card(col, deck_steps, "d")
untouched_row = card_row(col, untouched)

ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
script = col.get_config("cardStateCustomizer")
check(script.startswith(ops.BEGIN) and script.endswith("\n" + USER_SCRIPT), "block in front of user code")

for gap, r in ((0, CardAnswer.GOOD), (3 * 86400, CardAnswer.GOOD), (10 * 86400, CardAnswer.AGAIN),
               (6 * 3600, CardAnswer.GOOD), (2 * 86400, CardAnswer.HARD), (3 * 86400, CardAnswer.EASY)):
    if gap:
        age(col, a, gap)
    answer(col, a, r)
for gap, r in ((0, CardAnswer.EASY), (20 * 86400, CardAnswer.AGAIN), (6 * 3600, CardAnswer.GOOD)):
    if gap:
        age(col, b, gap)
    answer(col, b, r)
check(col.get_card(a).type == 2 and col.get_card(b).type == 2, "both cards back in review")
answer(col, reset_me, CardAnswer.GOOD)
check(json.loads(col.get_card(a).custom_data)["x"] == "é", "user's customData kept while reviewing")
for cid in (a, b):
    check(stored(col, cid) is not None and close(stored(col, cid), computed(col, cid)),
          f"Anki memory state is Anki's own: {stored(col, cid)} vs {computed(col, cid)}")
check(card_row(col, untouched) == untouched_row, "unreviewed card untouched")

# a reset card must start over, not reuse its old FSRS-7 state
col.sched.schedule_cards_as_new([reset_me])
check(has_our_keys(col, reset_me), "reset keeps stale customData (Anki behaviour)")
states = run_script(col, reset_me)
check(json.loads(states.good.custom_data)["s7"] == 3.9221, "reset card scheduled as new")

# rebuild + reschedule: one undo step, review log untouched
before_cards = {cid: card_row(col, cid) for cid in (a, b, untouched, reset_me)}
before_log = revlog(col)
out = ops.rebuild_states(col, ops.get_config(col), reschedule=True)
check(not has_our_keys(col, reset_me), "rebuild drops stale state of a reset card")
check(out.moved >= 1, "rescheduled at least one card")
check(revlog(col) == before_log, "rescheduling leaves the review log alone")
check(col.undo_status().undo == "Move cards to FSRS-7 dates", "one undo step")
col.undo()
check({cid: card_row(col, cid) for cid in before_cards} == before_cards, "undo restores cards")
ops.rebuild_states(col, ops.get_config(col))

# ------------------------------------------------------------------ removal
log_before, notes_before = revlog(col), notes(col)
mem_before = {cid: stored(col, cid) for cid in (a, b)}
out = ops.remove_from_collection(col)
check(out.script_removed, "script removed")
check(col.get_config("cardStateCustomizer") == USER_SCRIPT, "user's script restored byte for byte")
check(json.loads(col.get_card(a).custom_data) == {"x": "é", "n": 1}, "user's customData kept exactly")
check(col.get_card(b).custom_data == "", "card with only our keys has empty customData again")
check(card_row(col, untouched) == untouched_row, "unreviewed card still untouched")
check(revlog(col) == log_before, "review log unchanged by removal")
check(notes(col) == notes_before, "notes unchanged")
check({cid: stored(col, cid) for cid in (a, b)} == mem_before, "memory states unchanged by removal")
check(ops.get_config(col)["enabled"] is False and ops.get_config(col)["params"], "settings kept, disabled")
check(not any(has_our_keys(col, c) for c in (a, b, untouched, reset_me)), "no FSRS-7 keys left")
check(col.undo_status().undo == "Remove FSRS-7", "removal is one undo step")
col.undo()
check(ops.installed_in_collection(col) and has_our_keys(col, a), "undo brings FSRS-7 back")
ops.remove_from_collection(col)
check(col.get_config("cardStateCustomizer") == USER_SCRIPT, "removed again")

# answering without the add-on is plain Anki
answer(col, a, CardAnswer.GOOD)
check(not has_our_keys(col, a) and close(stored(col, a), computed(col, a)), "plain Anki answers after removal")

# reschedule with FSRS-6 the way Deck Options does (desired retention changed, reschedule ticked)
upd = col._backend.get_deck_configs_for_update(deck_steps)
configs = []
for entry in upd.all_config:
    c = entry.config
    c.config.desired_retention = 0.88
    configs.append(c)
log_before = revlog(col)
col._backend.update_deck_configs(
    target_deck_id=deck_steps, configs=configs, removed_config_ids=[], mode=0,
    card_state_customizer=col.get_config("cardStateCustomizer"),
    limits=upd.current_deck.limits, new_cards_ignore_review_limit=upd.new_cards_ignore_review_limit,
    fsrs=True, apply_all_parent_limits=upd.apply_all_parent_limits, fsrs_reschedule=True,
    fsrs_health_check=False)
for cid in (a, b):
    check(close(stored(col, cid), computed(col, cid)), "FSRS-6 memory state after reschedule")
check(revlog(col)[:len(log_before)] == log_before, "reschedule only appends to the review log")
check(any(r[8] == 5 for r in revlog(col)[len(log_before):]), "FSRS-6 reschedule happened (Anki 'Rescheduled' entries)")
check(col.get_config("cardStateCustomizer") == USER_SCRIPT, "user's script survives Deck Options save")
print("FSRS on: install, review, rebuild, undo, remove, FSRS-6 reschedule OK")

# ------------------------------------------------------------------ FSRS off
col = new_col()
cid = add_card(col, 1, "sm2")
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
for r in (CardAnswer.GOOD, CardAnswer.GOOD, CardAnswer.AGAIN, CardAnswer.GOOD, CardAnswer.EASY):
    card = answer(col, cid, r)
    check(card.memory_state is None, "FSRS off: no memory state written")
factors = [r[0] for r in col.db.all("select factor from revlog where type in (1, 2)")]
check(factors and all(f >= 1300 for f in factors), f"FSRS off: review log keeps SM-2 ease {factors}")
ops.remove_from_collection(col)
check(col.get_config("cardStateCustomizer") == "" and col.get_card(cid).custom_data == "", "FSRS off: clean removal")
print("FSRS off: SM-2 data intact, clean removal OK")

# ------------------------------------------------------------------ learning / relearning steps
col = new_col()
col.set_config("fsrs", True)
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))  # deck steps are Anki's default 1m 10m / relearn 10m
cid = add_card(col, 1, "learn")
c = answer(col, cid, CardAnswer.AGAIN)
check(c.type == 1 and c.queue == 1 and secs_until_due(c) < 400, "FSRS-7 step: Again on new card -> about a minute")
age(col, cid, 60)
c = answer(col, cid, CardAnswer.GOOD)
check(c.type == 1 and 1400 < secs_until_due(c) < 2400,
      f"FSRS-7 step: Good a minute later stays in learning ~27 min ({secs_until_due(c):.0f}s), not graduated by Anki's last step")
age(col, cid, 1620)
c = answer(col, cid, CardAnswer.GOOD)
check(c.type == 1 and secs_until_due(c) > 3600, "FSRS-7 step: next delay is hours")
age(col, cid, 12 * 3600)
c = answer(col, cid, CardAnswer.GOOD)
check(c.type == 2 and c.ivl >= 1, "FSRS-7 graduates the card once its interval reaches a day")

cid = add_card(col, 1, "lapse")
answer(col, cid, CardAnswer.GOOD)
for gap in (5, 15):
    age(col, cid, gap * 86400)
    answer(col, cid, CardAnswer.GOOD)
age(col, cid, 40 * 86400)
c = answer(col, cid, CardAnswer.AGAIN)
check(c.type == 3 and c.queue in (1, 3) and c.lapses == 1, "lapse -> relearning with an FSRS-7 delay, lapse counted")
age(col, cid, 6 * 3600)
c = answer(col, cid, CardAnswer.GOOD)
check(c.type == 2 and c.lapses == 1, "relearning graduates on an FSRS-7 interval")

# Anki's own steps, FSRS-7 only for the graduating interval
col = new_col()
col.set_config("fsrs", True)
ops.save_settings(col, dict(ops.DEFAULT_CONFIG, fsrsLearningSteps=False))
cid = add_card(col, 1, "anki steps")
c = answer(col, cid, CardAnswer.GOOD)
check(c.type == 1 and 500 < secs_until_due(c) < 1000, "Anki steps: Good on new card -> Anki's 10 min step")
check(json.loads(c.custom_data)["s7"] == 3.9221, "the step answer still updates FSRS-7's state")
age(col, cid, 600)
c = answer(col, cid, CardAnswer.GOOD)
check(c.type == 2 and c.ivl >= 1, "Anki steps: graduation interval comes from FSRS-7")
for gap in (5, 15):
    age(col, cid, gap * 86400)
    answer(col, cid, CardAnswer.GOOD)
age(col, cid, 40 * 86400)
c = answer(col, cid, CardAnswer.AGAIN)
check(c.type == 3 and 500 < secs_until_due(c) < 1000, "Anki steps: lapse -> Anki's 10 min relearning step")
print("learning and relearning steps (FSRS-7 and Anki modes) OK")

# ------------------------------------------------------------------ which Deck Options apply
col = new_col()
col.set_config("fsrs", True)
strict = no_steps_deck(col)  # its own preset
c = col.decks.config_dict_for_deck_id(strict)
c["desiredRetention"] = 0.75
c["rev"].update({"maxIvl": 5, "ivlFct": 0.5, "hardFactor": 1.0, "ease4": 1.0})
c["new"].update({"ints": [2, 3, 7], "perDay": 1})
c["lapse"].update({"minInt": 3, "mult": 0.5, "leechFails": 2, "leechAction": 0})
c["easyDaysPercentages"] = [0.0] * 7
col.decks.update_config(c)
ops.save_settings(col, dict(ops.DEFAULT_CONFIG, fuzz=False))
ivls = {}
for deck in (1, strict):
    cid = add_card(col, deck, f"options {deck}")
    ivls[deck] = [answer(col, cid, CardAnswer.EASY).ivl]
    for gap in (50, 400):
        age(col, cid, gap * 86400)
        ivls[deck].append(answer(col, cid, CardAnswer.GOOD).ivl)
check(ivls[1] == ivls[strict] and min(ivls[strict]) > 5,
      f"FSRS-7 ignores the preset's retention, maximum interval and modifiers: {ivls}")
leech = add_card(col, strict, "leech")
answer(col, leech, CardAnswer.EASY)
for _ in range(2):  # the preset's leech threshold and action still apply
    age(col, leech, 60 * 86400)
    c = col.get_card(leech)
    check(c.queue != -1, "not a leech yet")
    c.type, c.queue, c.ivl, c.due = 2, 2, 60, col.sched.today  # a review card again
    col.update_card(c)
    answer(col, leech, CardAnswer.AGAIN)
check(col.get_card(leech).queue == -1 and col.get_card(leech).lapses == 2, "leech suspended after 2 lapses")
for i in range(3):
    add_card(col, strict, f"limit {i}")
col.decks.select(strict)
check(col.sched.counts()[0] <= 1, f"the preset's new cards/day limit applies: {col.sched.counts()}")
# a cap that isn't whole (an older settings version allowed it): Anki accepts the answer, capped
ops.save_settings(col, dict(ops.DEFAULT_CONFIG, maxInterval=30.5))
capped = add_card(col, 1, "capped")
check(answer(col, capped, CardAnswer.EASY).ivl == 30, f"fractional maximum interval: {col.get_card(capped).ivl}")
print("Deck Options: which apply, which don't OK")

# ------------------------------------------------------------------ relearning card without a state
def review_card(col, did=1, answers=((50, 3), (20, 3)), ivl=30, due=None, rows=None):
    """A review card with answers (days ago, rating) in the review log."""
    cid = add_card(col, did, f"r{time.time()}")
    for k, (days, rating) in enumerate(answers):
        rid = int((time.time() - days * 86400) * 1000)
        while col.db.scalar("select 1 from revlog where id = ?", rid):
            rid += 1
        kind, factor = (rows[k] if rows else (0 if k == 0 else 1, 2500))
        col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)", rid, cid, -1, rating, ivl, 1, factor, 5000, kind)
    c = col.get_card(cid)
    c.type, c.queue, c.ivl = 2, 2, ivl
    c.due = col.sched.today - int(answers[-1][0]) + ivl if due is None else due
    c.last_review_time = int(time.time() - answers[-1][0] * 86400)
    col.update_card(c)
    return cid


for fsrs in (True, False):
    col = new_col()
    col.set_config("fsrs", fsrs)
    cid = review_card(col, answers=((400, 3), (200, 3)), ivl=200)
    if fsrs:
        cms, c = col.compute_memory_state(cid), col.get_card(cid)
        c.memory_state = FSRSMemoryState(stability=cms.stability, difficulty=cms.difficulty)
        col.update_card(c)
    c = answer(col, cid, CardAnswer.AGAIN)  # without the script: Anki's 10 min relearning step
    c.due -= 480  # 8 of the 10 minutes later
    col.update_card(c)
    check(c.type == 3 and not has_our_keys(col, cid), "relearning, no FSRS-7 state")
    ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
    states = col._backend.get_scheduling_states(cid).current.normal.relearning
    after = json.loads(answer(col, cid, CardAnswer.GOOD).custom_data)
    ms = states.review.memory_state.stability if fsrs else states.review.scheduled_days
    start = fsrs7.from_s90(ops.DEFAULT_CONFIG["params"], ms, states.review.memory_state.difficulty if fsrs else 5.0)
    want = fsrs7.step(ops.DEFAULT_CONFIG["params"], start, states.learning.elapsed_secs / 86400, 3)
    check(400 < states.learning.elapsed_secs < 560 and abs(after["s7"] - want[0]) < 2e-3 * want[0]
          and abs(after["f7"] - want[1]) < 2e-3 * want[1], f"times the minutes since the lapse (FSRS {fsrs}): {after} {want}")
print("relearning cards without a state OK")

# ------------------------------------------------------------------ reschedule all cards
for fsrs in (True, False):
    col = new_col()
    col.set_config("fsrs", fsrs)
    exam, other = col.decks.id("Exam"), col.decks.id("Other")
    ops.save_settings(col, dict(ops.DEFAULT_CONFIG, fuzz=False, onlyListedDecks=True, decks=[
        {"deck": "Default"}, {"deck": "Exam", "maxInterval": 7}]))
    rng = random.Random(7)
    cids = [review_card(col, rng.choice([1, 1, exam, other]), sorted(
        ((rng.uniform(0.1, 400), rng.choice([1, 2, 3, 3, 4])) for _ in range(rng.randint(1, 6))), reverse=True),
        ivl=rng.randint(1, 300), due=col.sched.today + rng.randint(-200, 200)) for _ in range(60)]
    fresh = add_card(col, 1, "new")
    learning = add_card(col, 1, "learning")
    answer(col, learning, CardAnswer.AGAIN)
    suspended, buried, by_hand, away = cids[:4]
    for cid in cids[:4]:
        c = col.get_card(cid)
        c.did = 1
        col.update_card(c)
    col.sched.suspend_cards([suspended])
    col.sched.bury_cards([buried])
    col.sched.set_due_date([by_hand], "77")
    f = col.sched.get_or_create_filtered_deck(0)
    f.config.search_terms[0].search = f"cid:{away}"
    col.sched.add_or_update_filtered_deck(f)
    check(col.get_card(away).odid == 1, "card in a filtered deck")
    before, log_before = {c: card_row(col, c) for c in cids + [fresh, learning]}, revlog(col)
    out = ops.rebuild_states(col, ops.get_config(col), True, keep_manual=True)
    check(out.kept == 1 and card_row(col, by_hand)[8] == before[by_hand][8], "a date set by hand is kept if asked")
    out2 = ops.rebuild_states(col, ops.get_config(col), True)
    check(out2.moved == 1 and out2.kept == 0, "and moved otherwise, the others stay where they are")
    check(revlog(col) == log_before, "no log entries")
    counts = [0, 0]
    for cid in cids:
        c, row = col.get_card(cid), before[cid]
        due = c.odue if c.odid else c.due
        if cid == suspended or (c.odid or c.did) == other:
            check((due, c.ivl) == (row[8], row[9]), "suspended cards and other decks keep their dates")
            continue
        last = col.db.scalar("select max(id) from revlog where cid = ? and ease > 0", cid) / 1000
        last_day = math.ceil((last - col.sched.day_cutoff) / 86400) + col.sched.today  # FSRS Helper's formula
        want = fsrs7.interval(ops.DEFAULT_CONFIG["params"], ops.card_state(c)[0], 0.9)
        want = max(1, min(round(want), 7 if c.did == exam else 36500))
        check(c.ivl == want and due == last_day + want, f"interval from the last answer: {c.ivl} {want} {due} {last_day}")
        check((c.type, c.queue, c.odid, c.reps, c.lapses, c.factor) == (
            row[6], row[7], row[15], row[11], row[12], row[10]), "nothing else changes")
        counts[0] += (row[14] if row[15] else row[8]) <= col.sched.today
        counts[1] += due <= col.sched.today
    check(card_row(col, fresh) == before[fresh], "new cards untouched")
    check(col.get_card(learning).due == before[learning][8] and col.get_card(learning).queue == 1, "learning cards keep their time")
    overdue = [c for c in cids[4:] if col.get_card(c).due < col.sched.today - 5]
    check(len(overdue) > 3, "cards FSRS-7 finds overdue are overdue by that much, not due today")
    col.undo()
    col.undo()
    check({c: card_row(col, c) for c in before} == before, "both undone")
    out = ops.rebuild_states(col, ops.get_config(col), True)
    check([out.due_before, out.due_after] == counts, f"due counts reported: {out} {counts}")
    check(out.moved > 40, "most cards moved")
    states = col._backend.get_scheduling_states(overdue[0]).current.normal.review
    want = int((col.sched.day_cutoff - col.db.scalar("select max(id) from revlog where cid = ?", overdue[0]) / 1000) // 86400)
    check(states.elapsed_days == want, f"Anki counts the days since the last answer: {states.elapsed_days} {want}")
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))  # with "spread out due dates"
same = [review_card(col, answers=((60, 3), (10, 3)), ivl=5) for _ in range(12)]
ops.rebuild_states(col, ops.get_config(col), True)
check(len({col.get_card(c).due for c in same}) > 3, "equal cards are spread out")
check(ops.rebuild_states(col, ops.get_config(col), True).moved == 0, "a second time moves nothing")
first_day = [review_card(col, answers=((60, 3), (days, 3)), ivl=5) for days in range(20, 60)]
ops.save_settings(col, dict(ops.DEFAULT_CONFIG, fuzz=False))
ops.rebuild_states(col, ops.get_config(col), True)
check(1 in [col.get_card(c).due for c in first_day], "a card due on the collection's first day")
check(ops.rebuild_states(col, ops.get_config(col), True).moved == 0, "isn't counted as moved again and again")
print("reschedule all cards OK")

# ------------------------------------------------------------------ one deck, and the effect before it happens
for fuzz in (True, False):
    col = new_col()
    decks = {name: col.decks.id(name) for name in ("A", "A::B", "A::B::C", "A::Bx", "AB", "Off", "a sec")}
    cfg = dict(ops.DEFAULT_CONFIG, fuzz=fuzz, retention=0.85, onlyListedDecks=True, decks=[
        {"deck": "A"}, {"deck": "A::B", "retention": 0.95}, {"deck": "AB", "maxInterval": 9}, {"deck": "a sec"}])
    ops.save_settings(col, cfg)
    rng = random.Random(fuzz)
    where = {}
    for _ in range(240):
        name = rng.choice(list(decks))
        cid = review_card(col, decks[name], sorted(((rng.uniform(0.1, 90), rng.choice([1, 2, 3, 3, 4]))
                          for _ in range(rng.randint(1, 6))), reverse=True), ivl=rng.randint(1, 60), due=col.sched.today + rng.randint(-40, 60))
        where[cid] = name
    some = [c for c, name in where.items() if name == "A::B"]
    col.sched.suspend_cards(some[:3])
    col.sched.bury_cards(some[3:5])
    col.sched.set_due_date(some[5:8], "3")
    f = col.sched.get_or_create_filtered_deck(0)
    f.config.search_terms[0].search = "cid:" + ",".join(map(str, some[8:11]))
    col.sched.add_or_update_filtered_deck(f)
    ops.rebuild_states(col, ops.get_config(col))
    start, looked = {c: card_row(col, c) for c in where}, []
    before = col.mod, col.db.all("select * from cards")
    moves = ops.planned_moves(col, ops.get_config(col), lambda n, total: looked.append(total))
    check((col.mod, col.db.all("select * from cards")) == before and looked, "looking at the effect changes nothing")
    check(ops.decks_of_moves(moves) == ["A", "A::B", "A::B::C", "A::Bx", "a sec", "AB"], f"decks to choose from {ops.decks_of_moves(moves)}")
    day = lambda c: (c.odue if c.odid else c.due) - col.sched.today
    for within in (None, "A", "A::B", "A::B::C", "AB", "a sec", "Off"):
        for keep in (False, True):
            told = ops.effect_of_moves(moves, within, keep)
            out = ops.rebuild_states(col, ops.get_config(col), True, keep, within=within)
            mine = [c for c in where if ops.in_deck(where[c], within) and where[c] != "Off" and col.get_card(c).queue != -1]
            now = {c: (start[c][14] if start[c][15] else start[c][8]) - col.sched.today for c in mine}
            after = {c: day(col.get_card(c)) for c in mine}
            check(told.cards == len(mine) and told.now == [sum(d <= h for d in now.values()) for h in (0, 7, 30)], f"now {told}")
            check(told.after == [sum(d <= h for d in after.values()) for h in (0, 7, 30)], f"{within}: told {told}, happened {out}")
            check((told.earlier, told.later) == (sum(after[c] < now[c] for c in mine), sum(after[c] > now[c] for c in mine)), "directions")
            check((told.now[0], told.after[0], told.earlier + told.later) == (out.due_before, out.due_after, out.moved), "as reported afterwards")
            check(all(card_row(col, c)[1:] == start[c][1:] for c in where if c not in mine), "no other card is touched")
            check(within == "Off" or told.changed > 5, "something moved")
            col.undo()
            check({c: card_row(col, c) for c in where} == start, "undone in one step")
    ops.rebuild_states(col, ops.get_config(col), True, within="A::B")
    again = ops.planned_moves(col, ops.get_config(col))
    check(ops.effect_of_moves(again, "A::B").changed == 0 and ops.effect_of_moves(again, "A").changed > 0, "a moved deck has nothing left to move")
print("one deck and its effect beforehand OK")

# ------------------------------------------------------------------ a card whose deck is gone doesn't stop everything
col = new_col()
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
lost, fine = (review_card(col, answers=((60, 3), (10, 3)), ivl=5) for _ in range(2))
col.db.execute("update cards set did = 999 where id = ?", lost)
check(not ops.check_collection(col).wrong and ops.first_config(col) and len(ops.training_histories(col, dict(ops.DEFAULT_CONFIG))) == 1
      and ops.card_fsrs7_interval(col, col.get_card(lost)), "looking works")
check(ops.rebuild_states(col, ops.get_config(col), True).moved == 2 == ops.effect_of_moves(ops.planned_moves(col, ops.get_config(col))).cards, "moving too")
print("cards without a deck OK")

# ------------------------------------------------------------------ answers given where the script doesn't run
def plain_answer(col, cid, rating):
    card = col.get_card(cid)
    card.start_timer()
    states = col._backend.get_scheduling_states(cid)
    for k in RATINGS + ("current",):
        getattr(states, k).custom_data = card.custom_data
    col.sched.answer_card(col.sched.build_answer(card=card, states=states, rating=rating))


def wait(col, cid, secs):
    """`secs` pass on a card: its due time, last answer and FSRS-7 state get older."""
    c = col.get_card(cid)
    c.due -= int(secs) if c.queue == 1 else int(secs // 86400)
    c.last_review_time -= int(secs)
    col.update_card(c)
    if has_our_keys(col, cid):
        age(col, cid, int(secs))


def after_good(col, cid, state="stored"):
    """The FSRS-7 state after Good, with the stored state or without one."""
    c = col.get_card(cid)
    kept = c.custom_data
    if state is None:
        c.custom_data = ""
        col.update_card(c)
    out = json.loads(run_script(col, cid).good.custom_data)
    c.custom_data = kept
    col.update_card(c)
    return [out[k] for k in ("s7", "f7", "d7")]


def same(a, b, rel=2e-3):
    return all(abs(x - y) <= rel * abs(y) for x, y in zip(a, b))


DAY, w = 86400, ops.DEFAULT_CONFIG["params"]
seen = collections.Counter()
for steps, own_steps, fsrs in (([1.0, 10.0], False, True), ([1.0, 10.0], True, True), ([1440.0], True, True), ([4320.0], True, True),
                               ([], False, True), ([1.0, 10.0], False, False), ([30.0, 1440.0], True, False)):
    col = new_col()
    col.set_config("fsrs", fsrs)
    ops.save_settings(col, dict(ops.DEFAULT_CONFIG, fsrsLearningSteps=not own_steps))
    preset = col.decks.config_dict_for_deck_id(1)
    preset["new"]["delays"] = preset["lapse"]["delays"] = steps
    preset["new"]["perDay"] = 9999
    col.decks.update_config(preset)
    for lapse in (False, True):
        for first in (CardAnswer.AGAIN, CardAnswer.HARD, CardAnswer.GOOD):
            # every answer seen by the script: its state is used, however early or late the card is shown
            for waited in (0, 0.5, 1, 1 + 1 / 24, 1 + 1.4, 1 + 5.6, 1 + 40.3):
                cid = review_card(col, answers=((60, 3), (30, 3)), ivl=30) if lapse else add_card(col, 1, "x")
                answer(col, cid, CardAnswer.AGAIN if lapse else first)
                c = col.get_card(cid)
                if c.type not in (1, 3):
                    continue
                delay = c.due - time.time() if c.queue == 1 else (c.due - col.sched.today) * DAY
                wait(col, cid, delay * min(waited, 1) + max(waited - 1, 0) * DAY)
                d = json.loads(col.get_card(cid).custom_data)
                got, past = after_good(col, cid), int(time.time()) - d["t7"]
                want = [fsrs7.step(w, (d["s7"], d["f7"], d["d7"]), max(t, 0) / DAY, 3) for t in (past - 1, past)]  # whole seconds
                check(any(same(got, x) for x in want), f"valid state used: steps {steps}, own {own_steps}, lapse {lapse}, {first}, {waited}: {got} {want}")
                seen["valid", c.queue] += 1
            # an answer the script didn't see: only Anki's own memory knows it
            for gap in (3, 30):
                for later in (0, 60, 600, DAY, 6 * DAY):
                    cid = review_card(col, answers=((60, 3), (30, 3)), ivl=30) if lapse else add_card(col, 1, "x")
                    answer(col, cid, CardAnswer.GOOD)
                    wait(col, cid, gap * DAY)
                    c = col.get_card(cid)
                    if not lapse and c.type != 1:
                        break  # already a review card
                    plain_answer(col, cid, CardAnswer.AGAIN if lapse else first)
                    c = col.get_card(cid)
                    if c.type not in (1, 3):
                        break
                    wait(col, cid, later)
                    for _ in range(5):  # both within the same second
                        old, fresh = after_good(col, cid), after_good(col, cid, None)
                        if old == fresh:
                            break
                    check(old == fresh, f"outdated state used: steps {steps}, lapse {lapse}, {first}, {gap} days, {later} s: {old} {fresh}")
                    # and never the 136 years of an unsigned number below zero
                    good = normal_of(run_script(col, cid).good)
                    check(good.WhichOneof("kind") != "review" or good.review.scheduled_days < 60, f"interval after a missed answer: {good}")
                    seen["outdated", c.queue] += 1
check(min(seen[k, q] for k in ("valid", "outdated") for q in (1, 3)) > 10, f"all kinds were there: {seen}")
print("answers the script didn't see OK", dict(seen))

# ------------------------------------------------------------------ the first settings come from Deck Options
for fsrs in (True, False):
    col = new_col()
    col.set_config("fsrs", fsrs)
    check(ops.first_config(col) == ops.DEFAULT_CONFIG, "nothing to go by in an empty collection")
    rare = no_steps_deck(col)  # its own preset
    for did, retention, longest in ((1, 0.85, 180), (rare, 0.97, 30)):
        c = col.decks.config_dict_for_deck_id(did)
        c["desiredRetention"], c["rev"]["maxIvl"] = retention, longest
        col.decks.update_config(c)
    for i in range(5):
        add_card(col, 1 if i else rare, f"first {i}")
    check(ops.first_config(col) == dict(ops.DEFAULT_CONFIG, retention=0.85 if fsrs else 0.9, maxInterval=180),
          "from the preset most cards use")
print("first settings from Deck Options OK")

# ------------------------------------------------------------------ what the optimizer trains on
from fsrs7_sync import optimizer  # noqa: E402

col = new_col()
own, sub, plain, off = [col.decks.id(n) for n in ("Own", "Own::Sub", "Plain", "Off")]
cids = {did: [review_card(col, did, ((90, 3), (60 + did % 7, 3), (40, 2))) for _ in range(3)] for did in (own, sub, plain, off)}
params = ops.DEFAULT_CONFIG["params"]


def trained(deck=None, **settings):
    """Which decks' cards are used, with how many reviews."""
    cfg = dict(ops.DEFAULT_CONFIG, **settings)
    h = ops.training_histories(col, cfg, deck)
    items = sum(len(c[0]) - 1 for c in optimizer.build_dataset(h))
    return sorted(col.decks.name(d) for d, c in cids.items() if set(c) & set(h)), items


check(trained() == (["Off", "Own", "Own::Sub", "Plain"], 24), f"all decks {trained()}")
rules = [{"deck": "Own", "params": params}, {"deck": "Plain", "retention": 0.8}]
check(trained(decks=rules) == (["Off", "Plain"], 12), "a deck with its own parameters doesn't shape the shared ones")
check(trained(decks=rules, onlyListedDecks=True) == (["Plain"], 6), "nor do decks FSRS-7 isn't used for")
check(trained("Own", decks=rules) == (["Own", "Own::Sub"], 12), "a deck with its subdecks")
check(trained("Own", decks=rules + [{"deck": "Own::Sub", "maxInterval": 9}]) == (["Own"], 6), "except those with their own rule")
check(trained("Plain", decks=rules) == (["Plain"], 6), "a deck that gets its first own parameters")
col.sched.suspend_cards([cids[plain][0]])
check(trained()[1] == 22 and len(ops.read_histories(col)) == 12, "suspended cards are left out, only of training")
rows = col.db.scalar("select count() from revlog")
col.decks.remove([off])
check(trained() == (["Own", "Own::Sub", "Plain"], 16) and col.db.scalar("select count() from revlog") == rows
      and len(ops.read_histories(col)) == 9, "reviews of deleted cards aren't used")
col.undo()
check(trained() == (["Off", "Own", "Own::Sub", "Plain"], 22), "undoing the deletion brings them back")
print("what the optimizer trains on OK")

# ------------------------------------------------------------------ check my cards
col = new_col()
col.set_config("fsrs", True)
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
part = col.decks.id("Part")
c = col.decks.config_dict_for_deck_id(1)
c["desiredRetention"] = 0.8
col.decks.update_config(c)
cids = [review_card(col, did, ((90 + i, 3), (60 + i, 3), (40, 3))) for i, did in enumerate([1] * 6 + [part] * 4)]
soon = add_card(col, part, "learning")
answer(col, soon, CardAnswer.AGAIN)
ops.rebuild_states(col, ops.get_config(col), True)
out = ops.check_collection(col)
check(out.cards == 11 and not (out.problems or out.wrong or out.missing) and not out.decks, f"all right, nothing due {out}")
col.sched.set_due_date(cids[:3], "0")
c = col.get_card(soon)
c.due = int(time.time()) - 60
col.update_card(c)
before = col.db.all("select * from cards"), revlog(col), col.mod
out = ops.check_collection(col)
check((col.db.all("select * from cards"), revlog(col), col.mod) == before, "looking changes nothing")
d, p = out.decks["Default"], out.decks["Part"]
check((d.reviews, d.learning, d.early, d.retention, d.anki_retention) == (3, 0, 3, 0.9, 0.8), f"{d}")
check((p.reviews, p.learning, p.early) == (0, 1, 0) and 0.7 < p.recall < 1 and 2.7 < d.recall < 3, f"{p} {d}")
ahead = col.sched.get_or_create_filtered_deck(0)
ahead.name = "Ahead"
del ahead.config.search_terms[1:]
ahead.config.search_terms[0].search, ahead.config.search_terms[0].limit = f"cid:{cids[3]},{cids[4]}", 9
col.sched.add_or_update_filtered_deck(ahead)
d = ops.check_collection(col).decks["Default"]
check((d.reviews, d.early) == (5, 3), f"cards in a filtered deck can be studied, but their dates are not too early {d}")
col.sched.empty_filtered_deck(col.decks.id("Ahead"))
c = col.get_card(cids[4])
c.custom_data = c.custom_data.replace('"s7":', '"s7":9')
col.update_card(c)
c = col.get_card(cids[5])
c.custom_data = ""
col.update_card(c)
col.set_config("cardStateCustomizer", col.get_config("cardStateCustomizer").replace('"retention": 0.9', '"retention": 0.7'))
out = ops.check_collection(col)
check(out.wrong == 1 and out.missing == 1 and "doesn't match the settings" in out.problems[0], f"errors are found: {out}")
print("check my cards OK")

# ------------------------------------------------------------------ whose date is it? (the green check mark)
col = new_col()
col.set_config("fsrs", True)
ops.save_settings(col, dict(ops.DEFAULT_CONFIG, fuzz=False))
cfg = ops.get_config(col)


def dated(*cids):
    return [ops.dated_by_fsrs7(col.get_card(c)) for c in cids]


def unmark(cid):
    c = col.get_card(cid)
    data = json.loads(c.custom_data)
    data.pop("i7", None)
    c.custom_data = json.dumps(data, separators=(",", ":"))
    col.update_card(c)


old = [review_card(col, answers=((60, 3), (30, 3)), ivl=30) for _ in range(8)]
ops.restore_states(col, cfg, old)
check(all(ops.card_state(col.get_card(c)) for c in old) and not any(dated(*old)), "a state alone says nothing about the date")
seen, lapsed, graded, by_hand, six, moved, waiting, late = old
for c in (seen, graded, by_hand, six):
    answer(col, c, CardAnswer.GOOD)
answer(col, lapsed, CardAnswer.AGAIN)
learning = add_card(col, 1, "learning")
check(dated(learning) == [False], "a new card has no date")
answer(col, learning, CardAnswer.AGAIN)
check(all(dated(seen, lapsed, graded, by_hand, six, learning)), "answered with the script")
check(col.get_card(learning).type == 1, f"one of them in learning {[col.get_card(c).type for c in (lapsed, learning)]}")
newest = col.db.scalar("select max(id) from revlog")
time.sleep(0.01)
col._backend.grade_now(card_ids=[graded, learning], rating=2)
ops.catch_up(col, cfg, newest)
check(dated(graded, learning) == [False, False], f"not after Grade Now, which Anki schedules {[(col.get_card(c).custom_data, col.get_card(c).ivl) for c in (graded, learning)]}")
col.sched.set_due_date([by_hand], "9")
check(dated(by_hand) == [False], "nor with a date set by hand")
c = col.get_card(six)  # as Anki's "Reschedule cards on change" does
c.ivl, c.due = c.ivl + 20, c.due + 20
col.update_card(c)
check(dated(six) == [False], "nor with another interval")
ops.restore_states(col, cfg, [seen, lapsed], [seen, lapsed])
check(all(dated(seen, lapsed)), "upkeep leaves it alone")
other = dict(cfg, params=[x * 1.3 if i < 4 else x for i, x in enumerate(cfg["params"])])
check(ops.restore_states(col, other, [seen], [seen]).count == 1 and dated(seen) == [True], "new parameters: a new state, the same date")
ops.restore_states(col, cfg, [seen], [seen])
out = ops.check_collection(col)
check(out.decks["Default"].dated == 0 and out.decks["Default"].reviews == 3, f"those due now are all from before {out}")
# moving marks the cards; twice changes nothing; undo takes it back
before = col.db.all("select id, data from cards order by id")
ops.rebuild_states(col, cfg, True)
check(all(dated(seen, graded, by_hand, six, moved, waiting, late)), "moved to FSRS-7 dates")
col.undo()
check(col.db.all("select id, data from cards order by id") == before, "undone with the move")
ops.rebuild_states(col, cfg, True)
rows = col.db.all("select id, data, ivl, due, mod from cards order by id")
ops.rebuild_states(col, cfg, True)
check(col.db.all("select id, data, ivl, due, mod from cards order by id") == rows, "a second time writes nothing")
ops.rebuild_states(col, cfg)
check(all(dated(seen, lapsed, moved)), "Repair keeps it")
# cards from before this was noted
by_script, shifted, in_log, strange = cids = [review_card(col, answers=((60, 3), (30, 3)), ivl=30) for _ in range(4)]
ops.restore_states(col, cfg, cids)
ops.rebuild_states(col, cfg, True)
answer(col, by_script, CardAnswer.GOOD)
c = col.get_card(by_script)
c.custom_data = json.dumps(dict(json.loads(c.custom_data), t7=json.loads(c.custom_data)["t7"] - 5))  # five seconds on the screen
col.update_card(c)
logged = col.db.scalar("select ivl from revlog where cid = ? order by id desc limit 1", in_log)
for cid, ivl in ((in_log, logged), (strange, 3000)):
    c = col.get_card(cid)
    c.ivl = ivl
    col.update_card(c)
for cid in cids:
    unmark(cid)
check(col.get_card(shifted).ivl != logged and not any(dated(*cids)), "as older versions left them")
found = ops.dated_before_marks(col, cfg)
check({c: c in found for c in cids} == {by_script: True, shifted: True, in_log: False, strange: False}, f"{found}")
mods = dict(col.db.all("select id, mod from cards"))
ops.save_marks(col, found)
check(dated(*cids) == [True, True, False, False], "filled in")
check(all(0 <= m - mods[c] <= 1 for c, m in col.db.all("select id, mod from cards")), "an answer from a phone still wins")
check(not set(ops.dated_before_marks(col, cfg)) & {by_script, shifted}, "once")
# little room: the mark goes before the state loses a digit
c = col.get_card(shifted)
state = json.loads(c.custom_data)
full = dict(state, n="x" * (100 - len(json.dumps(state, separators=(",", ":"))) - 6))
check(json.loads(ops.fitting(full)) == {k: v for k, v in full.items() if k != "i7"}, "the state stays exact")
ops.remove_from_collection(col)
check(not col.db.scalar("select count() from cards where data like '%i7%'"), "removed with the rest")
print("whose date is it OK")

# ------------------------------------------------------------------ states and the review log
col = new_col()
col.set_config("fsrs", True)
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
cid = review_card(col, answers=((50, 3), (20, 3), (5, 3)))
ops.restore_states(col, ops.get_config(col), [cid])
check(cid not in ops.stale_state_cids(col), "in step")
col.db.execute("delete from revlog where id = (select max(id) from revlog)")
check(ops.stale_state_cids(col) == [cid], "a state newer than the last answer in the log is noticed")
easy, hard = [review_card(col, answers=((50, 3), (20, 3)), rows=((1, factor), (1, factor))) for factor in (150, 1050)]
hists = ops._histories_for(col, [easy, hard])
for c, low, high in ((easy, 1, 2), (hard, 9, 10)):
    d = history.replay(fsrs7, ops.DEFAULT_CONFIG["params"], hists[c])[2]
    check(not hists[c]["complete"] and low < d < high and abs(d - col.compute_memory_state(c).difficulty) < 0.3,
          f"an incomplete history starts from the difficulty in the log: {d}")
# a card moved to a deck with its own parameters, and a card that came in by sync
snap = ops.cards_to_repair(col, ops.get_config(col), None)[-1]
own = [round(x * 1.1, 4) for x in ops.DEFAULT_CONFIG["params"]]
part = col.decks.id("Own")
ops.save_settings(col, dict(ops.get_config(col), decks=[{"deck": "Own", "params": sys.modules["fsrs7_sync.optimizer"].clip(own)}]))
ops.restore_states(col, ops.get_config(col), ops.all_state_cids(col))
found, _, snap = ops.cards_to_repair(col, ops.get_config(col), snap)
check(not found, f"nothing to do {found}")
col.set_deck([easy], part)
found, outdated, snap = ops.cards_to_repair(col, ops.get_config(col), snap)
check(found == [easy] and [c.id for c in ops.cards_with_wrong_state(col, ops.get_config(col), found, outdated)] == [easy], "moved card")
col.db.execute("update col set usn = 7")
_, _, snap = ops.cards_to_repair(col, ops.get_config(col), snap, thorough=True)
check(not ops.cards_to_repair(col, ops.get_config(col), snap, thorough=True)[0], "all compared")
col.db.execute("update cards set usn = 7 where id = ?", hard)
check(ops.cards_to_repair(col, ops.get_config(col), snap, thorough=True)[0] == [hard] and not ops.cards_to_repair(col, ops.get_config(col), snap)[0], "a card changed by a sync")
print("states and the review log OK")

# ------------------------------------------------------------------ filtered decks that reschedule
col = new_col()
col.set_config("fsrs", True)
ops.save_settings(col, dict(ops.DEFAULT_CONFIG, fuzz=False))
learning, relearning = add_card(col, 1, "learning"), review_card(col, answers=((30, 3), (10, 3)), ivl=10)
ops.restore_states(col, ops.get_config(col), [relearning])
answer(col, learning, CardAnswer.AGAIN)
answer(col, relearning, CardAnswer.AGAIN)
fresh = [add_card(col, 1, f"new {i}") for i in range(2)]
f = col.sched.get_or_create_filtered_deck(0)
f.name = "F"
del f.config.search_terms[1:]
f.config.search_terms[0].search, f.config.search_terms[0].limit = "deck:Default", 9
col.sched.add_or_update_filtered_deck(f)
fid = col.decks.id("F")
check(all(col.get_card(c).did == fid for c in (learning, relearning, *fresh)), "all in it")
for cid, rating in ((learning, CardAnswer.GOOD), (relearning, CardAnswer.GOOD), (fresh[0], CardAnswer.AGAIN), (fresh[1], CardAnswer.GOOD)):
    c = answer(col, cid, rating)
    check((c.did == fid) == (c.type != 2), f"in the filtered deck while it comes back today, home after that: {c.did == fid} type {c.type}")
check(c.type == 2 and c.did == 1 and c.odid == 0 and c.due == col.sched.today + c.ivl, "a new card's Good goes home")
print("filtered decks OK")

# ------------------------------------------------------------------ answers without the script: Grade Now, Forget
col = new_col()
col.set_config("fsrs", True)
ops.save_settings(col, dict(ops.DEFAULT_CONFIG, fuzz=False))
cfg, params = ops.get_config(col), ops.DEFAULT_CONFIG["params"]
lapse, reset = [review_card(col, answers=((60, 3), (40, 3), (10, 3)), ivl=30) for _ in range(2)]
ops.restore_states(col, cfg, [lapse, reset])
for c in (lapse, reset):
    answer(col, c, CardAnswer.GOOD)
snap, newest = ops.cards_to_repair(col, cfg, None)[-1], col.db.scalar("select max(id) from revlog")
check(not ops.catch_up(col, cfg, newest - 1) and not ops.missed_answers(col, [lapse, reset]), "answers with the script need nothing")
before = {c: col.get_card(c).custom_data for c in (lapse, reset)}
time.sleep(0.01)
col._backend.grade_now(card_ids=[lapse], rating=0)
name = col.undo_status().undo
check(col.get_card(lapse).custom_data == before[lapse], "Anki's Grade Now doesn't run the script")
check(ops.cards_to_repair(col, cfg, snap)[0] == [lapse], "also seen by the look on returning to the deck list")
check(ops.catch_up(col, cfg, newest), "noticed")
state = history.replay(fsrs7, params, ops._histories_for(col, [lapse])[lapse])
check(all(abs(a / b - 1) < 1e-3 for a, b in zip(ops.card_state(col.get_card(lapse))[0], state)) and state[0] < 10, f"the lapse counts {state}")
check(col.undo_status().undo == name and not ops.catch_up(col, cfg, newest), "one undo step, once")
col.undo()
check(col.get_card(lapse).custom_data == before[lapse] and col.db.scalar("select max(id) from revlog") == newest, "undone together")
col.sched.schedule_cards_as_new([reset])
col.sched.set_due_date([reset], "0")
check(col.get_card(reset).custom_data == before[reset] and ops.catch_up(col, cfg, newest), "Forget, then Set due date")
check(ops.card_state(col.get_card(reset)) is None, "what was known before Forget is gone")
first = add_card(col, 1, "graded at once")
snap, newest = ops.cards_to_repair(col, cfg, None)[-1], col.db.scalar("select max(id) from revlog")
time.sleep(0.01)
col._backend.grade_now(card_ids=[first], rating=2)
check(col.get_card(first).type != 0 and ops.card_state(col.get_card(first)) is None, "a new card has no state after Grade Now")
check(ops.catch_up(col, cfg, newest) and same(ops.card_state(col.get_card(first))[0], fsrs7.init_state(params, 3)), "it gets one at once")
print("answers without the script OK")

# ------------------------------------------------------------------ cards whose history doesn't start with learning
def repaired(col, snap, thorough=True):
    cards, outdated, new = ops.cards_to_repair(col, ops.get_config(col), snap, thorough)
    return ops.restore_states(col, ops.get_config(col), cards, outdated).count, new


for retention in (0.75, 0.95):
    col = new_col()
    col.set_config("fsrs", True)
    ops.save_settings(col, dict(ops.DEFAULT_CONFIG, fuzz=False, retention=retention))
    given, twice = add_card(col, 1, "a date by hand while new"), add_card(col, 1, "answered on two devices")
    col.sched.set_due_date([given, twice], "0")
    snap = ops.cards_to_repair(col, ops.get_config(col), None)[-1]
    for c in (given, twice):
        answer(col, c, CardAnswer.EASY)
    mine = ops.card_state(col.get_card(given))
    hist = ops._histories_for(col, [given])[given]
    check(not hist["complete"], "the log doesn't say how it was learned")
    check(retention > 0.9 or not same(mine[0], history.replay(fsrs7, params, hist), 0.2), "the log alone gives something else")
    count, snap = repaired(col, snap)
    check(count == 0 and ops.card_state(col.get_card(given)) == mine, "what FSRS-7 calculated at the answer stays")
    check(repaired(col, None)[0] == 0, "also when every card is looked at")
    out = ops.rebuild_states(col, ops.get_config(col), reschedule=True)
    check(ops.card_state(col.get_card(given)) == mine, "also when cards are moved")
    check(retention > 0.9 or out.moved == 0, f"and they are on their dates already: {out}")  # (1, 2 and 3 days for Hard, Good, Easy are kept apart)
    check(not ops.check_collection(col).problems, "and is right for “Check my cards”")
    # an answer from another device arrives, older than the one made here: this state doesn't know it
    last = col.db.scalar("select max(id) from revlog where cid = ?", twice)
    col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)", last - 5 * 60_000, twice, -1, 1, 1, 0, 500, 5000, 1)
    check(repaired(col, None)[0] == 1 and same(ops.card_state(col.get_card(twice))[0], history.replay(
        fsrs7, params, ops._histories_for(col, [twice])[twice])), "then the log knows more")
    # other parameters: from the log, as there is no other way
    other = [round(x * 1.02, 4) for x in params]
    ops.save_settings(col, dict(ops.get_config(col), params=other))
    count, snap = repaired(col, snap, thorough=False)
    check(count == 2 and same(ops.card_state(col.get_card(given))[0], history.replay(fsrs7, other, hist)), "new parameters count for them too")
print("cards with an incomplete history keep their state OK")

# ------------------------------------------------------------------ own steps of days: Hard waits longer than the step
for steps, days in (([1440.0, 10080.0], 4), ([1440.0, 20160.0], 7.5)):
    col = new_col()
    col.set_config("fsrs", True)
    ops.save_settings(col, dict(ops.DEFAULT_CONFIG, fsrsLearningSteps=False))
    preset = col.decks.config_dict_for_deck_id(1)
    preset["new"]["delays"] = steps
    col.decks.update_config(preset)
    cid = add_card(col, 1, "Hard on the first step")
    c = answer(col, cid, CardAnswer.HARD)
    check(c.queue == 3 and c.due - col.sched.today >= int(days), f"Hard: between the steps {c.due - col.sched.today}")
    wait(col, cid, days * 86400)
    check(same(after_good(col, cid), fsrs7.step(params, ops.card_state(col.get_card(cid))[0], days, 3)), "its state still counts")
print("steps of days OK")

# ------------------------------------------------------------------ dates set by hand, little room in customData
hand, moved, new = [review_card(col, answers=((60, 3), (40, 3), (10, 3)), ivl=30) for _ in range(3)]
col.sched.set_due_date([hand, moved], "10")
rid = int(time.time() * 1000) + 5000
for i, (c, kind, factor) in enumerate(((hand, 3, 0), (moved, 1, 2500), (new, 3, 0))):
    col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)", rid + i, c, -1, 3, 30, 30, factor, 5000, kind)
check(ops.dates_set_by_hand(col) >= {hand} and not ops.dates_set_by_hand(col) & {moved, new}, "studied ahead without rescheduling: the date by hand stays")
card = col.get_card(new)
full = 100 - len('{"n":"","s7":12.346,"f7":123.46,"d7":4.5679,"t7":1798108591}')  # with 5 digits
for more, digits in ((0, 5), (1, 4), (3, 4), (4, 3), (5, 3)):
    note = "x" * (full + more)
    card.custom_data = json.dumps({"n": note, "s7": 1.0, "f7": 2.0, "d7": 3.0, "t7": 5}, separators=(",", ":"))
    check(ops._store_state(card, (12.3456789, 123.456789, 4.56789), 1798108591000) == "changed", f"room for {more} more")
    check(ops.card_state(card)[0] == tuple(float(f"{x:.{digits}g}") for x in (12.3456789, 123.456789, 4.56789)), f"{digits} digits: {card.custom_data}")
    check(len(card.custom_data) <= 100 and ops._store_state(card, (12.3456789, 123.456789, 4.56789), 1798108591000) == "same", "fits")
card.custom_data = json.dumps({"n": "x" * 60, "s7": 1.0, "f7": 2.0, "d7": 3.0, "t7": 5}, separators=(",", ":"))
check(ops._store_state(card, (12.3456789, 123.456789, 4.56789), 1798108591000) == "dropped" and json.loads(card.custom_data) == {"n": "x" * 60},
      "no room: no state instead of an old one")
check(ops._store_state(card, (12.3456789, 123.456789, 4.56789), 1798108591000) == "full", "and nothing more to do")
print("dates by hand, little room OK")

# ------------------------------------------------------------------ check my cards before FSRS-7 was ever switched on
col = new_col()
review_card(col)
out = ops.check_collection(col)
check(not out.enabled and not out.problems and out.missing == 1, f"off, nothing wrong {out}")
ops.save_settings(col, ops.get_config(col))
col.set_config("cardStateCustomizer", "")
check("doesn't match the settings" in ops.check_collection(col).problems[0], "but a script taken out later is noticed")

# ------------------------------------------------------------------ renamed decks, per-deck limits
col = new_col()
col.set_config("fsrs", True)
did, sub, other = col.decks.id("Exam"), col.decks.id("Exam::Part"), col.decks.id("Other")
ops.save_settings(col, dict(ops.DEFAULT_CONFIG, fuzz=False, decks=[{"deck": "Exam", "maxInterval": 7}]))
check(ops.get_config(col)["decks"][0]["id"] == did, "rule tied to the deck's id")
script = col.get_config("cardStateCustomizer")
check('"decks": [{"deck": "Exam", "maxInterval": 7}]' in script, "script gets the rule, without the id")
for deck, most in ((did, 7), (sub, 7), (other, None)):
    cid = add_card(col, deck, f"limit {deck}")
    ivl = answer(col, cid, CardAnswer.EASY).ivl
    check(ivl == most if most else ivl > 30, f"per-deck maximum interval: {ivl}")
    check(ops.card_fsrs7_interval(col, col.get_card(cid)) == most or not most, "same limit for FSRS Helper")
col.decks.rename(did, "Finals")
cfg = ops.get_config(col)
check(ops.link_decks(col, cfg) and cfg["decks"][0]["deck"] == "Finals" and not ops.link_decks(col, cfg), "rename followed")
# a listed deck gets the name of another listed one that was deleted: its own settings count
for order in (1, -1):
    kept, gone = col.decks.id("Japanese 2"), col.decks.id("Japanese")
    two = dict(ops.DEFAULT_CONFIG, decks=[{"deck": "Japanese", "id": gone, "retention": 0.95}, {"deck": "Japanese 2", "id": kept, "retention": 0.8}][::order])
    col.decks.remove([gone])
    check(not ops.link_decks(col, two) and len(two["decks"]) == 2, "deleted: nothing yet")
    col.decks.rename(col.decks.get(kept), "Japanese")
    check(ops.link_decks(col, two) and two["decks"] == [{"deck": "Japanese", "id": kept, "retention": 0.8}] and not ops.validate(two) and not ops.link_decks(col, two), f"one rule {two}")
    col.decks.remove([kept])
    again = col.decks.id("Japanese")
    check(ops.link_decks(col, two) and two["decks"][0]["id"] == again, "made again: its settings are back")
    col.decks.remove([again])
ops.save_settings(col, cfg)
check(answer(col, add_card(col, sub, "renamed"), CardAnswer.EASY).ivl == 7, "limit applies after the rename")
print("deck rules follow renames, per-deck maximum interval OK")

# ------------------------------------------------------------------ switching off, newer versions
script = col.get_config("cardStateCustomizer")
col.set_config("cardStateCustomizer", script + "// mine")
ops.save_settings(col, dict(ops.get_config(col), enabled=False))
check(col.get_config("cardStateCustomizer") == "// mine", "switching off in the settings stops the script")
ops.save_settings(col, dict(ops.get_config(col), enabled=True))
check(col.get_config("cardStateCustomizer") == script + "// mine" and not ops.newer_elsewhere(col), "and on again")
line = ops.VERSION_LINE + str(ops.SCRIPT_VERSION)
check(script.count(line) == 1, "the script carries its version")
col.set_config("cardStateCustomizer", script.replace(line, ops.VERSION_LINE + str(ops.SCRIPT_VERSION + 1)))
check(ops.newer_elsewhere(col), "a newer script is recognised")
ops.pause(col)
check(not ops.newer_elsewhere(col) and not ops.installed_in_collection(col), "pausing works with it")
for key in ("scriptVersion", "schemaVersion"):  # paused by a newer version: only the settings tell
    col.set_config(ops.CONFIG_KEY, dict(ops.get_config(col), **{key: 99}))
    check(ops.newer_elsewhere(col), f"newer {key} recognised")
    col.set_config(ops.CONFIG_KEY, dict(ops.get_config(col), **{key: 1}))
print("switching off, newer versions OK")

# ------------------------------------------------------------------ "Ignore cards reviewed before"
col = new_col()
col.set_config("fsrs", True)
plain, dated = 1, col.decks.id("Dated")
conf = col.decks.get_config(col.decks.add_config_returning_id("dated"))
cutoff_days = 100
conf["ignoreRevlogsBeforeDate"] = time.strftime("%Y-%m-%d", time.gmtime(time.time() - cutoff_days * 86400))
col.decks.update_config(conf)
deck = col.decks.get(dated)
deck["conf"] = conf["id"]
col.decks.save(deck)
rng, kinds = random.Random(4), collections.Counter()
for case in range(150):
    # answers around the date; now and then a reset, a manual entry, cramming or relearning
    times = sorted((rng.uniform(1, 200) for _ in range(rng.randint(1, 8))), reverse=True)
    learned = rng.random() < 0.8
    rows, answers = [], []
    for k, t in enumerate(times):
        kind, factor, rating = rng.choice([(1, 2500)] * 6 + [(0, 0)] * (2 if learned else 0) + [(2, 2500), (3, 2500), (3, 0), (4, 0), (4, 2500)]) + (rng.randint(1, 4),)
        if k == 0 and learned:
            kind, factor = 0, 0
        rows.append((kind, factor))
        answers.append((t, 0 if kind == 4 else rating))
    a = review_card(col, dated, answers, ivl=rng.choice([1, 9, 40]), rows=rows)
    mine = ops._histories_for(col, [a]).get(a)
    anki = col.compute_memory_state(a)
    check((mine is None) == (anki.stability is None), f"case {case}: usable history {mine} {anki}")
    if mine is None:
        kinds["none"] += 1
        continue
    # Anki must get the same memory from only the rows we selected, without the date
    keep = {rid for rid, _ in mine["revs"]}
    b = add_card(col, plain, f"copy {case}")
    for r in col.db.all("select * from revlog where cid = ? order by id", a):
        if r[0] in keep:
            rid = r[0] + 1
            while col.db.scalar("select 1 from revlog where id = ?", rid):
                rid += 1
            r = [rid, b, *r[2:]]
            if not mine["complete"] and r[8] == 0:
                r[8] = 1  # a learning entry would make the copy's history complete
            col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)", *r)
    c, src = col.get_card(b), col.get_card(a)
    c.type, c.queue, c.ivl, c.due, c.factor = 2, 2, src.ivl, src.due, src.factor
    col.update_card(c)
    copy = col.compute_memory_state(b)
    check(abs(copy.stability - anki.stability) < 1e-3 * anki.stability, f"case {case}: same reviews as Anki {rows} {answers}")
    kinds["complete" if mine["complete"] else "from the date"] += 1
check(min(kinds.values()) > 10, f"all kinds of history covered: {kinds}")
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
ops.restore_states(col, ops.get_config(col), ops.all_state_cids(col))
snap = ops.cards_to_repair(col, ops.get_config(col), None)[-1]
conf["ignoreRevlogsBeforeDate"] = ""
col.decks.update_config(conf)
skip = ops.missing_state_cids(col)
edited, _, snap = ops.cards_to_repair(col, ops.get_config(col), snap, skip=skip)
check(set(edited) == set(col.db.list("select id from cards where did = ? and type != 0", dated)), "changing the date updates that deck's cards")
check(not ops.cards_to_repair(col, ops.get_config(col), snap, skip=skip)[0], "once")
conf["sm2Retention"] = 0.8
col.decks.update_config(conf)
edited, _, snap = ops.cards_to_repair(col, ops.get_config(col), snap, skip=skip)
check(set(edited) == set(col.db.list("select id from cards where did = ? and type != 0", dated)), "and so does “Historical retention”")
check(not ops.cards_to_repair(col, ops.get_config(col), snap, skip=skip)[0], "once")
print(f"“Ignore cards reviewed before” like Anki OK {dict(kinds)}")

print(f"E2E OK ({ok_count} checks)")
