"""Model selection overlay for a forecast run."""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QCheckBox, QDialog, QFrame, QHBoxLayout, QPushButton, QVBoxLayout

from ..forecast_models import FORECAST_MODELS
from ..widgets.common import label


class ForecastModelsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setParent(parent, Qt.WindowType.Widget)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setObjectName('fittingOverlay')
        self.setWindowTitle('Select forecast models')
        self.setGeometry(parent.rect()); parent.installEventFilter(self)
        outer = QVBoxLayout(self); outer.setContentsMargins(24, 24, 24, 24)
        self.panel = QFrame(); self.panel.setObjectName('fittingDialogPanel')
        self.panel.setFixedWidth(min(530, max(280, parent.width() - 48)))
        body = QVBoxLayout(self.panel); body.setContentsMargins(24, 24, 24, 24); body.setSpacing(12)
        header = QHBoxLayout(); heading = QVBoxLayout()
        heading.addWidget(label('FORECASTING', 'eyebrow')); heading.addWidget(label('Select forecast models', 'sectionTitle'))
        header.addLayout(heading, 1)
        close = QPushButton('×'); close.setObjectName('panelAction'); close.setAccessibleName('Close dialog')
        close.clicked.connect(self.reject); header.addWidget(close, 0, Qt.AlignmentFlag.AlignTop); body.addLayout(header)
        body.addWidget(label('Select one or more models to forecast for all fitted medications.', 'muted', True))
        self.select_all = QCheckBox('Select all models'); self.select_all.setTristate(True); body.addWidget(self.select_all)
        self.checkboxes = {}
        for model_id, name, available in FORECAST_MODELS:
            item = QCheckBox(name if available else f'{name}  ·  Not yet available')
            item.setAccessibleName(name if available else f'{name}, not yet available')
            item.setToolTip('Forecasting is not implemented yet.' if not available else 'Use active fitted artifacts.')
            item.toggled.connect(self._selection_changed); self.checkboxes[model_id] = item; body.addWidget(item)
        body.addWidget(label('Models marked not yet available cannot produce forecasts.', 'muted', True))
        self.count = label('0 selected', 'muted'); body.addWidget(self.count)
        actions = QHBoxLayout(); actions.addStretch()
        cancel = QPushButton('Cancel'); cancel.clicked.connect(self.reject); actions.addWidget(cancel)
        self.run = QPushButton('Run forecast'); self.run.setObjectName('primaryButton'); self.run.setEnabled(False)
        self.run.clicked.connect(self.accept); actions.addWidget(self.run); body.addLayout(actions)
        outer.addStretch(); outer.addWidget(self.panel, 0, Qt.AlignmentFlag.AlignHCenter); outer.addStretch()
        self.select_all.clicked.connect(self._toggle_all)

    def selected_models(self):
        return [model_id for model_id, item in self.checkboxes.items() if item.isChecked()]

    def _toggle_all(self):
        checked = self.select_all.checkState() != Qt.CheckState.Unchecked
        for item in self.checkboxes.values():
            item.blockSignals(True); item.setChecked(checked); item.blockSignals(False)
        self._selection_changed()

    def _selection_changed(self, *_):
        count = len(self.selected_models()); total = len(self.checkboxes)
        self.count.setText(f'{count} selected'); self.run.setEnabled(count > 0)
        self.select_all.blockSignals(True)
        self.select_all.setCheckState(Qt.CheckState.Unchecked if not count else Qt.CheckState.Checked if count == total else Qt.CheckState.PartiallyChecked)
        self.select_all.blockSignals(False)

    def paintEvent(self, event):
        painter = QPainter(self); painter.fillRect(self.rect(), QColor(0, 0, 0, 128))

    def showEvent(self, event):
        super().showEvent(event); self.setGeometry(self.parent().rect()); self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            self.setGeometry(self.parent().rect())
            self.panel.setFixedWidth(min(530, max(280, self.parent().width() - 48)))
        return super().eventFilter(watched, event)
