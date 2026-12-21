"""Turn the review log into per-card FSRS-7 histories (no Anki imports here)."""

REVLOG_LEARN, REVLOG_FILTERED, REVLOG_MANUAL = 0, 3, 4
MS_PER_DAY = 86_400_000


def card_histories(rows):
    """rows: (cid, id_ms, ease, type, ivl, lastIvl, factor) ordered by cid, id.

    Returns {cid: {"revs": [(id_ms, rating)], "complete": bool, "prior_ivl": days}}.
    A reset ("Forget": manual entry with ivl 0) starts the history over.
    Cram reviews in filtered decks that do not reschedule (factor 0) are skipped,
    as are other manual entries (set due date etc.).
    """
    out = {}
    for cid, rid, ease, rtype, ivl, last_ivl, factor in rows:
        h = out.get(cid)
        if rtype == REVLOG_MANUAL or ease == 0:
            if rtype == REVLOG_MANUAL and ivl == 0 and h is not None:
                del out[cid]  # card was reset: history starts again
            continue
        if not 1 <= ease <= 4 or rtype > REVLOG_MANUAL:
            continue
        if rtype == REVLOG_FILTERED and factor == 0:
            continue
        if h is None:
            h = out[cid] = {
                "revs": [],
                "complete": rtype == REVLOG_LEARN,
                # days before the first known review (imported/partial history)
                "prior_ivl": max(last_ivl, 1) if last_ivl > 0 else 1,
            }
        h["revs"].append((rid, ease))
    return out


def replay(fsrs7, w, hist):
    """Final (s, f, d) state for one history."""
    st = None
    if not hist["complete"]:
        st = fsrs7.from_s90(w, hist["prior_ivl"], 5.0)
    last = None
    for rid, ease in hist["revs"]:
        if st is None:
            st = fsrs7.init_state(w, ease)
        else:
            t = hist["prior_ivl"] if last is None else (rid - last) / MS_PER_DAY
            st = fsrs7.step(w, st, t, ease)
        last = rid
    return st
