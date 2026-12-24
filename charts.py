"""The comparison tab in Settings: FSRS-6 and FSRS-7 in three graphs. comparison.py
does the calculations. Drawn with QPainter: Anki doesn't ship Qt's chart module."""
import json
import math
from types import SimpleNamespace

import aqt
from aqt.operations import QueryOp
from aqt.qt import (
    QCheckBox, QColor, QComboBox, QFont, QFontMetricsF, QHBoxLayout, QHeaderView, QLabel, QPainter, QPalette, QPen, QPointF,
    QPolygonF, QRectF, QStackedWidget, Qt, QTableWidget, QTableWidgetItem, QToolTip, QVBoxLayout, QWidget,
)
from aqt.theme import theme_manager

from . import collection_ops as ops
from . import comparison

# checked for colour blindness and contrast on Anki's light and dark window
COLORS = {"seven": ("#257de0", "#338ced"), "six": ("#f47230", "#e76624"), "third": ("#00b894", "#00a888")}
SIX, SEVEN, REAL = "FSRS-6", "FSRS-7", "What you really remembered"
GRAPHS = ["How much you remember", "How reliable the predictions are", "Cards due in the next 30 days"]
KINDS = ["All reviews", "After Again", "After Hard", "After Good", "After Easy", "New cards, first review"]
TIMES = [("10 s", 10 / 86400), ("1 min", 1 / 1440), ("10 min", 10 / 1440), ("1 h", 1 / 24), ("6 h", 0.25), ("1 day", 1),
         ("3 days", 3), ("10 days", 10), ("30 days", 30), ("90 days", 90), ("1 year", 365), ("3 years", 1095), ("10 years", 3650)]


def percent(x):
    return "–" if x is None else f"{x:.0%}"


def count(x):
    return "–" if x is None else f"{x:,}"


def line(name, color, values, dashed=False):
    return SimpleNamespace(name=name, color=color, values=values, dots=None, dashed=dashed)


def sizes(counts):
    """Radius of dots: bigger with more answers."""
    return [3.5 + 3.5 * math.sqrt(n / max(counts)) for n in counts]


def from_low(values):
    """A percent axis up to 100% with room for all values."""
    low = max(0.0, math.floor(min(values) * 10 - 1e-9) / 10)
    return dict(low=low, high=1.0, steps=[low + i * 0.1 for i in range(round((1 - low) * 10) + 1)], form=percent)


# ---------------------------------------------------------------- what the graphs show

def time_axis(days):
    ticks = [(math.log(t), name) for name, t in TIMES if days[0] * 0.8 <= t <= days[-1] * 1.25]
    return dict(x=[math.log(t) for t in days], ticks=ticks)


def forgetting_graph(r, kind):
    """What was remembered after how long and what was predicted, over all decks."""
    groups = r.times[kind]
    if len(groups) < 2:
        return expected_graph(r, kind)
    n = sum(g[1] for g in groups)

    def off(groups):
        return [f"{sum(g[1] * abs(g[k] - g[2]) for g in groups) / sum(g[1] for g in groups) * 100:.1f}" for k in (4, 3)]

    later = [g for g in groups if g[0] >= 1]
    note = f"The closer a line is to the dots, the better; bigger dots stand for more answers. On {n:,} answers {where(r)}, "
    if len(later) == len(groups):
        note += "FSRS-7 was {} and FSRS-6 {} percentage points off on average. ".format(*off(groups))
    else:
        note += "FSRS-7 was {} and FSRS-6 {} percentage points off on average".format(*off(groups))
        note += "; after a day or more, {} and {}".format(*off(later)) if later else ""
        note += ". FSRS-6 counts whole days, so on the same day it always expects 100%. "
    return SimpleNamespace(
        title="How much you remember, by the time since the last answer" if kind == comparison.ALL else
        "How much you remember of new cards at their first review" if kind == comparison.FIRST else
        f"How much you remember after answering {KINDS[kind][6:]}", note=note + fairness(r), **time_axis([g[0] for g in groups]),
        heads=[f"{duration(g[0])} after the last answer · {g[1]:,} answers" for g in groups],
        rows=[(f"about {duration(g[0])} ({g[1]:,} answers)", i) for i, g in enumerate(groups)], head="Time since the last answer",
        series=[line(SEVEN, "seven", [g[4] for g in groups]), line(SIX, "six", [g[3] for g in groups]),
                SimpleNamespace(name=REAL, color=None, values=[g[2] for g in groups], dots=sizes([g[1] for g in groups]), dashed=False)],
        **from_low([v for g in groups for v in g[2:]]), ends=False, sparse=False)


