"""FSRS-7 Sync: FSRS-7 scheduling for stock Anki, synced to every device.

The FSRS-7 maths and your settings live in the collection's custom scheduling
script, which syncs and which AnkiDroid and AnkiMobile run too; each card's
FSRS-7 state lives in its customData. See collection_ops.py for exactly what is
written, and "Remove FSRS-7 completely" for taking it all out again.

Copyright (C) 2026 Artifter. License: GNU AGPL, version 3 or later (see LICENSE).
"""
import hashlib
import html
import json
import os
import time

from aqt import dialogs, gui_hooks, mw, utils
from aqt.operations import CollectionOp, QueryOp
from aqt.reviewer import RefreshNeeded
from aqt.qt import (
    Qt, QTimer,
    QAction, QCheckBox, QDialog, QDialogButtonBox, QLabel, QMenu, QVBoxLayout,
)

from . import collection_ops as ops
from . import balance, helper_compat, insights, log_snapshot, main_screen, names, optimizer, second_copy, settings_record, training
from .insights_tab import CardInfo
from .move_dialog import RescheduleDialog
from .names import cards
from .pick import pick
from .progress_window import ProgressDialog
from .settings_dialog import SettingsDialog

ADDON_MODULE = __name__


# Messages must name their parent window. Without one, Anki attaches them to the
# active window, which right after an operation can be its progress window. Anki
# (24.11+) deletes that window up to half a second later, together with everything
# attached to it, and deleting an open message crashes Anki.
# They are plain text: a deck can be called "<b>Biology</b>".

def askUser(text, parent=None, **kwargs):
    if Qt.mightBeRichText(text):
        text = html.escape(text).replace("\n", "<br>")
    return utils.askUser(text, parent=parent or mw, **kwargs)


def showInfo(text, parent=None, textFormat="plain", **kwargs):
    return utils.showInfo(text, parent=parent or mw, textFormat=textFormat, **kwargs)


def showWarning(text, parent=None, textFormat="plain", **kwargs):
    return utils.showWarning(text, parent=parent or mw, textFormat=textFormat, **kwargs)


def tooltip(text, parent=None, **kwargs):
    return utils.tooltip(text, parent=parent or mw, **kwargs)


def addon_id():
    return mw.addonManager.addonFromModule(ADDON_MODULE)


def get_config():
    """The settings; before the first time they are saved, what they should start with."""
    if "retention" not in (mw.col.get_config(ops.CONFIG_KEY, None) or {}):
        return ops.first_config(mw.col)
    return ops.get_config(mw.col)


def blocked_by_newer_version():
    """Changing settings here would replace the newer script of another computer."""
    prepare_change()
    if not ops.newer_elsewhere(mw.col):
        return False
    showWarning(NEWER_ELSEWHERE + (NEWER_ON if is_on() else NEWER_OFF))
    return True


NEWER_ELSEWHERE = (
    "A newer version of FSRS-7 Sync set up this collection, probably on another computer. Please update "
    "the add-on on this computer too. If it is up to date, look in Tools › Add-ons whether an older copy "
    "is installed as well, and delete that one.\n\n")
NEWER_ON = ("Until then your cards are still scheduled with FSRS-7, but this version can't change its settings, "
            "optimize, or repair card data. Switching FSRS-7 off and removing it still work.")
NEWER_OFF = "Until then this version can't switch FSRS-7 on or change its settings."


# ---------------------------------------------------------------- settings

def on_settings():
    if blocked_by_newer_version():
        return
    names = [d.name for d in mw.col.decks.all_names_and_ids(include_filtered=False)]
    d = SettingsDialog(mw, get_config(), names)
    cfg = d.value() if d.exec() else None
    d.deleteLater()  # else Anki's window keeps it until Anki closes
    if cfg:
        apply_settings(cfg)
    if d.wanted:
        dialogs.open("Browser", mw, search=("cid:" + ",".join(str(cid) for cid in d.wanted),))


def refresh_main_screen():
    if getattr(mw, "state", None) == "deckBrowser":
        mw.deckBrowser.refresh()  # with or without the graph


def apply_settings(cfg):
    was_on = is_on()
    ops.save_settings(mw.col, cfg)
    remember_settings()
    refresh_main_screen()
    if not cfg["enabled"]:
        tooltip("FSRS-7 is off. Sync to turn it off on your other devices." if was_on else "FSRS-7 settings saved.")
        return
    warn_other_scheduler()
    tooltip("FSRS-7 settings saved. Sync to send them to your other devices." if was_on else
            "FSRS-7 is on. Sync to use it on your other devices too.")
    _upkeep["said"] = time.time()
    run_upkeep(thorough=True)  # states follow the parameters, newly covered decks get theirs


# ---------------------------------------------------------------- optimizer

