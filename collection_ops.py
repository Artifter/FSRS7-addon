"""Everything the add-on does to a collection. No GUI imports, so it can be tested
against the real Anki backend.

What the add-on writes, and nothing else:
1. its block in the custom scheduling script (config `cardStateCustomizer`),
   between BEGIN/END markers, in front of any code that was already there;
2. its settings (config `fsrs7SyncConfig`);
3. five keys in each card's customData: s7, f7, d7, t7 and i7.
Scheduling itself goes through Anki's normal answer path, so cards, review log
entries and Anki's own memory state (FSRS-6 when FSRS is on) are exactly what
Anki writes. "Move my cards" also changes interval and due date of the cards; it can
be undone.
`remove_from_collection` takes out 1 and 3 and switches 2 off.
"""
import calendar
import hashlib
import json
import math
import os
import random
import re
import time
from types import SimpleNamespace

from anki.errors import InvalidInput, SearchError

from . import balance, fsrs7, history, log_snapshot, optimizer, settings_record

ADDON_DIR = os.path.dirname(__file__)
CONFIG_KEY = "fsrs7SyncConfig"
SCRIPT_KEY = "cardStateCustomizer"
BEGIN = "// ==== BEGIN FSRS7-SYNC (managed by add-on, do not edit) ===="
END = "// ==== END FSRS7-SYNC ===="
CD_KEYS = ("s7", "f7", "d7", "t7", "i7")
SCHEMA_VERSION = 9
# Goes up whenever fsrs7_core.js or fsrs7_glue.js changes (tests/test_script.js
# checks). A computer never replaces a newer script from another computer.
SCRIPT_VERSION = 10
VERSION_LINE = "// FSRS7-SYNC script version "
MS_PER_DAY = 86_400_000
QUEUE_SUSPENDED = -1
TYPE_REVIEW = 2

# settings the scheduler script reads
SCRIPT_KEYS = ("enabled", "params", "retention", "risingRetention", "maxInterval", "fuzz", "fsrsLearningSteps",
               "minLearningSecs", "onlyListedDecks", "decks", "showLabel", "showDetails")

DEFAULT_CONFIG = {
    "enabled": True,
    "params": fsrs7.DEFAULT_PARAMETERS,
    "retention": 0.9,
    "risingRetention": False,  # aim lower for young cards and higher for mature ones (fsrs7.rising)
    "maxInterval": 36500,
    "fuzz": True,
    # FSRS-7 decides learning/relearning delays and when cards graduate.
    "fsrsLearningSteps": True,
    "minLearningSecs": 60,
    "onlyListedDecks": False,
    # e.g. [{"deck": "Japanese", "id": deck id, "retention": 0.85, "maxInterval": 180,
    #        "params": [34 numbers]}]; everything but "deck" is optional
    "decks": [],
    "showLabel": True,  # a small "FSRS-7" on the cards it schedules, while you review
    "showDetails": False,  # with the card's difficulty and two stabilities under it
    "showComingBack": True,  # on the main screen: when today's cards come back
    "optimizerEpochs": 9,  # passes over the data at most; the optimizer also stops after 400 steps
    # Avoid parameters that give tiny same-day intervals or huge interval jumps.
    "optimizerSchedulingPenalties": True,
    "optimizerMaxReviews": 1000000,  # larger collections use a random sample of cards
}


def _read(name):
    with open(os.path.join(ADDON_DIR, name), encoding="utf-8") as f:
        return f.read()


# read at once: when Anki updates the add-on, the old version runs until Anki is closed
SCRIPT = [_read("fsrs7_core.js"), _read("fsrs7_glue.js")]


# ---------------------------------------------------------------- config & script

def get_config(col):
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(col.get_config(CONFIG_KEY, {}) or {})
    return cfg if validate(cfg) is None else without_damage(cfg)


def without_damage(cfg):
    """The settings with the standard value for everything that isn't usable. The add-on
    never saves such values; only a damaged collection or another tool leaves them."""
    cfg = dict(cfg)
    for key, value in DEFAULT_CONFIG.items():
        if key != "decks" and validate(dict(DEFAULT_CONFIG, **{key: cfg.get(key)})):
            cfg[key] = value
    decks, cfg["decks"] = cfg.get("decks"), []
    for rule in decks if isinstance(decks, list) else []:
        if validate(dict(cfg, decks=cfg["decks"] + [rule])) is None:
            cfg["decks"] = cfg["decks"] + [rule]
    return cfg


def preset_of(col, did):
    """A deck's preset. A card can be in a deck that is gone, until Anki's Check Database
    puts it back into the default deck."""
    return col.decks.config_dict_for_deck_id(did if col.decks.get(did, default=False) else 1)


def anki_options(col, did):
    """What Deck Options say for a deck: its preset, except for a desired retention
    set for "This deck"."""
    preset = preset_of(col, did)
    own = (col.decks.get(did, default=False) or {}).get("desiredRetention")  # in percent
    return SimpleNamespace(
        retention=own / 100 if own else preset.get("desiredRetention") or 0.9,
        max_interval=int(preset.get("rev", {}).get("maxIvl") or 36500),
        params=preset.get("fsrsParams6") or preset.get("fsrsParams5") or preset.get("fsrsWeights") or [],
        sm2_retention=preset.get("sm2Retention") or 0.9)


def first_config(col):
    """Settings to start with: Deck Options' desired retention and maximum interval,
    those that most cards have, so that switching to FSRS-7 doesn't change how often
    cards come back. With FSRS off, Anki has no retention to take over."""
    cfg, cards = get_config(col), {}
    for did, n in col.db.all("select (case when odid then odid else did end), count() from cards group by 1"):
        anki = anki_options(col, did)
        key = (anki.retention, anki.max_interval)
        cards[key] = cards.get(key, 0) + n
    if cards:
        retention, longest = max(cards, key=cards.get)
        if fsrs_enabled(col) and _num(retention):
            cfg["retention"] = round(min(max(retention, 0.5), 0.99), 4)
        if _num(longest):
            cfg["maxInterval"] = int(min(max(longest, 1), 36500))
    return cfg


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _whole(x):
    return _num(x) and x == int(x)


def _params_problem(p):
    """What is wrong with a list of FSRS-7 parameters, or None. Outside fsrs-rs's
    bounds the formulas can fail, and every interval with them."""
    if not (isinstance(p, list) and len(p) == 34 and all(_num(x) for x in p)):
        return "params must be a list of exactly 34 numbers (FSRS-7)."
    for i, (x, allowed) in enumerate(zip(p, optimizer.clip(list(p)))):
        if abs(x - allowed) > 1e-3:
            return f"parameter {i + 1} of 34 is {x:g}, which FSRS-7 doesn't allow (nearest: {allowed:g})."
    return None


