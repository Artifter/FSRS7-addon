"""Smoke test of the GUI layer with real aqt/Qt (offscreen), a real collection and
a stand-in main window. Needs: pip install aqt pyqt6 pyqt6-webengine

    QT_QPA_PLATFORM=offscreen python tests/test_ui.py ADDON_DIR
"""
import datetime
import hashlib
import importlib.util
import json
import random
import os
import sys
import tempfile
import time
import types

ADDON = os.path.abspath(sys.argv[1])
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from anki.collection import Collection  # noqa: E402
import aqt  # noqa: E402
from aqt import gui_hooks  # noqa: E402
from aqt.qt import QApplication, QMainWindow, QMenu  # noqa: E402

app = QApplication([])
hidden = []  # errors in what a click or a signal starts don't stop a test; they count at the end
sys.excepthook = lambda kind, err, tb: (hidden.append(repr(err)), sys.__excepthook__(kind, err, tb))
col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))


FOLDER = tempfile.mkdtemp()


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

    def addonsFolder(self, module=None):
        return FOLDER

    def addonName(self, module):
        return {"759844606": "FSRS Helper"}.get(module, module)


mw = QMainWindow()  # stands in for Anki's main window
mw.state = "overview"
mw.col = col
mw.addonManager = FakeAddonManager()
mw.form = types.SimpleNamespace(menuTools=QMenu())
mw.update_undo_actions = lambda: None
mw.pm = types.SimpleNamespace(profile={}, name="User 1", sync_auth=lambda: None, profiles=lambda: ["User 1"])  # no account
mw.progress = types.SimpleNamespace(want_cancel=lambda: False, update=lambda **k: None)
mw.taskman = types.SimpleNamespace(run_on_main=lambda fn: fn())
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
assert labels == ["Settings…", "Adapt FSRS-7 to my memory (optimize)…", "Move my cards to FSRS-7 dates (reschedule)…", "My progress…", "Check my cards",
                  "Switch FSRS-7 on", "Remove FSRS-7 completely…", "Repair FSRS-7 data…"], labels
for hook, fn in [
    (gui_hooks.addons_dialog_will_delete_addons, addon.on_addons_will_delete),
    (gui_hooks.profile_did_open, addon.on_profile_open),
    (gui_hooks.reviewer_will_show_context_menu, addon.on_reviewer_menu),
    (gui_hooks.browser_will_show_context_menu, addon.on_browser_menu),
    (gui_hooks.browser_did_fetch_columns, addon.on_browser_columns),
    (gui_hooks.browser_did_fetch_row, addon.on_browser_row),
    (gui_hooks.sync_will_start, addon.on_sync_will_start),
    (gui_hooks.sync_did_finish, addon.on_sync_did_finish),
    (gui_hooks.state_did_undo, addon.on_undo),
    (gui_hooks.state_did_change, addon.on_state_change),
    (gui_hooks.operation_did_execute, addon.on_operation),
    (gui_hooks.reviewer_did_show_question, addon.on_question),
    (gui_hooks.reviewer_did_answer_card, addon.on_answered),
]:
    assert fn in hook._hooks, fn.__name__

# dialogs build
addon.RemoveDialog(None, "intro")

# install, then a card with state
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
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
addon.CardInfo.exec = lambda self: shown.append(self.text.text())
addon.show_card_info(col.get_card(card.id))
del addon.CardInfo.exec
assert len(shown) == 1 and "Stability (90%)" in shown[0] and "Retrievability now" in shown[0], shown
cols = {}
addon.on_browser_columns(cols)
assert set(cols) == set(addon.COLUMNS)
row = types.SimpleNamespace(cells=[types.SimpleNamespace(text="") for _ in range(3)])
addon.on_browser_row(card.id, False, row, ["fsrs7_s90", "question", "fsrs7_r"])
assert row.cells[0].text.endswith("d") and row.cells[1].text == "" and row.cells[2].text.endswith("%")

# profile open with settings from the first test version: brought up to date without a question
os.remove(addon._record_path())
col.set_config(ops.CONFIG_KEY, {"enabled": True, "params": ops.DEFAULT_CONFIG["params"], "retention": 0.9, "memoryRepairNeeded": True})
col.set_config(ops.SCRIPT_KEY, ops.build_block(ops.get_config(col)) + "\nvar mine = 1;")
addon.askUser = lambda text, **k: 1 / 0
warned = []
addon.showWarning = lambda text, **k: warned.append(text)
addon.on_profile_open()
saved = col.get_config(ops.CONFIG_KEY)
assert saved["schemaVersion"] == ops.SCHEMA_VERSION and "memoryRepairNeeded" not in saved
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
        try:
            out = self.op(col)
        except addon.optimizer.Cancelled as e:
            return self.err(e)
        self.ok(out)


class SyncQuery:
    def __init__(self, parent, op, success):
        self.op, self.ok, self.err = op, success, None

    def failure(self, fn):
        self.err = fn
        return self

    def with_progress(self, *a):
        return self

    def without_collection(self):
        return self

    def run_in_background(self, **k):
        try:
            out = self.op(col)
        except (ValueError, addon.optimizer.Cancelled) as e:
            return self.err(e)
        self.ok(out)


addon.CollectionOp = SyncOp
addon.QueryOp = SyncQuery
tips = []
addon.tooltip = lambda text, **k: tips.append(text)
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
addon.run_upkeep(thorough=True)  # first run: records the review log's fingerprint
ops.restore_states(col, ops.get_config(col), [card.id])  # the state its review log gives
good = ops.card_state(col.get_card(card.id))
assert good is not None and good[0] != (5.0, 4.0, 5.0)

card = col.get_card(card.id)
card.custom_data = ""  # e.g. FSRS Helper's "Clear custom data"
col.update_card(card)
addon.on_state_change("deckBrowser", "review")  # the quick check runs on the deck list
addon.run_upkeep()
assert ops.card_state(col.get_card(card.id)) == good and "1 card." in tips[-1], tips

now_ms = int(__import__("time").time() * 1000)
col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",  # answered without the script
               now_ms, card.id, -1, 3, 9, 5, 2500, 5000, 1)
tips.clear()
addon.run_upkeep()
seen = ops.card_state(col.get_card(card.id))
assert seen[1] == now_ms // 1000 and seen != good and tips, "the quick check notices it"
col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",  # a synced review, older id
               now_ms - 3 * 3600 * 1000, card.id, -1, 3, 9, 5, 2500, 5000, 1)
tips.clear()
addon.after_sync()
fresh = ops.card_state(col.get_card(card.id))
assert fresh[1] == now_ms // 1000 and fresh != seen and tips, fresh

col.db.execute("update revlog set ease = 4 where id = ?", now_ms)  # history edited
tips.clear()
addon.run_upkeep()
assert ops.card_state(col.get_card(card.id)) != fresh and "updated" in tips[-1], tips
tips.clear()
addon.run_upkeep()
assert not tips, "nothing left to do"
assert not addon._upkeep["running"]

# once: a card that FSRS-7 moved before that was noted in i7
ops.rebuild_states(col, ops.get_config(col), True)
card, kept = col.get_card(card.id), col.get_card(card.id).custom_data
assert ops.dated_by_fsrs7(card) and '"i7"' in kept, kept
logged = col.db.scalar("select ivl from revlog where cid = ? order by id desc limit 1", card.id)
assert logged != card.ivl, "the log says something else"
for marked in (True, False):
    card = col.get_card(card.id)
    card.custom_data = json.dumps({k: v for k, v in json.loads(kept).items() if k != "i7"}, separators=(",", ":"))
    col.update_card(card)
    addon._upkeep["snapshot"].marked = marked
    addon.run_upkeep()
    assert ops.dated_by_fsrs7(col.get_card(card.id)) != marked and not tips, (marked, tips)
assert addon._upkeep["snapshot"].marked and addon.log_snapshot.Snapshot.load(addon._snapshot_path()).marked

# deck-list visits check at most once a minute
addon._upkeep["last_quick"] = 0
addon.on_state_change("deckBrowser", "review")
first = addon._upkeep["last_quick"]
addon.on_state_change("overview", "deckBrowser")
assert first > 0 and addon._upkeep["last_quick"] == first, "throttled"

