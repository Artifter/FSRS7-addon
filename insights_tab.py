"""The Insights tab in Settings (cards that eat your time, memory of a card, what each retention costs) and the FSRS-7
card info window, which shows the same graph. insights.py does the calculations."""
import html
import json
import time
from types import SimpleNamespace

import aqt
from aqt.operations import QueryOp
from aqt.qt import (
    QComboBox, QDialog, QDialogButtonBox, QFont, QHBoxLayout, QHeaderView, QLabel, QPushButton, QStackedWidget, Qt, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import advisor, insights
from . import collection_ops as ops
from .charts import Plot, duration, fit, from_low, line, percent

VIEWS = ["Cards that eat your time", "Memory of a card", "What each retention costs"]
COLUMNS = ["Card", "Time", "Answers", "Forgotten"]
ADVICE = ["Desired retention", "Time a day", "Reviews a day", "Known in a year", "Each extra card"]
SHARED = "Cards with the shared retention"


def spent(seconds):
    minutes = seconds / 60
    return f"{minutes / 60:.1f} h" if minutes >= 99.95 else f"{minutes:.1f} min"


def costly_title(r):
    n = len(r.cards)
    if not r.total:  # e.g. imported reviews
        return f"You forgot {'this card' if n == 1 else f'these {n} cards'} most often. How long your reviews took wasn't recorded."
    share = r.seconds / r.total
    return (f"{'This card' if n == 1 else f'These {n} cards'} took {'less than 1%' if share < 0.01 else percent(share)} of your time "
            f"in the last {insights.SPAN} days ({spent(r.seconds)} of {spent(r.total)})")


COSTLY_NOTE = (f"Cards you forgot at least twice in the last {insights.SPAN} days, not counting the day you first saw them. "
               "Rewriting a card, splitting it or suspending it often saves more time than repeating it.")


def memory_graph(m):
    heads = []
    for at, (answered, rating) in zip(m.at, m.after):
        when = f"{duration((at - answered) / insights.DAY)} after" if at - answered >= 1 else "Right after"
        ahead = f", {duration((at - m.now) / insights.DAY)} from now" if at > m.now + 1 else ""
        heads.append(f"{when} {rating} on {time.strftime('%Y-%m-%d', time.localtime(answered))}{ahead}")
    return SimpleNamespace(
        x=m.x, ticks=[(i + 0.5, duration(gap / insights.DAY)) for i, gap in enumerate(m.gaps)], heads=heads, now=m.now_x,
        series=[line("Chance to remember", "seven", m.whole), line("Long-term part", "third", m.long),
                line("Short-term part", "six", m.short), line("Desired retention", None, m.wanted, dashed=True)],
        **from_low(m.whole + m.long + m.short), ends=True, sparse=False)


def memory_note(m):
    text = f"The chance that you remember this card now is {percent(m.chance)}. "
    if m.suspended:
        text += "It is suspended. "
    elif m.due <= m.now:
        text += "It is due. "
    else:
        text += f"It is due in {duration((m.due - m.now) / insights.DAY)}, when that is about {percent(m.when_due)}. "
    text += ("FSRS-7 combines a short-term part, which usually fades fast, and a long-term part, which lasts. Each step is one answer. "
             "Below each step is the time until the next answer, not drawn to scale.")
    if m.answers > m.shown:
        text += f" These are the last {m.shown} of {m.answers} answers."
    return text


def minutes(x):
    return f"{x:.1f} min" if x < 9.95 else f"{x:,.0f} min" if x < 99.5 else f"{x / 60:,.1f} h"


def advice_title(r):
    row = next(q for q in r.rows if q.retention == r.now)
    return (f"With {percent(r.now)}, you would spend about {minutes(row.minutes)} a day and know about "
            f"{row.known:,.0f} of {r.cards:,} cards in a year")


def advice_note(r):
    text = f"You spent {minutes(r.lately)} a day on these cards in the last {advisor.LATELY} days. "
    text += "“Each extra card” is the time in a year for one more known card than in the row above. "
    row = next(q for q in r.rows if q.retention == r.now)
    if row.price is not None:
        text += f"Learning new cards instead takes about {minutes(row.price)} for each one you know a year later. "
    text += (f"New cards: {r.coming:,}, at your pace of the last {advisor.PACE} days. " if r.coming else "No new cards are counted. ")
    return text + ("This is an estimate from your answer times. It assumes that FSRS-7 knows your memory, that you review "
                   "every day and that you move your cards to the new dates.")


def _label(bold=False):
    label = QLabel()
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)  # cards can contain what looks like HTML
    if bold:
        font = QFont(label.font())
        font.setBold(True)
        label.setFont(font)
    return label


