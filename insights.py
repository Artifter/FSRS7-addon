"""For the Insights tab and the card info: the cards that took the most time without
sticking, and how the memory of one card went (reads only)."""
import re
import time
from types import SimpleNamespace

from anki.errors import NotFoundError
from anki.utils import ids2str

from . import collection_ops as ops
from . import fsrs7, history

DAY = 86400
SPAN, AT_MOST, FORGOTTEN = 30, 20, 2  # days; cards in the list; times forgotten to get there
RECENT = 30  # cards to choose from
GAPS, POINTS = 10, 24  # answers in the graph of a card, points after each
RATINGS = {1: "Again", 2: "Hard", 3: "Good", 4: "Easy"}


def card_text(sort_field):
    """A note's sort field (Anki keeps it without HTML) as one line, with what is hidden in cloze deletions."""
    text = str(sort_field)
    for _ in range(3):  # they can be inside each other
        text = re.sub(r"\{\{c[\d,]+::((?:(?!\{\{c|\}\}|::).)*)(?:::(?:(?!\}\}).)*)?\}\}", r"\1", text, flags=re.S)
    text = " ".join(re.sub(r"\[sound:.*?\]", " ", text).split())
    return (text[:200] + "…" if len(text) > 200 else text) or "(no text)"


def _texts(col, cids):
    return {cid: (card_text(field), did) for cid, field, did in col.db.all(
        "select c.id, n.sfld, (case when c.odid then c.odid else c.did end) from cards c, notes n "
        f"where n.id = c.nid and c.id in {ids2str(cids)}")}


def costly(col):
    """The cards of the last SPAN days that were forgotten at least FORGOTTEN times on a later
    day than their first, the ones that took longest first. Suspended cards cost no more time.
    seconds: of these cards, total: of all reviews in that time."""
    cutoff = col.sched.day_cutoff

    def day(ms):
        return (ms / 1000 - cutoff) // DAY

    spent, total = {}, 0
    for rid, cid, ease, took in col.db.execute(
            "select id, cid, ease, time from revlog where id >= ? and ease > 0", int(cutoff - SPAN * DAY) * 1000):
        total += took
        found = spent.setdefault(cid, [0, 0, []])
        found[0] += took
        found[1] += 1
        if ease == 1:
            found[2].append(rid)
    often = [cid for cid, (_, _, again) in spent.items() if len(again) >= FORGOTTEN]
    first = dict(col.db.all(f"select cid, min(id) from revlog where ease > 0 and cid in {ids2str(often)} group by cid"))
    here = set(col.db.list(f"select id from cards where id in {ids2str(often)} and queue != {ops.QUEUE_SUSPENDED}"))
    rows = []
    for cid in here:
        took, answers, again = spent[cid]
        forgotten = sum(day(rid) > day(first[cid]) for rid in again)
        if forgotten >= FORGOTTEN:
            rows.append(SimpleNamespace(id=cid, seconds=took / 1000, answers=answers, forgotten=forgotten))
    rows = sorted(rows, key=lambda r: (-r.seconds, -r.forgotten, r.id))[:AT_MOST]
    texts = _texts(col, [r.id for r in rows])
    for r in rows:
        r.text, did = texts.get(r.id, ("(no text)", 1))
        r.deck = col.decks.name(did)
    return SimpleNamespace(cards=rows, seconds=sum(r.seconds for r in rows), total=total / 1000)


def recent(col):
    """[(card, its text)] for the cards answered last, the latest first."""
    order = list(dict.fromkeys(col.db.list(
        "select cid from revlog where ease > 0 and cid in (select id from cards where type != 0) order by id desc limit 1000")))[:RECENT]
    texts = _texts(col, order)
    return [(cid, texts[cid][0]) for cid in order if cid in texts]


def due_time(col, card):
    """When a card is due, in seconds: the time of a learning card, else the start of the day."""
    due = card.odue if card.odid and card.odue else card.due
    return due if due > 1_000_000_000 else col.sched.day_cutoff + (due - col.sched.today - 1) * DAY


def memory(col, cid, cfg, now=None):
    """The chance to remember a card after each of its last GAPS answers, until it is due or
    now. None for a card without answers.
    x: answer number + share of the time until the next one; at: that time in seconds;
    whole, long, short: the chance, and that of its two parts alone; wanted: the desired retention; gaps: seconds."""
    now = now or time.time()
    try:
        card = col.get_card(cid)
    except NotFoundError:
        return None
    h = ops.read_histories(col, cid).get(cid)
    if card.type == 0 or h is None:
        return None
    deck = ops.settings_for(cfg, col.decks.name(card.odid or card.did))
    w, revs, states = deck.params, h["revs"], []
    for i, (rid, rating) in enumerate(revs):
        state = fsrs7.step(w, states[-1][2], (rid - revs[i - 1][0]) / 1000 / DAY, rating) if i else history.replay(
            fsrs7, w, dict(h, revs=revs[:1]))
        states.append((rid / 1000, rating, state))
    due, last = due_time(col, card), states[-1]
    end = max(now, due, last[0] + 60)
    shown = states[-GAPS:]
    m = SimpleNamespace(x=[], at=[], after=[], whole=[], long=[], short=[], wanted=[], gaps=[], answers=len(revs), shown=len(shown),
                        due=due, now=now, suspended=card.queue == ops.QUEUE_SUSPENDED, retention=deck.retention)
    for i, (t, rating, state) in enumerate(shown):
        gap = (shown[i + 1][0] if i + 1 < len(shown) else end) - t
        m.gaps.append(gap)
        for k in range(POINTS + 1):
            part = (k / POINTS) ** 2  # the first moments matter most
            long, short = fsrs7.alone(w, gap * part / DAY, state)
            m.x.append(i + part)
            m.at.append(t + gap * part)
            m.after.append((t, RATINGS.get(rating, "an answer")))
            m.whole.append(fsrs7.retrievability(w, gap * part / DAY, state))
            m.long.append(long)
            m.short.append(short)
            m.wanted.append(ops.retention_for(deck, state))
    m.now_x = len(shown) - 1 + min(1, max(0, now - last[0]) / m.gaps[-1])
    m.chance = fsrs7.retrievability(w, max(0, now - last[0]) / DAY, last[2])
    m.when_due = fsrs7.retrievability(w, max(0, due - last[0]) / DAY, last[2])
    return m
