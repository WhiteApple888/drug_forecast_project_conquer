"""Validation and training comparisons for loaded forecast results."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QPushButton, QSizePolicy,
    QHBoxLayout, QHeaderView, QStackedWidget, QTableView, QVBoxLayout, QWidget)

from ..models.metrics_table import MetricsTableModel, metric_rows
from ..widgets.common import card, card_layout, label, scroll_page
from ..widgets.metrics_chart import MetricsChart


class MetricsPage(QWidget):
    def __init__(self):
        super().__init__()
        self.results = {}
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget(); layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 8, 20, 8); layout.setSpacing(8)
        layout.addWidget(label("Compare model metrics", "pageTitle"))
        search_row = QHBoxLayout(); search_row.addWidget(label("DRUG", "eyebrow"))
        self.search = QComboBox(); self.search.setEditable(True)
        self.search.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.search.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.search.setMinimumContentsLength(12)
        self.search.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.search.setPlaceholderText("Search drug identifier…")
        self.search.lineEdit().setPlaceholderText("Search drug identifier…")
        self.search.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.search.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.search.setAccessibleName("Search drug metrics")
        self.search.setToolTip("Search medications by identifier")
        self.search.setMinimumWidth(180); self.search.setMaximumWidth(450)
        search_row.addWidget(self.search, 1); search_row.addStretch(1); layout.addLayout(search_row)
        self.drug_detail = label("", "muted", True); layout.addWidget(self.drug_detail)

        comparison = card(); box = card_layout(comparison, 10, 6)
        heading = QHBoxLayout(); heading.addWidget(label("Model comparison", "sectionTitle"), 1)
        self.table_button = QPushButton("Table view"); self.chart_button = QPushButton("Chart view")
        for button in (self.table_button, self.chart_button):
            button.setCheckable(True); button.setObjectName("viewButton"); heading.addWidget(button)
        box.addLayout(heading)
        box.addWidget(label("Lower is better · percentages shown as % · compare validation on matching dates and horizon", "muted", True))
        self.views = QStackedWidget()
        self.model = MetricsTableModel(self)
        self.training_model = MetricsTableModel(self)
        self.table_view = QWidget(); tables = QVBoxLayout(self.table_view)
        tables.setContentsMargins(0, 0, 0, 0); tables.setSpacing(4)
        tables.addWidget(label("Validation", "sectionTitle"))
        self.table = self._make_table(self.model, "Forecast model validation metrics")
        tables.addWidget(self.table)
        tables.addWidget(label("Training", "sectionTitle"))
        self.training_table = self._make_table(self.training_model, "Forecast model training metrics")
        tables.addWidget(self.training_table); tables.addStretch()
        self.chart = MetricsChart()
        self.empty = label("", "muted", True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter); self.empty.setMinimumHeight(220)
        self.views.addWidget(self.table_view); self.views.addWidget(self.chart); self.views.addWidget(self.empty)
        box.addWidget(self.views, 1); layout.addWidget(comparison, 1)
        self.scroll = scroll_page(content); outer.addWidget(self.scroll)
        self._view = 0
        self.table_button.clicked.connect(lambda: self.set_view(0))
        self.chart_button.clicked.connect(lambda: self.set_view(1))
        self.search.currentIndexChanged.connect(self.update_drug)
        self.search.editTextChanged.connect(self.update_drug)
        self.update_drug()

    @staticmethod
    def _make_table(model, name):
        table = QTableView(); table.setModel(model); table.setAccessibleName(name)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().hide(); table.verticalHeader().setDefaultSectionSize(25)
        table.horizontalHeader().setFixedHeight(30)
        table.setMinimumHeight(183); table.setMaximumHeight(183)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        return table

    def set_results(self, results, medication_keys):
        """Receive the same loaded result snapshot and catalog as Forecasting."""
        selected = self.search.currentData()
        text = self.search.currentText()
        had_choices = self.search.count() > 0
        keys = sorted(set(medication_keys) | {key for records in results.values() for key in records}, key=str.casefold)
        self.results = results
        self.search.blockSignals(True)
        self.search.clear()
        for key in keys:
            self.search.addItem(key, key)
        index = self.search.findData(selected) if selected is not None else -1
        if index < 0 and text:
            matches = [i for i in range(self.search.count()) if self.search.itemText(i) == text]
            if len(matches) == 1:
                index = matches[0]
        if index >= 0 and text == self.search.itemText(index):
            self.search.setCurrentIndex(index)
        elif text:
            self.search.setCurrentIndex(-1); self.search.setEditText(text)
        elif keys and not had_choices:
            self.search.setCurrentIndex(0)
        else:
            self.search.setCurrentIndex(-1)
        self.search.blockSignals(False)
        self.update_drug()

    def update_drug(self, *_):
        text = self.search.currentText().strip()
        index = self.search.currentIndex()
        key = self.search.itemData(index) if index >= 0 and text == self.search.itemText(index) else None
        # Exact typed identifiers can be selected without requiring a mouse.
        if key is None and text:
            matches = [i for i in range(self.search.count()) if self.search.itemText(i).casefold() == text.casefold()]
            if len(matches) == 1:
                key = self.search.itemData(matches[0])
        has_results = any(key in records for records in self.results.values()) if key is not None else False
        codes = {(record.get('dataset') or {}).get('final_code') or record.get('final_code')
                 for records in self.results.values() if (record := records.get(key))}
        codes.discard(None); codes.discard('')
        self.drug_detail.setText(f"{key} · Final_Code: {', '.join(sorted(codes)) if codes else '—'}" if key is not None else "Choose a medication to compare its model metrics.")
        validation = metric_rows(self.results, key, 'validation') if has_results else []
        training = metric_rows(self.results, key, 'training') if has_results else []
        available = any(value is not None for _, values in validation + training for value in values)
        self.model.set_rows(validation if available else [])
        self.training_model.set_rows(training if available else [])
        self.chart.set_data(self.model.rows, self.training_model.rows)
        if key is None and text:
            matches = any(text.casefold() in self.search.itemText(i).casefold() for i in range(self.search.count()))
            message = ("Choose a medication from the search results." if matches else
                       "No matching medication. Choose a drug from the search results.")
        elif not any(self.results.values()):
            message = "No forecast results are loaded. Use Load Latest or run a forecast."
        elif key is None:
            message = "Choose a medication to see its metrics."
        else:
            message = "No metrics are available for this medication."
        self.empty.setText(message)
        self.table_button.setEnabled(available); self.chart_button.setEnabled(available)
        self.set_view(self._view)

    def set_view(self, view):
        self._view = view
        self.views.setCurrentIndex(view if self.model.rows else 2)
        self.table_button.setChecked(view == 0); self.chart_button.setChecked(view == 1)
