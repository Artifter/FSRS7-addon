"""Two computers with the add-on and a phone without it, used at random and synced through
Anki's own sync server. Some answers are given where the script doesn't run. In the end all have the same settings and script, no answer is
lost, and every card's FSRS-7 state fits its review history.

    QT_QPA_PLATFORM=offscreen python tests/test_random_sync.py ADDON_DIR [SEEDS] [FIRST]

Needs: pip install anki aqt pyqt6 pyqt6-webengine, node, and the faketime program: the
clock runs 600 times faster, because Anki compares changes by whole seconds.
"""
import collections
import json
import os
import random
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if "FAKETIME" not in os.environ:
    os.environ.update(FAKETIME_DONT_RESET="1", FAKETIME_NO_CACHE="1", DONT_FAKE_MONOTONIC="1")
    os.execvp("faketime", ["faketime", "-f", "+0 x600", sys.executable] + sys.argv)
SEEDS = int(sys.argv[2]) if len(sys.argv) > 2 else 12
FIRST = int(sys.argv[3]) if len(sys.argv) > 3 else 0


def wait(seconds):  # time.sleep doesn't work under faketime
    until = time.time() + seconds
    while time.time() < until:
        pass


src = open(os.path.join(HERE, "test_sync_settings.py")).read()
src = src[:src.index("def household(")].replace("range(34)", f"range({SEEDS})")
src = src.replace("time.sleep(", "wait(").replace("range(100)", "range(100000)")
exec(compile(src, "test_sync_settings.py", "exec"))  # the devices and the sync server
from anki.scheduler_pb2 import SchedulingStates  # noqa: E402
from google.protobuf.json_format import MessageToDict, ParseDict  # noqa: E402

node = subprocess.Popen(["node", os.path.join(HERE, "runjs_server.js")], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, text=True)
done = collections.Counter()


def answer(device, cid, rating, script=True):
    """Answer like the reviewer, with the synced script if there is one."""
    col, card = device.col, device.col.get_card(cid)
    states = col._backend.get_scheduling_states(cid)
    states.current.custom_data = card.custom_data
    if device.on() and script:
        node.stdin.write(json.dumps({
            "states": MessageToDict(states, always_print_fields_with_no_presence=True),
            "script": col.get_config("cardStateCustomizer"),
            "customData": {k: json.loads(card.custom_data or "{}") for k in ("again", "hard", "good", "easy")},
            "ctx": {"deckName": col.decks.name(card.odid or card.did), "seed": str(cid + card.reps)}}) + "\n")
        node.stdin.flush()
        out = json.loads(node.stdout.readline())
        assert "error" not in out and not out["logged"], out
        new = SchedulingStates()
        ParseDict(out["states"], new)
        for k in ("again", "hard", "good", "easy"):
            getattr(new, k).custom_data = json.dumps(out["customData"][k], separators=(",", ":"))
        states = new
    else:  # Anki keeps the card's own data
        for k in ("again", "hard", "good", "easy"):
            getattr(states, k).custom_data = card.custom_data
    card.start_timer()
    col.sched.answer_card(col.sched.build_answer(card=card, states=states, rating=rating - 1))


