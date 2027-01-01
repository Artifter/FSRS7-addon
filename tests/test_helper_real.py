"""FSRS Helper and FSRS-7 Sync together in the real Anki desktop app: every function of Helper, with its
menus and windows, compared with what it does without FSRS-7 Sync.

    python tests/test_helper_real.py ADDON_DIR HELPER_DIR

HELPER_DIR: a checkout of open-spaced-repetition/fsrs4anki-helper with its submodules.
Needs: pip install aqt pyqt6 pyqt6-webengine. Uses throwaway profile folders.
"""
import json
import math
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ADDON, HELPER = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
pkg = types.ModuleType("f")
pkg.__path__ = [ADDON]
sys.modules["f"] = pkg
from anki.collection import Collection  # noqa: E402  (first: anki.cards needs it)
from anki.cards import FSRSMemoryState  # noqa: E402
from anki.scheduler_pb2 import CardAnswer  # noqa: E402
from f import collection_ops as ops  # noqa: E402

base, checks = Path(tempfile.mkdtemp()), 0


def check(cond, *what):
    global checks
    checks += 1
    assert cond, what


# ------------------------------------------------------------------ a collection with everything Helper looks at
def fixture(path):
    rng, col, now = random.Random(3), Collection(str(path)), time.time()
    col.set_config("fsrs", True)
    second, model = col.decks.id("Second"), col.models.by_name("Basic (and reversed card)")
    cutoff, today = col.sched.day_cutoff, col.sched.today
    for i in range(44):
        n = col.new_note(model)
        n["Front"], n["Back"] = f"q{i}", f"a{i}"
        col.add_note(n, 1 if i < 22 else second)
        if i < 3:
            continue  # new cards
        for c in n.cards():
            t, ivl, rows = now - rng.uniform(60, 200) * 86400, 0, 0
            stop = now - rng.uniform(2.2, 25) * 86400
            while t < stop or not rows:
                ease = rng.choices((1, 2, 3, 4), (1, 1.5, 7, 1))[0] if rows else 3
                last, ivl = ivl, rng.randint(1, 4) if ease == 1 or not rows else max(1, round(ivl * rng.uniform(1.2, 3)))
                col.db.execute("insert into revlog values (?,?,-1,?,?,?,2500,6000,?)", int(t * 1000), c.id, ease, ivl, last, 1 if rows else 0)
                rows, answered = rows + 1, t
                t += ivl * 86400 * rng.uniform(0.9, 1.2)
            c.type, c.queue, c.ivl, c.reps, c.factor, c.last_review_time = 2, 2, ivl, rows, 2500, int(answered)
            c.due = today - int((cutoff - answered) // 86400) + ivl
            if i % 3 == 0:  # some for today, the others when they are
                c.due, c.ivl = today, int((cutoff - answered) // 86400)
            col.update_card(c)
            m = col.compute_memory_state(c.id)
            c.memory_state, c.desired_retention, c.decay = FSRSMemoryState(stability=m.stability, difficulty=m.difficulty), 0.9, m.decay
            col.update_card(c)
    by_hand = list(col.find_cards("deck:Second is:review"))[:4]
    for days in ("3", "9"):
        time.sleep(0.01)
        col.sched.set_due_date(by_hand, days)
    conf = col.decks.get_config(1)
    conf["easyDaysPercentages"] = [1.0, 1.0, 1.0, 0.5, 1.0, 0.0, 1.0]
    col.decks.update_config(conf)
    col.close()
    return by_hand


def run(mode, collection, profile=None, helper_settings=None):
    folder = base / mode
    addons, out = folder / "addons21", folder / "result.json"
    shutil.copytree(HELPER, addons / "759844606", ignore=shutil.ignore_patterns(".git", "tests", "__pycache__", "user_files"))
    if helper_settings:
        with open(addons / "759844606" / "config.json", encoding="utf-8") as f:
            settings = dict(json.load(f), **helper_settings)
        (addons / "759844606" / "config.json").write_text(json.dumps(settings))
    if mode != "alone":
        shutil.copytree(ADDON, addons / "908962359", ignore=shutil.ignore_patterns("tests", ".git", "*.ankiaddon", "__pycache__", "user_files"))
    (addons / "zz_driver").mkdir()
    shutil.copy(os.path.join(HERE, "helper_real_driver.py"), addons / "zz_driver" / "__init__.py")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUNBUFFERED="1", MODE=mode, OUT=str(out),
               LOGNAME=f"helper-{mode}", USER=f"helper-{mode}",  # Anki allows one instance for each user
               QTWEBENGINE_CHROMIUM_FLAGS="--no-sandbox --disable-gpu --disable-dev-shm-usage", QTWEBENGINE_DISABLE_SANDBOX="1")
    subprocess.run([sys.executable, "-c", f"""
from pathlib import Path
from aqt.qt import QApplication
app = QApplication([])
from aqt.profiles import ProfileManager
pm = ProfileManager(Path({str(folder)!r}))
pm.setupMeta()
pm.meta["defaultLang"] = "en_US"
pm.meta["check_for_updates"] = pm.meta["check_for_addon_updates"] = False
pm.create("User 1")
pm.load("User 1")
pm.profile.update({profile or {}!r})
pm.save()
"""], env=env, check=True)
    (folder / "User 1").mkdir(exist_ok=True)
    shutil.copy(collection, folder / "User 1" / "collection.anki2")
    r = subprocess.run([sys.executable, "-c", "import aqt; aqt.run()", "-b", str(folder), "-l", "en"],
                       env=env, capture_output=True, text=True, timeout=110)
    if not out.exists():
        sys.exit(f"{mode}: Anki didn't finish\n" + r.stdout[-2000:] + r.stderr[-3000:])
    result = json.loads(out.read_text())
    at = r.stderr.find("Traceback (most recent")
    check(not result["errors"] and at < 0, mode, result["errors"], r.stderr[at:at + 2500] if at >= 0 else "")
    check(not [line for line in r.stdout.splitlines() if "Helper's own" in line or "not connecting" in line], mode, r.stdout[-2000:])
    return result


def fuzz(ivl):
    """The intervals Helper may make of one, with its load balancing and easy days."""
    ivl = max(1, round(ivl))
    if ivl < 2.5:
        return ivl, ivl
    delta = 1.0 + sum(f * max(min(ivl, hi) - lo, 0) for lo, hi, f in ((2.5, 7, 0.15), (7, 20, 0.1), (20, math.inf, 0.05)))
    return max(2, round(ivl - delta)) - 1, round(ivl + delta) + 1


by_hand = [str(c) for c in fixture(base / "c.anki2")]
fsrs_off = base / "off.anki2"
shutil.copy(base / "c.anki2", fsrs_off)
col = Collection(str(fsrs_off))
col.set_config("fsrs", False)
col.close()

# ------------------------------------------------------------------ for the sync: another device answers cards
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    URL = f"http://127.0.0.1:{s.getsockname()[1]}/"
server = subprocess.Popen([sys.executable, "-m", "anki.syncserver"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          env=dict(os.environ, SYNC_BASE=str(base / "server"), SYNC_HOST="127.0.0.1", SYNC_PORT=URL.split(":")[2][:-1], SYNC_USER1="me:pw"))
try:
    def sync(col):
        time.sleep(0.05)
        out = col.sync_collection(auth, False)
        if out.required:
            upload = not phone_is_empty
            col.close_for_full_sync()
            col.full_upload_or_download(auth=auth, server_usn=out.server_media_usn, upload=upload)
            col.reopen(after_full_sync=True)
        time.sleep(0.05)

    shutil.copy(base / "c.anki2", base / "desk.anki2")
    desk, phone, phone_is_empty = Collection(str(base / "desk.anki2")), Collection(str(base / "phone.anki2")), False
    for i in range(50):
        try:
            auth = desk.sync_login("me", "pw", URL)
            break
        except Exception:
            time.sleep(0.1)
    ops.save_settings(desk, dict(ops.DEFAULT_CONFIG))
    ops.rebuild_states(desk, ops.get_config(desk))
    sync(desk)
    phone_is_empty = True
    sync(phone)
    desk.close()
    on_phone = []
    for rating in (CardAnswer.GOOD, CardAnswer.AGAIN, CardAnswer.GOOD, CardAnswer.EASY, CardAnswer.GOOD, CardAnswer.GOOD):
        phone.decks.select(phone.decks.id("Second"))
        c = phone.sched.getCard()
        c.start_timer()
        phone.sched.answer_card(phone.sched.build_answer(card=c, states=phone._backend.get_scheduling_states(c.id), rating=rating))
        on_phone.append(str(c.id))
    sync(phone)

    with ThreadPoolExecutor(5) as pool:
        jobs = {m: pool.submit(run, m, base / "c.anki2") for m in ("alone", "off", "on")}
        jobs["nofsrs"] = pool.submit(run, "nofsrs", fsrs_off)
        jobs["sync"] = pool.submit(run, "sync", base / "desk.anki2", dict(syncKey=auth.hkey, syncUser="me", customSyncUrl=URL, autoSync=True, syncMedia=False),
                                   dict(auto_reschedule_after_sync=True, auto_disperse_after_sync=True))
        got = {m: j.result() for m, j in jobs.items()}
    sync(phone)
    phones = {str(cid): (ivl, due) for cid, ivl, due in phone.db.all("select id, ivl, due from cards")}
finally:
    server.terminate()
if os.environ.get("KEEP"):
    Path(os.environ["KEEP"]).write_text(json.dumps(got))

alone, off, on = got["alone"], got["off"], got["on"]
check(alone["addons"]["759844606"] and all(r["addons"]["759844606"] and r["addons"]["908962359"] for r in (off, on)), "Helper stays switched on")
check(len(alone["menu"]) > 25 and alone["menu"] == off["menu"] == on["menu"], "its whole menu is there")
check(on["connected"])
steps = {m: {s["name"]: s for s in got[m]["steps"]} for m in ("alone", "off", "on")}
check(len(alone["steps"]) > 30 and list(steps["alone"]) == list(steps["off"]) == list(steps["on"]), "every function ran")

# ------------------------------------------------------------------ not switched on: no difference at all
for a, b in zip(alone["steps"], off["steps"]):
    # (Helper merges the undo steps of its easy days while their work starts in the background: the name varies)
    same = [k for k in ("said", "extra", "log", "undo") if a[k] == b[k] or (k, a["name"]) == ("undo", "apply-easy-days-now")]
    check(len(same) == 4, a["name"], "the same only:", same, a["said"], b["said"], a["undo"], b["undo"])
    differ = [c for c in a["cards"] if a["cards"][c][:2] + a["cards"][c][3:] != b["cards"][c][:2] + b["cards"][c][3:]]
    check(not differ, a["name"], [(a["cards"][c], b["cards"][c]) for c in differ[:3]])
print(f"1. FSRS-7 Sync installed but not switched on: all {len(alone['steps'])} steps with Helper give the same cards and messages as without it")

# ------------------------------------------------------------------ switched on: everything works, with FSRS-7's intervals
STATE = ("s7", "f7", "d7", "t7")


def states(step):
    return {c: tuple(q[6].get(k) for k in STATE) for c, q in step["cards"].items()}


def said(step):
    return [kind for kind, _ in step["said"]]


for a, b in zip(alone["steps"], on["steps"]):
    check(said(a) == said(b) and a["log"] == b["log"], a["name"], a["said"], b["said"])
s, order = steps["on"], [q["name"] for q in on["steps"]]
start = states(on["steps"][0])
for name in order[:order.index("clear custom data")]:
    check(states(s[name]) == start, "Helper leaves FSRS-7's numbers alone", name)
ours = s["reschedule-all-cards"]["fsrs7"]
check(len(ours) == 82 and all(ours.values()), "FSRS-7 has an interval for every card", len(ours))
for name in ("reschedule-all-cards", "reschedule-all-cards again", "deck: reschedule", "reschedule those too"):
    check(s[name]["said"] == steps["alone"][name]["said"], "as many cards as without FSRS-7", name, s[name]["said"])
    before = s[order[order.index(name) - 1]]["cards"]
    for c, ivl in s[name]["fsrs7"].items():
        q, (low, high) = s[name]["cards"][c], fuzz(ivl)
        skipped = c in by_hand and name != "reschedule those too" or name.startswith("deck") and q[0] == 1
        check(q == before[c] if skipped else low <= q[4] <= high, name, c, q, ivl)
check(any(abs(q[4] - steps["alone"]["reschedule-all-cards"]["cards"][c][4]) > 20 for c, q in s["reschedule-all-cards"]["cards"].items()),
      "not Anki's own intervals")
check(s["undo reschedule"]["cards"] == s["schedule-break-menu"]["cards"], "undone in one step")
check(s["postpone-all-decks"]["cards"] == s["postpone-all-decks again"]["cards"] != s["undo postpone"]["cards"], "undone and done again")
check(set(states(s["clear custom data"]).values()) == {(None,) * 4}, "Clear custom data takes out FSRS-7's numbers")
check(states(s["upkeep"]) == start, "and they come back the same")
hard = [c for c in start if states(s["upkeep after remedy"])[c] != start[c]]
check(20 < len(hard) < 82 and states(s["remedy"]) == start, "after Remedy the numbers follow the new ratings", len(hard))
check(states(s["upkeep after undoing it"]) == start, "and the old ones when it's undone")
check(all("%" in x for x in s["browser column"]["extra"]) and s["statistics"]["extra"] > 5000)
print(f"2. FSRS-7 on: all {len(order)} steps with Helper work, its intervals are FSRS-7's, and FSRS-7's numbers survive")

# ------------------------------------------------------------------ in the reviewer
for a, b in zip(alone["reviewed"], on["reviewed"]):
    theirs, label = b["boxes"]
    check(a["boxes"][0] and not a["boxes"][1] and theirs and label, "both displays are on the card", b["boxes"])
    check(theirs[4].startswith("FSRS: enabled") and label[4].startswith("FSRS-7 ✓"))
    check(theirs[2] <= label[0] or theirs[0] >= label[2] or theirs[3] <= label[1] or theirs[1] >= label[3], "next to each other", b["boxes"])
    check(set(a["card"][5]) == set(b["card"][5]) >= {"s", "d", "dr", "decay"}, "Postpone and Advance only take cards with these", b["card"][5])
    check(a["card"][5]["dr"] == b["card"][5]["dr"] and a["log"] == b["log"], a["log"], b["log"])
    check(all(b["card"][6].get(k) for k in STATE) and b["card"][6]["t7"] != b["before"][6].get("t7"), "FSRS-7 scheduled it", b["card"])
    if b["card"][1] == 2:
        low, high = fuzz(b["fsrs7"])
        check(low <= b["card"][4] <= high, b["card"], b["fsrs7"])
print("3. in the reviewer: both displays, FSRS-7's intervals, and everything Helper needs of an answered card")

# ------------------------------------------------------------------ Anki's own FSRS off: then Helper stops, with or without FSRS-7 Sync
first = got["nofsrs"]["steps"][0]["cards"]
for q in got["nofsrs"]["steps"]:
    check([x[1] for x in q["said"]] == ["Please either enable FSRS in your deck options, or disable the FSRS helper add-on."]
          and q["cards"] == first, q["name"], q["said"])
print("4. with FSRS off in Deck Options Helper only says that it has to be on")

# ------------------------------------------------------------------ after a sync
r = got["sync"]
check(r["syncs"] == 2, "Helper sends its changes with a second sync, and then it's quiet", r["syncs"])
check(r["said"] and "rescheduled" in r["said"][0][1], r["said"])
for c in sorted(set(on_phone)):
    q, ivl = r["cards"][c], r["fsrs7"].get(c)
    check(all(q[6].get(k) for k in STATE), "FSRS-7 has seen the answer", q)
    if q[1] == 2:  # Helper leaves cards that are learned again to Anki
        check(q[6].get("v"), "Helper has rescheduled it", q)
        low, high = fuzz(ivl)
        check(low <= q[4] <= high, c, q, ivl)
        check(q[6].get("i7") == q[4], "the date counts as FSRS-7's: a green check mark", q)
check(phones == {c: (q[4], q[3]) for c, q in r["cards"].items()}, "the other device has the same dates")
print("5. after a sync: cards from the other device rescheduled by Helper with FSRS-7's intervals, and sent back")
shutil.rmtree(base, ignore_errors=True)
print(f"HELPER REAL OK ({checks} checks)")
