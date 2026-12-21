"""The real Anki app starts, syncs automatically with Anki's own sync server and gets
older FSRS-7 settings from a phone that was used before it synced.

    python tests/test_real_sync.py ADDON_DIR

Needs: pip install aqt pyqt6 pyqt6-webengine. Uses a throwaway profile folder.
"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

ADDON = os.path.abspath(sys.argv[1])
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
pkg = types.ModuleType("f")
pkg.__path__ = [ADDON]
sys.modules["f"] = pkg
from anki.collection import Collection  # noqa: E402
from anki.scheduler_pb2 import CardAnswer  # noqa: E402
from f import collection_ops as ops  # noqa: E402

base = Path(tempfile.mkdtemp())
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    URL = f"http://127.0.0.1:{s.getsockname()[1]}/"
server = subprocess.Popen(
    [sys.executable, "-m", "anki.syncserver"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    env=dict(os.environ, SYNC_BASE=str(base / "server"), SYNC_HOST="127.0.0.1", SYNC_PORT=URL.split(":")[2][:-1],
             SYNC_USER1="me:pw"))
time.sleep(1)


def sync(col):
    time.sleep(0.05)
    out = col.sync_collection(auth, False)
    if out.required:
        upload = col.card_count() > 0
        col.close_for_full_sync()
        col.full_upload_or_download(auth=auth, server_usn=out.server_media_usn, upload=upload)
        col.reopen(after_full_sync=True)
    time.sleep(0.05)


try:
    desk = Collection(str(base / "desk.anki2"))
    auth = desk.sync_login("me", "pw", URL)
    desk.set_config("fsrs", True)
    for i in range(5):
        n = desk.new_note(desk.models.by_name("Basic"))
        n["Front"] = str(i)
        desk.add_note(n, 1)
    ops.save_settings(desk, dict(ops.DEFAULT_CONFIG, retention=0.8))
    sync(desk)
    phone = Collection(str(base / "phone.anki2"))
    sync(phone)
    ops.save_settings(desk, dict(ops.get_config(desk), retention=0.9))
    sync(desk)
    newest = desk.get_config(ops.CONFIG_KEY)
    # as after an add-on update: the script is one the add-on will want to rewrite
    desk.db.execute("update config set val = replace(val, 'FSRS-7 core', 'older FSRS-7 core') where key = ?", ops.SCRIPT_KEY)
    desk.db.execute("update col set mod = ls")
    desk.close()
    c = phone.sched.getCard()
    c.start_timer()
    states = phone._backend.get_scheduling_states(c.id)
    phone.sched.answer_card(phone.sched.build_answer(card=c, states=states, rating=CardAnswer.GOOD))
    sync(phone)

    addons = base / "anki" / "addons21"
    shutil.copytree(ADDON, addons / "fsrs7_sync",
                    ignore=shutil.ignore_patterns("tests", ".git", "*.ankiaddon", "__pycache__", "user_files"))
    (addons / "zz_driver").mkdir()
    shutil.copy(os.path.join(HERE, "real_sync_driver.py"), addons / "zz_driver" / "__init__.py")
    (addons / "fsrs7_sync" / "user_files").mkdir()
    name = hashlib.sha1(b"User 1").hexdigest()[:12]
    (addons / "fsrs7_sync" / "user_files" / f"settings_{name}.json").write_text(json.dumps(newest))
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUNBUFFERED="1",
               QTWEBENGINE_CHROMIUM_FLAGS="--no-sandbox --disable-gpu --disable-dev-shm-usage",
               QTWEBENGINE_DISABLE_SANDBOX="1", FSRS7_DRIVER_OUT=str(base / "result.json"))
    subprocess.run([sys.executable, "-c", f"""
from pathlib import Path
from aqt.qt import QApplication
app = QApplication([])
from aqt.profiles import ProfileManager
pm = ProfileManager(Path({str(base / "anki")!r}))
pm.setupMeta()
pm.meta["defaultLang"] = "en_US"
pm.meta["check_for_updates"] = False
pm.create("User 1")
pm.load("User 1")
pm.profile.update(syncKey={auth.hkey!r}, syncUser="me", customSyncUrl={URL!r}, autoSync=True, syncMedia=False)
pm.save()
"""], env=env, check=True)
    (base / "anki" / "User 1").mkdir(exist_ok=True)
    shutil.copy(base / "desk.anki2", base / "anki" / "User 1" / "collection.anki2")
    run = subprocess.run([sys.executable, "-c", "import aqt; aqt.run()", "-b", str(base / "anki"), "-l", "en"],
                         env=env, capture_output=True, text=True, timeout=100)
    if not (base / "result.json").exists():
        sys.exit(run.stdout[-2000:] + run.stderr[-2000:])
    r = json.loads((base / "result.json").read_text())
    print(json.dumps(r, indent=1))
    opened, first, settled = r["events"]
    assert "crash" not in r and [e[0] for e in r["events"]] == ["opened", "first sync done", "settled"]
    assert opened[1] == 0.9 and not opened[3], "nothing may be written when the profile opens"
    assert first[1] == 0.8, "the phone's old settings arrived with the first sync"
    assert settled[1] == 0.9 and settled[3] and r["syncs"] == 2, "restored, and synced again"
    assert len(r["asked"]) >= 1 and "older FSRS-7 settings" in r["asked"][0], r["asked"]
    assert r["failed"] == [1, True, False, False], "a failed sync is recognised, nothing may be written after it"
    sync(phone)
    assert phone.get_config(ops.CONFIG_KEY)["retention"] == 0.9, "the phone has the newer settings"
    assert "older FSRS-7 core" not in phone.get_config(ops.SCRIPT_KEY)
finally:
    server.terminate()
shutil.rmtree(base, ignore_errors=True)
print("REAL SYNC OK")
