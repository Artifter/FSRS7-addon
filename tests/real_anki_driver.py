"""Driver for tests/test_real_anki.py: runs inside real Anki as an add-on loaded after
FSRS-7 Sync, answers cards in the real reviewer, writes results to $FSRS7_DRIVER_OUT."""
import json, os, sys, time, traceback
from aqt import mw, gui_hooks
from aqt.qt import QApplication, QTabWidget, QTimer

OUT = os.environ["FSRS7_DRIVER_OUT"]
R = {"log": [], "fail": []}
addon = sys.modules["fsrs7_sync"]
ops = addon.ops
balance = addon.balance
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
    cfg = dict(ops.DEFAULT_CONFIG, enabled=True, showDetails=True)
    ops.save_settings(col, cfg)
    # what the script was told about the days, read by code after it
    col.set_config(ops.SCRIPT_KEY, col.get_config(ops.SCRIPT_KEY) + "\nwindow.probe = [String(ctx.seed), window.fsrs7Load];")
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


def label_for(card):
    """What the card's label must say: the numbers of FSRS-7 card info."""
    info = ops.card_fsrs7_info(mw.col, card)
    if info is None:
        return "FSRS-7 ✓\nNew card"
    two = [addon.short_time(info[k]) for k in ("long", "short")]
    return f"FSRS-7 ✓\nD: {round((info['difficulty'] - 1) / 9 * 100)}%  L: {two[0]}  S: {two[1]}"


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
    want = label_for(before) + ",true,fixed"
    label = "(e => e ? [e.textContent, e.parentNode === document.body, getComputedStyle(e).position].join() : '')(document.getElementById('fsrs7-sync-label'))"
    r.web.evalWithCallback(label, lambda x: check(x == want, f"the label on the question: {x!r}"))
    green = "[...document.querySelectorAll('#fsrs7-sync-label span')].filter(e => getComputedStyle(e).color === 'rgb(46, 157, 79)').map(e => e.textContent).join()"
    ours = ops.dated_by_fsrs7(before)
    r.web.evalWithCallback(green, lambda x: check(x == ("✓" if ours else ""), f"FSRS-7 chose its date: {ours}, green: {x!r}"))
    load = balance.for_script(mw.col, before, r.get_scheduling_context().seed)
    r.web.evalWithCallback("window.probe", lambda x: check(
        x and x[0] == x[1]["seed"] and x[1] == load, f"the script knows how many cards are due: {str(x)[:90]}"))
    if os.environ.get("SHOTS"):
        mw.grab().save(os.path.join(os.environ["SHOTS"], f"question{len(answers)}.png"))
    r._showAnswer()

    def press():
        r.web.evalWithCallback(label, lambda x: check(x == want, f"the label on the answer: {x!r}"))
        if os.environ.get("SHOTS"):
            mw.grab().save(os.path.join(os.environ["SHOTS"], f"answer{len(answers)}.png"))
        step(rate, 300)

    def rate():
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
        check(addon._answers["status"].startswith("Last answer: FSRS-7 ✓"), f"status: {addon._answers['status']}")
        step(answer_next, 1500)

    step(press, 2500)


def done():
    mw.moveToState("deckBrowser")

    def last():
        def look():
            d = QApplication.activeModalWidget()
            check("Stability (90%)" in d.text.text() and d.plot.graph is not None and "chance that you remember" in d.note.text(), "FSRS-7 card info opens")
            check(not d.grab().isNull() and d.note.height() >= d.note.heightForWidth(d.note.width()), "its text has room")
            d.reject()
        step(look, 800)  # the window waits for the user
        addon.show_card_info(mw.col.get_card(ids["review"]))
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
    addon.pick = lambda *a, **k: (a[3][0], True)
    addon.askUser = lambda text, **k: asked.append(text) or True
    addon.showInfo = lambda text, **k: asked.append(text)
    addon.showWarning = lambda text, **k: asked.append("MESSAGE: " + text)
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
        check(tips and "updated the FSRS-7 state" in tips[-1] and not ops.missing_state_cids(mw.col),
              f"states recomputed with them: {tips[-1:]}")
        undo()
    step(wait, 200)


