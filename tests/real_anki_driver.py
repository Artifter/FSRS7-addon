"""Driver for tests/test_real_anki.py: runs inside real Anki as an add-on loaded after
FSRS-7 Sync, answers cards in the real reviewer, writes results to $FSRS7_DRIVER_OUT."""
import json, os, sys, time, traceback
from aqt import mw, gui_hooks
from aqt.qt import QTimer

OUT = os.environ["FSRS7_DRIVER_OUT"]
R = {"log": [], "fail": []}
addon = sys.modules["fsrs7_sync"]
ops = addon.ops
fsrs7 = sys.modules["fsrs7_sync.fsrs7"]


def log(*a):
    R["log"].append(" ".join(str(x) for x in a))


def check(cond, msg):
    (R["log"] if cond else R["fail"]).append(("ok: " if cond else "FAIL: ") + msg)


def finish():
    with open(OUT, "w") as f:
        json.dump(R, f, indent=1)
    os._exit(0)


def step(fn, delay):
    def run():
        try:
            fn()
        except Exception:
            R["fail"].append("exception: " + traceback.format_exc())
            finish()
    QTimer.singleShot(delay, run)


ids = {}


def setup():
    from anki.cards import FSRSMemoryState
    col = mw.col
    col.set_config("fsrs", True)
    m = col.models.by_name("Basic")
    n = col.new_note(m); n["Front"] = "new card"; col.add_note(n, 1); ids["new"] = n.cards()[0].id
    n = col.new_note(m); n["Front"] = "new card 2"; col.add_note(n, 1); ids["new2"] = n.cards()[0].id
    n = col.new_note(m); n["Front"] = "review card"; col.add_note(n, 1)
    c = n.cards()[0]
    now = time.time()
    t, ivl = now - 120 * 86400, 0
    for k, gap in enumerate([0, 3, 9, 25, 60]):  # five Good answers over ~3 months
        t += gap * 86400
        last, ivl = ivl, max(1, gap * 2)
        col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",
                       int(t * 1000) + k, c.id, -1, 3, ivl, last, 2500, 6000, 0 if k == 0 else 1)
    days_ago = int((now - t) // 86400)
    c.type, c.queue, c.ivl, c.due = 2, 2, days_ago, col.sched.today  # due today
    c.reps, c.last_review_time = 5, int(t)
    col.update_card(c)
    cms = col.compute_memory_state(c.id)
    c = col.get_card(c.id)
    c.memory_state = FSRSMemoryState(stability=cms.stability, difficulty=cms.difficulty)
    col.update_card(c)
    ids["review"] = c.id
    cfg = dict(ops.DEFAULT_CONFIG, enabled=True)
    ops.install(col, cfg)
    check(ops.installed_in_collection(col), "scheduler installed in the collection's custom scheduling")
    check(ops.card_state(col.get_card(ids["review"])) is None, "review card has no FSRS-7 state yet")
    addon.run_upkeep(thorough=True)  # what happens at startup / after sync
    step(after_upkeep, 3000)


def after_upkeep():
    st = ops.card_state(mw.col.get_card(ids["review"]))
    check(st is not None, f"automatic upkeep gave the review card its FSRS-7 state: {st}")
    ids["review_state_before"] = st
    mw.moveToState("review")
    step(answer_next, 6000)


answers = []


def answer_next():
    r = mw.reviewer
    card = r.card
    if card is None or len(answers) >= 4:
        return step(done, 500)
    before = mw.col.get_card(card.id)
    expected_state = None
    st = ops.card_state(before)
    log(f"reviewer shows card {card.id} type={before.type} queue={before.queue} state={st}")
    log(f"  page url={r.web.page().url().toString()[:80]} states_mutated={getattr(r, '_states_mutated', None)} "
        f"script_len={len(r._state_mutation_js or '')}")
    r.web.evalWithCallback("[document.readyState, typeof anki, typeof (window.anki && anki.mutateNextCardStates)].join(',')",
                           lambda res: log(f"  JS probe: {res}"))
    r._showAnswer()

    def press():
        rating = [3, 3, 1, 3][len(answers)]
        t_answer = time.time()
        r._answerCard(rating)  # saved by a background operation
        step(lambda: verify(card, before, st, rating, t_answer), 2500)

    def verify(card, before, st, rating, t_answer):
        after = mw.col.get_card(card.id)
        cd = json.loads(after.custom_data or "{}")
        answers.append(card.id)
        check("s7" in cd and abs(cd["t7"] - t_answer) < 30,
              f"card {card.id} rated {rating}: the script ran in Anki's reviewer and its customData was saved: {cd}")
        w, dr = ops.DEFAULT_CONFIG["params"], ops.DEFAULT_CONFIG["retention"]
        if "s7" in cd:
            new = (cd["s7"], cd["f7"], cd["d7"])
            if st is None and before.type == 0:
                exp = fsrs7.init_state(w, rating)
            elif st is not None:
                exp = fsrs7.step(w, st[0], (cd["t7"] - st[1]) / 86400, rating)
            else:
                exp = None
            if exp is not None:
                check(all(abs(a - b) <= 2e-3 * max(1, abs(b)) for a, b in zip(new, exp)),
                      f"card {card.id}: state {new} = Python FSRS-7 {tuple(round(x, 4) for x in exp)}")
            ivl = fsrs7.interval(w, new, dr)
            if after.type == 2:
                d = 1.0
                for lo, hi, f in ((2.5, 7, 0.15), (7, 20, 0.1), (20, 1e9, 0.05)):
                    d += f * max(min(ivl, hi) - lo, 0)
                lo_, hi_ = (max(2, round(ivl - d)) - 1, round(ivl + d) + 1) if ivl >= 2.5 else (round(ivl), round(ivl))
                check(lo_ <= after.ivl <= hi_,
                      f"card {card.id}: review interval {after.ivl} d within FSRS-7's {ivl:.2f} d fuzz range [{lo_},{hi_}]")
            elif after.queue == 1:
                secs = after.due - t_answer
                check(abs(secs - max(60, ivl * 86400)) < 120,
                      f"card {card.id}: learning delay {secs:.0f} s = FSRS-7's {ivl * 86400:.0f} s")
        step(answer_next, 1500)

    step(press, 2500)


def done():
    mw.moveToState("deckBrowser")

    def last():
        shown = []
        addon.showInfo = lambda text, **k: shown.append(text)
        addon.show_card_info(mw.col.get_card(ids["review"]))
        check(shown and "Stability (90%)" in shown[0], "FSRS-7 card info opens")
        tools = [a.text() for a in mw.form.menuTools.actions()]
        check(any("FSRS-7" in t for t in tools), f"Tools menu entry present")
        check(len(answers) >= 2, f"answered {len(answers)} cards in the real reviewer")
        optimize()
    step(last, 2000)


def optimize():
    """Tools > FSRS-7 Sync > Optimize parameters, on ~1500 more reviews."""
    import random
    col, rng, w = mw.col, random.Random(1), ops.DEFAULT_CONFIG["params"]
    now, stamp = time.time(), 0
    for i in range(250):
        n = col.new_note(col.models.by_name("Basic")); n["Front"] = f"history {i}"; col.add_note(n, 1)
        c = n.cards()[0]
        t, st, last = now - rng.uniform(100, 400) * 86400, None, None
        for k in range(7):
            r = 3 if st is None else (1 if rng.random() > 0.85 else 3)
            st = fsrs7.init_state(w, r) if st is None else fsrs7.step(w, st, (t - last) / 86400, r)
            stamp += 1
            col.db.execute("insert into revlog values (?,?,?,?,?,?,?,?,?)",
                           int(t * 1000) + stamp % 1000, c.id, -1, r, 1, 1, 2500, 6000, 0 if k == 0 else 1)
            last, t = t, t + max(0.01, fsrs7.interval(w, st, 0.9) * rng.uniform(0.5, 1.5)) * 86400
            if t > now:
                break
        c.type, c.queue, c.ivl, c.due = 2, 2, 5, col.sched.today + 5
        col.update_card(c)
    asked, tips = [], []
    addon.QInputDialog = type("Pick", (), {"getItem": staticmethod(lambda *a, **k: (a[3][0], True))})
    addon.askUser = lambda text, **k: asked.append(text) or True
    addon.showInfo = addon.showWarning = lambda text, **k: asked.append("MESSAGE: " + text)
    addon.tooltip = lambda text, **k: tips.append(text)
    started = time.time()
    addon.on_optimize()

    def wait():
        if not tips and time.time() - started < 60 and not any(a.startswith("MESSAGE") for a in asked):
            return step(wait, 200)
        params = ops.get_config(mw.col)["params"]
        check(asked and asked[0].startswith("New FSRS-7 parameters saved") and params != w,
              f"Optimize ran from the menu in {time.time() - started:.1f} s: {asked[:1]}")
        check(json.dumps(params) in mw.col.get_config("cardStateCustomizer"), "new parameters are in the synced script")
        check(tips and "recomputed for" in tips[-1] and not ops.missing_state_cids(mw.col),
              f"states recomputed with them: {tips[-1:]}")
        finish()
    step(wait, 200)


def on_open():
    step(setup, 1500)


gui_hooks.profile_did_open.append(on_open)
QTimer.singleShot(120000, finish)  # safety net
