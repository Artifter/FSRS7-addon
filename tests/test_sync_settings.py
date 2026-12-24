"""Settings and Anki's sync: whichever collection changed last replaces all settings
of the other. Computers running the add-on's own code and a phone without it sync
through Anki's own sync server.

    QT_QPA_PLATFORM=offscreen python tests/test_sync_settings.py ADDON_DIR

Needs: pip install anki aqt pyqt6 pyqt6-webengine.
"""
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import types

ADDON = os.path.abspath(sys.argv[1])
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"

from anki.collection import Collection  # noqa: E402
from anki.scheduler_pb2 import CardAnswer  # noqa: E402
import aqt  # noqa: E402
from aqt.qt import QApplication, QMainWindow, QMenu  # noqa: E402

app = QApplication([])
checks = 0


def check(cond, msg):
    global checks
    if not cond:
        raise AssertionError(msg)
    checks += 1


with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
USERS = [f"user{i}" for i in range(34)]
server = subprocess.Popen(
    [sys.executable, "-m", "anki.syncserver"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    env=dict(os.environ, SYNC_BASE=tempfile.mkdtemp(), SYNC_HOST="127.0.0.1", SYNC_PORT=str(PORT),
             **{f"SYNC_USER{i + 1}": f"{u}:pw" for i, u in enumerate(USERS)}))
for _ in range(100):
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
        break
    except OSError:
        time.sleep(0.1)


class Device:
    """A phone: Anki without the add-on."""

    def __init__(self, user):
        self.col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
        self.auth = self.col.sync_login(user, "pw", f"http://127.0.0.1:{PORT}/")

    def sync(self):
        time.sleep(0.02)  # change times are in ms
        out = self.col.sync_collection(self.auth, False)
        if out.required:
            upload = self.col.card_count() > 0
            self.col.close_for_full_sync()
            self.col.full_upload_or_download(auth=self.auth, server_usn=out.server_media_usn, upload=upload)
            self.col.reopen(after_full_sync=True)
        time.sleep(0.02)

    def study(self):
        """Answer a card like the reviewer; with FSRS-7 the script stores a state."""
        c = self.col.sched.getCard()
        c.start_timer()
        states = self.col._backend.get_scheduling_states(c.id)
        if "FSRS7_CONFIG" in (self.col.get_config("cardStateCustomizer") or ""):
            states.good.custom_data = json.dumps({"s7": 4.0, "f7": 3.0, "d7": 5.0, "t7": int(time.time())})
        self.col.sched.answer_card(self.col.sched.build_answer(card=c, states=states, rating=CardAnswer.GOOD))
        return c.id

    def retention(self):
        return (self.col.get_config("fsrs7SyncConfig") or {}).get("retention")

    def on(self):
        return "FSRS7_CONFIG" in (self.col.get_config("cardStateCustomizer") or "")

    def mod(self):
        return self.col.db.scalar("select mod from col")


class Computer(Device):
    """Anki with the add-on: its real code, with a stand-in for Anki's window."""

    count = 0

    def __init__(self, user):
        super().__init__(user)
        Computer.count += 1
        self.mw = mw = QMainWindow()
        mw.state = "deckBrowser"
        folder = tempfile.mkdtemp()
        mw.col, mw.update_undo_actions = self.col, lambda: None
        mw.form = types.SimpleNamespace(menuTools=QMenu())
        mw.pm = types.SimpleNamespace(profile={}, name="User 1", sync_auth=lambda: self.auth, profiles=lambda: ["User 1"])
        mw.addonManager = types.SimpleNamespace(
            addonFromModule=lambda m: m, addon_meta=lambda m: None, toggleEnabled=None, allAddons=lambda: [],
            addonsFolder=lambda m=None: folder)
        self.media, self.waiting = 0, []  # how often Anki is still busy with media, what waits for a timer
        mw.on_sync_button_clicked = lambda: self.logs.append(1) if self.media else self.sync()
        mw.media_syncer, self.logs = types.SimpleNamespace(is_syncing=lambda: self.media > 0), []
        aqt.mw = mw
        name = f"fsrs7_pc{Computer.count}"
        spec = importlib.util.spec_from_file_location(name, os.path.join(ADDON, "__init__.py"),
                                                      submodule_search_locations=[ADDON])
        self.addon = sys.modules[name] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.addon)
        self.ops, self.said, self.asked, self.answer = self.addon.ops, [], [], True
        a, outer = self.addon, self

        class Op:
            def __init__(self, parent, op, success=None):
                self.op, self.ok = op, success

            def success(self, fn):
                self.ok = fn
                return self

            def failure(self, fn):
                return self

            def run_in_background(self, **k):
                self.ok(self.op(outer.col))

        a.CollectionOp = a.QueryOp = Op
        a.QTimer = types.SimpleNamespace(singleShot=lambda ms, fn: self.waiting.append(fn))
        a.askUser = lambda text, **k: self.asked.append((text, k)) or self.answer
        a.showInfo = a.showWarning = lambda text, **k: self.said.append(text)
        a.tooltip = lambda text, **k: None

    def start(self, sync=True):
        """Start Anki: add-ons open the profile first, then Anki syncs."""
        self.addon.on_profile_open()
        self.addon.on_state_change("deckBrowser", "startup")
        self.addon.run_upkeep(thorough=True)
        if sync:
            self.sync()

    def sync(self):
        self.addon.on_sync_will_start()
        super().sync()
        self.addon.on_sync_did_finish()
        self.addon.on_operation(types.SimpleNamespace(deck=True, card=True, config=True), None)  # Anki's mw.reset()
        self.addon.after_sync()  # what its timer does

    def change(self, **settings):
        self.addon.apply_settings(dict(self.addon.get_config(), **settings))
        time.sleep(0.02)

    def quiet(self):
        """Nothing asked or said since the last call."""
        was, self.asked[:], self.said[:] = (list(self.asked), list(self.said)), [], []
        return was == ([], [])