# without a record of the last look, every state is compared; wrong ones are replaced, the conflict-safe way
card = col.get_card(card.id)
card.custom_data = '{"s7":1,"f7":1,"d7":5,"t7":%d}' % (now_ms // 1000)
col.update_card(card)
mod_before = col.db.scalar("select mod from cards where id = ?", card.id)
tips.clear()


def compare_all():
    os.remove(addon._snapshot_path())
    addon.reset_upkeep()
    addon.run_upkeep(thorough=True)


compare_all()
assert ops.card_state(col.get_card(card.id))[0] != (1.0, 1.0, 5.0) and "updated" in tips[-1], tips
assert col.db.scalar("select mod from cards where id = ?", card.id) == mod_before + 1

# optimizing: parameters that don't predict better are only used if the user says so
training = addon.training
real_optimizer, current = training.optimizer, ops.get_config(col)["params"]
addon.pick = lambda *a, **k: (a[3][0], True)
other = [round(x, 4) for x in real_optimizer.clip([x * 1.1 for x in current])]
for answer in (False, True):
    seen, questions = {}, []
    training.optimizer = types.SimpleNamespace(
        Cancelled=real_optimizer.Cancelled, build_dataset=lambda h, max_reviews: [([3] * 1200,)], usable=lambda h, limit: [], MAX_SEQ_LEN=1024,
        evaluate=lambda w, data: 0.3,
        optimize=lambda data, **k: seen.update(k) or (other, 0.3, 0.31, False))
    addon.askUser = lambda text, **k: questions.append((text, k)) or answer
    addon.on_optimize()
    assert "don't predict them better" in questions[0][0] and questions[0][1].get("defaultno") and seen["penalties"] is True
    assert ops.get_config(col)["params"] == (other if answer else current)
    if answer:  # the states follow at once
        w, h = other, ops.read_histories(col)[card.id]
        want = sys.modules["fsrs7_sync.history"].replay(sys.modules["fsrs7_sync.fsrs7"], w, h)
        assert abs(ops.card_state(col.get_card(card.id))[0][0] / want[0] - 1) < 0.01
# better ones that send new cards far away, which no card shows to be right: asks first
far = [round(x, 4) for x in real_optimizer.clip([*current[:2], current[2] * 4, *current[3:]])]
ops.save_settings(col, dict(ops.get_config(col), params=current))
training.optimizer.optimize = lambda data, **k: (far, 0.3, 0.2, True)
for answer in (False, True):
    questions = []
    addon.askUser = lambda text, **k: questions.append((text, k)) or answer
    addon.on_optimize()
    assert len(questions) == 1 and questions[0][1].get("defaultno") and "so this is a guess." in questions[0][0], questions
    assert ops.get_config(col)["params"] == (far if answer else current)
# with few reviews the default ones, without a question, and it says why
training.optimizer.build_dataset = lambda h, max_reviews: [([3] * 500,)]
told, addon.askUser, addon.showInfo = [], lambda text, **k: 1 / 0, lambda text, **k: told.append(text)
addon.on_optimize()
assert ops.get_config(col)["params"] == ops.DEFAULT_CONFIG["params"] and "so this is a guess. With so few reviews, the default parameters" in told[0], told
addon.on_optimize()
assert ops.get_config(col)["params"] == ops.DEFAULT_CONFIG["params"] and told[1].startswith("Nothing was changed."), told
# optimized while FSRS-7 is off
ops.save_settings(col, dict(ops.get_config(col), params=other, enabled=False))
addon.on_optimize()
assert ops.get_config(col)["params"] == ops.DEFAULT_CONFIG["params"] and not ops.installed_in_collection(col)
assert told[2].endswith("FSRS-7 is off. It uses them when you switch it on again."), told
ops.save_settings(col, dict(ops.get_config(col), params=other, enabled=True))
training.optimizer.build_dataset = lambda h, max_reviews: [([3] * 1200,)]
# the same parameters again: says so, asks and changes nothing
told, addon.showInfo = [], lambda text, **k: told.append(text)
addon.askUser = lambda text, **k: 1 / 0
same = [round(x, 4) for x in ops.get_config(col)["params"]]
training.optimizer.optimize = lambda data, **k: (same, 0.3, 0.3, False)
kept = col.get_config(ops.CONFIG_KEY)
addon.on_optimize()
assert "up to date" in told[-1] and col.get_config(ops.CONFIG_KEY) == kept, told
training.optimizer = real_optimizer

# half percents in the check
half = types.SimpleNamespace(reviews=20, learning=0, dated=5, early=0, recall=18.0, wanted=17.5, retention=0.875, anki_retention=0.88)
text = addon.check_report(types.SimpleNamespace(problems=[], only=False, unknown=0, cards=30, wrong=0, missing=0, enabled=True, decks={"A": half}))
assert "about 90% of them now (your target: 87.5%)" in text and "Deck Options say 88% desired retention, but FSRS-7 uses the 87.5% from" in text, text

# how many of the reviews were on the same day: counted again by the date, with Anki's days
rng, cutoff = random.Random(4), col.sched.day_cutoff
rollover = datetime.datetime.fromtimestamp(cutoff).hour


def the_day(ms):  # Anki counts answers from the future as today's
    return (datetime.datetime.fromtimestamp(min(ms / 1000, cutoff - 1)) - datetime.timedelta(hours=rollover)).date()


for _ in range(60):
    some = {}
    for cid in range(rng.randint(0, 40)):
        t, revs = cutoff - rng.uniform(5, 25) * 86400, []
        for _ in range(rng.randint(2, 12)):
            revs.append((int(t * 1000), rng.randint(1, 4)))
            t += rng.choice([60, 3000, 20000, 60000, 80000, 90000, 200000]) * rng.uniform(0.5, 1.5)
        some[cid] = {"revs": revs, "complete": True}
    for limit in (10 ** 6, 40):
        cards = real_optimizer.usable(some, limit)
        assert [[r for _, r in revs] for revs in cards] == [c[0] for c in real_optimizer.build_dataset(some, max_reviews=limit)], "described are the reviews that are used"
        n, same_day = sum(len(revs) - 1 for revs in cards), sum(the_day(a[0]) == the_day(b[0]) for revs in cards for a, b in zip(revs, revs[1:]))
        want = f"{n:,} reviews of {len(cards):,} cards" + (f" (including {same_day:,} same-day review{'s' * (same_day != 1)})" if same_day else "")
        assert training.described(cards, cutoff) == want, (training.described(cards, cutoff), want)
for hours, said in (((0.05, 23.9), " (including 1 same-day review)"), ((23.9, 24.1), "")):  # nearly 24 hours, but one day; 12 minutes, but the next day
    revs = [(int((cutoff - 5 * 86400 + h * 3600) * 1000), 3) for h in hours]
    assert training.described([revs], cutoff) == "1 reviews of 1 cards" + said, hours
ops.save_settings(col, dict(ops.get_config(col), params=current))
warned.clear()
addon.on_optimize()  # this collection has a handful of reviews
assert "usable reviews; at least 400 are needed" in warned[-1], warned
own_search = col.decks.get_config(1)
col.decks.update_config(dict(own_search, weightSearch="tag:x ("))
addon.on_optimize()
assert "(preset “Default”) has a mistake" in warned[-1] and "tag:x (" in warned[-1] and len(warned) == 2, warned
col.decks.update_config(own_search)
for change, first in (({}, "All decks"), ({"onlyListedDecks": True, "decks": [{"deck": "Default"}]}, "The decks listed in Settings"),
                      ({"decks": [{"deck": "Default", "params": current}]}, "All decks without their own parameters")):
    ops.save_settings(col, dict(ops.get_config(col), **change))
    offered = []
    addon.pick = lambda *a, **k: (offered.extend(a[3]), (None, False))[1]
    addon.on_optimize()
    assert offered[0] == first and offered[1:] == [r["deck"] for r in change.get("decks", [])], offered
ops.save_settings(col, dict(ops.get_config(col), onlyListedDecks=False, decks=[]))

# settings are validated fully
good_cfg = ops.get_config(col)
assert ops.validate(good_cfg) is None
for bad in ({"retention": "high"}, {"retention": float("nan")}, {"maxInterval": 0}, {"maxInterval": "x"},
            {"maxInterval": 30.5}, {"minLearningSecs": 60.5}, {"optimizerEpochs": 2.5}, {"minLearningSecs": 86400}, {"fuzz": "yes"}, {"decks": {}}, {"decks": [{"deck": ""}]},
            {"decks": [{"deck": "A", "retention": 2}]}, {"params": [0.1] * 33}, {"params": current[:25] + [0] + current[26:]}, {"params": current[:8] + [-3] + current[9:]},
            {"params": [float("inf")] + [0.1] * 33}, {"optimizerEpochs": 0}):
    assert ops.validate(dict(good_cfg, **bad)) is not None, bad

# ------------------------------------------------------------------ the settings form
real_dialog, names = addon.SettingsDialog, [d.name for d in col.decks.all_names_and_ids()]
exam = col.decks.id("Exam")
own = [round(x + 0.01, 4) for x in ops.DEFAULT_CONFIG["params"]]
full = dict(ops.get_config(col), retention=0.875, maxInterval=400, onlyListedDecks=True, fuzz=False,
            decks=[{"deck": "Exam", "id": exam, "retention": 0.93, "maxInterval": 60, "params": own}, {"deck": "Default"}])
for cfg in (ops.get_config(col), full, dict(ops.DEFAULT_CONFIG)):
    assert addon.SettingsDialog(None, cfg, names).value() == cfg, "opening and saving changes nothing"
for on in (True, False):  # the label on the cards, also in settings from before it existed
    d = addon.SettingsDialog(None, dict(full, showLabel=on), names)
    assert d.label.isChecked() == on
    assert not d.details.isChecked() and d.details.isEnabled() == on, "stability and difficulty: off, and only with the label"
    d.label.setChecked(not on)
    assert d.details.isEnabled() != on
    d.details.setChecked(True)
    assert d.value() == dict(full, showLabel=not on, showDetails=True) and '"showDetails": true' in ops.build_block(d.value()) and f'"showLabel": {json.dumps(not on)}' in ops.build_block(d.value())
assert ops.DEFAULT_CONFIG["showLabel"] and not ops.DEFAULT_CONFIG["showDetails"] and ops.validate(dict(full, showLabel="yes")) and ops.without_damage(dict(full, showLabel=None))["showLabel"]
d = addon.SettingsDialog(None, dict(full, retention=0.85, risingRetention=False), names)
assert d.rising_note.isHidden() and not d.value()["risingRetention"]
d.rising.setChecked(True)
assert not d.rising_note.isHidden() and d.value()["risingRetention"] and "about 80%" in d.rising_note.text() and "about 88%" in d.rising_note.text()
d.retention.setValue(90)
assert "about 85%" in d.rising_note.text() and "about 93%" in d.rising_note.text(), "follows the retention in the window"
d = addon.SettingsDialog(None, full, names)
d.enabled.setChecked(False)
d.retention.setValue(85.5)
d.max_interval.setValue(1000)
d.table.cellWidget(0, 1).lineEdit().clear()  # "Same as all"
d.table.cellWidget(0, 2).lineEdit().clear()
d.table.selectRow(0)
d.drop_params()
d.table.selectRow(1)
d.remove_rule()
settings_module = sys.modules["fsrs7_sync.settings_dialog"]
settings_module.pick = lambda *a, **k: (next(n for n in a[3] if n == "Default"), True)  # Exam isn't offered twice
d.ask_deck()
d.table.cellWidget(1, 2).setValue(30)
assert d.value() == dict(full, enabled=False, retention=0.855, maxInterval=1000,
                         decks=[{"deck": "Exam", "id": exam}, {"deck": "Default", "maxInterval": 30}]), d.value()
problems = []
settings_module.showWarning = lambda text, **k: problems.append(text)
for text in ("1, 2, 3", "a, b", ""):
    d.params.setPlainText(text)
    d.accept()
assert len(problems) == 3 and d.result() == 0, "a mistake keeps the form open"
d.params.setPlainText(json.dumps(own))
d.accept()
assert len(problems) == 3 and d.result() == 1 and d.value()["params"] == own

# ------------------------------------------------------------------ using the fields with mouse and keyboard
from PyQt6.QtTest import QTest  # noqa: E402
Q = __import__("aqt.qt", fromlist=["qt"])
Key = Q.Qt.Key


def open_decks(cfg):
    global d
    d = addon.SettingsDialog(None, cfg, ["Default", "Exam", "Other"])
    d.show()
    d.findChild(settings_module.QTabWidget).setCurrentIndex(1)
    d.activateWindow()
    QTest.qWait(20)
    return [(d.table.cellWidget(i, 1), d.table.cellWidget(i, 2)) for i in range(d.table.rowCount())]


def click(field):
    QTest.mouseClick(field.lineEdit(), Q.Qt.MouseButton.LeftButton, pos=Q.QPoint(20, 8))
    QTest.qWait(10)


def press(*keys):
    for k in keys:
        focus = d.focusWidget()
        for one in ([k] if not isinstance(k, str) else k):
            (QTest.keyClicks if isinstance(k, str) else QTest.keyClick)(focus, one)
        QTest.qWait(5)


def wheel(widget):
    at = Q.QPoint(10, 5)
    app.sendEvent(widget, Q.QWheelEvent(Q.QPointF(at), Q.QPointF(widget.mapToGlobal(at)), Q.QPoint(), Q.QPoint(0, -120), Q.Qt.MouseButton.NoButton,
                                        Q.Qt.KeyboardModifier.NoModifier, Q.Qt.ScrollPhase.NoScrollPhase, False))


two = dict(ops.DEFAULT_CONFIG, retention=0.9, decks=[{"deck": "Exam", "id": exam, "retention": 0.85}, {"deck": "Default"}])
(r0, m0), (r1, m1) = open_decks(two)
assert r1.text() == "Same as all (90.0 %)" and m1.text() == "Same as all (36,500 days)" and r0.text() == "85.0 %"
assert [b.isEnabled() for b in d.row_buttons] == [False, False], "nothing is selected yet"
click(r1)
press("87")
assert r1.text() == "87 %" and d.value()["decks"][1]["retention"] == 0.87, "one click, then typing replaces Same as all"
assert d.table.currentRow() == 1 and [b.isEnabled() for b in d.row_buttons] == [True, False]
press(Key.Key_Backspace, Key.Key_Backspace, Key.Key_Backspace, Key.Key_Backspace)
assert r1.text() == "Same as all (90.0 %)" and "retention" not in d.value()["decks"][1], r1.text()
click(r1)
click(r1)  # a second click selects it again
press("92.5")
assert r1.value() == 92.5
click(r0)
press("9")
assert d.value()["decks"][0]["retention"] == 0.85, "a number that isn't finished doesn't count"
press(Key.Key_Tab)
assert r0.text() == "85.0 %" and m0.hasFocus(), "Tab goes to the next field"
press("30", Key.Key_Tab)
assert m0.value() == 30 and r1.hasFocus()
press("88", Key.Key_Return)
assert d.isVisible() and r1.value() == 88, "Enter confirms the number, it doesn't close the window"
press(Key.Key_Delete, Key.Key_Down)
assert r1.value() == 89.5, "the arrows start from the value of all decks"
r1.setValue(50)
press(Key.Key_Down)
assert r1.value() == 50 and not r1.is_shared(), "and don't fall back to it"
r0.setFocus()
r1.clearFocus()
before = d.value()
for widget in (r1, m1, d.coverage, d.retention, d.optimize.target):
    wheel(widget)
assert d.value() == before, "the mouse wheel changes nothing by accident"
wheel(r0)
assert r0.value() == 84.5, "but works in the field in use"
r1.lineEdit().clear()
d.retention.setValue(80)
d.max_interval.setValue(365)
assert r1.text() == "Same as all (80.0 %)" and m1.text() == "Same as all (365 days)" and r0.value() == 84.5
settings_module.pick = lambda *a, **k: (a[3][0], True)
d.table.setCurrentCell(0, 0)
d.remove_rule()
d.ask_deck()
assert d.table.cellWidget(1, 1).hasFocus() and d.table.currentRow() == 1, "a new deck is ready for typing"
press("91")
assert d.value()["decks"][1]["retention"] == 0.91 and d.optimize.target.count() == 3
Q.QLocale.setDefault(Q.QLocale("pl_PL"))
(r0, m0), (r1, m1) = open_decks(two)
for text in ("87.5", "86,5"):  # a dot and a comma both work
    click(r1)
    press(text, Key.Key_Return)
    assert r1.value() == float(text.replace(",", ".")), (text, r1.text())
assert r0.text() == "85,0 %"
Q.QLocale.setDefault(Q.QLocale("en_US"))

# ------------------------------------------------------------------ optimizing in the settings form
jobs, asked_there = [], []


class Job(SyncQuery):
    def run_in_background(self, **k):
        jobs.append(super().run_in_background)


settings_module.QueryOp = Job
trained = types.SimpleNamespace(params=[round(x + 0.02, 4) for x in ops.DEFAULT_CONFIG["params"]], before=0.4, after=0.35, better=True,
                                same=False, used="500 reviews of 90 cards (including 120 same-day reviews)", doubt="", instead="")
real_train, seen_there = training.train, []


def fake_train(c, cfg, deck, cancelled, show):
    seen_there.append((cfg, deck))
    if cancelled():
        raise real_optimizer.Cancelled()
    show("500 reviews of 90 cards", 3, 12, 7)
    shown.append((panel.status.text(), panel.bar.value(), panel.bar.maximum(), panel.button.text(), d.save.isEnabled()))
    return trained


training.train, shown = fake_train, []
open_decks(two)
panel, kept = d.optimize, col.get_config(ops.CONFIG_KEY)
d.retention.setValue(83)
panel.button.click()
assert panel.running and not d.save.isEnabled() and panel.button.text() == "Stop"
jobs.pop()()
assert shown == [("Optimizing on 500 reviews of 90 cards… about 7 s left", 3, 12, "Stop", False)], shown
assert seen_there[-1] == (dict(two, retention=0.83), None), "it uses the settings in the window"
assert d.value()["params"] == trained.params and d.save.isEnabled() and not panel.running and panel.status.text().startswith(
    "New parameters for “All decks” from 500 reviews of 90 cards (including 120 same-day reviews). Log loss 0.4000 → 0.3500, lower is better. Press Save")
assert col.get_config(ops.CONFIG_KEY) == kept, "nothing is saved before Save"
panel.target.setCurrentIndex(1)
panel.button.click()
jobs.pop()()
assert seen_there[-1][1] == "Exam" and d.value()["decks"][0]["params"] == trained.params and "params" not in d.value()["decks"][1]
assert d.table.item(0, 3).text() == "Own" and panel.target.currentText() == "Exam" and panel.target.itemText(0) == "All decks without their own parameters"
d.table.setCurrentCell(0, 0)
assert d.row_buttons[1].isEnabled()
d.drop_params()
assert not d.row_buttons[1].isEnabled() and panel.target.itemText(0) == "All decks"
# stopped, or the deck taken out meanwhile: nothing changes
now = d.value()
panel.button.click()
panel.button.click()
try:
    jobs.pop()()
except real_optimizer.Cancelled:
    pass
assert d.value() == now and "Stopped" in panel.status.text() and d.save.isEnabled()
panel.button.click()
d.remove_rule()
now = d.value()
jobs.pop()()
assert d.value() == now and "isn't listed" in panel.status.text(), panel.status.text()
# not better: asks; the same again: says so; too few reviews or a mistake: says so
trained.better = False
for answer in (False, True):
    settings_module.askUser = lambda text, **k: asked_there.append(k) or answer
    panel.target.setCurrentIndex(0)
    d.params.setPlainText(json.dumps(own))
    panel.button.click()
    jobs.pop()()
    assert d.value()["params"] == (trained.params if answer else own) and asked_there[-1] == {"parent": d, "defaultno": True}
# better, but with long intervals nobody has tried: asks too, and says it when they stay the same
trained.better, trained.doubt = True, "New cards would come back after 95 days."
for answer in (False, True):
    settings_module.askUser = lambda text, **k: asked_there.append((text, k)) or answer
    d.params.setPlainText(json.dumps(own))
    panel.button.click()
    jobs.pop()()
    assert d.value()["params"] == (trained.params if answer else own) and asked_there[-1][1] == {"parent": d, "defaultno": True}
    assert "after 95 days." in asked_there[-1][0] and ("New parameters" if answer else "were kept") in panel.status.text(), panel.status.text()
settings_module.askUser = lambda *a, **k: 1 / 0
# too few reviews for that: the default ones, without a question
trained.better, trained.instead = False, "95 days would be a guess, so the default parameters are used instead."
d.params.setPlainText(json.dumps(own))
panel.button.click()
jobs.pop()()
assert d.value()["params"] == trained.params and "Optimized on 500 reviews" in panel.status.text() and trained.instead + " Press Save" in panel.status.text()
trained.same = True
panel.button.click()
jobs.pop()()
assert panel.status.text().startswith("Nothing was changed.") and panel.status.text().endswith(trained.instead)
trained.instead = ""
panel.button.click()
jobs.pop()()
assert "up to date" in panel.status.text() and panel.status.text().endswith("the same ones again.")
training.train = real_train
panel.button.click()
jobs.pop()()
assert "at least 400 are needed" in panel.status.text() and d.save.isEnabled()
own_search = col.decks.get_config(1)
col.decks.update_config(dict(own_search, weightSearch="tag:x ("))
panel.button.click()
jobs.pop()()
assert "has a mistake" in panel.status.text() and d.save.isEnabled() and not panel.running
col.decks.update_config(own_search)
d.params.setPlainText("1, 2")
panel.button.click()
assert "Please correct the settings first" in panel.status.text() and not jobs and not panel.running
d.params.setPlainText(json.dumps(own))
training.train = fake_train
panel.button.click()
d.reject()
try:
    jobs.pop()()
except real_optimizer.Cancelled:
    pass
assert not panel.running and panel.status.text() == "" and col.get_config(ops.CONFIG_KEY) == kept, "closing the window stops it"
training.train, settings_module.QueryOp = real_train, SyncQuery

# ------------------------------------------------------------------ comparing FSRS-6 and FSRS-7
charts, comparison = sys.modules["fsrs7_sync.charts"], sys.modules["fsrs7_sync.comparison"]
waiting = []


class LaterQuery(SyncQuery):
    def run_in_background(self, **k):
        waiting.append(super().run_in_background)


charts.QueryOp = LaterQuery
result = comparison.on_reviews(col, ops.DEFAULT_CONFIG)
result.cards, result.reviews, result.loss_6, result.loss_7, result.default_6, result.default_7 = 1000, 800, 0.35, 0.33, 0, 0
result.retention_6, result.retention_7 = 0.9, 0.875
result.decks, result.times = 3, [[(0.002, 200, 0.9, 1.0, 0.91), (0.4, 100, 0.8, 1.0, 0.85), (2, 300, 0.9, 0.95, 0.91), (12, 100, 0.85, 0.9, 0.85)]] + [[]] * 5
result.times[3] = result.times[0][2:] + [(40, 50, 0.8, 0.9, 0.82)]
result.said_6, result.said_7 = [(0.8, 400, 0.9), (0.95, 400, 0.88)], [(0.86, 400, 0.87), (0.9, 400, 0.9)]
result.due_6, result.due_7 = [100 + 7 * d for d in range(31)], [140 + 9 * d for d in range(31)]
calculated, compute = [], comparison.on_reviews
comparison.on_reviews = lambda c, cfg, progress: (progress(0, 1), calculated.append(cfg), result)[2]
fitted = dict(full, onlyListedDecks=False, decks=[], params=own)
d = addon.SettingsDialog(None, fitted, names)
tabs, tab = d.findChild(settings_module.QTabWidget), d.comparison
assert [tabs.tabText(i) for i in range(tabs.count())] == ["General", "Decks", "Optimizer", "Compare with FSRS-6", "Insights"] and not waiting, "nothing is calculated before it is opened"
tabs.setCurrentIndex(3)
assert len(waiting) == 1 and tab.plot.graph is None and tab.plot.message.startswith("Comparing")
waiting.pop()()
g = tab.plot.graph
assert calculated == [fitted] and [n for _, n in g.ticks] == ["10 min", "1 h", "6 h", "1 day", "3 days", "10 days"], g.ticks
assert [x.values for x in g.series] == [[0.91, 0.85, 0.91, 0.85], [1.0, 1.0, 0.95, 0.9], [0.9, 0.8, 0.9, 0.85]] and g.low == 0.7
assert g.series[2].dots[2] == max(g.series[2].dots) == 7, "bigger dots for more answers"
assert "On 700 answers in 3 decks, FSRS-7 was 1.4 and FSRS-6 8.6 percentage points off on average; after a day or more, 0.8 and 5.0." in tab.note.text() \
    and "Both were fitted" in tab.note.text(), tab.note.text()
assert [n for _, n in charts.time_axis([6 / 86400, 0.002, 400])["ticks"]][:2] == ["10 s", "1 min"], "answers seconds apart have a time too"
tab.kind.setCurrentIndex(3)
assert "after answering Good" in tab.title.text() and "after a day or more" not in tab.note.text() and "same day" not in tab.note.text()
tab.kind.setCurrentIndex(1)
assert tab.plot.graph.rows[0][0] == tab.plot.graph.ticks[0][1] == "1 min" and "should remember a new card after answering Again" in tab.title.text() and "too few" in tab.note.text() and len(tab.plot.graph.series) == 2
tab.kind.setCurrentIndex(0)
tab.numbers.setChecked(True)
assert [tab.table.item(0, c).text() for c in range(4)] == ["about 3 min (200 answers)", "91%", "100%", "90%"]
tab.graph.setCurrentIndex(1)
g = tab.plot.graph
assert not tab.kind.isVisibleTo(tab) and g.x == [0.8, 0.86, 0.9, 0.95] == g.series[2].values, "every version has its own points"
assert g.series[0].values == [None, 0.87, 0.9, None] and g.series[1].values == [0.9, None, None, 0.88]
assert "FSRS-7 was closer" in tab.note.text() and "Both were fitted" in tab.note.text(), tab.note.text()
assert [tab.table.item(1, c).text() for c in range(4)] == ["FSRS-7 predicted 86% (400 answers)", "87%", "–", "86%"]
tab.graph.setCurrentIndex(2)
assert [tab.table.item(30, c).text() for c in range(3)] == ["within 30 days", "410", "310"] and tab.stack.currentIndex() == 1
assert "(on average 87.5% with FSRS-7, 90% with FSRS-6)" in tab.note.text(), tab.note.text()
tab.numbers.setChecked(False)
for width in (300, 640, 1500):  # draws at every size, also with the mouse on it
    tab.plot.resize(width, 240)
    for i in range(3):
        tab.graph.setCurrentIndex(i)
        for x in (0, width // 2, width):
            at = settings_module.QWidget().mapToGlobal(charts.QPointF(x, 90))
            tab.plot.mouseMoveEvent(types.SimpleNamespace(position=lambda x=x: charts.QPointF(x, 90), globalPosition=lambda at=at: at))
            assert tab.plot.at is not None and not tab.plot.grab().isNull()
assert tab.plot.at == 30, "the last day is found at the right edge"
# changed settings are compared before they are saved, unchanged ones aren't calculated again
tabs.setCurrentIndex(0)
tabs.setCurrentIndex(3)
assert not waiting
d.retention.setValue(80)
tabs.setCurrentIndex(0)
tabs.setCurrentIndex(3)
d.retention.setValue(81)
tabs.setCurrentIndex(0)
tabs.setCurrentIndex(3)
assert len(waiting) == 2 and tab.result is None
try:
    waiting.pop(0)()
except RuntimeError as e:
    assert "outdated" in str(e)  # a calculation for older settings stops
else:
    raise AssertionError("an outdated calculation went on")
waiting.pop()()
assert calculated[-1]["retention"] == 0.81 and tab.result is result and len(calculated) == 2
d.params.setPlainText("1, 2")
tabs.setCurrentIndex(0)
tabs.setCurrentIndex(3)
assert tab.plot.message.startswith("Please correct the settings first") and not waiting and tab.result is None
tab.graph.setCurrentIndex(0)
assert tab.plot.graph is None, "no graph of settings with a mistake"
d.params.setPlainText(json.dumps(own))
tabs.setCurrentIndex(0)
tabs.setCurrentIndex(3)
d.reject()
try:
    waiting.pop()()
except RuntimeError:
    pass
assert tab.result is None, "closing the window stops the calculation"
# what it says about fairness, and with few reviews
for default_7, default_6, words in ((400, 900, "FSRS-6 uses its default"), (600, 0, "FSRS-7 still uses its default"), (600, 900, "")):
    result.default_6, result.default_7 = default_6, default_7
    for note in (charts.said_graph(result).note, charts.forgetting_graph(result, 0).note):
        assert words in note and ("Not quite fair" in note) == bool(words), note
result.loss_6 = 0.31
assert "FSRS-6 was closer" in charts.said_graph(result).note
result.said_6 = result.said_6[:1]
assert charts.said_graph(result) is None and [charts.duration(d) for d in (5e-5, 0.007, 0.4, 3.21, 40, 900)] == \
    ["4 s", "10 min", "10 h", "3.2 days", "40 days", "2.5 years"]
for most, want in ((0, (1, 1)), (3, (3, 1)), (7, (8, 2)), (375, (400, 100)), (1234, (1500, 500))):
    assert charts.nice_scale(most) == want, (most, charts.nice_scale(most))
comparison.on_reviews = compute
charts.QueryOp = SyncQuery


def user(decks=1, cards=0, reviews=0, kind=0, factor=2500, fsrs=True, presets=False, name="Deck <b>{}</b> & more", gone=False):
    """A collection of someone else who installs the add-on."""
    other = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
    other.set_config("fsrs", fsrs)
    rng, used, dids = random.Random(3), 0, []
    for i in range(decks):
        did = other.decks.id(name.format(i))
        dids.append(did)
        if presets:
            conf = other.decks.get_config(other.decks.add_config_returning_id(str(i)))
            conf["fsrsParams6"] = [round(x * rng.uniform(0.95, 1.05), 4) for x in comparison.DEFAULT_6]
            other.decks.update_config(conf)
            deck = other.decks.get(did)
            deck["conf"] = conf["id"]
            other.decks.save(deck)
    for i in range(cards):
        n = other.new_note(other.models.by_name("Basic"))
        n["Front"] = str(i)
        other.add_note(n, dids[i % decks])
        t, c = time.time() - rng.uniform(1, 200) * 86400, n.cards()[0]
        for k in range(reviews):
            used = max(used + 1, int(t * 1000))
            other.db.execute("insert or ignore into revlog values (?,?,-1,?,5,1,?,5000,?)", int(t * 1000) + i, c.id, rng.choice([1, 2, 3, 3, 4]), factor, kind or int(k > 0))
            t += rng.choice([rng.uniform(60, 40000), rng.uniform(1, 30) * 86400])
            if t > time.time():
                break
        if reviews:
            c.type, c.queue, c.ivl = 2, 2, 5
            other.update_card(c)
    if gone:
        other.db.execute("update cards set did = 999 where id % 2 = 0")
    return other


from aqt import qt as Q  # noqa: E402
window = sys.modules["fsrs7_sync.progress_window"]
window.QueryOp = SyncQuery
insights_tab = sys.modules["fsrs7_sync.insights_tab"]
insights_tab.QueryOp = SyncQuery


def hover(plot):
    for x in (0, 60, 300, plot.width() - 1):
        plot.mouseMoveEvent(Q.QMouseEvent(Q.QEvent.Type.MouseMove, Q.QPointF(x, 50), Q.QPointF(x, 50), Q.Qt.MouseButton.NoButton,
                                          Q.Qt.MouseButton.NoButton, Q.Qt.KeyboardModifier.NoModifier))
        assert not plot.grab().isNull()


advised = []


def insights_of(who, cfg):
    """The Insights tab and FSRS-7 card info for this user."""
    state = col.mod, col.db.all("select * from cards")
    d = addon.SettingsDialog(None, cfg, [])
    d.show()
    d.findChild(settings_module.QTabWidget).setCurrentWidget(d.insights)
    tab = d.insights
    slow, last = tab.result
    assert (tab.stack.currentIndex() == 1) == bool(slow.cards) == tab.open.isVisible() == tab.look.isVisible(), who
    assert tab.table.rowCount() == len(slow.cards) and ("stands out" in tab.plot.message) == (not slow.cards), who
    if slow.cards:
        assert ("wasn't recorded" in tab.title.text() if not slow.total else
                f"{len(slow.cards)} cards took" in tab.title.text() or "This card took" in tab.title.text()), tab.title.text()
        assert not tab.look.isEnabled() or len(slow.cards) == 1
        assert tab.chosen() == [r.id for r in slow.cards], "nothing selected: all of them"
        row = len(slow.cards) - 1
        tab.table.selectRow(row)
        assert tab.look.isEnabled() and tab.chosen() == [slow.cards[row].id] and tab.open.text() == "Open it in the browser"
        tab.look.click()
        assert tab.view.currentIndex() == 1 and tab.card.currentData() == slow.cards[row].id and tab.plot.graph, who
    tab.view.setCurrentIndex(1)
    assert tab.card.count() >= len(last) and (tab.plot.graph is not None) == bool(last), (who, tab.plot.message)
    for i in range(min(8, tab.card.count())):
        tab.card.setCurrentIndex(i)
        assert tab.plot.graph and "chance that you remember this card now" in tab.note.text() and tab.chosen() == [tab.card.currentData()], who
        hover(tab.plot)
        said = []
        insights_tab.CardInfo.exec = lambda self: (self.show(), app.processEvents(), said.append((self.text.text(), self.note.text(), self.grab().isNull())), hover(self.plot))
        addon.showInfo = lambda text, **k: said.append((text, "", False))
        addon.show_card_info(col.get_card(tab.card.currentData()))
        del insights_tab.CardInfo.exec
        assert len(said) == 1 and not said[0][2] and ("Stability (90%)" in said[0][0] or "no FSRS-7 state" in said[0][0]), (who, said)
    for view in (1, 2):
        tab.view.setCurrentIndex(view)
        for size in ((300, 200), (700, 540), (1400, 900)):
            d.resize(*size)
            app.processEvents()
            assert not d.grab().isNull() and tab.note.height() >= tab.note.heightForWidth(tab.note.width()), (who, size)
    assert tab.group.count() == 1 + sum("retention" in r for r in cfg["decks"]), who
    for i in range(tab.group.count()):
        tab.group.setCurrentIndex(i)
        r = tab.advice[tab.group.currentData()]
        if r == "few":
            assert "enough reviews" in tab.plot.message and tab.stack.currentIndex() == 0 and not tab.title.text(), who
        else:
            assert tab.stack.currentIndex() == 2 and tab.levels.rowCount() == len(r.rows) and "you would spend" in tab.title.text(), (who, r)
            marked = [tab.levels.item(k, 0).text() for k in range(len(r.rows)) if "(now)" in tab.levels.item(k, 0).text()]
            assert marked == [f"{insights_tab.percent(r.now)} (now)"] and not tab.open.isVisible(), (who, marked)
            advised.append(who)
    if tab.group.count() == 1:  # another retention in the window counts at once
        d.retention.setValue(77)
        tab.refresh()
        assert tab.cfg["retention"] == 0.77 and (tab.advice[None] == "few" or tab.advice[None].now == 0.77), who
    d.reject()
    d.deleteLater()
    assert state == (col.mod, col.db.all("select * from cards")), "it only reads"


def progress_of(who, cfg):
    """My progress: the window for this user, at a small and a normal size."""
    state = col.mod, col.db.all("select * from cards")
    p = addon.ProgressDialog(None, cfg)
    r = p.result_
    assert r is not None and "calculated" not in p.today.text(), (who, p.today.text())
    p.show()
    for size in ((480, 300), (600, 560), (1300, 900)):
        p.resize(*size)
        app.processEvents()
        assert not p.grab().isNull() and p.today.height() >= p.today.heightForWidth(p.today.width()), who
    studied = col.db.scalar("select count(distinct cid) from revlog")
    assert (r.cards < studied if cfg["onlyListedDecks"] else r.cards == studied) and 0 <= r.known <= r.cards, (who, r.cards, studied)
    assert (p.plot.graph is not None) == (r.cards > 0 and len(r.days) > 2) and ("studied" in p.known.text()), who
    assert [c.text() for c in p.numbers[30]][0] == f"{r.answers[30][0]:,}" and p.advice.isVisible() == bool(p.advice.text())
    if p.plot.graph:
        for x in (0, 60, 300, p.plot.width() - 1):  # the tooltip anywhere
            p.plot.mouseMoveEvent(Q.QMouseEvent(Q.QEvent.Type.MouseMove, Q.QPointF(x, 50), Q.QPointF(x, 50), Q.Qt.MouseButton.NoButton,
                                                Q.Qt.MouseButton.NoButton, Q.Qt.KeyboardModifier.NoModifier))
            assert not p.plot.grab().isNull()
    p.reject()
    assert p.closed and state == (col.mod, col.db.all("select * from cards")), "it only reads"
    p.deleteLater()


mine = col, mw.col
timeless = user(2, 200, 9)  # imported reviews can have no times
timeless.db.execute("update revlog set time = 0")
for who, someone, cfg, dots in (
        ("just installed Anki", user(), {}, False), ("no times recorded", timeless, {}, True), ("new cards only", user(3, 30), {}, False), ("first day", user(1, 12, 1), {}, False),
        ("a few reviews", user(2, 15, 4), {}, False), ("one deck", user(1, 150, 8), {}, True), ("300 decks", user(300, 600, 6, presets=True), {}, True),
        ("SM-2, FSRS never on", user(4, 200, 8, fsrs=False), {}, True), ("only cut-off histories", user(2, 100, 8, kind=1), {}, False),
        ("only one listed deck", user(5, 300, 8), dict(onlyListedDecks=True, decks=[{"deck": "Deck <b>1</b> & more", "retention": 0.8}]), True),
        ("no deck listed", user(5, 100, 5), dict(onlyListedDecks=True), False), ("lost decks", user(4, 200, 8, gone=True), {}, True)):
    mw.col = col = someone  # SyncQuery reads col
    progress_of(who, dict(ops.DEFAULT_CONFIG, **cfg))
    insights_of(who, dict(ops.DEFAULT_CONFIG, **cfg))
    d = addon.SettingsDialog(None, dict(ops.DEFAULT_CONFIG, **cfg), [])
    d.resize(700, 540)
    tab = d.comparison
    d.findChild(settings_module.QTabWidget).setCurrentIndex(3)
    for i, graph in enumerate(charts.GRAPHS):
        for kind in range(len(charts.KINDS) if i == 0 else 1):
            tab.graph.setCurrentIndex(i)
            tab.kind.setCurrentIndex(kind)
            texts = tab.title.text() + tab.note.text() + tab.plot.message
            assert not isinstance(tab.result, str) and not tab.grab().isNull() and "failed" not in texts, (who, graph, tab.result)
            assert "Deck <b>" not in texts and "Default" not in texts, (who, "no single deck is named", texts)
            if i == 0:
                g = tab.plot.graph
                assert g and all(0 <= v <= 1 for x in g.series for v in x.values), (who, "the first graph always shows something")
                if kind == 0:
                    assert (len(g.series) == 3) == dots, (who, tab.result.times[0])
    d.reject()
    someone.close()
col, mw.col = mine
# ---- cards from Insights open in the browser, which needs this window closed
mw.col = col = someone = user(2, 150, 14)
ops.save_settings(col, ops.get_config(col))
ops.rebuild_states(col, ops.get_config(col))
from aqt.qt import QMessageBox  # noqa: E402
for button, key, says in ((QMessageBox.StandardButton.Save, None, True), (QMessageBox.StandardButton.Discard, None, False),
                          (QMessageBox.StandardButton.Cancel, None, None), (None, Q.Qt.Key.Key_Escape, None), (None, Q.Qt.Key.Key_Return, True)):
    def reply(button=button, key=key):
        box = next(x for x in QApplication.topLevelWidgets() if isinstance(x, QMessageBox) and x.isVisible())
        box.button(button).click() if button else QTest.keyClick(box, key)
    Q.QTimer.singleShot(50, reply)
    assert settings_module.ask_to_save(None) is says, (button, key)
real_ask, real_accept_warning, asked = settings_module.askUser, settings_module.showWarning, []
settings_module.showWarning = lambda text, **k: asked.append(text)
opened, real_open = [], addon.dialogs.open
addon.dialogs.open = lambda name, *a, **k: opened.append((name, k["search"][0]))
before = addon.get_config()
for change, answer, saved, closes in (
        (None, None, False, True), (lambda d: d.retention.setValue(77), True, True, True), (lambda d: d.retention.setValue(66), False, False, True),
        (lambda d: d.retention.setValue(66), None, False, False),
        (lambda d: d.params.setPlainText("1, 2"), True, False, False), (lambda d: d.params.setPlainText("x"), False, False, True),
        (lambda d: setattr(d.optimize, "running", True), False, False, False), (lambda d: setattr(d.optimize, "running", True), True, False, True)):
    def use(d):
        d.show()
        d.findChild(settings_module.QTabWidget).setCurrentWidget(d.insights)
        assert d.insights.result[0].cards
        if change:
            change(d)
        d.insights.table.selectRow(1)
        d.wanted_ = d.insights.chosen()
        d.insights.open.click()
        assert d.isVisible() != closes, (change, answer)
        use.cards = d.wanted_ if closes else None
        if not closes:
            assert d.wanted is None
            d.optimize.running = False
            d.reject()
        return d.result()
    asked.clear()
    opened.clear()
    settings_module.askUser = lambda text, **k: (asked.append(text), answer)[1]
    settings_module.ask_to_save = lambda parent: (asked.append("save?"), answer)[1]
    addon.SettingsDialog.exec = use
    addon.on_settings()
    assert len(asked) == (0 if change is None else 1 if closes or not answer else 2), (asked, answer)
    assert opened == ([("Browser", f"cid:{use.cards[0]}")] if closes else []), (opened, use.cards)
    assert (addon.get_config()["retention"] == 0.77) == saved, addon.get_config()["retention"]
    ops.save_settings(col, before)
del addon.SettingsDialog.exec
addon.dialogs.open, settings_module.askUser, settings_module.showWarning = real_open, real_ask, real_accept_warning
d = addon.SettingsDialog(None, addon.get_config(), [])  # closed while it still calculates, and an error
insights_tab.QueryOp = type("Never", (SyncQuery,), dict(run_in_background=lambda self, **k: opened.append(self)))
d.findChild(settings_module.QTabWidget).setCurrentWidget(d.insights)
assert "Reading" in d.insights.plot.message and not d.insights.open.isVisible()
d.insights.view.setCurrentIndex(1)
assert "Reading" in d.insights.plot.message
opened[-1].err(ValueError("no <disk>"))
assert d.insights.plot.message == "This couldn't be calculated: no <disk>"
d.insights.result = None
d.reject()
opened[-1].ok(("late", "late"))
assert d.insights.result is None

# ---- what each retention costs: results, late ones, other settings meanwhile, an error
A = insights_tab.advisor
sample = types.SimpleNamespace(now=0.8, cards=1000, coming=200, lately=12.3, rows=[
    types.SimpleNamespace(retention=x, minutes=m, reviews=m * 6, known=k, extra=e, price=2.5)
    for x, m, k, e in ((0.7, 5, 800, None), (0.8, 9.97, 880, 22.7), (0.95, 120, 960, 502.2))])
real_read, real_play = A.read, A.play
A.read, A.play = lambda col, cfg, group: (cfg, group), lambda data, progress: (progress(0, 1), played.append(data), sample)[2]
opened, played = [], []
two = dict(ops.DEFAULT_CONFIG, retention=0.8, decks=[{"deck": "<b>X</b>", "retention": 0.9}])
d = addon.SettingsDialog(None, two, [])
tab = d.insights
d.show()
d.findChild(settings_module.QTabWidget).setCurrentWidget(tab)
tab.view.setCurrentIndex(2)
assert "Playing through" in tab.plot.message and tab.group.isVisible() and tab.group.count() == 2
first = opened[-1]
tab.group.setCurrentIndex(1)
second = opened[-1]
assert second is not first
waiting_now = len(opened)
first.run = SyncQuery.run_in_background
first.run(first)
assert len(opened) == waiting_now and None not in tab.advice, "nobody looks at the first one any more"
SyncQuery.run_in_background(second)
assert len(opened) == waiting_now + 1 and not played
SyncQuery.run_in_background(opened[-1])
assert played[0][1] == "<b>X</b>" and tab.stack.currentIndex() == 2 and tab.levels.rowCount() == 3
shown = [[tab.levels.item(i, j).text() for j in range(5)] for i in range(3)]
assert shown[1] == ["80% (now)", "10 min", "60", "880 (88%)", "23 min"] and shown[0][4] == "–" and shown[2][1] == "2.0 h", shown
assert "know about 880 of 1,000 cards in a year" in tab.title.text() and "2.5 min for each one" in tab.note.text() and "New cards: 200" in tab.note.text()
tab.group.setCurrentIndex(0)
assert "Playing through" in tab.plot.message and not tab.title.text()
opened[-1].err(ValueError("no <disk>"))
assert tab.plot.message == "This couldn't be calculated: no <disk>"
d.params.setPlainText("1, 2")
tab.refresh()
assert "correct the settings" in tab.plot.message and not tab.group.isVisible()
d.reject()
A.read, A.play = real_read, real_play
insights_tab.QueryOp = SyncQuery

# ---- the graph on Anki's main screen
def main_screen_shows():
    content = types.SimpleNamespace(tree="T", stats="S")
    addon.on_main_screen(None, content)
    assert content.tree == "T" and content.stats.endswith("S")
    return "fsrs7-coming-back" in content.stats
assert addon.is_on() and not main_screen_shows(), "no card comes back today: nothing"
cid = col.db.scalar("select id from cards")
col.db.execute("update cards set queue = 1, type = 3, due = ? where id = ?", int(time.time()) + 5, cid)
real_cutoff = time.time() + 5 < col.sched.day_cutoff
assert main_screen_shows() == real_cutoff
ops.save_settings(col, dict(addon.get_config(), showComingBack=False))
assert not main_screen_shows(), "switched off in Settings"
ops.save_settings(col, dict(addon.get_config(), showComingBack=True, enabled=False))
assert not main_screen_shows(), "FSRS-7 is off"
ops.save_settings(col, dict(addon.get_config(), enabled=True))
real_html, addon.main_screen.html = addon.main_screen.html, lambda col: 1 / 0
assert not main_screen_shows(), "an error doesn't stop Anki's main screen"
addon.main_screen.html, refreshed = real_html, []
mw.state, mw.deckBrowser = "deckBrowser", types.SimpleNamespace(refresh=lambda: refreshed.append(1))
addon.apply_settings(dict(addon.get_config(), showComingBack=False))
assert refreshed == [1] and "showComingBack" not in col.get_config(ops.SCRIPT_KEY)
mw.state = "overview"
addon.apply_settings(dict(addon.get_config(), showComingBack=True))
assert refreshed == [1]
del mw.deckBrowser
for on in (True, False):
    d = addon.SettingsDialog(None, dict(addon.get_config(), showComingBack=on), [])
    assert d.coming_back.isChecked() == on == d.value()["showComingBack"]
someone.close()
col, mw.col = mine

# My progress in words
def result(n=0, expected=None, right=None, luck=None, new=0, month=(0, None, None, None), **more):
    return types.SimpleNamespace(**{**dict(answers={1: (n, expected, right, luck), 7: month, 30: month}, new=new, unseen=0, cards=820, known=640.4, days=[2, 1, 0],
                                           known_then=[600.2, 620, 640.4], cards_then=[800, 810, 820], sampled=False), **more})
for r, want in (
        (result(), "No reviews yet today."), (result(new=1), "No reviews yet today, but 1 new card."),
        (result(unseen=12), "12 cards today, but no prediction yet to compare with."), (result(new=2, unseen=1), "1 card and 2 new cards today, but no prediction yet to compare with."),
        (result(1, 0.9, 1.0, 0.3), "1 review today. FSRS-7 expected you to remember 90%, you remembered 100%. That fits: a difference like this is normal luck."),
        (result(1200, 0.881, 0.879, 0.01, new=12), "1,200 reviews today and 12 new cards. FSRS-7 expected you to remember 88%, you remembered 88%. Just as expected."),
        (result(300, 0.88, 0.95, 0.018), "300 reviews today. FSRS-7 expected you to remember 88%, you remembered 95%. Better than expected!"),
        (result(300, 0.88, 0.8, 0.018), "300 reviews today. FSRS-7 expected you to remember 88%, you remembered 80%. Less than expected, but one hard day says little.")):
    assert window.today(r) == want, window.today(r)
assert window.known(result()) == "You would remember about 640 of the 820 cards you have studied (78%)."
for before, want in ((600, " That's 40 more than 30 days ago."), (700, " That's 60 fewer than 30 days ago."), (640.1, " As many as 30 days ago.")):
    assert window.known(result(days=[60, 30, 0], known_then=[1, before, 640.4])).endswith("(78%)." + want)
assert window.known(result(cards=1, known=0.94)) == "You would remember about 1 of the 1 card you have studied (94%)."
assert not window.advice(result()) and not window.advice(result(month=(399, 0.8, 0.9, 0.01))) and not window.advice(result(month=(5000, 0.8, 0.84, 0.01)))
assert not window.advice(result(month=(400, 0.8, 0.86, 0.04))) and "clearly more than" in window.advice(result(month=(500, 0.8, 0.86, 0.01)))
assert "clearly less than" in window.advice(result(month=(500, 0.86, 0.8, 0.01))) and addon.names.ADAPT in window.advice(result(month=(500, 0.86, 0.8, 0.01)))
assert window.known_graph(result(days=[1, 0], known_then=[1, 2], cards_then=[1, 2])) is None
for days in ([2, 1, 0], [5, 4, 3, 2, 1, 0], [6, 5, 4, 3, 2, 1, 0], list(range(30, -1, -1)), list(range(90, -1, -3))):
    for size in (1, 12, 999, 123456, 2000000):
        g = window.known_graph(result(days=days, known_then=[size * 0.8] * len(days), cards_then=[size] * len(days)))
        assert len(g.x) == len(g.heads) == len(days) == len(g.series[0].values) and g.ticks[-1] == (0, "now") and len(g.ticks) > 1, days
        assert all(g.x[0] <= x <= 0 for x, _ in g.ticks) and g.high >= size and g.heads[-1].startswith("now · ") and g.heads[-2].startswith("1 day ago" if days[-2] == 1 else "3 days ago")
# closed while it still calculates, and an error
waiting = []
class Waits(SyncQuery):
    def run_in_background(self, **k):
        waiting.append(self)
window.QueryOp = Waits
p = addon.ProgressDialog(None, dict(ops.DEFAULT_CONFIG))
p.reject()
waiting[0].ok("not shown")
waiting[0].err(ValueError("x"))
assert p.today.text() == "Reading your reviews…"
try:
    waiting[0].op(col)
    raise AssertionError("closing the window stops it")
except RuntimeError:
    pass
p = addon.ProgressDialog(None, dict(ops.DEFAULT_CONFIG))
waiting[1].err(ValueError("the reason"))
assert p.today.text() == "This couldn't be calculated: the reason"
window.QueryOp = SyncQuery
if len(sys.argv) > 2:  # screenshots
    d = addon.SettingsDialog(None, dict(full, onlyListedDecks=False), names)
    tabs = d.findChild(settings_module.QTabWidget)
    for i in range(4):
        tabs.setCurrentIndex(i)
        d.grab().save(os.path.join(sys.argv[2], f"settings{i}.png"))


def save_in_settings(**changes):
    addon.SettingsDialog = lambda parent, cfg, names: types.SimpleNamespace(wanted=None, 
        exec=lambda: True, deleteLater=lambda: None, value=lambda: dict(cfg, **changes))
    tips.clear()
    addon.on_settings()


# switching off in the settings stops the synced script, like Pause
save_in_settings(enabled=False)
assert not ops.installed_in_collection(col) and "off" in tips[0], tips
addon.on_resume()
assert ops.installed_in_collection(col) and ops.get_config(col)["enabled"]
# saved as off by an earlier version, with the script still running: put right at the next start
col.set_config(ops.CONFIG_KEY, dict(ops.get_config(col), enabled=False))
addon.on_profile_open()
assert not ops.installed_in_collection(col)
addon.on_resume()


# undoing Pause brings back the setting and the script together
script = col.get_config(ops.SCRIPT_KEY)
addon.askUser = lambda *a, **k: True
addon.on_pause()
assert not ops.installed_in_collection(col) and col.undo_status().undo == "Switch FSRS-7 off"
col.undo()
assert ops.get_config(col)["enabled"] and col.get_config(ops.SCRIPT_KEY) == script


# decks covered later get their states right away
def review_card(deck, days=(40, 20)):
    n = col.new_note(col.models.by_name("Basic"))
    n["Front"] = f"{deck} {time.time()}"
    col.add_note(n, deck)
    c = n.cards()[0]
    for k, ago in enumerate(days):
        rid = int((time.time() - ago * 86400) * 1000)
        while col.db.scalar("select 1 from revlog where id = ?", rid):
            rid += 1
        col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)", rid, c.id, -1, 3, 20, 1, 2500, 5000, min(k, 1))
    c.type, c.queue, c.ivl, c.due = 2, 2, 20, col.sched.today
    col.update_card(c)
    return c.id


in_exam = review_card(exam)
save_in_settings(onlyListedDecks=True, decks=[{"deck": "Default"}])
addon.run_upkeep(thorough=True)
assert ops.card_state(col.get_card(in_exam)) is None and in_exam in addon._upkeep["skip"]
save_in_settings(decks=[{"deck": "Default"}, {"deck": "Exam"}])
assert ops.card_state(col.get_card(in_exam)) is not None and "settings saved" in tips[-1], tips  # not replaced at once
addon._upkeep["said"] = 0  # later
# also when the change arrives from another computer
card2 = review_card(exam)
save_in_settings(decks=[{"deck": "Default"}])
addon.run_upkeep(thorough=True)
col.set_config(ops.CONFIG_KEY, dict(ops.get_config(col), decks=[{"deck": "Default"}, {"deck": "Exam"}]))
addon.run_upkeep()
assert ops.card_state(col.get_card(card2)) is not None
save_in_settings(onlyListedDecks=False, decks=[])
# changed parameters: every state is recomputed
before = ops.card_state(col.get_card(card2))
save_in_settings(params=own)
assert ops.card_state(col.get_card(card2)) != before
save_in_settings(params=list(ops.DEFAULT_CONFIG["params"]))

# parameters changed while FSRS-7 is off: the states follow when it is switched on
save_in_settings(enabled=False)
wiped = col.get_card(in_exam)
wiped.custom_data = ""
col.update_card(wiped)
before = ops.card_state(col.get_card(card2))
save_in_settings(params=own)
assert ops.card_state(col.get_card(card2)) == before and ops.card_state(col.get_card(in_exam)) is None
addon.on_resume()
assert ops.card_state(col.get_card(card2)) != before and ops.card_state(col.get_card(in_exam)) is not None
# edited while off: noticed when it is switched on, and nothing else is written
save_in_settings(enabled=False)
now = ops.card_state(col.get_card(card2))
row = col.db.scalar("select max(id) from revlog where cid = ?", card2)
col.db.execute("update revlog set ease = 1 where id = ?", row)
mods = dict(col.db.all("select id, mod from cards where id not in (?, ?)", card2, in_exam))
addon.on_resume()
assert ops.card_state(col.get_card(card2)) != now
assert mods == dict(col.db.all("select id, mod from cards where id not in (?, ?)", card2, in_exam))
col.db.execute("update revlog set ease = 3 where id = ?", row)
save_in_settings(params=list(ops.DEFAULT_CONFIG["params"]))

# Check my cards
reports = []
addon.utils = types.SimpleNamespace(showText=lambda text, **k: reports.append(text), **{
    k: getattr(addon.utils, k) for k in ("askUser", "showInfo", "showWarning", "tooltip")})
addon.run_upkeep(thorough=True)
addon.run_check()
assert "Everything is right." in reports[-1] and "PROBLEMS" not in reports[-1] and "Exam: 2 reviews" in reports[-1], reports[-1]
broken = col.get_card(card2)
kept, broken.custom_data = broken.custom_data, ""
col.update_card(broken)
addon.run_check()
assert reports[-1].startswith("PROBLEMS\n1 card without an FSRS-7 state."), reports[-1]
broken.custom_data = kept
col.update_card(broken)

# Reschedule all cards: the dialog, the result, one undo step
RealReschedule = addon.RescheduleDialog
addon.RescheduleDialog = lambda *a: types.SimpleNamespace(exec=lambda: True, deleteLater=lambda: None, choice=lambda: (None, False))
results = []
addon.showInfo = lambda text, **k: results.append(text)
due = col.get_card(card2).due
addon.run_reschedule()
assert "cards moved to their FSRS-7 dates" in results[-1] and "due today or overdue" in results[-1], results
assert col.get_card(card2).due != due and col.undo_status().undo == "Move cards to FSRS-7 dates"
col.undo()
assert col.get_card(card2).due == due
# the window: the effect first, for each deck, and only that deck is moved
move_module, waiting = sys.modules["fsrs7_sync.move_dialog"], []


class Later(SyncQuery):
    def run_in_background(self, **k):
        waiting.append(super().run_in_background)


move_module.QueryOp = Later
exam_card = review_card(col.decks.id("Law::Part"))
addon.run_rebuild()


def open_move():
    global d
    d = RealReschedule(None, addon.get_config(), addon.SYNC_FIRST)
    d.exec = lambda: True


def numbers():
    return [[int(c.text()) for c in cells] for cells in d.numbers]


open_move()
assert not d.go.isEnabled() and not d.deck.isEnabled() and d.summary.text().startswith("Calculating") and d.choice() == (None, False)
waiting.pop()()
decks = [d.deck.itemText(i) for i in range(d.deck.count())]
assert decks[0] == "All decks" and decks[-2:] == ["Law", "Law::Part"] and d.go.isEnabled(), decks
everything = numbers()
d.deck.setCurrentText("Law")
assert d.choice() == ("Law", False) and numbers() != everything and "Of 1 review cards" in d.summary.text(), d.summary.text()
due_now = lambda: col.db.scalar("select count() from cards where type = 2 and queue != -1 and due <= ? and did = ?", col.sched.today,
                                col.decks.id("Law::Part"))
assert numbers()[0][0] == due_now()
told, others = numbers()[0][1], col.db.all("select * from cards where id != ? order by id", exam_card)
addon.RescheduleDialog = lambda *a: d
addon.run_reschedule()
assert due_now() == told and "1 card of “Law” moved to its FSRS-7 date" in results[-1] and f"overdue: {told} (" in results[-1], results[-1]
assert col.db.all("select * from cards where id != ? order by id", exam_card) == others, "other decks stay as they are"
open_move()
waiting.pop()()
d.deck.setCurrentText("Law::Part")
assert "already have their FSRS-7 dates" in d.summary.text() and not d.go.isEnabled()
d.deck.setCurrentIndex(0)
assert d.go.isEnabled()
col.sched.set_due_date([exam_card], "5")
open_move()
waiting.pop()()
d.deck.setCurrentText("Law")
assert d.go.isEnabled()
d.keep_manual.setChecked(True)
assert not d.go.isEnabled() and d.choice() == ("Law", True), "a date set by hand can stay"
open_move()
d.reject()
try:
    waiting.pop()()
except RuntimeError:
    pass
assert d.moves is None and not d.deck.isEnabled(), "closing the window stops the calculation"
planned, ops.planned_moves = ops.planned_moves, lambda *a: (_ for _ in ()).throw(ValueError("odd"))
open_move()
waiting.pop()()
assert "couldn't be calculated: odd" in d.summary.text() and d.go.isEnabled()
ops.planned_moves = planned
col.remove_notes([col.get_card(exam_card).nid])
addon.run_upkeep()
addon.RescheduleDialog = lambda *a: types.SimpleNamespace(exec=lambda: True, deleteLater=lambda: None, choice=lambda: (None, False))
due = col.get_card(card2).due
mw.progress.want_cancel = lambda: True
tips.clear()
addon.run_reschedule()
assert col.get_card(card2).due == due and "No card was changed" in tips[-1], tips
mw.progress.want_cancel = lambda: False
addon.RescheduleDialog = RealReschedule

# ------------------------------------------------------------------ undo
many = [review_card(1) for _ in range(12)]
addon.run_upkeep(thorough=True)
others = {c: col.db.scalar("select mod from cards where id = ?", c) for c in many[1:]}


def answer_with_state(cid):
    """Answer like the reviewer does; the script stores a slightly different time."""
    c = col.get_card(cid)
    c.start_timer()
    states = col._backend.get_scheduling_states(cid)
    data = json.loads(c.custom_data)
    data.update(s7=33.3, f7=44.4, t7=int(time.time()) - 5)
    for k in ("again", "hard", "good", "easy"):
        getattr(states, k).custom_data = json.dumps(data)
    col.sched.answer_card(col.sched.build_answer(card=c, states=states, rating=2))


answer_with_state(many[1])
answer_with_state(many[0])
tips.clear()
addon.run_upkeep()
assert col.undo_status().undo == "Answer Card" and not tips, "new answers aren't repaired"
state = ops.card_state(col.get_card(many[1]))
col.undo()
addon.run_upkeep()
assert not tips and col.undo_status().undo == "Answer Card", f"undoing one answer repairs nothing and keeps the undo history: {tips}"
col.undo()
addon.run_upkeep(thorough=True)
assert not tips and all(col.db.scalar("select mod from cards where id = ?", c) == m for c, m in others.items() if c != many[1])
# an edited rating: only that card
edited = col.db.scalar("select max(id) from revlog where cid = ?", many[3])
col.db.execute("update revlog set ease = 1 where id = ?", edited)
addon.reset_upkeep()  # as after a restart: compares with the file on disk
addon.run_upkeep()
assert "updated" in tips[-1] and "1 card." in tips[-1], tips
assert [c for c, m in others.items() if col.db.scalar("select mod from cards where id = ?", c) != m and c != many[1]] == [many[3]]
assert sorted(os.listdir(os.path.join(FOLDER, "user_files"))) == sorted(
    os.path.basename(p) for p in (addon._snapshot_path(), addon._record_path()))

# work asked for while the upkeep runs isn't lost
addon._upkeep["running"] = True
addon.run_upkeep(thorough=True)
assert addon._upkeep["again"] is True
addon._upkeep["running"] = False
addon.run_upkeep()
assert addon._upkeep["again"] is None and not addon._upkeep["running"]

# settings saved after it was asked for, but before its turn came (an optimization was running)
class Behind(SyncQuery):
    def run_in_background(self, **k):
        ops.save_settings(col, dict(ops.get_config(col), params=other))
        super().run_in_background(**k)


addon.QueryOp = Behind
params_before = ops.get_config(col)["params"]
other = [round(x, 4) for x in addon.optimizer.clip([x * 1.2 for x in ops.DEFAULT_CONFIG["params"]])]
assert other != params_before
addon.run_upkeep(thorough=True)
addon.QueryOp = SyncQuery
assert not ops.cards_with_wrong_state(col, ops.get_config(col), ops.all_state_cids(col)), "states from the old parameters stayed"
save_in_settings(params=params_before)
assert not ops.cards_with_wrong_state(col, ops.get_config(col), ops.all_state_cids(col))


# removed while it was still looking at the cards
class Removed(SyncOp):
    def run_in_background(self, **k):
        ops.remove_from_collection(col)
        super().run_in_background(**k)


addon.CollectionOp = Removed
col.db.execute("update cards set data = '{}' where id = ?", many[4])
tips.clear()
addon.run_upkeep(thorough=True)
addon.CollectionOp = SyncOp
assert not addon._has_traces() and not tips and col.undo_status().undo == "Remove FSRS-7", (tips, col.undo_status().undo)
col.undo()
addon.on_undo(None)
addon.run_upkeep(thorough=True)
assert addon.is_on() and not ops.missing_state_cids(col)

# ------------------------------------------------------------------ changes while the review screen is open
opened = []


def refresh_if_needed():  # as Anki does
    if mw.reviewer._refresh_needed:
        opened.append("review")
        mw.reviewer._refresh_needed = None


mw.state, mw.isActiveWindow = "review", lambda: True
mw.reviewer = types.SimpleNamespace(_state_mutation_js=col.get_config(ops.SCRIPT_KEY), _refresh_needed=None, refresh_if_needed=refresh_if_needed)
for change, times in ((lambda: save_in_settings(maxInterval=50), 1), (lambda: save_in_settings(maxInterval=50), 0), (addon.on_pause, 1),
                      (lambda: (col.undo(), addon.on_undo(None)), 1), (addon.on_pause, 1), (addon.on_resume, 1),
                      (lambda: addon.on_operation(col.decks.rename(exam, "Exam 2"), None), 0), (lambda: save_in_settings(decks=[{"deck": "Exam 2", "retention": 0.8}]), 1),
                      (lambda: addon.on_operation(col.decks.rename(exam, "Exam"), None), 1), (lambda: save_in_settings(decks=[], maxInterval=36500), 1),
                      (addon.after_sync, 0), (lambda: (col.set_config(ops.SCRIPT_KEY, "// from another computer\n" + col.get_config(ops.SCRIPT_KEY)), addon.after_sync()), 1)):
    opened.clear()
    change()
    assert opened == ["review"] * times and mw.reviewer._state_mutation_js == col.get_config(ops.SCRIPT_KEY), (opened, times)
# another window has the focus: nothing plays sound in the background; Anki refreshes when its window is used again
mw.isActiveWindow = lambda: False
opened.clear()
save_in_settings(maxInterval=77)
assert opened == ["review"], "what you do yourself counts at once"
opened.clear()
col.set_config(ops.SCRIPT_KEY, "// from another computer\n" + col.get_config(ops.SCRIPT_KEY))
addon.after_sync()
assert not opened and mw.reviewer._refresh_needed is addon.RefreshNeeded.QUEUES
refresh_if_needed()
mw.isActiveWindow = lambda: True
save_in_settings(maxInterval=36500)
# during a sync, and while Anki puts another collection in place
opened.clear()
col.set_config(ops.SCRIPT_KEY, "// x\n" + col.get_config(ops.SCRIPT_KEY))
addon._session["syncing"] = True
addon.refresh_reviewer()
addon._session["syncing"], mw.col = False, None
addon.refresh_reviewer()
mw.col = col
assert not opened
addon.refresh_reviewer()
assert opened == ["review"]
# the last learning card comes straight back: the script ran for the answer, the question isn't shown again
quick = many[9]
answer_with_state(quick)
time.sleep(0.01)
answer_with_state(quick)  # its state is from less than 2 s after the previous answer
opened.clear()
as_answered = col.get_card(quick).custom_data
addon.on_operation(types.SimpleNamespace(deck=False, card=True, config=False), mw.reviewer)
addon.on_operation(types.SimpleNamespace(deck=False, card=True, config=False), None)  # then e.g. a flag
assert not opened and col.get_card(quick).custom_data == as_answered
# Anki's "Grade Now" from the browser meanwhile: the script doesn't run for it
answer_with_state(many[8])
addon.on_operation(types.SimpleNamespace(deck=False, card=True, config=False), None)
opened.clear()
as_answered = col.get_card(many[8]).custom_data
time.sleep(0.01)
changes = col._backend.grade_now(card_ids=[many[8]], rating=0)
tips.clear()
addon.on_operation(changes, None)
assert opened == ["review"] and not ops.cards_with_wrong_state(col, ops.get_config(col), [many[8]]) and not tips
assert col.get_card(many[8]).custom_data != as_answered
opened.clear()
addon.on_operation(changes, None)
assert not opened, "once"
undone = col.undo()
addon.on_undo(undone)
addon.on_operation(undone.changes, None)
assert not opened and col.get_card(many[8]).custom_data == as_answered, "undone in one step"
mw.state = "overview"

# ------------------------------------------------------------------ renaming a deck, in one undo step
save_in_settings(decks=[{"deck": "Exam", "maxInterval": 60}])
changes = col.decks.rename(exam, "Finals")
addon.on_operation(changes, None)
assert ops.get_config(col)["decks"][0]["deck"] == "Finals" and '"deck": "Finals"' in col.get_config(ops.SCRIPT_KEY)
undone = col.undo()
addon.on_operation(undone.changes, None)
assert col.decks.name(exam) == "Exam" and ops.get_config(col)["decks"][0]["deck"] == "Exam"
assert '"deck": "Exam"' in col.get_config(ops.SCRIPT_KEY) and '"deck": "Finals"' not in col.get_config(ops.SCRIPT_KEY)

# ------------------------------------------------------------------ did FSRS-7 schedule the last answer?
status = lambda: (menu.aboutToShow.emit(), menu.actions()[0].text())[1]
scripts = []
reviewer = types.SimpleNamespace(web=types.SimpleNamespace(evalWithCallback=lambda js, cb: (scripts.append(js), cb("TypeError: x"))))
shown_card = col.get_card(many[5])
addon.on_question(shown_card)
answer_with_state(many[5])
tips.clear()
addon.on_answered(reviewer, col.get_card(many[5]), 3)
assert "FSRS-7 ✓" in status() and not tips, status()
addon.on_question(col.get_card(many[6]))
addon._answers["shown"] += 60  # the script didn't run for this one
addon.on_answered(reviewer, col.get_card(many[6]), 3)
assert "didn't schedule" in tips[-1] and "script error: TypeError" in status() and scripts, (tips, status())
# shown again after an edit (the script doesn't run again): no false alarm
addon.on_question(col.get_card(many[7]))
addon._answers["shown"] -= 60
answer_with_state(many[7])
c = col.get_card(many[7])
data = json.loads(c.custom_data)
data["t7"] -= 50
c.custom_data = json.dumps(data)
addon.on_question(c)
tips.clear()
addon.on_answered(reviewer, c, 3)
assert not tips and "FSRS-7 ✓" in status(), (tips, status())
save_in_settings(onlyListedDecks=True)
addon.on_question(col.get_card(many[6]))
addon.on_answered(reviewer, col.get_card(many[6]), 3)
assert "isn't one of your FSRS-7 decks" in status() and not any("didn't schedule" in t for t in tips), status()
save_in_settings(onlyListedDecks=False)
switch = next(a for a in menu.actions() if a.text().startswith("Switch"))
assert status() and switch.text() == "Switch FSRS-7 off for now…"
addon.askUser = lambda *a, **k: True
switch.trigger()
assert status() == "FSRS-7 is off" and switch.text() == "Switch FSRS-7 on" and not ops.installed_in_collection(col)
switch.trigger()
assert ops.installed_in_collection(col) and (status(), switch.text())[1] == "Switch FSRS-7 off for now…"

# ------------------------------------------------------------------ a newer version on another computer
newer = col.get_config(ops.SCRIPT_KEY).replace(ops.VERSION_LINE + str(ops.SCRIPT_VERSION), ops.VERSION_LINE + "999")
col.set_config(ops.SCRIPT_KEY, newer)
config = col.get_config(ops.CONFIG_KEY)
for action in (addon.on_profile_open, lambda: save_in_settings(retention=0.7), addon.on_optimize, addon.on_resume,
               addon.run_rebuild, addon.run_reschedule):
    warned.clear()
    action()
    assert warned and "newer version" in warned[0], warned
addon.run_upkeep(thorough=True)
assert col.get_config(ops.SCRIPT_KEY) == newer and col.get_config(ops.CONFIG_KEY) == config, "nothing overwritten"
addon.askUser = lambda *a, **k: True
addon.on_pause()
assert not ops.installed_in_collection(col), "Pause still works"
col.set_config(ops.CONFIG_KEY, dict(config, scriptVersion=ops.SCRIPT_VERSION))
addon.SettingsDialog = real_dialog

# ------------------------------------------------------------------ a second copy on this computer
real_others, real_describe, real_off = addon.second_copy.others, addon.second_copy.describe, addon.second_copy.switch_off
told, off, answer_yes, real_info = [], [], False, addon.showInfo
addon.askUser = lambda text, *a, **k: (told.append(text), answer_yes)[1]
addon.showInfo = lambda text, *a, **k: told.append(text)
addon.second_copy.describe = lambda mgr, folder: f"version of {folder}"
addon.second_copy.switch_off = lambda mgr, folder: off.append(folder)
addon.second_copy.others = lambda mgr, own: (["old1", "old2"], False)
mod = col.db.scalar("select mod from col")
addon.check_copies()
addon.check_copies()
assert len(told) == 1 and not off, "asked once per start; No changes nothing"
assert all(x in told[0] for x in ("version of fsrs7_sync (the one to keep)", "version of old1", "version of old2")), told
addon._asked_about_copies, answer_yes = False, True
addon.check_copies()
assert off == ["old1", "old2"] and "close Anki" in told[-1] and len(told) == 3, (off, told)
assert col.db.scalar("select mod from col") == mod, "the collection isn't touched"
addon._asked_about_copies = False
addon.second_copy.others = lambda mgr, own: ([], True)  # the other copy is the better one: it asks, this one is quiet
addon.check_copies()
col.set_config(ops.CONFIG_KEY, dict(config, scriptVersion=999))
col.set_config(ops.SCRIPT_KEY, newer)
warned.clear()
addon.reset_session()
addon.settle_settings()
assert len(told) == 3 and not warned, (told, warned)
addon.second_copy.others = lambda mgr, own: ([], False)
addon.settle_settings()
assert len(warned) == 1 and "an older copy" in warned[0], warned
col.set_config(ops.SCRIPT_KEY, "")
col.set_config(ops.CONFIG_KEY, dict(config, scriptVersion=ops.SCRIPT_VERSION))
addon.second_copy.others, addon.second_copy.describe, addon.second_copy.switch_off = real_others, real_describe, real_off
addon.askUser, addon.showInfo = lambda *a, **k: True, real_info

# the first Rebuild also switches the scheduler on, and starts from Deck Options
preset = col.decks.config_dict_for_deck_id(1)
preset["desiredRetention"] = 0.85
col.set_config("fsrs", True)
col.decks.update_config(preset)
assert ops.get_config(col)["retention"] == addon.get_config()["retention"] != 0.85, "settings you have stay as they are"
col.remove_config(ops.CONFIG_KEY)
addon.askUser = lambda *a, **k: True
addon.run_rebuild()
assert ops.installed_in_collection(col) and ops.get_config(col)["enabled"] and ops.get_config(col)["retention"] == 0.85

# while it is off or removed, its data doesn't come back by the side door
addon.on_pause()
results.clear()
rows = col.db.all("select * from cards")
addon.run_rebuild()
addon.run_reschedule()
assert len(results) == 2 and "FSRS-7 is off" in results[0] and rows == col.db.all("select * from cards")
addon.on_resume()
# settings deleted on Remove stay deleted, also after a restart
ops.remove_from_collection(col, forget_settings=True)
kept = col.get_config(ops.CONFIG_KEY)
addon.remember_settings()
addon.on_profile_open()
assert col.get_config(ops.CONFIG_KEY) == kept and "retention" not in kept and not ops.installed_in_collection(col)
# the very first settings: cards get their states at once
col.remove_config(ops.CONFIG_KEY)
os.remove(addon._record_path())
addon.on_profile_open()
assert not col.db.scalar("select count() from cards where data like '%s7%'")
save_in_settings()
assert ops.card_state(col.get_card(card2)) is not None and ops.installed_in_collection(col)
addon.SettingsDialog = real_dialog

# after the add-on's folder is deleted, nothing creates it again
real_folder = mw.addonManager.addonsFolder
mw.addonManager.addonsFolder = lambda module=None: os.path.join(FOLDER, "deleted")
addon.remember_settings()
addon.reset_upkeep()
addon.run_upkeep(thorough=True)
assert not os.path.exists(os.path.join(FOLDER, "deleted"))
mw.addonManager.addonsFolder = real_folder

# settings the add-on would never save (a damaged collection, another tool): this computer's
# copy, else the standard value for what isn't usable; never an error, never in the script
trained = [round(x * 1.01, 4) for x in ops.DEFAULT_CONFIG["params"][:4]] + ops.DEFAULT_CONFIG["params"][4:]
did = col.decks.id("Damage")
addon.apply_settings(dict(ops.DEFAULT_CONFIG, retention=0.83, params=trained, decks=[{"deck": "Damage", "id": did, "retention": 0.8}]))
good, record = col.get_config(ops.CONFIG_KEY), addon._record_path()
for change in (dict(params=trained[:10]), dict(params=None), dict(params=[None] * 34), dict(retention="x"), dict(maxInterval=0), dict(enabled=None),
               dict(decks=None), dict(decks=[{"deck": "Damage", "id": did, "retention": 7}, {"deck": "Default", "id": 1, "retention": 0.8}, 5])):
    for copy in (True, False):
        col.set_config(ops.CONFIG_KEY, dict(good, **change))
        addon.follow_deck_names()  # runs on its own when a deck changes
        addon.run_upkeep(thorough=True)
        if copy:
            col.set_config(ops.CONFIG_KEY, dict(good, **change))
            addon.settings_record.save(record, good)
        elif os.path.exists(record):
            os.remove(record)
        warned.clear()
        col.set_config(ops.CONFIG_KEY, dict(good, **change))
        addon.on_profile_open()
        addon.run_upkeep(thorough=True)
        now = col.get_config(ops.CONFIG_KEY)
        assert ops.validate(now) is None and ops.build_block(now) in col.get_config(ops.SCRIPT_KEY), (change, now)
        assert len(warned) == 1 and "damaged" in warned[0], (change, warned)
        for key in ("params", "retention", "maxInterval", "enabled"):
            assert now[key] == (good[key] if copy or key not in change else ops.DEFAULT_CONFIG[key]), (change, copy, key)
        wanted = good["decks"] if copy or "decks" not in change else [{"deck": "Default", "id": 1, "retention": 0.8}] if change["decks"] else []
        assert now["decks"] == wanted, (change, copy, now["decks"])
        warned.clear()
        addon.on_profile_open()
        assert not warned, "said once"

# any change to the script needs a new version number (here: update the number, then the hash)
script = open(os.path.join(ADDON, "fsrs7_core.js")).read() + open(os.path.join(ADDON, "fsrs7_glue.js")).read()
digest = {"version": ops.SCRIPT_VERSION, "sha1": hashlib.sha1(script.encode()).hexdigest()}
known = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "script_version.json")))
assert known == digest, f"the script changed: raise SCRIPT_VERSION in collection_ops.py and store {digest}"

