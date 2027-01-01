"""Let FSRS Helper (open-spaced-repetition/fsrs4anki-helper) and FSRS-7 Sync work
side by side.

FSRS Helper computes intervals from Anki's own (FSRS-6) memory state in two
places:
- `schedule.reschedule.FSRS.fuzzed_next_interval(stability, decay)`: used by
  Reschedule (all / recent / selected cards), auto reschedule after sync and
  Easy Days; it runs after `FSRS.set_card(card)`;
- `schedule.disperse_siblings.get_due_range(cid, stability, due, retention,
  max_ivl)`: used by Disperse siblings (manual and automatic).
While FSRS-7 is on, these get, for each card, the stability that makes Helper's
own formula land on FSRS-7's interval. Helper then applies its own fuzz, load
balancing, easy days and maximum interval as usual, and writes its usual
customData key "v", which FSRS-7 Sync keeps. When FSRS-7 is off or was never
switched on, a card has no review history, or anything goes wrong, Helper's
original numbers are used.

Postpone, Advance, Flatten and Schedule break move due dates on purpose, like
Anki's Set due date; FSRS-7 times the next review from the real last answer,
so they need no change.
"""
import inspect
import sys

from . import collection_ops as ops

PATCHED = "_fsrs7_sync_original"

# The code this module hooks into, as FSRS Helper has it. A Helper version that
# changed these is left alone (and the add-on warns once), never half-patched.
EXPECTED = {
    "fuzzed_next_interval": ["self", "stability", "decay"],
    "get_due_range": ["cid", "stability", "due", "desired_retention", "maximum_interval"],
}


