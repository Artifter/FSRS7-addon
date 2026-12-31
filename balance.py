"""Load balancing with Anki's own rules (rslib/src/scheduler/states/load_balancer.rs and
fsrs/rescheduler.rs), for FSRS-7's intervals.

Anki's balancer can't be called from outside, and the scheduling script can't see how many
cards are due. So the add-on counts them: for the card on the screen (`for_script`; the script
chooses the day, see fsrs7_glue.js), and for all cards that are moved at once (`Balancer`).
On a phone there is no add-on, and the script spreads cards out at random."""
import random
from collections import Counter
from datetime import datetime

DAYS = 99  # counted ahead for one card: 90 days and the spread around them
FARTHEST = 365  # longer intervals aren't balanced when cards are moved
DAY = 86400
MINIMUM = 0.0001  # weight of an easy day set to "Minimum"

# Cards with a day to come back on. New cards keep their position in `due`, learning cards a time.
HOME = "(case when odid then odid else did end)"
DUE = "(case when odid then odue else due end)"
SCHEDULED = "(type = 2 and queue != -1 or queue = 3)"


def is_on(col, cfg):
    """Like Anki: unless its load balancer is switched off, or dates aren't spread out at all."""
    return bool(cfg["fuzz"] and col.load_balancer_enabled)


def presets(col):
    """{deck: its preset}, without filtered decks."""
    return {d["id"]: int(d["conf"]) for d in col.decks.all() if "conf" in d}


def easy_days(preset):
    """How full Monday to Sunday may be: 1, 0.5 (Reduced) or MINIMUM."""
    found = preset.get("easyDaysPercentages") or []
    if len(found) != 7:
        return [1] * 7
    return [1 if x == 1 else MINIMUM if x == 0 else 0.5 for x in found]


def weekday(col):
    """Today's, as Anki sees it: the day that ends at the next cutoff. Monday is 0."""
    return (datetime.fromtimestamp(col.sched.day_cutoff).weekday() - 1) % 7


def for_script(col, card, seed):
    """What the script needs to balance this card: the cards due today and on each of the next
    days in decks with the same preset, its easy days, and the days with cards of the same note."""
    home, today = card.odid or card.did, col.sched.today
    of = presets(col)
    preset = of.get(home, 1)
    decks = ",".join(str(did) for did, p in of.items() if p == preset)
    counts = [0] * DAYS
    # (a query for each case, so that Anki's index on deck, queue and due is used)
    for due, n in col.db.all(
            f"select due, count() from cards where did in ({decks}) and queue in (2, 3, -2, -3) and due >= ? and due < ? "
            "and (type = 2 or queue = 3) and odid = 0 and id != ? group by due "
            f"union all select odue, count() from cards where odid in ({decks}) and odue >= ? and odue < ? "
            "and type = 2 and queue != -1 and id != ? group by odue",
            today, today + DAYS, card.id, today, today + DAYS, card.id):
        counts[due - today] += n
    options = col.decks.get_config(preset) or {}
    siblings = []
    if options.get("rev", {}).get("bury"):
        siblings = col.db.list(
            f"select distinct {DUE} - ? from cards where nid = ? and id != ? and {SCHEDULED} and {DUE} between ? and ?",
            today, card.nid, card.id, today, today + DAYS - 1)
    # the seed, the same one the script gets, tells it that this is about the card it schedules
    return {"seed": str(seed), "counts": counts, "easy": easy_days(options), "weekday": weekday(col),
            "siblings": siblings}


def weights(first, counts, percent):
    """How likely each day is, for the intervals from `first` on: rarely a busy day, and rather
    a bit early than late. `percent`: easy days for the same days."""
    total, share = sum(counts), sum(percent)
    out = []
    for i, (n, easy) in enumerate(zip(counts, percent)):
        if not n:
            out.append(1.0)
            continue
        if easy == 0.5:
            others = share - 0.5
            easy = MINIMUM if others <= 0 or n / 0.5 > (total - n) / others else 1
        out.append((1 / n) ** 2.15 * (1 / (first + i)) ** 3 * easy)
    return out


def pick(weight, x):
    """A place in the list, by weight; `x` is a random number from 0 to 1."""
    x *= sum(weight)
    for i, w in enumerate(weight):
        x -= w
        if x < 0:
            return i
    return len(weight) - 1


class Balancer:
    """Days for many cards at once. Reads the collection when it is made, not later."""

    def __init__(self, col):
        today, of = col.sched.today, presets(col)
        self.preset = lambda did: of.get(did, 1)
        self.due = {cid: (self.preset(did), max(0, due - today))
                    for cid, did, due in col.db.all(f"select id, {HOME}, {DUE} from cards where {SCHEDULED}")}
        self.done = Counter()  # answered today: part of today's work, like in Anki
        for did, n in col.db.all(
                f"select {HOME}, count(distinct r.cid) from revlog r join cards c on c.id = r.cid "
                "where r.id >= ? and r.ease > 0 group by 1", (col.sched.day_cutoff - DAY) * 1000):
            self.done[self.preset(did)] += n
        self.easy = {int(p["id"]): easy_days(p) for p in col.decks.all_config()}
        self.weekday = weekday(col)

    def place(self, cards):
        """{card: interval} for [(card, home deck, shortest, longest, days since its last answer)].
        They are counted only once they have their new day, so the result doesn't depend on the
        old days: moving the same cards again changes nothing."""
        moving, out, counts = {c[0] for c in cards}, {}, {}
        for p, n in self.done.items():
            counts.setdefault(p, Counter())[0] = n
        for cid, (p, day) in self.due.items():
            if cid not in moving:
                counts.setdefault(p, Counter())[day] += 1
        free = []
        for cid, did, shortest, longest, since in sorted(cards):
            count = counts.setdefault(self.preset(did), Counter())
            x = random.Random(cid).random()
            if longest < since or longest > FARTHEST or shortest == longest:  # overdue, far away, or no choice
                out[cid] = shortest + int(x * (longest - shortest + 1))
                count[max(0, out[cid] - since)] += 1
            else:
                free.append((cid, did, max(shortest, since), longest, since, x, count))
        for cid, did, first, longest, since, x, count in free:
            easy, days = self.easy.get(self.preset(did), [1] * 7), range(first - since, longest - since + 1)
            chosen = pick(weights(first, [count[d] for d in days], [easy[(self.weekday + d) % 7] for d in days]), x)
            out[cid] = first + chosen
            count[first + chosen - since] += 1
        return out