def on_optimize():
    if blocked_by_newer_version():
        return
    cfg, first = get_config(), not ops.installed_in_collection(mw.col) and get_config()["enabled"]
    targets = training.targets(cfg)
    target, ok = pick(
        mw, names.ADAPT, "FSRS-7 learns from your past reviews how fast you forget.\n\nUse the reviews of:", targets)
    if not ok:
        return
    deck = None if target == targets[0] else target

    def show(used, done, total, left):
        mw.taskman.run_on_main(lambda: mw.progress.update(
            label=f"Optimizing FSRS-7 on {used}… about {left} s left", value=done, max=total))

    def done(res):
        if res.same:
            showInfo(training.up_to_date(res))
            return
        question = training.question(res)
        if question and not askUser(question, defaultno=True):
            return
        cfg2 = get_config()
        if deck is None:
            cfg2["params"] = res.params
        else:
            for r in cfg2["decks"]:
                if r["deck"] == deck:
                    r["params"] = res.params
        ops.save_settings(mw.col, cfg2)
        remember_settings()
        showInfo(("This also switched FSRS-7 on.\n\n" if first else "") +
                 (f"Optimized on {res.used}. {res.instead} They are saved for {target}." if res.instead else
                  f"New FSRS-7 parameters saved for {target}, from {res.used}. Log loss {res.before:.4f} → {res.after:.4f}, "
                  "lower is better.") +
                 (f"\n\nYour next answers use them. Cards that are already scheduled keep their "
                  f"dates. To move them too, use “{names.MOVE}”." if cfg2["enabled"] else
                  "\n\nFSRS-7 is off. It uses them when you switch it on again."))
        run_upkeep(thorough=True)  # the cards' states follow the parameters

    def failed(err):
        if isinstance(err, optimizer.Cancelled):
            tooltip("Optimization cancelled.")
        else:
            showWarning(str(err) + (f" To use FSRS-7, choose “{names.SWITCH_ON}”."
                                    if isinstance(err, training.TooFew) and not is_on() else ""))

    QueryOp(parent=mw, op=lambda col: training.train(col, cfg, deck, mw.progress.want_cancel, show),
            success=done).failure(failed).with_progress("Optimizing FSRS-7…").run_in_background()


# ---------------------------------------------------------------- rebuild

SYNC_FIRST = ("Sync your other devices before you start: Anki keeps the newer copy of a card changed on "
              "two devices, so answers given elsewhere and not yet synced would be overridden.")


def blocked_while_off():
    """While FSRS-7 is off or removed, its data shouldn't come back by the side door."""
    if get_config()["enabled"]:
        return False
    showInfo(f"FSRS-7 is off. Choose “{names.SWITCH_ON}” first.")
    return True


def first_use():
    return "" if ops.installed_in_collection(mw.col) else "This also switches FSRS-7 on.\n\n"


def run_reschedule():
    if blocked_by_newer_version() or blocked_while_off():
        return
    d = RescheduleDialog(mw, get_config(), first_use() + SYNC_FIRST, bool(first_use()))
    choice = d.choice() if d.exec() else None
    d.deleteLater()
    if choice:
        deck, keep_manual = choice
        rebuild(reschedule=True, keep_manual=keep_manual, within=deck)


def run_rebuild():
    if not blocked_by_newer_version() and not blocked_while_off() and askUser(
            "Calculate what FSRS-7 knows about every card again from your review history?\n\nThis is only needed "
            f"if “{names.CHECK}” finds a problem. Due dates don't change. Edit › Undo reverts it.\n\n" + first_use() + SYNC_FIRST):
        rebuild()


def rebuild(reschedule=False, keep_manual=False, within=None):
    cfg = get_config()
    if not ops.installed_in_collection(mw.col):
        ops.save_settings(mw.col, cfg)  # first use: switch the scheduler on as well
        remember_settings()

    def done(out):
        if reschedule:
            msg = (f"{cards(out.moved)}{f' of “{within}”' if within else ''} moved to {'its FSRS-7 date' if out.moved == 1 else 'their FSRS-7 dates'}.\n\n"
                   f"Review cards due today or overdue: {out.due_after:,} (before: {out.due_before:,}).")
            if out.kept:
                msg += f"\n{cards(out.kept)} kept the date you set by hand."
        else:
            msg = f"FSRS-7 data repaired: {cards(out.count)} updated."
        if out.skipped:
            msg += f"\nNo room for the FSRS-7 state on {cards(out.skipped)} (customData of another add-on)."
        showInfo(msg + "\n\nSync to send the changes to your other devices.")

    shown = time.time()

    def progress(done, total):
        nonlocal shown
        if mw.progress.want_cancel():
            raise optimizer.Cancelled()
        if time.time() - shown > 0.25:
            shown = time.time()
            label = f"{'Moving your cards' if reschedule else 'Repairing FSRS-7 data'}… {done:,} of {total:,} cards"
            mw.taskman.run_on_main(lambda: mw.progress.update(label=label, value=done, max=total))

    def failed(err):
        if isinstance(err, optimizer.Cancelled):
            tooltip("Cancelled. No card was changed.")
        else:
            showWarning(f"No card was changed: {err}")

    CollectionOp(mw, lambda col: ops.rebuild_states(col, cfg, reschedule, keep_manual, progress, within)).success(
        done).failure(failed).run_in_background()


