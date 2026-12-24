"""Run FSRS-7 Sync inside the real Anki desktop app (offscreen) and answer cards
through Anki's real reviewer, whose web view runs the scheduling script.

    python tests/test_real_anki.py ADDON_DIR

Needs: pip install aqt pyqt6 pyqt6-webengine. Uses a throwaway profile folder.
Checked: the automatic upkeep fills in a missing state; for a new card (Good,
then Again on another) and a review card with months of history, the script
runs in Anki's reviewer, its customData is saved, the state equals the Python
FSRS-7, review intervals sit in FSRS-7's fuzz range and learning delays match;
Card Info, Optimize and the status line in the Tools menu work, also when the
script fails; undoing an answer repairs nothing; no other JavaScript errors.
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
addons = base / "addons21"
shutil.copytree(ADDON, addons / "fsrs7_sync",
                ignore=shutil.ignore_patterns("tests", ".git", "*.ankiaddon", "__pycache__", "build.sh"))
(addons / "zz_driver").mkdir()
shutil.copy(os.path.join(HERE, "real_anki_driver.py"), addons / "zz_driver" / "__init__.py")

env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUNBUFFERED="1",
           QTWEBENGINE_CHROMIUM_FLAGS="--no-sandbox --disable-gpu --disable-dev-shm-usage",
           QTWEBENGINE_DISABLE_SANDBOX="1", FSRS7_DRIVER_OUT=str(base / "result.json"))

# a profile that isn't a first run (that would wait for a language choice)
subprocess.run([sys.executable, "-c", f"""
from pathlib import Path
from aqt.qt import QApplication
app = QApplication([])
from aqt.profiles import ProfileManager
pm = ProfileManager(Path({str(base)!r}))
pm.setupMeta()
pm.meta["defaultLang"] = "en_US"
pm.meta["check_for_updates"] = pm.meta["check_for_addon_updates"] = False
pm.create("User 1")
pm.db.execute("update profiles set data = ? where name = ?", pm._pickle(pm.meta), "_global")
pm.db.commit()
"""], env=env, check=True)

run = subprocess.run([sys.executable, "-c", "import aqt; aqt.run()", "-b", str(base), "-l", "en"],
                     env=env, capture_output=True, text=True, timeout=300)
# (the last step breaks the script on purpose)
tracebacks = [run.stderr[max(0, at - 200):at + 1500] for at in [run.stderr.find("Traceback (most recent")] if at >= 0]
# (Anki measures its bars before their page is there when the computer is busy; we don't use offsetHeight)
js_errors = tracebacks + [line for line in run.stdout.splitlines() if line.startswith("JS error")
             and "damaged parameters" not in line and "of null (reading 'offsetHeight')" not in line]
result_file = base / "result.json"
if not result_file.exists():
    print(run.stdout[-3000:], run.stderr[-3000:])
    sys.exit("Anki didn't finish the session")
result = json.loads(result_file.read_text())
for line in result["log"] + result["fail"] + js_errors:
    print(line)
shutil.rmtree(base, ignore_errors=True)
if result["fail"] or js_errors:
    sys.exit(1)
print(f"REAL ANKI OK ({sum(x.startswith('ok:') for x in result['log'])} checks)")
