"""The comparison tab in Settings: FSRS-6 and FSRS-7 in three graphs. comparison.py
does the calculations. Drawn with QPainter: Anki doesn't ship Qt's chart module."""
import json
import math
from types import SimpleNamespace

import aqt
from aqt.operations import QueryOp
from aqt.qt import (
    QCheckBox, QColor, QComboBox, QFont, QHBoxLayout, QHeaderView, QLabel, QPainter, QPalette, QPen, QPointF,
    QRectF, QStackedWidget, Qt, QTableWidget, QTableWidgetItem, QToolTip, QVBoxLayout, QWidget,
)
from aqt.theme import theme_manager

from . import collection_ops as ops
from . import comparison

# checked for colour blindness and contrast on Anki's light and dark window
COLORS = {"seven": ("#257de0", "#338ced"), "six": ("#f47230", "#e76624")}
SIX, SEVEN, REAL = "FSRS-6", "FSRS-7", "What really happened"
GRAPHS = ["Forgetting a new card", "Your reviews", "Cards due in the next 30 days"]
ANSWERS = ["Again", "Hard", "Good", "Easy"]
MIN_REVIEWS = 10  # fewer in a group say nothing


def percent(x):
    return "–" if x is None else f"{x:.0%}"


def count(x):
    return "–" if x is None else f"{x:,}"


def line(name, color, values):
    return SimpleNamespace(name=name, color=color, values=values, dots=False)


# ---------------------------------------------------------------- what the graphs show

def forgetting_graph(a, rating):
    ticks = [("1 min", 1 / 1440), ("10 min", 10 / 1440), ("1 h", 1 / 24), ("6 h", 0.25), ("1 day", 1), ("3 days", 3),
             ("10 days", 10), ("30 days", 30)]
    place = [math.log(t) for t in a.days]
    nearest = [min(range(len(a.days)), key=lambda i: abs(place[i] - math.log(t))) for _, t in ticks]
    low = math.floor(min(a.six + a.seven + [a.target]) * 10 - 1e-9) / 10
    return SimpleNamespace(
        title=f"How well you remember a new card after answering {ANSWERS[rating - 1]}",
        note="FSRS-6 counts whole days, so for the rest of the first day it assumes that you still remember. FSRS-7 "
             f"uses the exact time. With your parameters for “{a.deck}”.",
        x=place, ticks=[(math.log(t), name) for name, t in ticks],
        heads=[duration(t) for t in a.days], rows=[(name, i) for (name, _), i in zip(ticks, nearest)],
        head="After", series=[line(SEVEN, "seven", a.seven), line(SIX, "six", a.six)], low=low, high=1.0,
        steps=[low + i * 0.1 for i in range(round((1 - low) * 10) + 1)], form=percent,
        target=(a.target, f"your target {a.target:.0%}"), ends=False)


def duration(days):
    minutes = days * 1440
    if minutes < 59.5:
        return f"{max(1, round(minutes))} min"
    return f"{minutes / 60:.0f} h" if minutes < 23.5 * 60 else f"{days:.1f} days" if days < 9.95 else f"{days:.0f} days"


def reviews_graph(r, cfg):
    shown = [b if b[1] >= MIN_REVIEWS else (b[0], b[1], None, None, None) for b in r.buckets]
    used = [i for i, b in enumerate(shown) if b[1] >= MIN_REVIEWS]
    shown = shown[used[0]:used[-1] + 1]
    values = [v for b in shown for v in b[2:] if v is not None]
    low = max(0.0, math.floor(min(values, default=0.5) * 10 - 1e-9) / 10)
    note = "There aren't enough answers after a day or more to say which is closer."
    if r.reviews >= 50:
        gap = r.loss_6 - r.loss_7
        verdict = "both were equally close" if abs(gap) < 0.002 else f"{SEVEN if gap > 0 else SIX} was closer"
        note = (f"On your {r.reviews:,} answers after a day or more, {verdict}: average error {r.loss_7:.3f} with "
                f"FSRS-7 and {r.loss_6:.3f} with FSRS-6 (log loss, lower is better). ")
        default_7 = cfg["params"] == ops.DEFAULT_CONFIG["params"] and not any("params" in d for d in cfg["decks"])
        if r.default_6 > r.cards / 2 and not default_7:
            note += ("Not quite fair: FSRS-6 uses its default parameters, because it wasn't optimized in Deck Options "
                     "for most of these cards.")
        elif default_7 and r.default_6 <= r.cards / 2:
            note += "Not quite fair: FSRS-7 still uses its default parameters. Adapt it to your memory first."
        elif not default_7:
            note += "Both were fitted to your reviews, so this doesn't prove how well they predict new ones."
    return SimpleNamespace(
        title="What was predicted for your reviews, and what really happened", note=note,
        x=list(range(len(shown))), ticks=[(i, b[0]) for i, b in enumerate(shown)],
        heads=[f"{b[0]} after the last answer · {b[1]:,} reviews" for b in shown],
        rows=[(f"{b[0]} ({b[1]:,} reviews)", i) for i, b in enumerate(shown)], head="Time since the last answer",
        series=[line(SEVEN, "seven", [b[4] for b in shown]), line(SIX, "six", [b[3] for b in shown]),
                SimpleNamespace(name=REAL, color=None, values=[b[2] for b in shown], dots=True)],
        low=low, high=1.0, steps=[low + i * 0.1 for i in range(round((1 - low) * 10) + 1)], form=percent,
        target=None, ends=False)


