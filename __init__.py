"""FSRS-7 Sync: FSRS-7 scheduling for stock Anki, synced to every device.

- The FSRS-7 maths (fsrs7_core.js) and your settings are written into the
  collection's custom scheduling script (config key cardStateCustomizer). It
  syncs, and AnkiDroid, AnkiMobile and AnkiWeb run it, so every device
  schedules with FSRS-7 without installing anything.
- Each card's FSRS-7 state (slow stability s7, fast stability f7, difficulty
  d7, last review time t7) lives in the card's customData, which syncs.
- The script also writes FSRS-7's 90% stability and difficulty into Anki's own
  memory state, so Card Info and the browser show FSRS-7 values everywhere.
- Settings are also kept in the synced config key fsrs7SyncConfig.
"""
import json
import os
import random
import time
from types import SimpleNamespace

from aqt import gui_hooks, mw
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import (
    QAction, QCheckBox, QDialog, QDialogButtonBox, QInputDialog, QLabel, QMenu,
    QPlainTextEdit, QVBoxLayout,
)
from aqt.utils import askUser, showInfo, showWarning, tooltip

from . import fsrs7, history, optimizer

ADDON_DIR = os.path.dirname(__file__)
CONFIG_KEY = "fsrs7SyncConfig"
BEGIN = "// ==== BEGIN FSRS7-SYNC (managed by add-on, do not edit) ===="
END = "// ==== END FSRS7-SYNC ===="
CD_KEYS = ("s7", "f7", "d7", "t7")
MS_PER_DAY = 86_400_000

DEFAULT_CONFIG = {
    "enabled": True,
    "params": fsrs7.DEFAULT_PARAMETERS,
    "retention": 0.9,
    "maxInterval": 36500,
    "fuzz": True,
    # FSRS-7 decides learning/relearning delays and when cards graduate.
    "fsrsLearningSteps": True,
    "minLearningSecs": 60,
    "onlyListedDecks": False,
    # e.g. [{"deck": "Japanese", "retention": 0.85, "params": [34 numbers]}]
    "decks": [],
    "optimizerEpochs": 5,
    "optimizerMaxReviews": 200000,
}


def _read(name):
    with open(os.path.join(ADDON_DIR, name), encoding="utf-8") as f:
        return f.read()


def get_config():
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(mw.col.get_config(CONFIG_KEY, {}) or {})
    return cfg


def validate(cfg):
    def ok_params(p):
        return isinstance(p, list) and len(p) == 34 and all(isinstance(x, (int, float)) for x in p)

    if not ok_params(cfg["params"]):
        return "params must be a list of exactly 34 numbers (FSRS-7)."
    if not 0.5 <= float(cfg["retention"]) <= 0.99:
        return "retention must be between 0.5 and 0.99."
    for r in cfg.get("decks", []):
        if "deck" not in r:
            return "each deck rule needs a 'deck' name."
        if "params" in r and not ok_params(r["params"]):
            return f"deck rule {r['deck']}: params must be 34 numbers."
        if "retention" in r and not 0.5 <= float(r["retention"]) <= 0.99:
            return f"deck rule {r['deck']}: retention must be between 0.5 and 0.99."
    return None


def build_block(cfg):
    return "\n".join([
        BEGIN,
        "var FSRS7_CONFIG = " + json.dumps(cfg) + ";",
        _read("fsrs7_core.js"),
        _read("fsrs7_glue.js"),
        END,
    ])


def strip_block(script):
    if BEGIN in script and END in script:
        a, b = script.index(BEGIN), script.index(END) + len(END)
        script = script[:a] + script[b:]
    return script.strip()


def install(cfg):
    """Write config + scheduler block, keeping any other custom scheduling code."""
    mw.col.set_config(CONFIG_KEY, cfg)
    other = strip_block(mw.col.get_config("cardStateCustomizer", "") or "")
    mw.col.set_config("cardStateCustomizer", build_block(cfg) + ("\n\n" + other if other else ""))


def uninstall():
    other = strip_block(mw.col.get_config("cardStateCustomizer", "") or "")
    mw.col.set_config("cardStateCustomizer", other)
    cfg = get_config()
    cfg["enabled"] = False
    mw.col.set_config(CONFIG_KEY, cfg)


def deck_rule(cfg, deck_name):
    best = None
    for r in cfg.get("decks", []):
        if deck_name == r["deck"] or deck_name.startswith(r["deck"] + "::"):
            if best is None or len(r["deck"]) > len(best["deck"]):
                best = r
    return best


def params_and_retention(cfg, deck_name):
    rule = deck_rule(cfg, deck_name)
    w = rule["params"] if rule and "params" in rule else cfg["params"]
    dr = rule["retention"] if rule and "retention" in rule else cfg["retention"]
    return rule, w, dr


def read_histories(col):
    rows = col.db.all(
        "select cid, id, ease, type, ivl, lastIvl, factor from revlog order by cid, id"
    )
    return history.card_histories(rows)