# other code in the custom scheduling field that sets intervals: warned once per version of it
ops.save_settings(col, ops.get_config(col))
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
    col.set_config(ops.CONFIG_KEY, dict(ops.get_config(col), schemaVersion=2, optimizerEpochs=before))
    assert ops.migrate(col) is None
    saved = col.get_config(ops.CONFIG_KEY)
    assert saved["optimizerEpochs"] == after and saved["schemaVersion"] == ops.SCHEMA_VERSION, saved
for before, after in ((200000, 1000000), (50000, 50000)):  # same for the review limit
    col.set_config(ops.CONFIG_KEY, dict(ops.get_config(col), schemaVersion=3, optimizerMaxReviews=before))
    assert ops.migrate(col) is None and ops.get_config(col)["optimizerMaxReviews"] == after
col.set_config(ops.CONFIG_KEY, dict(ops.get_config(col), schemaVersion=4, maxInterval=30.5))  # was accepted before
assert ops.migrate(col) is None and ops.get_config(col)["maxInterval"] == 30 and ops.validate(ops.get_config(col)) is None
bad = current[:25] + [0] + current[26:]  # was accepted before, and no card got an interval
col.set_config(ops.CONFIG_KEY, dict(ops.get_config(col), schemaVersion=7, params=bad, decks=[{"deck": "Default", "params": bad}]))
ops.migrate(col)
assert ops.validate(ops.get_config(col)) is None and ops.get_config(col)["params"] == current[:25] + [0.2] + current[26:]
# ------------------------------------------------------------------ off, or never switched on: nothing that isn't true
said = []
addon.showInfo = addon.showWarning = lambda text, **k: said.append(text)
addon.askUser = lambda text, *a, **k: said.append(text) or False
ops.save_settings(col, dict(ops.get_config(col), enabled=False))
mw.addonManager.toggled.clear()
mw.addonManager.toggleEnabled("fsrs7_sync", False)
assert not said and mw.addonManager.toggled and addon._has_traces(), "FSRS-7 is off already: nothing to ask"
col.set_config(ops.CONFIG_KEY, None)
col.remove_config(ops.CONFIG_KEY)
review_card(1)
report = addon.check_report(ops.check_collection(col))
assert ops.get_config(col)["enabled"] and "PROBLEMS" not in report and "FSRS-7 is off: Anki schedules your cards." in report, report
addon.run_rebuild()
assert "This also switches FSRS-7 on." in said[-1] and not ops.installed_in_collection(col), said
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
addon.run_rebuild()
assert "This also" not in said[-1]