def expected_graph(r, kind):
    """Without enough answers: what both versions expect of a new card."""
    rating = kind if 1 <= kind <= 4 else 3
    e = r.expected[rating - 1]
    nearest = [(name, min(range(len(e.days)), key=lambda i: abs(math.log(e.days[i] / t)))) for name, t in TIMES if e.days[0] <= t * 1.01 and t <= 30]
    return SimpleNamespace(
        title=f"How well you should remember a new card after answering {KINDS[rating][6:]}",
        note="Your answers of this kind are still too few, or too close together in time, to show what you really "
             "remember. So this is only what both versions expect, on average over all your decks. FSRS-6 counts whole days, so on the same day it always "
             "expects 100%.", **time_axis(e.days), heads=[f"{duration(t)} after the answer" for t in e.days],
        rows=nearest, head="Time since the answer", series=[line(SEVEN, "seven", e.seven), line(SIX, "six", e.six)],
        **from_low(e.six + e.seven), ends=False, sparse=False)


def where(r):
    return f"in {r.decks:,} decks" if r.decks > 1 else "in one deck"


def duration(days):
    minutes = days * 1440
    if minutes < 0.95:
        return f"{max(1, round(minutes * 60))} s"
    if minutes < 59.5:
        return f"{round(minutes)} min"
    if days >= 730:
        return f"{days / 365:.1f} years"
    return f"{minutes / 60:.0f} h" if minutes < 23.5 * 60 else f"{days:.1f} days" if days < 9.95 else f"{days:.0f} days"


def fairness(r):
    default_6, default_7 = r.default_6 > r.cards / 2, r.default_7 > r.cards / 2
    if default_6 and not default_7:
        return ("Not quite fair: FSRS-6 uses its default parameters, because it wasn't optimized in Deck Options "
                "for most of these cards.")
    if default_7 and not default_6:
        return "Not quite fair: FSRS-7 still uses its default parameters. Adapt it to your memory first."
    return "" if default_7 else "Both were fitted to your reviews, so this doesn't prove how well they predict new ones."


def said_graph(r):
    """How often answers with a certain prediction were right. None without enough answers."""
    if not r.said_6 or not r.said_7 or len(r.said_6 + r.said_7) < 4:
        return None
    points = sorted([(x, SEVEN, n, y) for x, n, y in r.said_7] + [(x, SIX, n, y) for x, n, y in r.said_6])
    x, wide = [q[0] for q in points], points[-1][0] - points[0][0]
    step = next((k for k in (10, 5, 2) if wide * 100 >= 2.5 * k), 1)
    gap = r.loss_6 - r.loss_7
    verdict = "both were equally close" if abs(gap) < 0.002 else f"{SEVEN if gap > 0 else SIX} was closer"
    return SimpleNamespace(
        title="When it says 90%, do you remember 90%?",
        note="From left to right: what was predicted; upwards: how much you remembered. The closer to the dashed line, the "
             f"better. On {r.reviews:,} answers after a day or more {where(r)}, {verdict}: average error {r.loss_7:.3f} with "
             f"FSRS-7 and {r.loss_6:.3f} with FSRS-6 (log loss, lower is better). " + fairness(r),
        x=x, ticks=[(k / 100, f"{k}%") for k in range(0, 101, step) if x[0] - 0.005 <= k / 100 <= x[-1] + 0.005],
        heads=[f"{name} predicted {q:.0%} for {n:,} answers" for q, name, n, _ in points],
        rows=[(f"{name} predicted {q:.0%} ({n:,} answers)", i) for i, (q, name, n, _) in enumerate(points)], head="Predicted",
        series=[line(who, color, [y if name == who else None for _, name, _, y in points])
                for who, color in ((SEVEN, "seven"), (SIX, "six"))] + [line("Perfect", None, x, dashed=True)],
        **from_low(x + [q[3] for q in points]), ends=False, sparse=True)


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
        steps=list(range(0, top + 1, step)), form=count, ends=True, sparse=False)


