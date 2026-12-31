"""Driver for tests/test_helper_real.py: runs inside real Anki as an add-on loaded after FSRS Helper and
FSRS-7 Sync. It uses every function of FSRS Helper and writes what each did to $OUT. $MODE:
alone (without FSRS-7 Sync), off (FSRS-7 Sync there, but not switched on), on, nofsrs (Anki's FSRS off), sync."""
import json
import os
import re
import sys
import time
import traceback

from aqt.webview import AnkiWebPage
from aqt import gui_hooks, mw
from aqt.qt import QMenu, QTimer

MODE, OUT = os.environ["MODE"], os.environ["OUT"]
R = {"steps": [], "errors": []}
said = []  # what Helper showed since the last step
busy = [0]
HELPER = "759844606"


def finish():
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(R, f)
    os._exit(0)


sys.excepthook = lambda *e: R["errors"].append("".join(traceback.format_exception(*e))[-3000:])
QTimer.singleShot(85000, lambda: (R["errors"].append(f"too slow; done: {[s['name'] for s in R['steps']]}, now: {doing}, {mw.state}, busy {busy[0]} {mw.progress.busy()}"), finish()))
doing = []  # in the review screen
# These tests leave the review screen right after an answer. That can cut off a request of Anki's page,
# which then says so in a message that would wait for a click (with or without any add-on).
alert = AnkiWebPage.javaScriptAlert
AnkiWebPage.javaScriptAlert = lambda self, frame, text: None if text == "TypeError: Failed to fetch" else alert(self, frame, text)


def module(name=""):
    return sys.modules[HELPER + ("." + name if name else "")]


def ours(name=""):
    return sys.modules.get("908962359" + ("." + name if name else ""))


def note(kind, answer=None):
    def show(text="", *a, **k):
        text = re.sub(r"<[^>]*>", " ", str(text))
        said.append([kind, re.sub(r"\d+\.\d+(?= ?s(\.|ec|$))", "N", " ".join(text.split()))])
        return answer
    return show


def prepare():
    """Helper's questions are answered, its messages noted."""
    for name, mod in list(sys.modules.items()):
        if name.split(".")[0] == HELPER and mod is not None:
            for fn, kind, answer in (("tooltip", "tooltip", None), ("askUser", "ask", True), ("showInfo", "info", None),
                                     ("showWarning", "warning", None), ("openLink", "link", None)):
                if hasattr(mod, fn):
                    setattr(mod, fn, note(kind, answer))
            if hasattr(mod, "getText"):
                mod.getText = lambda text, default="", **k: (note("text")(text), ("6", 1))[1]
    brk = module("schedule.schedule_break")

    class Numbers:
        @staticmethod
        def getInt(*a, value, **k):
            return value, True
    brk.QInputDialog = Numbers

    class Box:
        StandardButton = brk.QMessageBox.StandardButton

        @staticmethod
        def question(*a):
            return Box.StandardButton.Yes
    brk.QMessageBox = Box
    original = mw.taskman.run_in_background

    def run_in_background(task, on_done=None, *a, **k):
        busy[0] += 1

        def done(future):
            busy[0] -= 1
            if on_done:
                on_done(future)
            elif future.exception():
                raise future.exception()
        return original(task, done, *a, **k)
    mw.taskman.run_in_background = run_in_background


def cards():
    """What Helper reads and writes, for every card."""
    out = {}
    for cid, did, typ, queue, due, ivl, data in mw.col.db.all("select id, did, type, queue, due, ivl, data from cards"):
        d = json.loads(data or "{}")
        cd = json.loads(d.pop("cd", "{}") or "{}")
        out[cid] = [did, typ, queue, due, ivl, d, cd]
    return out


def fsrs7_intervals():
    ops = ours("collection_ops")
    if MODE not in ("on", "sync") or not ops:
        return {}
    return {cid: ops.card_fsrs7_interval(mw.col, mw.col.get_card(cid)) for cid in mw.col.find_cards("is:review")}


def when_idle(then, quiet=0):
    """`then` once no work is running or about to start."""
    if busy[0] or mw.progress.busy():
        quiet = 0
    if quiet >= 3:
        return guarded(then)
    QTimer.singleShot(60, lambda: when_idle(then, quiet + 1))


def guarded(fn):
    try:
        fn()
    except Exception:
        R["errors"].append(traceback.format_exc())
        finish()


def ask_page(js, then):
    """The review screen's answer. Asked again if it got lost because the page was just being replaced."""
    got = []

    def answer(x):
        if not got:
            got.append(x)
            guarded(lambda: then(x))

    def ask():
        if not got:
            mw.reviewer.web.evalWithCallback(js, answer)
            QTimer.singleShot(2000, ask)
    ask()