# ------------------------------------------------------------------ long deck names don't make windows wider than the screen
long = "::".join(["Pharmacology and toxicology of the nervous system"] * 5)
pick_module, widths = sys.modules["fsrs7_sync.pick"], []


class Shown(pick_module.QInputDialog):
    def exec(self):
        widths.append(self.minimumSizeHint().width())
        self.setTextValue(self.comboBoxItems()[1])
        return len(widths) < 2


pick_module.QInputDialog = Shown
assert [pick_module.pick(None, "Add deck", "Deck:", ["a", long]) for _ in range(2)] == [(long, True), (long, False)]
d = addon.SettingsDialog(None, dict(ops.DEFAULT_CONFIG, decks=[{"deck": long, "params": other}]), ["Default", long])
widths += [d.minimumSizeHint().width(), d.optimize.target.minimumSizeHint().width()]
assert max(widths) < 700, widths
d.reject()

# ------------------------------------------------------------------ large fonts: nothing is cut off
normal = app.font()
large = Q.QFont(normal)
large.setPointSizeF(normal.pointSizeF() * 2.5)
app.setFont(large)
for w in (addon.ProgressDialog(None, addon.get_config()), addon.RescheduleDialog(None, addon.get_config(), "")):
    w.show()
    w.resize(100, 100)
    app.processEvents()
    assert w.width() >= w.layout().totalMinimumSize().width() > 520, w.width()
    w.reject()
