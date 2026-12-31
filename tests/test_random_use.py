"""Long random sequences of what a user can do with the add-on's real code and Anki's real
backend: study, undo, pause, change settings, rename decks, reset, edit the review log...
Afterwards every card's FSRS-7 state must equal an independent replay of its history.

    QT_QPA_PLATFORM=offscreen python tests/test_random_use.py ADDON_DIR [SEEDS]

Needs: pip install anki aqt pyqt6 pyqt6-webengine, and node.
"""
import collections
import importlib.util
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import types

ADDON, HERE = os.path.abspath(sys.argv[1]), os.path.dirname(os.path.abspath(__file__))
SEEDS = int(sys.argv[2]) if len(sys.argv) > 2 else 40
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from anki.collection import Collection  # noqa: E402
from anki.scheduler_pb2 import SchedulingStates  # noqa: E402
from google.protobuf.json_format import MessageToDict, ParseDict  # noqa: E402
import aqt  # noqa: E402
from aqt.qt import QApplication, QMainWindow, QMenu  # noqa: E402

app = QApplication([])
node = subprocess.Popen(["node", os.path.join(HERE, "runjs_server.js")], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, text=True)
MINE = "// my own code\nvar mine = 1;\n"
TICK = 1_000_003  # ms; moving the review log by a multiple of this keeps its checksums
W = [0.1104, 2.2395, 3.9221, 11.7841, 6.1686, 0.6457, 3.6807, 1.9795, 0.0, 1.3826, 0.7024, 0.5999, 0.8146, 0.6398,
     1.0, 1.3207, 0.6707, 3.8668, 0.4416, 0.0934, 1.8631, 0.6162, 1.0869, 0.1567, 0.0801, 0.2421, 0.9464, 0.1433,
     0.7145, 0.0, 0.5667, 0.3734, 0.5333, 0.3048]
done = collections.Counter()

mw = QMainWindow()
mw.state = "overview"
folder = tempfile.mkdtemp()
mw.col, mw.update_undo_actions, mw.on_sync_button_clicked = None, lambda: None, lambda: None
mw.form = types.SimpleNamespace(menuTools=QMenu())
mw.pm = types.SimpleNamespace(profile={}, name="User 1", sync_auth=lambda: None, profiles=lambda: ["User 1"])
mw.addonManager = types.SimpleNamespace(addonFromModule=lambda m: m, addon_meta=None, toggleEnabled=None,
                                        allAddons=lambda: [], addonsFolder=lambda m=None: folder)
mw.progress = types.SimpleNamespace(want_cancel=lambda: False, update=lambda **k: None)
mw.taskman = types.SimpleNamespace(run_on_main=lambda fn: fn())
aqt.mw = mw
spec = importlib.util.spec_from_file_location("fsrs7_sync", os.path.join(ADDON, "__init__.py"),
                                              submodule_search_locations=[ADDON])