def check_report(out):
    """What ops.check_collection found, in words."""
    lines = []
    if not out.enabled:
        out.missing = out.wrong = 0  # FSRS-7 looks at every card when it is switched on
    if out.missing:
        out.problems.append(f"{cards(out.missing)} without an FSRS-7 state.")
    if out.wrong:
        out.problems.append(f"{cards(out.wrong)} with an FSRS-7 state that doesn't fit the review history.")
    if out.missing or out.wrong:
        out.problems.append(f"“{names.REPAIR}” fixes that.")
    if out.problems:
        lines += ["PROBLEMS"] + out.problems
    elif out.cards:
        lines += [f"Everything is right. {cards(out.cards)} compared with the review history."]
    else:
        lines += ["There are no studied cards to check yet."]
    if not out.enabled:
        lines += ["", "FSRS-7 is off: Anki schedules your cards."]
    if out.only:
        lines += ["", names.ONLY]
    lines += ["", "DUE NOW"] + ([] if out.decks or out.unknown else ["Nothing."])
    percent = lambda x: f"{x * 100:.3g}%"  # noqa: E731  (half percents can be set)
    early = due = dated = 0
    for name, d in sorted(out.decks.items()):
        n = d.learning + d.reviews
        early, due, dated = early + d.early, due + n, dated + d.dated
        lines.append(f"{name}: {d.reviews:,} review{'' if d.reviews == 1 else 's'}, {d.learning:,} learning. You would remember about "
                     f"{d.recall / n:.0%} of them now (your target: {percent(round(d.wanted / n, 3))}).")
        if out.enabled and d.anki_retention and abs(d.anki_retention - d.retention) > 0.001:
            lines.append(f"    Deck Options say {percent(d.anki_retention)} desired retention, but FSRS-7 uses the "
                         f"{percent(d.retention)} from the add-on's settings.")
    if out.unknown:
        lines += [f"{cards(out.unknown)} without a review history that FSRS-7 can use."]
    if out.decks and not out.enabled:
        lines += ["", "Your daily limits can hide some of these cards."]
    elif out.decks:
        lines += ["", "Learning cards are cards you studied a short while ago. FSRS-7 brings them back after "
                  "minutes or hours, also at night. They wait if you leave them.",
                  "Your daily limits can hide some of these cards."]
    if due and out.enabled:
        lines += ["", f"{dated:,} of {cards(due)} ({dated / due:.0%}) got {'its' if due == 1 else 'their'} date from FSRS-7: these have a green ✓ "
                  "when you review them. Any others still have a date from Anki, another add-on or you."]
    if early and out.enabled:
        lines += ["", f"{early:,} of the reviews are due earlier than FSRS-7 would show them: their date was set by "
                  f"Anki or by hand. “{names.MOVE}” changes that."]
    return "\n".join(lines)


def run_check():
    def progress(cards, total):
        if mw.progress.want_cancel():
            raise optimizer.Cancelled()

    def failed(err):
        if not isinstance(err, optimizer.Cancelled):
            showWarning(f"The check failed: {err}")

    QueryOp(parent=mw, op=lambda col: ops.check_collection(col, progress),
            success=lambda out: utils.showText(check_report(out), parent=mw, title="FSRS-7 check", copyBtn=True)
            ).failure(failed).with_progress("Checking your cards…").run_in_background()


def run_progress():
    d = ProgressDialog(mw, dict(get_config(), enabled=is_on()))
    d.exec()
    d.deleteLater()


# ---------------------------------------------------------------- pause / remove

def on_resume():
    if not blocked_by_newer_version():
        apply_settings(dict(get_config(), enabled=True))


def on_pause():
    if askUser("Switch FSRS-7 off for now? Anki's own scheduler takes over on every device after the next "
               "sync. Everything is kept, so you can switch it on again at any time."):
        prepare_change()
        ops.pause(mw.col, undoable=True)
        remember_settings()
        mw.update_undo_actions()
        refresh_main_screen()
        tooltip("FSRS-7 is off. Sync to turn it off on your other devices.")


class RemoveDialog(QDialog):
    def __init__(self, parent, intro=""):
        super().__init__(parent)
        self.setWindowTitle(names.REMOVE)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            (intro + "\n\n" if intro else "") +
            "This takes out everything the add-on put into your collection:\n"
            "  • its part of the custom scheduling script (your own code there stays exactly as is)\n"
            "  • the s7/f7/d7/t7/i7 entries in card customData (other entries stay)\n"
            "Your review history, notes, intervals and Anki's own FSRS/SM-2 data are not touched.\n"
            "It can be undone with Edit › Undo. Sync afterwards so your other devices follow.\n\n"
            "Sync your other devices before you start: Anki keeps the newer copy of a card changed on\n"
            "two devices, so answers given elsewhere and not yet synced would be overridden.\n"))
        self.forget = QCheckBox("Also delete the add-on's saved settings and parameters (cannot be undone)")
        lay.addWidget(self.forget)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Remove")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


def run_remove(intro=""):
    prepare_change()
    d = RemoveDialog(mw, intro)
    agreed, forget = d.exec(), d.forget.isChecked()
    d.deleteLater()
    if not agreed:
        return False

    def done(out):
        remember_settings()
        refresh_main_screen()
        showInfo(
            f"FSRS-7 removed from this collection: {cards(out.cards)} cleaned."
            "\nSync now, then sync your other devices before you study on them. Otherwise they can "
            "bring FSRS-7 back. While the add-on is installed, it notices that and removes it again.\n\n"
            "To go back to FSRS-6: Deck Options › FSRS, Optimize, tick “Reschedule cards on change”, Save."
        )

    CollectionOp(mw, lambda col: ops.remove_from_collection(col, forget)).success(
        done).run_in_background()
    return True


def tell_about_other_profiles():
    """Without the add-on nothing takes FSRS-7 out of the collections of other profiles."""
    on = []
    for name in mw.pm.profiles():
        cfg = settings_record.load(_user_file("settings", "json", name)) if name != mw.pm.name else None
        if cfg and cfg.get("enabled"):
            on.append(f"“{name}”")
    if on:
        showInfo(f"FSRS-7 is still on in {'the profile' if len(on) == 1 else 'the profiles'} {', '.join(on)}. To switch it off or "
                 "remove it there, you need this add-on: open that profile and use Tools › FSRS-7 Sync.")


def on_remove():
    run_remove()


def _has_traces():
    col = mw.col
    return col is not None and (
        ops.installed_in_collection(col) or bool(col.db.scalar(
            "select 1 from cards where data like '%s7%' limit 1")))


def on_addons_will_delete(dialog, ids):
    if addon_id() not in ids:
        return
    tell_about_other_profiles()
    if not _has_traces():
        return
    run_remove(intro="You are deleting FSRS-7 Sync. Its scheduler still lives in your collection "
                     "and would keep running on every device. Remove it from the collection first?")


