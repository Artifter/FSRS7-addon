"""Random clicks and keys in the Settings, "Move my cards" and "My progress" windows, with calculations
that end at random moments. No error may appear, what the window shows must stay valid
settings, and nothing may be written before Save.

    QT_QPA_PLATFORM=offscreen python tests/test_random_windows.py ADDON_DIR [SEEDS] [FIRST]

Needs: pip install anki aqt pyqt6 pyqt6-webengine.
"""
import collections
import importlib.util
import json
import os
import random
import sys
import tempfile
import time
import traceback
import types

ADDON = os.path.abspath(sys.argv[1])
SEEDS = int(sys.argv[2]) if len(sys.argv) > 2 else 25
FIRST = int(sys.argv[3]) if len(sys.argv) > 3 else 0
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from anki.collection import Collection  # noqa: E402
import aqt  # noqa: E402
from aqt import qt as Q  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402

app = Q.QApplication([])
hidden = []
sys.excepthook = lambda kind, err, tb: hidden.append("".join(traceback.format_exception(kind, err, tb)))
mw = Q.QMainWindow()
mw.state = "overview"
folder = tempfile.mkdtemp()
mw.col, mw.update_undo_actions, mw.on_sync_button_clicked = None, lambda: None, lambda: None
mw.form = types.SimpleNamespace(menuTools=Q.QMenu())
mw.pm = types.SimpleNamespace(profile={}, name="User 1", sync_auth=lambda: None, profiles=lambda: ["User 1"])
mw.addonManager = types.SimpleNamespace(addonFromModule=lambda m: m, addon_meta=None, toggleEnabled=None,
                                        allAddons=lambda: [], addonsFolder=lambda m=None: folder)
mw.progress = types.SimpleNamespace(want_cancel=lambda: False, update=lambda **k: None)
later = []  # what waits for the background or for the main thread
mw.taskman = types.SimpleNamespace(run_on_main=later.append)
aqt.mw = mw
spec = importlib.util.spec_from_file_location("fsrs7_sync", os.path.join(ADDON, "__init__.py"),
                                              submodule_search_locations=[ADDON])
