"""Two devices and Anki's own sync server: the add-on's automatic writes on the
desktop never override an answer given on a phone that hadn't synced yet.

    python tests/test_sync_conflict.py ADDON_DIR

Needs: pip install anki. Runs Anki's sync server on 127.0.0.1.

Scenario: the add-on was just installed on the desktop (no FSRS-7 states yet).
The phone answers a card without syncing. The desktop then fills in the FSRS-7
state of every card (the automatic upkeep). Both sync, in either order.
- With a normal save (modification time "now"), the desktop's copy of that card
  is newer and wins: the phone's answer loses its effect (the conflict).
- With the add-on's save, the phone's answer wins on both devices, every other
  card gets its FSRS-7 state on the phone too, and the next upkeep gives the
  answered card its state.
"""
import os
import random
import socket
import subprocess
import sys
import tempfile
import time
import types

ADDON = os.path.abspath(sys.argv[1])
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"

pkg = types.ModuleType("fsrs7_sync")
pkg.__path__ = [ADDON]
sys.modules["fsrs7_sync"] = pkg

from anki.collection import Collection  # noqa: E402
from anki.cards import FSRSMemoryState  # noqa: E402
from anki.scheduler_pb2 import CardAnswer  # noqa: E402
from anki.sync_pb2 import SyncCollectionResponse  # noqa: E402

from fsrs7_sync import collection_ops as ops  # noqa: E402

checks = 0


def check(cond, msg):
    global checks
    if not cond:
        raise AssertionError(msg)
    checks += 1


# ------------------------------------------------------------------ sync server
def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = free_port()
USERS = ["old", "desktop-first", "phone-first"]
server_env = dict(os.environ, SYNC_BASE=tempfile.mkdtemp(), SYNC_HOST="127.0.0.1", SYNC_PORT=str(PORT))
for i, u in enumerate(USERS, 1):
    server_env[f"SYNC_USER{i}"] = f"{u}:pw"