plot = sys.modules["fsrs7_sync.charts"].Plot()
high = Q.QFontMetricsF(plot.small()).height()
assert plot.margins()[0] > high + 10 and plot.margins()[1] > high + 5
one_line = plot.margins()[0]
plot.show_graph(insights_tab.SimpleNamespace(
    x=[0, 1], series=[charts.line(name, "seven", [0.5, 0.9]) for name in ("Chance to remember", "Long-term part", "Short-term part", "Desired retention")],
    steps=[0, 1], low=0, high=1, form=charts.percent, ends=False))
plot.resize(3000, 400)
assert [line for *_, line in plot.legend()] == [0] * 4 and plot.area().top() == one_line
plot.resize(300, 400)  # they need more lines, and the graph starts below those
lines = plot.legend()[-1][2]
assert lines and plot.area().top() >= 10 + (lines + 1) * high, (lines, plot.area())
assert all(x + 22 + Q.QFontMetricsF(plot.small()).horizontalAdvance(s.name) <= 300 or x == plot.left() for s, x, _ in plot.legend())
app.setFont(normal)

# ------------------------------------------------------------------ deck names aren't HTML
seen = []
addon.utils = types.SimpleNamespace(**{k: (lambda text, k=k, **more: seen.append((k, text, more))) for k in ("askUser", "showInfo", "showWarning", "tooltip")})
source = open(os.path.join(ADDON, "__init__.py")).read()
fresh = {"utils": addon.utils, "mw": mw, "Qt": Q.Qt, "html": __import__("html")}
exec(source[source.index("def askUser"):source.index("def tooltip")], fresh)
fresh["showInfo"]("<b>Bio</b> & Co")
fresh["showWarning"]("<b>Bio</b>")
fresh["showInfo"]("<b>x</b>", textFormat="rich")
fresh["askUser"]("<b>Bio</b> & Co\nmore")
fresh["askUser"]("R&D: 3 < 4?")
assert [(text, more.get("textFormat")) for _, text, more in seen] == [
    ("<b>Bio</b> & Co", "plain"), ("<b>Bio</b>", "plain"), ("<b>x</b>", "rich"), ("&lt;b&gt;Bio&lt;/b&gt; &amp; Co<br>more", None), ("R&D: 3 < 4?", None)], seen