def validate(cfg):
    """None if the settings are usable, else a message saying what is wrong."""
    def ok_retention(r):
        return _num(r) and 0.5 <= r <= 0.99

    if _params_problem(cfg.get("params")):
        return _params_problem(cfg.get("params"))
    if not ok_retention(cfg.get("retention")):
        return "retention must be a number between 0.5 and 0.99."
    if not (_whole(cfg.get("maxInterval")) and 1 <= cfg["maxInterval"] <= 36500):
        return "maxInterval must be a whole number of days between 1 and 36500."
    if not (_whole(cfg.get("minLearningSecs")) and 1 <= cfg["minLearningSecs"] < 86400):
        return "minLearningSecs must be a whole number of seconds between 1 and 86399."
    for key in ("enabled", "risingRetention", "fuzz", "fsrsLearningSteps", "onlyListedDecks",
                "optimizerSchedulingPenalties", "showLabel", "showDetails", "showComingBack"):
        if not isinstance(cfg.get(key), bool):
            return f"{key} must be true or false."
    for key in ("optimizerEpochs", "optimizerMaxReviews"):
        if not (_whole(cfg.get(key)) and cfg[key] >= 1):
            return f"{key} must be a whole number of 1 or more."
    if not isinstance(cfg.get("decks"), list):
        return 'decks must be a list, e.g. [{"deck": "Japanese", "retention": 0.85}].'
    for r in cfg["decks"]:
        if not isinstance(r, dict) or not isinstance(r.get("deck"), str) or not r["deck"]:
            return "each deck rule needs a 'deck' name."
        if "params" in r and _params_problem(r["params"]):
            return f"deck rule {r['deck']}: {_params_problem(r['params'])}"
        if "retention" in r and not ok_retention(r["retention"]):
            return f"deck rule {r['deck']}: retention must be between 0.5 and 0.99."
        if "maxInterval" in r and not (_whole(r["maxInterval"]) and 1 <= r["maxInterval"] <= 36500):
            return f"deck rule {r['deck']}: maxInterval must be a whole number of days between 1 and 36500."
    names = [r["deck"] for r in cfg["decks"]]
    if len(set(names)) < len(names):
        return "each deck can only be listed once."
    return None


RULE_KEYS = ("deck", "retention", "maxInterval", "params")


def build_block(cfg):
    script_cfg = {k: cfg[k] for k in SCRIPT_KEYS if k in cfg}
    script_cfg["decks"] = [{k: r[k] for k in RULE_KEYS if k in r} for r in cfg.get("decks", [])]
    return "\n".join([
        BEGIN,
        VERSION_LINE + str(SCRIPT_VERSION),
        "var FSRS7_CONFIG = " + json.dumps(script_cfg) + ";",
        *SCRIPT,
        END,
    ])


def strip_block(script):
    """The script without our block, byte for byte as the user's own code was.

    We always insert `block + "\\n"` in front of the existing code, so removing
    exactly that restores it.
    """
    if BEGIN not in script or END not in script:
        return script
    a = script.index(BEGIN)
    b = script.index(END) + len(END)
    if script[b:b + 1] == "\n":
        b += 1
    return script[:a] + script[b:]


# Code that sets intervals or learning delays itself (e.g. the old FSRS4Anki
# custom scheduler). It runs after our block, on every device, and would
# override FSRS-7.
_SETS_INTERVALS = re.compile(r"scheduled(Days|Secs)\s*=(?!=)")


def other_scheduling_code(col):
    """The rest of the custom scheduling script, if it sets intervals itself."""
    other = strip_block(col.get_config(SCRIPT_KEY, "") or "")
    return other if _SETS_INTERVALS.search(other) else None


def installed_in_collection(col):
    return BEGIN in (col.get_config(SCRIPT_KEY, "") or "")


def save_settings(col, cfg, undoable=False, by_user=True, based_on=()):
    """Write the settings and make the synced script match them: our block in
    front of the user's own scheduling code when FSRS-7 is on, no block when off.
    `by_user`: a change that counts as newer than what other devices have, not
    just upkeep. `based_on`: lineages of other versions it settles."""
    saved = col.get_config(CONFIG_KEY, None)
    cfg = dict(cfg, schemaVersion=SCHEMA_VERSION, scriptVersion=SCRIPT_VERSION)
    cfg.pop("memoryRepairNeeded", None)  # from test versions before 1.0
    if cfg.get("enabled"):
        cfg.pop("removed", None)
    link_decks(col, cfg)
    if by_user and (based_on or settings_record.content(cfg) != settings_record.content(saved)):
        cfg["revision"] = settings_record.changed(settings_record.lineage(saved), *based_on)
    else:
        cfg["revision"] = settings_record.lineage(cfg)
    if cfg != saved:
        col.set_config(CONFIG_KEY, cfg, undoable=undoable)
    script = col.get_config(SCRIPT_KEY, "") or ""
    new = strip_block(script)
    if cfg.get("enabled"):
        new = build_block(cfg) + "\n" + new
    if new != script:
        col.set_config(SCRIPT_KEY, new, undoable=undoable)


def pause(col, undoable=False):
    """Stop FSRS-7 scheduling but keep the per-card states."""
    step = col.add_custom_undo_entry("Switch FSRS-7 off") if undoable else None
    script = col.get_config(SCRIPT_KEY, "") or ""
    if BEGIN in script:
        col.set_config(SCRIPT_KEY, strip_block(script), undoable=undoable)
    saved = col.get_config(CONFIG_KEY, None)
    if saved is not None and saved.get("enabled", True):
        col.set_config(CONFIG_KEY, dict(
            saved, enabled=False, revision=settings_record.changed(settings_record.lineage(saved))), undoable=undoable)
    if step is not None:
        col.merge_undo_entries(step)


def restore_settings(col, cfg):
    """Put this computer's copy of the settings back after a sync replaced them
    with older ones. The user's own scheduling code stays as the sync left it."""
    col.set_config(CONFIG_KEY, cfg)
    save_settings(col, cfg, by_user=False)


def from_newer_version(cfg):
    return cfg.get("scriptVersion", 0) > SCRIPT_VERSION or cfg.get("schemaVersion", 0) > SCHEMA_VERSION


def newer_elsewhere(col):
    """True if another computer set this collection up with a newer version of the
    add-on, whose script and settings this version must not overwrite."""
    found = re.search(re.escape(VERSION_LINE) + r"(\d+)", col.get_config(SCRIPT_KEY, "") or "")
    return ((found is not None and int(found.group(1)) > SCRIPT_VERSION)
            or from_newer_version(col.get_config(CONFIG_KEY, None) or {}))


def link_decks(col, cfg):
    """Tie each deck rule to its deck's id and follow renames. The script matches
    by name, the only thing Anki gives it. True if `cfg` changed."""
    names = {d.id: d.name for d in col.decks.all_names_and_ids()}
    ids = {name: did for did, name in names.items()}
    held = {r.get("id") for r in cfg.get("decks", [])}
    rules, changed = [], False
    for r in cfg.get("decks", []):
        r = dict(r)
        if r.get("id") in names:
            if r["deck"] != names[r["id"]]:
                r["deck"], changed = names[r["id"]], True
        elif r["deck"] in ids:
            changed = True
            if ids[r["deck"]] in held:  # of a deleted deck, whose name another listed deck has now
                continue
            r["id"] = ids[r["deck"]]
        rules.append(r)
    if changed:
        cfg["decks"] = rules
    return changed