def due_graph(r):
    note = ("If all cards were rescheduled now. FSRS-7 uses the settings in this window, even before you save them; "
            "FSRS-6 uses Deck Options. Each card counts once: new cards and later repeats aren't included.")
    if abs(r.retention_6 - r.retention_7) > 0.001:
        note += (f" The desired retention differs (on average {r.retention_7 * 100:.3g}% with FSRS-7, "
                 f"{r.retention_6 * 100:.3g}% with FSRS-6), which alone changes these numbers.")
    if r.sampled:
        note += " Estimated from a part of your cards."
    top, step = nice_scale(max(r.due_6 + r.due_7))
    return SimpleNamespace(
        title="Cards that will have come due", note=note, x=list(range(31)),
        ticks=[(0, "today")] + [(d, f"{d} days") for d in (5, 10, 15, 20, 25, 30)],
        heads=["today, with overdue cards"] + [f"by day {d}" for d in range(1, 31)],
        rows=[("today, with overdue cards" if d == 0 else f"within {d} day{'s' if d > 1 else ''}", d) for d in range(31)],
        head="Due", series=[line(SEVEN, "seven", r.due_7), line(SIX, "six", r.due_6)], low=0, high=top,
        steps=list(range(0, top + 1, step)), form=count, target=None, ends=True)


def nice_scale(most):
    """(top of the axis, distance of its lines) for counts up to `most`."""
    step = 1
    while True:
        for k in (1, 2, 5):
            if step * k * 5 >= max(most, 1):
                return max(1, math.ceil(max(most, 1) / (step * k))) * step * k, step * k
        step *= 10


# ---------------------------------------------------------------- drawing