def nice_scale(most):
    """(top of the axis, distance of its lines) for counts up to `most`."""
    step = 1
    while True:
        for k in (1, 2, 5):
            if step * k * 5 >= max(most, 1):
                return max(1, math.ceil(max(most, 1) / (step * k))) * step * k, step * k
        step *= 10


def fit(widget):
    """Qt doesn't leave enough height for text that wraps: ask for it."""
    widget.setMinimumHeight(max(0, widget.layout().totalHeightForWidth(max(widget.width(), widget.minimumWidth()))))


# ---------------------------------------------------------------- drawing

class Plot(QWidget):
    LEFT, RIGHT = 46, 20

    def __init__(self):
        super().__init__()
        self.graph, self.message, self.at = None, "", None
        self.place = None  # see area
        self.setMouseTracking(True)
        self.setMinimumHeight(230)

    def show_graph(self, graph):
        self.graph, self.message, self.at, self.place = graph, "", None, None
        self.update()

    def show_message(self, text):
        self.graph, self.message, self.at = None, text, None
        self.update()

    def small(self):
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() * 0.85))
        return font

    def left(self):
        """Room for the numbers of the axis, also long ones like 200,000."""
        wide = QFontMetricsF(self.small()).horizontalAdvance
        return max(self.LEFT, max((wide(self.graph.form(y)) for y in self.graph.steps), default=0) + 10)

    def margins(self):
        """Room above for the legend and below for the axis, also with a large font."""
        high = QFontMetricsF(self.small()).height()
        more = self.legend()[-1][2] if self.graph else 0  # lines of the legend
        return max(34, high + 18) + more * high, max(26, high + 10)

    def area(self):
        """Where the lines go. Asked for every point, so it's calculated once for a graph, size and font."""
        now = id(self.graph), self.width(), self.height(), self.font().key()
        if self.place is None or self.place[0] != now:
            self.place = now, self.measure()
        return self.place[1]

    def measure(self):
        g, right, (top, bottom) = self.graph, self.RIGHT, self.margins()
        if g.ends:
            wide = QFontMetricsF(self.small()).horizontalAdvance
            right += max(36, max(wide(g.form(s.values[-1])) for s in g.series) - 9)
        return QRectF(self.left(), top, max(1, self.width() - self.left() - right), max(1, self.height() - top - bottom))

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
        p.setLayoutDirection(Qt.LayoutDirection.LeftToRight)  # the texts are English in every language
        ink = self.palette().color(QPalette.ColorRole.WindowText)
        surface = self.palette().color(QPalette.ColorRole.Window)
        soft, grid = QColor(ink), QColor(ink)
        soft.setAlphaF(0.65)
        grid.setAlphaF(0.12)
        p.setFont(self.small())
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
            p.drawText(QRectF(0, self.py(y) - high / 2, a.left() - 8, high),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, g.form(y))
        end = -1e9
        for x, name in g.ticks:  # leave out what doesn't fit
            wide = p.fontMetrics().horizontalAdvance(name)
            left = min(max(self.px(x) - wide / 2, 0), self.width() - wide)
            if left > end + 8:
                p.drawText(QPointF(left, a.bottom() + high + 4), name)
                end = left + wide
        self.draw_legend(p, ink, surface, high)
        if getattr(g, "now", None) is not None:
            wide = p.fontMetrics().horizontalAdvance("now")
            p.setPen(QPen(soft, 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(self.px(g.now), a.top()), QPointF(self.px(g.now), a.bottom()))
            p.setPen(soft)
            left = self.px(g.now) + 4
            p.drawText(QPointF(left if left + wide <= a.right() else left - wide - 8, a.bottom() - 5), "now")
        if self.at is not None:
            p.setPen(QPen(soft, 1))
            p.drawLine(QPointF(self.px(g.x[self.at]), a.top()), QPointF(self.px(g.x[self.at]), a.bottom()))
        for s in reversed(g.series):
            self.draw_series(p, s, ink, surface)
        if g.ends:
            self.draw_ends(p, ink, high)

    def color(self, series, ink):
        return QColor(COLORS[series.color][theme_manager.night_mode]) if series.color else ink

    def pen(self, series, ink):
        pen = QPen(self.color(series, ink), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        if series.dashed:
            pen.setDashPattern([2, 3])
        return pen

    def draw_series(self, p, s, ink, surface):
        points = [None if v is None else QPointF(self.px(x), self.py(v)) for x, v in zip(self.graph.x, s.values)]
        if s.dots is None:
            p.setPen(self.pen(s, ink))
            p.drawPolyline(QPolygonF([q for q in points if q is not None]))  # in one go, for even dashes
        marks = self.graph.sparse and not s.dashed or len(points) == 1  # every value is a point of its own
        for i, q in enumerate(points):
            if q is not None and (s.dots or marks or i == self.at and not s.dashed):
                size = s.dots[i] if s.dots else 4 if marks and i != self.at else 5
                p.setPen(QPen(surface, 1.5))
                p.setBrush(self.color(s, ink))
                p.drawEllipse(q, size, size)
                p.setBrush(Qt.BrushStyle.NoBrush)

    def legend(self):
        """(series, x, line) for the names above the graph; what doesn't fit goes on another line."""
        wide, start, line, out = QFontMetricsF(self.small()).horizontalAdvance, self.left(), 0, []
        x = start
        for s in self.graph.series:
            if x > start and x + 22 + wide(s.name) > self.width():
                x, line = start, line + 1
            out.append((s, x, line))
            x += 40 + wide(s.name)
        return out

    def draw_legend(self, p, ink, surface, high):
        for s, x, line in self.legend():
            y = max(10.0, high / 2 + 2) + line * high
            if s.dots:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self.color(s, ink))
                p.drawEllipse(QPointF(x + 8, y), 4, 4)
                p.setBrush(Qt.BrushStyle.NoBrush)
            else:
                p.setPen(self.pen(s, ink))
                p.drawLine(QPointF(x, y), QPointF(x + 16, y))
            p.setPen(ink)
            p.drawText(QPointF(x + 22, y + p.fontMetrics().ascent() / 2 - 1), s.name)

    def draw_ends(self, p, ink, high):
        g = self.graph
        ends = sorted((self.py(s.values[-1]), g.form(s.values[-1])) for s in g.series)
        if len(ends) == 2 and ends[1][0] - ends[0][0] < high:
            ends = ends[:1] if ends[0][1] == ends[1][1] else []  # too close: the numbers are in the tooltip
        if len(g.series) > 2:  # the first ones matter most
            ends = []
            for s in g.series:
                y = self.py(s.values[-1])
                if all(abs(y - other) >= high for other, _ in ends):
                    ends.append((y, g.form(s.values[-1])))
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
            f"<b>{g.form(s.values[at])}</b> {REAL if g.sparse else s.name}" for s in g.series
            if s.values[at] is not None and not s.dashed), self)

    def leaveEvent(self, event):
        self.at = None
        self.update()