# ------------------------------------------------------------------ other profiles on this computer
seen.clear()
mw.pm.profiles = lambda: ["User 1", "User 2", "Ünal", "New"]
addon.showInfo = lambda text, **k: seen.append(text)
addon.settings_record.save(addon._user_file("settings", "json", "User 2"), {"enabled": True, "retention": 0.9})
addon.settings_record.save(addon._user_file("settings", "json", "Ünal"), {"enabled": False, "retention": 0.9})
col.set_config(ops.SCRIPT_KEY, "")
real_traces, addon._has_traces = addon._has_traces, lambda: False
addon.on_addons_will_delete(None, ["fsrs7_sync"])
addon.on_addons_will_delete(None, ["another"])
assert len(seen) == 1 and "the profile “User 2”." in seen[0], seen
addon.settings_record.save(addon._user_file("settings", "json", "User 2"), {"enabled": False, "removed": True})
mw.addonManager.toggleEnabled("fsrs7_sync", False)
assert len(seen) == 1, seen
addon._has_traces = real_traces

# ------------------------------------------------------------------ messages that fit the situation
said, tips = [], []
addon.showInfo = addon.showWarning = lambda text, **k: said.append(text)
addon.tooltip = lambda text, **k: tips.append(text)
col.remove_config(ops.CONFIG_KEY)
col.set_config(ops.SCRIPT_KEY, "")
addon.on_resume()
assert tips[-1].startswith("FSRS-7 is on."), tips
addon.apply_settings(dict(addon.get_config(), retention=0.88))
assert tips[-1].startswith("FSRS-7 settings saved."), tips
new = col.new_note(col.models.current())
new["Front"] = "never seen"
col.add_note(new, 1)
for on in (True, False):
    ops.save_settings(col, dict(ops.get_config(col), enabled=on))
    addon.show_card_info(new.cards()[0])
    assert "with its next answer" in said[-1] and "Repair" not in said[-1] and ("once FSRS-7 is on" in said[-1]) != on, said[-1]
