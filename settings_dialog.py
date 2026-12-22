"""The settings form (Tools › FSRS-7 Sync › Settings…)."""
from aqt.qt import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QPlainTextEdit, QPushButton, QSpinBox, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)
from aqt.utils import showWarning

from . import collection_ops as ops
from . import names
from .charts import ComparisonTab

SHARED = "Same as all"
COL_DECK, COL_RETENTION, COL_MAX, COL_PARAMS = range(4)


def _check(text, on):
    box = QCheckBox(text)
    box.setChecked(bool(on))
    return box


def _percent(value, shared=False):
    """Desired retention; with `shared`, the lowest setting means "same as all decks"."""
    box = QDoubleSpinBox()
    box.setDecimals(1)
    box.setSingleStep(0.5)
    box.setSuffix(" %")
    box.setRange(49.9 if shared else 50, 99)
    if shared:
        box.setSpecialValueText(SHARED)
    box.setValue(49.9 if value is None else value * 100)
    return box


def _number(value, low, high, suffix="", shared=False):
    box = QSpinBox()
    box.setRange(0 if shared else low, high)
    box.setSuffix(suffix)
    box.setGroupSeparatorShown(True)
    if shared:
        box.setSpecialValueText(SHARED)
    box.setValue(int(value or 0))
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


def _note(text):
    label = QLabel(text)
    label.setWordWrap(True)
    return label


class SettingsDialog(QDialog):
    def __init__(self, parent, cfg, deck_names):
        super().__init__(parent)
        self.cfg, self.deck_names = dict(cfg), sorted(deck_names)
        self.setWindowTitle("FSRS-7 Sync settings")
        self.resize(660, 520)

        self.enabled = _check("Schedule with FSRS-7", cfg["enabled"])
        self.retention = _percent(cfg["retention"])
        self.max_interval = _number(cfg["maxInterval"], 1, 36500, " days")
        self.fuzz = _check("Spread out due dates a little", cfg["fuzz"])
        self.steps = _check("Let FSRS-7 choose learning and relearning delays", cfg["fsrsLearningSteps"])
        self.min_secs = _number(cfg["minLearningSecs"], 1, 86399, " s")

        self.coverage = QComboBox()
        self.coverage.addItems(["All decks", "Only the decks listed here"])
        self.coverage.setCurrentIndex(int(cfg["onlyListedDecks"]))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Deck", "Desired retention", "Maximum interval", "Parameters"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(COL_DECK, QHeaderView.ResizeMode.Stretch)
        self.rules = []
        for rule in cfg["decks"]:
            self.add_rule(rule)
        buttons = QHBoxLayout()
        for text, fn in (("Add deck…", self.ask_deck), ("Remove", self.remove_rule),
                         ("Use shared parameters", self.drop_params)):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _=False, fn=fn: fn())
            buttons.addWidget(button)
        buttons.addStretch()

        self.penalties = _check("Avoid very short same-day intervals and sudden jumps",
                                cfg["optimizerSchedulingPenalties"])
        self.max_reviews = _number(cfg["optimizerMaxReviews"], 400, 100_000_000)
        self.epochs = _number(cfg["optimizerEpochs"], 1, 100)
        self.params = QPlainTextEdit(", ".join(f"{x:g}" for x in cfg["params"]))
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
        lay.addWidget(_note("Settings also apply to subdecks. Listed decks can get their own parameters "
                            f"with “{names.ADAPT}”."))

        tabs = QTabWidget()
        tabs.addTab(_tab(
            self.enabled, ("Desired retention:", self.retention), ("Maximum interval:", self.max_interval),
            self.fuzz, self.steps, ("Shortest learning delay:", self.min_secs),
            _note("These replace the retention, maximum interval and learning steps in Deck Options. "
                  "They sync to your other devices."),
        ), "General")
        tabs.addTab(decks, "Decks")
        tabs.addTab(_tab(
            self.penalties, ("Reviews to use at most:", self.max_reviews),
            ("Passes over the data at most:", self.epochs),
            _note(f"The 34 FSRS-7 parameters for all decks. “{names.ADAPT}” fills these in."),
            self.params, defaults,
        ), "Optimizer")
        self.comparison = ComparisonTab(self.value)
        tabs.addTab(self.comparison, "Compare with FSRS-6")
        # it calculates only when it is looked at
        tabs.currentChanged.connect(lambda i: tabs.widget(i) is self.comparison and self.comparison.refresh())
        self.finished.connect(lambda _: self.comparison.stop())

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(box)

    # ---- deck table
    def add_rule(self, rule):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, COL_DECK, QTableWidgetItem(rule["deck"]))
        self.table.setCellWidget(row, COL_RETENTION, _percent(rule.get("retention"), shared=True))
        self.table.setCellWidget(row, COL_MAX, _number(rule.get("maxInterval"), 1, 36500, " days", shared=True))
        self.table.setItem(row, COL_PARAMS, QTableWidgetItem("Own" if "params" in rule else SHARED))
        self.table.resizeColumnsToContents()
        self.rules.append(dict(rule))

    def ask_deck(self):
        free = [n for n in self.deck_names if n not in [r["deck"] for r in self.rules]]
        name, ok = QInputDialog.getItem(self, "Add deck", "Deck (subdecks are included):", free, 0, False)
        if ok and name:
            self.add_rule({"deck": name})

    def remove_rule(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)
            del self.rules[row]

    def drop_params(self):
        row = self.table.currentRow()
        if row >= 0:
            self.rules[row].pop("params", None)
            self.table.item(row, COL_PARAMS).setText(SHARED)

    # ---- result
    def value(self):
        """The settings as shown. Raises ValueError if the parameters aren't numbers."""
        rules = []
        for row, rule in enumerate(self.rules):
            rule = {k: v for k, v in rule.items() if k not in ("retention", "maxInterval")}
            retention = self.table.cellWidget(row, COL_RETENTION).value()
            if retention >= 50:
                rule["retention"] = round(retention / 100, 4)
            days = self.table.cellWidget(row, COL_MAX).value()
            if days:
                rule["maxInterval"] = days
            rules.append(rule)
        text = self.params.toPlainText().strip().strip("[]").replace(",", " ")
        try:
            params = [float(x) for x in text.split()]
        except ValueError:
            raise ValueError("The parameters must be 34 numbers.")
        shown = [float(f"{x:g}") for x in self.cfg["params"]]
        return dict(
            self.cfg, enabled=self.enabled.isChecked(), retention=round(self.retention.value() / 100, 4),
            maxInterval=self.max_interval.value(), fuzz=self.fuzz.isChecked(),
            fsrsLearningSteps=self.steps.isChecked(), minLearningSecs=self.min_secs.value(),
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
            showWarning(problem, parent=self)
        else:
            super().accept()
