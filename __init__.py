"""FSRS-7 Sync: FSRS-7 scheduling for stock Anki, synced to every device.

The FSRS-7 maths and your settings live in the collection's custom scheduling
script, which syncs and which AnkiDroid and AnkiMobile run too; each card's
FSRS-7 state lives in its customData. See collection_ops.py for exactly what is
written, and "Remove FSRS-7 from collection" for taking it all out again.

Copyright (C) 2026 Artifter. License: GNU AGPL, version 3 or later (see LICENSE).
"""
import hashlib
import os
import time

from aqt import gui_hooks, mw, utils
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import (
    QTimer,
    QAction, QCheckBox, QDialog, QDialogButtonBox, QInputDialog, QLabel, QMenu, QVBoxLayout,
)

from . import collection_ops as ops
from . import helper_compat, log_snapshot, optimizer, settings_record
from .settings_dialog import SettingsDialog

ADDON_MODULE = __name__


# Messages must name their parent window. Without one, Anki attaches them to the
# active window, which right after an operation can be its progress window. Anki
# (24.11+) deletes that window up to half a second later, together with everything
# attached to it, and deleting an open message crashes Anki.

def askUser(text, parent=None, **kwargs):
    return utils.askUser(text, parent=parent or mw, **kwargs)


def showInfo(text, parent=None, **kwargs):
    return utils.showInfo(text, parent=parent or mw, **kwargs)


def showWarning(text, parent=None, **kwargs):
    return utils.showWarning(text, parent=parent or mw, **kwargs)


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
    showWarning(NEWER_ELSEWHERE)
    return True


NEWER_ELSEWHERE = (
    "Another computer set up this collection with a newer version of FSRS-7 Sync. Please update the "
    "add-on on this computer too.\n\nUntil then your cards are still scheduled with FSRS-7, but this "
    "computer can't change its settings, optimize, or repair card data. Pause and Remove still work.")


# ---------------------------------------------------------------- settings

def on_settings():
    if blocked_by_newer_version():
        return
    names = [d.name for d in mw.col.decks.all_names_and_ids(include_filtered=False)]
    d = SettingsDialog(mw, get_config(), names)
    if d.exec():
        apply_settings(d.value())


def _all_params(cfg):
    return [cfg["params"], {r["deck"]: r["params"] for r in cfg["decks"] if "params" in r}]


def _coverage(cfg):
    return [cfg["onlyListedDecks"], sorted(r["deck"] for r in cfg["decks"])]


def apply_settings(cfg):
    before = get_config()
    ops.save_settings(mw.col, cfg)
    remember_settings()
    new_params = _all_params(before) != _all_params(cfg)
    if not cfg["enabled"]:
        if new_params:
            recompute_all_states()  # the states kept for later must fit the new parameters
        tooltip("FSRS-7 is off. Sync to turn it off on your other devices." if before["enabled"]
                else "FSRS-7 settings saved.")
        return
    warn_other_scheduler()
    tooltip("FSRS-7 settings saved. Sync to send them to your other devices.")
    if new_params:
        recompute_all_states()
    elif not before["enabled"] or _coverage(before) != _coverage(cfg):
        # whatever happened while it was off or didn't cover a deck
        recompute_all_states(only_different=True, quiet=True)


# ---------------------------------------------------------------- optimizer

def _ids(ids):
    return "(" + ",".join(str(int(i)) for i in ids or [0]) + ")"