def deck_rule(cfg, deck_name):
    best = None
    for r in cfg.get("decks", []):
        if deck_name == r["deck"] or deck_name.startswith(r["deck"] + "::"):
            if best is None or len(r["deck"]) > len(best["deck"]):
                best = r
    return best


def settings_for(cfg, deck_name):
    """What applies to a deck: covered, params, retention, rising, max_interval."""
    rule = deck_rule(cfg, deck_name)
    pick = {**cfg, **(rule or {})}
    return SimpleNamespace(covered=bool(rule) or not cfg.get("onlyListedDecks"), params=pick["params"],
                           retention=pick["retention"], rising=cfg.get("risingRetention", False),
                           max_interval=int(pick["maxInterval"]))


def retention_for(deck, st):
    """The desired retention for a card in this state. deck: from settings_for."""
    return fsrs7.rising(deck.retention, st) if deck.rising else deck.retention


def interval_for(deck, st):
    """FSRS-7's interval in days for a card in this state."""
    return fsrs7.interval(deck.params, st, retention_for(deck, st))


# ---------------------------------------------------------------- per-card data

def _load_cd(card):
    try:
        data = json.loads(card.custom_data) if card.custom_data else {}
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _dump_cd(data):
    if not data:
        return ""
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


def save_derived(col, cards):
    """Save cards whose only change is our customData keys, without winning a
    sync conflict against a real change made elsewhere.

    When a card was changed on two devices between syncs, Anki keeps the
    version with the newer modification time as a whole. A normal save stamps
    "now", so recomputing states on this computer could discard an answer
    given on a phone that hadn't synced yet (its due date and state; the
    review log entry survives). So the modification time only moves one second
    past the card's previous one: still newer than the copy the server has, so
    it syncs, but older than any answer or edit made elsewhere since, which
    then wins. Like any save without an undo step, it clears Anki's undo
    history; user-started operations (rebuild, removal) use normal undoable
    saves instead. Returns the OpChanges."""
    if not cards:
        from anki.collection import OpChanges
        return OpChanges()
    before = {c.id: c.mod for c in cards}
    changes = col.update_cards(cards, skip_undo_entry=True)
    for cid, mod in before.items():
        col.db.execute("update cards set mod = ? where id = ? and usn = -1", mod + 1, cid)
    return changes


def card_state(card):
    """The card's stored FSRS-7 state as ((s, f, d), t7) or None."""
    data = _load_cd(card)
    try:
        values = float(data["s7"]), float(data["f7"]), float(data["d7"]), float(data["t7"])
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) and v > 0 for v in values):
        return None  # written by something else; the script ignores it too
    return values[:3], values[3]


def dated_by_fsrs7(card):
    """Did FSRS-7 choose the date the card has now? i7 is the interval it gave the card (0: a
    learning delay). Whatever else changes the date changes the interval too, so then they
    differ. The script decides the same way whether the check mark is green."""
    i7 = _load_cd(card).get("i7")
    return card.type != 0 and _num(i7) and card_state(card) is not None and i7 == (card.ivl if card.type == TYPE_REVIEW else 0)


def mark_dated(card, ivl):
    """Note that FSRS-7 chose this interval, if there is room. True if the card changed."""
    data = _load_cd(card)
    if "s7" not in data or data.get("i7") == ivl:
        return False
    data.pop("i7", None)
    marked = _dump_cd(dict(data, i7=ivl))
    encoded = marked if len(marked.encode()) <= 100 else _dump_cd(data)
    changed = encoded != card.custom_data
    card.custom_data = encoded
    return changed


def dated_before_marks(col, cfg):
    """{card: i7} for cards that FSRS-7 gave their date before there was i7 (script versions up
    to 9), as far as it shows (reads only). The script stamps t7 when a card is shown, so a little
    before the answer; a state calculated from the log has the answer's own time. Moving cards
    changes the interval without a log entry."""
    decks = {d.id: settings_for(cfg, d.name) for d in col.decks.all_names_and_ids()}
    last = {cid: row for cid, *row in col.db.all(
        "select cid, max(id), ease, type, ivl from revlog where not (type = 3 and factor = 0) "
        "and cid in (select id from cards where data like '%s7%') group by cid")}
    out = {}
    for cid, kind, ivl, did in col.db.all(
            "select id, type, ivl, (case when odid then odid else did end) from cards "
            "where type != 0 and data like '%s7%' and data not like '%i7%'"):
        deck, (rid, ease, entry, logged) = decks.get(did), last.get(cid, (0, 0, 0, 0))
        if deck is None or not deck.covered or not 1 <= ease <= 4 or entry > 3:
            continue
        card = col.get_card(cid)
        found = card_state(card)
        if found is None:
            continue
        lag = rid // 1000 - found[1]
        if not 0 <= lag <= STALE_SLACK_SECS:
            continue
        if kind != TYPE_REVIEW:
            if lag and logged < 0 and cfg["fsrsLearningSteps"]:
                out[cid] = 0
        elif logged == ivl:
            if lag:
                out[cid] = ivl
        elif "v" not in _load_cd(card):  # (FSRS Helper moved it)
            lo, hi = fuzz_range(interval_for(deck, found[0]))
            if min(lo, deck.max_interval) <= ivl <= min(hi, deck.max_interval):
                out[cid] = ivl
    return out


def save_marks(col, marks):
    """Write what dated_before_marks found. No undo entry: derived data."""
    changed = []
    for cid, ivl in marks.items():
        try:
            card = col.get_card(cid)
        except Exception:
            continue  # deleted meanwhile
        if ivl == (card.ivl if card.type == TYPE_REVIEW else 0) and mark_dated(card, ivl):
            changed.append(card)
    return save_derived(col, changed)


def strip_card_keys(card):
    """Remove only our keys from customData. True if the card changed."""
    data = _load_cd(card)
    if not any(k in data for k in CD_KEYS):
        return False
    for k in CD_KEYS:
        data.pop(k, None)
    card.custom_data = _dump_cd(data)
    return True


def cards_with_states(col):
    cids = col.db.list("select id from cards where data like '%s7%'")
    out = []
    for cid in cids:
        card = col.get_card(cid)
        if any(k in _load_cd(card) for k in CD_KEYS):
            out.append(card)
    return out


def ignore_dates(col, dids=None):
    """{deck id: ms} for decks whose preset has "Ignore cards reviewed before"."""
    out = {}
    for did in dids if dids is not None else [d.id for d in col.decks.all_names_and_ids()]:
        date = preset_of(col, did).get("ignoreRevlogsBeforeDate") or ""
        try:
            out[did] = calendar.timegm(time.strptime(date, "%Y-%m-%d")) * 1000  # UTC, like Anki
        except ValueError:
            pass
    return out


