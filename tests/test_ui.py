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


mw = QMainWindow()  # stands in for Anki's main window
mw.col = col
mw.addonManager = FakeAddonManager()
mw.form = types.SimpleNamespace(menuTools=QMenu())
mw.update_undo_actions = lambda: None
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
card.custom_data = '{"s7":5.0,"f7":4.0,"d7":5.0,"t7":%d}' % (int(__import__("time").time()) - 86400)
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
addon.on_profile_open()
assert asked and "Version 1" in asked[0]
assert ops.strip_block(col.get_config(ops.SCRIPT_KEY)) == "var mine = 1;"
print("UI OK")