def study(front, rating, then):
    """Add a new card, answer it in the reviewer, call then(card id)."""
    n = mw.col.new_note(mw.col.models.by_name("Basic")); n["Front"] = front; mw.col.add_note(n, 1)
    cid = n.cards()[0].id
    others = [c for c in mw.col.find_cards("is:new or is:due or is:learn") if c != cid]
    if others:
        mw.col.sched.bury_cards(others)
    mw.moveToState("deckBrowser")
    step(lambda: mw.moveToState("review"), 1500)  # let the page load

    def answer():
        check(mw.reviewer.card is not None and mw.reviewer.card.id == cid, f"{front}: shown")
        mw.reviewer.web.evalWithCallback("(document.getElementById('fsrs7-sync-label') || {}).textContent", lambda x: check(
            x == ("FSRS-7 ✗ Anki’s own interval" if front == "broken script" else "FSRS-7 ✓\nNew card"), f"{front}: the label: {x!r}"))
        if os.environ.get("SHOTS"):
            mw.grab().save(os.path.join(os.environ["SHOTS"], f"{front}.png"))
        mw.reviewer._showAnswer()
        step(lambda: (mw.reviewer._answerCard(rating), step(lambda: then(cid), 1500)), 1000)
    step(answer, 5000)


def undo():
    """Study a card, let the upkeep see it, undo it: nothing is repaired, undo stays."""
    tips = []
    addon.tooltip = lambda text, **k: tips.append(text)

    def answered(cid):
        mw.moveToState("deckBrowser")
        addon.run_upkeep()
        step(lambda: take_back(cid), 1000)

    def take_back(cid):
        before = dict(mw.col.db.all("select id, mod from cards where id != ?", cid))
        check(mw.col.undo_status().undo == "Answer Card", f"undo offers the answer: {mw.col.undo_status().undo}")
        mw.undo()
        step(lambda: (addon.run_upkeep(), step(lambda: verify(cid, before), 1000)), 1000)

    def verify(cid, before):
        after = dict(mw.col.db.all("select id, mod from cards where id != ?", cid))
        check(not mw.col.db.scalar("select count() from revlog where cid = ?", cid) and before == after and not tips
              and mw.col.undo_status().redo == "Answer Card",
              f"undoing an answer repairs nothing and keeps undo/redo: {tips} {mw.col.undo_status().redo}")
        while_reviewing()
    study("undo me", 3, answered)