def fuzz_days(ivl, seed):
    """Same fuzz ranges as the scheduler script."""
    if ivl < 2.5:
        return max(1, round(ivl))
    delta = 1.0
    for lo, hi, f in ((2.5, 7, 0.15), (7, 20, 0.1), (20, float("inf"), 0.05)):
        delta += f * max(min(ivl, hi) - lo, 0)
    lo, hi = max(2, round(ivl - delta)), round(ivl + delta)
    return random.Random(seed).randint(lo, hi)


def _memory_state(s90, d):
    try:
        from anki.cards import FSRSMemoryState
    except ImportError:
        return None
    return FSRSMemoryState(stability=s90, difficulty=d)


# ---------------------------------------------------------------- rebuild

def rebuild_states(col, cfg, reschedule):
    """Replay every card's history with FSRS-7: customData, Anki memory state and,
    optionally, review due dates."""
    hists = read_histories(col)
    deck_names = {d.id: d.name for d in col.decks.all_names_and_ids()}
    today = col.sched.today
    cutoff_ms = col.sched.day_cutoff * 1000
    changed, skipped, moved = [], 0, 0
    for cid, h in hists.items():
        if not h["revs"]:
            continue
        try:
            card = col.get_card(cid)
        except Exception:
            continue  # deleted card, orphaned revlog
        rule, w, dr = params_and_retention(cfg, deck_names.get(card.odid or card.did, ""))
        if cfg.get("onlyListedDecks") and not rule:
            continue
        st = history.replay(fsrs7, w, h)
        last = h["revs"][-1][0]
        try:
            data = json.loads(card.custom_data) if card.custom_data else {}
        except ValueError:
            data = {}
        data.update({
            "s7": float(f"{st[0]:.5g}"), "f7": float(f"{st[1]:.5g}"),
            "d7": float(f"{st[2]:.5g}"), "t7": last // 1000,
        })
        encoded = json.dumps(data, separators=(",", ":"))
        if len(encoded.encode()) > 100:  # Anki's customData limit
            skipped += 1
            continue
        card.custom_data = encoded
        ms = _memory_state(fsrs7.s90(w, st), st[2])
        if ms is not None:
            card.memory_state = ms
        if reschedule and card.type == 2 and card.queue not in (1, 3):
            ivl = min(fuzz_days(fsrs7.interval(w, st, dr), cid), int(cfg["maxInterval"]))
            days_ago = max(0, (cutoff_ms - last) // MS_PER_DAY)
            due = today - days_ago + ivl
            card.ivl = ivl
            if card.odid:
                card.odue = due
            else:
                card.due = due
            moved += 1
        changed.append(card)
    undo = col.add_custom_undo_entry("FSRS-7: rebuild memory states")
    col.update_cards(changed)
    changes = col.merge_undo_entries(undo)
    # CollectionOp accepts any object with a .changes attribute
    return SimpleNamespace(changes=changes, count=len(changed), skipped=skipped, moved=moved)


def clear_states(col):
    changed = []
    for cid in col.db.list("select id from cards where data like '%s7%'"):
        card = col.get_card(cid)
        try:
            data = json.loads(card.custom_data) if card.custom_data else {}
        except ValueError:
            continue
        if not any(k in data for k in CD_KEYS):
            continue
        for k in CD_KEYS:
            data.pop(k, None)
        card.custom_data = json.dumps(data, separators=(",", ":")) if data else ""
        changed.append(card)
    undo = col.add_custom_undo_entry("FSRS-7: clear memory states")
    col.update_cards(changed)
    return col.merge_undo_entries(undo)


# ---------------------------------------------------------------- optimizer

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
        hists = read_histories(col)
        if not is_global:
            names = {d.id: d.name for d in col.decks.all_names_and_ids()}
            dids = {did for did, n in names.items() if n == target or n.startswith(target + "::")}
            keep = set(col.db.list(
                "select id from cards where did in %s or odid in %s"
                % (_ids(dids), _ids(dids))))
            hists = {cid: h for cid, h in hists.items() if cid in keep}
        data = optimizer.build_dataset(hists, max_reviews=int(cfg["optimizerMaxReviews"]))
        n_items = sum(len(c[0]) - 1 for c in data)
        if n_items < 400:
            raise ValueError(f"Only {n_items} usable reviews; at least 400 are needed.")
        t0 = time.time()

        def progress(done, total):
            if mw.progress.want_cancel():
                return False
            eta = (time.time() - t0) / max(done, 1) * (total - done)
            mw.taskman.run_on_main(lambda: mw.progress.update(
                label=f"Optimizing FSRS-7 on {n_items} reviews… about {int(eta)} s left",
                value=done, max=total))
            return True

        w, before, after, used = optimizer.optimize(
            data, start=start, epochs=int(cfg["optimizerEpochs"]), progress=progress)
        return w, before, after, used, n_items

    def done(res):
        w, before, after, used, n = res
        if not used:
            showInfo(f"Optimized on {n} reviews, but the result (log loss {after:.4f}) was not "
                     f"better than the current parameters ({before:.4f}). Kept the current ones.")
            return
        cfg2 = get_config()
        if is_global:
            cfg2["params"] = w
        else:
            for r in cfg2["decks"]:
                if r["deck"] == target:
                    r["params"] = w
        install(cfg2)
        if askUser(f"New FSRS-7 parameters saved for {target} (log loss {before:.4f} → {after:.4f}, "
                   f"{n} reviews).\n\nRebuild memory states with them now?"):
            run_rebuild(ask=False)

    def failed(err):
        if isinstance(err, optimizer.Cancelled):
            tooltip("Optimization cancelled.")
        else:
            showWarning(str(err))

    QueryOp(parent=mw, op=op, success=done).failure(failed).with_progress(
        "Optimizing FSRS-7…").run_in_background()


def _ids(ids):
    return "(" + ",".join(str(int(i)) for i in ids or [0]) + ")"


# ---------------------------------------------------------------- browser columns

COLUMNS = {
    "fsrs7_s90": "FSRS-7 Stability",
    "fsrs7_d": "FSRS-7 Difficulty",
    "fsrs7_r": "FSRS-7 Retrievability",
}


def on_browser_columns(columns):
    from aqt.browser import Column
    from anki.collection import BrowserColumns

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
    try:
        card = mw.col.get_card(item_id)
        data = json.loads(card.custom_data) if card.custom_data else {}
        st = (float(data["s7"]), float(data["f7"]), float(data["d7"]))
        t7 = float(data["t7"])
    except (KeyError, ValueError, TypeError):
        return
    cfg = get_config()
    _, w, _ = params_and_retention(cfg, mw.col.decks.name(card.odid or card.did))
    values = {
        "fsrs7_s90": f"{fsrs7.s90(w, st):.2f}d",
        "fsrs7_d": f"{(st[2] - 1) / 9 * 100:.0f}%",
        "fsrs7_r": f"{fsrs7.retrievability(w, (time.time() - t7) / 86400, st) * 100:.1f}%",
    }
    for i in wanted:
        row.cells[i].text = values[columns[i]]


# ---------------------------------------------------------------- UI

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
        self.edit = QPlainTextEdit(json.dumps(cfg, indent=2))
        lay.addWidget(self.edit)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def value(self):
        return json.loads(self.edit.toPlainText())


def on_settings():
    d = SettingsDialog(mw, get_config())
    if not d.exec():
        return
    try:
        cfg = dict(DEFAULT_CONFIG)
        cfg.update(d.value())
    except ValueError as e:
        showWarning(f"Invalid JSON: {e}")
        return
    err = validate(cfg)
    if err:
        showWarning(err)
        return
    install(cfg)
    tooltip("FSRS-7 settings saved. Sync to send them to your other devices.")


class RebuildDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Rebuild FSRS-7 memory states")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "Recompute every reviewed card's FSRS-7 state from its review history.\n"
            "This can be undone with Edit › Undo."))
        self.resched = QCheckBox("Also move review cards' due dates to their FSRS-7 intervals")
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
        if out.skipped:
            msg += f" {out.skipped} skipped (their customData was too large)."
        showInfo(msg + "\nSync to send the changes to your other devices.")

    CollectionOp(mw, lambda col: rebuild_states(col, cfg, reschedule)).success(done).run_in_background()


