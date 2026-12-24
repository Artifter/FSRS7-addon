"""The window of "Move my cards to FSRS-7 dates": which cards, and what it would do to
the coming days before anything is changed."""
import time

import aqt
from aqt.operations import QueryOp
from aqt.qt import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFont, QGridLayout, QHBoxLayout, QLabel, Qt, QVBoxLayout,
)

from . import collection_ops as ops
from . import names
from .charts import fit
from .pick import narrow

ALL = "All decks"
ROWS = ["Due today, with overdue cards", "Due within 7 days", "Due within 30 days"]  # as ops.HORIZONS


def _text(text=""):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


class RescheduleDialog(QDialog):
    def __init__(self, parent, cfg, sync_first, first=False):
        super().__init__(parent)
        self.setWindowTitle(names.MOVE)
        self.moves, self.closed, self.first = None, False, first  # first: FSRS-7 was never switched on
        self.deck = QComboBox()
        self.deck.addItem(ALL)
        self.deck.setEnabled(False)
        narrow(self.deck)
        self.keep_manual = QCheckBox("Keep dates I set by hand (Set due date)")
        self.summary = _text("Calculating what would change…")

        bold = QFont(self.font())
        bold.setBold(True)
        table, self.numbers = QGridLayout(), []
        table.setColumnStretch(0, 1)
        table.setHorizontalSpacing(24)
        right = Qt.AlignmentFlag.AlignRight
        for column, head in ((1, "Now"), (2, "After")):
            table.addWidget(QLabel(head), 0, column, right)
        for row, name in enumerate(ROWS, 1):
            cells = [QLabel(name), QLabel("–"), QLabel("–")]
            for column, cell in enumerate(cells):
                table.addWidget(cell, row, column, right if column else Qt.AlignmentFlag.AlignLeft)
                if row == 1:
                    cell.setFont(bold)
            self.numbers.append(cells[1:])

        choose = QHBoxLayout()
        choose.addWidget(QLabel("Move the cards in:"))
        choose.addWidget(self.deck, 1)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.go = box.button(QDialogButtonBox.StandardButton.Ok)
        self.go.setText("Move cards")
        self.go.setEnabled(False)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(_text("Every review card gets the date FSRS-7 would have chosen at its last answer. New, learning "
                            "and suspended cards keep their dates. Edit › Undo reverts it."))
        lay.addLayout(choose)
        lay.addWidget(self.keep_manual)
        lay.addLayout(table)
        lay.addWidget(self.summary)
        lay.addWidget(_text(sync_first))
        lay.addWidget(box)
        self.setMinimumWidth(max(520, lay.totalMinimumSize().width()))  # more with a large font
        self.deck.currentIndexChanged.connect(lambda _: self.show_effect())
        self.keep_manual.toggled.connect(lambda _: self.show_effect())
        self.finished.connect(lambda _: setattr(self, "closed", True))
        self.calculate(cfg)

    def choice(self):
        """(the chosen deck or None for all, whether dates set by hand are kept)"""
        return self.deck.currentText() if self.deck.currentIndex() > 0 else None, self.keep_manual.isChecked()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        fit(self)

    def calculate(self, cfg):
        shown = time.time()

        def progress(done, total):
            nonlocal shown
            if self.closed:
                raise RuntimeError("closed")
            if time.time() - shown > 0.25:
                shown = time.time()
                aqt.mw.taskman.run_on_main(lambda: self.moves is None and not self.closed and self.summary.setText(
                    f"Calculating what would change… {done:,} of {total:,} cards"))

        def ready(moves):
            if self.closed:
                return
            self.moves = moves
            self.deck.addItems(ops.decks_of_moves(moves))
            self.deck.setEnabled(True)
            self.show_effect()

        def failed(err):
            if not self.closed:  # moving is still possible: it says itself what is wrong
                self.summary.setText(f"The effect couldn't be calculated: {err}")
                self.go.setEnabled(True)
                fit(self)

        QueryOp(parent=aqt.mw, op=lambda col: ops.planned_moves(col, cfg, progress),
                success=ready).failure(failed).run_in_background()

    def show_effect(self):
        if self.moves is None:
            return
        out = ops.effect_of_moves(self.moves, *self.choice())
        for cells, now, after in zip(self.numbers, out.now, out.after):
            cells[0].setText(f"{now:,}")
            cells[1].setText(f"{after:,}")
        if not out.cards:
            text = "There are no review cards to move." + (
                f" To use FSRS-7 from now on, choose “{names.SWITCH_ON}”." if self.first else "")
        elif not out.earlier + out.later:
            text = "These cards already have their FSRS-7 dates."
        else:
            text = (f"Of {out.cards:,} review cards, {out.earlier:,} would come earlier than now, {out.later:,} later, "
                    f"and {out.cards - out.earlier - out.later:,} wouldn't change.")
        self.summary.setText(text)
        self.go.setEnabled(out.changed > 0)
        fit(self)
