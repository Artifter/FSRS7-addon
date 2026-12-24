"""The numbers of "My progress", counted again in the simplest possible way.

    python tests/test_knowledge.py ADDON_DIR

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
from f import collection_ops as ops, fsrs7, history, knowledge, optimizer  # noqa: E402

DAY, checks = 86400, 0


def check(cond, msg):
    global checks
    if not cond:
        raise AssertionError(msg)
    checks += 1


def near(a, b, msg):
    check(a == b or (None not in (a, b) and abs(a - b) <= 1e-9 * max(1, abs(b))), f"{msg}: {a} instead of {b}")


def collection(rng, cards, longest):
    """Random cards of every kind, answered during the last `longest` days."""
    path = os.path.join(tempfile.mkdtemp(), "c.anki2")
    col = Collection(path)
    col.db.execute("update col set crt = crt - 1000 * 86400")
    col.close()
    col = Collection(path)
    dids, used, now, cutoff = [col.decks.id(x) for x in ("A", "A::B", "C")], set(), time.time(), col.sched.day_cutoff
    for _ in range(cards):
        n = col.new_note(col.models.by_name("Basic"))
        n["Front"] = str(rng.random())
        col.add_note(n, rng.choice(dids))
        c = n.cards()[0]
        when = [rng.choice([rng.uniform(0, longest), rng.uniform(0, min(2, longest)), (now - cutoff) / DAY + rng.randint(1, 31) + rng.choice([-1e-5, 1e-5])])
                for _ in range(rng.randint(0, 9))]
        when = sorted((x for x in when if 0 <= x <= longest), reverse=True)
        whole = rng.random() < 0.8
        for i, ago in enumerate(when):
            rid = int((now - ago * DAY) * 1000)
            while rid in used:
                rid += 1
            used.add(rid)
            kind = rng.choice([1, 1, 1, 2, 3]) if i or not whole else 0
            ease, factor = rng.choice([1, 2, 3, 3, 3, 4]), rng.choice([0, 500, 2500])
            if rng.random() < 0.03:
                kind, ease = 4, 0  # Set due date, or a reset with factor 0
            col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)", rid, c.id, -1, ease, rng.choice([-600, 1, 7, 30]), 1, factor, 5000, kind)
        if when and rng.random() < 0.95:  # else: reset to new
            c.type, c.queue = rng.choice([(2, 2), (2, 2), (2, -1), (1, 1), (3, 1), (2, -2)])
            c.ivl, c.due = 10, int(now) if c.queue == 1 else col.sched.today
            col.update_card(c)
    gone = [c for c in col.find_cards("") if rng.random() < 0.05]
    col.remove_notes_by_card(gone)  # their answers stay in the log
    filtered = col.decks.new_filtered("F")
    some = [c for c in col.db.list("select id from cards where queue = 2") if rng.random() < 0.1]
    col.db.execute(f"update cards set odid = did, odue = due, did = ? where id in ({','.join(map(str, some)) or 0})", filtered)
    return col


def by_hand(col, cfg, now):
    """The same numbers without any shortcut: each state is replayed from the start."""
    cutoff, hists = col.sched.day_cutoff, ops.read_histories(col)
    cards = []
    for cid in col.db.list("select id from cards where type != 0"):
        card = col.get_card(cid)
        deck = ops.settings_for(cfg, col.decks.name(card.odid or card.did))
        if deck.covered and cid in hists:
            cards.append((deck.params, hists[cid]))

    def recall(w, h, at, before=False):
        revs = [r for r in h["revs"] if (r[0] / 1000 < at if before else r[0] / 1000 <= at)]
        return revs and fsrs7.retrievability(w, (at - revs[-1][0] / 1000) / DAY, history.replay(fsrs7, w, dict(h, revs=revs)))

    answers = {}
    for span in (1, 7, 30):
        start = cutoff - span * DAY
        found = [(recall(w, h, rid / 1000, before=True), rating) for w, h in cards for rid, rating in h["revs"][1:] if rid / 1000 > start]
        n = len(found)
        answers[span] = (n, sum(p for p, _ in found) / n, sum(r > 1 for _, r in found) / n,
                         math.sqrt(sum(p * (1 - p) for p, _ in found)) / n) if n else (0, None, None, None)
    new = [sum(h["complete"] == whole and h["revs"][0][0] / 1000 > cutoff - DAY for _, h in cards) for whole in (True, False)]

    def at_end(day):
        at = now if day == 0 else cutoff - day * DAY
        known = [x for x in (recall(w, h, at) for w, h in cards) if x != []]
        return sum(known), len(known)
    return len(cards), answers, new, at_end


rng = random.Random(5)
for round_ in range(12):
    longest = [400, 400, 100, 45, 12, 3, 1, 0.01][round_ % 8]
    col = collection(rng, 0 if round_ == 11 else rng.choice([3, 40, 150]), longest)
    own = optimizer.clip([round(x * rng.uniform(0.9, 1.1), 4) for x in ops.DEFAULT_CONFIG["params"]])
    rules = rng.choice([[], [{"deck": "A", "params": own}], [{"deck": "A::B", "params": own}, {"deck": "C"}]])
    cfg = dict(ops.DEFAULT_CONFIG, decks=rules, onlyListedDecks=bool(rules) and rng.random() < 0.5, enabled=rng.random() < 0.8)
    state, now = (col.mod, col.undo_status().last_step, col.db.all("select * from cards")), time.time()
    r = knowledge.progress(col, cfg, now=now)
    check(state == (col.mod, col.undo_status().last_step, col.db.all("select * from cards")), "it only reads")
    cards, answers, new, at_end = by_hand(col, cfg, now)
    check((r.cards, [r.new, r.unseen]) == (cards, new), f"cards, new: {(r.cards, r.new, r.unseen)} instead of {(cards, new)}")
    for span in answers:
        for what, a, b in zip(("answers", "expected", "remembered", "luck"), r.answers[span], answers[span]):
            near(a, b, f"round {round_}, {span} days, {what}")
    check(r.days[-1] == 0 and r.days == sorted(set(r.days), reverse=True) and len(r.days) <= 31, r.days)
    for day, known, studied in zip(r.days, r.known_then, r.cards_then):
        want = at_end(day)
        near(known, want[0], f"round {round_}: known {day} days ago")
        check(studied == want[1], f"round {round_}: studied {day} days ago: {studied} instead of {want[1]}")
    check(not cards or r.cards_then[-1] == cards and abs(r.known_then[-1] - r.known) < 1e-6 and r.cards_then[0], "the graph ends with now")
    if longest > 95 and cards > 100:
        check(r.days[0] == 90 and 30 in r.days, r.days)
    # the numbers the browser and "FSRS-7 card info" show for the same cards
    info = [ops.card_fsrs7_info(col, col.get_card(c), cfg) for c in col.db.list("select id from cards where type != 0")
            if ops.settings_for(cfg, col.decks.name(col.get_card(c).odid or col.get_card(c).did)).covered]
    check(abs(sum(i["retrievability"] for i in info if i) - r.known) < 1e-3 * max(1, r.known), "as FSRS-7 card info")
    if cards > 30:  # a big collection: the graph from a part of the cards, everything else from all
        knowledge.MAX_CARDS = cards // 3
        part = knowledge.progress(col, cfg, now=now)
        knowledge.MAX_CARDS = 20000
        check(part.sampled and not r.sampled and part.answers == r.answers and part.cards == cards, "all answers count")
        near(part.known, r.known, "all cards count")
        near(part.known_then[-1], r.known, "the graph ends with that number")
        check(part.cards_then[-1] == cards and all(a <= b + 1 for a, b in zip(part.known_then, part.cards_then)), "never more known than studied")
    try:
        knowledge.progress(col, cfg, lambda done, total: 1 / 0)
        check(not cards, "closing the window stops it")
    except ZeroDivisionError:
        pass
    col.close()

# a big collection of notes with two cards each, whose second one was started months later
path = os.path.join(tempfile.mkdtemp(), "c.anki2")
col = Collection(path)
now, model = time.time(), col.models.by_name("Basic (and reversed card)")
for i in range(300):
    n = col.new_note(model)
    n["Front"], n["Back"] = f"f{i}", f"b{i}"
    col.add_note(n, 1)
    for k, c in enumerate(n.cards()):
        for j, ago in enumerate((60, 50, 25) if k == 0 else (15, 10, 5)):
            col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)", int((now - ago * DAY) * 1000) + 10 * i + j,
                           c.id, -1, 3, 10, 1, 2500, 5000, 1 if j else 0)
        c.type, c.queue, c.ivl, c.due = 2, 2, 60, col.sched.today + 30
        col.update_card(c)
cfg = ops.get_config(col)
whole = knowledge.progress(col, cfg, now=now)
knowledge.MAX_CARDS = 300
part = knowledge.progress(col, cfg, now=now)
knowledge.MAX_CARDS = 20000
check(part.sampled and whole.cards == 600 and min(whole.cards_then) < 310, "two waves of cards")
for a, b in zip(part.cards_then + part.known_then, whole.cards_then + whole.known_then):
    check(abs(a - b) <= 60, f"a part of the cards shows about the same graph: {a} instead of {b}")
print(f"KNOWLEDGE OK ({checks} checks)")