def on_optimize():
    if blocked_by_newer_version():
        return
    cfg = get_config()
    targets = ["All decks (global parameters)"] + [r["deck"] for r in cfg.get("decks", [])]
    target, ok = QInputDialog.getItem(mw, "FSRS-7 optimizer", "Optimize parameters for:", targets, 0, False)
    if not ok:
        return
    is_global = target == targets[0]
    rule = None if is_global else next(r for r in cfg["decks"] if r["deck"] == target)
    start = (rule or {}).get("params") or cfg["params"]

    def op(col):
        hists = ops.read_histories(col)
        if not is_global:
            names = {d.id: d.name for d in col.decks.all_names_and_ids()}
            dids = {did for did, n in names.items() if n == target or n.startswith(target + "::")}
            keep = set(col.db.list(
                f"select id from cards where did in {_ids(dids)} or odid in {_ids(dids)}"))
            hists = {cid: h for cid, h in hists.items() if cid in keep}
        data = optimizer.build_dataset(hists, max_reviews=int(cfg["optimizerMaxReviews"]))
        n_items = sum(len(c[0]) - 1 for c in data)
        if n_items < 400:
            raise ValueError(f"Only {n_items} usable reviews; at least 400 are needed.")
        t0 = shown = time.time()

        def progress(done, total):
            nonlocal shown
            if mw.progress.want_cancel():
                return False
            now = time.time()
            if now - shown < 0.25:
                return True
            shown = now
            eta = (now - t0) / max(done, 1) * (total - done)
            mw.taskman.run_on_main(lambda: mw.progress.update(
                label=f"Optimizing FSRS-7 on {n_items} reviews… about {int(eta)} s left",
                value=done, max=total))
            return True

        w, before, after, better = optimizer.optimize(
            data, start=start, epochs=int(cfg["optimizerEpochs"]), progress=progress,
            penalties=cfg["optimizerSchedulingPenalties"])
        return w, before, after, better, n_items

    def done(res):
        w, before, after, better, n = res
        if not better and not askUser(
                f"Optimized on {n} reviews, but the new parameters don't predict them better than your "
                f"current ones (log loss {after:.4f}, now {before:.4f}).\n\nUse the new ones anyway? "
                "Only useful if you optimized with an older version of this add-on, which didn't "
                "guard against very short same-day intervals and sudden interval jumps.",
                defaultno=True):
            return
        cfg2 = get_config()
        if is_global:
            cfg2["params"] = w
        else:
            for r in cfg2["decks"]:
                if r["deck"] == target:
                    r["params"] = w
        ops.save_settings(mw.col, cfg2)
        remember_settings()
        if askUser(f"New FSRS-7 parameters saved for {target} (log loss {before:.4f} → {after:.4f}, "
                   f"{n} reviews).\n\nRecompute every card's FSRS-7 state with them now? This "
                   "never overrides answers given on devices that haven't synced yet."):
            recompute_all_states()

    def failed(err):
        if isinstance(err, optimizer.Cancelled):
            tooltip("Optimization cancelled.")
        else:
            showWarning(str(err))

    QueryOp(parent=mw, op=op, success=done).failure(failed).with_progress(
        "Optimizing FSRS-7…").run_in_background()


# ---------------------------------------------------------------- rebuild

SYNC_FIRST = ("Sync your other devices before you start: Anki keeps the newer copy of a card changed on\n"
              "two devices, so answers given elsewhere and not yet synced would be overridden.")


class RescheduleDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Reschedule all cards with FSRS-7")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "Gives every review card the interval FSRS-7 would have chosen at its last answer.\n"
            "Cards can become due earlier or later than now. Edit › Undo reverts it.\n\n"
            "New, learning and suspended cards keep their dates, and so do decks FSRS-7 isn't used for.\n\n"
            + SYNC_FIRST + "\n"))
        self.keep_manual = QCheckBox("Keep dates I set by hand (Set due date)")
        lay.addWidget(self.keep_manual)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Reschedule")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


def run_reschedule():
    if blocked_by_newer_version():
        return
    d = RescheduleDialog(mw)
    if d.exec():
        rebuild(reschedule=True, keep_manual=d.keep_manual.isChecked())


def run_rebuild():
    if not blocked_by_newer_version() and askUser(
            "Recompute every reviewed card's FSRS-7 state from its review history?\n\nDue dates don't "
            "change. Edit › Undo reverts it.\n\n" + SYNC_FIRST.replace("\n", " ")):
        rebuild()


