"""Turn the review log into per-card FSRS-7 histories (no Anki imports here).

The selection rules mirror stock Anki's `reviews_for_fsrs`
(rslib/src/scheduler/fsrs/params.rs), so FSRS-7 sees the same reviews that
Anki's own FSRS uses:
- cramming entries (filtered deck without rescheduling: type 3, factor 0) are skipped;
- manual / rescheduled entries carry no rating and are skipped, except that a
  reset (manual entry with factor 0) cuts the history;
- the history starts at the last group of learning entries; with no learning
  entry the history is incomplete and starts from the first graded review with
  an interval of a day or more, converted to a starting state;
- "Ignore cards reviewed before" (a date in the preset): a card learned before it
  counts as incomplete and starts from its first such review after the date.
"""

LEARN, REVIEW, RELEARN, FILTERED, MANUAL, RESCHEDULED = range(6)
RATINGS = (1, 2, 3, 4)  # anything else in a damaged log isn't an answer
MS_PER_DAY = 86_400_000


def _select(entries, ignore_before=0):
    """entries: [(id_ms, ease, type, ivl, factor)] oldest first.

    Returns (graded entries to use, complete) or None if nothing usable.
    """
    first_learn = None
    first_graded_interday = None
    complete = False
    for idx in range(len(entries) - 1, -1, -1):
        rid, ease, rtype, ivl, factor = entries[idx]
        if rtype == FILTERED and factor == 0:  # cramming
            continue
        graded = ease in RATINGS
        interday = ivl >= 1 or ivl <= -86400
        if graded and interday and rid > ignore_before:
            first_graded_interday = idx
        if graded and rtype == LEARN:
            first_learn = idx
            complete = True
        elif rtype == MANUAL and factor == 0:  # reset
            if first_learn is not None:
                complete = True
                break
            elif first_graded_interday is not None:
                complete = False
                break
            else:
                return None
        elif first_learn is not None:
            break
    if first_learn is not None and entries[first_learn][0] < ignore_before and first_learn < len(entries) - 1:
        first_learn = None  # learned before the date: start from the first review after it
    if first_learn is not None:
        start = first_learn
    elif first_graded_interday is not None:
        start = first_graded_interday
        complete = False
    else:
        return None
    graded = [e for e in entries[start:] if e[1] in RATINGS and not (e[2] == FILTERED and e[4] == 0)]
    return (graded, complete) if graded else None


def _logged_difficulty(factor):
    """The difficulty an answer left in the log. With FSRS on, Anki writes it into
    the ease column (100 to 1100); without, that column holds the ease."""
    return min(max((factor / 1000 - 0.1) * 9 + 1, 1.0), 10.0) if 0 < factor <= 1100 else 5.0


def card_histories(rows, ignore_before=None, start_share=None):
    """rows: (cid, id_ms, ease, type, ivl, lastIvl, factor) ordered by cid, id.
    ignore_before: {cid: ms} for cards in presets with "Ignore cards reviewed before".
    start_share: {cid: share} for cards in presets whose "Historical retention" isn't 90%.

    Returns {cid: {"revs": [(id_ms, rating)], "complete": bool, "start_ivl": days,
    "start_s90": days, "start_d": difficulty, "start_ease": ease column / 1000}}.
    For an incomplete history the first review is turned into a starting state with
    90% stability equal to the interval it set, or to a share of it where that led to
    another retention (Anki's SM-2 conversion).
    Only complete histories are used for training.
    """
    ignore_before, start_share = ignore_before or {}, start_share or {}
    per_card = {}
    for cid, rid, ease, rtype, ivl, _last_ivl, factor in rows:
        per_card.setdefault(cid, []).append((rid, ease, rtype, ivl, factor))
    out = {}
    for cid, entries in per_card.items():
        sel = _select(entries, ignore_before.get(cid, 0))
        if sel is None:
            continue
        graded, complete = sel
        out[cid] = {
            "revs": [(e[0], e[1]) for e in graded],
            "complete": complete,
            "start_ivl": max(graded[0][3], 1) if not complete else None,
            "start_s90": max(graded[0][3], 1) * start_share.get(cid, 1) if not complete else None,
            "start_d": _logged_difficulty(graded[0][4]) if not complete else None,
            "start_ease": (graded[0][4] or 2500) / 1000 if not complete else None,
        }
    return out


_starts = {}  # (parameters, stability, difficulty) -> starting state; many cards share one


def _start_state(fsrs7, w, s90, d):
    key = (tuple(w), s90, d)
    if key not in _starts:
        if len(_starts) > 20000:
            _starts.clear()
        _starts[key] = fsrs7.from_s90(w, s90, d)
    return _starts[key]


def replay(fsrs7, w, hist):
    """Final (s, f, d) state for one history."""
    revs = hist["revs"]
    if hist["complete"]:
        st = fsrs7.init_state(w, revs[0][1])
    else:
        st = _start_state(fsrs7, w, hist["start_s90"], hist["start_d"])
    last = revs[0][0]
    for rid, ease in revs[1:]:
        st = fsrs7.step(w, st, (rid - last) / MS_PER_DAY, ease)
        last = rid
    return st