def on_enable():
    cfg = get_config()
    cfg["enabled"] = True
    install(cfg)
    tooltip("FSRS-7 scheduling enabled.")


def on_disable():
    if askUser("Remove the FSRS-7 scheduler script? Cards keep their stored FSRS-7 state."):
        uninstall()
        tooltip("FSRS-7 scheduling disabled.")


def on_clear():
    if askUser("Remove FSRS-7 state (s7/f7/d7/t7) from every card's customData?"):
        CollectionOp(mw, clear_states).success(lambda _: tooltip("Cleared.")).run_in_background()


def on_profile_open():
    # Keep the synced script in step with this add-on version.
    saved = mw.col.get_config(CONFIG_KEY, None)
    if saved and saved.get("enabled") and validate(get_config()) is None:
        current = mw.col.get_config("cardStateCustomizer", "") or ""
        if build_block(get_config()) not in current:
            install(get_config())


def setup_menu():
    menu = QMenu("FSRS-7 Sync", mw)
    for label, fn in [
        ("Settings…", on_settings),
        ("Optimize parameters…", on_optimize),
        ("Rebuild memory states from history…", run_rebuild),
        ("Enable / update scheduler", on_enable),
        ("Disable scheduler", on_disable),
        ("Clear stored FSRS-7 states", on_clear),
    ]:
        a = QAction(label, mw)
        a.triggered.connect(lambda _=False, f=fn: f())
        menu.addAction(a)
    mw.form.menuTools.addMenu(menu)


setup_menu()
gui_hooks.profile_did_open.append(on_profile_open)
gui_hooks.browser_did_fetch_columns.append(on_browser_columns)
gui_hooks.browser_did_fetch_row.append(on_browser_row)