def while_reviewing():
    """Switching off and on while the review screen is open counts for the card on it. Then Anki's Grade Now, for which
    the script doesn't run."""
    from aqt.operations.scheduling import grade_now

    addon.askUser = lambda *a, **k: True
    n = mw.col.new_note(mw.col.models.by_name("Basic")); n["Front"] = "switched"; mw.col.add_note(n, 1)
    cid = n.cards()[0].id
    others = [c for c in mw.col.find_cards("is:new or is:due or is:learn") if c != cid]
    if others:
        mw.col.sched.bury_cards(others)
    mw.moveToState("deckBrowser")
    label = "(document.getElementById('fsrs7-sync-label') || {}).textContent || ''"

    def seen(want, then):
        def look(x):
            check(mw.state == "review" and mw.reviewer.card.id == cid and bool(x) == want, f"FSRS-7 on: {want}, label: {x!r}")
            then()
        mw.reviewer.web.evalWithCallback(label, look)

    def off():
        addon.on_pause()
        step(lambda: seen(False, on), 2000)

    def on():
        addon.on_resume()
        step(lambda: seen(True, answer), 2000)

    def answer():
        mw.reviewer._showAnswer()
        step(lambda: (mw.reviewer._answerCard(4), step(answered, 1500)), 800)

    def answered():
        card = mw.col.get_card(cid)
        check(ops.card_state(card) is not None and card.type == 2 and "FSRS-7 ✓" in addon._answers["status"], f"scheduled by FSRS-7: {card.ivl}")
        ids["switched"] = card.custom_data
        grade_now(parent=mw, card_ids=[cid], ease=1).run_in_background()
        step(graded, 1500)

    def graded():
        card = mw.col.get_card(cid)
        state = ops.card_state(card)
        check(mw.col.db.scalar("select count() from revlog where cid = ?", cid) == 2 and card.custom_data != ids["switched"]
              and not ops.cards_with_wrong_state(mw.col, addon.get_config(), [cid]), f"Grade Now counts at once: {state}")
        name = mw.col.undo_status().undo
        mw.undo()
        step(lambda: undone(name), 1000)

    def undone(name):
        check(mw.col.db.scalar("select count() from revlog where cid = ?", cid) == 1 and mw.col.get_card(cid).custom_data == ids["switched"],
              f"and is undone together with it ({name})")
        mw.moveToState("deckBrowser")
        come_back()

    def come_back():
        """The only card comes straight back after Again: its question is shown once (it can play sound)."""
        n = mw.col.new_note(mw.col.models.by_name("Basic")); n["Front"] = "only card"; mw.col.add_note(n, 1)
        ahead, shown = mw.col.get_config("collapseTime"), []
        mw.col.set_config("collapseTime", 86400)
        gui_hooks.reviewer_did_show_question.append(lambda card: shown.append(card.id))

        def again():
            shown.clear()
            mw.reviewer._showAnswer()
            step(lambda: (mw.reviewer._answerCard(1), step(back, 1500)), 700)

        def back():
            check(shown == [n.cards()[0].id] and ops.card_state(n.cards()[0]) is not None, f"back after Again, shown once: {shown}")
            mw.col.set_config("collapseTime", ahead)
            mw.moveToState("deckBrowser")
            optimize_in_settings()
        step(lambda: (mw.moveToState("review"), step(again, 2500)), 500)
    step(lambda: (mw.moveToState("review"), step(lambda: seen(True, off), 3000)), 1500)


def optimize_in_settings():
    """Settings › Optimizer in the real app: in the background, into the window, stopped by closing it."""
    before = mw.col.mod, addon.get_config()

    def window(**change):
        d = addon.SettingsDialog(mw, dict(addon.get_config(), params=ops.DEFAULT_CONFIG["params"], **change),
                                 [x.name for x in mw.col.decks.all_names_and_ids()])
        d.show()
        d.optimize.button.click()
        return d, d.optimize

    d, panel = window()

    def done():
        check(not panel.running and "Press Save" in panel.status.text() and d.value()["params"] != ops.DEFAULT_CONFIG["params"]
              and d.save.isEnabled(), f"optimized in the settings window: {panel.status.text()}")
        d.reject()
        d2, panel2 = window(retention=0.8)
        d2.reject()
        d2.deleteLater()

        def closed():
            check(not panel2.running and (mw.col.mod, addon.get_config()) == before, "closing it stops that, nothing is saved")
            compare()
        step(closed, 1500)

    def wait(n=0):
        step(done if not panel.running or n > 100 else lambda: wait(n + 1), 200)
    wait()


def compare():
    """The comparison in Settings calculates in the background and draws; closing the window stops it."""
    cards = sys.modules["fsrs7_sync.comparison"]
    calculate, stopped = cards.on_reviews, []
    before = mw.col.mod, mw.col.undo_status().last_step

    def open_tab():
        d = addon.SettingsDialog(mw, addon.get_config(), [x.name for x in mw.col.decks.all_names_and_ids()])
        d.show()
        tab = d.comparison
        d.findChild(QTabWidget).setCurrentWidget(tab)
        return d, tab

    def slowly(col, cfg, progress):
        time.sleep(1)
        try:
            progress(0, 1)
        except RuntimeError:
            stopped.append(True)
            raise
        return calculate(col, cfg, progress)

    d, tab = open_tab()

    def drawn():
        check(not isinstance(tab.result, (str, type(None))) and tab.result.cards > 0, f"compared in the background: {tab.result}")
        for i in range(3):
            tab.graph.setCurrentIndex(i)
            check(not tab.plot.grab().isNull() and (tab.plot.graph or tab.plot.message), f"graph {i} is drawn")
        tab.graph.setCurrentIndex(0)
        for kind in range(tab.kind.count()):
            tab.kind.setCurrentIndex(kind)
            check(tab.plot.graph and tab.title.text() and not tab.plot.grab().isNull(), f"kind of answers {kind} is drawn")
        d.reject()
        cards.on_reviews = slowly
        d2, tab2 = open_tab()
        d2.reject()
        d2.deleteLater()

        def closed():
            cards.on_reviews = calculate
            check(stopped == [True] and tab2.result is None, "closing the window stops the calculation")
            check((mw.col.mod, mw.col.undo_status().last_step) == before, "comparing changes nothing")
            main_screen()
        step(closed, 2500)
    step(drawn, 2000)