def wrap_toggle_enabled():
    mgr = mw.addonManager
    original = mgr.toggleEnabled

    def toggle(module, enable=None):
        disabling = enable is False or (enable is None and mgr.addon_meta(module).enabled)
        if module == addon_id() and disabling and mw.col is not None:
            tell_about_other_profiles()
            if ops.installed_in_collection(mw.col) and askUser("Disabling FSRS-7 Sync doesn't stop FSRS-7: its scheduler lives in your "
                       "collection and runs on every device.\n\nSwitch FSRS-7 off now too? "
                       f"(Everything is kept. To take it out, use Tools › FSRS-7 Sync › “{names.REMOVE}”.)"):
                prepare_change()
                ops.pause(mw.col)
                remember_settings()
        return original(module, enable)

    mgr.toggleEnabled = toggle


# ---------------------------------------------------------------- card info & browser

def short_time(days):
    """A time as the label on the card writes it (fsrs7_glue.js): 32s, 26m, 7.2h, 45d, 2.5y."""
    secs = days * 86400
    if secs < 60:
        return f"{max(1, round(secs))}s"
    if secs < 3600:
        return f"{round(secs / 60)}m"
    x, unit = (days * 24, "h") if days < 1 else (days, "d") if days < 365 else (days / 365, "y")
    return f"{x:.1f}{unit}" if x < 10 else f"{round(x)}{unit}"


def show_card_info(card, parent=None):
    info = ops.card_fsrs7_info(mw.col, card)
    if info is None:
        showInfo("This card has no FSRS-7 state yet. It gets one with its next answer"
                 + ("." if is_on() else f" once FSRS-7 is on (“{names.SWITCH_ON}”)."), parent=parent)
        return
    text = (
        "<b>FSRS-7</b><br>"
        f"Stability (90%): {short_time(info['stability'])}<br>"
        f"Long-term / short-term stability: {short_time(info['long'])} / {short_time(info['short'])}<br>"
        f"Difficulty: {(info['difficulty'] - 1) / 9 * 100:.0f}% ({info['difficulty']:.2f})<br>"
        f"Retrievability now: {info['retrievability'] * 100:.1f}%<br>"
        f"Interval at {info['retention'] * 100:.3g}%: {short_time(info['interval'])}<br>"
        f"Last answer: {time.strftime('%Y-%m-%d %H:%M', time.localtime(info['last_answer']))}")
    memory = insights.memory(mw.col, card.id, get_config())
    if memory is None:  # e.g. the review log is gone
        return showInfo(text, parent=parent, textFormat="rich", title="FSRS-7 card info")
    d = CardInfo(parent or mw, text, memory)
    d.exec()
    d.deleteLater()


def on_main_screen(deck_browser, content):
    try:
        if get_config()["showComingBack"] and is_on():
            content.stats = main_screen.html(mw.col) + content.stats  # right under the decks
    except Exception as e:  # never in the way of Anki's main screen
        print("FSRS-7 Sync: no graph on the main screen:", repr(e))


def on_reviewer_menu(reviewer, menu):
    if reviewer.card:
        a = menu.addAction("FSRS-7 card info")
        card = reviewer.card
        a.triggered.connect(lambda: show_card_info(card))


def on_browser_menu(browser, menu):
    if browser.card:
        a = menu.addAction("FSRS-7 card info")
        card = browser.card
        a.triggered.connect(lambda: show_card_info(card, browser))


COLUMNS = {
    "fsrs7_s90": "FSRS-7 Stability",
    "fsrs7_d": "FSRS-7 Difficulty",
    "fsrs7_r": "FSRS-7 Retrievability",
}


def on_browser_columns(columns):
    from anki.collection import BrowserColumns
    from aqt.browser import Column

    for key, label in COLUMNS.items():
        columns[key] = Column(
            key=key, cards_mode_label=label, notes_mode_label=label,
            sorting_cards=BrowserColumns.SORTING_NONE, sorting_notes=BrowserColumns.SORTING_NONE,
            uses_cell_font=False, alignment=BrowserColumns.ALIGNMENT_CENTER,
            cards_mode_tooltip="Computed by the FSRS-7 Sync add-on",
            notes_mode_tooltip="Shown in cards mode only")


def on_browser_row(item_id, is_note, row, columns):
    wanted = [i for i, c in enumerate(columns) if c in COLUMNS]
    if not wanted or is_note:
        return
    info = ops.card_fsrs7_info(mw.col, mw.col.get_card(item_id))
    if info is None:
        return
    values = {
        "fsrs7_s90": short_time(info['stability']),
        "fsrs7_d": f"{(info['difficulty'] - 1) / 9 * 100:.0f}%",
        "fsrs7_r": f"{info['retrievability'] * 100:.1f}%",
    }
    for i in wanted:
        row.cells[i].text = values[columns[i]]


# ---------------------------------------------------------------- automatic upkeep

_upkeep = {}


def reset_upkeep():
    """Forget what belongs to the profile that was open before."""
    _upkeep.clear()
    _upkeep.update(running=False, again=None, skip=set(), snapshot=None, last_quick=0,
                   newest=mw.col.db.scalar("select max(id) from revlog") or 0 if mw.col else 0)


reset_upkeep()


def _user_file(kind, ending, profile=None):
    """A file of this (or another) profile that stays on this computer."""
    name = hashlib.sha1((profile or mw.pm.name or "").encode("utf-8")).hexdigest()[:12]
    return os.path.join(mw.addonManager.addonsFolder(addon_id()), "user_files", f"{kind}_{name}.{ending}")


def _installed():
    """False once the add-on's folder was deleted: don't leave a new one behind."""
    return os.path.isdir(mw.addonManager.addonsFolder(addon_id()))


