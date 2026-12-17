from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QComboBox,
    QProgressBar, QStackedWidget, QTableView, QHeaderView, QAbstractItemView, QGridLayout,
    QCheckBox, QTableWidget, QTableWidgetItem, QCompleter, QSizePolicy, QToolButton, QFrame)
from ..purchase_reference import matching_references
from ..forecast_models import MODEL_LABELS
from ..mock_data import METRICS, GLOSSARY, FORECAST_MONTHS, MODEL_NAMES, MOCK_OUTPUTS, PERIODS
from ..models.forecast_table import ForecastTableModel
from ..widgets.chart import ForecastChart
from ..widgets.common import label, card, card_layout, scroll_page
from .comparison import drug_picker
from .warehouse import WarehouseBrowser
from PySide6.QtWidgets import QPushButton

class PointerAwareButton(QPushButton):
    """Distinguish mouse activation so keyboard actions remain immediate."""
    pointer_activation = False
    def mouseReleaseEvent(self, event):
        self.pointer_activation = True
        try:
            super().mouseReleaseEvent(event)
        finally:
            self.pointer_activation = False


class InputsPage(QWidget):
    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget(); layout = QVBoxLayout(content); layout.setContentsMargins(24, 24, 24, 24); layout.setSpacing(18)
        self.browser = WarehouseBrowser(); self.browser.setMinimumHeight(500)
        layout.addWidget(self.browser)
        self.glossary = card(); gl = card_layout(self.glossary, 20, 10)
        gl.addWidget(label("Glossary", "sectionTitle"))
        for term, definition in GLOSSARY:
            gl.addWidget(label(term, "term")); gl.addWidget(label(definition, "muted", True))
        layout.addWidget(self.glossary); layout.addStretch()
        outer.addWidget(scroll_page(content))