def main_screen():
    """Cards that come back later today, on Anki's main screen; and without it."""
    col, state = mw.col, mw.col.db.all("select id, queue, type, due from cards where id in (select id from cards order by id desc limit 3)")
    now = time.time()
    for i, (cid, *_) in enumerate(state):
        col.db.execute("update cards set queue = 1, type = 3, due = ? where id = ?", int(now + 60 * (i + 1)), cid)
    today = now + 180 < col.sched.day_cutoff  # not in the last minutes of Anki's day
    find = "(document.getElementById('fsrs7-coming-back') || {innerText: ''}).innerText + '|' + document.querySelectorAll('tr.deck').length"

    def shown(text):
        said, decks = text.split("|")
        check((" back " in said or " back:" in said or "come back today" in said) == today and int(decks) > 0, f"on the main screen: {text!r}")
        addon.apply_settings(dict(addon.get_config(), showComingBack=False))
        step(lambda: mw.deckBrowser.web.evalWithCallback(find, hidden), 1500)

    def hidden(text):
        check(text.startswith("|") and not text.endswith("|0"), f"switched off in Settings: {text!r}")
        addon.apply_settings(dict(addon.get_config(), showComingBack=True))
        for cid, queue, kind, due in state:
            col.db.execute("update cards set queue = ?, type = ?, due = ? where id = ?", queue, kind, due, cid)
        step(insights, 1000)
    mw.moveToState("deckBrowser")
    step(lambda: mw.deckBrowser.web.evalWithCallback(find, shown), 2000)


def insights():
    """The Insights tab, from the menu: two cards open in Anki's real browser."""
    from aqt import dialogs
    added = []  # two cards forgotten twice this month, only for this test
    for i, cid in enumerate(mw.col.db.list("select cid from revlog group by cid having min(id) < ? limit 2", int((time.time() - 40 * 86400) * 1000))):
        for days in (3, 8):
            added.append(int((time.time() - days * 86400) * 1000) + i)
            mw.col.db.execute("insert into revlog values (?,?,-1,1,1,1,2500,30000,1)", added[-1], cid)
    before = mw.col.mod, addon.get_config()
    menu = next(a.menu() for a in mw.form.menuTools.actions() if a.text() == "FSRS-7 Sync")
    wanted = []

    def look():
        d = QApplication.activeModalWidget()
        d.findChild(QTabWidget).setCurrentWidget(d.insights)
        step(lambda: use(d, d.insights), 1500)

    def use(d, tab):
        check(isinstance(tab.result, tuple) and tab.table.rowCount() == len(tab.result[0].cards) > 1, f"calculated in the background: {tab.result}"[:200])
        tab.show_memory(tab.result[0].cards[0].id)
        check(tab.plot.graph is not None and tab.view.currentIndex() == 1 and not tab.plot.grab().isNull(), "the memory of the first one")
        tab.view.setCurrentIndex(0)
        wanted.extend(tab.chosen())
        tab.open.click()
        step(browser, 2500)

    def browser():
        b = dialogs._dialogs["Browser"][1]
        check(b is not None and b.isVisible() and QApplication.activeModalWidget() is None, "Settings closed and the browser opened")
        found = list(b.table._model._items) if b else []
        check(sorted(found) == sorted(wanted) and len(found) > 1, f"it shows these cards: {len(found)} of {len(wanted)}")
        check((mw.col.mod, addon.get_config()) == before, "nothing was changed")
        b.close()
        for rid in added:
            mw.col.db.execute("delete from revlog where id = ?", rid)
        step(progress_window, 1000)
    step(look, 1500)  # the window waits for the user
    next(a for a in menu.actions() if a.text() == "Settings…").trigger()