def _snapshot_path():
    return _user_file("history", "bin")  # what the review log looked like last time


def run_upkeep(thorough=False):
    """Keep FSRS-7 states in step with the review history and the parameters. See
    ops.cards_to_repair for the cards that are looked at; `thorough` at startup,
    after a sync or a change of settings.
    Looking runs in the background; only our customData keys are written,
    conflict-safe (see ops.save_derived)."""
    col = mw.col
    if not may_write():
        return
    if not _session["settled"]:
        settle_settings()
    if _upkeep["running"]:
        _upkeep["again"] = thorough or bool(_upkeep["again"])
        return
    if ops.active_settings(col) is None or ops.newer_elsewhere(col):
        return
    path, skip, last = _snapshot_path(), set(_upkeep["skip"]), _upkeep["snapshot"]

    def remember(new, old):
        parts = ("upto", "total", "ignore", "params", "answered", "sync", "marked")
        if _installed() and (old is None or any(getattr(new, p) != getattr(old, p) for p in parts)):
            try:
                new.save(path)
            except OSError as e:
                print("FSRS-7 Sync: couldn't save", path, e)
        return new

    def detect(col):
        old, cfg = last or log_snapshot.Snapshot.load(path), ops.active_settings(col)
        if cfg is None:  # (looked up here: this may have waited behind something that changed the settings)
            return [], set(), old, old, (), {}
        looked_at, outdated, new = ops.cards_to_repair(col, cfg, old, thorough, skip)
        wrong = [c.id for c in ops.cards_with_wrong_state(col, cfg, looked_at, outdated)]
        # nothing to give these: no history, or a deck FSRS-7 isn't used for
        idle = set(looked_at) & set(ops.missing_state_cids(col)) - set(wrong)
        # once: cards that got their date from FSRS-7 before that was noted
        marks = {} if new.marked else ops.dated_before_marks(col, cfg)
        for cid in wrong:
            marks.pop(cid, None)
        new.marked = True
        return wrong, idle, new if wrong or marks else remember(new, old), old, outdated, marks

    def finished(snapshot=None):
        _upkeep["running"] = False
        if snapshot is not None:
            _upkeep["snapshot"] = snapshot
        again, _upkeep["again"] = _upkeep["again"], None
        if again is not None:
            run_upkeep(again)

    def failed(err):
        print("FSRS-7 Sync upkeep failed:", err)
        finished()

    def detected(res):
        wrong, idle, new, old, outdated, marks = res
        _upkeep["skip"] = _upkeep["skip"] - set(wrong) | idle
        if not wrong and not marks:
            finished(new)
            return

        def write(col):
            cfg = ops.active_settings(col)  # None: switched off or removed meanwhile
            out = ops.restore_states(col, cfg, wrong if cfg else [], outdated)
            if cfg and marks:
                changes = ops.save_marks(col, marks)
                out.changes = out.changes if out.count else changes
            remember(new, old)
            return out

        def done(out):
            if out.count and time.time() - _upkeep.get("said", 0) > 3:  # not over a message somebody still reads
                tooltip(f"FSRS-7: updated the FSRS-7 state of {out.count} card{'s' if out.count > 1 else ''}.")
            finished(new)

        CollectionOp(mw, write).success(done).failure(failed).run_in_background()

    _upkeep["running"] = True
    QueryOp(parent=mw, op=detect, success=detected).failure(failed).run_in_background()


QUICK_CHECK_EVERY_SECS = 60


def on_state_change(new_state, old_state):
    if new_state in ("deckBrowser", "overview") and \
            time.time() - _upkeep["last_quick"] >= QUICK_CHECK_EVERY_SECS:
        _upkeep["last_quick"] = time.time()
        QTimer.singleShot(300, run_upkeep)


def refresh_reviewer(cards_changed=False, now=False):
    """Anki's review screen keeps the scheduling script it was opened with, and what the script
    made of the card it shows: refresh it if that's no longer right. As after changes of Anki's
    own, only once its window is used again (a card can play sound), or `now`."""
    if mw.state != "review" or mw.col is None or _session["syncing"]:  # (after a sync it is called again)
        return
    script, reviewer = mw.col.get_config(ops.SCRIPT_KEY, None), mw.reviewer
    if getattr(reviewer, "_state_mutation_js", script) != script:
        reviewer._reps = None  # a new page: the script's label is on the old one
    elif not cards_changed:
        return
    reviewer._state_mutation_js, reviewer._refresh_needed = script, RefreshNeeded.QUEUES
    if now or mw.isActiveWindow():
        reviewer.refresh_if_needed()


def catch_up(handler):
    """Answers and resets outside the review screen, like Anki's "Grade Now"."""
    before = _upkeep["newest"]
    newest = _upkeep["newest"] = mw.col.db.scalar("select max(id) from revlog") or 0
    if handler is not None and handler is mw.reviewer:
        return  # the scheduling script ran for this answer
    if newest <= before or not may_write() or not is_on() or ops.newer_elsewhere(mw.col):
        return
    if ops.catch_up(mw.col, get_config(), before):
        refresh_reviewer(cards_changed=True)


def follow_deck_names():
    """Deck rules keep working after their deck is renamed or moved. Becomes part
    of the rename's own undo step."""
    col = mw.col
    if not may_write():
        return
    cfg = get_config()
    if not cfg["decks"] or not ops.link_decks(col, cfg) or ops.newer_elsewhere(col):
        return
    status = col.undo_status()
    ops.save_settings(col, cfg, undoable=bool(status.undo), by_user=False)
    if status.undo:
        col.merge_undo_entries(status.last_step)


