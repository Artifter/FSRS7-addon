"""Choosing a deck. Long deck names don't make a window wider than the screen here."""
from aqt.qt import QComboBox, QInputDialog, Qt


def narrow(box, letters=30):
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(letters)
    box.setMaxVisibleItems(20)
    box.view().setTextElideMode(Qt.TextElideMode.ElideMiddle)


def pick(parent, title, text, items):
    """(chosen item, whether OK was clicked), like QInputDialog.getItem."""
    d = QInputDialog(parent)
    d.setWindowTitle(title)
    d.setLabelText(text)
    d.setComboBoxItems(items)
    box = d.findChild(QComboBox)
    if box is not None:
        narrow(box, 45)
    ok = bool(d.exec())
    item = d.textValue()
    d.deleteLater()
    return item, ok
