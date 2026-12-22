"""Messages after an operation don't crash the real Anki app.

    python tests/test_real_dialogs.py ADDON_DIR

Needs: pip install aqt pyqt6 pyqt6-webengine. Uses a throwaway profile folder.
Anki (24.11+) deletes its progress window up to half a second after an operation,
with everything attached to it. A message attached to it crashed Anki, but only if
the operation ended within half a second of that window appearing.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ADDON = os.path.abspath(sys.argv[1])
HERE = os.path.dirname(os.path.abspath(__file__))
base = Path(tempfile.mkdtemp())
shutil.copytree(ADDON, base / "addons21" / "fsrs7_sync",
                ignore=shutil.ignore_patterns("tests", ".git", "*.ankiaddon", "__pycache__", "user_files"))
(base / "addons21" / "zz_driver").mkdir()
shutil.copy(os.path.join(HERE, "real_dialogs_driver.py"), base / "addons21" / "zz_driver" / "__init__.py")
env = dict(os.environ, PYTHONUNBUFFERED="1", LOGNAME="fsrs7dialogs", USER="fsrs7dialogs",  # one Anki per user
           QTWEBENGINE_CHROMIUM_FLAGS="--no-sandbox --disable-gpu --disable-dev-shm-usage",
           QTWEBENGINE_DISABLE_SANDBOX="1", FSRS7_DRIVER_OUT=str(base / "result.json"))
env.setdefault("QT_QPA_PLATFORM", "offscreen")
subprocess.run([sys.executable, "-c", f"""
from pathlib import Path
from aqt.qt import QApplication
app = QApplication([])
from aqt.profiles import ProfileManager
pm = ProfileManager(Path({str(base)!r}))
pm.setupMeta()
pm.meta["defaultLang"] = "en_US"
pm.create("User 1")
pm.db.execute("update profiles set data = ? where name = ?", pm._pickle(pm.meta), "_global")
pm.db.commit()
"""], env=env, check=True)
run = subprocess.run([sys.executable, "-c", "import aqt; aqt.run()", "-b", str(base), "-l", "en"],
                     env=env, capture_output=True, text=True, timeout=110)
result = json.loads((base / "result.json").read_text()) if (base / "result.json").exists() else {}
crash_log = base / "crash.log"
if not result.get("done"):
    print(result, run.stdout[-1500:], run.stderr[-3000:], crash_log.read_text()[-3000:] if crash_log.exists() else "")
    sys.exit(f"Anki crashed (exit code {run.returncode}) during: {result.get('current', 'startup')}")
steps = dict(result["steps"])
assert len(steps) == 8 and all(steps.values()), f"every operation ended with the progress window open: {steps}"
said = [step for step, _ in result["messages"]]
for step in ("optimize, better", "optimize, not better", "optimize, error", "rebuild", "reschedule", "restore memory states", "remove"):
    assert step in said, (step, result["messages"])
shutil.rmtree(base, ignore_errors=True)
print(f"REAL DIALOGS OK ({len(result['messages'])} messages)")
