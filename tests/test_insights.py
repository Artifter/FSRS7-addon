"""The Insights tab, the memory of a card and the graph on the main screen, each counted again
in another way. Usage: python tests/test_insights.py ADDON"""
import math
import os
import random
import re
import sys
import tempfile
import time
import types
import xml.dom.minidom

ADDON = os.path.abspath(sys.argv[1])
pkg = types.ModuleType("fsrs7_sync")
pkg.__path__ = [ADDON]
sys.modules["fsrs7_sync"] = pkg

from anki.collection import Collection  # noqa: E402
from fsrs7_sync import collection_ops as ops, fsrs7, history, insights, main_screen, optimizer  # noqa: E402

rng, checks, D = random.Random(7), 0, ops.DEFAULT_CONFIG["params"]


def check(cond, *what):
    global checks
    checks += 1
    assert cond, what


def near(a, b, far=1e-9):
    return abs(a - b) <= far * max(1, abs(a), abs(b))


# ------------------------------------------------------------------ the two parts of a memory
for _ in range(300):
    w = optimizer.clip([x * rng.uniform(0.7, 1.3) for x in D])
    st = (math.exp(rng.uniform(-5, 7)), math.exp(rng.uniform(-5, 6)), rng.uniform(1, 10))
    t = math.exp(rng.uniform(-9, 6))
    long, short = fsrs7.alone(w, t, st)
    a, b = w[27] * st[1] ** -w[29], w[28] * st[0] ** w[30] * math.exp((st[2] - 5) * (w[31] - 0.5))
    check(near((a * short + b * long) / (a + b) * (1 - 2e-5) + 1e-5, fsrs7.retrievability(w, t, st)), w, st, t)
    for days, part in zip(fsrs7.apart(w, st), (0, 1)):
        if 1e-6 < days < fsrs7.S_MAX:
            check(near(fsrs7.alone(w, days, st)[part], 0.9, 1e-6), "as the two stabilities on the card's label")
    check(fsrs7.alone(w, 0, st) == (1, 1) and 0 < short < 1 and 0 < long < 1)

# ------------------------------------------------------------------ texts
for field, text in {
    "{{c1::aorta}} and {{c2::vein::a vessel}}": "aorta and vein", "{{c1::a {{c2::b::hint}} c}} d": "a b c d", "{{c1,2::both}}": "both",
    "x < 5 and y > 3": "x < 5 and y > 3", "  a \n\n b\t": "a b", "": "(no text)", "[sound:x.mp3]": "(no text)", 42: "42", "a :: b": "a :: b", "{{c1::3::4::hint}}": None,
    "{{c1::x": "{{c1::x", "ą ł 漢字": "ą ł 漢字",
}.items():
    got = insights.card_text(field)
    check(got == text if text else got and "{{" not in got, field, got)
check(len(insights.card_text("a" * 5000)) == 201)


# ------------------------------------------------------------------ a collection
def collection(cards=80, seed=0):
    rng.seed(seed)
    col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
    now, used = time.time(), set()
    for i in range(cards):
        n = col.new_note(col.models.by_name("Basic"))
        n["Front"] = f"card {i} <b>&amp;</b>"
        col.add_note(n, col.decks.id(rng.choice(["A", "A::B", "<i>C</i>"])))
        c, t = n.cards()[0], now - rng.choice([rng.uniform(0, 2), rng.uniform(0, 45), rng.uniform(20, 200)]) * 86400
        for k in range(rng.choice([0, 1, 3, 12, 25])):
            rid = int(t * 1000)
            while rid in used:
                rid += 1
            used.add(rid)
            kind = rng.choice([0, 1, 1, 2, 3]) if k else 0
            ease = rng.choice([1, 1, 2, 3, 3, 4])
            if k and rng.random() < 0.05:
                ease, kind = 0, rng.choice([4, 5])  # set by hand, rescheduled
            col.db.execute("insert into revlog values (?,?,-1,?,5,1,2500,?,?)", rid, c.id, ease, rng.randint(300, 60000), kind)
            t += rng.choice([rng.uniform(20, 40000), rng.uniform(0.5, 9) * 86400])
            if t > now:
                break
            c.type, c.queue, c.ivl = 2, 2, rng.randint(1, 90)
        if c.type:
            c.due = col.sched.today + rng.randint(-10, 60)
            if rng.random() < 0.15:
                c.queue = -1
            elif rng.random() < 0.3:
                c.type, c.queue, c.due = 3, 1, int(now + rng.uniform(-3000, 90000))
        col.update_card(c)
    gone = col.db.list("select id from cards order by random() limit 3")
    col.db.execute(f"delete from cards where id in {tuple(gone)}")  # their answers stay in the log
    return col


