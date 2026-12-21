"""Smoke test of the GUI layer with real aqt/Qt (offscreen), a real collection and
a stand-in main window. Needs: pip install aqt pyqt6 pyqt6-webengine

    QT_QPA_PLATFORM=offscreen python tests/test_ui.py ADDON_DIR
"""
import importlib.util
import os
import sys
import tempfile
import types

ADDON = os.path.abspath(sys.argv[1])
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from anki.collection import Collection  # noqa: E402
import aqt  # noqa: E402
from aqt import gui_hooks  # noqa: E402
from aqt.qt import QApplication, QMainWindow, QMenu  # noqa: E402

app = QApplication([])
col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))


class Meta:
    def __init__(self):
        self.enabled = True


class FakeAddonManager:
    def __init__(self):
        self.meta = Meta()
        self.toggled = []

    def addonFromModule(self, module):
        return module.split(".")[0]

    def addon_meta(self, module):
        return self.meta

    def toggleEnabled(self, module, enable=None):
        self.toggled.append((module, enable))

    def allAddons(self):
        return ["fsrs7_sync", "759844606"]  # this add-on and an FSRS Helper whose code isn't loaded

    def addonName(self, module):
        return {"759844606": "FSRS Helper"}.get(module, module)


mw = QMainWindow()  # stands in for Anki's main window
mw.col = col
mw.addonManager = FakeAddonManager()
mw.form = types.SimpleNamespace(menuTools=QMenu())
mw.update_undo_actions = lambda: None
mw.pm = types.SimpleNamespace(profile={})
aqt.mw = mw

spec = importlib.util.spec_from_file_location("fsrs7_sync", os.path.join(ADDON, "__init__.py"),
                                              submodule_search_locations=[ADDON])
addon = importlib.util.module_from_spec(spec)
sys.modules["fsrs7_sync"] = addon
spec.loader.exec_module(addon)
ops = addon.ops

# menu and hooks are registered
menu = mw.form.menuTools.actions()[-1].menu()
labels = [a.text() for a in menu.actions() if a.text()]
assert "Remove FSRS-7 from collection…" in labels and "Pause FSRS-7 scheduling" in labels, labels
for hook, fn in [
    (gui_hooks.addons_dialog_will_delete_addons, addon.on_addons_will_delete),
    (gui_hooks.profile_did_open, addon.on_profile_open),
    (gui_hooks.reviewer_will_show_context_menu, addon.on_reviewer_menu),
    (gui_hooks.browser_will_show_context_menu, addon.on_browser_menu),
    (gui_hooks.browser_did_fetch_columns, addon.on_browser_columns),
    (gui_hooks.browser_did_fetch_row, addon.on_browser_row),
    (gui_hooks.sync_will_start, addon.on_sync_will_start),
    (gui_hooks.sync_did_finish, addon.on_sync_did_finish),
    (gui_hooks.state_did_change, addon.on_state_change),
]:
    assert fn in hook._hooks, fn.__name__

# dialogs build
addon.RemoveDialog(None, "intro")
addon.RebuildDialog(None)
addon.SettingsDialog(None, addon.get_config())

# install, then a card with state
ops.install(col, dict(ops.DEFAULT_CONFIG))
note = col.new_note(col.models.by_name("Basic"))
note["Front"] = "x"
col.add_note(note, 1)
card = note.cards()[0]
answered = int(__import__("time").time()) - 86400  # a review card answered yesterday
col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",
               answered * 1000, card.id, -1, 3, 5, 0, 2500, 5000, 0)
card.type, card.queue, card.ivl, card.due = 2, 2, 5, col.sched.today + 4
card.custom_data = '{"s7":5.0,"f7":4.0,"d7":5.0,"t7":%d}' % answered
col.update_card(card)

# deleting the add-on offers the removal dialog
called = []
addon.run_remove = lambda intro="": called.append(intro) or True
addon.on_addons_will_delete(None, ["fsrs7_sync"])
assert called and "deleting" in called[0]
called.clear()
addon.on_addons_will_delete(None, ["someone_else"])
assert not called

# disabling the add-on offers to pause FSRS-7 (and still disables it)
addon.askUser = lambda *a, **k: True
mw.addonManager.toggleEnabled("fsrs7_sync")
assert mw.addonManager.toggled == [("fsrs7_sync", None)]
assert not ops.installed_in_collection(col) and ops.get_config(col)["enabled"] is False
assert ops.card_state(col.get_card(card.id)) is not None, "pause keeps card states"