addon = sys.modules["fsrs7_sync"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(addon)
ops, history, fsrs7 = addon.ops, sys.modules["fsrs7_sync.history"], sys.modules["fsrs7_sync.fsrs7"]


class Op:
    def __init__(self, parent, op, success=None):
        self.op, self.ok = op, success

    def success(self, fn):
        self.ok = fn
        return self

    def failure(self, fn):
        return self  # errors must surface

    def run_in_background(self, **k):
        self.ok(self.op(mw.col))


addon.CollectionOp = addon.QueryOp = Op
addon.askUser = lambda *a, **k: True
addon.tooltip = addon.showInfo = lambda *a, **k: None
addon.showWarning = lambda text, **k: (_ for _ in ()).throw(AssertionError(text))


class World:
    def __init__(self, seed):
        self.rng, self.log, self.passed = random.Random(seed), [], 0
        self.col = mw.col = Collection(os.path.join(tempfile.mkdtemp(), "c.anki2"))
        for f in os.listdir(folder):
            for x in os.listdir(os.path.join(folder, f)):
                os.remove(os.path.join(folder, f, x))
        self.col.set_config("fsrs", self.rng.random() < 0.8)
        self.col.set_config("cardStateCustomizer", MINE)
        self.decks = [1, self.col.decks.id("A"), self.col.decks.id("A::B"), self.col.decks.id("C")]
        for i in range(10):
            self.add()
        addon.on_profile_open()
        self.settings(enabled=True)

    def add(self):
        n = self.col.new_note(self.col.models.by_name("Basic"))
        n["Front"] = str(self.rng.random())
        self.col.add_note(n, self.rng.choice(self.decks))

    def cards(self, where="1"):
        return self.col.db.list(f"select id from cards where {where} order by id")

    def pick(self, where="1"):
        found = self.cards(where)
        return self.rng.choice(found) if found else None

    def changed(self, changes=None):
        """What Anki's hooks tell the add-on after an operation."""
        addon.on_operation(types.SimpleNamespace(deck=True, card=True, config=True), None)

    # ---------------------------------------------------------------- time
    def wait(self, ticks):
        """Time passes: everything else moves into the past."""
        ms = ticks * TICK
        days = (self.passed + ms) // 86_400_000 - self.passed // 86_400_000
        secs = (self.passed + ms) // 1000 - self.passed // 1000  # (rounded each time, they would fall behind)
        self.passed += ms
        db = self.col.db
        db.execute("update revlog set id = -id")
        db.execute("update revlog set id = -id - ?", ms)
        db.execute("update cards set due = due - ? where queue = 1", secs)
        db.execute("update cards set due = due - ? where queue in (2, 3) or (queue < 0 and type = 2)", days)
        db.execute("update cards set odue = odue - ? where odid != 0 and type = 2", days)
        for cid, data in db.all("select id, data from cards where data like '%t7%' or data like '%lrt%'"):
            data = json.loads(data)
            if "lrt" in data:
                data["lrt"] -= secs
            cd = json.loads(data.get("cd") or "{}")
            if "t7" in cd:
                cd["t7"] -= secs
                data["cd"] = json.dumps(cd, separators=(",", ":"))
            db.execute("update cards set data = ? where id = ?", json.dumps(data, separators=(",", ":")), cid)
        snap = addon._upkeep["snapshot"]
        if snap:
            snap.upto -= ms
            snap.recent = {r - ms: x for r, x in snap.recent.items()}
            snap.save(addon._snapshot_path())

    # ---------------------------------------------------------------- actions
    def study(self):
        cid = self.pick("queue in (0, 1, 2, 3)")
        if cid is None:
            return
        col, card = self.col, self.col.get_card(cid)
        states = col._backend.get_scheduling_states(cid)
        states.current.custom_data = card.custom_data
        rating = self.rng.choice([1, 2, 3, 3, 3, 4])
        script = col.get_config("cardStateCustomizer")
        addon.on_question(card)
        node.stdin.write(json.dumps({
            "states": MessageToDict(states, always_print_fields_with_no_presence=True), "script": script,
            "customData": {k: json.loads(card.custom_data or "{}") for k in ("again", "hard", "good", "easy")},
            "ctx": {"deckName": col.decks.name(card.odid or card.did), "seed": str(cid + card.reps)}}) + "\n")
        node.stdin.flush()
        out = json.loads(node.stdout.readline())
        assert "error" not in out, out
        new = SchedulingStates()
        ParseDict(out["states"], new)
        for k in ("again", "hard", "good", "easy"):
            getattr(new, k).custom_data = json.dumps(out["customData"][k], separators=(",", ":"))
        card.start_timer()
        col.sched.answer_card(col.sched.build_answer(card=card, states=new, rating=rating - 1))
        after = col.get_card(cid)
        failed = addon._answers["failed"]
        addon.on_answered(types.SimpleNamespace(web=types.SimpleNamespace(evalWithCallback=lambda *a: None)), after, rating)
        assert addon._answers["failed"] == failed, f"{addon._answers} {after.custom_data}"
        if not addon._answers["off"] and after.type == 2:
            most = ops.settings_for(addon.get_config(), col.decks.name(after.odid or after.did)).max_interval
            assert 1 <= after.ivl <= most, (after.ivl, most)
        self.changed()
        self.wait(self.rng.choice([4, 5, 20, 90, 300, 1500]))
        done["study"] += 1

    def undo(self):
        for _ in range(self.rng.randint(1, 2)):
            if self.col.undo_status().undo:
                self.col.undo()
                addon.on_undo(None)
                self.changed()

    def settings(self, **changes):
        cfg = addon.get_config()
        cfg.update(changes)
        assert ops.validate(cfg) is None, ops.validate(cfg)
        addon.apply_settings(cfg)

    def change_settings(self):
        r = self.rng
        own = [round(x * r.uniform(0.85, 1.15), 4) for x in W]
        own = sys.modules["fsrs7_sync.optimizer"].clip(own)
        what = r.choice(["values", "params", "decks", "off", "resume", "resume", "pause"])
        if what == "values":
            self.settings(retention=round(r.uniform(0.75, 0.97), 3), maxInterval=r.choice([7, 60, 36500]), risingRetention=r.random() < 0.5,
                          fuzz=r.random() < 0.5, fsrsLearningSteps=r.random() < 0.7)
        elif what == "params":
            self.settings(params=own)
        elif what == "decks":
            names = r.sample([self.col.decks.name(d) for d in self.decks], r.randint(0, 3))
            self.settings(onlyListedDecks=r.random() < 0.4, decks=[
                {"deck": n, **({"maxInterval": 30} if r.random() < 0.5 else {}), **({"params": own} if r.random() < 0.3 else {})}
                for n in names])
        elif what == "off":
            self.settings(enabled=False)
        elif what == "pause":
            addon.on_pause()
        else:
            addon.on_resume()

    def rename_deck(self):
        did = self.rng.choice(self.decks[1:])
        name = self.col.decks.name(did)
        parent = name.rpartition("::")[0]
        self.col.decks.rename(did, (parent + "::" if parent else "") + f"D{self.rng.randrange(10 ** 6)}")
        self.changed()

    def card_action(self):
        cid = self.pick()
        what = self.rng.choice(["reset", "due", "suspend", "bury", "restore", "remove", "add", "grade", "grade", "move", "move"])
        sched = self.col.sched
        if what == "reset":
            sched.schedule_cards_as_new([cid])
        elif what == "due" and self.col.get_card(cid).type == 2:
            sched.set_due_date([cid], self.rng.choice(["0", "3", "5-9", "1!"]))
        elif what == "suspend":
            sched.suspend_cards([cid])
        elif what == "bury":
            sched.bury_cards([cid])
        elif what == "restore":
            sched.unsuspend_cards(self.cards("queue = -1"))
            sched.unbury_cards([c for c in self.cards("queue in (-2, -3)")]) if hasattr(sched, "unbury_cards") else None
        elif what == "remove" and len(self.cards()) > 6:
            self.col.remove_notes([self.col.get_card(cid).nid])
        elif what == "move":
            self.col.set_deck([cid], self.rng.choice(self.decks))
        elif what == "add":
            self.add()
        elif what == "grade":  # Anki's Grade Now: the script doesn't run
            self.col._backend.grade_now(card_ids=[cid], rating=self.rng.randrange(4))
            self.changed()
            cfg, card = addon.get_config(), self.col.get_card(cid)
            if addon.is_on() and ops.settings_for(cfg, self.col.decks.name(card.odid or card.did)).covered and ops.card_state(card):
                assert not ops.cards_with_wrong_state(self.col, cfg, [cid]), f"Grade Now counts at once: {card.custom_data}"
                done["graded"] += 1
        self.changed()

    def filtered(self):
        did = self.col.decks.id_for_name("F")
        if did and self.rng.random() < 0.7:
            self.col.sched.empty_filtered_deck(did)
            self.col.decks.remove([did])
        elif not did:
            f = self.col.sched.get_or_create_filtered_deck(0)
            f.name = "F"
            f.config.reschedule = self.rng.random() < 0.6
            del f.config.search_terms[:]
            term = f.config.search_terms.add()
            term.search, term.limit, term.order = "-is:suspended", 4, 1
            self.col.sched.add_or_update_filtered_deck(f)
        self.changed()

    def outside(self):
        """Other tools: wiped customData, edited or deleted log entries."""
        # an answer edited before the add-on ever saw it is just a new answer to it
        addon.run_upkeep()
        what = self.rng.choice(["wipe", "rate", "delete"])
        if what == "wipe":
            for cid in self.rng.sample(self.cards(), 3):
                card = self.col.get_card(cid)
                card.custom_data = ""
                self.col.update_card(card)
            # studied before the next check, a card would start from Anki's own estimate
            return addon.run_upkeep()
        # not a card's last answer: Anki's own card data would still count it
        rows = self.col.db.all("select id, ease from revlog where ease > 0 and id not in (select max(id) "
                               f"from revlog where {ops.ANSWERED} group by cid) order by id")
        if rows:
            row = self.rng.choice(rows)
            if what == "rate":
                self.col.db.execute("update revlog set ease = ? where id = ?", row[1] % 4 + 1, row[0])
            else:
                self.col.db.execute("delete from revlog where id = ?", row[0])
            addon.run_upkeep()

    def upkeep(self):
        addon.run_upkeep(thorough=self.rng.random() < 0.5)

    def restart(self):
        addon.on_profile_open()
        addon.run_upkeep(thorough=True)

    def rebuild(self):
        if addon.get_config()["enabled"]:
            move, keep = self.rng.random() < 0.7, self.rng.random() < 0.5
            within = self.rng.choice([None] + [self.col.decks.name(d) for d in self.decks]) if move else None
            told = ops.effect_of_moves(ops.planned_moves(self.col, addon.get_config()), within, keep)
            addon.rebuild(reschedule=move, keep_manual=keep, within=within)
            if move:
                after = ops.effect_of_moves(ops.planned_moves(self.col, addon.get_config()), within, keep)
                assert after.now == told.after and not after.changed, f"moved as shown before: {told} {after}"
                done["moves as shown"] += 1

    # ---------------------------------------------------------------- what must hold
    def check(self):
        col, cfg = self.col, addon.get_config()
        script = col.get_config("cardStateCustomizer")
        assert ops.strip_block(script) == MINE and (ops.BEGIN in script) == cfg["enabled"], "script as set"
        if cfg["enabled"]:
            assert ops.build_block(cfg) in script, "script and settings agree"
        for rule in cfg["decks"]:
            assert rule["deck"] == col.decks.name(rule["id"]), rule
        self.restart()
        self.compare(cfg)
        if not cfg["enabled"]:
            self.settings(enabled=True)
            self.compare(addon.get_config())
        before = col.db.all("select * from revlog"), col.db.all("select id, type, queue, due, ivl, factor, reps, lapses from cards")
        ops.remove_from_collection(col)
        assert col.get_config("cardStateCustomizer") == MINE and not col.db.scalar("select 1 from cards where data like '%s7%'")
        assert col.db.scalar("select count() from revlog") == len(before[0]), "log untouched"
        assert before == (col.db.all("select * from revlog"), col.db.all("select id, type, queue, due, ivl, factor, reps, lapses from cards"))

    def compare(self, cfg):
        if not cfg["enabled"]:
            return
        for cid in self.cards("type != 0"):
            card = self.col.get_card(cid)
            deck = ops.settings_for(cfg, self.col.decks.name(card.odid or card.did))
            h, found = ops._histories_for(self.col, [cid]).get(cid), ops.card_state(card)
            if h is None or not deck.covered:
                done["no history" if h is None else "not covered"] += 1
                continue
            assert found is not None, f"card {cid} has no state: {h}"
            if not h["complete"]:  # the starting point is an estimate, made differently while studying
                done["incomplete"] += 1
                continue
            want = history.replay(fsrs7, deck.params, h)
            off = max(abs(a - b) / b for a, b in zip(found[0], want))
            assert off < 0.031 or max(abs(a - b) for a, b in zip(found[0], want)) < 0.1, f"card {cid}: {found} instead of {want}\n{h}\nrows {self.col.db.all('select id, ease, ivl, factor, type from revlog where cid = ? order by id', cid)}"
            done["states compared"] += 1
        out = ops.check_collection(self.col)
        assert not (out.problems or out.wrong or out.missing), f"Check my cards: {out}"


ACTIONS = (["study"] * 24 + ["undo"] * 4 + ["change_settings"] * 4 + ["rename_deck"] * 2 + ["card_action"] * 4
           + ["filtered"] * 2 + ["outside"] * 2 + ["upkeep"] * 4 + ["restart", "rebuild"])
problems = []
t0 = time.time()
for seed in range(SEEDS):
    world = World(seed)
    try:
        for _ in range(70):
            action = world.rng.choice(ACTIONS)
            world.log.append(action)
            getattr(world, action)()
        world.log.append("check")
        world.check()
    except Exception as e:  # noqa: BLE001
        problems.append((seed, len(world.log), world.log[-6:], f"{type(e).__name__}: {str(e)[:700]}"))
        if os.environ.get("RAISE"):
            raise
    world.col.close()
for p in problems[:5]:
    print("PROBLEM seed %s after %s actions %s\n  %s" % p)
print(f"{len(problems)} of {SEEDS} runs failed; {dict(done)}; {time.time() - t0:.0f} s")
if problems:
    sys.exit(1)
print("RANDOM USE OK")