def rebuild(reschedule=False, keep_manual=False):
    cfg = get_config()
    if cfg["enabled"] and not ops.installed_in_collection(mw.col):
        ops.save_settings(mw.col, cfg)  # first use: switch the scheduler on as well
        remember_settings()

    def done(out):
        if reschedule:
            msg = (f"{out.moved} cards rescheduled with FSRS-7.\n\n"
                   f"Review cards due today or overdue: {out.due_after} (before: {out.due_before}).")
            if out.kept:
                msg += f"\n{out.kept} cards kept the date you set by hand."
        else:
            msg = f"FSRS-7 states rebuilt for {out.count} cards."
        if out.skipped:
            msg += f"\n{out.skipped} cards have no room for their FSRS-7 state (customData of another add-on)."
        showInfo(msg + "\n\nSync to send the changes to your other devices.")

    shown = time.time()

    def progress(cards, total):
        nonlocal shown
        if mw.progress.want_cancel():
            raise optimizer.Cancelled()
        if time.time() - shown > 0.25:
            shown = time.time()
            label = f"{'Rescheduling' if reschedule else 'Rebuilding'} with FSRS-7… {cards:,} of {total:,} cards"
            mw.taskman.run_on_main(lambda: mw.progress.update(label=label, value=cards, max=total))

    def failed(err):
        if isinstance(err, optimizer.Cancelled):
            tooltip("Cancelled. No card was changed.")
        else:
            showWarning(f"No card was changed: {err}")

    CollectionOp(mw, lambda col: ops.rebuild_states(col, cfg, reschedule, keep_manual, progress)).success(
        done).failure(failed).run_in_background()


def check_report(out):
    """What ops.check_collection found, in words."""
    lines = []
    if out.missing:
        out.problems.append(f"{out.missing:,} cards have no FSRS-7 state yet.")
    if out.wrong:
        out.problems.append(f"{out.wrong:,} cards have an FSRS-7 state that doesn't fit their review history.")
    if out.missing or out.wrong:
        out.problems.append("Rebuild memory states from history fixes that.")
    if out.problems:
        lines += ["PROBLEMS"] + out.problems
    else:
        lines += [f"Everything is right. {out.cards:,} cards were compared with their review history."]
    if not out.enabled:
        lines += ["", "FSRS-7 is off: Anki schedules your cards."]
    lines += ["", "DUE NOW"] + ([] if out.decks else ["Nothing."])
    early = 0
    for name, d in sorted(out.decks.items()):
        n = d.learning + d.reviews
        early += d.early
        lines.append(f"{name}: {d.reviews:,} reviews, {d.learning:,} learning. You would remember about "
                     f"{d.recall / n:.0%} of them now (your target: {d.retention:.0%}).")
        if d.anki_retention and abs(d.anki_retention - d.retention) > 0.001:
            lines.append(f"    Deck Options say {d.anki_retention:.0%} desired retention, but FSRS-7 uses the "
                         f"{d.retention:.0%} from the add-on's settings.")
    if out.decks:
        lines += ["", "Learning cards are cards you studied a short while ago. FSRS-7 brings them back after "
                  "minutes or hours, also at night. They wait if you leave them.",
                  "Your daily limits can hide some of these cards."]
    if early:
        lines += ["", f"{early:,} of the reviews are due earlier than FSRS-7 would show them: their date was set by "
                  "Anki or by hand. Reschedule all cards changes that."]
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


def recompute_all_states(only_different=False, quiet=False):
    """Recompute every FSRS-7 state from the review log, the conflict-safe way
    (see ops.save_derived). Due dates are not moved."""
    cfg = get_config()

    def op(col):
        cids = ops.all_state_cids(col, only_existing=not cfg["enabled"])
        return ops.restore_states(col, cfg, cids, only_different)

    def done(out):
        if out.count or not quiet:
            tooltip(f"FSRS-7 states recomputed for {out.count} cards.")

    CollectionOp(mw, op).success(done).run_in_background()


# ---------------------------------------------------------------- pause / remove

def on_resume():
    if not blocked_by_newer_version():
        apply_settings(dict(get_config(), enabled=True))


def on_pause():
    if askUser("Pause FSRS-7? Anki's own scheduler takes over on every device after the next sync. "
               "The FSRS-7 card states are kept, so you can resume later."):
        prepare_change()
        ops.pause(mw.col, undoable=True)
        remember_settings()
        mw.update_undo_actions()
        tooltip("FSRS-7 paused.")


