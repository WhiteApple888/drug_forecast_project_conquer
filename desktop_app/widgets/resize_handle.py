"""Small vertical drag affordance for a comparison chart."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QWidget, QSizePolicy


class ChartResizeHandle(QWidget):
    """Emit pointer movement in screen coordinates so layout changes don't jump."""
    dragged = Signal(int)
    reset_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(36, 24)
        self.setMaximumSize(44, 24)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip("Drag or use Up / Down keys to resize; double-click to fit the window")
        self.setAccessibleName("Resize chart vertically with Up and Down arrow keys")
        self._last_y = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._last_y = event.globalPosition().y()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._last_y is not None and event.buttons() & Qt.MouseButton.LeftButton:
            current_y = event.globalPosition().y()
            delta = round(current_y - self._last_y)
            if delta:
                self._last_y = current_y
                self.dragged.emit(delta)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._last_y is not None:
            self._last_y = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._last_y = None
            self.reset_requested.emit()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.dragged.emit(60 if event.key() == Qt.Key.Key_Down else -60)
            event.accept()
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def hideEvent(self, event):
        self._last_y = None
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.palette().color(self.foregroundRole())
        color.setAlpha(125 if self._last_y is not None else 90)
        painter.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if self.hasFocus():
            painter.setPen(QPen(color, 1.0))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -2, -2), 4, 4)
        right = self.width() - 9
        bottom = self.height() - 6
        for length in (4, 9, 14):
            painter.drawLine(right - length, bottom, right, bottom - length)