listed = 0
for seed in range(6):
    col = collection(130, seed)
    mod, cutoff = col.db.scalar("select mod from col"), col.sched.day_cutoff
    log = col.db.all("select id, cid, ease, time from revlog where ease > 0 order by id")
    r = insights.costly(col)
    start = cutoff - 30 * 86400

    def day(ms):
        return time.strftime("%Y-%m-%d", time.localtime((ms / 1000) - (cutoff - 86400 - time.mktime(time.localtime(cutoff - 86400)[:3] + (0, 0, 0, 0, 0, -1)))))

    slow = {}
    for cid, queue in col.db.all("select id, queue from cards"):
        mine = [q for q in log if q[1] == cid]
        recent = [q for q in mine if q[0] / 1000 >= start]
        again = [q for q in recent if q[2] == 1 and day(q[0]) != day(mine[0][0])]
        if len(again) >= 2 and queue != -1:
            slow[cid] = (sum(q[3] for q in recent) / 1000, len(recent), len(again))
    best = sorted(slow, key=lambda cid: -slow[cid][0])[:20]
    check([x.id for x in r.cards] == best, seed, len(best))
    listed += len(best)
    for x in r.cards:
        check(near(x.seconds, slow[x.id][0]) and (x.answers, x.forgotten) == slow[x.id][1:], x, slow[x.id])
        check(x.text.endswith("&") and x.text.startswith("card") and x.deck in ("A", "A::B", "<i>C</i>"), x)
    check(near(r.total, sum(q[3] for q in log if q[0] / 1000 >= start) / 1000) and near(r.seconds, sum(slow[c][0] for c in best)))

    here = dict(col.db.all("select id, type from cards"))
    order = []
    for q in reversed(log):
        if here.get(q[1]) and q[1] not in order:
            order.append(q[1])
    check([cid for cid, _ in insights.recent(col)] == order[:30], "answered last")

    # ---- the memory of every card
    own = optimizer.clip([x * 1.2 for x in D])
    cfg = dict(ops.DEFAULT_CONFIG, retention=0.87, decks=[{"deck": "A", "params": own, "retention": 0.93}])
    ops.save_settings(col, cfg)
    ops.rebuild_states(col, cfg)
    col.db.execute("update col set mod = ?", mod)
    every, now = ops.read_histories(col), time.time()
    for cid, kind in here.items():
        check(ops.read_histories(col, cid).get(cid) == every.get(cid), "one card's history is the same as among all")
        m = insights.memory(col, cid, cfg, now)
        if not kind or cid not in every:
            check(m is None)
            continue
        card, h = col.get_card(cid), every[cid]
        deck = col.decks.name(card.did)
        w = own if deck.startswith("A") else D
        check(m.retention == (0.93 if deck.startswith("A") else 0.87))
        info = ops.card_fsrs7_info(col, card, cfg)
        check(abs(info["retrievability"] - m.chance) < 2e-3, "as the card info", info, m.chance)
        check(m.answers == len(h["revs"]) and m.shown == min(10, m.answers) == len(m.gaps) and len(m.x) == m.shown * 25)
        check(m.x == sorted(m.x) and m.x[0] == 0 and m.x[-1] == m.shown and all(b >= a - 1e-3 for a, b in zip(m.at, m.at[1:])))
        for i in range(m.shown):
            k = m.answers - m.shown + i  # the answer this part follows
            state = history.replay(fsrs7, w, dict(h, revs=h["revs"][:k + 1]))
            t = h["revs"][k][0] / 1000
            until = h["revs"][k + 1][0] / 1000 if k + 1 < m.answers else max(now, m.due, t + 60)
            check(near(m.gaps[i], until - t, 1e-6), m.gaps[i], until - t)
            for j in (0, 7, 24):
                q = i * 25 + j
                check(near(m.at[q], t + (until - t) * (j / 24) ** 2), "time")
                check(near(m.whole[q], fsrs7.retrievability(w, (m.at[q] - t) / 86400, state), 1e-6))
            check(m.whole[i * 25] > 0.9999 and all(a >= b for line in (m.whole, m.long, m.short) for a, b in zip(line[i * 25:], line[i * 25 + 1:i * 25 + 25])))
        check(m.shown - 1 <= m.now_x <= m.shown and m.suspended == (card.queue == -1))
        at_now = m.at[-25] + (m.now_x - (m.shown - 1)) * m.gaps[-1]
        check(abs(at_now - now) < 1 or m.now_x == m.shown, "now is in the right place")
        check(near(m.due, card.due if card.queue == 1 or card.type == 3 and card.due > 1e9 else cutoff + (card.due - col.sched.today - 1) * 86400))
    check(insights.memory(col, 12345, cfg) is None, "a deleted card")

    # ---- today on the main screen
    for ahead in (0, 1000, 20000, 70000):
        now = time.time() + ahead
        times = [q for q in sorted(col.db.list("select due from cards where queue = 1")) if int(now) < q < cutoff]
        check(main_screen.coming_back(col, now) == times)
        check(bool(main_screen.html(col, now)) == bool(times))
    check(col.db.scalar("select mod from col") == mod, "it only reads")
    col.close()

