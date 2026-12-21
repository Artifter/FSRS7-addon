"""FSRS-7 Sync: FSRS-7 scheduling for stock Anki, synced to every device.

The FSRS-7 maths and your settings live in the collection's custom scheduling
script, which syncs and which AnkiDroid and AnkiMobile run too; each card's
FSRS-7 state lives in its customData. See collection_ops.py for exactly what is
written, and "Remove FSRS-7 from collection" for taking it all out again.

Copyright (C) 2026 Artifter. License: GNU AGPL, version 3 or later (see LICENSE).
"""
import hashlib
import json
import time

from aqt import gui_hooks, mw
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import (
    QTimer,
    QAction, QCheckBox, QDialog, QDialogButtonBox, QInputDialog, QLabel, QMenu,
    QPlainTextEdit, QVBoxLayout,
)
from aqt.utils import askUser, showInfo, showWarning, tooltip

from . import collection_ops as ops
from . import fsrs7, helper_compat, optimizer

ADDON_MODULE = __name__


def addon_id():
    return mw.addonManager.addonFromModule(ADDON_MODULE)


def get_config():
    return ops.get_config(mw.col)


# ---------------------------------------------------------------- settings

class SettingsDialog(QDialog):
    def __init__(self, parent, cfg):
        super().__init__(parent)
        self.setWindowTitle("FSRS-7 Sync settings")
        self.resize(680, 560)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "Stored in your collection and synced to every device.\n"
            "params: 34 FSRS-7 parameters (Tools › FSRS-7 Sync › Optimize).  retention: desired retention.\n"
            "fsrsLearningSteps: FSRS-7 sets learning/relearning delays and graduation.\n"
            'decks: per-deck overrides, e.g. {"deck": "Japanese", "retention": 0.85}.'
        ))
        shown = {k: v for k, v in cfg.items() if k not in ("schemaVersion", "memoryRepairNeeded")}
        self.edit = QPlainTextEdit(json.dumps(shown, indent=2))
        lay.addWidget(self.edit)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def value(self):
        return json.loads(self.edit.toPlainText())


def on_settings():
    current = get_config()
    d = SettingsDialog(mw, current)
    if not d.exec():
        return
    try:
        value = d.value()
        if not isinstance(value, dict):
            raise ValueError("the settings must be one JSON object, { ... }")
        cfg = dict(current)
        cfg.update(value)
    except ValueError as e:
        showWarning(f"Invalid settings: {e}")
        return
    err = ops.validate(cfg)
    if err:
        showWarning(err)
        return
    if cfg.get("enabled"):
        ops.install(mw.col, cfg)
        warn_other_scheduler()
    else:
        mw.col.set_config(ops.CONFIG_KEY, cfg)
    tooltip("FSRS-7 settings saved. Sync to send them to your other devices.")


# ---------------------------------------------------------------- optimizer

def _ids(ids):
    return "(" + ",".join(str(int(i)) for i in ids or [0]) + ")"


def on_optimize():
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
        if cfg2.get("enabled"):
            ops.install(mw.col, cfg2)
        else:
            mw.col.set_config(ops.CONFIG_KEY, cfg2)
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

class RebuildDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Rebuild FSRS-7 memory states")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "Recompute every reviewed card's FSRS-7 state from its review history.\n"
            "Only the add-on's own customData keys are written. Edit › Undo reverts it.\n\n"
            "Sync your other devices before you start: Anki keeps the newer copy of a card changed on\n"
            "two devices, so answers given elsewhere and not yet synced would be overridden.\n"))
        self.resched = QCheckBox(
            "Also move review cards to their FSRS-7 due dates (uses Anki's Set due date,\n"
            "logged in the review history; suspended, buried and filtered-deck cards are left alone)")
        lay.addWidget(self.resched)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


def run_rebuild(ask=True, reschedule=False):
    if ask:
        d = RebuildDialog(mw)
        if not d.exec():
            return
        reschedule = d.resched.isChecked()
    cfg = get_config()

    def done(out):
        msg = f"FSRS-7 states rebuilt for {out.count} cards."
        if out.moved:
            msg += f" {out.moved} review cards rescheduled."
        if out.skipped_filtered:
            msg += f" {out.skipped_filtered} cards in filtered decks were not rescheduled."
        if out.skipped:
            msg += f" {out.skipped} skipped (their customData was too large)."
        showInfo(msg + "\nSync to send the changes to your other devices.")

    CollectionOp(mw, lambda col: ops.rebuild_states(col, cfg, reschedule)).success(done).run_in_background()