def _params(fn):
    fn = getattr(fn, PATCHED, fn)
    try:
        return list(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        return None


def _is_helper_reschedule(mod):
    cls = getattr(mod, "FSRS", None)
    return (cls is not None and callable(getattr(cls, "fuzzed_next_interval", None))
            and callable(getattr(cls, "set_card", None)))


def _recognised(pkg):
    """FSRS Helper's code in `pkg` looks exactly like the code this module hooks."""
    cls = sys.modules[f"{pkg}.schedule.reschedule"].FSRS
    disperse = sys.modules.get(f"{pkg}.schedule.disperse_siblings")
    get_due_range = getattr(disperse, "get_due_range", None)
    return (_params(cls.fuzzed_next_interval) == EXPECTED["fuzzed_next_interval"]
            and get_due_range is not None
            and _params(get_due_range) == EXPECTED["get_due_range"])


def find_helper_packages(addon_dirs):
    """Top-level add-on packages that contain FSRS Helper's scheduling code."""
    found = []
    for name in addon_dirs:
        mod = sys.modules.get(f"{name}.schedule.reschedule")
        if mod is not None and _is_helper_reschedule(mod):
            found.append(name)
    return found


def patch(get_col, addon_dirs, log=None):
    """Patch every loaded FSRS Helper. Returns the patched package names."""
    patched = []
    for pkg in find_helper_packages(addon_dirs):
        if not _recognised(pkg):
            if log:
                log(f"FSRS-7 Sync: FSRS Helper in {pkg} has changed; not connecting to it")
            continue
        resched = sys.modules[f"{pkg}.schedule.reschedule"]
        cls = resched.FSRS
        if not hasattr(cls.fuzzed_next_interval, PATCHED):
            original = cls.fuzzed_next_interval

            def fuzzed_next_interval(self, stability, decay, _original=original):
                try:
                    card = getattr(self, "card", None)
                    if card is not None:
                        s = _fsrs7_stability(get_col(), card, self.desired_retention, decay)
                        if s is not None:
                            stability = s
                except Exception as e:  # never break Helper
                    if log:
                        log(f"FSRS-7 Sync: using Helper's own interval ({e})")
                return _original(self, stability, decay)

            setattr(fuzzed_next_interval, PATCHED, original)
            cls.fuzzed_next_interval = fuzzed_next_interval

        disperse = sys.modules.get(f"{pkg}.schedule.disperse_siblings")
        get_due_range = getattr(disperse, "get_due_range", None)
        if get_due_range is not None and not hasattr(get_due_range, PATCHED):

            def patched_get_due_range(cid, stability, due, desired_retention, maximum_interval,
                                      _original=get_due_range):
                try:
                    col = get_col()
                    card = col.get_card(cid)
                    decay = -(getattr(card, "decay", None) or 0.5)  # Helper's get_decay()
                    s = _fsrs7_stability(col, card, desired_retention, decay)
                    if s is not None:
                        stability = s
                except Exception as e:  # never break Helper
                    if log:
                        log(f"FSRS-7 Sync: using Helper's own range ({e})")
                return _original(cid, stability, due, desired_retention, maximum_interval)

            setattr(patched_get_due_range, PATCHED, get_due_range)
            disperse.get_due_range = patched_get_due_range
        card_fn = getattr(resched, "reschedule_card", None)
        if (_params(card_fn) or [])[:2] == ["cid", "fsrs"] and not hasattr(card_fn, PATCHED):
            resched.reschedule_card = _always(card_fn, get_col)
        for name in _writers(pkg):
            write = sys.modules[name].write_custom_data
            if not hasattr(write, PATCHED):
                sys.modules[name].write_custom_data = _roomy(
                    write, get_col if name.endswith((".schedule.reschedule", ".schedule.disperse_siblings")) else None)
        patched.append(pkg)
    return patched


def _always(reschedule_card, get_col):
    """Helper's option `reschedule_threshold` leaves cards alone whose interval nearly fits Anki's
    own FSRS. That says nothing about FSRS-7, so it doesn't count for cards FSRS-7 schedules."""
    def always(cid, fsrs, *args, **kwargs):
        threshold = getattr(fsrs, "reschedule_threshold", 0)
        try:
            if threshold > 0:
                col = get_col()
                cfg = _active_settings(col)
                if cfg is not None and ops.card_fsrs7_interval(col, col.get_card(cid), cfg) is not None:
                    fsrs.reschedule_threshold = 0
        except Exception:  # never break Helper
            pass
        try:
            return reschedule_card(cid, fsrs, *args, **kwargs)
        finally:
            if threshold:
                fsrs.reschedule_threshold = threshold

    setattr(always, PATCHED, reschedule_card)
    return always


def _writers(pkg):
    """Helper's modules that note in a card's customData what they did to it."""
    return [name for name, mod in list(sys.modules.items())
            if name.startswith(pkg + ".") and callable(getattr(mod, "write_custom_data", None))]


def _mark(col, card):
    """Helper has just given the card FSRS-7's interval. After a sync that can be before upkeep has
    given it the state that belongs to its last answer."""
    cfg = _active_settings(col)
    if cfg is None or ops.card_fsrs7_interval(col, card, cfg) is None:
        return
    st, last = ops.current_state(col, card, ops.settings_for(cfg, col.decks.name(card.odid or card.did)).params)
    if ops.card_state(card) != (st, last):
        ops._store_state(card, st, int(last * 1000))
    ops.mark_dated(card, card.ivl)


def _roomy(write, get_col=None):
    """Anki refuses customData of over 100 bytes, and with it everything Helper wanted to save. If
    Helper's note doesn't fit next to an FSRS-7 state, the state gives way (see ops.fitting).
    `get_col`: for Helper's functions that use FSRS-7's interval, so the card's date is FSRS-7's."""
    def write_custom_data(card, *args, **kwargs):
        out = write(card, *args, **kwargs)
        try:
            if len((card.custom_data or "").encode()) > 100 and ops.card_state(card) is not None:
                shorter = ops.fitting(ops._load_cd(card))
                if shorter is None:
                    ops.strip_card_keys(card)
                else:
                    card.custom_data = shorter
            if get_col is not None and card.type == ops.TYPE_REVIEW:
                _mark(get_col(), card)
        except Exception:  # never break Helper
            pass
        return out

    setattr(write_custom_data, PATCHED, write)
    return write_custom_data


def unpatch(addon_dirs):
    for pkg in find_helper_packages(addon_dirs):
        cls = sys.modules[f"{pkg}.schedule.reschedule"].FSRS
        original = getattr(cls.fuzzed_next_interval, PATCHED, None)
        if original is not None:
            cls.fuzzed_next_interval = original
        resched = sys.modules[f"{pkg}.schedule.reschedule"]
        original = getattr(getattr(resched, "reschedule_card", None), PATCHED, None)
        if original is not None:
            resched.reschedule_card = original
        disperse = sys.modules.get(f"{pkg}.schedule.disperse_siblings")
        original = getattr(getattr(disperse, "get_due_range", None), PATCHED, None)
        if original is not None:
            disperse.get_due_range = original
        for name in _writers(pkg):
            mod = sys.modules[name]
            mod.write_custom_data = getattr(mod.write_custom_data, PATCHED, mod.write_custom_data)


_settings = {}


def _active_settings(col):
    """Helper asks for every card, so they are only read again after a change."""
    key = id(col), col.mod
    if _settings.get("key") != key:
        _settings.update(key=key, value=ops.active_settings(col))
    return _settings["value"]


def _fsrs7_stability(col, card, retention, decay):
    """Stability for Helper's power-curve formula that gives FSRS-7's interval."""
    cfg = _active_settings(col) if col is not None else None
    if cfg is None:
        return None
    ivl = ops.card_fsrs7_interval(col, card, cfg)
    if ivl is None:
        return None
    return ops.equivalent_power_stability(ivl, retention, decay)