half = types.SimpleNamespace(learning=1, reviews=1, dated=1, recall=1.6, wanted=1.75, early=1, retention=0.875, anki_retention=0.8)
facts = dict(problems=[], cards=1, wrong=0, missing=0, unknown=0, only=False, decks={"A": half})
report = addon.check_report(types.SimpleNamespace(**facts, enabled=True))
assert "1 card compared" in report and "1 review, 1 learning" in report and "80% desired retention" in report and "Move my cards" in report, report
assert "1 of 2 cards (50%) got their date from FSRS-7" in report and "green ✓" in report, report
report = addon.check_report(types.SimpleNamespace(**facts, enabled=False))
assert "FSRS-7 is off" in report and not any(x in report for x in ("Deck Options", "brings them back", "Move my cards")), report
report = addon.check_report(types.SimpleNamespace(**dict(facts, decks={}, only=True, unknown=2, cards=0), enabled=True))
assert addon.names.ONLY in report and "Nothing." not in report and "2 cards without a review history" in report and "no studied cards" in report, report
assert window.today(result(), True) == "No reviews yet today in the decks FSRS-7 is used for."
p = addon.ProgressDialog(None, dict(addon.get_config(), onlyListedDecks=True))
assert addon.names.ONLY in p.note.text()
p.reject()

