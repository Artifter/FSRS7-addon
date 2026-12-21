"""Driver for tests/test_real_sync.py: runs inside real Anki as an add-on loaded after
FSRS-7 Sync and records what happens around Anki's automatic sync at startup."""
import json, os, sys, traceback
import aqt.sync
from aqt import gui_hooks, mw
from aqt.qt import QTimer

addon = sys.modules["fsrs7_sync"]
R = {"asked": [], "events": []}


def finish():
    with open(os.environ["FSRS7_DRIVER_OUT"], "w") as f:
        json.dump(R, f)
    os._exit(0)


def later(ms, fn):
    def run():
        try:
            fn()
        except Exception:
            R["crash"] = traceback.format_exc()
            finish()
    QTimer.singleShot(ms, run)


def state(what):
    cfg = mw.col.get_config("fsrs7SyncConfig")
    R["events"].append([what, cfg["retention"], mw.col.db.scalar("select mod from col"), addon.may_write()])


addon.askUser = lambda text, **k: R["asked"].append(text) or True
addon.showInfo = addon.showWarning = lambda text, **k: R["asked"].append("MESSAGE: " + text)
aqt.sync.showWarning = aqt.sync.showInfo = aqt.sync.show_warning = lambda *a, **k: R["asked"].append("ANKI'S SYNC ERROR")
syncs = []


def opened():  # after the add-on's own hook, before Anki's automatic sync
    state("opened")


def synced():
    syncs.append(1)
    if len(syncs) == 1:
        state("first sync done")
        later(8000, settled)


def settled():
    state("settled")
    R["syncs"] = len(syncs)
    # a sync that fails
    mw.pm.profile["customSyncUrl"] = "http://127.0.0.1:1/"
    addon.reset_session()
    mw.on_sync_button_clicked()
    later(6000, failed)


def failed():
    R["failed"] = [len(syncs) - R["syncs"], addon._session["sync_failed"], addon._session["synced"], addon.may_write()]
    finish()


gui_hooks.profile_did_open.append(lambda: later(0, lambda: None) or opened())
gui_hooks.sync_did_finish.append(synced)
QTimer.singleShot(60000, finish)