addon = sys.modules["fsrs7_sync"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(addon)
ops = addon.ops
windows = [sys.modules["fsrs7_sync." + m] for m in ("settings_dialog", "charts", "move_dialog", "progress_window", "insights_tab")]
done, rng = collections.Counter(), random.Random()


class Background:
    """Runs some time later; its result arrives some time after that."""
    def __init__(self, parent, op, success):
        self.op, self.ok, self.bad = op, success, None

    def failure(self, fn):
        self.bad = fn
        return self

    def without_collection(self):
        return self

    def run_in_background(self):
        later.append(self.work)

    def work(self):
        try:
            result = self.op(mw.col)
        except Exception as e:
            later.append(lambda e=e: self.bad(e))
        else:
            later.append(lambda: self.ok(result))


class Now(Background):
    def success(self, fn):
        self.ok = fn
        return self

    def __init__(self, parent, op, success=None):
        super().__init__(parent, op, success)

    def run_in_background(self, **k):
        self.ok(self.op(mw.col))


for module in windows:
    module.QueryOp = Background
addon.CollectionOp, addon.QueryOp = Now, Now
said = []
for module in [addon] + windows[:1]:
    module.showWarning = lambda text, **k: said.append(text)
    module.askUser = lambda text, **k: rng.random() < 0.5
addon.showInfo = addon.tooltip = lambda text, **k: said.append(text)
windows[0].pick = lambda *a, **k: (rng.choice(a[3]) if a[3] else "", rng.random() < 0.9)
Key, Left, NoMod = Q.Qt.Key, Q.Qt.MouseButton.LeftButton, Q.Qt.KeyboardModifier.NoModifier
KEYS = [Key.Key_Backspace, Key.Key_Delete, Key.Key_Tab, Key.Key_Backtab, Key.Key_Return, Key.Key_Up, Key.Key_Down, Key.Key_Left,
        Key.Key_Home, Key.Key_PageUp, Key.Key_PageDown, Key.Key_Space]


def collection():
    col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
    now, used = time.time(), 0
    for i in range(70):
        n = col.new_note(col.models.by_name("Basic"))
        n["Front"] = str(i)
        col.add_note(n, col.decks.id(rng.choice(["Default", "A", "A::B", "A::B::C", "<b>x</b> & y"])))
        c, t = n.cards()[0], now - rng.uniform(1, 200) * 86400
        for k in range(rng.randint(2, 16)):
            used = max(used + 1, int(t * 1000))
            col.db.execute("insert or ignore into revlog values (?,?,-1,?,?,1,2500,5000,?)", int(t * 1000) + i, c.id, rng.choice([1, 2, 3, 3, 4]),
                           rng.randint(1, 40), 0 if k < 2 else 1)
            t += rng.choice([rng.uniform(60, 9000), rng.uniform(1, 20) * 86400])
            if t > now:
                break
        c.type, c.queue, c.ivl, c.due = 2, 2, rng.randint(1, 60), col.sched.today + rng.randint(-20, 60)
        col.update_card(c)
    return col


def visible(window, kind):
    return [w for w in window.findChildren(kind) if w.isVisible() and w.isEnabled()]


def poke(window):
    """One random thing a user does."""
    what = rng.choice(["field"] * 5 + ["keys"] * 6 + ["button"] * 2 + ["tab"] * 2 + ["combo", "check", "wheel", "row", "size", "hover", "params"])
    if what == "field" and (fields := visible(window, Q.QAbstractSpinBox)):
        w = rng.choice(fields)
        target = w.lineEdit() if rng.random() < 0.7 else w  # the number or, on the right, the arrows
        x = rng.randint(1, max(1, target.width() - 2)) if target is not w else w.width() - 6
        QTest.mouseClick(target, Left, NoMod, Q.QPoint(x, rng.randint(2, max(2, target.height() - 3))))
        if rng.random() < 0.2:
            QTest.mouseDClick(target, Left, NoMod, Q.QPoint(x, 6))
    elif what == "keys" and window.focusWidget() is not None and window.focusWidget().isVisible():
        for _ in range(rng.randint(1, 5)):
            focus = window.focusWidget()
            if isinstance(focus, Q.QPushButton) or focus is None:
                break  # buttons are pressed below
            if rng.random() < 0.65:
                QTest.keyClicks(focus, rng.choice("0123456789012345678905.,-a% "))
            else:
                key = rng.choice(KEYS)
                if key != Key.Key_Return or isinstance(focus, (Q.QAbstractSpinBox, Q.QPlainTextEdit)):  # elsewhere it saves
                    QTest.keyClick(focus, key)
            if rng.random() < 0.3:
                app.processEvents()
    elif what == "button":
        buttons = [b for b in visible(window, Q.QPushButton) if b.text().replace("&", "") not in ("Save", "Cancel", "Move cards", "Close") and "in the browser" not in b.text()]
        if buttons:
            rng.choice(buttons).click()
    elif what == "tab" and (tabs := window.findChild(Q.QTabWidget)):
        tabs.setCurrentIndex(rng.randrange(tabs.count()))
    elif what == "combo" and (combos := visible(window, Q.QComboBox)):
        c = rng.choice(combos)
        c.setCurrentIndex(rng.randrange(max(1, c.count())))
    elif what == "check" and (checks := visible(window, Q.QCheckBox)):
        rng.choice(checks).click()
    elif what == "wheel" and (all_ := visible(window, Q.QWidget)):
        w, at = rng.choice(all_), Q.QPoint(8, 5)
        app.sendEvent(w, Q.QWheelEvent(Q.QPointF(at), Q.QPointF(w.mapToGlobal(at)), Q.QPoint(), Q.QPoint(0, rng.choice([-120, 120])),
                                       Q.Qt.MouseButton.NoButton, NoMod, Q.Qt.ScrollPhase.NoScrollPhase, False))
    elif what == "row" and (tables := visible(window, Q.QTableWidget)) and tables[0].rowCount():
        tables[0].setCurrentCell(rng.randrange(-1, tables[0].rowCount()), 0)
    elif what == "size":
        window.resize(rng.randint(200, 1300), rng.randint(200, 900))
    elif what == "hover" and (plots := visible(window, sys.modules["fsrs7_sync.charts"].Plot)):
        plot = plots[0]
        QTest.mouseMove(plot, Q.QPoint(rng.randint(0, plot.width() - 1), rng.randint(0, plot.height() - 1)))
        plot.grab()
    elif what == "params" and hasattr(window, "params") and window.params.isVisible() and rng.random() < 0.3:
        window.params.setPlainText(rng.choice(["", "1, 2", "x", json.dumps(ops.DEFAULT_CONFIG["params"])]))
    done[what] += 1


def squeezed(window):
    """Texts without enough room, and parts of the window that lie on top of each other."""
    app.processEvents()
    parts = [w for w in visible(window, Q.QLabel) + visible(window, sys.modules["fsrs7_sync.charts"].Plot) if not w.isWindow()]  # a tooltip may
    out = [w.text()[:60] for w in parts if isinstance(w, Q.QLabel) and w.height() < (
        w.heightForWidth(w.width()) if w.wordWrap() else w.fontMetrics().height())]
    boxes = [(Q.QRect(w.mapTo(window, Q.QPoint(0, 0)), w.size()), w) for w in parts]
    return out + [f"{a} over {b}" for i, (r, a) in enumerate(boxes) for q, b in boxes[:i] if r.intersects(q)]


def background():
    if later and rng.random() < 0.5:
        later.pop(0)()
        done["background"] += 1


# the add-on's own upkeep after Anki's start may fill in FSRS-7 states meanwhile
DATES = "select id, did, type, queue, due, ivl, factor, reps, lapses, odue, odid from cards order by id"


def settings_window():
    before = mw.col.get_config(ops.CONFIG_KEY, None), mw.col.db.all(DATES)
    names = [d.name for d in mw.col.decks.all_names_and_ids(include_filtered=False)]
    d = addon.SettingsDialog(mw, addon.get_config(), names)
    assert d.value() == addon.get_config(), "opening changes nothing"
    d.show()
    d.activateWindow()
    app.processEvents()
    for _ in range(rng.randint(10, 60)):
        poke(d)
        background()
        app.processEvents()
        assert not squeezed(d), (d.size(), squeezed(d))
        assert d.isVisible(), "only Save and Cancel close it"
        assert not hidden, hidden[0]
        try:
            value = d.value()
        except ValueError:
            continue  # text among the parameters
        problem = ops.validate(value)
        assert not problem or problem.startswith("param"), problem
        assert len(d.rules) == d.table.rowCount() == len({r["deck"] for r in d.rules})
        assert d.save.isEnabled() == (not d.optimize.running)
        assert [r.get("deck") for r in value["decks"]] == [d.optimize.target.itemText(i) for i in range(1, d.optimize.target.count())]
    after = mw.col.get_config(ops.CONFIG_KEY, None), mw.col.db.all(DATES)
    assert after == before, "nothing is written before Save"
    if d.save.isEnabled() and rng.random() < 0.7:
        d.accept()
    if d.isVisible():
        d.reject()  # Cancel, or Save refused the parameters
        return d.deleteLater()
    value = d.value()
    d.deleteLater()
    addon.apply_settings(value)
    assert addon.get_config() == dict(value, **{k: addon.get_config()[k] for k in ("revision", "ancestors") if k in addon.get_config()}) or \
        {k: v for k, v in addon.get_config().items() if k in ops.DEFAULT_CONFIG and k != "decks"} == \
        {k: v for k, v in value.items() if k in ops.DEFAULT_CONFIG and k != "decks"}, "saved as shown"
    again = addon.SettingsDialog(None, addon.get_config(), names)
    assert again.value() == addon.get_config(), "and shown again the same way"
    done["saved"] += 1


def move_window():
    if not addon.get_config()["enabled"]:
        return
    d = addon.RescheduleDialog(mw, addon.get_config(), addon.SYNC_FIRST)
    d.show()
    for _ in range(rng.randint(2, 20)):
        poke(d)
        background()
        app.processEvents()
        assert not hidden, hidden[0]
        assert not squeezed(d), (d.size(), squeezed(d))
    if not d.go.isEnabled() or rng.random() < 0.3:
        d.reject()
        return d.deleteLater()
    shown, (deck, keep) = [int(c.text().replace(",", "")) for c in d.numbers[0]], d.choice()
    d.accept()
    d.deleteLater()
    addon.rebuild(reschedule=True, keep_manual=keep, within=deck)
    assert f"overdue: {shown[1]:,} (before: {shown[0]:,})" in said[-1], (shown, said[-1])
    done["moved"] += 1


def progress_window():
    before = mw.col.get_config(ops.CONFIG_KEY, None), mw.col.db.all(DATES)
    d = addon.ProgressDialog(mw, addon.get_config())
    d.show()
    for _ in range(rng.randint(1, 15)):
        poke(d)
        background()
        app.processEvents()
        assert not hidden, hidden[0]
        assert not squeezed(d), (d.size(), squeezed(d))
        assert d.isVisible() and "calculated" not in d.today.text(), d.today.text()
    if d.result_:
        assert d.result_.cards == 70 or addon.get_config()["onlyListedDecks"], d.result_.cards
        done["progress"] += 1
    assert before == (mw.col.get_config(ops.CONFIG_KEY, None), mw.col.db.all(DATES)), "it only reads"
    d.reject()
    d.deleteLater()


def card_info():
    if not (cards := mw.col.db.list("select id from cards where type != 0")):
        return
    opened = []
    addon.CardInfo.exec, addon.CardInfo.deleteLater = lambda self: opened.append(self), lambda self: None
    addon.show_card_info(mw.col.get_card(rng.choice(cards)))
    del addon.CardInfo.exec, addon.CardInfo.deleteLater  # Qt's own again
    if not opened:
        return  # no state yet
    d = opened[0]
    d.show()
    for _ in range(rng.randint(1, 8)):
        poke(d)
        app.processEvents()
        assert not hidden, hidden[0]
        assert not squeezed(d), (d.size(), squeezed(d))
    done["info"] += 1
    d.reject()
    d.deleteLater()


failed, t0 = 0, time.time()
for seed in range(FIRST, FIRST + SEEDS):
    rng.seed(seed)
    Q.QLocale.setDefault(Q.QLocale(rng.choice(["en_US", "pl_PL", "de_DE", "ar_EG"])))
    if mw.col:
        mw.col.close()
    later.clear()
    hidden.clear()
    mw.col = collection()
    addon.reset_session()
    try:
        addon.on_profile_open()
        for _ in range(3):
            settings_window()
            move_window()
            progress_window()
            card_info()
            app.sendPostedEvents(None, Q.QEvent.Type.DeferredDelete)
            assert not mw.findChildren(addon.SettingsDialog) and not mw.findChildren(addon.RescheduleDialog) and not mw.findChildren(addon.ProgressDialog), "closed windows are gone"
            while later:  # what was still running ends after the window is closed
                later.pop(0)()
            app.processEvents()
        assert not hidden, hidden[0]
    except Exception:
        failed += 1
        for window in mw.findChildren(Q.QDialog):
            window.deleteLater()  # else the next runs fail too
        print(f"--- seed {seed}\n{traceback.format_exc()[-1800:]}")
print(f"{failed} of {SEEDS} runs failed; {dict(done)}; {time.time() - t0:.0f} s")
if failed:
    sys.exit(1)
print("RANDOM WINDOWS OK")