def household(user, computers=1):
    pc, phone = Computer(user), Device(user)
    pc.col.set_config("fsrs", True)
    for i in range(12):
        n = pc.col.new_note(pc.col.models.by_name("Basic"))
        n["Front"] = str(i)
        pc.col.add_note(n, 1)
    pc.start()
    pc.change(retention=0.8)
    pc.sync()
    others = [Computer(user) for _ in range(computers - 1)]
    for d in [phone] + others:
        d.sync()
    check(all(d.retention() == 0.8 and d.on() for d in [pc, phone] + others), "everyone starts the same")
    check(all(d.quiet() for d in [pc] + others), "without questions")
    return [pc, phone] + others


users = iter(USERS)
try:
    # ---- the problem itself: a phone used before it synced
    pc, phone = household(next(users))
    pc.change(retention=0.9)
    pc.sync()
    phone.study()
    phone.sync()
    Device.sync(pc)  # Anki alone
    check(pc.retention() == 0.8, "Anki brings the old settings back")
    pc.sync()  # with the add-on
    check(pc.retention() == 0.9 and '"retention": 0.9' in pc.col.get_config("cardStateCustomizer"), "put right")
    text = pc.asked[0][0]
    check("older FSRS-7 settings" in text and "desired retention 90.0% instead of 80.0%" in text and len(pc.asked) == 1, text)
    phone.sync()
    check(phone.retention() == 0.9 and phone.on(), "and the phone gets them")
    pc.quiet()
    pc.sync()
    phone.study()
    phone.sync()
    pc.sync()
    check(pc.quiet() and pc.retention() == 0.9, "then all is calm")
    print("a phone brings older settings back: noticed, restored, passed on")

    # ---- the same for Pause, and for Remove with the states of cards answered meanwhile
    pc, phone = household(next(users))
    pc.addon.on_pause()
    pc.quiet()
    pc.sync()
    phone.study()
    phone.sync()
    pc.sync()
    check(not pc.on() and "FSRS-7 off" in pc.asked[0][0], pc.asked)
    phone.sync()
    check(not phone.on(), "paused everywhere")
    for forget in (False, True):
        pc, phone = household(next(users))
        phone.study()
        phone.sync()
        pc.sync()
        mine = pc.col.get_config("fsrs7SyncConfig")
        pc.addon.RemoveDialog = lambda *a: types.SimpleNamespace(
            exec=lambda: True, deleteLater=lambda: None, forget=types.SimpleNamespace(isChecked=lambda: forget))
        pc.addon.on_remove()
        left = pc.col.get_config("fsrs7SyncConfig")
        check(("params" in left) != forget and not left["enabled"], f"settings kept or forgotten: {list(left)}")
        pc.quiet()
        pc.sync()
        cid = phone.study()
        phone.sync()
        Device.sync(pc)
        check(pc.on() and "s7" in pc.col.get_card(cid).custom_data, "FSRS-7 is back after Remove")
        pc.sync()
        check(not pc.on() and not pc.col.db.scalar("select count() from cards where data like '%s7%'"), "removed again")
        check("FSRS-7 removed" in pc.asked[0][0], pc.asked)
        phone.sync()
        check(not phone.on() and not phone.col.db.scalar("select count() from cards where data like '%s7%'"), "on the phone too")
        pc.quiet()
        pc.start()
        check(not pc.on() and pc.quiet(), "and it stays that way")
    print("a phone brings FSRS-7 back after Pause or Remove: stopped again")

    # ---- starting Anki doesn't make a computer's old settings the newest
    pc, phone, second = household(next(users), 2)
    script = second.col.get_config("cardStateCustomizer")
    second.col.set_config("cardStateCustomizer", script.replace("// FSRS-7 core", "// older FSRS-7 core"))
    n = second.col.new_note(second.col.models.by_name("Basic"))
    n["Front"] = "x"
    second.col.add_note(n, 1)
    second.sync()  # everyone has a script an older add-on version wrote
    phone.sync()
    Device.sync(pc)
    pc.quiet(), second.quiet()
    pc.change(retention=0.93)
    pc.sync()
    # an add-on update on the second computer: new script to write, states to fill in
    second.col.set_config("cardStateCustomizer", script.replace("// FSRS-7 core", "// older FSRS-7 core"))
    second.col.db.execute("update col set mod = ls")
    before = second.mod()
    second.addon.on_profile_open()
    second.addon.on_state_change("deckBrowser", "startup")
    second.addon.run_upkeep(thorough=True)
    check(second.mod() == before and "older FSRS-7 core" in second.col.get_config("cardStateCustomizer"),
          "nothing is written before the first sync")
    second.sync()
    check(second.retention() == 0.93 and "older FSRS-7 core" not in second.col.get_config("cardStateCustomizer"),
          "then the newer settings arrive")
    pc.sync()
    check(pc.retention() == 0.93 and pc.quiet() and second.quiet(), "nobody lost anything")
    # a failed sync isn't a sync ...
    second.addon.on_profile_open()
    second.addon.on_sync_will_start()
    check(not second.addon.may_write(), "nothing is written during a sync")
    aqt.sync.showWarning = aqt.sync.showInfo = lambda *a, **k: None
    try:
        aqt.sync.handle_sync_error(second.mw, Exception("offline"))
    except Exception:  # noqa: BLE001  (Anki's own message needs its real window)
        pass
    second.addon.on_sync_did_finish()
    check(not second.addon.may_write(), "nor after a failed one")
    second.study()  # ... but once you study, Anki counts the collection as changed anyway
    check(second.addon.may_write(), "offline use isn't blocked")
    print("starting Anki waits for the first sync before changing anything")

    # ---- an unsynced second computer that was used brings old settings; its own add-on follows
    pc, phone, second = household(next(users), 2)
    pc.change(retention=0.95)
    pc.sync()
    second.start(sync=False)
    second.study()
    second.sync()
    check(second.retention() == 0.8 and second.quiet(), "the second computer can't know yet")
    pc.sync()
    check(pc.retention() == 0.95 and len(pc.asked) == 1, pc.asked)
    second.sync()
    check(second.retention() == 0.95 and second.quiet(), "follows without a question")

    # ---- changed on two computers
    # `first` syncs its change before or after `second` makes one; whose settings the
    # sync replaced has to ask
    for overlap in (False, True):
        for keep in (True, False):
            first, phone, second = household(next(users), 2)
            first.change(retention=0.95)
            if not overlap:
                first.sync()
            second.change(maxInterval=100)
            if overlap:
                first.sync()
            asks, other = (second, first) if overlap else (first, second)
            asks.answer = keep
            second.sync()
            first.sync()
            text, how = asks.asked[0]
            mine, theirs = ("maximum interval 100 days", "95.0% instead of 80.0%")[::1 if overlap else -1]
            check("changed on two computers" in text and mine in text.split("Other computer")[0]
                  and theirs in text.split("Other computer")[1], text)
            check(f"on {'this' if overlap else 'the other'} computer is the later" in text
                  and how["defaultno"] != overlap, (text, how))
            want = (0.95, 36500) if (asks is first) == keep else (0.8, 100)
            for d in (second, phone, first, second, phone):
                d.sync()
            for d in (first, second, phone):
                cfg = d.col.get_config("fsrs7SyncConfig")
                check((cfg["retention"], cfg["maxInterval"]) == want,
                      f"overlap={overlap} keep={keep}: {cfg['retention']} {cfg['maxInterval']}")
            check(other.quiet() and len(asks.asked) == 1 + keep, f"asked once, on one computer {asks.asked}")
    print("changes on two computers: asked once, both follow")

    # ---- a deck renamed on the phone: its rule reaches the phone again
    pc, phone, second = household(next(users), 2)
    did = pc.col.decks.id("Exam")
    pc.change(decks=[{"deck": "Exam", "maxInterval": 9}])
    for d in (pc, second, phone):
        d.sync()
    phone.col.decks.rename(did, "Finals")
    for d in (phone, pc, phone):
        d.sync()
    for d in (pc, phone):
        check(d.col.get_config("fsrs7SyncConfig")["decks"][0]["deck"] == "Finals"
              and '"deck": "Finals"' in d.col.get_config("cardStateCustomizer"), "the rule follows the rename everywhere")
    second.sync()
    check(second.quiet() and pc.quiet(), "without questions")
    print("a deck renamed on the phone keeps its rule there")

    # ---- the same while Anki is still busy with media: its sync button does nothing then
    pc, phone = household(next(users))
    did = pc.col.decks.id("Exam")
    pc.change(decks=[{"deck": "Exam", "maxInterval": 9}], retention=0.9)
    pc.sync()
    phone.study()  # with the old settings
    phone.sync()
    pc.media, pc.waiting[:] = 2, []
    pc.sync()
    check(len(pc.asked) == 1 and not pc.logs and phone.retention() == 0.8, "asked, waits for the media")
    while pc.waiting:
        fn = pc.waiting.pop(0)
        if fn.__name__ == "sync_again":
            pc.media -= 1
            fn()
    phone.sync()
    check(phone.retention() == 0.9 and not pc.logs, "then it syncs")
    pc.mw.setEnabled(False)  # Anki is closing: no question any more, its window goes away
    phone.col.decks.rename(1, "Phone")
    pc.quiet()
    before = pc.mod()
    pc.addon.settle_settings()
    check(pc.quiet() and pc.mod() == before, "nothing while Anki closes")
    print("a second sync waits for the media")

    # ---- a computer that was off for a long time: the change is still known there
    pc, phone, second = household(next(users), 2)
    for i in range(60):
        pc.addon.apply_settings(dict(pc.addon.get_config(), retention=0.85 if i % 2 else 0.8))
    pc.sync()
    second.sync()
    check(second.quiet() and second.retention() == 0.85, "not taken for a change on two computers")
    print("many changes")

    # ---- undoing Pause is a change too
    pc, phone = household(next(users))
    pc.addon.on_pause()
    pc.col.undo()
    pc.addon.on_undo(None)
    pc.quiet()
    pc.sync()
    phone.study()
    phone.sync()
    pc.sync()
    check(pc.on() and pc.quiet(), "undone Pause isn't repeated")

    # ---- the same before the first sync since Anki started (offline, or no automatic sync)
    for remove in (False, True):
        pc, phone = household(next(users))
        pc.addon.RemoveDialog = lambda *a: types.SimpleNamespace(
            exec=lambda: True, deleteLater=lambda: None, forget=types.SimpleNamespace(isChecked=lambda: False))
        pc.addon.on_profile_open()
        check(not pc.addon.may_write(), "nothing happens on its own yet")
        pc.addon.on_remove() if remove else pc.addon.on_pause()
        check(not pc.on(), "off")
        pc.col.undo()
        pc.addon.on_undo(None)
        pc.quiet()
        pc.addon.run_upkeep()  # a deck was opened
        check(pc.on() and pc.quiet(), "and it stays on after Undo")
        pc.sync()
        check(pc.on() and pc.quiet(), "also after the sync")
    print("Undo before the first sync isn't taken for an old setting")

    # ---- a backup in place of the collection: its settings count, although they are older
    importing = importlib.import_module("aqt.import_export.importing")
    for restoring in (True, False):  # File › Switch profile/Revert to backup, File › Import a .colpkg
        for account in (True, False):
            for old in ("settings", "nothing"):
                pc, phone = household(next(users))
                backup = {k: pc.col.get_config(k) if old == "settings" else None for k in ("fsrs7SyncConfig", "cardStateCustomizer")}
                pc.change(retention=0.9)
                pc.quiet()
                auth, pc.auth = pc.auth, pc.auth if account else None
                importing.import_collection_package_op = lambda mw, path, success: success  # Anki's own; calls it when it is done
                pc.addon.watch_package_import()
                pc.mw.restoring_backup = restoring

                def opened():
                    for key, value in backup.items():
                        pc.col.set_config(key, value) if value else pc.col.remove_config(key)
                    if restoring:
                        pc.addon.on_profile_open()

                importing.import_collection_package_op(pc.mw, "backup.colpkg", opened)()
                pc.addon.run_upkeep(thorough=True)
                want = 0.8 if old == "settings" else None
                check(pc.retention() == want and pc.on() == bool(want), f"as in the backup: {pc.retention()}")
                pc.mw.restoring_backup = False
                pc.addon.on_profile_open()  # Anki is started again
                pc.auth = auth
                pc.sync()
                check(pc.retention() == want and pc.on() == bool(want) and pc.quiet(), f"and it stays: {pc.retention()} {restoring} {account}")
    pc, phone = household(next(users))
    pc.auth = None
    for key in ("fsrs7SyncConfig", "cardStateCustomizer"):
        pc.col.remove_config(key)
    pc.addon.on_profile_open()
    pc.addon.run_upkeep(thorough=True)
    check(not pc.on() and pc.retention() is None and pc.quiet(), "a new profile with the name of an earlier one starts empty")
    print("a restored backup keeps its settings")

    # ---- disabling the add-on before the first sync: newer settings of this computer aren't lost
    pc, phone = household(next(users))
    pc.change(retention=0.9)
    pc.sync()
    phone.study()
    phone.sync()
    Device.sync(pc)
    done = []
    pc.mw.addonManager.toggleEnabled = lambda module, enable=None: done.append(module)
    pc.mw.addonManager.addon_meta = lambda m: types.SimpleNamespace(enabled=True)
    pc.addon.wrap_toggle_enabled()
    pc.addon.on_profile_open()
    pc.quiet()
    pc.mw.addonManager.toggleEnabled(pc.addon.addon_id(), False)
    check(done and not pc.on() and pc.retention() == 0.9, f"off, with the newer settings: {pc.retention()}")
    pc.quiet()
    pc.mw.addonManager.toggleEnabled(pc.addon.addon_id(), False)
    check(len(done) == 2 and pc.quiet(), "nothing to ask while it is off")
    print("disabling the add-on keeps newer settings")

    # ---- without the local copy (new computer, deleted files): what the collection says
    pc, phone = household(next(users))
    os.remove(pc.addon._record_path())
    pc.start()
    check(pc.on() and pc.quiet() and os.path.exists(pc.addon._record_path()), "copy made again")
    with open(pc.addon._record_path(), "w") as f:
        f.write("{broken")
    pc.start()
    check(pc.on() and pc.quiet() and json.load(open(pc.addon._record_path()))["enabled"], "unreadable copy replaced")

    # ---- an update with a new script: every device gets it, nothing else changes
    pc, phone = household(next(users))
    ops, version = pc.ops, lambda d: int(d.col.get_config("cardStateCustomizer").split(pc.ops.VERSION_LINE)[1].split()[0])
    pc.col.set_config("cardStateCustomizer", pc.col.get_config("cardStateCustomizer").replace(
        f"{ops.VERSION_LINE}{ops.SCRIPT_VERSION}\n", f"{ops.VERSION_LINE}{ops.SCRIPT_VERSION - 1}\n// older code\n"))
    pc.col.set_config("fsrs7SyncConfig", dict(pc.col.get_config("fsrs7SyncConfig"), scriptVersion=ops.SCRIPT_VERSION - 1))
    pc.addon.remember_settings()
    Device.sync(pc)
    phone.sync()
    check(version(phone) == ops.SCRIPT_VERSION - 1, "before the update")
    pc.start()
    pc.sync()
    phone.sync()
    for d in (pc, phone):
        check(version(d) == ops.SCRIPT_VERSION and "// older code" not in d.col.get_config("cardStateCustomizer") and d.retention() == 0.8, "after it")
    check(pc.quiet(), "without questions")
    print("a new script reaches every device")

    # ---- the other computer has a newer version: what this one says fits
    for on in (True, False):
        pc, phone, second = household(next(users), 2)
        second.change(retention=0.95)
        pc.col.set_config("fsrs7SyncConfig", dict(pc.col.get_config("fsrs7SyncConfig"), scriptVersion=999, enabled=on))
        pc.col.set_config("cardStateCustomizer", pc.col.get_config("cardStateCustomizer").replace(
            f"{ops.VERSION_LINE}{ops.SCRIPT_VERSION}\n", f"{ops.VERSION_LINE}999\n") if on else "")
        Device.sync(pc)
        second.quiet()
        second.sync()
        check(len(second.said) == on, second.said)
        if on:
            check("still scheduled with FSRS-7" in second.said[0] and "desired retention 95.0% instead of 80.0%" in second.said[0], second.said)
        second.said.clear()
        second.addon.on_resume()
        check(len(second.said) == 1 and ("still scheduled with FSRS-7" in second.said[0]) == on, second.said)
    print("messages about a newer version")
finally:
    server.terminate()
print(f"SYNC SETTINGS OK ({checks} checks)")