class Plot(QWidget):
    LEFT, RIGHT, TOP, BOTTOM = 46, 20, 34, 26

    def __init__(self):
        super().__init__()
        self.graph, self.message, self.at = None, "", None
        self.setMouseTracking(True)
        self.setMinimumHeight(230)

    def show_graph(self, graph):
        self.graph, self.message, self.at = graph, "", None
        self.update()

    def show_message(self, text):
        self.graph, self.message, self.at = None, text, None
        self.update()

    def area(self):
        right = self.RIGHT + (36 if self.graph and self.graph.ends else 0)
        return QRectF(self.LEFT, self.TOP, max(1, self.width() - self.LEFT - right),
                      max(1, self.height() - self.TOP - self.BOTTOM))

    def px(self, x):
        g, a = self.graph, self.area()
        if g.x[-1] == g.x[0]:
            return a.center().x()
        return a.left() + (x - g.x[0]) / (g.x[-1] - g.x[0]) * a.width()

    def py(self, y):
        g, a = self.graph, self.area()
        return a.bottom() - (min(max(y, g.low), g.high) - g.low) / (g.high - g.low) * a.height()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink = self.palette().color(QPalette.ColorRole.WindowText)
        surface = self.palette().color(QPalette.ColorRole.Window)
        soft, grid = QColor(ink), QColor(ink)
        soft.setAlphaF(0.65)
        grid.setAlphaF(0.12)
        small = QFont(self.font())
        small.setPointSizeF(max(7.0, small.pointSizeF() * 0.85))
        p.setFont(small)
        g = self.graph
        if g is None:
            p.setPen(soft)
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.message)
            return
        a, high = self.area(), p.fontMetrics().height()
        for y in g.steps:
            p.setPen(QPen(grid, 1))
            p.drawLine(QPointF(a.left(), self.py(y)), QPointF(a.right(), self.py(y)))
            p.setPen(soft)
            p.drawText(QRectF(0, self.py(y) - high / 2, self.LEFT - 8, high),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, g.form(y))
        end = -1e9
        for x, name in g.ticks:  # leave out what doesn't fit
            wide = p.fontMetrics().horizontalAdvance(name)
            left = min(max(self.px(x) - wide / 2, 0), self.width() - wide)
            if left > end + 8:
                p.drawText(QPointF(left, a.bottom() + high + 4), name)
                end = left + wide
        self.draw_legend(p, ink, surface, high)
        if g.target:
            y = self.py(g.target[0])
            p.setPen(QPen(soft, 1.5, Qt.PenStyle.CustomDashLine))
            pen = p.pen()
            pen.setDashPattern([4, 3])
            p.setPen(pen)
            p.drawLine(QPointF(a.left(), y), QPointF(a.right(), y))
            p.setPen(soft)
            p.drawText(QPointF(a.left() + 4, y - 4 if y - high > a.top() else y + high), g.target[1])
        if self.at is not None:
            p.setPen(QPen(soft, 1))
            p.drawLine(QPointF(self.px(g.x[self.at]), a.top()), QPointF(self.px(g.x[self.at]), a.bottom()))
        for s in reversed(g.series):
            self.draw_series(p, s, ink, surface)
        if g.ends:
            self.draw_ends(p, ink, high)

    def color(self, series, ink):
        return QColor(COLORS[series.color][theme_manager.night_mode]) if series.color else ink

    def draw_series(self, p, s, ink, surface):
        points = [None if v is None else QPointF(self.px(x), self.py(v)) for x, v in zip(self.graph.x, s.values)]
        if not s.dots:
            p.setPen(QPen(self.color(s, ink), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            for a, b in zip(points, points[1:]):
                if a is not None and b is not None:
                    p.drawLine(a, b)
        for i, q in enumerate(points):
            alone = q is not None and not s.dots and (i == 0 or points[i - 1] is None) \
                and (i + 1 == len(points) or points[i + 1] is None)
            if q is not None and (s.dots or alone or i == self.at):
                p.setPen(QPen(surface, 2))
                p.setBrush(self.color(s, ink))
                p.drawEllipse(q, 5, 5)
                p.setBrush(Qt.BrushStyle.NoBrush)

    def draw_legend(self, p, ink, surface, high):
        x = float(self.LEFT)
        for s in self.graph.series:
            y = 10.0
            if s.dots:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self.color(s, ink))
                p.drawEllipse(QPointF(x + 8, y), 4, 4)
                p.setBrush(Qt.BrushStyle.NoBrush)
            else:
                p.setPen(QPen(self.color(s, ink), 2))
                p.drawLine(QPointF(x, y), QPointF(x + 16, y))
            p.setPen(ink)
            p.drawText(QPointF(x + 22, y + p.fontMetrics().ascent() / 2 - 1), s.name)
            x += 22 + p.fontMetrics().horizontalAdvance(s.name) + 18

    def draw_ends(self, p, ink, high):
        g = self.graph
        ends = sorted((self.py(s.values[-1]), g.form(s.values[-1])) for s in g.series)
        if len(ends) == 2 and ends[1][0] - ends[0][0] < high:
            ends = ends[:1] if ends[0][1] == ends[1][1] else []  # too close: the numbers are in the tooltip
        p.setPen(ink)
        for y, text in ends:
            p.drawText(QPointF(self.area().right() + 7, y + p.fontMetrics().ascent() / 2 - 1), text)

    def mouseMoveEvent(self, event):
        g = self.graph
        if g is None:
            return
        x = event.position().x()
        at = min(range(len(g.x)), key=lambda i: abs(self.px(g.x[i]) - x))
        if at != self.at:
            self.at = at
            self.update()
        QToolTip.showText(event.globalPosition().toPoint(), f"{g.heads[at]}<br>" + "<br>".join(
            f"<b>{g.form(s.values[at])}</b> {s.name}" for s in g.series), self)

    def leaveEvent(self, event):
        self.at = None
        self.update()


# ---------------------------------------------------------------- the tab

class ComparisonTab(QWidget):
    """`settings()` returns the settings as they are in the window right now."""

    def __init__(self, settings):
        super().__init__()
        self.settings, self.cfg, self.result, self.run, self.main = settings, None, None, 0, None
        self.graph, self.answer, self.numbers = QComboBox(), QComboBox(), QCheckBox("Show numbers")
        self.graph.addItems(GRAPHS)
        self.answer.addItems([f"Answered {a}" for a in ANSWERS])
        self.answer.setCurrentIndex(2)
        self.title, self.note, self.plot, self.table = QLabel(), QLabel(), Plot(), QTableWidget()
        bold = QFont(self.font())
        bold.setBold(True)
        self.title.setFont(bold)
        for label in (self.title, self.note):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)  # deck names can look like HTML
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.plot)
        self.stack.addWidget(self.table)
        row = QHBoxLayout()
        row.addWidget(self.graph)
        row.addWidget(self.answer)
        row.addStretch()
        row.addWidget(self.numbers)
        lay = QVBoxLayout(self)
        lay.addLayout(row)
        lay.addWidget(self.title)
        lay.addWidget(self.stack, 1)
        lay.addWidget(self.note)
        self.graph.currentIndexChanged.connect(lambda _: self.draw())
        self.answer.currentIndexChanged.connect(lambda _: self.draw())
        self.numbers.toggled.connect(lambda _: self.draw())

    def refresh(self):
        """Called when the tab is opened: the settings may have changed."""
        try:
            cfg = self.settings()
            problem = ops.validate(cfg)
        except ValueError as e:
            cfg, problem = None, str(e)
        if problem:
            self.cfg, self.result = None, None
            self.run += 1
            return self.message(f"Please correct the settings first: {problem}")
        if self.main is None:  # asked once: later the collection may be busy calculating
            self.main = comparison.main_deck(aqt.mw.col)
        if json.dumps(cfg, sort_keys=True) != json.dumps(self.cfg, sort_keys=True):
            self.cfg, self.result = cfg, None
            self.calculate()
        self.draw()

    def calculate(self):
        self.run += 1
        run, cfg = self.run, self.cfg

        def progress(done, total):
            if run != self.run:  # newer settings, or the window was closed
                raise RuntimeError("outdated")

        def finished(result):
            if run == self.run:
                self.result = result
                self.draw()

        def failed(err):
            if run == self.run:
                self.result = str(err) or type(err).__name__
                self.draw()

        QueryOp(parent=aqt.mw, op=lambda col: comparison.on_reviews(col, cfg, progress),
                success=finished).failure(failed).run_in_background()

    def stop(self):
        self.run += 1

    def message(self, text):
        self.title.setText("")
        self.note.setText("")
        self.stack.setCurrentIndex(0)
        self.plot.show_message(text)

    def draw(self):
        which = self.graph.currentIndex()
        self.answer.setVisible(which == 0)
        if self.cfg is None:
            return
        r = self.result
        if which == 0:
            rating = self.answer.currentIndex() + 1
            graph = forgetting_graph(comparison.after_first_answer(self.main, self.cfg, rating), rating)
        elif r is None:
            return self.message("Comparing your reviews…")
        elif isinstance(r, str):
            return self.message(f"The comparison failed: {r}")
        elif not r.cards or (which == 1 and not any(b[1] >= MIN_REVIEWS for b in r.buckets)):
            return self.message("There aren't enough reviews yet.")
        elif which == 1:
            graph = reviews_graph(r, self.cfg)
        else:
            graph = due_graph(r)
        self.title.setText(graph.title)
        self.note.setText(graph.note)
        self.plot.show_graph(graph)
        self.fill_table(graph)
        self.stack.setCurrentIndex(int(self.numbers.isChecked()))

    def fill_table(self, g):
        self.table.setColumnCount(1 + len(g.series))
        self.table.setHorizontalHeaderLabels([g.head] + [s.name for s in g.series])
        self.table.setRowCount(len(g.rows))
        for row, (name, i) in enumerate(g.rows):
            for column, text in enumerate([name] + [g.form(s.values[i]) for s in g.series]):
                self.table.setItem(row, column, QTableWidgetItem(text))
        for column in range(self.table.columnCount()):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents if column else QHeaderView.ResizeMode.Stretch)