def _ignore_before(col, where=""):
    """{card id: ms} for the cards that date applies to."""
    home = "(case when odid then odid else did end)"
    dates = ignore_dates(col, col.db.list(f"select distinct {home} from cards {where}"))
    if not dates:
        return {}
    return {cid: dates[did] for cid, did in col.db.all(f"select id, {home} from cards {where}") if did in dates}


def _share_of_deck(col, did):
    """See _start_share. 1 for a preset with 90%."""
    from .comparison import fill_6  # (imports this module)
    anki = anki_options(col, did)
    if abs(anki.sm2_retention - 0.9) <= 1e-4:
        return 1.0
    power = -1 / fill_6(anki.params)[20]
    return (0.9 ** power - 1) / (anki.sm2_retention ** power - 1)


def _start_share(col, where=""):
    """{card id: what Anki multiplies the first known interval with to get a stability} for
    presets whose "Historical retention" isn't 90%: with 80% an interval was too long for 90%."""
    home = "(case when odid then odid else did end)"
    share = {did: _share_of_deck(col, did) for did in col.db.list(f"select distinct {home} from cards {where}")}
    share = {did: x for did, x in share.items() if x != 1}
    if not share:
        return {}
    return {cid: share[did] for cid, did in col.db.all(f"select id, {home} from cards {where}") if did in share}


def read_histories(col, cid=None):
    """The histories of all cards, or of one. Anki keeps the log entries of deleted cards;
    they don't count."""
    one = "" if cid is None else f"where id = {int(cid)}"
    rows = col.db.all(
        "select cid, id, ease, type, ivl, lastIvl, factor from revlog "
        f"where cid in (select id from cards{one and ' ' + one}) order by cid, id"
    )
    return history.card_histories(rows, _ignore_before(col, one), _start_share(col, one))


def _training_decks(col, cfg, deck):
    """The decks whose cards will use the parameters. `deck`: that of a rule that gets
    its own, or None for the shared ones."""
    wanted = set()
    for d in col.decks.all_names_and_ids():
        rule = deck_rule(cfg, d.name)
        if deck is not None:
            use = rule is not None and rule["deck"] == deck
        else:
            use = settings_for(cfg, d.name).covered and "params" not in (rule or {})
        if use:
            wanted.add(d.id)
    return wanted


def training_searches(col, cfg, deck=None):
    """{search: [deck ids, preset name]} for the cards to fit parameters to. Every preset
    in Deck Options has a search for that, below the FSRS parameters. Anki's own optimizer
    uses it, and without one all cards that aren't suspended."""
    out = {}
    for did in _training_decks(col, cfg, deck):
        preset = preset_of(col, did)
        search = (preset.get("weightSearch") or "").strip()
        out.setdefault(search, [set(), preset["name"]])[0].add(did)
    return out


def training_histories(col, cfg, deck=None):
    """The histories to fit parameters to: of the cards that will use them, those that
    Anki's own optimizer would take."""
    home = col.db.all("select id, (case when odid then odid else did end) from cards")
    cards = set()
    for search, (decks, preset) in training_searches(col, cfg, deck).items():
        try:
            found = set(col.find_cards(search or "-is:suspended"))
        except (SearchError, InvalidInput) as e:
            raise ValueError(f"The search below the FSRS parameters in Deck Options (preset “{preset}”) has a mistake, "
                             f"so the cards to learn from can't be found: {search}\n\n{e}") from e
        cards.update(cid for cid, did in home if did in decks and cid in found)
    return {cid: h for cid, h in read_histories(col).items() if cid in cards}


def fuzz_range(ivl):
    """(shortest, longest) whole days for an interval; as in the scheduler script."""
    if ivl < 2.5:
        return max(1, round(ivl)), max(1, round(ivl))
    delta = 1.0
    for lo, hi, f in ((2.5, 7, 0.15), (7, 20, 0.1), (20, float("inf"), 0.05)):
        delta += f * max(min(ivl, hi) - lo, 0)
    return max(2, round(ivl - delta)), round(ivl + delta)


# ---------------------------------------------------------------- rebuild

