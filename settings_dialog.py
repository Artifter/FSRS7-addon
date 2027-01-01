"""The settings form (Tools › FSRS-7 Sync › Settings…)."""
import html

import aqt
from aqt.operations import QueryOp
from aqt.qt import (
    QAbstractSpinBox, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QEvent, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, Qt, QTableWidget,
    QTableWidgetItem, QTabWidget, QTimer, QVBoxLayout, QWidget,
)
from aqt.utils import askUser, showWarning

from . import collection_ops as ops
from . import fsrs7, training
from .charts import ComparisonTab
from .insights_tab import InsightsTab
from .pick import narrow, pick

SHARED = "Same as all"
COL_DECK, COL_RETENTION, COL_MAX, COL_PARAMS = range(4)


def ask_to_save(parent):
    """Before the window makes room for the browser: True to save, False not to, None to stay."""
    buttons = QMessageBox.StandardButton
    box = QMessageBox(QMessageBox.Icon.Question, "Anki", "This window closes when the browser opens. "
                      "Save the settings you changed?", buttons.Save | buttons.Discard | buttons.Cancel, parent)
    box.setDefaultButton(buttons.Save)
    box.setEscapeButton(buttons.Cancel)
    return {buttons.Save: True, buttons.Discard: False}.get(box.exec())


def _check(text, on):
    box = QCheckBox(text)
    box.setChecked(bool(on))
    return box


class _Field:
    """What both kinds of number fields do:
    - a click or Tab selects the number, so typing replaces it;
    - the mouse wheel changes nothing unless the field was clicked;
    - Enter confirms the number and doesn't save and close the window;
    - with `shared`, the lowest value means "same as all decks". It shows what that is,
      the arrows start from there, and emptying the field returns to it."""
    shared = None  # the value of all decks

    def setup(self, low, high, suffix, value, off=None):
        self.low = low
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.lineEdit().installEventFilter(self)
        self.setSuffix(suffix)
        self.setRange(low if off is None else off, high)
        self.setValue(off if value is None else value)
        if off is not None:
            self.lineEdit().textChanged.connect(self.emptied)

    def is_shared(self):
        return self.shared is not None and self.value() < self.low

    def follow(self, shared):
        """All decks have another value now."""
        self.shared = shared
        self.setSpecialValueText(f"{SHARED} ({self.textFromValue(shared)}{self.suffix()})")

    def emptied(self, text):
        if not text.replace(self.suffix().strip(), "").strip():
            self.setValue(self.minimum())
            self.selectAll()

    def stepBy(self, steps):
        start = self.shared if self.is_shared() else self.value()
        self.setValue(max(self.low, start + steps * self.singleStep()))
        self.selectAll()

    def stepEnabled(self):
        if self.is_shared():
            return QAbstractSpinBox.StepEnabledFlag.StepUpEnabled | QAbstractSpinBox.StepEnabledFlag.StepDownEnabled
        return super().stepEnabled()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonRelease and not self.lineEdit().hasSelectedText():
            # digits typed in the middle of a number would mostly be refused: 8|5 and a 9 is over 99
            QTimer.singleShot(0, self.selectAll)
        return super().eventFilter(watched, event)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()  # scrolls the list instead

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.interpretText()
            self.selectAll()
            return
        if event.text().isdigit() and self.lineEdit().text() == self.specialValueText():
            self.selectAll()  # typing replaces "Same as all", wherever the cursor is
        super().keyPressEvent(event)


class PercentField(_Field, QDoubleSpinBox):
    def validate(self, text, pos):
        point = self.locale().decimalPoint()  # both 87.5 and 87,5 work, whatever the language
        return super().validate(text.replace(",", point).replace(".", point), pos)


class NumberField(_Field, QSpinBox):
    pass


class _Choice(QComboBox):
    def wheelEvent(self, event):
        event.ignore()  # not by accident while scrolling