# card info and browser columns
shown = []
addon.showInfo = lambda text, **k: shown.append(text)
addon.show_card_info(col.get_card(card.id))
assert "Stability (90%)" in shown[0] and "Retrievability now" in shown[0], shown
cols = {}
addon.on_browser_columns(cols)
assert set(cols) == set(addon.COLUMNS)
row = types.SimpleNamespace(cells=[types.SimpleNamespace(text="") for _ in range(3)])
addon.on_browser_row(card.id, False, row, ["fsrs7_s90", "question", "fsrs7_r"])
assert row.cells[0].text.endswith("d") and row.cells[1].text == "" and row.cells[2].text.endswith("%")

# profile open with a version-1 collection asks to repair
col.set_config(ops.CONFIG_KEY, {"enabled": True, "params": ops.DEFAULT_CONFIG["params"], "retention": 0.9})
col.set_config(ops.SCRIPT_KEY, ops.build_block(ops.get_config(col)) + "\n\nvar mine = 1;")
asked = []
addon.askUser = lambda text, **k: asked.append(text) or False
warned = []
addon.showWarning = lambda text, **k: warned.append(text)
addon.on_profile_open()
assert asked and "Version 1" in asked[0]
assert ops.strip_block(col.get_config(ops.SCRIPT_KEY)) == "var mine = 1;"
assert len(warned) == 1 and "FSRS Helper" in warned[0], warned  # a Helper it couldn't connect to
addon.patch_fsrs_helper()
assert len(warned) == 1, "warned once"


# automatic upkeep (collection ops run synchronously here)
class SyncOp:
    def __init__(self, parent, op):
        self.op, self.ok, self.err = op, None, None

    def success(self, fn):
        self.ok = fn
        return self

    def failure(self, fn):
        self.err = fn
        return self

    def run_in_background(self, **k):
        self.ok(self.op(col))


class SyncQuery:
    def __init__(self, parent, op, success):
        self.op, self.ok = op, success

    def failure(self, fn):
        return self

    def with_progress(self, *a):
        return self

    def run_in_background(self, **k):
        self.ok(self.op(col))


addon.CollectionOp = SyncOp
addon.QueryOp = SyncQuery
tips = []
addon.tooltip = lambda text, **k: tips.append(text)
ops.install(col, dict(ops.DEFAULT_CONFIG))
addon.run_upkeep(thorough=True)  # first run: records the review log's fingerprint
ops.restore_states(col, ops.get_config(col), [card.id])  # the state its review log gives
good = ops.card_state(col.get_card(card.id))
assert good is not None and good[0] != (5.0, 4.0, 5.0)

card = col.get_card(card.id)
card.custom_data = ""  # e.g. FSRS Helper's "Clear custom data"
col.update_card(card)
addon.on_state_change("deckBrowser", "review")  # the quick check runs on the deck list
addon.run_upkeep()
assert ops.card_state(col.get_card(card.id)) == good and "1 cards" in tips[-1], tips

now_ms = int(__import__("time").time() * 1000)
col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",  # answered without the script
               now_ms, card.id, -1, 3, 9, 5, 2500, 5000, 1)
addon.run_upkeep()
assert ops.card_state(col.get_card(card.id)) == good, "the quick check leaves stale states alone"
addon.on_sync_will_start()
col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",  # a synced review, older id
               now_ms - 3 * 3600 * 1000, card.id, -1, 3, 9, 5, 2500, 5000, 1)
tips.clear()
addon.run_upkeep(after_sync=True)
fresh = ops.card_state(col.get_card(card.id))
assert fresh[1] == now_ms // 1000 and fresh != good, fresh
assert tips and "history changed" not in tips[-1], tips

col.db.execute("update revlog set ease = 4 where id = ?", now_ms)  # history edited
tips.clear()
addon.run_upkeep()
assert ops.card_state(col.get_card(card.id)) != fresh and "history changed" in tips[-1], tips
tips.clear()
addon.run_upkeep()
assert not tips, "nothing left to do"
assert not addon._upkeep["running"]

# deck-list visits check at most once a minute
addon._upkeep["last_quick"] = 0
addon.on_state_change("deckBrowser", "review")
first = addon._upkeep["last_quick"]
addon.on_state_change("overview", "deckBrowser")
assert first > 0 and addon._upkeep["last_quick"] == first, "throttled"