def on_operation(changes, handler):
    if changes.deck and not _session["arrived"]:  # else settle_settings does it, and passes it on
        follow_deck_names()
    if changes.card:
        catch_up(handler)
    if changes.deck or changes.config:
        refresh_reviewer()


# ---------------------------------------------------------------- did FSRS-7 schedule it?

_answers = {}


def reset_answers():
    _answers.update(card=None, shown=0, off="", failed=0, status="No card answered yet")


reset_answers()


def on_card_text(text, card, kind):
    """Anki runs the scheduling script right after this: tell it how many cards are due on the
    days it can choose from. Nothing is saved, and without it the script chooses at random."""
    if kind == "reviewQuestion":
        load = None
        try:
            if is_on() and balance.is_on(mw.col, get_config()):
                load = balance.for_script(mw.col, card, mw.reviewer.get_scheduling_context().seed)
        except Exception as e:  # the card has to be shown in any case
            print("FSRS-7 Sync: no load balancing for this card:", e)
        mw.reviewer.web.eval(f"window.fsrs7Load = {json.dumps(load)};")
    return text


def on_question(card):
    if card.id != _answers["card"]:  # Anki also shows it again after an edit; the script ran only once
        _answers.update(card=card.id, shown=time.time())
    _answers["off"] = ops.why_not_fsrs7(mw.col, card)


def on_answered(reviewer, card, ease):
    """Say so when FSRS-7 should have scheduled an answer but didn't."""
    _answers["card"] = None
    if _answers["off"]:
        _answers["status"] = f"Last answer: Anki ({_answers['off']})"
        return
    problem = ops.why_not_scheduled(card, _answers["shown"])
    if not problem:
        _answers["status"] = f"Last answer: FSRS-7 ✓ ({time.strftime('%H:%M')})"
        return
    _answers["failed"] += 1
    _answers["status"] = f"⚠ Last answer: not FSRS-7 ({problem})"
    tooltip(f"FSRS-7 didn't schedule this card: {problem}.", period=5000)

    def details(error):
        if error:
            _answers["status"] = f"⚠ Last answer: not FSRS-7 (script error: {error[:80]})"
            print("FSRS-7 Sync script error:", error)

    reviewer.web.evalWithCallback(
        "(() => { const e = window.fsrs7SyncError || ''; window.fsrs7SyncError = ''; return e; })()", details)


def warn_other_scheduler():
    """Once per distinct code: other code in the custom scheduling field that sets
    intervals runs after FSRS-7 on every device and overrides it."""
    col = mw.col
    other = ops.other_scheduling_code(col) if col is not None else None
    if not other or not ops.installed_in_collection(col):
        return
    digest = hashlib.sha1(other.encode("utf-8")).hexdigest()
    if mw.pm.profile.get("fsrs7SyncOtherCodeWarned") == digest:
        return
    mw.pm.profile["fsrs7SyncOtherCodeWarned"] = digest
    showWarning("Your custom scheduling (Deck Options › Advanced) also contains other code that "
                "sets intervals, for example the old FSRS4Anki scheduler. It runs after FSRS-7 on "
                "every device and overrides FSRS-7's intervals.\n\nTo use FSRS-7, delete that other "
                "code there and keep the part between the BEGIN FSRS7-SYNC and END FSRS7-SYNC lines.")


def patch_fsrs_helper():
    dirs = mw.addonManager.allAddons()
    patched = helper_compat.patch(lambda: mw.col, dirs, log=print)
    # an FSRS Helper version whose code this version doesn't recognise: say so once
    for d in dirs:
        name = mw.addonManager.addonName(d).lower()
        meta = mw.addonManager.addon_meta(d)
        if ("fsrs" in name and "helper" in name and meta.enabled and d not in patched
                and mw.pm.profile.get("fsrs7SyncHelperWarned") != d):
            mw.pm.profile["fsrs7SyncHelperWarned"] = d
            showWarning("FSRS-7 Sync couldn't connect to this version of FSRS Helper. Its "
                        "Reschedule and Disperse features will use Anki's FSRS-6 intervals "
                        "while FSRS-7 is on; avoid them, and turn off its automatic "
                        "rescheduling after sync.")
    return patched


# ---------------------------------------------------------------- settings and sync
# Anki lets the collection that changed last replace all settings on the other
# side. So nothing may change this collection on its own before its first sync,
# and after every sync the settings are compared with this computer's copy.

_session = {}


def reset_session():
    _session.clear()
    _session.update(synced=False, syncing=False, sync_failed=False, settled=False, in_step=False, arrived=False, warned=False, sent=False,
                    mod=mw.col.db.scalar("select mod from col") if mw.col else None)


def may_write():
    """Whether automatic changes are safe: this collection was synced since Anki
    started or never is, or it counts as changed anyway because you used it."""
    if mw.col is None or mw.col.db is None or _session["syncing"] or not mw.isEnabled():  # (Anki is closing it)
        return False
    return (_session["synced"] or not mw.pm.sync_auth()
            or mw.col.db.scalar("select mod from col") != _session["mod"])


def _record_path():
    return _user_file("settings", "json")


def _save_record(cfg):
    if _installed():
        try:
            settings_record.save(_record_path(), cfg)
        except OSError as e:
            print("FSRS-7 Sync: couldn't save", _record_path(), e)


def remember_settings(by_user=True):
    """After a change made here: keep this computer's copy and an open review screen in step."""
    refresh_reviewer(now=by_user)
    cfg = mw.col.get_config(ops.CONFIG_KEY, None)
    if cfg:
        _save_record(cfg)