def play(user, seed):
    rng, log = random.Random(seed), []
    pc = Computer(user)
    pc.col.set_config("fsrs", True)
    decks = [1] + [pc.col.decks.id(n) for n in ("A", "A::B", "C")]
    now = time.time()
    for i in range(24):  # cards with a past, so that answers minutes apart matter less
        n = pc.col.new_note(pc.col.models.by_name("Basic"))
        n["Front"] = str(i)
        pc.col.add_note(n, rng.choice(decks))
        c, t, k = n.cards()[0], now - rng.uniform(100, 400) * 86400, 0
        while t < now - 86400 and k < 5:
            pc.col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)", int(t * 1000) + i, c.id, -1,
                              rng.choice([1, 2, 3, 3, 4]) if k else 3, 10, 5, 2500, 5000, min(k, 1))
            c.ivl, c.due, c.last_review_time = 10, pc.col.sched.today - rng.randint(0, 5), int(t)
            t, k = t + rng.uniform(5, 90) * 86400, k + 1
        c.type, c.queue = 2, 2
        pc.col.update_card(c)
    pc.start()
    pc.change(retention=0.85)
    pc.sync()
    pc2, phone = Computer(user), Device(user)
    devices = [pc, pc2, phone]
    for d in (pc2, phone):
        d.sync()
    w = pc.ops.DEFAULT_CONFIG["params"]
    answers = pc.col.db.scalar("select count() from revlog where ease > 0")
    for _ in range(45):
        d = rng.choice(devices)
        what = rng.choice(["study"] * 10 + ["sync"] * 6 + ["settings"] * 2 + ["move", "rename", "restart", "pause", "resume", "suspend"])
        log.append(f"{'PC1 PC2 phone'.split()[devices.index(d)]} {what}")
        addon = getattr(d, "addon", None)
        if addon:
            aqt.mw = d.mw
            d.answer = rng.random() < 0.5
        if what == "study":
            for cid in rng.sample(d.col.db.list("select id from cards where queue in (1, 2, 3) order by id"), 3):
                answer(d, cid, rng.choice([1, 3, 3, 4]), script=d is not phone or rng.random() < 0.7)
                answers += 1
            wait(5)
            if addon and rng.random() < 0.5:
                addon.run_upkeep()  # back at the deck list
        elif what == "sync":
            d.sync()
        elif what == "move":
            cid = rng.choice(d.col.db.list("select id from cards order by id"))
            d.col.set_deck([cid], rng.choice(decks))
        elif what == "suspend":
            d.col.sched.suspend_cards([rng.choice(d.col.db.list("select id from cards where queue != -1 order by id"))])
        elif what == "rename":
            did = rng.choice(decks[1:])
            d.col.decks.rename(did, rng.choice(["", "A::", "C::"]) + f"D{rng.randrange(10 ** 5)}")
            if addon:
                addon.on_operation(types.SimpleNamespace(deck=True, card=True, config=True), None)
        elif addon and what == "settings":
            own = [round(x * rng.uniform(0.8, 1.2), 4) for x in w]
            own[14] = own[22] = 1.0
            own = sys.modules[addon.__name__ + ".optimizer"].clip(own)
            names = rng.sample([d.col.decks.name(x) for x in decks], rng.randint(0, 2))
            d.change(retention=round(rng.uniform(0.8, 0.95), 2), risingRetention=rng.random() < 0.5, **rng.choice([
                {}, {"params": own}, {"onlyListedDecks": bool(names) and rng.random() < 0.3,
                                      "decks": [{"deck": n, "params": own} for n in names]}]))
        elif addon and what == "pause":
            addon.on_pause()
        elif addon and what == "resume":
            addon.on_resume()
        elif addon and what == "restart":
            d.start(sync=rng.random() < 0.7)
        wait(rng.choice([5, 60]))
        done[what] += 1
    log.append("everyone syncs")
    for _ in range(4):
        for d in devices:
            if hasattr(d, "addon"):
                aqt.mw, d.answer = d.mw, True
            d.sync()
            wait(5)
    cfgs = [{k: v for k, v in d.col.get_config("fsrs7SyncConfig").items()} for d in devices]
    names = [d.col.db.all("select id, name from decks order by id") for d in devices]
    clash = not names[0] == names[1] == names[2] and not cfgs[0] == cfgs[1] == cfgs[2]
    if clash:
        # Two decks got the same name on two devices before a sync: Anki adds a "+" to one,
        # and can leave it with different names on the devices for good. Each computer's
        # rules follow the name the deck has there; all else must still be the same.
        done["rules for a deck that Anki names differently"] += 1
        assert any(n.split("\x1f")[-1].endswith("+") for x in names for _, n in x), names
        for d, c in ((pc, cfgs[0]), (pc2, cfgs[1])):
            assert all(r["deck"] == d.col.decks.name(r["id"]) for r in c["decks"]), "the rule follows its deck"
            assert not d.on() or d.ops.build_block(d.addon.get_config()) in d.col.get_config("cardStateCustomizer"), "script"
        cfgs = [dict(c, decks=[{k: v for k, v in r.items() if k != "deck"} for r in c["decks"]]) for c in cfgs]
    assert cfgs[0] == cfgs[1] == cfgs[2], ("settings differ", log[-9:], [
        {k: str(c.get(k))[:150] for k in c if not c.get(k) == cfgs[0].get(k) == cfgs[1].get(k) == cfgs[2].get(k)} for c in cfgs])
    scripts = [d.col.get_config("cardStateCustomizer") or "" for d in devices]
    assert (clash or scripts[0] == scripts[1] == scripts[2]) and pc.on() == cfgs[0]["enabled"], "script"
    if pc.on():
        assert pc.ops.build_block(pc.addon.get_config()) in scripts[0], "script fits the settings"
    logs = [d.col.db.list("select id from revlog where ease > 0 order by id") for d in devices]
    assert logs[0] == logs[1] == logs[2] and len(logs[0]) == answers, f"answers lost: {[len(x) for x in logs]} of {answers}"
    cards = [d.col.db.all("select id, did, type, queue, due, ivl, reps, lapses, data from cards order by id") for d in devices]
    for a, b, c in zip(*cards):
        assert a[:-1] == b[:-1] == c[:-1], (a, b, c)
    aqt.mw = pc.mw
    if not pc.on():
        pc.addon.on_resume()
    pc.addon.run_upkeep(thorough=True)
    out = pc.ops.check_collection(pc.col)
    done["cards checked"] += out.cards
    assert not (out.wrong or out.missing), f"{out.wrong} wrong, {out.missing} missing of {out.cards}"
    for d in devices:
        d.col.close()


problems, t0 = [], time.time()
try:
    for i, user in enumerate(USERS):
        try:
            play(user, FIRST + i)
        except AssertionError as e:
            problems.append((FIRST + i, str(e)[:500]))
finally:
    server.terminate()
    node.terminate()
for p in problems[:8]:
    print("PROBLEM seed %s: %s" % p)
print(f"{len(problems)} of {SEEDS} runs failed; {dict(done)}; {time.time() - t0:.0f} s")
if problems:
    sys.exit(1)
print("RANDOM SYNC OK")
