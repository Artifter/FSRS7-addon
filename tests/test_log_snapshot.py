"""Which cards' review history changed? Random edits, undos, new and synced answers
on a review log, compared with a full copy of the log kept on the side.

    python tests/test_log_snapshot.py ADDON_DIR
"""
import os
import random
import sqlite3
import sys
import tempfile
import types

pkg = types.ModuleType("p")
pkg.__path__ = [sys.argv[1]]
sys.modules["p"] = pkg
from p import log_snapshot as ls  # noqa: E402


class DB:  # the parts of Anki's db object that are used
    def __init__(self):
        self.c = sqlite3.connect(":memory:")
        self.c.execute("create table revlog (id integer primary key, cid, usn, ease, ivl, lastIvl, factor, time, type)")

    def all(self, sql, *a): return [list(r) for r in self.c.execute(sql, a)]
    def list(self, sql, *a): return [r[0] for r in self.c.execute(sql, a)]
    def scalar(self, sql, *a): return (self.c.execute(sql, a).fetchone() or [None])[0]


def rows_by_card(db):
    out = {}
    for r in db.all("select id, cid, ease, type, ivl, factor = 0 from revlog order by id"):
        out.setdefault(r[1], []).append(tuple(r))
    return out


path = os.path.join(tempfile.mkdtemp(), "user_files", "h.bin")
totals = {"edited": 0, "undone": 0, "nothing": 0}
for seed in range(400):
    rng, db, now = random.Random(seed), DB(), 1_700_000_000_000

    def add(cid=None, at=None):
        global now
        now += rng.randint(1000, 10 ** 8)
        rid = at or now
        while db.scalar("select 1 from revlog where id = ?", rid):
            rid += 1
        db.c.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",
                     (rid, cid or rng.randint(1, 25), -1, rng.randint(0, 4), rng.choice([-600, 1, 9, 400]), 0,
                      rng.choice([0, 2500]), 5000, rng.randint(0, 5)))
        return rid

    for _ in range(rng.randint(0, 120)):
        add()
    snap = ls.take(db)
    for look in range(5):
        before = rows_by_card(db)
        expect = {}
        for _ in range(rng.randint(0, 3)):
            what, ids = rng.choice(["new", "new", "undo", "edit", "delete", "sync"]), db.list("select id from revlog order by id")
            if what == "new":
                add()
            elif what == "sync":  # an answer from another device, older than this computer's newest
                add(at=(ids[-1] if ids else now) - rng.randint(1, 10 ** 7))
            elif what == "undo" and ids:
                db.c.execute("delete from revlog where id = ?", (ids[-1],))
            elif what == "delete" and ids:
                db.c.execute("delete from revlog where id = ?", (rng.choice(ids),))
            elif what == "edit" and ids:
                db.c.execute("update revlog set ease = (ease + 1) % 5 where id = ?", (rng.choice(ids),))
        after = rows_by_card(db)
        for cid in before.keys() | after.keys():
            b, a = before.get(cid, []), after.get(cid, [])
            if a[:len(b)] == b:
                continue  # unchanged, or new answers at the end
            seen = [r for r in a if r[0] <= snap.upto]
            expect[cid] = "undone" if len(seen) < len(b) and b[:len(seen)] == seen else "edited"
        snap.params = {c: rng.choice("ab") for c in range(1, rng.randint(1, 25))}
        snap.answered, snap.sync = {rng.randint(1, 25)}, [seed, look]
        snap.arrived = set()  # isn't saved
        snap.save(path)
        old = ls.Snapshot.load(path)
        assert vars(old) == vars(snap), "saved and loaded unchanged"
        changed, snap = ls.compare(db, old)
        assert changed == expect, (seed, look, changed, expect)
        more = {c for c in after if len(after[c]) > len(before.get(c, [])) and c not in expect}
        assert more <= snap.answered and old.answered <= snap.answered <= more | old.answered | set(expect)
        came = {c for c in after if c not in expect and any(r[0] <= old.upto or not old.cards for r in after[c][len(before.get(c, [])):])}
        assert snap.arrived == came, (seed, look, snap.arrived, came)
        assert (snap.params, snap.sync) == (old.params, old.sync)
        fresh = ls.take(db)
        assert {c: s for c, s in snap.cards.items() if s} == {c: s for c, s in fresh.cards.items() if s}
        assert snap.total == fresh.total and snap.upto >= fresh.upto
        for how in changed.values():
            totals[how] += 1
        totals["nothing"] += not changed
for junk in (b"", b"{}\n", b"not json", b'{"format":1,"n":5}\n123'):
    with open(path, "wb") as f:
        f.write(junk)
    assert ls.Snapshot.load(path) is None
assert ls.Snapshot.load(path + "x") is None and min(totals.values()) > 50, totals
print("LOG SNAPSHOT OK", totals)