def repair_settings():
    """Settings the add-on would never save (a damaged collection): take this computer's
    copy, else the standard value for what isn't usable."""
    col = mw.col
    saved = col.get_config(ops.CONFIG_KEY, None) or {}
    if "retention" not in saved or saved.get("schemaVersion", 1) < ops.SCHEMA_VERSION:
        return  # none yet, or from an older version: brought up to date first
    damage = ops.validate(dict(ops.DEFAULT_CONFIG, **saved))
    if damage is None:
        return
    mine = settings_record.load(_record_path())
    if mine and not ops.from_newer_version(mine) and ops.validate(dict(ops.DEFAULT_CONFIG, **mine)) is None:
        ops.restore_settings(col, mine)
        now = "This computer's copy of them is in place again."
    else:
        ops.restore_settings(col, get_config())
        now = f"What was damaged has its standard value again. Please look at “{names.SETTINGS}”."
    showWarning(f"The saved FSRS-7 settings were damaged: {damage}\n\n{now}")


def check_settings():
    """Put things right if a sync replaced the settings with older ones.
    Returns what to tell the user, or None."""
    repair_settings()
    col = mw.col
    mine, theirs = settings_record.load(_record_path()), col.get_config(ops.CONFIG_KEY, None)
    if mine is None or ops.from_newer_version(mine):
        return None
    if not mw.pm.sync_auth():  # then no sync did it, but a restored collection or a new profile
        if theirs is None:
            _save_record({})
        return None
    how = settings_record.compare(mine, theirs)
    if how == "older":
        ops.restore_settings(col, mine)
        return ("A sync brought back older FSRS-7 settings, probably because another device was used before "
                f"it had synced. Your newer settings are in place again: "
                f"{settings_record.differences(mine, theirs)}.")
    if how == "both":
        ours_later = settings_record.when(mine) > settings_record.when(theirs)
        if askUser(
                "The FSRS-7 settings were changed on two computers, and Anki can't combine them.\n\n"
                f"This computer: {settings_record.differences(mine, theirs)}.\n"
                f"Other computer: {settings_record.differences(theirs, mine)}.\n\n"
                f"The change on {'this' if ours_later else 'the other'} computer is the later one. "
                "Keep the settings of this computer?", defaultno=not ours_later):
            ops.save_settings(col, mine, based_on=[settings_record.lineage(mine)])
            return "The FSRS-7 settings of this computer are in place."
    return None


def sync_again():
    """Anki's sync button only opens a log while it still syncs media: wait for that."""
    if mw.col is None or not mw.isEnabled():
        return
    if mw.media_syncer.is_syncing():
        QTimer.singleShot(500, sync_again)
    else:
        mw.on_sync_button_clicked()


def offer_sync(text):
    if askUser(text + "\n\nSync again now, so your other devices get them too? Sync those devices as well "
               "before you study on them."):
        sync_again()


def prepare_change():
    """Before you change something: if there was no sync yet, at least don't build
    on settings that are older than this computer's copy."""
    if not _session["settled"] and not ops.newer_elsewhere(mw.col):
        text = check_settings()
        remember_settings()
        _session["in_step"] = True
        if text:
            showInfo(text)


def settle_settings():
    """After the first sync (or at once without one): bring the settings and the
    synced script up to date with this version of the add-on."""
    col = mw.col
    if not may_write():
        return
    _session["settled"], _session["arrived"] = True, False
    if ops.newer_elsewhere(col):
        if (is_on() and not _session["warned"]
                and not second_copy.others(mw.addonManager, addon_id())[1]):  # that one tells
            _session["warned"] = True
            mine, theirs = settings_record.load(_record_path()), col.get_config(ops.CONFIG_KEY, None)
            unused = mine and not ops.from_newer_version(mine) and settings_record.compare(mine, theirs) in ("older", "both")
            showWarning(NEWER_ELSEWHERE + NEWER_ON + (
                f"\n\nWhat you changed here isn't used until then: {settings_record.differences(mine, theirs)}." if unused else ""))
        return
    text, before = check_settings(), col.db.scalar("select mod from col")
    ops.migrate(col)
    repair_settings()
    saved = col.get_config(ops.CONFIG_KEY, None)
    if saved and "retention" in saved and ops.validate(get_config()) is None:  # else deleted on Remove
        ops.save_settings(col, get_config(), by_user=False)
    remember_settings(by_user=False)
    # e.g. a deck renamed on the phone: its rule has to reach the phone. If another
    # device syncs first, Anki's server overwrites it with the old settings again.
    corrected = col.db.scalar("select mod from col") != before
    if saved and saved.get("enabled"):
        warn_other_scheduler()
    if text and saved.get("removed"):
        # cards answered meanwhile got FSRS-7 states again
        CollectionOp(mw, lambda col: ops.remove_from_collection(col, by_user=False)).success(
            lambda out: offer_sync(text)).run_in_background()
    elif text:
        offer_sync(text)
    elif corrected and _session["synced"] and not _session["sent"]:
        _session["sent"] = True  # once in a row at most
        sync_again()
        return
    _session["sent"] = False


def on_sync_will_start():
    _session.update(syncing=True, sync_failed=False)


def watch_sync_errors():
    """`sync_did_finish` also runs when a sync failed; remember when one did."""
    import aqt.sync

    original = getattr(aqt.sync, "handle_sync_error", None)
    if original is not None:
        def handle_sync_error(*args, **kwargs):
            _session["sync_failed"] = True
            return original(*args, **kwargs)
        aqt.sync.handle_sync_error = handle_sync_error


def on_sync_did_finish():
    _session["syncing"] = False
    if not _session["sync_failed"]:
        _session["synced"] = _session["arrived"] = True
        QTimer.singleShot(500, after_sync)


def after_sync():
    settle_settings()
    refresh_reviewer()
    run_upkeep(thorough=True)