class RemoveDialog(QDialog):
    def __init__(self, parent, intro=""):
        super().__init__(parent)
        self.setWindowTitle("Remove FSRS-7 from collection")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            (intro + "\n\n" if intro else "") +
            "This takes out everything the add-on put into your collection:\n"
            "  • its part of the custom scheduling script (your own code there stays exactly as is)\n"
            "  • the s7/f7/d7/t7 entries in card customData (other entries stay)\n"
            "Your review history, notes, intervals and Anki's own FSRS/SM-2 data are not touched.\n"
            "It can be undone with Edit › Undo. Sync afterwards so your other devices follow.\n\n"
            "Sync your other devices before you start: Anki keeps the newer copy of a card changed on\n"
            "two devices, so answers given elsewhere and not yet synced would be overridden.\n"))
        cfg = mw.col.get_config(ops.CONFIG_KEY, None) or {}
        self.repair = QCheckBox("Also restore Anki's own memory states (needed after version 1 of this add-on)")
        self.repair.setChecked(bool(cfg.get("memoryRepairNeeded")))
        lay.addWidget(self.repair)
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
    if not d.exec():
        return False
    repair, forget = d.repair.isChecked(), d.forget.isChecked()

    def done(out):
        remember_settings()
        showInfo(
            f"FSRS-7 removed from this collection: {out.cards} cards cleaned"
            + (f", {out.memory_fixed} memory states restored" if out.memory_fixed else "")
            + ".\nSync now, then sync your other devices before you study on them. Otherwise they can "
            "bring FSRS-7 back. While the add-on is installed, it notices that and removes it again.\n\n"
            "To go back to FSRS-6: Deck Options › FSRS, Optimize, tick “Reschedule cards on change”, Save."
        )

    CollectionOp(mw, lambda col: ops.remove_from_collection(col, repair, forget)).success(
        done).run_in_background()
    return True


def on_remove():
    run_remove()


def on_repair():
    if askUser("Restore Anki's own memory state on every card the add-on touched, computed by Anki "
               "from your review history? (Only needed after version 1 of this add-on.)"):
        CollectionOp(mw, ops.repair_memory_states).success(
            lambda out: tooltip(f"{out.count} memory states restored.")).run_in_background()


def _has_traces():
    col = mw.col
    return col is not None and (
        ops.installed_in_collection(col) or bool(col.db.scalar(
            "select 1 from cards where data like '%s7%' limit 1")))


def on_addons_will_delete(dialog, ids):
    if addon_id() not in ids or not _has_traces():
        return
    run_remove(intro="You are deleting FSRS-7 Sync. Its scheduler still lives in your collection "
                     "and would keep running on every device. Remove it from the collection first?")


def wrap_toggle_enabled():
    mgr = mw.addonManager
    original = mgr.toggleEnabled

    def toggle(module, enable=None):
        disabling = enable is False or (enable is None and mgr.addon_meta(module).enabled)
        if module == addon_id() and disabling and _has_traces():
            if askUser("Disabling FSRS-7 Sync doesn't stop FSRS-7: its scheduler lives in your "
                       "collection and runs on every device.\n\nPause FSRS-7 scheduling now too? "
                       "(Card states are kept. To take everything out, use Tools › FSRS-7 Sync › "
                       "Remove FSRS-7 from collection.)"):
                ops.pause(mw.col)
                remember_settings()
        return original(module, enable)

    mgr.toggleEnabled = toggle


# ---------------------------------------------------------------- card info & browser

def show_card_info(card, parent=None):
    info = ops.card_fsrs7_info(mw.col, card)
    if info is None:
        showInfo("This card has no FSRS-7 state yet (it gets one on its next answer, "
                 "or run Tools › FSRS-7 Sync › Rebuild memory states).", parent=parent)
        return
    showInfo(
        "<b>FSRS-7</b><br>"
        f"Stability (90%): {info['stability']:.2f} days<br>"
        f"Slow / fast stability: {info['slow']:.2f} / {info['fast']:.2f} days<br>"
        f"Difficulty: {(info['difficulty'] - 1) / 9 * 100:.0f}% ({info['difficulty']:.2f})<br>"
        f"Retrievability now: {info['retrievability'] * 100:.1f}%<br>"
        f"Interval at {info['retention']:.0%}: {info['interval']:.2f} days<br>"
        f"Last answer: {time.strftime('%Y-%m-%d %H:%M', time.localtime(info['last_answer']))}",
        parent=parent, textFormat="rich", title="FSRS-7 card info")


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
        "fsrs7_s90": f"{info['stability']:.2f}d",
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
    _upkeep.update(running=False, again=None, skip=set(), decks=None, snapshot=None, last_quick=0)


reset_upkeep()


def _user_file(kind, ending):
    """A file of this profile that stays on this computer."""
    name = hashlib.sha1((mw.pm.name or "").encode("utf-8")).hexdigest()[:12]
    return os.path.join(mw.addonManager.addonsFolder(addon_id()), "user_files", f"{kind}_{name}.{ending}")


