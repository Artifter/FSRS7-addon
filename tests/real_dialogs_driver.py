"""Driver for tests/test_real_dialogs.py: runs inside real Anki as an add-on loaded after
FSRS-7 Sync. Every operation ends just after Anki's progress window appeared, and its
message stays open longer than Anki takes to delete that window."""
import json, os, sys, time, traceback
from aqt import gui_hooks, mw
from aqt.qt import QApplication, QInputDialog, QDialogButtonBox, QMessageBox, QTimer

addon = sys.modules["fsrs7_sync"]
ops, real = addon.ops, addon.optimizer
R = {"steps": [], "current": "", "messages": []}
OUT = os.environ["FSRS7_DRIVER_OUT"]


def save():
    with open(OUT, "w") as f:
        json.dump(R, f)


def slowly(fn):
    """`fn`, but it ends just after the progress window was shown."""
    def run(*args, **kwargs):
        out = fn(*args, **kwargs)
        limit = time.time() + 5
        while not mw.progress._shown and time.time() < limit:
            # without a display Anki doesn't show it by itself (no window has the focus)
            mw.taskman.run_on_main(mw.progress._maybeShow)
            time.sleep(0.02)
        time.sleep(0.05)
        R["steps"].append([R["current"], bool(mw.progress._shown)])
        return out
    return run


def optimize(better, error=None):
    def fake(data, **kwargs):
        if error:
            raise error
        return [round(x + 0.001, 4) for x in ops.DEFAULT_CONFIG["params"]], 0.4, 0.3, better
    addon.optimizer.build_dataset = lambda *a, **k: [([3] * 500,)]

    def run(data, **kwargs):
        slowly(lambda: None)()
        return fake(data)
    addon.optimizer.optimize = run
    addon.on_optimize()


ops.rebuild_states = slowly(ops.rebuild_states)
ops.check_collection = slowly(ops.check_collection)
ops.remove_from_collection = slowly(ops.remove_from_collection)
ops.repair_memory_states = slowly(ops.repair_memory_states)
STEPS = [
    ("optimize, better", lambda: optimize(True)),
    ("optimize, not better", lambda: optimize(False)),
    ("optimize, error", lambda: optimize(True, ValueError("too few reviews"))),
    ("optimize, cancelled", lambda: optimize(True, real.Cancelled())),
    ("rebuild", addon.run_rebuild),
    ("reschedule", addon.run_reschedule),
    ("check", addon.run_check),
    ("restore memory states", addon.on_repair),
    ("remove", addon.on_remove),
]
opened = {}


def watch():
    """Answer dialogs, messages only after 1.2 s."""
    w = QApplication.activeModalWidget()
    if w is None or not w.isVisible():
        return
    if isinstance(w, QInputDialog):
        w.accept()
    elif isinstance(w, QMessageBox):
        if time.time() - opened.setdefault(id(w), time.time()) > 1.2:
            opened.pop(id(w))
            R["messages"].append([R["current"], w.text()[:60]])
            save()
            (w.button(QMessageBox.StandardButton.Yes) or w.button(QMessageBox.StandardButton.Ok) or w.buttons()[0]).click()
    elif w.findChildren(QDialogButtonBox):
        w.accept()


def step(todo):
    if todo and R["current"] and (mw.progress.busy() or QApplication.activeModalWidget() is not None):
        return QTimer.singleShot(200, lambda: step(todo))
    if not todo:
        R["done"] = True
        save()
        os._exit(0)
    (R["current"], fn), rest = todo[0], todo[1:]
    save()
    try:
        fn()
    except Exception:
        R["crash"] = traceback.format_exc()
        save()
        os._exit(1)
    QTimer.singleShot(1500, lambda: step(rest))


def start():
    global timer
    timer = QTimer(mw)
    timer.timeout.connect(watch)
    timer.start(50)
    ops.save_settings(mw.col, dict(ops.DEFAULT_CONFIG))
    QTimer.singleShot(4500, lambda: step(STEPS + [("end", lambda: None)]))


gui_hooks.profile_did_open.append(start)
QTimer.singleShot(80000, lambda: os._exit(3))