_asked_about_copies = False


def check_copies():
    """Offer to switch off another copy of this add-on on this computer. The collection stays as it is."""
    global _asked_about_copies
    mgr = mw.addonManager
    extra = second_copy.others(mgr, addon_id())[0]
    if not extra or _asked_about_copies:
        return
    _asked_about_copies = True  # else again for every profile
    if not askUser(
            "FSRS-7 Sync is installed more than once on this computer:\n\n"
            f"  •  {second_copy.describe(mgr, addon_id())} (the one to keep)\n"
            + "".join(f"  •  {second_copy.describe(mgr, folder)}\n" for folder in extra)
            + "\nThey get in each other's way: you see the menu twice and can get wrong warnings.\n\n"
            "Keep only the first one? Your cards and settings stay exactly as they are."):
        return
    for folder in extra:
        second_copy.switch_off(mgr, folder)
    showInfo("Done. Please close Anki now and open it again.\n\nAfter that you can delete the copy that is "
             "switched off, in Tools › Add-ons.")


def on_profile_open():
    check_copies()
    reset_upkeep()
    reset_session()
    reset_answers()  # they were another profile's
    mw.pm.profile.pop("fsrs7SyncRevlogBaseline", None)  # from earlier versions
    patch_fsrs_helper()
    settle_settings()
    QTimer.singleShot(3000, lambda: run_upkeep(thorough=True))


def watch_package_import():
    """A backup or another .colpkg takes the place of the whole collection: its settings count then,
    although this computer's copy is newer."""
    import aqt.import_export.importing as importing

    original = getattr(importing, "import_collection_package_op", None)
    if original is None:
        return

    def import_collection_package_op(mw_, path, success):
        def replaced():
            _save_record({})
            _session["open"] = True  # until a profile is opened (reset_session)
            success()  # opens the collection; for a backup also the profile, see on_profile_open
            if mw.col is not None and "open" in _session:
                reset_upkeep()
                reset_session()
                settle_settings()
                run_upkeep(thorough=True)
        return original(mw_, path, replaced)

    importing.import_collection_package_op = import_collection_package_op


def on_undo(changes):
    if _session["settled"] or _session["in_step"]:
        remember_settings()  # undoing "Switch off" or "Remove" is a change made here too
        refresh_main_screen()


def is_on():
    return mw.col is not None and get_config()["enabled"] and ops.installed_in_collection(mw.col)


def on_switch():
    on_pause() if is_on() else on_resume()


def setup_menu():
    menu = QMenu("FSRS-7 Sync", mw)
    menu.setToolTipsVisible(True)  # not on a Mac: its menus don't show them
    status = QAction("", mw)
    status.setEnabled(False)
    menu.addAction(status)
    menu.addSeparator()
    for label, fn, tip in [
        (names.SETTINGS + "…", on_settings, "Desired retention, single decks, and FSRS-6 and FSRS-7 compared in graphs"),
        (names.ADAPT + "…", on_optimize, "FSRS-7 learns from your reviews. Once a month is enough. Due dates stay."),
        (names.MOVE + "…", run_reschedule, "Your existing cards get the dates FSRS-7 would choose. Shows the effect first. Can be undone."),
        (names.PROGRESS + "…", run_progress, "What you remembered today, what FSRS-7 expected, and how many cards you know. Changes nothing."),
        (names.CHECK, run_check, "Is everything right, and why are these cards due? Changes nothing."),
        (None, None, None),
        (names.SWITCH_ON, on_switch, "Everything is kept while FSRS-7 is off"),
        (names.REMOVE + "…", on_remove, "Takes everything out of your collection; Anki goes on with FSRS-6"),
        (None, None, None),
        (names.REPAIR + "…", run_rebuild, f"Only needed if “{names.CHECK}” finds a problem"),
    ]:
        if label is None:
            menu.addSeparator()
            continue
        a = QAction(label, mw)
        a.setToolTip(tip)
        a.triggered.connect(lambda _=False, f=fn: f())
        menu.addAction(a)
        if fn is on_switch:
            switch = a

    def show_state():
        on = is_on()
        text = _answers["status"] if on else "FSRS-7 is off"
        if on and _answers["failed"] > 1:
            text += f" · {_answers['failed']} since Anki started"
        status.setText(text.replace("&", "&&"))  # a single one marks a shortcut
        switch.setText(names.SWITCH_OFF + "…" if on else names.SWITCH_ON)

    menu.aboutToShow.connect(show_state)
    mw.form.menuTools.addMenu(menu)


setup_menu()
wrap_toggle_enabled()
watch_sync_errors()
watch_package_import()
reset_session()
gui_hooks.profile_did_open.append(on_profile_open)
gui_hooks.sync_will_start.append(on_sync_will_start)
gui_hooks.sync_did_finish.append(on_sync_did_finish)
gui_hooks.state_did_undo.append(on_undo)
gui_hooks.state_did_change.append(on_state_change)
gui_hooks.operation_did_execute.append(on_operation)
gui_hooks.card_will_show.append(on_card_text)
gui_hooks.reviewer_did_show_question.append(on_question)
gui_hooks.reviewer_did_answer_card.append(on_answered)
gui_hooks.addons_dialog_will_delete_addons.append(on_addons_will_delete)
gui_hooks.reviewer_will_show_context_menu.append(on_reviewer_menu)
gui_hooks.deck_browser_will_render_content.append(on_main_screen)
gui_hooks.browser_will_show_context_menu.append(on_browser_menu)
gui_hooks.browser_did_fetch_columns.append(on_browser_columns)
gui_hooks.browser_did_fetch_row.append(on_browser_row)