# ---------------------------------------------------------------- the tab

class ComparisonTab(QWidget):
    """`settings()` returns the settings as they are in the window right now."""

    def __init__(self, settings):
        super().__init__()
        self.settings, self.cfg, self.result, self.run = settings, None, None, 0
        self.graph, self.kind, self.numbers = QComboBox(), QComboBox(), QCheckBox("Show numbers")
        self.graph.addItems(GRAPHS)
        self.kind.addItems(KINDS)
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
        row.addWidget(self.kind)
        row.addStretch()
        row.addWidget(self.numbers)
        lay = QVBoxLayout(self)
        lay.addLayout(row)
        lay.addWidget(self.title)
        lay.addWidget(self.stack, 1)
        lay.addWidget(self.note)
        self.graph.currentIndexChanged.connect(lambda _: self.draw())
        self.kind.currentIndexChanged.connect(lambda _: self.draw())
        self.numbers.toggled.connect(lambda _: self.draw())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        fit(self)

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
        self.kind.setVisible(which == 0)
        if self.cfg is None:
            return
        r = self.result
        if r is None:
            return self.message("Comparing your reviews…")
        if isinstance(r, str):
            return self.message(f"The comparison failed: {r}")
        graph = (forgetting_graph(r, self.kind.currentIndex()) if which == 0 else said_graph(r)
                 if which == 1 else due_graph(r) if r.cards else None)
        if graph is None:
            return self.message("There aren't enough reviews yet.")
        self.title.setText(graph.title)
        self.note.setText(graph.note)
        self.plot.show_graph(graph)
        self.fill_table(graph)
        self.stack.setCurrentIndex(int(self.numbers.isChecked()))
        fit(self)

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