check(listed > 25, listed)

# a card in a filtered deck is due when its own deck says so
col = collection(30, 99)
cid = col.db.scalar("select id from cards where queue = 2 and did = (select id from decks where name = 'A')") or col.db.scalar("select id from cards where queue = 2")
c = col.get_card(cid)
home, due = c.did, c.due
f = col.decks.new_filtered("F")
c.odid, c.odue, c.did, c.due = home, due, f, -100000
col.update_card(c)
m = insights.memory(col, cid, dict(ops.DEFAULT_CONFIG, decks=[{"deck": col.decks.name(home), "retention": 0.8}]))
check(m.due == col.sched.day_cutoff + (due - col.sched.today - 1) * 86400 and m.retention == 0.8, "filtered deck")
col.sched.schedule_cards_as_new([cid])
check(insights.memory(col, cid, ops.DEFAULT_CONFIG) is None, "forgotten with Forget")
empty = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
r = insights.costly(empty)
check(r.cards == [] and r.total == 0 and insights.recent(empty) == [] and main_screen.html(empty) == "", "nothing yet")

# ------------------------------------------------------------------ the graph on the main screen
for zone in ("UTC", "Europe/Warsaw", "Asia/Kolkata", "America/St_Johns", "Pacific/Chatham"):
    os.environ["TZ"] = zone
    time.tzset()
    for _ in range(80):
        now = 1_790_000_000 + rng.uniform(0, 3e7)
        n = rng.choice([1, 2, 3, 10, 60, 700])
        far = rng.choice([50, 1000, 9000, 80000])
        times = sorted(int(now + 1 + rng.uniform(0, far)) for _ in range(n))
        text = main_screen.sentence(times)
        check(re.match(r"[\d,]+ cards? comes? back|[\d,]+ cards come back", text) and int(text.split()[0].replace(",", "")) == n, text)

        def by(clock):  # how many are back at the next time the clock says this
            t = math.ceil(times[0] / 60) * 60
            while time.strftime("%H:%M", time.localtime(t)) != clock:
                t += 60
            return sum(q <= t for q in times)

        for number, clock in re.findall(r"([\d,]+) by (\d\d:\d\d)", text):
            check(by(clock) == int(number.replace(",", "")) and n / 2 <= by(clock) < n, text)
        for clock in re.findall(r"(?:all by|back at) (\d\d:\d\d)", text):
            check(by(clock) == n, text)
        for clock in re.findall(r"first at (\d\d:\d\d)", text):
            check(by(clock) >= 1, text)

        main_screen.coming_back = lambda col, now: times
        page = main_screen.html(None, now)
        dom = xml.dom.minidom.parseString(page)
        rects = [(float(q.getAttribute("x")), float(q.getAttribute("width")), q.getElementsByTagName("title")[0].firstChild.data) for q in dom.getElementsByTagName("rect")]
        check(1 <= len(rects) <= 49, len(rects), far)
        check(rects[0][0] == 0 and all(abs(a[0] + a[1] - b[0]) < 0.3 for a, b in zip(rects, rects[1:])), "no holes to point at")
        check(abs(sum(rects[-1][:2]) - (main_screen.WIDE - main_screen.RIGHT)) < 0.3, rects[-1])
        for _, _, title in rects:
            clock, number = re.fullmatch(r"by (\d\d:\d\d): ([\d,]+) cards?", title).groups()
            number = int(number.replace(",", ""))
            check(number == 0 or by(clock) == number, title, times[:5])
            check(int(clock[3:]) % 5 == 0 or times[-1] - now <= 96 * 60, title)
        check(rects[-1][2].startswith("by") and f": {n:,} card" in rects[-1][2], "in the end all of them")
        marks = [(float(q.getAttribute("x")), q.firstChild.data) for q in dom.getElementsByTagName("text")]
        spots = sorted(x for x, name in marks if ":" in name)
        check(all(b - a > 38 for a, b in zip([0] + spots, spots)), "the times don't touch", marks)
print(f"INSIGHTS OK ({checks} checks)")
