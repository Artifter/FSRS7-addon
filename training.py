"""Fitting FSRS-7 to the user's reviews: what the menu and Settings › Optimizer share."""
import time
from types import SimpleNamespace

from . import collection_ops as ops
from . import optimizer


def targets(cfg):
    """What can be optimized: first the shared parameters, then each listed deck."""
    shared = ("All decks without their own parameters" if any("params" in r for r in cfg["decks"])
              else "The decks listed in Settings" if cfg["onlyListedDecks"] else "All decks")
    return [shared] + [r["deck"] for r in cfg["decks"]]


def train(col, cfg, deck, cancelled, show):
    """Fit the shared parameters (deck=None) or those of a listed deck.

    cancelled() is asked at every step; show(used, done, total, seconds left) is
    called about four times a second, both in the background."""
    rule = None if deck is None else next(r for r in cfg["decks"] if r["deck"] == deck)
    start = (rule or {}).get("params") or cfg["params"]
    data = optimizer.build_dataset(ops.training_histories(col, cfg, deck), max_reviews=int(cfg["optimizerMaxReviews"]))
    n_items = sum(len(c[0]) - 1 for c in data)
    used = f"{n_items:,} reviews of {len(data):,} cards"
    if n_items < 400:
        raise ValueError(f"Only {n_items} usable reviews; at least 400 are needed. Reviews of deleted and "
                         "suspended cards don't count.")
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
    return SimpleNamespace(params=params, before=before, after=after, better=better, used=used,
                           same=all(abs(a - b) < 1e-4 for a, b in zip(params, start)))


def up_to_date(result):
    return f"Your FSRS-7 parameters are up to date. Optimizing on {result.used} gave the same ones again."


def use_anyway(result):
    """The question when the new parameters aren't better."""
    return (f"Optimized on {result.used}, but the new parameters don't predict them better than your "
            f"current ones (log loss {result.after:.4f}, now {result.before:.4f}; lower is better).\n\n"
            "Use the new ones anyway? Keeping the current ones is fine, unless you last optimized with a "
            "version from before 22 December 2026: those also learned from deleted cards.")