def progress_window():
    """My progress, opened from the menu: today's real answers and what is known."""
    before = mw.col.mod, mw.col.undo_status().last_step
    menu = next(a.menu() for a in mw.form.menuTools.actions() if a.text() == "FSRS-7 Sync")
    entry = next(a for a in menu.actions() if a.text() == "My progress…")

    def look():
        d = QApplication.activeModalWidget()
        r = d.result_
        given = mw.col.db.scalar("select count() from revlog where ease > 0 and id > ?", (mw.col.sched.day_cutoff - 86400) * 1000)
        check(r and r.answers[1][0] + r.new == given > 3, f"today's answers: {r and r.answers[1]} and {r and r.new} new of {given}: {d.today.text()}")
        cards = mw.col.db.list("select id from cards where type != 0")
        recall = sum(ops.card_fsrs7_info(mw.col, mw.col.get_card(c))["retrievability"] for c in cards)
        check(r.cards == len(cards) and abs(r.known - recall) < 0.02, f"known: {r.known} of {r.cards}, one by one {recall}")
        check(d.plot.graph is not None and d.today.height() >= d.today.heightForWidth(d.today.width()), "graph and text have room")
        if os.environ.get("SHOTS"):
            d.grab().save(os.path.join(os.environ["SHOTS"], "progress.png"))
        d.reject()
        step(lambda: (check((mw.col.mod, mw.col.undo_status().last_step) == before, "looking changes nothing"), move_window()), 500)
    step(look, 2000)  # the window waits for the user
    entry.trigger()


def move_window():
    """"Move my cards": the window shows the effect, and that is what happens."""
    said, state = [], mw.col.mod
    addon.showInfo = lambda text, **k: said.append(text)
    d = addon.RescheduleDialog(mw, addon.get_config(), addon.SYNC_FIRST)
    d.show()
    due = lambda: mw.col.db.scalar("select count() from cards where type = 2 and queue != -1 and due <= ?", mw.col.sched.today)

    def ready():
        check(d.go.isEnabled() and d.deck.count() > 1 and mw.col.mod == state, f"the effect is shown: {d.summary.text()}")
        now, after = (int(c.text().replace(",", "")) for c in d.numbers[0])
        check(now == due() and d.height() >= d.layout().totalHeightForWidth(d.width()), f"due now {now} {due()}, the text has room")
        d.deck.setCurrentIndex(1)
        deck, keep = d.choice()
        after = int(d.numbers[0][1].text().replace(",", ""))
        d.accept()
        addon.rebuild(reschedule=True, keep_manual=keep, within=deck)

        def moved():
            check(said and f"overdue: {after:,} (before: {now:,})" in said[0] and due() == after, f"as shown before: {after} {due()} {said}")
            mw.undo()
            step(lambda: (check(due() == now, "undone"), broken()), 1500)
        step(moved, 2500)
    step(ready, 2000)


def broken():
    """The status line reports a script that really fails in the web view."""
    script = mw.col.get_config("cardStateCustomizer")
    start = script.index('"params": ['); end = script.index("]", start) + 1
    mw.col.set_config("cardStateCustomizer", script[:start] + '"params": null' + script[end:])
    tips = []
    addon.tooltip = lambda text, **k: tips.append(text)

    def verify(cid):
        status = addon._answers["status"]
        check("script error" in status and "damaged parameters" in status and any("didn't schedule" in t for t in tips),
              f"a failing script is reported: {status} {tips}")
        check(mw.col.get_card(cid).type in (1, 2), "and Anki scheduled the card itself")
        mw.col.set_config("cardStateCustomizer", script)
        finish()
    study("broken script", 3, verify)


def on_open():
    step(setup, 1500)


gui_hooks.profile_did_open.append(on_open)
QTimer.singleShot(120000, finish)  # safety net