def run_steps(steps, then):
    if not steps:
        return guarded(then)
    (name, fn), rest = steps[0], steps[1:]
    said.clear()

    def after():
        R["steps"].append({"name": name, "said": said[:], "cards": cards(), "fsrs7": fsrs7_intervals(), "undo": mw.col.undo_status().undo,
                           "log": mw.col.db.scalar("select count() from revlog"), "extra": extra.pop(name, None)})
        run_steps(rest, then)
    guarded(fn)
    when_idle(after)


extra = {}


def tools_menu():
    menu = [a.menu() for a in mw.form.menuTools.actions() if a.menu() and "FSRS Helper" in a.text()]
    assert len(menu) == 1, "one FSRS Helper menu"
    return menu[0]


def all_actions(menu, path=()):
    for a in menu.actions():
        if a.menu():
            yield from all_actions(a.menu(), path + (a.text(),))
        elif a.text():
            yield " > ".join(path + (a.text(),)), a


def t(key):
    return module("i18n").t(key, count=7) if key == "reschedule-recent-cards" else module("i18n").t(key)


def tools(key):
    """An entry of Helper's menu, by the name of its text in Helper's language files."""
    name = t(key)
    found = [a for n, a in all_actions(tools_menu()) if n.split(" > ")[-1] == name]
    assert len(found) == 1, (name, len(found), [n for n, _ in all_actions(tools_menu())])
    return found[0].trigger


def gear(key):
    """The same for the menu of a deck."""
    def go():
        name = t(key)
        m = QMenu()
        gui_hooks.deck_browser_will_show_options_menu(m, mw.col.decks.id("Second"))
        [a] = [a for n, a in all_actions(m) if n.split(" > ")[-1] == name]
        a.trigger()
    return go


def tick(key, on=True):
    def go():
        name = t(key)
        [a] = [a for n, a in all_actions(tools_menu()) if n == name]
        if a.isChecked() != on:
            a.trigger()
        assert a.isChecked() == on
    return go


def specific_date():
    tools("apply-easy-days-specific")()
    w = mw.EasySpecificDateManagerWidget
    assert w.isVisible()
    w.addEventFunc()
    w.apply_easy_day_for_specific_date()
    w.close()


def remedy():
    tools("remedy")()
    w = mw.date_range_widget
    assert w.isVisible()
    w.end_date_edit.setDateTime(w.end_date_edit.dateTime().addDays(1))
    w.remedy_hard_misuse()


def upkeep():
    if MODE == "on":
        ours().run_upkeep(thorough=True)


def browser():
    """Helper's column, and its entry for the selected cards."""
    import aqt
    busy[0] += 1  # until it's closed
    b = aqt.dialogs.open("Browser", mw)

    def later(fn):
        QTimer.singleShot(400, lambda: guarded(fn))

    def look():
        model = b.table._model
        at = model.active_column_index("target_retrievability")
        extra["browser column"] = [model.get_row(model.index(i, 0)).cells[at].text for i in range(min(5, model.len_rows()))]
        b.table.select_all()
        later(choose)

    def choose():
        [a] = [a for a in b.form.menu_Cards.actions() if a.text() == t("reschedule-browser-action")]
        a.trigger()
        later(close)

    def close():
        if busy[0] > 1 or mw.progress.busy():
            return later(close)
        b.closeWithCallback(lambda: later(closed))

    def closed():
        busy[0] -= 1
    later(lambda: (b.search_for("deck:Second is:review"), later(lambda: (b.table._on_column_toggled(True, "target_retrievability"), later(look)))))


def stats():
    from anki.stats import CollectionStats
    s = CollectionStats(mw.col)
    s.wholeCollection = True
    extra["statistics"] = len(s.todayStats())
    text = " ".join(re.sub(r"<[^>]*>", " ", s.todayStats()).split())
    assert "Retention" in text and "Step" in text, text[:300]


def answers():
    """[(card, rating)] for the reviewer: new cards and due ones."""
    new = mw.col.find_cards("deck:Default is:new", order="c.id")
    due = mw.col.find_cards("deck:Default is:due is:review", order="c.id")
    return [(new[0], 3), (new[2], 1), (new[4], 4), (due[0], 3), (due[2], 1), (due[4], 2)]


