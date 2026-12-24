"""The window of "My progress": what FSRS-7 expected today and what was remembered, and
how many cards are known. knowledge.py does the calculations."""
from types import SimpleNamespace

import aqt
from aqt.operations import QueryOp
from aqt.qt import QDialog, QDialogButtonBox, QFont, QGridLayout, QLabel, Qt, QVBoxLayout

from . import knowledge, names
from .charts import Plot, count, fit, line, nice_scale, percent
from .names import cards

FAR, ENOUGH = 0.05, 400  # when to advise optimizing: how far off, on how many answers (the optimizer needs that many)
ROWS = {1: "Today", 7: "Last 7 days", 30: "Last 30 days"}


def today(r, only=False):
    """Today in words. only: FSRS-7 is only used for some decks."""
    n, expected, right, luck = r.answers[1]
    new = f"{r.new:,} new card{'' if r.new == 1 else 's'}"
    if not n and r.unseen:  # e.g. new cards that got a date by hand
        return f"{cards(r.unseen)}{f' and {new}' if r.new else ''} today, but no prediction yet to compare with."
    if not n:
        where = " in the decks FSRS-7 is used for" if only else ""
        return f"No reviews yet today{where}, but {new}." if r.new else f"No reviews yet today{where}."
    text = (f"{n:,} review{'' if n == 1 else 's'} today{f' and {new}' if r.new else ''}. FSRS-7 expected you to "
            f"remember {percent(expected)}, you remembered {percent(right)}. ")
    if percent(expected) == percent(right):
        return text + "Just as expected."
    if abs(right - expected) <= 2 * luck:
        return text + "That fits: a difference like this is normal luck."
    return text + ("Better than expected!" if right > expected else "Less than expected, but one hard day says little.")


def advice(r):
    """What to do if FSRS-7 has been far off for a month."""
    n, expected, right, luck = r.answers[30]
    if n < ENOUGH or abs(right - expected) < max(FAR, 2 * luck):
        return ""
    return (f"In the last 30 days you remembered clearly {'more' if right > expected else 'less'} than FSRS-7 expected. "
            f"If you haven't optimized for a while, “{names.ADAPT}” can narrow that.")


def known(r):
    """How many cards are known, in words."""
    text = f"You would remember about {round(r.known):,} of the {cards(r.cards)} you have studied ({percent(r.known / r.cards)})."
    if 30 in r.days:
        more = round(r.known) - round(r.known_then[r.days.index(30)])
        text += f" That's {abs(more):,} {'more' if more > 0 else 'fewer'} than 30 days ago." if more else " As many as 30 days ago."
    return text


def known_graph(r):
    """None in the first days: there is no line to draw yet."""
    if len(r.days) < 3:
        return None
    top, step = nice_scale(max(r.cards_then + [round(x) for x in r.known_then]))
    ago = [f"{d} day{'' if d == 1 else 's'} ago" for d in r.days[:-1]]
    marks = [d for d in (90, 60, 30, 20, 10, 5) if d <= r.days[0]] if r.days[0] > 5 else r.days[:-1]
    return SimpleNamespace(
        x=[-d for d in r.days], ticks=[(-d, f"{d} days ago" if d > 1 else "yesterday") for d in marks] + [(0, "now")],
        heads=[f"{when} · {cards(n)} studied" for when, n in zip(ago + ["now"], r.cards_then)],
        series=[line("Cards you'd remember", "seven", [round(x) for x in r.known_then]),
                line("Cards you have studied", None, r.cards_then, dashed=True)],
        low=0, high=top, steps=list(range(0, top + 1, step)), form=count, ends=True, sparse=False)


class ProgressDialog(QDialog):
    def __init__(self, parent, cfg):
        super().__init__(parent)
        self.setWindowTitle(names.PROGRESS)
        self.resize(600, 560)
        self.result_, self.closed, self.off, self.only = None, False, not cfg["enabled"], cfg["onlyListedDecks"]
        bold = QFont(self.font())
        bold.setBold(True)
        self.today, self.advice, self.known, self.note = QLabel("Reading your reviews…"), QLabel(), QLabel(), QLabel()
        self.advice.hide()
        for label in (self.today, self.advice, self.known, self.note):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
        heads = [QLabel("Today"), QLabel("What you know right now")]
        for head in heads:
            head.setFont(bold)
        table, self.numbers, right = QGridLayout(), {}, Qt.AlignmentFlag.AlignRight
        table.setColumnStretch(0, 1)
        table.setHorizontalSpacing(24)
        for column, name in enumerate(("Reviews", "FSRS-7 expected", "You remembered"), 1):
            table.addWidget(QLabel(name), 0, column, right)
        for row, (span, name) in enumerate(ROWS.items(), 1):
            table.addWidget(QLabel(name), row, 0)
            self.numbers[span] = [QLabel("–") for _ in range(3)]
            for column, cell in enumerate(self.numbers[span], 1):
                table.addWidget(cell, row, column, right)
        self.plot = Plot()
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        for part in (heads[0], self.today, table, self.advice, heads[1], self.known):
            lay.addLayout(part) if part is table else lay.addWidget(part)
        lay.addWidget(self.plot, 1)
        lay.addWidget(self.note)
        lay.addWidget(box)
        self.setMinimumWidth(max(480, lay.totalMinimumSize().width()))  # more with a large font
        self.finished.connect(lambda _: setattr(self, "closed", True))
        self.calculate(cfg)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        fit(self)

    def calculate(self, cfg):
        def report(done, total):
            if self.closed:
                raise RuntimeError("closed")

        def failed(err):
            if not self.closed:
                self.today.setText(f"This couldn't be calculated: {err}")

        QueryOp(parent=aqt.mw, op=lambda col: knowledge.progress(col, cfg, report),
                success=lambda r: self.closed or self.show_result(r)).failure(failed).run_in_background()

    def show_result(self, r):
        self.result_ = r
        self.today.setText(today(r, self.only))
        for span, cells in self.numbers.items():
            n, expected, right, _ = r.answers[span]
            for cell, text in zip(cells, (count(n), percent(expected), percent(right))):
                cell.setText(text)
        self.advice.setText(advice(r))
        self.advice.setVisible(bool(advice(r)))
        self.known.setText(known(r) if r.cards else "You haven't studied any cards with FSRS-7 yet.")
        graph = known_graph(r) if r.cards else None
        if graph:
            self.plot.show_graph(graph)
        else:
            self.plot.show_message("The graph starts after a few days." if r.cards else "")
        self.note.setText(
            ("FSRS-7 is off, so these are only its estimates. " if self.off else "") + (names.ONLY + " " if self.only else "")
            + "Again means forgotten. Repeats on the same day count too, so the numbers can be lower than your desired "
            "retention. The graph is about the cards you have now and uses FSRS-7's current parameters." + (" It is estimated from a part of them." if r.sampled else ""))
        fit(self)