def _installed():
    """False once the add-on's folder was deleted: don't leave a new one behind."""
    return os.path.isdir(mw.addonManager.addonsFolder(addon_id()))


def _snapshot_path():
    return _user_file("history", "bin")  # what the review log looked like last time


def run_upkeep(thorough=False):
    """Keep FSRS-7 states in step with the review history:
    - cards without a state (e.g. after FSRS Helper's "Clear custom data") get
      one from their review history;
    - thorough (at startup, after a sync or a change of settings): so do cards
      answered where the scheduling script didn't run;
    - cards whose existing history was edited (e.g. by FSRS Helper's "Remedy
      Hard misuse") are recomputed, only those.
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
    cfg = get_config()
    if not cfg.get("enabled") or not ops.installed_in_collection(col) or ops.newer_elsewhere(col):
        return
    decks = _coverage(cfg)
    if decks != _upkeep["decks"]:  # other decks are covered now, maybe changed on another computer
        _upkeep.update(decks=decks, skip=set())
        thorough = True
    path, skip, last = _snapshot_path(), set(_upkeep["skip"]), _upkeep["snapshot"]

    def remember(new, old):
        if not _installed():
            return new
        if old is None or (new.upto, new.total, new.ignore) != (old.upto, old.total, old.ignore):
            try:
                new.save(path)
            except OSError as e:
                print("FSRS-7 Sync: couldn't save", path, e)
        return new

    def detect(col):
        old = last or log_snapshot.Snapshot.load(path)
        cids, edited, new = ops.cards_to_repair(col, old, thorough, skip)
        return cids, edited, new if cids else remember(new, old), old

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
        cids, edited, new, old = res
        if not cids:
            finished(new)
            return

        def write(col):
            out = ops.restore_states(col, cfg, cids)
            out.left = (set(ops.missing_state_cids(col)) | set(ops.stale_state_cids(col))) & set(cids)
            remember(new, old)
            return out

        def done(out):
            _upkeep["skip"].update(out.left)
            if out.count:
                tooltip(f"FSRS-7: {'review history changed, ' if edited else ''}"
                        f"updated the FSRS-7 state of {out.count} card{'s' if out.count > 1 else ''}.")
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
    if changes.deck:
        follow_deck_names()


# ---------------------------------------------------------------- did FSRS-7 schedule it?

_answers = {"card": None, "shown": 0, "off": "", "failed": 0, "status": "No card answered yet"}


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
    _session.update(synced=False, syncing=False, sync_failed=False, settled=False, warned=False,
                    mod=mw.col.db.scalar("select mod from col") if mw.col else None)


def may_write():
    """Whether automatic changes are safe: this collection was synced since Anki
    started or never is, or it counts as changed anyway because you used it."""
    if mw.col is None or mw.col.db is None or _session["syncing"]:
        return False
    return (_session["synced"] or not mw.pm.sync_auth()
            or mw.col.db.scalar("select mod from col") != _session["mod"])


def _record_path():
    return _user_file("settings", "json")


def remember_settings():
    """Keep this computer's copy in step after a change made here."""
    cfg = mw.col.get_config(ops.CONFIG_KEY, None)
    if cfg and _installed():
        try:
            settings_record.save(_record_path(), cfg)
        except OSError as e:
            print("FSRS-7 Sync: couldn't save", _record_path(), e)


def check_settings():
    """Put things right if a sync replaced the settings with older ones.
    Returns what to tell the user, or None."""
    col = mw.col
    mine, theirs = settings_record.load(_record_path()), col.get_config(ops.CONFIG_KEY, None)
    if mine is None or ops.from_newer_version(mine):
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


def offer_sync(text):
    if askUser(text + "\n\nSync again now, so your other devices get them too? Sync those devices as well "
               "before you study on them."):
        mw.on_sync_button_clicked()


def prepare_change():
    """Before you change something: if there was no sync yet, at least don't build
    on settings that are older than this computer's copy."""
    if not _session["settled"] and not ops.newer_elsewhere(mw.col):
        text = check_settings()
        remember_settings()
        if text:
            showInfo(text)


