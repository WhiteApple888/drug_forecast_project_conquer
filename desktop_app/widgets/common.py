import re

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QLineEdit, QTableView, QVBoxLayout, QWidget, QScrollArea


def ungroup_number(text):
    """Remove grouping only from numeric text, preserving invalid user input."""
    raw = text.replace(',', '')
    return raw if re.fullmatch(r'[+-]?\d+(?:\.\d*)?', raw) else text


def group_number(text):
    raw = ungroup_number(text)
    if not re.fullmatch(r'[+-]?\d+(?:\.\d*)?', raw): return text
    sign = raw[:1] if raw[:1] in '+-' else ''
    integer, dot, fraction = raw[len(sign):].partition('.')
    grouped = re.sub(r'\B(?=(\d{3})+(?!\d))', ',', integer)
    return sign + grouped + dot + fraction


class GroupedNumberEdit(QLineEdit):
    """Group digits as they are entered while retaining the cursor position."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.textChanged.connect(self._group_text)

    def _group_text(self, text):
        grouped = group_number(text)
        if grouped == text: return
        prefix_length = len(self.text()[:self.cursorPosition()].replace(',', ''))
        with QSignalBlocker(self):
            self.setText(grouped)
            pos = 0; count = 0
            while pos < len(grouped) and count < prefix_length:
                if grouped[pos] != ',': count += 1
                pos += 1
            self.setCursorPosition(pos)

    def keyPressEvent(self, event):
        if not self.hasSelectedText():
            pos = self.cursorPosition(); text = self.text()
            if event.key() == Qt.Key.Key_Backspace and pos > 0 and text[pos - 1] == ',':
                self.setCursorPosition(pos - 1)
            elif event.key() == Qt.Key.Key_Delete and pos < len(text) and text[pos] == ',':
                self.setCursorPosition(pos + 1)
        super().keyPressEvent(event)

def label(text, name=None, wrap=False):
    widget = QLabel(text)
    widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if name: widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


class TableCopyFilter(QObject):
    """Copy selected table values as tab-separated text for pasting elsewhere."""

    def eventFilter(self, watched, event):
        if (isinstance(watched, QTableView) and event.type() == QEvent.Type.KeyPress
                and event.matches(QKeySequence.StandardKey.Copy)):
            indexes = watched.selectedIndexes()
            if not indexes:
                return False
            cells = {(index.row(), index.column()): index.data(Qt.ItemDataRole.DisplayRole)
                     for index in indexes}
            rows = sorted({row for row, _ in cells})
            columns = sorted({column for _, column in cells})
            text = '\n'.join('\t'.join('' if cells.get((row, column)) is None
                                       else str(cells[row, column]) for column in columns)
                             for row in rows)
            QApplication.clipboard().setText(text)
            return True
        return False


def enable_table_copy():
    app = QApplication.instance()
    if not hasattr(app, '_table_copy_filter'):
        app._table_copy_filter = TableCopyFilter(app)
        app.installEventFilter(app._table_copy_filter)

def card():
    frame = QFrame()
    frame.setObjectName("card")
    return frame

def card_layout(frame, margin=18, spacing=8):
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(spacing)
    return layout

def scroll_page(content):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(content)
    return scroll