def review(then):
    todo = answers()
    mw.col.decks.select(1)
    R["reviewed"] = []

    def one():
        if not todo:
            mw.moveToState("deckBrowser")
            return when_idle(then)
        cid, rating = todo.pop(0)
        doing[:] = [len(todo), "open"]
        r = mw.reviewer
        # Anki decides which card comes next: hide the others for a moment
        others = [c for c in mw.col.find_cards("deck:Default") if c != cid]
        mw.col.sched.bury_cards(others, manual=True)
        QTimer.singleShot(500, lambda: guarded(lambda: mw.moveToState("review")))

        def shown(n=0):
            """Once the card is on the screen; nobody can answer it before."""
            def ready(there):
                doing[1:] = ["waiting for the card", n, there, r._states_mutated, r.card and r.card.id == cid]
                if there and r._states_mutated:
                    assert r.card.id == cid, (r.card.id, cid)
                    r._showAnswer()
                    return look()
                assert n < 200, "the card isn't shown"
                QTimer.singleShot(100, lambda: guarded(lambda: shown(n + 1)))
            ask_page("(document.getElementById('qa') || {innerText: ''}).innerText.trim() !== ''", ready)

        def look(n=0):
            js = """(() => { const box = e => { if (!e) return null; const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom, e.textContent.trim()]; };
                    return JSON.stringify([box(document.getElementById('FSRS_status')), box(document.getElementById('fsrs7-sync-label'))]); })()"""

            def seen(x):
                doing[1:] = ["waiting for the displays", n, x]
                if json.loads(x)[0] or n > 60:
                    return press(json.loads(x))
                QTimer.singleShot(100, lambda: guarded(lambda: look(n + 1)))
            ask_page(js, seen)

        def press(boxes):
            doing[1:] = ["answered"]
            said.clear()
            r._answerCard(rating)
            when_idle(lambda: noted(boxes))

        def noted(boxes):
            mw.moveToState("deckBrowser")
            mw.col.sched.unbury_cards(others)
            R["reviewed"].append({"rating": rating, "boxes": boxes, "card": cards()[cid], "said": said[:],
                                  "log": mw.col.db.first("select ease, type from revlog where cid = ? order by id desc", cid),
                                  "fsrs7": fsrs7_intervals().get(cid), "before": before})
            one()
        before = cards()[cid]
        QTimer.singleShot(1000, lambda: guarded(shown))
    one()


def start():
    col = mw.col
    prepare()
    R["addons"] = {a: mw.addonManager.addon_meta(a).enabled for a in mw.addonManager.allAddons()}
    R["menu"] = [n for n, _ in all_actions(tools_menu())]
    if MODE == "on":
        ops = ours("collection_ops")
        ops.save_settings(col, dict(ops.DEFAULT_CONFIG))
        ours().remember_settings()
        ours().run_upkeep(thorough=True)
        R["connected"] = hasattr(module("schedule.reschedule").FSRS.fuzzed_next_interval, "_fsrs7_sync_original")
    if MODE == "nofsrs":
        return when_idle(lambda: run_steps([(n, tools(n)) for n in EVERY], finish))
    when_idle(functions)


EVERY = ["postpone-all-decks", "advance-all-decks", "flatten-all-decks", "schedule-break-menu",
         "reschedule-all-cards", "reschedule-recent-cards", "apply-easy-days-now", "disperse-all-siblings"]


def functions():
    run_steps([
        (EVERY[0], tools(EVERY[0])), ("undo postpone", mw.undo),
        (EVERY[0] + " again", tools(EVERY[0])), (EVERY[1], tools(EVERY[1])), (EVERY[2], tools(EVERY[2])), (EVERY[3], tools(EVERY[3])),
        (EVERY[4], tools(EVERY[4])), ("undo reschedule", mw.undo), (EVERY[4] + " again", tools(EVERY[4])),
        (EVERY[5], tools(EVERY[5])), (EVERY[6], tools(EVERY[6])), ("specific date", specific_date), (EVERY[7], tools(EVERY[7])),
        ("deck: postpone", gear("postpone-cards")), ("deck: advance", gear("advance-cards")), ("deck: reschedule", gear("reschedule-all-cards")),
        ("also dates set by hand", tick("reschedule-set-due-date")), ("reschedule those too", tools(EVERY[4])),
        ("disperse after reschedule", tick("disperse-after-reschedule")), ("reschedule and disperse", tools(EVERY[4])),
        ("browser column", browser), ("steps", tick("show-steps-stats")), ("statistics", stats),
        ("clear custom data", tools("clear-custom-data-title")), ("upkeep", upkeep), ("redundant entries", tools("delete-redundant-revlog")),
        ("remedy", remedy), ("upkeep after remedy", upkeep), ("undo remedy", tools("undo")), ("upkeep after undoing it", upkeep), (EVERY[4] + " at last", tools(EVERY[4])),
        ("display memory state", tick("display-memory-state")), ("disperse in reviews", tick("auto-disperse-when-review")),
    ], lambda: review(finish))


# ------------------------------------------------------------------ sync: both add-ons work after it
syncs = []
if MODE == "sync":
    gui_hooks.sync_did_finish.append(lambda: syncs.append(time.time()))


def wait_for_syncs(n=0):
    """Until nothing has happened for a while."""
    if n < 100 and (not syncs or time.time() - syncs[-1] < 6 or busy[0] or mw.progress.busy()):
        return QTimer.singleShot(300, lambda: wait_for_syncs(n + 1))
    R["syncs"], R["said"] = len(syncs), said[:]
    R["cards"], R["fsrs7"] = cards(), fsrs7_intervals()
    finish()


if MODE == "sync":
    gui_hooks.main_window_did_init.append(lambda: guarded(lambda: (prepare(), wait_for_syncs())))
else:
    gui_hooks.main_window_did_init.append(lambda: QTimer.singleShot(2500, lambda: guarded(start)))