def settle_settings():
    """After the first sync (or at once without one): bring the settings and the
    synced script up to date with this version of the add-on."""
    col = mw.col
    if not may_write():
        return
    _session["settled"] = True
    if ops.newer_elsewhere(col):
        if not _session["warned"]:
            _session["warned"] = True
            showWarning(NEWER_ELSEWHERE)
        return
    text = check_settings()
    needs_repair = ops.migrate(col)
    saved = col.get_config(ops.CONFIG_KEY, None)
    if saved and ops.validate(get_config()) is None:
        ops.save_settings(col, get_config(), by_user=False)
    remember_settings()
    if needs_repair and not _session.get("repair_asked"):
        _session["repair_asked"] = True
        if askUser("FSRS-7 Sync was updated. Version 1 wrote FSRS-7 values into Anki's own "
                   "memory states. This version leaves them to Anki.\n\nRestore Anki's own memory "
                   "states now (computed by Anki from your review history)?"):
            CollectionOp(mw, ops.repair_memory_states).success(
                lambda out: tooltip(f"{out.count} memory states restored.")).run_in_background()
    if saved and saved.get("enabled"):
        warn_other_scheduler()
    if text and saved.get("removed"):
        # cards answered meanwhile got FSRS-7 states again
        CollectionOp(mw, lambda col: ops.remove_from_collection(col, by_user=False)).success(
            lambda out: offer_sync(text)).run_in_background()
    elif text:
        offer_sync(text)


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
        _session["synced"] = True
        QTimer.singleShot(500, after_sync)


def after_sync():
    settle_settings()
    run_upkeep(thorough=True)


def on_profile_open():
    reset_upkeep()
    reset_session()
    mw.pm.profile.pop("fsrs7SyncRevlogBaseline", None)  # from earlier versions
    patch_fsrs_helper()
    settle_settings()
    QTimer.singleShot(3000, lambda: run_upkeep(thorough=True))


def on_undo(changes):
    if _session["settled"]:
        remember_settings()  # undoing Pause or Remove is a change made here too


def setup_menu():
    menu = QMenu("FSRS-7 Sync", mw)
    status = QAction("", mw)
    status.setEnabled(False)
    menu.addAction(status)

    def show_status():
        cfg = get_config() if mw.col else {}
        on = mw.col and cfg["enabled"] and ops.installed_in_collection(mw.col)
        text = _answers["status"] if on else "FSRS-7 is off"
        if on and _answers["failed"] > 1:
            text += f" · {_answers['failed']} since Anki started"
        status.setText(text)

    menu.aboutToShow.connect(show_status)
    menu.addSeparator()
    for label, fn in [
        ("Settings…", on_settings),
        ("Optimize parameters…", on_optimize),
        ("Reschedule all cards…", run_reschedule),
        ("Check my cards", run_check),
        (None, None),
        ("Resume FSRS-7 scheduling", on_resume),
        ("Pause FSRS-7 scheduling", on_pause),
        ("Remove FSRS-7 from collection…", on_remove),
        (None, None),
        ("Rebuild memory states from history…", run_rebuild),
        ("Restore Anki memory states (after version 1)…", on_repair),
    ]:
        if label is None:
            menu.addSeparator()
            continue
        a = QAction(label, mw)
        a.triggered.connect(lambda _=False, f=fn: f())
        menu.addAction(a)
    mw.form.menuTools.addMenu(menu)


setup_menu()
wrap_toggle_enabled()
watch_sync_errors()
reset_session()
gui_hooks.profile_did_open.append(on_profile_open)
gui_hooks.sync_will_start.append(on_sync_will_start)
gui_hooks.sync_did_finish.append(on_sync_did_finish)
gui_hooks.state_did_undo.append(on_undo)
gui_hooks.state_did_change.append(on_state_change)
gui_hooks.operation_did_execute.append(on_operation)
gui_hooks.reviewer_did_show_question.append(on_question)
gui_hooks.reviewer_did_answer_card.append(on_answered)
gui_hooks.addons_dialog_will_delete_addons.append(on_addons_will_delete)
gui_hooks.reviewer_will_show_context_menu.append(on_reviewer_menu)
gui_hooks.browser_will_show_context_menu.append(on_browser_menu)
gui_hooks.browser_did_fetch_columns.append(on_browser_columns)
gui_hooks.browser_did_fetch_row.append(on_browser_row)