class ForecastPage(QWidget):
    search_changed = Signal(int)
    compare_requested = Signal()
    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self); outer.setContentsMargins(0,0,0,0)
        content = QWidget(); self.layout = QVBoxLayout(content); self.layout.setContentsMargins(24,24,24,24); self.layout.setSpacing(16)
        self.layout.addWidget(label("FORECASTING / SCENARIOS", "eyebrow"))
        row = QHBoxLayout(); title = QVBoxLayout(); title.setSpacing(4)
        title.addWidget(label("Consumption outlook", "pageTitle"))
        row.addLayout(title, 1)
        actions = QHBoxLayout(); actions.setSpacing(8)
        self.local_compare = QPushButton("Compare panels")
        self.local_compare.setCursor(Qt.CursorShape.PointingHandCursor)
        self.local_compare.clicked.connect(self.compare_requested.emit)
        self.local_compare.hide(); actions.addWidget(self.local_compare)
        self.view_logs = QPushButton("View Logs"); actions.addWidget(self.view_logs)
        self.load_latest_button = QPushButton("Load Latest"); self.load_latest_button.setObjectName("historyButton")
        self.load_latest_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.load_latest_button.setToolTip("Load the active saved forecast without running a model")
        self.run_button = QPushButton("Run forecast  ↗"); self.run_button.setObjectName("primaryButton")
        self.run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_button.setToolTip("Forecast all latest fitted models (Ctrl+Return)")
        actions.addWidget(self.load_latest_button); actions.addWidget(self.run_button)
        row.addLayout(actions); self.layout.addLayout(row)
        settings = card(); settings_layout = card_layout(settings, 16, 8)
        fields = QHBoxLayout(); fields.setSpacing(16)
        drug_field = QVBoxLayout(); drug_field.setSpacing(4)
        drug_field.addWidget(label("DRUG", "eyebrow"))
        self.drug = QComboBox(); self.drug.setAccessibleName("Drug selection")
        self.drug.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.drug.setMinimumContentsLength(12); self.drug.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.drug.setEditable(True); self.drug.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.drug.setPlaceholderText("Search medication…")
        self.drug.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.drug.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.drug.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.drug.setToolTip("Select a medication from the tagged consumption file.")
        drug_field.addWidget(self.drug)
        period_field = QVBoxLayout(); period_field.setSpacing(4)
        period_field.addWidget(label("MONTHS AHEAD", "eyebrow"))
        self.period = QComboBox(); self.period.addItems(PERIODS); self.period.setEditable(True)
        self.period.setInsertPolicy(QComboBox.InsertPolicy.NoInsert); self.period.setValidator(QIntValidator(0, 36, self.period))
        self.period.setCurrentIndex(12); self.period.setAccessibleName("Forecast period")
        self.period.setToolTip("Choose the forecast period for the next run"); period_field.addWidget(self.period)
        self.local_code = label("", "muted", True); self.local_code.setTextFormat(Qt.TextFormat.PlainText)
        self.local_code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.local_code.hide(); drug_field.addWidget(self.local_code)
        fields.addLayout(drug_field, 3); fields.addLayout(period_field, 1)
        settings_layout.addLayout(fields); self.layout.addWidget(settings)
        self.local_cards = QWidget(); self.local_cards_layout = QGridLayout(self.local_cards)
        self.local_cards_layout.setContentsMargins(0, 0, 0, 0); self.local_cards_layout.setSpacing(12)
        self.local_period_card = card(); period_card_layout = card_layout(self.local_period_card, 16, 6)
        period_card_layout.addWidget(label("FORECAST PERIOD", "eyebrow"))
        self.local_period_value = label("—", "periodValue", True)
        self.local_period_value.setAccessibleName("Forecast period")
        period_card_layout.addWidget(self.local_period_value); period_card_layout.addWidget(label("monthly", "muted"))
        self.local_total_card = card(); total_layout = card_layout(self.local_total_card, 16, 6)
        total_layout.addWidget(label("PERIOD TOTAL", "eyebrow"))
        self.local_total_value = label("—", "kpiValue"); self.local_total_value.setAccessibleName("Forecast period total")
        total_layout.addWidget(self.local_total_value); total_layout.addWidget(label("units", "muted"))
        self.local_rmse_card = card(); rmse_layout = card_layout(self.local_rmse_card, 16, 6)
        rmse_layout.addWidget(label("VALIDATION RMSE", "eyebrow"))
        self.local_rmse_value = label("—", "kpiValue"); self.local_rmse_value.setAccessibleName("Validation RMSE")
        rmse_layout.addWidget(self.local_rmse_value)
        self.local_validation_period = label("Validation dates unavailable", "muted", True)
        self.local_validation_period.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.local_validation_period.setAccessibleName("Validation period")
        rmse_layout.addWidget(self.local_validation_period)
        self.local_model_card = card(); model_layout = card_layout(self.local_model_card, 16, 6)
        model_layout.addWidget(label("FORECAST MODEL", "eyebrow"))
        self.local_model_selector = QComboBox(); self.local_model_selector.setAccessibleName("Forecast model")
        self.local_model_selector.setToolTip("Choose a loaded forecast model for this medication.")
        model_layout.addWidget(self.local_model_selector); self.local_model_rmse = label("Validation RMSE unavailable", "muted", True); model_layout.addWidget(self.local_model_rmse)
        self._local_cards = (self.local_period_card, self.local_total_card, self.local_rmse_card, self.local_model_card)
        self._local_card_columns = 0
        self._reflow_local_cards(4)
        self.local_cards.hide(); self.layout.addWidget(self.local_cards)

        self.local_chart_card = card(); local_chart_layout = card_layout(self.local_chart_card, 18, 8)
        local_chart_layout.addWidget(label("Historical & forecast", "sectionTitle"))
        self.local_chart = ForecastChart(); local_chart_layout.addWidget(self.local_chart)
        self.local_chart_card.hide(); self.layout.addWidget(self.local_chart_card)
        self.references = {}
        self.reference_card = card(); reference_layout = card_layout(self.reference_card, 18, 12)
        reference_layout.addWidget(label("Purchase & award reference", "sectionTitle"))
        reference_layout.addWidget(label("Purchasing details matched by item code", "muted", True))
        self.reference_rows = QVBoxLayout(); self.reference_rows.setSpacing(8)
        reference_layout.addLayout(self.reference_rows)
        self.reference_card.hide()
        self.local_result = card(); local_layout = card_layout(self.local_result, 18, 8)
        self.local_grid_toggle = QToolButton(); self.local_grid_toggle.setObjectName("forecastDisclosure"); self.local_grid_toggle.setText("Monthly forecast")
        self.local_grid_toggle.setCheckable(True); self.local_grid_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.local_grid_toggle.setArrowType(Qt.ArrowType.RightArrow); self.local_grid_toggle.setAccessibleName("Monthly forecast")
        self.local_grid_toggle.setToolTip("Show monthly forecast values")
        self.local_grid_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.local_grid_toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        local_layout.addWidget(self.local_grid_toggle)
        self.local_table = QTableWidget(0, 4)
        self.local_table.setHorizontalHeaderLabels(["Period", "Forecast quantity", "SBA classification", "Model"])
        self.local_table.setAccessibleName("Monthly forecast table")
        self.local_table.verticalHeader().hide()
        self.local_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.local_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.local_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.local_table.setMinimumHeight(220)
        local_layout.addWidget(self.local_table); self.local_table.hide()
        self.local_grid_toggle.toggled.connect(self.local_table.setVisible)
        self.local_grid_toggle.toggled.connect(lambda expanded: self._set_disclosure_state(self.local_grid_toggle, expanded))
        self.local_result.hide(); self.layout.addWidget(self.local_result)
        self.layout.addWidget(self.reference_card)
        self.state_stack = QStackedWidget(); self.layout.addWidget(self.state_stack, 1)
        self.idle = self._message("Ready when you are", "Tag a monthly consumption file and fit models, then run a forecast.")
        self.busy = self._message("Preparing results", "Forecasting runs in the background.", True)
        self.empty = self._message("No forecast to display", "No forecast is available for this medication. Run Forecast or load a workbook that includes it.")
        self.state_stack.addWidget(self.idle); self.state_stack.addWidget(self.busy); self.state_stack.addWidget(self.empty)
        ready = QWidget(); ready_layout = QVBoxLayout(ready); ready_layout.setContentsMargins(0,0,0,0); ready_layout.setSpacing(16)
        kpis = QHBoxLayout(); kpis.setSpacing(12); self.kpi_values = []
        period_card = card(); period_layout = card_layout(period_card, 16, 6)
        period_layout.addWidget(label("FORECAST PERIOD", "eyebrow"))
        self.period_value = label("—", "periodValue", True); self.period_value.setAccessibleName("Forecast period")
        period_layout.addWidget(self.period_value); period_layout.addWidget(label("monthly · example", "muted")); kpis.addWidget(period_card, 1)
        for title_text, detail in (("PERIOD TOTAL", "units · example"), ("VALIDATION RMSE", "units · example")):
            box = card(); boxlayout = card_layout(box, 16, 6); boxlayout.addWidget(label(title_text,"eyebrow"))
            value = label("—", "kpiValue"); self.kpi_values.append(value); boxlayout.addWidget(value); boxlayout.addWidget(label(detail,"muted")); kpis.addWidget(box,1)
        self.controls = QWidget(); controls = QHBoxLayout(self.controls); controls.setContentsMargins(0, 0, 0, 0); self.search = drug_picker(); self.search.setToolTip("Search for a sample drug dashboard")
        self.search.currentIndexChanged.connect(self.search_changed.emit); controls.addWidget(self.search, 1)
        self.compare = PointerAwareButton("Compare panels"); self.compare.clicked.connect(self.compare_requested.emit); controls.addWidget(self.compare)
        self.layout.insertWidget(self.layout.indexOf(self.state_stack), self.controls)
        self.controls.hide()
        model_card = card(); model_layout = card_layout(model_card, 16, 6)
        model_header = QHBoxLayout(); model_header.addWidget(label("FORECAST MODEL", "eyebrow")); model_header.addStretch()
        self.model_rmse = label("", "rmseLowest"); self.model_rmse.setAccessibleName("Selected model validation RMSE")
        model_header.addWidget(self.model_rmse); model_layout.addLayout(model_header)
        self.model_selector = QComboBox(); self.model_selector.setAccessibleName("Forecast model")
        lowest_rmse = min(metric[1] for metric in METRICS)
        for name, rmse, *_ in METRICS: self.model_selector.addItem(name + (" · recommended" if rmse == lowest_rmse else ""))
        self.model_selector.setToolTip("Choose an example model; the lowest comparable RMSE is recommended")
        self.model_selector.currentIndexChanged.connect(self.update_model)
        model_layout.addWidget(self.model_selector); model_layout.addWidget(label("Validation RMSE · example", "muted")); kpis.addWidget(model_card, 1)
        self._drug = None; self._months = 0
        ready_layout.addLayout(kpis)
        chart_card = card(); chart_layout = card_layout(chart_card, 18, 8)
        chart_header = QHBoxLayout(); col = QVBoxLayout(); col.addWidget(label("Historical & forecast", "sectionTitle")); col.addWidget(label("Monthly consumption  ·  sample repeats every 6 months", "muted")); chart_header.addLayout(col, 1); chart_header.addStretch()
        self.chart_toggle = QCheckBox("Show chart"); self.chart_toggle.setChecked(True); self.chart_toggle.setToolTip("Show or hide the interactive chart")
        chart_header.addWidget(self.chart_toggle); chart_layout.addLayout(chart_header)
        self.chart = ForecastChart(); self.chart_toggle.toggled.connect(self.chart.setVisible); chart_layout.addWidget(self.chart)
        ready_layout.addWidget(chart_card)
        table_card = card(); table_layout = card_layout(table_card,18,8)
        self.grid_toggle = QToolButton(); self.grid_toggle.setObjectName("forecastDisclosure"); self.grid_toggle.setText("Monthly forecast"); self.grid_toggle.setCheckable(True)
        self.grid_toggle.setAccessibleName("Monthly forecast"); self.grid_toggle.setToolTip("Show monthly forecast values")
        self.grid_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.grid_toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.grid_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon); self.grid_toggle.setArrowType(Qt.ArrowType.RightArrow)
        table_layout.addWidget(self.grid_toggle)
        self.table = QTableView(); self.model = ForecastTableModel(self.table); self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide(); self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(220); self.table.setAccessibleName("Monthly forecast table")
        table_layout.addWidget(self.table); self.table.hide()
        self.grid_toggle.toggled.connect(self.table.setVisible)
        self.grid_toggle.toggled.connect(lambda expanded: self._set_disclosure_state(self.grid_toggle, expanded))
        ready_layout.addWidget(table_card); ready_layout.addStretch()
        self.state_stack.addWidget(ready); outer.addWidget(scroll_page(content))

    @staticmethod
    def _set_disclosure_state(button, expanded):
        button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        button.setToolTip("Hide monthly forecast values" if expanded else "Show monthly forecast values")

    def _set_reference_rows(self, matches, code):
        while self.reference_rows.count():
            item = self.reference_rows.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        if not matches:
            message = "No matching purchase and award reference." if code else "Final_Code unavailable; purchase and award reference cannot be matched."
            self.reference_rows.addWidget(label(message, "muted", True))
            return
        for item in matches:
            row = QFrame(); row.setObjectName("purchaseReferenceRow")
            row_layout = QVBoxLayout(row); row_layout.setContentsMargins(14, 12, 14, 12); row_layout.setSpacing(10)
            row_layout.addWidget(label(f"ITEM CODE  ·  {item['code']}", "referenceCode", True))
            fields = QHBoxLayout(); fields.setSpacing(20)
            for title, value, stretch in (("MPP & MSP", item['mpp_msp'], 1), ("BUYER’S NOTES", item['notes'], 3)):
                column = QVBoxLayout(); column.setSpacing(4)
                column.addWidget(label(title, "eyebrow"))
                text = label(value or "—", "referenceValue", True)
                text.setTextFormat(Qt.TextFormat.PlainText)
                text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                column.addWidget(text); column.addStretch()
                fields.addLayout(column, stretch)
            row_layout.addLayout(fields)
            self.reference_rows.addWidget(row)

    @staticmethod
    def _format_number(value):
        return f"{value:,.3f}".rstrip("0").rstrip(".")

    def _reflow_local_cards(self, columns):
        if columns == self._local_card_columns:
            return
        self._local_card_columns = columns
        for i, widget in enumerate(self._local_cards):
            self.local_cards_layout.addWidget(widget, i // columns, i % columns)
        for i in range(4):
            self.local_cards_layout.setColumnStretch(i, 1 if i < columns else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_local_cards'):
            self._reflow_local_cards(4 if event.size().width() >= 900 else 2)

    def set_local_result(self, result):
        dates, values = result['dates'], result['values']
        start = datetime.fromisoformat(dates[0]).strftime('%b %Y')
        end = datetime.fromisoformat(dates[-1]).strftime('%b %Y')
        self.local_period_value.setText(start if start == end else f"{start} – {end}")
        self.local_total_value.setText(self._format_number(sum(values)))
        scores = result['metrics']['validation']['ensemble' if result.get('model_id', 'weighted_arima_es') == 'weighted_arima_es' else result['model_id']]
        rmse = scores.get('rmse')
        self.local_rmse_value.setText(self._format_number(rmse) if rmse is not None else "—")
        self.local_rmse_value.setToolTip("Validation RMSE" if rmse is not None else "Validation RMSE unavailable")
        model_id = result.get('model_id', '')
        model_name = MODEL_LABELS.get(model_id, str(model_id) if model_id else 'Unavailable')
        if not self.local_model_selector.count():
            self.local_model_selector.blockSignals(True)
            self.local_model_selector.addItem(model_name, model_id)
            self.local_model_selector.blockSignals(False)
        code = (result.get('dataset') or {}).get('final_code') or result.get('final_code') or ''
        self.local_code.setText(f"Final_Code: {code or '—'}"); self.local_code.show()
        matches = matching_references(code, self.references)
        self._set_reference_rows(matches, code)
        self.reference_card.show()
        split = result.get('split') or {}
        start, end = split.get('validation_start'), split.get('validation_end')
        self.local_validation_period.setText(f"{start} to {end}" if start and end else "Validation dates unavailable")
        dataset = result.get('dataset')
        category = result.get('category') or (dataset.get('category') if isinstance(dataset, dict) else None) or '—'
        category = str(category)
        self.local_table.setRowCount(len(values))
        for row, (date, value) in enumerate(zip(dates, values)):
            self.local_table.setItem(row, 0, QTableWidgetItem(date))
            quantity = QTableWidgetItem(f"{value:,.3f}")
            quantity.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.local_table.setItem(row, 1, quantity)
            self.local_table.setItem(row, 2, QTableWidgetItem(category))
            self.local_table.setItem(row, 3, QTableWidgetItem(model_name))
        self.local_chart.set_series(result['history_dates'], result['history'], dates, values)
        self.local_cards.show(); self.local_chart_card.show(); self.local_result.show()
        self.controls.hide(); self.state_stack.hide()

    def clear_local_result(self):
        self.local_cards.hide(); self.local_chart_card.hide(); self.local_result.hide(); self.reference_card.hide(); self.local_code.hide(); self.state_stack.show()

    def _message(self, heading, description, busy=False):
        frame = card(); layout = card_layout(frame, 24, 10); layout.addStretch();
        h = label(heading, "sectionTitle"); h.setAlignment(Qt.AlignmentFlag.AlignCenter); layout.addWidget(h)
        d = label(description, "muted", True); d.setAlignment(Qt.AlignmentFlag.AlignCenter); layout.addWidget(d)
        if busy:
            progress = QProgressBar(); progress.setRange(0,0); progress.setTextVisible(False); progress.setMaximumWidth(260)
            layout.addWidget(progress, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(); return frame

    def set_state(self, state):
        self.state_stack.setCurrentIndex({"idle":0,"busy":1,"empty":2,"ready":3}[state])
        self.controls.setVisible(state in ("ready", "empty"))

    def set_result(self, drug, months):
        self._drug, self._months = drug, months
        self.update_model()

    def update_model(self, index=None):
        if self._drug is None: return
        name = MODEL_NAMES[self.model_selector.currentIndex()]
        forecast = MOCK_OUTPUTS[(self._drug.code, name)][:self._months]
        self.kpi_values[0].setText(f"{sum(forecast):,}")
        period = FORECAST_MONTHS[0] if len(forecast) == 1 else f"{FORECAST_MONTHS[0]} – {FORECAST_MONTHS[len(forecast) - 1]}"
        self.period_value.setText(period)
        rmse = METRICS[self.model_selector.currentIndex()][1]
        lowest = rmse == min(metric[1] for metric in METRICS)
        self.kpi_values[1].setText(f"{rmse:.1f}")
        self.model_rmse.setText(f"RMSE {rmse:.1f}" + (" · Lowest" if lowest else ""))
        self.model_rmse.setObjectName("rmseLowest" if lowest else "rmseOther")
        self.model_rmse.style().unpolish(self.model_rmse); self.model_rmse.style().polish(self.model_rmse)
        self.model.set_rows([(FORECAST_MONTHS[i], val, self._drug.classification, name) for i, val in enumerate(forecast)])
        self.chart.set_data(self._drug, self._months, forecast)

class ModelWorkflowPage(QWidget):
    """Explain a planned stage without pretending to run a model."""
    def __init__(self, fitting=False):
        super().__init__()
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget(); layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 24, 24, 24); layout.setSpacing(16)
        layout.addWidget(label("MODEL LIFECYCLE", "eyebrow"))
        title = "Model fitting" if fitting else "Hyperparameter fine-tuning"
        layout.addWidget(label(title, "pageTitle"))
        description = ("Fit selected drugs using their tuned settings to prepare a model version for forecasting." if fitting else
                       "Find model settings for one drug, a selection of drugs, or all drugs using historical validation.")
        layout.addWidget(label(description, "muted", True))
        panel = card(); body = card_layout(panel, 20, 12)
        body.addWidget(label("COMING SOON", "eyebrow"))
        body.addWidget(label("Fitting workflow" if fitting else "Fine-tuning workflow", "sectionTitle"))
        if fitting:
            steps = ("1  Select the drugs and tuned settings to fit.",
                     "2  Fit model state from consumption history and review any failures.",
                     "3  Save a complete model version, carrying forward unchanged drug records.")
        else:
            steps = ("1  Select one, several, or all drugs from the uploaded workbook.",
                     "2  Tune model settings against historical validation data.",
                     "3  Save the results; fitting is required before forecasting with new settings.")
        for step in steps:
            body.addWidget(label(step, None, True))
        body.addWidget(label("This workflow is planned and is not connected to model services yet.", "notice", True))
        layout.addWidget(panel); layout.addStretch(); outer.addWidget(scroll_page(content))