def _percent(value, shared=False):
    """Desired retention in percent."""
    box = PercentField()
    box.setDecimals(1)
    box.setSingleStep(0.5)
    box.setup(50, 99, " %", None if value is None else value * 100, off=49.9 if shared else None)
    return box


def _number(value, low, high, suffix="", shared=False):
    box = NumberField()
    box.setGroupSeparatorShown(True)
    box.setup(low, high, suffix, int(value) if value else None, off=0 if shared else None)
    return box


def _tab(*rows):
    page = QWidget()
    form = QFormLayout(page)
    for row in rows:
        if isinstance(row, tuple):
            form.addRow(*row)
        else:
            form.addRow(row)
    return page


class _Note(QLabel):
    """Text that wraps. A form sometimes keeps the height from before it got narrower."""

    def __init__(self, text):
        super().__init__(text)
        self.setWordWrap(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setMinimumHeight(max(0, self.heightForWidth(self.width())))


class OptimizePanel(QWidget):
    """Optimizes with the settings in the window. The result goes into the window too: Save keeps it."""

    def __init__(self, settings, use, busy):
        super().__init__()
        self.settings, self.use, self.busy = settings, use, busy
        self.run, self.running = 0, False
        self.target, self.button = _Choice(), QPushButton("Optimize")
        narrow(self.target)
        self.button.setAutoDefault(False)
        self.button.clicked.connect(lambda _=False: self.stop("Stopped. Nothing was changed.") if self.running
                                    else self.start())
        self.bar, self.status = QProgressBar(), _Note("")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.bar.setVisible(False)
        self.status.setVisible(False)
        row = QHBoxLayout()
        row.addWidget(QLabel("Learn from the reviews of:"))
        row.addWidget(self.target, 1)
        row.addWidget(self.button)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(row)
        lay.addWidget(self.bar)
        lay.addWidget(self.status)

    def offer(self, cfg):
        """The decks that can be chosen; the choice stays if it's still there."""
        chosen = self.target.currentText() if self.target.currentIndex() > 0 else None
        self.target.clear()
        self.target.addItems(training.targets(cfg))
        self.target.setCurrentIndex(max(0, self.target.findText(chosen)) if chosen else 0)

    def say(self, text):
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def set_running(self, running):
        self.running = running
        self.button.setText("Stop" if running else "Optimize")
        self.target.setEnabled(not running)
        self.bar.setVisible(running)
        self.bar.setRange(0, 0)  # until the first step: "working"
        self.busy(running)

    def stop(self, text=""):
        self.run += 1
        self.set_running(False)
        self.say(text)

    def start(self):
        try:
            cfg = self.settings()
            problem = ops.validate(cfg)
        except ValueError as e:
            problem = str(e)
        if problem:
            return self.say(f"Please correct the settings first: {problem}")
        name = self.target.currentText()
        deck = name if self.target.currentIndex() > 0 else None
        self.run += 1
        run = self.run
        self.set_running(True)
        self.say("Reading your reviews…")

        def show(used, done, total, left):
            def update():
                if run == self.run:
                    self.bar.setRange(0, total)
                    self.bar.setValue(done)
                    self.say(f"Optimizing on {used}… about {left} s left")
            aqt.mw.taskman.run_on_main(update)

        def finished(result):
            if run == self.run:
                self.stop()
                self.finish(deck, name, result)

        def failed(err):
            if run == self.run:
                self.stop(str(err) or type(err).__name__)

        QueryOp(parent=aqt.mw, op=lambda col: training.train(col, cfg, deck, lambda: run != self.run, show),
                success=finished).failure(failed).run_in_background()

    def finish(self, deck, name, result):
        question = training.question(result)
        if result.same:
            self.say(training.up_to_date(result))
        elif question and not askUser(question, parent=self.window(), defaultno=True):
            self.say("Your current parameters were kept.")
        elif not self.use(deck, result.params):
            self.say(f"“{name}” isn't listed under Decks any more, so nothing was changed.")
        else:
            self.say((f"Optimized on {result.used}. {result.instead}" if result.instead else
                      f"New parameters for “{name}” from {result.used}. Log loss {result.before:.4f} → "
                      f"{result.after:.4f}, lower is better.") + " Press Save to use them. Cards that are already "
                     "scheduled keep their dates.")


class SettingsDialog(QDialog):
    def __init__(self, parent, cfg, deck_names):
        super().__init__(parent)
        self.cfg, self.deck_names = dict(cfg), sorted(deck_names)
        self.setWindowTitle("FSRS-7 Sync settings")
        self.resize(720, 540)

        self.enabled = _check("Schedule with FSRS-7", cfg["enabled"])
        self.retention = _percent(cfg["retention"])
        self.rising = _check("Aim lower for young cards and higher for mature ones (experimental)", cfg["risingRetention"])
        self.rising_note = _Note("")
        self.max_interval = _number(cfg["maxInterval"], 1, 36500, " days")
        self.fuzz = _check("Spread out due dates a little and even out busy days", cfg["fuzz"])
        self.steps = _check("Let FSRS-7 choose learning and relearning delays", cfg["fsrsLearningSteps"])
        self.min_secs = _number(cfg["minLearningSecs"], 1, 86399, " s")
        self.label = _check("Show “FSRS-7 ✓” in the corner of cards it schedules", cfg["showLabel"])
        self.label.setToolTip("The ✓ is green if FSRS-7 also chose the date the card has now.")
        self.details = _check("Show difficulty (D), long-term (L) and short-term (S) stability under it", cfg["showDetails"])
        self.coming_back = _check("Show on Anki's main screen when today's cards come back", cfg["showComingBack"])
        self.label.toggled.connect(self.details.setEnabled)
        self.details.setEnabled(cfg["showLabel"])

        self.coverage = _Choice()
        self.coverage.addItems(["All decks", "Only the decks listed here"])
        self.coverage.setCurrentIndex(int(cfg["onlyListedDecks"]))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Deck", "Desired retention", "Maximum interval", "Parameters"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)  # both ends of "A::B::C" say something
        self.table.setWordWrap(False)  # else a name with spaces only loses its end
        self.table.setTabKeyNavigation(False)  # Tab goes from field to field
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(COL_DECK, QHeaderView.ResizeMode.Stretch)
        buttons, self.row_buttons = QHBoxLayout(), []
        for text, fn in (("Add deck…", self.ask_deck), ("Remove", self.remove_rule),
                         ("Use shared parameters", self.drop_params)):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _=False, fn=fn: fn())
            buttons.addWidget(button)
            if fn != self.ask_deck:
                self.row_buttons.append(button)
            else:
                self.add_button = button
        buttons.addStretch()

        self.penalties = _check("Avoid very short same-day intervals and sudden jumps",
                                cfg["optimizerSchedulingPenalties"])
        self.max_reviews = _number(cfg["optimizerMaxReviews"], 400, 100_000_000)
        self.epochs = _number(cfg["optimizerEpochs"], 1, 100)
        self.params = QPlainTextEdit(", ".join(f"{x:g}" for x in cfg["params"]))
        self.params.setTabChangesFocus(True)
        self.optimize = OptimizePanel(self.value, self.use_params, lambda on: self.save.setEnabled(not on))
        defaults = QPushButton("Use the default parameters")
        defaults.setAutoDefault(False)
        defaults.clicked.connect(lambda: self.params.setPlainText(
            ", ".join(f"{x:g}" for x in ops.DEFAULT_CONFIG["params"])))

        decks = QWidget()
        lay = QVBoxLayout(decks)
        row = QHBoxLayout()
        row.addWidget(QLabel("Use FSRS-7 for:"))
        row.addWidget(self.coverage, 1)
        lay.addLayout(row)
        lay.addWidget(self.table)
        lay.addLayout(buttons)
        lay.addWidget(_Note("Settings also apply to subdecks. Empty a field to go back to the value of all decks. "
                            "To give a deck its own parameters, choose it in the Optimizer tab."))

        tabs = self.tabs = QTabWidget()
        tabs.addTab(_tab(
            self.enabled, ("Desired retention:", self.retention), self.rising, self.rising_note, ("Maximum interval:", self.max_interval),
            self.fuzz, self.steps, ("Shortest learning delay:", self.min_secs),
            self.label, self.details, self.coming_back, _Note("These replace the retention, maximum interval and learning steps in Deck Options. "
                  "They sync to your other devices."),
        ), "General")
        tabs.addTab(decks, "Decks")
        tabs.addTab(_tab(
            self.optimize, self.penalties, ("Reviews to use at most:", self.max_reviews),
            ("Passes over the data at most:", self.epochs),
            _Note("The 34 FSRS-7 parameters for all decks. Optimizing fills these in."),
            self.params, defaults,
        ), "Optimizer")
        self.comparison = ComparisonTab(self.value)
        tabs.addTab(self.comparison, "Compare with FSRS-6")
        self.insights = InsightsTab(self.value, self.browse)
        tabs.addTab(self.insights, "Insights")
        # these calculate only when they are looked at
        tabs.currentChanged.connect(lambda _: self.refresh_tab())
        self.finished.connect(lambda _: (self.comparison.stop(), self.insights.stop(), self.optimize.stop()))

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        self.save = box.button(QDialogButtonBox.StandardButton.Save)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(box)

        self.rules = []
        for rule in cfg["decks"]:
            self.add_rule(rule)
        self.table.setCurrentCell(-1, -1)
        self.table.itemSelectionChanged.connect(self.rules_changed)
        self.coverage.currentIndexChanged.connect(lambda _: self.rules_changed())
        for field in (self.retention, self.max_interval):
            field.valueChanged.connect(lambda _: self.follow_shared())
        for changed in (self.retention.valueChanged, self.rising.toggled):
            changed.connect(lambda _: self.explain_rising())
        self.explain_rising()
        self.follow_shared()
        self.rules_changed()
        self.opened, self.wanted = self.value(), None

    def explain_rising(self):
        """What the option does with the retention in the window."""
        young, mature = (fsrs7.rising(self.retention.value() / 100, (s, s, 5)) for s in (1, 500))
        self.rising_note.setText(f"Cards you just learned come back at about {young:.0%}, cards you have known for long at about "
                                 f"{mature:.0%}. Move your cards afterwards, so it applies to them too.")
        self.rising_note.setVisible(self.rising.isChecked())

    def browse(self, cards):
        """Open cards in Anki's browser. It can't be used while this window is open."""
        if self.optimize.running and not askUser("The optimizer is still running. Stop it and open the browser?", parent=self):
            return
        try:
            changed = self.value() != self.opened
        except ValueError:
            changed = True
        save = changed and ask_to_save(self)
        if save is None:
            return
        if save:
            self.accept()
        else:
            self.reject()
        self.wanted = None if self.isVisible() else cards  # still open: the settings can't be saved like this

    def refresh_tab(self):
        if self.tabs.currentWidget() in (self.comparison, self.insights):
            self.tabs.currentWidget().refresh()

    # ---- deck table
    def add_rule(self, rule):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, COL_DECK, QTableWidgetItem(rule["deck"]))
        self.table.item(row, COL_DECK).setToolTip(html.escape(rule["deck"]))
        self.table.setCellWidget(row, COL_RETENTION, _percent(rule.get("retention"), shared=True))
        self.table.setCellWidget(row, COL_MAX, _number(rule.get("maxInterval"), 1, 36500, " days", shared=True))
        self.table.setItem(row, COL_PARAMS, QTableWidgetItem("Own" if "params" in rule else SHARED))
        self.rules.append(dict(rule))

    def follow_shared(self):
        """Fields that say "Same as all" show the value of the General tab."""
        for row in range(self.table.rowCount()):
            self.table.cellWidget(row, COL_RETENTION).follow(self.retention.value())
            self.table.cellWidget(row, COL_MAX).follow(self.max_interval.value())
        self.table.resizeColumnsToContents()

    def rules_changed(self):
        row = self.table.currentRow()
        self.add_button.setEnabled(bool(self.free_decks()))
        self.row_buttons[0].setEnabled(row >= 0)
        self.row_buttons[1].setEnabled(row >= 0 and "params" in self.rules[row])
        self.optimize.offer(dict(self.cfg, decks=self.rules, onlyListedDecks=bool(self.coverage.currentIndex())))

    def free_decks(self):
        listed = {r["deck"] for r in self.rules}
        return [n for n in self.deck_names if n not in listed]

    def ask_deck(self):
        name, ok = pick(self, "Add deck", "Deck (subdecks are included):", self.free_decks())
        if ok and name:
            self.add_rule({"deck": name})
            self.follow_shared()
            self.table.setCurrentCell(self.table.rowCount() - 1, COL_DECK)
            field = self.table.cellWidget(self.table.rowCount() - 1, COL_RETENTION)
            field.setFocus()
            field.selectAll()
            self.rules_changed()

    def remove_rule(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)  # first: it changes the selection, which looks at the rules
            del self.rules[row]
            self.rules_changed()

    def drop_params(self):
        row = self.table.currentRow()
        if row >= 0:
            self.rules[row].pop("params", None)
            self.table.item(row, COL_PARAMS).setText(SHARED)
            self.rules_changed()

    def use_params(self, deck, params):
        """Put optimized parameters in the window. False if the deck isn't listed any more."""
        if deck is None:
            self.params.setPlainText(", ".join(f"{x:g}" for x in params))
            self.refresh_tab()  # somebody may look at the comparison meanwhile
            return True
        for row, rule in enumerate(self.rules):
            if rule["deck"] == deck:
                rule["params"] = params
                self.table.item(row, COL_PARAMS).setText("Own")
                self.rules_changed()
                self.refresh_tab()
                return True
        return False

    # ---- result
    def value(self):
        """The settings as shown. Raises ValueError if the parameters aren't numbers."""
        rules = []
        for row, rule in enumerate(self.rules):
            rule = {k: v for k, v in rule.items() if k not in ("retention", "maxInterval")}
            retention, days = self.table.cellWidget(row, COL_RETENTION), self.table.cellWidget(row, COL_MAX)
            if not retention.is_shared():
                rule["retention"] = round(retention.value() / 100, 4)
            if not days.is_shared():
                rule["maxInterval"] = days.value()
            rules.append(rule)
        text = self.params.toPlainText().strip().strip("[]").replace(",", " ").replace(";", " ")
        try:
            params = [float(x) for x in text.split()]
        except ValueError:
            raise ValueError("The parameters must be 34 numbers.")
        shown = [float(f"{x:g}") for x in self.cfg["params"]]
        return dict(
            self.cfg, enabled=self.enabled.isChecked(), retention=round(self.retention.value() / 100, 4),
            risingRetention=self.rising.isChecked(),
            maxInterval=self.max_interval.value(), fuzz=self.fuzz.isChecked(),
            fsrsLearningSteps=self.steps.isChecked(), minLearningSecs=self.min_secs.value(),
            showLabel=self.label.isChecked(), showDetails=self.details.isChecked(), showComingBack=self.coming_back.isChecked(),
            onlyListedDecks=bool(self.coverage.currentIndex()), decks=rules,
            optimizerSchedulingPenalties=self.penalties.isChecked(),
            optimizerMaxReviews=self.max_reviews.value(), optimizerEpochs=self.epochs.value(),
            params=self.cfg["params"] if params == shown else params)

    def accept(self):
        try:
            problem = ops.validate(self.value())
        except ValueError as e:
            problem = str(e)
        if problem:
            showWarning(problem, parent=self, textFormat="plain")
        else:
            super().accept()
