import os
from pathlib import Path
from PySide6.QtCore import Qt, QEvent, QPropertyAnimation, QEasingCurve, QPointF, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QWidget,
    QComboBox, QPushButton, QScrollArea, QSizePolicy, QLayout)
from ..forecast_models import MODEL_LABELS, comparable_forecast_scores
from ..mock_data import DRUGS, MODEL_NAMES, MOCK_OUTPUTS, METRICS
from ..widgets.common import card, card_layout, label
from ..widgets.chart import ForecastChart
from ..widgets.resize_handle import ChartResizeHandle

def drug_picker(names=None):
    picker = QComboBox(); picker.setEditable(True); picker.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    picker.setMinimumContentsLength(12); picker.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    picker.addItems([d.name for d in DRUGS] if names is None else names); picker.setCurrentIndex(-1)
    picker.setPlaceholderText("Search drug name…"); picker.lineEdit().setPlaceholderText("Search drug name…")
    completer = picker.completer(); completer.setFilterMode(Qt.MatchFlag.MatchContains)
    completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    picker.setAccessibleName("Search for a drug")
    return picker


class ComparisonOverlay(QDialog):
    """Embed the comparison surface over the complete main-window client area."""
    def __init__(self, months, dark, parent, *, results=None, medications=None, model_results=None):
        super().__init__(parent)
        self.real_results = results is not None
        self.setParent(parent, Qt.WindowType.Widget)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setObjectName("comparisonOverlay")
        self.setGeometry(parent.rect())
        self.maximized = False
        parent.installEventFilter(self)
        outer = QVBoxLayout(self); self.outer = outer; outer.setContentsMargins(24, 24, 24, 24)
        outer.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.comparison = ComparisonDialog(months, dark, self, allow_maximize=True, results=results, medications=medications, model_results=model_results)
        self.comparison.setParent(self, Qt.WindowType.Widget)
        self.comparison.setObjectName("comparisonSurface")
        self.comparison.finished.connect(self.done)
        self.comparison.maximize_requested.connect(self.toggle_maximize)
        outer.addStretch()
        outer.addWidget(self.comparison, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch()
        self._resize_surface()

    def _resize_surface(self):
        if self.maximized:
            self.comparison.setFixedSize(self.size())
        else:
            self.comparison.setFixedSize(max(1, min(1100, self.width() - 48)),
                                         max(1, min(800, self.height() - 48)))

    def toggle_maximize(self):
        self.maximized = not self.maximized
        margin = 0 if self.maximized else 24
        self.outer.setContentsMargins(margin, margin, margin, margin)
        self.comparison.set_maximized(self.maximized)
        self._resize_surface()

    def save_state(self):
        return {
            "maximized": self.maximized,
            "scroll": self.comparison.scroll.verticalScrollBar().value(),
            "panels": [{"drug": panel.picker.currentIndex(),
                        "search": panel.picker.currentText(),
                        "model": panel.model.currentIndex(),
                        "model_id": panel.model.currentData() if self.real_results else None,
                        "height": panel.chart_height if panel.manual_height else None}
                       for panel in self.comparison.panels],
        }

    def restore_state(self, state):
        dialog = self.comparison
        while dialog.panels:
            dialog.remove_panel(dialog.panels[-1])
        for saved in state["panels"]:
            dialog.add_panel()
            panel = dialog.panels[-1]
            if self.real_results:
                index = panel.picker.findText(saved["search"], Qt.MatchFlag.MatchExactly)
                panel.picker.setCurrentIndex(index)
                if index < 0: panel.picker.setEditText(saved["search"])
                model_index = panel.model.findData(saved.get("model_id")) if saved.get("model_id") else saved["model"]
                if 0 <= model_index < panel.model.count():
                    panel.model.setCurrentIndex(model_index)
            else:
                panel.model.setCurrentIndex(saved["model"])
                panel.picker.setCurrentIndex(saved["drug"])
                if saved["drug"] < 0:
                    panel.picker.setEditText(saved["search"])
            if saved["height"] is not None:
                panel.resize_chart(saved["height"] - panel.chart.height())
        if state["maximized"]:
            self.toggle_maximize()
        # Layout and scrollbar range are finalized after the overlay is shown.
        timer = QTimer(dialog); timer.setSingleShot(True)
        timer.timeout.connect(lambda: dialog.scroll.verticalScrollBar().setValue(state["scroll"]))
        timer.timeout.connect(timer.deleteLater); timer.start(0)

    def showEvent(self, event):
        super().showEvent(event)
        self.setGeometry(self.parent().rect())
        self._resize_surface(); self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() == QEvent.Type.Resize:
            self.setGeometry(self.parent().rect())
            self._resize_surface()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        painter = QPainter(self); painter.fillRect(self.rect(), QColor(0, 0, 0, 128))

class ComparisonDialog(QDialog):
    maximize_requested = Signal()

    def __init__(self, months, dark, parent=None, allow_maximize=False, *, results=None, medications=None, model_results=None):
        super().__init__(parent); self.months = months; self.dark = dark; self.count = 0; self.panels = []
        self.results = results
        self.model_results = model_results or ({next(iter(results.values())).get('model_id', 'weighted_arima_es'): results} if results else {})
        all_keys = {key for items in self.model_results.values() for key in items}
        self.medications = sorted(set(medications or ()) | set(results or {}) | all_keys) if results is not None else None
        self.setWindowTitle("Compare forecasts" if results is not None else "Compare example forecasts"); self.resize(1100, 800)
        layout = QVBoxLayout(self); layout.setContentsMargins(24,24,24,24); layout.setSpacing(14)
        header = QHBoxLayout(); header.addWidget(label("Compare drug forecasts", "pageTitle"), 1)
        self.maximize_button = QPushButton(); self.maximize_button.setObjectName("comparisonMaximize")
        self.maximize_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.maximize_button.clicked.connect(self.maximize_requested.emit)
        self.maximize_button.setVisible(allow_maximize); self.set_maximized(False)
        header.addWidget(self.maximize_button, 0, Qt.AlignmentFlag.AlignTop)
        self.close_button = QPushButton("Close"); self.close_button.setObjectName("comparisonClose"); self.close_button.clicked.connect(self.accept)
        header.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)
        description = "Search each panel independently · loaded forecast results" if results is not None else f"Search each panel independently · {months} months ahead · sample repeats every 6 months"
        layout.addWidget(label(description, "muted"))
        scroll = QScrollArea(); self.scroll = scroll; scroll.setWidgetResizable(True); content = QWidget(); self.grid = QGridLayout(content)
        self.grid.setContentsMargins(0, 0, 0, 0); self.grid.setSpacing(12); self.grid.setColumnStretch(0, 1); self.grid.setColumnStretch(1, 1); scroll.setWidget(content); layout.addWidget(scroll,1)
        self.empty_hint = label("No panels yet. Select Add panel to compare a forecast.", "muted", True)
        actions = QHBoxLayout(); add = QPushButton("+  Add panel"); add.clicked.connect(self.add_panel)
        actions.addWidget(add); actions.addStretch(); layout.addLayout(actions)
        for _ in range(2): self.add_panel()

    def set_maximized(self, maximized):
        name = "Restore comparison" if maximized else "Maximize comparison"
        self.maximize_button.setAccessibleName(name); self.maximize_button.setToolTip(name)
        asset = "restore.svg" if maximized else "maximize.svg"
        self.maximize_button.setIcon(QIcon(str(Path(__file__).resolve().parents[1] / "assets" / asset)))

    def open_animated(self, animate):
        # Opacity conveys the occasional dialog opening without moving data.
        # Keyboard activation and the opt-out both open immediately.
        if animate and os.environ.get("CONQUER_REDUCED_MOTION") != "1":
            self.setWindowOpacity(0.0)
            self.show()
            self._fade = QPropertyAnimation(self, b"windowOpacity", self)
            self._fade.setDuration(180)
            curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
            curve.addCubicBezierSegment(QPointF(0.23, 1), QPointF(0.32, 1), QPointF(1, 1))
            self._fade.setEasingCurve(curve)
            self._fade.setStartValue(0.0); self._fade.setEndValue(1.0)
            self._fade.start()
        return self.exec()

    def add_panel(self):
        panel = ComparisonPanel(self.months, self.dark, results=self.results, medications=self.medications, model_results=self.model_results)
        panel.remove_requested.connect(lambda: self.remove_panel(panel))
        panel.layout_changed.connect(lambda: self._align_panel(panel))
        self.panels.append(panel)
        self._reflow_panels()

    def remove_panel(self, panel):
        if panel not in self.panels:
            return
        self.panels.remove(panel)
        self.grid.removeWidget(panel)
        panel.hide()
        panel.setParent(None)
        panel.deleteLater()
        self._reflow_panels()

    def _align_panel(self, panel):
        if panel in self.panels and self.grid.indexOf(panel) >= 0:
            alignment = Qt.AlignmentFlag.AlignTop if panel.manual_height or panel.result.isHidden() else Qt.AlignmentFlag(0)
            self.grid.setAlignment(panel, alignment)

    def _reflow_panels(self):
        self.grid.removeWidget(self.empty_hint)
        self.empty_hint.hide()
        for index, panel in enumerate(self.panels):
            self.grid.removeWidget(panel)
            self.grid.addWidget(panel, index // 2, index % 2)
            self._align_panel(panel)
        self.count = len(self.panels)
        if not self.panels:
            self.grid.addWidget(self.empty_hint, 0, 0, 1, 2)
            self.empty_hint.show()


class ComparisonPanel(QWidget):
    """One independently selected example series and its period total."""
    remove_requested = Signal()
    layout_changed = Signal()
    MIN_CHART_HEIGHT = 210
    MAX_CHART_HEIGHT = 4096

    def __init__(self, months, dark, parent=None, *, results=None, medications=None, model_results=None):
        super().__init__(parent)
        self.months = months
        self.results = results
        self.model_results = model_results or ({next(iter(results.values())).get('model_id', 'weighted_arima_es'): results} if results else {})
        self.manual_height = False
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        frame = card(); outer.addWidget(frame, 1)
        box = card_layout(frame, 14, 8)
        heading = QHBoxLayout(); heading.addWidget(label("FORECAST PANEL", "eyebrow")); heading.addStretch()
        self.remove = QPushButton("×"); self.remove.setObjectName("panelAction")
        self.remove.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove.setAccessibleName("Remove panel"); self.remove.setToolTip("Remove panel")
        heading.addWidget(self.remove)
        box.addLayout(heading)
        self.picker = drug_picker(medications if results is not None else None); box.addWidget(self.picker)
        self.model = QComboBox(); self.model.setAccessibleName("Forecast model for comparison panel")
        if results is not None:
            for model_id in self.model_results:
                self.model.addItem(MODEL_LABELS.get(model_id, model_id), model_id)
            self.model.setToolTip("Choose a loaded forecast model.")
        else:
            for i, name in enumerate(MODEL_NAMES):
                self.model.addItem(name + (" · recommended" if i == 0 else ""))
        box.addWidget(self.model)
        self.status = label("Search for a medication to view its forecast." if results is not None else "Search for a drug to view its example forecast.", "muted", True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        box.addWidget(self.status)
        self.result = QWidget(); self.result.setObjectName("panelResult"); result_layout = QHBoxLayout(self.result)
        result_layout.setContentsMargins(0, 0, 0, 0); result_layout.setSpacing(12)
        self.chart = ForecastChart(compact=True); self.chart.canvas.setMinimumHeight(150)
        self.chart_height = self.MIN_CHART_HEIGHT
        self.chart.setMinimumHeight(self.chart_height); self.chart.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored); self.chart.set_theme(dark)
        result_layout.addWidget(self.chart, 1)
        summary = QWidget(); summary.setObjectName("panelSummary"); summary.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        summary_layout = QVBoxLayout(summary); summary_layout.setContentsMargins(0, 8, 0, 0); summary_layout.setSpacing(5)
        summary_layout.addWidget(label("PERIOD TOTAL", "eyebrow"))
        self.total = label("—", "panelTotal"); self.total.setAccessibleName("Forecast period total")
        summary_layout.addWidget(self.total)
        summary_layout.addWidget(label("units · loaded forecast" if results is not None else f"units · {months} months", "muted"))
        summary_layout.addStretch()
        result_layout.addWidget(summary, 0, Qt.AlignmentFlag.AlignTop)
        box.addWidget(self.result, 1); self.result.hide()
        resize_row = QHBoxLayout(); resize_row.setContentsMargins(0, 0, 0, 0); resize_row.addStretch()
        self.resize_handle = ChartResizeHandle(); self.resize_handle.dragged.connect(self.resize_chart)
        self.resize_handle.reset_requested.connect(self.fit_chart_to_window)
        resize_row.addWidget(self.resize_handle); box.addLayout(resize_row)
        self.resize_handle.hide()
        self.picker.currentIndexChanged.connect(self.update_result)
        if self.results is not None: self.picker.editTextChanged.connect(self.update_result)
        self.model.currentIndexChanged.connect(self.update_result)
        self.remove.clicked.connect(self.remove_requested.emit)

    def resize_chart(self, delta):
        # The first manual adjustment starts from the height laid out on screen.
        current = self.chart_height if self.manual_height else self.chart.height()
        self.manual_height = True
        self.chart_height = max(self.MIN_CHART_HEIGHT, min(self.MAX_CHART_HEIGHT, current + delta))
        self.chart.setMinimumHeight(self.chart_height)
        self.chart.setMaximumHeight(self.chart_height)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.layout_changed.emit()
        self.chart.updateGeometry()

    def fit_chart_to_window(self):
        self.manual_height = False
        self.chart.setMaximumHeight(16777215)  # Qt's default maximum widget size
        self.chart.setMinimumHeight(self.MIN_CHART_HEIGHT)
        if not self.result.isHidden():
            self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.layout_changed.emit()
        self.chart.updateGeometry()

    def _show_empty(self, message):
        self.result.hide(); self.resize_handle.hide()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.status.setText(message); self.status.setStyleSheet('')
        self.layout_changed.emit()

    def update_result(self, index=None):
        if self.results is not None:
            key = self.picker.currentText().strip()
            if not key:
                self._show_empty("Search for a medication to view its forecast.")
                return
            available = {model_id: results for model_id, results in self.model_results.items() if key in results}
            comparable = comparable_forecast_scores(available, key)
            if key != getattr(self, '_selected_drug', None):
                self._selected_drug = key
                choice = min(comparable, key=comparable.get) if comparable else next(iter(available), None)
                if choice is not None:
                    self.model.blockSignals(True); self.model.setCurrentIndex(self.model.findData(choice)); self.model.blockSignals(False)
            result = self.model_results.get(self.model.currentData(), {}).get(key)
            if not result:
                self._show_empty("No loaded forecast is available for this medication.")
                return
            scores = result['metrics']['validation']['ensemble' if result.get('model_id', 'weighted_arima_es') == 'weighted_arima_es' else result['model_id']]
            rmse = scores.get('rmse')
            dataset = result.get('dataset')
            classification = result.get('category') or (dataset.get('category') if isinstance(dataset, dict) else None)
            detail = f"RMSE {rmse:,.3f}" if rmse is not None else "Validation RMSE unavailable"
            score = comparable.get(self.model.currentData())
            if score is not None:
                lowest = score == min(comparable.values())
                detail += ' · lowest' if lowest else ' · not lowest'
                self.status.setStyleSheet('color: #16824c;' if lowest else 'color: #c43b44;')
            else:
                detail += ' · comparison unavailable'
                self.status.setStyleSheet('')
            code = (dataset or {}).get('final_code') or result.get('final_code') or '—'
            self.status.setText(f"Final_Code: {code} · " + (f"{classification} · {detail}" if classification else detail))
            total = sum(result['values'])
            self.total.setText(f"{total:,.3f}".rstrip('0').rstrip('.'))
            self.chart.set_series(result['history_dates'], result['history'], result['dates'], result['values'])
            self.result.show(); self.resize_handle.show()
            self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum if self.manual_height else QSizePolicy.Policy.Expanding)
            self.layout_changed.emit()
            return
        drug_index = self.picker.currentIndex()
        if drug_index < 0:
            self._show_empty("Search for a drug to view its example forecast.")
            return
        drug = DRUGS[drug_index]
        if not drug.forecast or not self.months:
            self._show_empty("No example forecast is available for this selection.")
            return
        model_index = self.model.currentIndex()
        series = MOCK_OUTPUTS[(drug.code, MODEL_NAMES[model_index])][:self.months]
        self.status.setText(f"{drug.classification} · RMSE {METRICS[model_index][1]:.1f} · example")
        self.total.setText(f"{sum(series):,}")
        self.chart.set_data(drug, self.months, series)
        self.result.show(); self.resize_handle.show()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum if self.manual_height else QSizePolicy.Policy.Expanding)
        self.layout_changed.emit()
