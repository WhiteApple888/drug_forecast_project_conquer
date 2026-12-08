"""Shared model-workflow cards, selection dialog, and progress toast."""
from PySide6.QtCore import Qt, QEvent, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QFrame,
    QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
    QProgressBar, QPushButton, QVBoxLayout, QWidget)

from ..mock_data import DRUGS
from ..widgets.common import label, scroll_page

MODEL_NAMES = ("Weighted ARIMA_ES", "Willemain Bootstrap", "TSB (Teunter-Syntetos-Babai)",
               "Random Forest", "XGBoost", "LightGBM")


class ModelFittingPage(QWidget):
    model_selected = Signal(str)
    run_all_requested = Signal()

    def __init__(self, tuning=False):
        super().__init__()
        self.tuning = tuning
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget(); layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 24, 24, 24); layout.setSpacing(14)
        layout.addWidget(label("MODEL LIFECYCLE", "eyebrow"))
        layout.addWidget(label("Hyperparameter fine-tuning" if tuning else "Model fitting", "pageTitle"))
        layout.addWidget(label("Choose a model for local tuning." if tuning else "Choose a model for local fitting.", "muted", True))
        layout.addWidget(label("Models use the tagged local dataset and save their results in the warehouse.", "notice", True))
        row = QHBoxLayout()
        row.addWidget(label('Run All processes models in card order and medications alphabetically, one at a time.', 'muted', True), 1)
        self.view_logs = QPushButton('View Logs'); row.addWidget(self.view_logs)
        self.run_all = QPushButton('Run All'); self.run_all.clicked.connect(self.run_all_requested); row.addWidget(self.run_all)
        layout.addLayout(row)
        layout.addSpacing(8)
        layout.addWidget(label("Select a model", "sectionTitle"))
        self.grid_widget = QWidget(); self.grid = QGridLayout(self.grid_widget)
        self.grid.setContentsMargins(0, 0, 0, 0); self.grid.setSpacing(12)
        self.cards = {}
        for name in MODEL_NAMES:
            button = QPushButton()
            button.setObjectName("fittingCard"); button.setMinimumHeight(122)
            contents = QVBoxLayout(button); contents.setContentsMargins(18, 16, 18, 16); contents.setSpacing(6)
            for text, style in ((name, "fittingCardTitle"), ("Ready", "fittingCardStatus"), ("Settings  →", "fittingCardAction")):
                item = label(text, style, True)
                item.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                contents.addWidget(item)
                if style == "fittingCardStatus": button.status_label = item
            button.setAccessibleName(f"{name}, ready to {'fine-tune' if tuning else 'fit'}")
            button.clicked.connect(lambda checked=False, model=name: self.model_selected.emit(model))
            self.cards[name] = button
        self._columns = 0
        layout.addWidget(self.grid_widget); layout.addStretch()
        self.scroll = scroll_page(content); outer.addWidget(self.scroll)
        self.scroll.viewport().installEventFilter(self)
        self._reflow(3)

    def eventFilter(self, watched, event):
        if watched is self.scroll.viewport() and event.type() == QEvent.Type.Resize:
            width = event.size().width() - 48
            self._reflow(3 if width >= 850 else 2 if width >= 530 else 1)
        return super().eventFilter(watched, event)

    def _reflow(self, columns):
        if columns == self._columns:
            return
        self._columns = columns
        for i, button in enumerate(self.cards.values()):
            self.grid.addWidget(button, i // columns, i % columns)
        for col in range(3):
            self.grid.setColumnStretch(col, 1 if col < columns else 0)

    def set_busy(self, busy):
        self.run_all.setEnabled(not busy)
        for button in self.cards.values():
            button.setEnabled(not busy)

    def set_status(self, model, status):
        self.cards[model].status_label.setText(status)
        self.cards[model].setAccessibleName(f"{model}, {status}")


class FittingDialog(QDialog):
    """A window-modal overlay whose panel is centered within the parent window."""
    def __init__(self, parent, model, medications=None, tuning=False, local=False):
        super().__init__(parent)
        self.setParent(parent, Qt.WindowType.Widget)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setObjectName("fittingOverlay")
        self.setWindowTitle(f"{'Fine-tune' if tuning else 'Fit'} {model}")
        self.setGeometry(parent.rect())
        parent.installEventFilter(self)
        outer = QVBoxLayout(self); outer.setContentsMargins(24, 24, 24, 24)
        panel = QFrame(); self.panel = panel; panel.setObjectName("fittingDialogPanel")
        panel.setFixedWidth(min(530, max(280, parent.width() - 48)))
        body = QVBoxLayout(panel); body.setContentsMargins(24, 24, 24, 24); body.setSpacing(12)
        header = QHBoxLayout(); heading = QVBoxLayout()
        heading.addWidget(label("HYPERPARAMETER FINE-TUNING" if tuning else "MODEL FITTING", "eyebrow")); heading.addWidget(label(model, "sectionTitle", True))
        header.addLayout(heading, 1)
        close = QPushButton("×"); close.setObjectName("panelAction"); close.setAccessibleName("Close dialog")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.reject); header.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        body.addLayout(header)
        body.addWidget(label("Select medications from the tagged consumption file." if local else "Select medications to include in this simulated run.", "muted", True))
        body.addWidget(label("Medications", "sectionTitle"))
        self.search = QLineEdit(); self.search.setObjectName("fittingSearch")
        self.search.setPlaceholderText("Search medications…"); self.search.setAccessibleName("Search medications")
        body.addWidget(self.search)
        self.select_all = QCheckBox("Select all medications"); self.select_all.setTristate(True)
        body.addWidget(self.select_all)
        self.list = QListWidget(); self.list.setObjectName("fittingList")
        self.list.setAccessibleName("Medications to fine-tune" if tuning else "Medications to fit"); self.list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.list.setMinimumHeight(150); self.list.setMaximumHeight(260)
        for medication in (medications if medications is not None else [drug.name for drug in DRUGS]):
            item = QListWidgetItem(medication); item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked); self.list.addItem(item)
        body.addWidget(self.list)
        self.empty = label("No medications match your search.", "muted"); self.empty.hide(); body.addWidget(self.empty)
        self.count = label("0 selected", "muted"); body.addWidget(self.count)
        actions = QHBoxLayout(); actions.addStretch()
        cancel = QPushButton("Cancel"); cancel.clicked.connect(self.reject); actions.addWidget(cancel)
        self.run = QPushButton("Run"); self.run.setObjectName("primaryButton"); self.run.setEnabled(False)
        self.run.clicked.connect(self.accept); actions.addWidget(self.run); body.addLayout(actions)
        outer.addStretch(); outer.addWidget(panel, 0, Qt.AlignmentFlag.AlignHCenter); outer.addStretch()
        self.search.textChanged.connect(self._filter)
        self.select_all.clicked.connect(self._toggle_all)
        self.list.itemChanged.connect(self._selection_changed)
        self._selection_changed()

    def paintEvent(self, event):
        painter = QPainter(self); painter.fillRect(self.rect(), QColor(0, 0, 0, 128))

    def showEvent(self, event):
        super().showEvent(event)
        self.setGeometry(self.parent().rect())
        self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            self.setGeometry(self.parent().rect())
            if hasattr(self, "panel"):
                self.panel.setFixedWidth(min(530, max(280, self.parent().width() - 48)))
        return super().eventFilter(watched, event)

    def _filter(self, text):
        visible = 0
        for i in range(self.list.count()):
            item = self.list.item(i); matches = text.casefold() in item.text().casefold()
            item.setHidden(not matches); visible += int(matches)
        self.empty.setVisible(visible == 0)

    def _toggle_all(self):
        # Select all applies to the entire list, including filtered-out medications.
        select = self.select_all.checkState() != Qt.CheckState.Unchecked
        self.list.blockSignals(True)
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(Qt.CheckState.Checked if select else Qt.CheckState.Unchecked)
        self.list.blockSignals(False); self._selection_changed()

    def selected_medications(self):
        return [self.list.item(i).text() for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]

    def _selection_changed(self, *_args):
        count = len(self.selected_medications()); total = self.list.count()
        self.count.setText(f"{count} selected")
        self.run.setEnabled(count > 0)
        self.select_all.setEnabled(total > 0)
        self.select_all.blockSignals(True)
        self.select_all.setCheckState(Qt.CheckState.Unchecked if count == 0 else
            Qt.CheckState.Checked if count == total else Qt.CheckState.PartiallyChecked)
        self.select_all.blockSignals(False)