server = subprocess.Popen([sys.executable, "-m", "anki.syncserver"], env=server_env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
ENDPOINT = f"http://127.0.0.1:{PORT}/"
for _ in range(100):
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
        break
    except OSError:
        time.sleep(0.1)

Required = SyncCollectionResponse.ChangesRequired


def sync(col, auth):
    out = col.sync_collection(auth, False)
    if out.required in (Required.FULL_UPLOAD, Required.FULL_DOWNLOAD, Required.FULL_SYNC):
        upload = out.required != Required.FULL_DOWNLOAD and col.card_count() > 0
        col.close_for_full_sync()
        col.full_upload_or_download(auth=auth, server_usn=out.server_media_usn, upload=upload)
        col.reopen(after_full_sync=True)
        return "full " + ("upload" if upload else "download")
    return "normal"


# ------------------------------------------------------------------ devices
def desktop_with_history(rng):
    col = Collection(os.path.join(tempfile.mkdtemp(), "desktop.anki2"))
    col.set_config("fsrs", True)
    today, cutoff, now = col.sched.today, col.sched.day_cutoff, time.time()
    cids = []
    for i in range(12):
        note = col.new_note(col.models.by_name("Basic"))
        note["Front"] = f"q{i}"
        col.add_note(note, 1)
        card = note.cards()[0]
        t, ivl = now - rng.uniform(60, 200) * 86400, 1
        for k in range(5):
            last_ivl, ivl = ivl, ivl * 3
            col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",
                           int(t * 1000) + k, card.id, -1, 3, ivl, last_ivl, 2500, 6000, 0 if k == 0 else 1)
            if t + ivl * 86400 > now - 86400:
                break
            t += ivl * 86400
        card.type, card.queue, card.ivl = 2, 2, ivl
        card.due = min(today, today - int((cutoff - t) // 86400) + ivl)  # due now: the phone can answer it
        card.last_review_time = int(t)
        col.update_card(card)
        cms = col.compute_memory_state(card.id)
        card = col.get_card(card.id)
        card.memory_state = FSRSMemoryState(stability=cms.stability, difficulty=cms.difficulty)
        col.update_card(card)
        cids.append(card.id)
    ops.save_settings(col, dict(ops.DEFAULT_CONFIG))  # just installed: no FSRS-7 states yet
    return col, cids


def card_sched(col, cid):
    return col.db.first("select type, queue, due, ivl, reps from cards where id = ?", cid)


def scenario(user, desktop_syncs_first, plain_save=False):
    rng = random.Random(1)
    desk, cids = desktop_with_history(rng)
    auth = desk.sync_login(user, "pw", ENDPOINT)
    check(sync(desk, auth) == "full upload", "desktop uploads")
    phone = Collection(os.path.join(tempfile.mkdtemp(), "phone.anki2"))
    check(sync(phone, phone.sync_login(user, "pw", ENDPOINT)) == "full download", "phone downloads")
    pauth = phone.sync_login(user, "pw", ENDPOINT)

    n_before = desk.db.scalar("select count() from revlog where cid = ?", cids[0])
    time.sleep(2)  # the answer comes a while after the card's last change
    target = cids[0]
    card = phone.get_card(target)
    card.start_timer()
    states = phone._backend.get_scheduling_states(target)
    phone.sched.answer_card(phone.sched.build_answer(card=card, states=states, rating=CardAnswer.GOOD))
    answered = card_sched(phone, target)
    check(answered[4] == card_sched(desk, target)[4] + 1, "phone answered")

    time.sleep(1.1)  # the desktop's upkeep runs later than the phone's answer
    cfg = ops.get_config(desk)
    if plain_save:
        original = ops.save_derived
        ops.save_derived = lambda col, cards, undoable=False: col.update_cards(cards, skip_undo_entry=True)
    try:
        out = ops.restore_states(desk, cfg, ops.missing_state_cids(desk))
    finally:
        if plain_save:
            ops.save_derived = original
    check(out.count == len(cids), "upkeep wrote every card")

    order = [(desk, auth), (phone, pauth), (desk, auth)] if desktop_syncs_first else \
        [(phone, pauth), (desk, auth), (phone, pauth), (desk, auth)]
    for col, a in order:
        check(sync(col, a) == "normal", "normal syncs")

    kept = card_sched(desk, target) == answered and card_sched(phone, target) == answered
    revlog_ok = all(c.db.scalar("select count() from revlog where cid = ?", target) == n_before + 1
                    for c in (desk, phone))
    others = all(ops.card_state(phone.get_card(c)) is not None for c in cids[1:])
    return kept, revlog_ok, others, desk, phone, auth, pauth, target, answered


try:
    kept, _, _, *_ = scenario("old", desktop_syncs_first=True, plain_save=True)
    check(not kept, "a normal save makes the desktop's copy win: the phone's answer is lost")
    print("normal save (modification time 'now'): the phone's answer is overridden (the conflict)")

    for user, first in (("desktop-first", True), ("phone-first", False)):
        kept, revlog_ok, others, desk, phone, auth, pauth, target, answered = scenario(user, first)
        check(kept, f"{user}: the phone's answer is kept on both devices")
        check(revlog_ok, f"{user}: review log entries kept")
        check(others, f"{user}: every other card got its FSRS-7 state on the phone")
        # the answered card kept the phone's copy (no state yet): the next upkeep fills it in
        check(target in ops.missing_state_cids(desk), "answered card has no state yet")
        ops.restore_states(desk, ops.get_config(desk), ops.missing_state_cids(desk))
        sync(desk, auth)
        sync(phone, pauth)
        st = ops.card_state(phone.get_card(target))
        last = desk.db.scalar("select max(id) from revlog where cid = ?", target) // 1000
        check(st is not None and st[1] == last, f"{user}: the answer reached the FSRS-7 state")
        check(card_sched(phone, target) == answered and card_sched(desk, target) == answered,
              f"{user}: the answer's due date still stands")
        print(f"add-on's save, {'desktop' if first else 'phone'} syncs first: the phone's answer is "
              "kept on both devices, all other states reach the phone, the next upkeep completes it")
finally:
    server.terminate()
print(f"SYNC CONFLICT OK ({checks} checks)")