class InsightsTab(QWidget):
    """`settings()` returns the settings as they are in the window right now; `browse(cards)`
    opens cards in the browser."""

    def __init__(self, settings, browse):
        super().__init__()
        self.settings, self.result, self.run = settings, None, 0
        self.cfg, self.advice, self.asked = None, {}, 0  # advice: {deck or None: result, or None while calculating}
        self.view, self.card = QComboBox(), QComboBox()
        self.view.addItems(VIEWS)
        self.card.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.card.setMinimumContentsLength(12)  # long texts would widen the window
        self.title, self.note = _label(bold=True), _label()
        self.plot, self.table, self.stack = Plot(), QTableWidget(0, len(COLUMNS)), QStackedWidget()
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setTabKeyNavigation(False)
        self.table.setWordWrap(False)
        for column in range(len(COLUMNS)):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents if column else QHeaderView.ResizeMode.Stretch)
        self.stack.addWidget(self.plot)
        self.stack.addWidget(self.table)
        self.group, self.levels = QComboBox(), QTableWidget(0, len(ADVICE))
        self.group.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.group.setMinimumContentsLength(12)
        self.levels.setHorizontalHeaderLabels(ADVICE)
        self.levels.verticalHeader().setVisible(False)
        self.levels.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.levels.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.levels.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for column in range(len(ADVICE)):
            self.levels.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents if column else QHeaderView.ResizeMode.Stretch)
        self.stack.addWidget(self.levels)
        self.open, self.look = QPushButton(), QPushButton("Show its memory")
        for button in (self.open, self.look):
            button.setAutoDefault(False)
        self.open.clicked.connect(lambda _=False: browse(self.chosen()))
        self.look.clicked.connect(lambda _=False: self.show_memory(self.chosen()[0]))
        self.table.cellDoubleClicked.connect(lambda *_: self.show_memory(self.chosen()[0]))
        self.table.itemSelectionChanged.connect(self.selected)
        top, below = QHBoxLayout(), QHBoxLayout()
        top.addWidget(self.view)
        top.addWidget(self.card, 1)
        top.addWidget(self.group, 1)
        top.addStretch()
        below.addWidget(self.open)
        below.addWidget(self.look)
        below.addStretch()
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.title)
        lay.addWidget(self.stack, 1)
        lay.addLayout(below)
        lay.addWidget(self.note)
        self.view.currentIndexChanged.connect(lambda _: self.draw())
        self.card.currentIndexChanged.connect(lambda _: self.draw())
        self.group.currentIndexChanged.connect(lambda _: self.draw())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        fit(self)

    def refresh(self):
        """Called when the tab is opened."""
        if self.result is None:
            self.calculate()
        self.draw()

    def calculate(self):
        self.run += 1
        run = self.run

        def finished(result):
            if run == self.run:
                self.result = result
                if not isinstance(result, str):
                    self.fill(*result)
                self.draw()

        QueryOp(parent=aqt.mw, op=lambda col: (insights.costly(col), insights.recent(col)), success=finished).failure(
            lambda err: finished(str(err) or type(err).__name__)).run_in_background()

    def stop(self):
        self.run += 1
        self.asked += 1

    def advise(self, group):
        """Calculate what each retention costs for one group of cards."""
        self.asked += 1
        asked, cfg = self.asked, self.cfg
        self.advice = {k: r for k, r in self.advice.items() if r is not None}  # what was unfinished stops
        self.advice[group] = None

        def progress(done, total):
            if asked != self.asked:  # other settings or cards, or the window was closed
                raise RuntimeError("outdated")

        def finished(result):
            if asked == self.asked:
                self.advice[group] = result
                self.draw()

        def failed(err):
            finished(str(err) or type(err).__name__)

        def play(data):
            if asked == self.asked:  # without the collection, so that Anki can go on meanwhile
                QueryOp(parent=aqt.mw, op=lambda _: advisor.play(data, progress) or "few", success=finished).failure(
                    failed).without_collection().run_in_background()

        QueryOp(parent=aqt.mw, op=lambda col: advisor.read(col, cfg, group), success=play).failure(failed).run_in_background()

    def fill(self, costly, recent):
        self.table.setRowCount(len(costly.cards))
        for row, r in enumerate(costly.cards):
            for column, text in enumerate((r.text, spent(r.seconds), f"{r.answers:,}", f"{r.forgotten:,} times")):
                item = QTableWidgetItem(text)
                item.setToolTip(f"<p>{html.escape(r.text)}</p><p>{html.escape(r.deck)}</p>")  # as HTML it wraps
                if column:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, column, item)
        self.card.blockSignals(True)
        for cid, text in recent:
            self.card.addItem(text, cid)
        self.card.blockSignals(False)

    def chosen(self):
        """The cards the buttons are about: the selected ones, or all in the list."""
        if self.view.currentIndex() == 1:
            return [self.card.currentData()]
        cards = [r.id for r in self.result[0].cards]
        return [cards[i] for i in sorted({q.row() for q in self.table.selectedIndexes()})] or cards

    def show_memory(self, cid):
        if self.card.findData(cid) < 0:
            self.card.addItem(next(r.text for r in self.result[0].cards if r.id == cid), cid)
        self.card.blockSignals(True)
        self.card.setCurrentIndex(self.card.findData(cid))
        self.card.blockSignals(False)
        self.view.setCurrentIndex(1)

    def selected(self):
        rows = len({q.row() for q in self.table.selectedIndexes()})
        self.look.setEnabled(rows == 1)
        self.open.setText("Open it in the browser" if rows == 1 or self.view.currentIndex() == 1 or self.table.rowCount() == 1 else
                          f"Open these {rows} in the browser" if rows else "Open all in the browser")

    def message(self, text):
        self.stack.setCurrentIndex(0)
        self.plot.show_message(text)
        self.open.hide()
        self.look.hide()

    def draw(self):
        which = self.view.currentIndex()
        self.card.setVisible(which == 1)
        self.group.setVisible(False)
        self.title.setText("")
        self.note.setText("")
        self.title.setVisible(which != 1)
        self.selected()
        if which == 2:
            self.draw_advice()
        elif self.result is None:
            self.message("Reading your reviews…")
        elif isinstance(self.result, str):
            self.message(f"This couldn't be calculated: {self.result}")
        elif which == 0:
            self.draw_costly(self.result[0])
        else:
            self.draw_memory()
        fit(self)

    def draw_costly(self, r):
        if not r.cards:
            return self.message(f"No card stands out: in the last {insights.SPAN} days you forgot none of them twice, "
                                "not counting the day you first saw it.")
        self.title.setText(costly_title(r))
        self.note.setText(COSTLY_NOTE)
        self.stack.setCurrentIndex(1)
        self.open.show()
        self.look.show()

    def valid_settings(self):
        """The settings in the window; None, with a message, if they have a mistake."""
        try:
            cfg = self.settings()
            problem = ops.validate(cfg)
        except ValueError as e:
            problem = str(e)
        if problem:
            return self.message(f"Please correct the settings first: {problem}")
        return cfg

    def draw_advice(self):
        cfg = self.valid_settings()
        if cfg is None:
            return
        if json.dumps(cfg, sort_keys=True) != json.dumps(self.cfg, sort_keys=True):
            self.cfg, self.advice = cfg, {}
            chosen, groups = self.group.currentData(), advisor.groups(cfg)
            self.group.blockSignals(True)
            self.group.clear()
            for deck in groups:
                self.group.addItem(deck or SHARED, deck)
            self.group.setCurrentIndex(groups.index(chosen) if chosen in groups else 0)
            self.group.blockSignals(False)
        self.group.setVisible(self.group.count() > 1)
        group = self.group.currentData()
        if group not in self.advice:
            self.advise(group)
        r = self.advice[group]
        if r is None:
            return self.message("Playing through a year with your cards… This can take half a minute.")
        if r == "few":
            return self.message("There aren't enough reviews of these cards in the last year to know what they cost: "
                                f"{advisor.PASSED} remembered and {advisor.FORGOTTEN} forgotten ones are needed.")
        if isinstance(r, str):
            return self.message(f"This couldn't be calculated: {r}")
        self.levels.setRowCount(len(r.rows))
        for i, row in enumerate(r.rows):
            now = row.retention == r.now
            for column, text in enumerate((percent(row.retention) + (" (now)" if now else ""), minutes(row.minutes), f"{row.reviews:,.0f}",
                                           f"{row.known:,.0f} ({percent(row.known / r.cards)})", "–" if row.extra is None else minutes(row.extra))):
                item = QTableWidgetItem(text)
                font = QFont(self.font())
                font.setBold(now)
                item.setFont(font)
                if column:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.levels.setItem(i, column, item)
        self.title.setText(advice_title(r))
        self.note.setText(advice_note(r))
        self.stack.setCurrentIndex(2)
        self.open.hide()
        self.look.hide()

    def draw_memory(self):
        if self.card.count() == 0:
            return self.message("You haven't answered any cards yet.")
        cfg = self.valid_settings()
        if cfg is None:
            return
        m = insights.memory(aqt.mw.col, self.card.currentData(), cfg)
        if m is None:
            return self.message("There are no answers to show for this card.")
        self.stack.setCurrentIndex(0)
        self.plot.show_graph(memory_graph(m))
        self.note.setText(memory_note(m))
        self.open.show()
        self.look.hide()


class CardInfo(QDialog):
    """FSRS-7 card info: the numbers, and the memory of the card."""

    def __init__(self, parent, text, m):
        super().__init__(parent)
        self.setWindowTitle("FSRS-7 card info")
        self.resize(620, 560)
        self.setMinimumWidth(420)
        self.text, self.plot, self.note = QLabel(text), Plot(), _label()
        self.text.setTextFormat(Qt.TextFormat.RichText)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.plot.show_graph(memory_graph(m))
        self.note.setText(memory_note(m))
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.text)
        lay.addWidget(self.plot, 1)
        lay.addWidget(self.note)
        lay.addWidget(box)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        fit(self)