def recompute_all_states():
    """Recompute every FSRS-7 state from the review log, the conflict-safe way
    (see ops.save_derived). Due dates are not moved."""
    cfg = get_config()
    CollectionOp(mw, lambda col: ops.restore_states(col, cfg, ops.all_state_cids(col))).success(
        lambda out: tooltip(f"FSRS-7 states recomputed for {out.count} cards.")).run_in_background()


# ---------------------------------------------------------------- pause / remove

def on_resume():
    cfg = get_config()
    cfg["enabled"] = True
    ops.install(mw.col, cfg)
    tooltip("FSRS-7 scheduling enabled.")
    warn_other_scheduler()
    # cards answered while it was paused get their FSRS-7 state from the review log
    run_upkeep(thorough=True)


def on_pause():
    if askUser("Pause FSRS-7? Anki's own scheduler takes over on every device after the next sync. "
               "The FSRS-7 card states are kept, so you can resume later."):
        ops.pause(mw.col, undoable=True)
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
    d = RemoveDialog(mw, intro)
    if not d.exec():
        return False
    repair, forget = d.repair.isChecked(), d.forget.isChecked()

    def done(out):
        showInfo(
            f"FSRS-7 removed from this collection: {out.cards} cards cleaned"
            + (f", {out.memory_fixed} memory states restored" if out.memory_fixed else "")
            + ".\nSync now so your other devices stop using FSRS-7.\n\n"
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
        return original(module, enable)

    mgr.toggleEnabled = toggle


# ---------------------------------------------------------------- card info & browser

def show_card_info(card):
    info = ops.card_fsrs7_info(mw.col, card)
    if info is None:
        showInfo("This card has no FSRS-7 state yet (it gets one on its next answer, "
                 "or run Tools › FSRS-7 Sync › Rebuild).")
        return
    showInfo(
        "<b>FSRS-7</b><br>"
        f"Stability (90%): {info['stability']:.2f} days<br>"
        f"Slow / fast stability: {info['slow']:.2f} / {info['fast']:.2f} days<br>"
        f"Difficulty: {(info['difficulty'] - 1) / 9 * 100:.0f}% ({info['difficulty']:.2f})<br>"
        f"Retrievability now: {info['retrievability'] * 100:.1f}%<br>"
        f"Interval at {info['retention']:.0%}: {info['interval']:.2f} days<br>"
        f"Last answer: {time.strftime('%Y-%m-%d %H:%M', time.localtime(info['last_answer']))}",
        textFormat="rich", title="FSRS-7 card info")


def on_reviewer_menu(reviewer, menu):
    if reviewer.card:
        a = menu.addAction("FSRS-7 card info")
        card = reviewer.card
        a.triggered.connect(lambda: show_card_info(card))


def on_browser_menu(browser, menu):
    if browser.card:
        a = menu.addAction("FSRS-7 card info")
        card = browser.card
        a.triggered.connect(lambda: show_card_info(card))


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


# ---------------------------------------------------------------- startup

# ---------------------------------------------------------------- automatic upkeep

BASELINE_KEY = "fsrs7SyncRevlogBaseline"  # kept in this computer's profile, not synced
_upkeep = {"running": False, "edited_before_sync": False, "unrecoverable": set()}


def _baseline():
    b = (mw.pm.profile or {}).get(BASELINE_KEY) if mw.pm else None
    return tuple(b) if b else None


def _set_baseline(fp):
    if mw.pm and mw.pm.profile is not None:
        mw.pm.profile[BASELINE_KEY] = list(fp)


def run_upkeep(after_sync=False, thorough=False):
    """Keep FSRS-7 states in step with the review history:
    - cards whose FSRS-7 state was wiped (e.g. FSRS Helper's "Clear custom
      data") get it back from their review history;
    - thorough (at startup, after sync): also cards answered where the
      scheduling script didn't run (a client without custom scheduling, or
      while FSRS-7 was paused);
    - if the existing review history was edited (e.g. FSRS Helper's "Remedy
      Hard misuse"), every state is recomputed.
    Looking runs in the background; only our customData keys are written,
    conflict-safe (see ops.save_derived)."""
    col = mw.col
    if col is None or _upkeep["running"]:
        return
    cfg = get_config()
    if not cfg.get("enabled") or not ops.installed_in_collection(col):
        return
    baseline = _baseline()
    edited_before_sync = _upkeep["edited_before_sync"]
    _upkeep["edited_before_sync"] = False
    unrecoverable = set(_upkeep["unrecoverable"])
    thorough = thorough or after_sync

    def detect(col):
        # synced reviews can carry older ids, so after a sync only what was
        # seen before it counts as an edit
        edited = edited_before_sync if after_sync else ops.history_was_edited(col, baseline)
        if edited:
            cids = set(ops.all_state_cids(col))
        else:
            cids = set(ops.missing_state_cids(col))
            if thorough:
                cids |= set(ops.stale_state_cids(col))
            cids -= unrecoverable
        return edited, sorted(cids), ops.revlog_fingerprint(col)

    def write(col, cids):
        out = ops.restore_states(col, cfg, cids)
        out.left = (set(ops.missing_state_cids(col)) | set(ops.stale_state_cids(col))) & set(cids)
        out.fingerprint = ops.revlog_fingerprint(col)
        return out

    def failed(err):
        _upkeep["running"] = False
        print("FSRS-7 Sync upkeep failed:", err)

    def detected(res):
        edited, cids, fingerprint = res
        if not cids:
            _upkeep["running"] = False
            _set_baseline(fingerprint)
            return

        def done(out):
            _upkeep["running"] = False
            _upkeep["unrecoverable"].update(out.left)
            _set_baseline(out.fingerprint)
            if out.count:
                tooltip(f"FSRS-7: {'review history changed, ' if edited else ''}"
                        f"updated the FSRS-7 state of {out.count} cards.")

        CollectionOp(mw, lambda col: write(col, cids)).success(done).failure(failed).run_in_background()

    _upkeep["running"] = True
    QueryOp(parent=mw, op=detect, success=detected).failure(failed).run_in_background()


def on_sync_will_start():
    col = mw.col
    if col is not None:
        _upkeep["edited_before_sync"] = ops.history_was_edited(col, _baseline())


def on_sync_did_finish():
    QTimer.singleShot(500, lambda: run_upkeep(after_sync=True))


QUICK_CHECK_EVERY_SECS = 60


def on_state_change(new_state, old_state):
    if new_state in ("deckBrowser", "overview") and \
            time.time() - _upkeep.get("last_quick", 0) >= QUICK_CHECK_EVERY_SECS:
        _upkeep["last_quick"] = time.time()
        QTimer.singleShot(300, run_upkeep)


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


def on_profile_open():
    col = mw.col
    needs_repair = ops.migrate(col)
    saved = col.get_config(ops.CONFIG_KEY, None)
    if saved and saved.get("enabled") and ops.validate(get_config()) is None:
        current = col.get_config(ops.SCRIPT_KEY, "") or ""
        if ops.build_block(get_config()) not in current:
            ops.install(col, get_config())  # keep the synced script in step with this version
    if needs_repair:
        if askUser("FSRS-7 Sync was updated. Version 1 wrote FSRS-7 values into Anki's own "
                   "memory states. This version leaves them to Anki.\n\nRestore Anki's own memory "
                   "states now (computed by Anki from your review history)?"):
            CollectionOp(mw, ops.repair_memory_states).success(
                lambda out: tooltip(f"{out.count} memory states restored.")).run_in_background()
    patch_fsrs_helper()
    if saved and saved.get("enabled"):
        warn_other_scheduler()
    QTimer.singleShot(3000, lambda: run_upkeep(thorough=True))


def setup_menu():
    menu = QMenu("FSRS-7 Sync", mw)
    for label, fn in [
        ("Settings…", on_settings),
        ("Optimize parameters…", on_optimize),
        ("Rebuild memory states from history…", run_rebuild),
        (None, None),
        ("Resume / update FSRS-7 scheduling", on_resume),
        ("Pause FSRS-7 scheduling", on_pause),
        ("Remove FSRS-7 from collection…", on_remove),
        (None, None),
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
gui_hooks.profile_did_open.append(on_profile_open)
gui_hooks.sync_will_start.append(on_sync_will_start)
gui_hooks.sync_did_finish.append(on_sync_did_finish)
gui_hooks.state_did_change.append(on_state_change)
gui_hooks.addons_dialog_will_delete_addons.append(on_addons_will_delete)
gui_hooks.reviewer_will_show_context_menu.append(on_reviewer_menu)
gui_hooks.browser_will_show_context_menu.append(on_browser_menu)
gui_hooks.browser_did_fetch_columns.append(on_browser_columns)
gui_hooks.browser_did_fetch_row.append(on_browser_row)
