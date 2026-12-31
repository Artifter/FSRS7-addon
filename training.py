"""Fitting FSRS-7 to the user's reviews: what the menu and Settings › Optimizer share."""
import time
from types import SimpleNamespace

from . import collection_ops as ops
from . import comparison, fsrs7, optimizer

DAY = 86400000
FEW = 1000  # with fewer reviews, long intervals that nothing backs up aren't used


class TooFew(ValueError):
    pass


def targets(cfg):
    """What can be optimized: first the shared parameters, then each listed deck."""
    shared = ("All decks without their own parameters" if any("params" in r for r in cfg["decks"])
              else "The decks listed in Settings" if cfg["onlyListedDecks"] else "All decks")
    return [shared] + [r["deck"] for r in cfg["decks"]]


def described(cards, cutoff, searched=False):
    """The reviews used, in words. The first answer of a card isn't one of them. Same day
    means Anki's day, which starts at `cutoff`, and not 24 hours. searched: a search in
    Deck Options picks the cards."""
    gaps = [gap for revs in cards for gap in comparison.day_gaps([rid for rid, _ in revs], cutoff)[1:]]
    same_day = sum(gap == 0 for gap in gaps)
    more = [f"including {same_day:,} same-day review{'' if same_day == 1 else 's'}"] if same_day else []
    more += ["cards picked by the search in Deck Options"] if searched else []
    return f"{len(gaps):,} reviews of {len(cards):,} cards" + (f" ({'; '.join(more)})" if more else "")


def first_good(params, s):
    """Days until a new card comes back after Good (s: what applies to its deck). As in the
    script, never sooner than after Again or Hard."""
    states = [fsrs7.init_state(params, rating) for rating in (1, 2, 3)]
    return min(s.max_interval, max(fsrs7.interval(params, st, ops.retention_for(s, st)) for st in states))


def tried(params, cards, s):
    """(whether the reviews back up what these parameters do with new cards, how many of the
    cards waited at least half that long). Only intervals much longer than the default ones
    need backing: by 20 cards that waited so long after a first Good, or were forgotten."""
    days = first_good(params, s)
    after_good = [(revs[1][0] - revs[0][0], revs[1][1]) for revs in cards if revs[0][1] == 3]
    waited = sum(wait >= days / 2 * DAY for wait, _ in after_good)
    forgotten = sum(DAY / 2 <= wait < days / 2 * DAY and rating == 1 for wait, rating in after_good)
    usual = days < 7 or days < 1.5 * first_good(fsrs7.DEFAULT_PARAMETERS, s)
    return usual or waited + forgotten >= 20, waited


def in_days(x):
    return f"{x:,.0f} days" if x >= 1.5 else "a day or less"


def guess(params, cards, s, now=""):
    """Says that new cards would go away for long, and that no reviews show it's right."""
    waited = tried(params, cards, s)[1]
    return (f"New cards you answer Good would come back after {in_days(first_good(params, s))}{now}. "
            f"{'None' if not waited else f'Only {waited}'} of these cards {'have' if waited > 1 else 'has'} waited even half "
            "that long after a first Good, so this is a guess.")


def train(col, cfg, deck, cancelled, show):
    """Fit the shared parameters (deck=None) or those of a listed deck.

    cancelled() is asked at every step, before and after them; show(used, done, total, seconds left) is
    called about four times a second, both in the background."""
    rule = None if deck is None else next(r for r in cfg["decks"] if r["deck"] == deck)
    start = (rule or {}).get("params") or cfg["params"]
    histories, limit = ops.training_histories(col, cfg, deck), int(cfg["optimizerMaxReviews"])
    if cancelled():
        raise optimizer.Cancelled()
    data = optimizer.build_dataset(histories, max_reviews=limit)
    n_items = sum(len(c[0]) - 1 for c in data)
    searched = any(ops.training_searches(col, cfg, deck))
    cards = [revs[:optimizer.MAX_SEQ_LEN] for revs in optimizer.usable(histories, limit)]
    used = described(cards, col.sched.day_cutoff, searched)
    if n_items < 400:
        raise TooFew(f"Only {n_items} usable reviews; at least 400 are needed. " + (
            "The search below the FSRS parameters in Deck Options picks the cards, and reviews of deleted cards don't count."
            if searched else "Reviews of deleted and suspended cards don't count.") + "\n\nUntil then, " + (
            "FSRS-7's default parameters are fine." if list(start) == list(fsrs7.DEFAULT_PARAMETERS) else "your current parameters are kept."))
    began = shown = time.time()

    def progress(done, total):
        nonlocal shown
        if cancelled():
            return False
        now = time.time()
        if now - shown >= 0.25:
            shown = now
            show(used, done, total, int((now - began) / max(done, 1) * (total - done)))
        return True

    params, before, after, better = optimizer.optimize(
        data, start=start, epochs=int(cfg["optimizerEpochs"]), progress=progress,
        penalties=cfg["optimizerSchedulingPenalties"])
    s, default, doubt, instead = ops.settings_for(cfg, deck or ""), list(fsrs7.DEFAULT_PARAMETERS), "", ""
    if not tried(params, cards, s)[0]:
        if n_items < FEW:
            instead = guess(params, cards, s)
            keep = tried(start, cards, s)[0] and before < optimizer.evaluate(default, data)
            params = start if keep else default
            after = optimizer.evaluate(params, data)
            instead += (f" With so few reviews, {'your current' if keep else 'the default'} parameters are used instead: "
                        f"they give {in_days(first_good(params, s))}.")
        elif first_good(params, s) >= 1.5 * first_good(start, s):
            doubt = guess(params, cards, s, f" instead of {in_days(first_good(start, s))}")
    if cancelled():
        raise optimizer.Cancelled()
    return SimpleNamespace(params=params, before=before, after=after, better=better, used=used, doubt=doubt, instead=instead,
                           same=all(abs(a - b) < 1e-4 for a, b in zip(params, start)))


def up_to_date(result):
    if result.instead:
        return f"Nothing was changed. Optimized on {result.used}. {result.instead}"
    return f"Your FSRS-7 parameters are up to date. Optimizing on {result.used} gave the same ones again."


def question(result):
    """What to ask before the new parameters are used, or "" if nothing speaks against them."""
    if result.instead:
        return ""
    if result.better:
        return result.doubt and (f"Optimized on {result.used}. The new parameters predict them better, but the "
                                 f"intervals get long.\n\n{result.doubt}\n\nUse the new ones anyway?")
    return (f"Optimized on {result.used}, but the new parameters don't predict them better than your "
            f"current ones (log loss {result.after:.4f}, now {result.before:.4f}; lower is better).\n\n"
            + (f"{result.doubt}\n\n" if result.doubt else "") +
            "Use the new ones anyway? Keeping the current ones is fine, unless you last optimized with a "
            "version from before 22 December 2026: those also learned from deleted cards.")