class FittingToast(QFrame):
    cancel_requested = Signal()

    def __init__(self, parent, model, total, tuning=False):
        super().__init__(parent)
        self.model = model; self.total = total; self.tuning = tuning
        self.setObjectName("fittingToast"); self.setFixedWidth(360)
        body = QVBoxLayout(self); body.setContentsMargins(16, 16, 16, 16); body.setSpacing(9)
        self.title = label("Fine-tuning in progress" if tuning else "Fitting in progress", "sectionTitle"); body.addWidget(self.title)
        self.message = label("", "muted", True); body.addWidget(self.message)
        self.progress = QProgressBar(); self.progress.setRange(0, total); self.progress.setTextVisible(False); body.addWidget(self.progress)
        row = QHBoxLayout(); self.detail = label("Simulated run", "muted"); row.addWidget(self.detail, 1)
        self.stop = QPushButton("Stop"); self.stop.clicked.connect(self._cancel); row.addWidget(self.stop)
        body.addLayout(row); self.set_progress(0, total)
        self.timer = QTimer(self); self.timer.setSingleShot(True); self.timer.timeout.connect(self.deleteLater)

    def set_progress(self, completed, total):
        self.progress.setValue(completed)
        self.message.setText(f"{'Fine-tuning' if self.tuning else 'Fitting'} {self.model} ({completed}/{total} medications)…")

    def _cancel(self):
        self.stop.setEnabled(False); self.stop.setText("Stopping…")
        self.detail.setText("Cancellation requested")
        self.cancel_requested.emit()

    def finish(self, state, message):
        self.title.setText({"completed": "Completed", "cancelled": "Cancelled by user", "error": "Fine-tuning failed" if self.tuning else "Fitting failed"}[state])
        self.message.setText(f"{self.model}  ·  {message}" if state == "error" else self.model)
        self.detail.setText("Simulated run")
        self.stop.hide(); self.adjustSize(); self.timer.start(4500)