def _forget_old_mark(card, h):
    """i7 belongs to the answer that the stored state is from. If that isn't the last one of the
    history, the last one got its date without the script."""
    data, found, revs = _load_cd(card), card_state(card), h["revs"]
    if "i7" in data and not (
            found and -2 <= revs[-1][0] / 1000 - found[1] <= STALE_SLACK_SECS
            and (len(revs) < 2 or found[1] > revs[-2][0] // 1000)):
        del data["i7"]
        card.custom_data = _dump_cd(data)


def _store_state(card, st, last_ms):
    """Put an FSRS-7 state into the card's customData, with fewer digits if needed (like
    the script): "same" or "changed". No room for it: "full", or "dropped" if there was an
    older state, which would be wrong from now on."""
    data = _load_cd(card)
    data.update(s7=st[0], f7=st[1], d7=st[2], t7=last_ms // 1000)
    encoded = fitting(data)
    if encoded is None:
        return "dropped" if strip_card_keys(card) else "full"
    if encoded == card.custom_data:
        return "same"
    card.custom_data = encoded
    return "changed"


def own_state(col, card, h):
    """The FSRS-7 state stored in a card whose history is incomplete (or None), if it belongs to
    the last answer. FSRS-7 calculated it from what it knew then. The log only says when the card
    was to come back, which is less: that interval could be for any desired retention."""
    found = card_state(card)
    if found is None or h and h["complete"]:
        return None
    last = col.db.all(
        f"select id, type = 4 and factor = 0 from revlog where cid = ? and ({ANSWERED} or (type = 4 and factor = 0)) "
        "order by id desc limit 2", card.id)
    if not last or last[0][1] or not -2 <= last[0][0] / 1000 - found[1] <= STALE_SLACK_SECS:
        return None
    if len(last) > 1 and last[1][0] / 1000 >= found[1]:
        return None
    # more answers in the log than the card counted: two devices answered it before they synced
    return found[0] if card.reps >= col.db.scalar(f"select count() from revlog where cid = ? and {ANSWERED}", card.id) else None


def state_of(col, card, h, w):
    """What FSRS-7 knows about a card after its last answer."""
    return own_state(col, card, h) or history.replay(fsrs7, w, h)


def fitting(data):
    """customData with an FSRS-7 state as text, with as many digits as Anki's limit of
    100 bytes leaves room for. None: with no digits at all. i7 goes before any digit does."""
    if "i7" in data:
        encoded = _dump_cd(dict(data, **{k: float(f"{data[k]:.5g}") for k in ("s7", "f7", "d7")}))
        if len(encoded.encode()) <= 100:
            return encoded
        data = {k: v for k, v in data.items() if k != "i7"}
    for digits in (5, 4, 3):
        encoded = _dump_cd(dict(data, **{k: float(f"{data[k]:.{digits}g}") for k in ("s7", "f7", "d7")}))
        if len(encoded.encode()) <= 100:
            return encoded
    return None


def in_deck(name, within):
    """Is a deck `within` or one of its subdecks? None: every deck."""
    return within is None or name == within or name.startswith(within + "::")


def dates_set_by_hand(col):
    """Cards whose date was set by hand after their last answer. (An answer in a filtered
    deck that doesn't reschedule leaves the date alone.)"""
    return set(col.db.list("select cid from revlog where not (type = 3 and factor = 0) "
                           "group by cid having max(id) = max(case when type = 4 then id end)"))


def new_dates(cards, today, balancer):
    """{card: (due day, interval)} for `cards` [(card, home deck, FSRS-7's interval, days since its
    last answer, whether to spread dates out, maximum interval)]. The day is counted from the last
    answer. `balancer`: a balance.Balancer, or None to choose days without looking at the others."""
    ranges = []
    for cid, did, ivl, since, spread, longest in cards:
        lo, hi = fuzz_range(ivl) if spread else [max(1, round(ivl))] * 2
        ranges.append((cid, did, min(lo, longest), min(hi, longest), since))
    if balancer:
        ivls = balancer.place(ranges)
    else:
        ivls = {cid: random.Random(cid).randint(lo, hi) for cid, _, lo, hi, _ in ranges}
    # day 0, the collection's first day, would mean "no date" in a filtered deck
    return {cid: (today - since + ivls[cid] or 1, ivls[cid]) for cid, _, _, _, since in ranges}


def days_since(last_ms, cutoff_ms):
    return max(0, (cutoff_ms - last_ms) // MS_PER_DAY)


HORIZONS = (0, 7, 30)  # days from today


def planned_moves(col, cfg, progress=None):
    """What rebuild_states(reschedule=True) needs to know (reads only): `cards` [(deck, date set
    by hand, due day now, interval now, what new_dates wants)], `today`, `balancer`."""
    hists, by_hand = read_histories(col), dates_set_by_hand(col)
    today, cutoff_ms = col.sched.today, col.sched.day_cutoff * 1000
    decks = {d.id: (d.name, settings_for(cfg, d.name)) for d in col.decks.all_names_and_ids()}
    cards = col.db.all(
        "select id, (case when odid then odid else did end), (case when odid then odue else due end), ivl "
        "from cards where type = ? and queue != ?", TYPE_REVIEW, QUEUE_SUSPENDED)
    moves = []
    for n, (cid, did, old, old_ivl) in enumerate(cards):
        if progress and n % 200 == 0:
            progress(n, len(cards))
        name, deck = decks.get(did) or ("", settings_for(cfg, ""))
        if cid in hists and deck.covered:
            h = hists[cid]
            st = history.replay(fsrs7, deck.params, h) if h["complete"] else state_of(col, col.get_card(cid), h, deck.params)
            moves.append((name, cid in by_hand, old, old_ivl, (
                cid, did, interval_for(deck, st), days_since(h["revs"][-1][0], cutoff_ms),
                cfg["fuzz"], deck.max_interval)))
    return SimpleNamespace(cards=moves, today=today, balancer=balance.Balancer(col) if balance.is_on(col, cfg) else None)


def decks_of_moves(moves):
    """The decks with such cards, and their parents."""
    found = set()
    for name in {m[0] for m in moves.cards}:
        parts = name.split("::")
        found.update("::".join(parts[:i]) for i in range(1, len(parts) + 1))
    return sorted(found - {""}, key=lambda name: name.lower().split("::"))


def effect_of_moves(moves, within=None, keep_manual=False):
    """Counts for a deck: cards, earlier, later, changed, and now/after: how many are
    due by each of HORIZONS."""
    out = SimpleNamespace(cards=0, earlier=0, later=0, changed=0, now=[0] * len(HORIZONS), after=[0] * len(HORIZONS))
    mine = [m for m in moves.cards if in_deck(m[0], within)]
    dates = new_dates([m[4] for m in mine if not (m[1] and keep_manual)], moves.today, moves.balancer)
    for _, _, old, old_ivl, wanted in mine:
        due, ivl = dates.get(wanted[0], (old, old_ivl))
        out.cards += 1
        out.earlier += due < old
        out.later += due > old
        out.changed += (due, ivl) != (old, old_ivl)
        for i, days in enumerate(HORIZONS):
            out.now[i] += old - moves.today <= days
            out.after[i] += due - moves.today <= days
    return out


def rebuild_states(col, cfg, reschedule=False, keep_manual=False, progress=None, within=None):
    """Replay every card's history with FSRS-7 into customData. One undo step.

    `reschedule`: also give review cards FSRS-7's interval, counted from their last
    answer, like Anki's "Reschedule cards on change" and FSRS Helper. A card whose
    interval is over by then is overdue by exactly that much. Suspended cards keep
    their dates. The review log isn't touched.
    `keep_manual`: except cards whose date was set by hand after their last answer.
    `within`: only the cards of this deck and its subdecks.
    `progress(done, total)` may raise to cancel: nothing is written before the end."""
    hists = read_histories(col)
    deck_names = {d.id: d.name for d in col.decks.all_names_and_ids()}
    today, cutoff_ms = col.sched.today, col.sched.day_cutoff * 1000
    by_hand = dates_set_by_hand(col) if reschedule and keep_manual else set()
    out = SimpleNamespace(count=0, skipped=0, moved=0, kept=0, due_before=0, due_after=0)
    changed, moving = {}, {}
    for n, (cid, h) in enumerate(hists.items()):
        if progress and n % 200 == 0:
            progress(n, len(hists))
        card = col.get_card(cid)
        name = deck_names.get(card.odid or card.did, "")
        deck = settings_for(cfg, name)
        if not deck.covered or not in_deck(name, within):
            continue
        st, last = own_state(col, card, h), h["revs"][-1][0]
        if st is not None:
            stored = "same"
        else:
            st = history.replay(fsrs7, deck.params, h)
            before = card.custom_data
            _forget_old_mark(card, h)
            stored = _store_state(card, st, last)
            if stored == "same" and card.custom_data != before:
                stored = "changed"
        if stored in ("changed", "dropped"):
            changed[cid] = card
        out.count += stored == "changed"
        out.skipped += stored in ("full", "dropped")
        if not reschedule or card.type != TYPE_REVIEW or card.queue == QUEUE_SUSPENDED:
            continue
        field = "odue" if card.odid else "due"  # in a filtered deck: the date to return to
        old = getattr(card, field)
        out.due_before += old <= today
        if cid in by_hand:
            out.kept += 1
        else:
            moving[cid] = card, (cid, card.odid or card.did, interval_for(deck, st),
                                 days_since(last, cutoff_ms), cfg["fuzz"], deck.max_interval)
            continue
        out.due_after += old <= today

    if moving:
        balancer = balance.Balancer(col) if balance.is_on(col, cfg) else None
        for cid, (due, ivl) in new_dates([wanted for _, wanted in moving.values()], today, balancer).items():
            card = moving[cid][0]
            field = "odue" if card.odid else "due"
            old = getattr(card, field)
            if (old, card.ivl) != (due, ivl):
                setattr(card, field, due)
                card.ivl = ivl
                changed[cid] = card
            if mark_dated(card, ivl):
                changed[cid] = card
            out.moved += old != due
            out.due_after += due <= today

    # cards whose history no longer counts (e.g. reset to new) lose stale states
    for card in cards_with_states(col):
        if (card.id not in hists and in_deck(deck_names.get(card.odid or card.did, ""), within)
                and own_state(col, card, None) is None and strip_card_keys(card)):
            changed[card.id] = card
            out.count += 1

    undo = col.add_custom_undo_entry("Move cards to FSRS-7 dates" if reschedule else "Repair FSRS-7 data")
    if changed:
        col.update_cards(list(changed.values()))
    out.changes = col.merge_undo_entries(undo)
    return out


# ---------------------------------------------------------------- check

def check_collection(col, progress=None):
    """Compare every card with its review history and explain what is due (read only).

    Returns: problems [text], cards (compared), wrong (of those, how many would come
    back at a clearly different time), decks {name: learning, reviews, recall and wanted (sums
    over them), dated (due cards whose date FSRS-7 chose), early (reviews due before FSRS-7 would show them), retention, anki_retention},
    only (not all decks are looked at), unknown (due cards without a usable history)."""
    cfg, now = get_config(col), time.time()
    today, cutoff = col.sched.today, col.sched.day_cutoff
    on = cfg["enabled"] and (installed_in_collection(col) or col.get_config(CONFIG_KEY, None) is not None)  # (or never switched on)
    out = SimpleNamespace(problems=[], cards=0, wrong=0, missing=0, decks={}, enabled=on, only=cfg["onlyListedDecks"], unknown=0)
    problem = validate(cfg)
    if problem:
        out.problems.append(f"The settings can't be used: {problem}")
        return out
    if on and build_block(cfg) not in (col.get_config(SCRIPT_KEY, "") or ""):
        out.problems.append("The scheduler in your collection doesn't match the settings. "
                            "Open Settings and save them again.")
    if on and other_scheduling_code(col):
        out.problems.append("Other code in the custom scheduling field overrides FSRS-7's intervals.")
    names = {d.id: d.name for d in col.decks.all_names_and_ids()}
    hists, anki_retention, by_hand = read_histories(col), {}, dates_set_by_hand(col)
    for n, cid in enumerate(col.db.list("select id from cards where type != 0")):
        if progress and n % 200 == 0:
            progress(n, len(hists))
        card, h = col.get_card(cid), hists.get(cid)
        home = card.odid or card.did
        name = names.get(home, "")
        deck = settings_for(cfg, name)
        if not deck.covered:
            continue
        learning = (card.queue == 1 and card.due <= now) or (card.queue == 3 and card.due <= today)
        review = card.queue == 2 and card.due <= today
        if h is None:
            out.unknown += learning or review
            continue
        found, last = card_state(card), h["revs"][-1][0] / 1000
        st = state_of(col, card, h, deck.params)
        ivl = interval_for(deck, st)
        out.cards += 1
        if found is None:
            out.missing += 1
        elif h["complete"]:
            stored = interval_for(deck, found[0])
            out.wrong += abs(stored - ivl) > max(0.5, 0.15 * ivl)
        if not learning and not review:
            continue
        if home not in anki_retention:
            anki_retention[home] = anki_options(col, home).retention
        d = out.decks.setdefault(name, SimpleNamespace(
            learning=0, reviews=0, recall=0.0, wanted=0.0, dated=0, early=0, retention=deck.retention, anki_retention=anki_retention[home]))
        d.learning += learning
        d.reviews += review
        d.dated += dated_by_fsrs7(card) and cid not in by_hand
        d.wanted += retention_for(deck, found[0] if found else st)
        d.recall += fsrs7.retrievability(deck.params, max(0.0, (now - last) / 86400), found[0] if found else st)
        shortest = min(fuzz_range(ivl)[0], deck.max_interval)
        # (in a filtered deck `due` is only the place in it)
        d.early += review and not card.odid and today - max(0, int((cutoff - last) // 86400)) + shortest > today
    return out


# ---------------------------------------------------------------- automatic upkeep
# Other tools can wipe customData (e.g. FSRS Helper's "Clear custom data") or
# edit the review log (e.g. FSRS Helper's "Remedy Hard misuse"). These keep the
# FSRS-7 states in step with the review history. They only write our own
# customData keys and make no undo entry: the states are derived data.

def _histories_for(col, cids):
    rows, ignore, share = [], {}, {}
    cids = list(cids)
    for i in range(0, len(cids), 500):
        chunk = ",".join(str(int(c)) for c in cids[i:i + 500])
        rows += col.db.all(
            "select cid, id, ease, type, ivl, lastIvl, factor from revlog "
            f"where cid in ({chunk}) order by cid, id")
        ignore.update(_ignore_before(col, f"where id in ({chunk})"))
        share.update(_start_share(col, f"where id in ({chunk})"))
    return history.card_histories(rows, ignore, share)


# Review log rows that are answers, as Anki's FSRS counts them: not Manual /
# Rescheduled entries (rating 0), not damaged ratings and not cramming in filtered decks.
ANSWERED = "ease between 1 and 4 and not (type = 3 and factor = 0)"
# The scheduling script stamps t7 when the card is shown; it is answered later.
STALE_SLACK_SECS = 3600


def _t7_from_row(data):
    """t7 of the FSRS-7 state stored in a cards.data value, or None."""
    try:
        cd = json.loads(json.loads(data).get("cd") or "{}")
        return float(cd["t7"]) if "s7" in cd else None
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def stale_state_cids(col):
    """Cards whose stored FSRS-7 state doesn't belong to their last answer: older,
    if they were answered where the scheduling script didn't run (a client without
    custom scheduling), or while FSRS-7 was paused or the deck wasn't covered;
    newer, if that answer was deleted from the log."""
    last = dict(col.db.all(f"select cid, max(id) from revlog where {ANSWERED} group by cid"))
    out = []
    for cid, data in col.db.all("select id, data from cards where data like '%s7%'"):
        t7, answered = _t7_from_row(data), last.get(cid)
        if t7 is not None and answered is not None and not -2 <= answered / 1000 - t7 <= STALE_SLACK_SECS:
            out.append(cid)
    return out


def missed_answers(col, cids):
    """Those of `cids` whose FSRS-7 state is from before their last answer or a reset, however
    short: the scheduling script doesn't run for Anki's "Grade Now", for example. (A state's
    time is when the card was shown for that answer, so later than the answer before.)"""
    these, latest, reset = ",".join(str(int(c)) for c in cids), {}, {}
    for cid, rid, kind in col.db.all(
            f"select cid, id, type from revlog where cid in ({these}) and ({ANSWERED} or (type = 4 and factor = 0)) order by id"):
        if kind == 4:
            reset[cid] = rid / 1000
        latest[cid] = (latest.get(cid, (0, 0))[1], rid / 1000)
    out = set()
    for cid, data in col.db.all(f"select id, data from cards where id in ({these}) and data like '%s7%'"):
        t7 = _t7_from_row(data)
        if t7 is not None and max(latest.get(cid, (0, 0))[0], reset.get(cid, 0)) > t7 - 2:
            out.add(cid)
    return out


def catch_up(col, cfg, since):
    """Right after an operation: the FSRS-7 states of cards that were answered or reset in it
    without the scheduling script. Becomes part of the operation's own undo step.
    `since`: newest log entry before it. Returns whether cards were changed."""
    cids = col.db.list(f"select distinct cid from revlog where id > ? and ({ANSWERED} or (type = 4 and factor = 0))", since)
    without = col.db.list("select id from cards where type != 0 and data not like '%s7%' and id in "
                          f"({','.join(str(int(c)) for c in cids)})")  # e.g. new until now
    missed = missed_answers(col, cids) | set(without)
    cards = cards_with_wrong_state(col, cfg, missed) if missed else []
    step = col.undo_status()
    if not cards or not step.undo:
        save_derived(col, cards)
    else:
        col.update_cards(cards)
        col.merge_undo_entries(step.last_step)
    return bool(cards)


def _is_stale(col, cid, t7):
    answered = col.db.scalar(f"select max(id) from revlog where cid = ? and {ANSWERED}", cid)
    return answered is not None and answered / 1000 > t7 + STALE_SLACK_SECS


def current_state(col, card, w):
    """((s, f, d), time of the answer it reflects) for a reviewed card: the stored
    state, or the review history replayed if it is missing or stale. None for new
    cards and cards with no usable history."""
    if card.type == 0:
        return None
    found = card_state(card)
    if found is not None and not _is_stale(col, card.id, found[1]):
        return found
    h = _histories_for(col, [card.id]).get(card.id)
    if h is None:
        return None
    return history.replay(fsrs7, w, h), h["revs"][-1][0] / 1000


def missing_state_cids(col):
    """Reviewed cards (not new) that have no FSRS-7 state."""
    return col.db.list("select id from cards where type != 0 and data not like '%s7%'")


def all_state_cids(col):
    """Every card that has, or should have, an FSRS-7 state."""
    return col.db.list("select id from cards where type != 0 or data like '%s7%'")


def _nearly(found, st, last_ms):
    """A stored state that says the same as `st`, apart from rounding and the
    seconds between showing and answering a card."""
    return (found is not None and -2 <= last_ms / 1000 - found[1] <= STALE_SLACK_SECS
            and all(abs(a - b) <= 0.03 * b for a, b in zip(found[0][:2], st))
            and abs(found[0][2] - st[2]) <= 0.1)


def cards_with_wrong_state(col, cfg, cids, outdated=()):
    """Those of `cids` whose FSRS-7 state isn't what their review history says, with
    the right one filled in but not saved. No usable history: no state.
    `outdated`: cards whose stored state can't be right even if it belongs to their last
    answer, because the parameters or the history changed (see own_state)."""
    hists = _histories_for(col, cids)
    deck_names = {d.id: d.name for d in col.decks.all_names_and_ids()}
    out = []
    for cid in cids:
        h = hists.get(cid)
        try:
            card = col.get_card(cid)
        except Exception:
            continue
        if cid not in outdated and own_state(col, card, h) is not None:
            continue
        if h is None:
            if strip_card_keys(card):
                out.append(card)
            continue
        deck = settings_for(cfg, deck_names.get(card.odid or card.did, ""))
        if not deck.covered:
            continue
        st, last = history.replay(fsrs7, deck.params, h), h["revs"][-1][0]
        before = card.custom_data
        _forget_old_mark(card, h)
        if not _nearly(card_state(card), st, last):
            _store_state(card, st, last)
        if card.custom_data != before:
            out.append(card)
    return out


def restore_states(col, cfg, cids, outdated=()):
    """Save the right FSRS-7 state for those of `cids` that have a wrong one. No undo
    entry: derived data."""
    changed = cards_with_wrong_state(col, cfg, cids, outdated)
    return SimpleNamespace(changes=save_derived(col, changed), count=len(changed))


def params_in_use(col, cfg):
    """{card id: id of what its state is calculated with} for reviewed cards, "" where
    FSRS-7 isn't used."""
    kinds = {}
    for d in col.decks.all_names_and_ids():
        deck = settings_for(cfg, d.name)
        share = _share_of_deck(col, d.id) if deck.covered else 1
        made_with = json.dumps(deck.params) + (f" {share:.4f}" if share != 1 else "")
        kinds[d.id] = hashlib.sha1(made_with.encode()).hexdigest()[:10] if deck.covered else ""
    return {cid: kinds.get(did, "") for cid, did in col.db.all(
        "select id, (case when odid then odid else did end) from cards where type != 0")}


def cards_to_repair(col, cfg, snapshot, thorough=False, skip=()):
    """(cards whose FSRS-7 state must be compared with their history, those of them whose
    parameters or history changed, new snapshot).

    `snapshot`: log_snapshot.Snapshot from last time, or None the first time (then
    every card is compared).
    `thorough`: also cards that were answered or came in by sync since then. Usually
    their states are right, but not if they were answered where the script didn't
    run, on two devices before a sync, or with parameters that have changed since.
    Otherwise only those that clearly have a state from before their last answer.
    `skip`: cards that couldn't get a state before."""
    cids, outdated = set(missing_state_cids(col)) - set(skip), set()
    ignore, params = ignore_dates(col), params_in_use(col, cfg)
    usn, scm = col.db.first("select usn, scm from col")
    if snapshot is None or snapshot.params is None:
        new = log_snapshot.take(col.db)
        cids.update(all_state_cids(col))
        new.sync = [usn, scm]
    else:
        changed, new = log_snapshot.compare(col.db, snapshot)
        for cid, how in changed.items():
            if how == "undone" and _in_step(col, cid):
                continue  # Anki's undo put the card's earlier state back too
            outdated.add(cid)
        outdated.update(c for c, kind in params.items() if kind and snapshot.params.get(c, kind) != kind)
        moved = [d for d in ignore.keys() | snapshot.ignore.keys() if ignore.get(d) != snapshot.ignore.get(d)]
        if moved:
            dids = ",".join(str(int(d)) for d in moved)
            outdated.update(col.db.list(
                f"select id from cards where type != 0 and (did in ({dids}) or odid in ({dids}))"))
        if thorough:
            cids |= new.answered | set(stale_state_cids(col))
            since, schema = snapshot.sync or (None, None)
            if schema != scm or since > usn:  # a full sync may have replaced everything
                cids.update(all_state_cids(col))
            else:
                cids.update(col.db.list("select id from cards where usn >= ? and type != 0", since))
            new.answered, new.sync = set(), [usn, scm]
        else:
            cids |= new.arrived | missed_answers(col, new.answered)
    new.ignore, new.params = ignore, params
    return sorted(cids | outdated), outdated, new


def _in_step(col, cid):
    """The card has no state newer than its last answer in the review log."""
    try:
        found = card_state(col.get_card(cid))
    except Exception:
        return True  # the card is gone
    answered = col.db.scalar(f"select max(id) from revlog where cid = ? and {ANSWERED}", cid)
    return found is None or (answered is not None and found[1] <= answered / 1000 + 2)


def why_not_fsrs7(col, card):
    """Why FSRS-7 isn't meant to schedule the card being shown ("" if it is)."""
    cfg = get_config(col)
    if not cfg.get("enabled") or not installed_in_collection(col):
        return "FSRS-7 is off"
    name = col.decks.name(card.odid or card.did)
    if not settings_for(cfg, name).covered:
        return f"“{name}” isn't one of your FSRS-7 decks"
    if card.odid and not col.decks.get(card.did).get("resched", True):
        return "this filtered deck doesn't reschedule"
    return ""


def why_not_scheduled(card, shown_at):
    """`card` as saved after an answer: "" if FSRS-7 scheduled it, else the problem.
    The script stamps the state's time when the card is shown."""
    found = card_state(card)
    if found is not None and found[1] >= int(shown_at) - 5:
        return ""
    if found is None and len(card.custom_data.encode()) > 40:
        return "another add-on's data leaves no room for its FSRS-7 state"
    return "Anki's own interval was used"


def active_settings(col):
    """The settings if FSRS-7 schedules this collection, else None. Without the script it
    doesn't: it was never switched on (then there are no settings, and the standard ones
    say "on"), or something took the script out."""
    cfg = get_config(col)
    return cfg if cfg["enabled"] and installed_in_collection(col) else None


def card_fsrs7_interval(col, card, cfg=None):
    """FSRS-7's interval in days (from the last answer, at the configured
    retention, capped at the maximum interval) for a card, or None when FSRS-7
    is off, the card isn't covered, or it has no review history."""
    cfg = cfg or active_settings(col)
    if not cfg or not cfg.get("enabled"):
        return None
    deck = settings_for(cfg, col.decks.name(card.odid or card.did))
    if not deck.covered:
        return None
    found = current_state(col, card, deck.params)
    if found is None:
        return None
    return min(interval_for(deck, found[0]), float(deck.max_interval))


def equivalent_power_stability(interval, retention, decay):
    """The stability that makes the FSRS-5/6 power curve
    R(t) = (1 + factor * t / S) ** decay reach `retention` after `interval` days."""
    factor = 0.9 ** (1 / decay) - 1
    return interval * factor / (retention ** (1 / decay) - 1)


# ---------------------------------------------------------------- removal

def fsrs_enabled(col):
    return bool(col.get_config("fsrs", False))


def remove_from_collection(col, forget_settings=False, by_user=True):
    """Undo everything the add-on put into the collection. One undo step.

    - our block is cut out of the custom scheduling script (your own code stays
      byte for byte);
    - s7/f7/d7/t7/i7 are removed from customData (other keys stay);
    - settings are switched off but kept (they hold your optimized parameters);
      with forget_settings only a note stays that FSRS-7 was removed, so that
      other computers with the add-on don't bring it back.
    Review log, notes and every other card field are not touched.
    """
    changed = [card for card in cards_with_states(col) if strip_card_keys(card)]

    undo = col.add_custom_undo_entry("Remove FSRS-7")
    script = col.get_config(SCRIPT_KEY, "") or ""
    had_script = BEGIN in script
    if had_script:
        col.set_config(SCRIPT_KEY, strip_block(script), undoable=True)
    saved = col.get_config(CONFIG_KEY, None)
    if saved is not None:
        cfg = dict(saved, enabled=False, removed=True)
        if forget_settings:
            cfg = {k: v for k, v in cfg.items() if k not in settings_record.content(DEFAULT_CONFIG) or k == "enabled"}
        if by_user:
            cfg["revision"] = settings_record.changed(settings_record.lineage(saved))
        if cfg != saved:
            col.set_config(CONFIG_KEY, cfg, undoable=True)
    if changed:
        col.update_cards(changed)
    return SimpleNamespace(
        changes=col.merge_undo_entries(undo), cards=len(changed), script_removed=had_script)


def migrate(col):
    """Bring settings saved by an older version up to date."""
    saved = col.get_config(CONFIG_KEY, None)
    version = (saved or {}).get("schemaVersion", 1)
    if saved is None or version >= SCHEMA_VERSION:
        return
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(saved)
    if version < 3 and cfg.get("optimizerEpochs") == 5:
        cfg["optimizerEpochs"] = 9  # the old default; fsrs-rs trains FSRS-7 for 9 epochs
    if version < 4 and cfg.get("optimizerMaxReviews") == 200000:
        cfg["optimizerMaxReviews"] = DEFAULT_CONFIG["optimizerMaxReviews"]  # was low for speed
    if version < 5:  # fractions were accepted, but Anki rejects intervals that aren't whole
        for key in ("maxInterval", "minLearningSecs", "optimizerEpochs", "optimizerMaxReviews"):
            if _num(cfg.get(key)):
                cfg[key] = max(1, int(cfg[key]))
    if version < 8:  # parameters outside fsrs-rs's bounds were accepted
        for holder in [cfg] + [r for r in cfg.get("decks", []) if "params" in r]:
            if isinstance(holder["params"], list) and len(holder["params"]) == 34 and _params_problem(holder["params"]):
                holder["params"] = optimizer.clip([x if _num(x) else 0.0 for x in holder["params"]])
    cfg["schemaVersion"] = SCHEMA_VERSION
    col.set_config(CONFIG_KEY, cfg)


def card_fsrs7_info(col, card, cfg=None):
    """FSRS-7 numbers for one card (read only)."""
    cfg = cfg or get_config(col)
    deck = settings_for(cfg, col.decks.name(card.odid or card.did))
    w = deck.params
    found = current_state(col, card, w)
    if found is None:
        return None
    st, t7 = found
    elapsed = max(0.0, (time.time() - t7) / 86400)
    long, short = fsrs7.apart(w, st)
    return {
        "stability": fsrs7.s90(w, st),
        "long": long,
        "short": short,
        "difficulty": st[2],
        "retrievability": fsrs7.retrievability(w, elapsed, st),
        "interval": min(max(interval_for(deck, st), cfg["minLearningSecs"] / 86400), deck.max_interval),
        "retention": retention_for(deck, st),
        "last_answer": t7,
    }