# only some decks: cards due in the others aren't "nothing"
ops.save_settings(col, dict(ops.DEFAULT_CONFIG, onlyListedDecks=True))
out = ops.check_collection(col)
assert out.only and not out.cards and not out.decks and not out.unknown
ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
c = new.cards()[0]
c.type, c.queue, c.due, c.ivl, c.factor = 2, 2, col.sched.today - 1, 3, 2500  # e.g. imported without its reviews
col.update_card(c)
assert ops.check_collection(col).unknown == 1

# optimizing while the comparison is on the screen
d = addon.SettingsDialog(None, dict(ops.DEFAULT_CONFIG, decks=[{"deck": "Default"}]), ["Default"])
looked = []
d.comparison.refresh = lambda: looked.append(d.value()["params"])
d.use_params(None, other)
assert not looked, "nobody looks at it"
d.tabs.setCurrentWidget(d.comparison)
d.use_params(None, other)
d.use_params("Default", other)
assert len(looked) == 3 and [round(x, 3) for x in looked[-1]] == [round(x, 3) for x in other], len(looked)
assert not d.add_button.isEnabled(), "every deck is listed"
d.table.setCurrentCell(0, 0)
d.remove_rule()
assert d.add_button.isEnabled() and not d.table.wordWrap() and d.params.tabChangesFocus()
d.params.setPlainText("; ".join(str(x) for x in other))
assert d.value()["params"] == list(other)
d.reject()

# another profile's last answer
addon._answers.update(status="Last answer: FSRS-7 ✓ (11:08)", failed=3)
addon.reset_answers()
assert addon._answers["status"] == "No card answered yet" and not addon._answers["failed"]
assert not hidden, "errors behind clicks:\n" + "\n".join(hidden)
assert advised, "somebody has enough reviews to see what each retention costs"
print("UI OK")