# after optimizing: every state recomputed, the conflict-safe way
card = col.get_card(card.id)
card.custom_data = '{"s7":1,"f7":1,"d7":5,"t7":%d}' % (now_ms // 1000)
col.update_card(card)
mod_before = col.db.scalar("select mod from cards where id = ?", card.id)
tips.clear()
addon.recompute_all_states()
assert ops.card_state(col.get_card(card.id))[0] != (1.0, 1.0, 5.0) and "recomputed" in tips[-1], tips
assert col.db.scalar("select mod from cards where id = ?", card.id) == mod_before + 1

# optimizing: parameters that don't predict better are only used if the user says so
real_optimizer, current = addon.optimizer, ops.get_config(col)["params"]
addon.QInputDialog = types.SimpleNamespace(getItem=lambda *a, **k: (a[3][0], True))
for answer in (False, True):
    seen, questions = {}, []
    addon.optimizer = types.SimpleNamespace(
        Cancelled=real_optimizer.Cancelled, build_dataset=lambda h, max_reviews: [([3] * 500,)],
        optimize=lambda data, **k: seen.update(k) or ([0.5] * 34, 0.3, 0.31, False))
    addon.askUser = lambda text, **k: questions.append((text, k)) or answer
    addon.on_optimize()
    assert "don't predict them better" in questions[0][0] and questions[0][1].get("defaultno") and seen["penalties"] is True
    assert ops.get_config(col)["params"] == ([0.5] * 34 if answer else current)
addon.optimizer = real_optimizer
ops.install(col, dict(ops.get_config(col), params=current))

# settings are validated fully
good_cfg = ops.get_config(col)
assert ops.validate(good_cfg) is None
for bad in ({"retention": "high"}, {"retention": float("nan")}, {"maxInterval": 0}, {"maxInterval": "x"},
            {"maxInterval": 30.5}, {"minLearningSecs": 60.5}, {"optimizerEpochs": 2.5}, {"minLearningSecs": 86400}, {"fuzz": "yes"}, {"decks": {}}, {"decks": [{"deck": ""}]},
            {"decks": [{"deck": "A", "retention": 2}]}, {"params": [0.1] * 33},
            {"params": [float("inf")] + [0.1] * 33}, {"optimizerEpochs": 0}):
    assert ops.validate(dict(good_cfg, **bad)) is not None, bad
warned.clear()
addon.SettingsDialog.exec = lambda self: True
addon.SettingsDialog.value = lambda self: [1, 2, 3]
addon.on_settings()
assert warned and "Invalid settings" in warned[-1], warned

# other code in the custom scheduling field that sets intervals: warned once per version of it
ops.install(col, ops.get_config(col))
warned.clear()
col.set_config(ops.SCRIPT_KEY, col.get_config(ops.SCRIPT_KEY) + "var mine = 1;")
addon.warn_other_scheduler()
assert not warned, "harmless code: no warning"
col.set_config(ops.SCRIPT_KEY, col.get_config(ops.SCRIPT_KEY) + "\nstates.good.normal.review.scheduledDays = 5;")
addon.warn_other_scheduler()
addon.warn_other_scheduler()
assert len(warned) == 1 and "overrides FSRS-7" in warned[0], warned
col.set_config(ops.SCRIPT_KEY, col.get_config(ops.SCRIPT_KEY) + "\nstates.easy.normal.review.scheduledDays = 9;")
addon.warn_other_scheduler()
assert len(warned) == 2, "changed code: warned again"
# settings from version 2: the old default of 5 optimizer epochs becomes fsrs-rs's 9; a chosen value stays
for before, after in ((5, 9), (3, 3)):
    col.set_config(ops.CONFIG_KEY, dict(ops.get_config(col), schemaVersion=2, optimizerEpochs=before,
                                        memoryRepairNeeded=False))
    assert ops.migrate(col) is False
    saved = col.get_config(ops.CONFIG_KEY)
    assert saved["optimizerEpochs"] == after and saved["schemaVersion"] == ops.SCHEMA_VERSION, saved
for before, after in ((200000, 1000000), (50000, 50000)):  # same for the review limit
    col.set_config(ops.CONFIG_KEY, dict(ops.get_config(col), schemaVersion=3, optimizerMaxReviews=before))
    assert ops.migrate(col) is False and ops.get_config(col)["optimizerMaxReviews"] == after
col.set_config(ops.CONFIG_KEY, dict(ops.get_config(col), schemaVersion=4, maxInterval=30.5))  # was accepted before
assert ops.migrate(col) is False and ops.get_config(col)["maxInterval"] == 30 and ops.validate(ops.get_config(col)) is None
print("UI OK")
