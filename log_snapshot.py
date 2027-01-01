"""Remembers what each card's review log looked like, to notice later which cards'
history was edited. Kept on this computer, not synced (no Anki imports here).

Every review log row has a checksum, and a card's checksum is the sum over its
rows, so new rows can be added without reading the whole log again.
"""
import array
import json
import os

# of one revlog row, in SQL; the fields that matter for a card's history
ROW = "((id % 1000003) * (1 + ease + 8 * type + 64 * (factor = 0)) + ivl)"
RECENT = 2000  # latest rows kept one by one, to recognise an undone answer


class Snapshot:
    def __init__(self, upto=0, total=0, cards=None, recent=None, ignore=None, params=None):
        self.upto = upto            # newest row id seen
        self.total = total          # checksum of all rows up to it
        self.cards = cards or {}    # card id -> checksum
        self.recent = recent or {}  # row id -> (card id, checksum)
        self.ignore = ignore or {}  # deck id -> "ignore cards reviewed before" (ms)
        self.params = params        # card id -> id of the parameters its state is made with
        self.answered = set()       # cards answered since their state was last compared
        self.arrived = set()        # of those, by sync or import since the last look (not saved)
        self.marked = False         # ops.dated_before_marks has been done
        self.sync = None            # [usn, scm] of the collection at that time

    def save(self, path):
        params = self.params or {}
        kinds = sorted(set(params.values()))
        index = {kind: i for i, kind in enumerate(kinds)}
        head = {"format": 2, "upto": self.upto, "total": self.total, "n": len(self.cards), "kinds": kinds,
                "recent": [[r, c, s] for r, (c, s) in self.recent.items()],
                "ignore": [[d, ms] for d, ms in self.ignore.items()], "answered": sorted(self.answered),
                "sync": self.sync, "marked": self.marked}
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "wb") as f:
            f.write(json.dumps(head).encode() + b"\n")
            f.write(array.array("q", self.cards.keys()).tobytes())
            f.write(array.array("q", self.cards.values()).tobytes())
            f.write(array.array("q", params.keys()).tobytes())
            f.write(array.array("q", (index[kind] for kind in params.values())).tobytes())
        os.replace(path + ".tmp", path)

    @classmethod
    def load(cls, path):
        """The saved snapshot, or None if there is none or it can't be read."""
        try:
            with open(path, "rb") as f:
                head = json.loads(f.readline())
                body = array.array("q")
                body.frombytes(f.read())
            n = head["n"]
            m = len(body) // 2 - n
            if head["format"] != 2 or m < 0 or len(body) != 2 * (n + m):
                return None
            kinds, rest = head["kinds"], body[2 * n:]
            out = cls(head["upto"], head["total"], dict(zip(body[:n], body[n:2 * n])),
                      {r: (c, s) for r, c, s in head["recent"]}, dict(head["ignore"]),
                      {c: kinds[i] for c, i in zip(rest[:m], rest[m:])})
            out.answered, out.sync = set(head["answered"]), head["sync"]
            out.marked = head.get("marked", False)  # (not in files of older versions)
            return out
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            return None


def _recent(db, upto):
    return {r: (c, s) for r, c, s in db.all(
        f"select id, cid, {ROW} from revlog where id <= ? order by id desc limit {RECENT}", upto)}


def take(db):
    """Snapshot of the review log as it is now."""
    upto = db.scalar("select max(id) from revlog") or 0
    cards = dict(db.all(f"select cid, sum({ROW}) from revlog where id <= ? group by cid", upto))
    return Snapshot(upto, sum(cards.values()), cards, _recent(db, upto))


def compare(db, old):
    """(cards whose existing history changed: {card id: "edited" or "undone"}, new snapshot).

    New answers aren't edits, also when they arrive by sync with an older time.
    "undone": only the card's latest answers were taken back."""
    changed = {}
    cards = dict(old.cards)
    now_total = db.scalar(f"select coalesce(sum({ROW}), 0) from revlog where id <= ?", old.upto)
    if now_total != old.total:
        now = dict(db.all(f"select cid, sum({ROW}) from revlog where id <= ? group by cid", old.upto))
        differ = [c for c in now.keys() | cards.keys() if now.get(c, 0) != cards.get(c, 0)]
        gone, still = {}, set()
        if old.recent:
            still = set(db.list("select id from revlog where id between ? and ?", min(old.recent), old.upto))
            for r, (c, s) in old.recent.items():
                if r not in still:
                    first, lost = gone.get(c, (r, 0))
                    gone[c] = min(first, r), lost + s
        for c in differ:
            before = cards.get(c, 0)
            first, lost = gone.get(c, (0, 0))
            if first and before - now.get(c, 0) == lost and not db.scalar(
                    "select 1 from revlog where cid = ? and id between ? and ? limit 1", c, first, old.upto):
                changed[c] = "undone"
                continue
            total, appended = 0, before == 0
            for s in db.list(f"select {ROW} from revlog where cid = ? and id <= ? order by id", c, old.upto):
                total += s
                if total == before:
                    appended = True
                    break
            if not appended:
                changed[c] = "edited"
        # a row added in between: an answer that arrived by sync
        answered = {c for c in differ if c not in changed}
        cards = now
    else:
        answered = set()
    new_rows = db.all(f"select id, cid, {ROW} from revlog where id > ? order by id", old.upto)
    for _, c, s in new_rows:
        cards[c] = cards.get(c, 0) + s
    upto = new_rows[-1][0] if new_rows else old.upto
    total = now_total + sum(s for _, _, s in new_rows)
    new = Snapshot(upto, total, cards, _recent(db, upto), old.ignore, old.params)
    new.sync, new.marked = old.sync, old.marked
    added = {c for _, c, _ in new_rows}
    new.arrived = answered if old.cards else answered | added  # (nothing was there before)
    new.answered = old.answered | answered | added
    return changed, new
