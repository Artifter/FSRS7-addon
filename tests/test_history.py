"""history.py follows stock Anki's reviews_for_fsrs rules.

    python tests/test_history.py ADDON_DIR
"""
import sys
import types

pkg = types.ModuleType("pkg")
pkg.__path__ = [sys.argv[1]]
sys.modules["pkg"] = pkg
from pkg import history  # noqa: E402

LEARN, REVIEW, RELEARN, FILTERED, MANUAL, RESCHED = range(6)
D = 86_400_000
START = 1_600_000_000_000


def run(entries, ignore_before=None):
    """entries: (day, ease, type, ivl, factor) -> history or None"""
    rows = [(1, START + int(day * D), ease, t, ivl, 0, f) for day, ease, t, ivl, f in entries]
    return history.card_histories(rows, None if ignore_before is None else {1: START + ignore_before * D}).get(1)


h = run([(0, 3, LEARN, 1, 2500), (1, 3, REVIEW, 3, 2500), (4, 1, REVIEW, -600, 2300)])
assert h["complete"] and [e for _, e in h["revs"]] == [3, 3, 1]

h = run([(0, 3, LEARN, 1, 2500), (1, 3, FILTERED, 0, 0), (2, 3, REVIEW, 3, 2500)])
assert [e for _, e in h["revs"]] == [3, 3], "cramming skipped"

h = run([(0, 3, REVIEW, 10, 2500), (10, 3, REVIEW, 25, 2500)])
assert not h["complete"] and h["start_ivl"] == 10, "incomplete history starts from first interday review"

h = run([(0, 3, LEARN, 1, 2500), (1, 3, REVIEW, 3, 2500), (2, 0, MANUAL, 0, 0),
         (3, 1, LEARN, 0, 0), (3, 3, LEARN, 1, 2500), (4, 4, REVIEW, 5, 2500)])
assert h["complete"] and [e for _, e in h["revs"]] == [1, 3, 4], "reset starts over"

assert run([(0, 3, LEARN, 1, 2500), (1, 3, REVIEW, 3, 2500), (2, 0, MANUAL, 0, 0)]) is None, \
    "reset without later grades: nothing"

h = run([(0, 3, LEARN, 1, 2500), (1, 3, REVIEW, 3, 2500), (2, 0, MANUAL, 9, 2500), (9, 3, REVIEW, 20, 2500)])
assert h["complete"] and [e for _, e in h["revs"]] == [3, 3, 3], "set due date ignored, not a reset"

h = run([(0, 3, LEARN, 1, 2500), (1, 3, REVIEW, 3, 2500), (5, 3, LEARN, 1, 2500), (6, 3, REVIEW, 4, 2500)])
assert h["complete"] and len(h["revs"]) == 2, "old Anki reset without entry: last learning group"

h = run([(0, 3, LEARN, 1, 2500), (1, 3, REVIEW, 3, 2500), (2, 0, RESCHED, 4, 5000)])
assert len(h["revs"]) == 2, "Anki's FSRS reschedule entries ignored"
# "Ignore cards reviewed before": learned after the date, before it, and all reviews before it
card = [(0, 3, LEARN, 1, 2500), (1, 3, REVIEW, 3, 2500), (4, 1, REVIEW, 9, 2500), (13, 4, REVIEW, 30, 2500)]
assert run(card, -1) == run(card) and run(card)["complete"]
h = run(card, 2)
assert not h["complete"] and [e for _, e in h["revs"]] == [1, 4] and h["start_ivl"] == 9, h
assert run(card, 20) is None
print("history rules OK")
