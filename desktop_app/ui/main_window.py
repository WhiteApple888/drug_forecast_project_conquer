from pathlib import Path
from datetime import datetime
from math import isfinite
from PySide6.QtCore import Qt, Slot, QTimer
from PySide6.QtGui import QAction, QKeySequence, QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QFrame, QPushButton, QStackedWidget, QGridLayout, QDialog, QPlainTextEdit, QStatusBar)
from ..controller import ForecastController
from ..widgets.common import enable_table_copy, label
from ..widgets.chart import HISTORY_COLOR
from .pages import InputsPage, ForecastPage
from .metrics import MetricsPage
from .alerts import AlertsPage
from .contract_renewal import ContractRenewalPage
from .data_preparation import DataPreparationPage
from .comparison import ComparisonOverlay
from .fitting import ModelFittingPage, FittingDialog, FittingToast, MODEL_NAMES
from .model_settings import ModelSettingsDialog
from ..model_settings import ModelSettings
from .forecast_models import ForecastModelsDialog
from .run_history import RunHistoryDialog
from ..run_logs import make_report
from ..forecast_models import MODEL_LABELS, comparable_forecast_scores
from ..fitting import FittingController, LocalForecastController
from forecast_core.models.weighted_arima_es import MODEL_LABEL

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        enable_table_copy()
        self.setWindowTitle("Project Conquer · Forecast workspace")
        self.resize(1440, 920)
        self.controller = ForecastController(self)
        self.dark = False
        root = QWidget(); self.setCentralWidget(root)
        shell = QHBoxLayout(root); shell.setContentsMargins(0,0,0,0); shell.setSpacing(0)
        sidebar = QFrame(); self.sidebar = sidebar; self.collapsed = False; sidebar.setObjectName("sidebar"); sidebar.setMinimumWidth(240); sidebar.setMaximumWidth(270)
        side = QVBoxLayout(sidebar); side.setContentsMargins(18,24,18,20); side.setSpacing(8)
        self.brand = label("Project Conquer", "brand"); self.side_caption = label("FORECAST WORKSPACE", "eyebrow")
        self.brand_mark = label("", "brandMark"); self.brand_mark.setPixmap(QPixmap(str(Path(__file__).resolve().parents[1] / "assets/conquer-mark.svg")).scaled(36, 36, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        brand_text = QVBoxLayout(); brand_text.setSpacing(2); brand_text.addWidget(self.brand); brand_text.addWidget(self.side_caption)
        brand_row = QHBoxLayout(); brand_row.setSpacing(10); brand_row.addWidget(self.brand_mark); brand_row.addLayout(brand_text, 1)
        self.sidebar_toggle = QPushButton("‹"); self.sidebar_toggle.setObjectName("sidebarToggle"); self.sidebar_toggle.setAccessibleName("Collapse sidebar"); self.sidebar_toggle.setToolTip("Collapse sidebar"); self.sidebar_toggle.clicked.connect(self.toggle_sidebar); brand_row.addWidget(self.sidebar_toggle)
        self.sidebar_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        side.addLayout(brand_row)
        side.addSpacing(20)
        self.side_section = label("WORKSPACE", "eyebrow"); side.addWidget(self.side_section); side.addSpacing(6)
        self.nav = []
        self.nav_names = ("Data Preparation", "Data Warehouse", "Forecasting", "Metrics", "Hyperparameters", "Model Fitting", "Contract Renewal / Extension", "Alerts")
        for index, text in enumerate(self.nav_names):
            button = QPushButton(text); button.setObjectName("navButton"); button.setCheckable(True)
            button.setToolTip(f"Open {text} (Alt+{index+1})")
            button.setIcon(QIcon(str(Path(__file__).resolve().parents[1] / "assets" / ("book.svg", "database.svg", "chart.svg", "book.svg", "database.svg", "chart.svg", "renewal.svg", "alert.svg")[index])))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda checked=False, i=index: self.navigate(i))
            side.addWidget(button); self.nav.append(button)
        side.addStretch(); shell.addWidget(sidebar)
        main = QWidget(); main_layout = QVBoxLayout(main); main_layout.setContentsMargins(0,0,0,0); main_layout.setSpacing(0)
        header = QFrame(); header.setObjectName("header"); h = QGridLayout(header); h.setContentsMargins(24,12,24,12); h.setHorizontalSpacing(10); h.setVerticalSpacing(8)
        heading = QVBoxLayout(); heading.setSpacing(2); heading.addWidget(label("WORKSPACE  /  OVERVIEW", "eyebrow")); heading.addWidget(label("Forecast planning", "headerTitle")); h.addLayout(heading, 0, 0); h.setColumnStretch(1, 1)
        self.theme = QPushButton("◐  Dark mode"); self.theme.setToolTip("Switch color theme (Ctrl+Shift+T)")
        self.theme.setCursor(Qt.CursorShape.PointingHandCursor)
        h.addWidget(self.theme, 0, 2)
        main_layout.addWidget(header)
        self.pages = QStackedWidget(); self.preparation = DataPreparationPage(); self.inputs = InputsPage(); self.forecast = ForecastPage(); self.metrics = MetricsPage(); self.alerts = AlertsPage(); self.contract_renewal = ContractRenewalPage()
        self.period = self.forecast.period
        self.run_button = self.forecast.run_button
        self.load_latest_button = self.forecast.load_latest_button
        self.tuning = ModelFittingPage(tuning=True); self.fitting = ModelFittingPage()
        self.fitting_controller = FittingController(self)
        self.local_controller = LocalForecastController(self)
        self.local_operation = None
        self._metrics_tag_refresh = False
        self._renewal_forecast_pending = False
        self._renewal_forecast_loading = False
        self.contract_renewal.files_ready.connect(self._queue_renewal_forecast)
        self.alerts.files_ready.connect(self._queue_renewal_forecast)
        self.catalog_controller = LocalForecastController(self)
        self.catalog_controller.result.connect(self._catalog_result)
        self.catalog_controller.outcome.connect(self._catalog_outcome)
        self.catalog_controller.stopped.connect(self._catalog_stopped)
        self.catalog_dataset = None; self.catalog_keys = []; self.catalog_codes = {}; self.catalog_pending = None
        self.forecast_results = {}
        self.forecast_results_by_model = {}
        self._selected_forecast_model = 'weighted_arima_es'
        self.local_controller.progress.connect(self._local_progress)
        self.local_controller.current.connect(self._local_current)
        self.local_controller.result.connect(self._local_result)
        self.local_controller.outcome.connect(self._local_outcome)
        self.local_controller.stopped.connect(self._local_stopped)
        self.local_controller.log_warning.connect(self._log_warning)
        self.fitting_toast = None; self.fitting_dialog = None; self.fitting_model = None; self.fitting_page = None
        self.comparison_overlay = None
        self.comparison_state = None
        self._close_after_fitting = False
        self.fitting.model_selected.connect(self.open_fitting_dialog)
        self.tuning.model_selected.connect(self.open_tuning_dialog)
        self.model_settings = ModelSettings()
        self.fitting.run_all_requested.connect(lambda: self._run_all(self.fitting))
        self.tuning.run_all_requested.connect(lambda: self._run_all(self.tuning))
        self.preparation.view_logs.clicked.connect(lambda: self._view_logs(self.preparation, 'data_preparation'))
        self.preparation.log_warning.connect(self._log_warning)
        self.forecast.view_logs.clicked.connect(lambda: self._view_logs(self.forecast, 'forecasting'))
        self.fitting.view_logs.clicked.connect(lambda: self._view_logs(self.fitting, 'fitting'))
        self.tuning.view_logs.clicked.connect(lambda: self._view_logs(self.tuning, 'tuning'))
        self.fitting_controller.progress.connect(self.update_fitting_progress)
        self.fitting_controller.outcome.connect(self.finish_fitting)
        self.fitting_controller.stopped.connect(self.fitting_stopped)
        self.inputs.browser.artifact_stopped.connect(self._artifact_stopped)
        self.inputs.browser.transfer_stopped.connect(self._artifact_stopped)
        self.inputs.browser.warehouse_imported.connect(self._warehouse_imported)
        self.inputs.browser.artifact_changed.connect(self._model_tag_changed)
        for page in (self.preparation, self.inputs, self.forecast, self.metrics, self.tuning, self.fitting, self.contract_renewal, self.alerts): self.pages.addWidget(page)
        main_layout.addWidget(self.pages,1)
        self._status_bar = QStatusBar(main); self._status_bar.setSizeGripEnabled(False)
        main_layout.addWidget(self._status_bar); shell.addWidget(main,1)
        self.inputs.browser.tags_changed.connect(self._warehouse_changed)
        self._warehouse_changed(self.inputs.browser.tagged_paths())
        self.forecast.drug.currentIndexChanged.connect(self._display_forecast)
        self.forecast.drug.editTextChanged.connect(self._display_forecast)
        self.forecast.local_model_selector.currentIndexChanged.connect(self._forecast_model_changed)
        self.period.currentIndexChanged.connect(lambda i: self.controller.update_selection(period=i))
        self.period.lineEdit().editingFinished.connect(self.commit_period)
        self.theme.clicked.connect(self.toggle_theme); self.run_button.clicked.connect(self.run_forecast)
        self.load_latest_button.clicked.connect(self.load_latest)
        self.forecast.search_changed.connect(self.search_drug)
        self.forecast.compare_requested.connect(self.open_comparison)
        self.controller.selection_changed.connect(self.refresh_selection)
        self.controller.state_changed.connect(self.update_state)
        self.controller.result_ready.connect(self.show_result)
        self._shortcut("Ctrl+Return", self.run_forecast)
        self._shortcut("Ctrl+Shift+T", self.toggle_theme)
        for i in range(len(self.nav)): self._shortcut(f"Alt+{i+1}", lambda checked=False, n=i: self.navigate(n))
        QWidget.setTabOrder(self.theme,self.load_latest_button); QWidget.setTabOrder(self.load_latest_button,self.run_button); QWidget.setTabOrder(self.run_button,self.period)
        self.navigate(2); self.refresh_selection(); self.update_state("idle"); self.apply_theme()

    def statusBar(self):
        return self._status_bar

    def commit_period(self):
        text = self.period.currentText().strip()
        if text.isdigit() and 0 <= int(text) <= 36:
            self.period.setCurrentIndex(int(text))
        else:
            self.period.setCurrentIndex(self.controller.period_index)
            self.period.setEditText(str(self.controller.period_index))

    def toggle_sidebar(self):
        self.collapsed = not self.collapsed
        self.sidebar.setMinimumWidth(60 if self.collapsed else 240); self.sidebar.setMaximumWidth(70 if self.collapsed else 270)
        for item in (self.side_caption, self.side_section): item.setVisible(not self.collapsed)
        self.brand.setVisible(not self.collapsed); self.brand_mark.setVisible(not self.collapsed)
        self.sidebar_toggle.setText("›" if self.collapsed else "‹")
        self.sidebar_toggle.setToolTip("Expand sidebar" if self.collapsed else "Collapse sidebar")
        self.sidebar_toggle.setAccessibleName(self.sidebar_toggle.toolTip())
        for button, text in zip(self.nav, self.nav_names):
            button.setText("" if self.collapsed else text)

    def search_drug(self, index):
        if index < 0 or self.controller.state not in ("ready", "empty"): return
        self.forecast.drug.setCurrentIndex(index)
        if self.controller.drug.forecast and self.controller.months > 0:
            self.show_result(self.controller.drug); self.controller._set_state("ready")
        else:
            self.controller._set_state("empty")

    def open_comparison(self):
        if self.comparison_overlay is not None or self.fitting_dialog is not None:
            return
        overlay = ComparisonOverlay(self.controller.months, self.dark, self,
                                    results=dict(self.forecast_results), medications=self.catalog_keys, model_results={**self.forecast_results_by_model, **({self._selected_forecast_model: self.forecast_results} if self.forecast_results else {})})
        if self.comparison_state is not None:
            overlay.restore_state(self.comparison_state)
        self.comparison_overlay = overlay
        overlay.finished.connect(self._comparison_closed)
        overlay.open()

    @Slot(int)
    def _comparison_closed(self, result):
        overlay = self.comparison_overlay
        self.comparison_state = overlay.save_state()
        self.comparison_overlay = None
        overlay.deleteLater()

    def _shortcut(self, key, handler):
        action = QAction(self); action.setShortcut(QKeySequence(key))
        action.triggered.connect(lambda checked=False: handler() if self.fitting_dialog is None and self.comparison_overlay is None and self.alerts.overlay is None and self.contract_renewal.overlay is None else None)
        self.addAction(action)

    def navigate(self, index):
        self.pages.setCurrentIndex(index)
        for i, button in enumerate(self.nav): button.setChecked(i == index)

    def open_fitting_dialog(self, model):
        self._open_model_dialog(model, self.fitting)

    def open_tuning_dialog(self, model):
        self._open_model_dialog(model, self.tuning)

    def _open_model_dialog(self, model, page):
        if self.fitting_controller.busy or self.local_controller.busy or self.fitting_dialog is not None or self.comparison_overlay is not None:
            return
        if model in MODEL_LABELS.values():
            model_id = next(key for key, name in MODEL_LABELS.items() if name == model)
            try:
                dialog = ModelSettingsDialog(self, model_id, model, self.model_settings, tuning=page is self.tuning)
            except ValueError as exc:
                self.statusBar().showMessage(str(exc), 15000); return
            self.fitting_dialog = dialog
            dialog.finished.connect(lambda result: self._settings_finished(dialog, page, result, model))
            dialog.open()
            return
        dialog = FittingDialog(self, model, tuning=page is self.tuning)
        self.fitting_dialog = dialog
        dialog.finished.connect(lambda result: self._fitting_dialog_finished(dialog, model, page, result))
        dialog.open()
        dialog.search.setFocus()

    def _settings_finished(self, dialog, page, result, model):
        self.fitting_dialog = None
        dialog.deleteLater()
        if result != QDialog.DialogCode.Accepted: return
        if not self.catalog_dataset:
            self.statusBar().showMessage('Tag one monthly consumption dataset in Data Warehouse first.', 12000); return
        if not self.catalog_keys:
            self.statusBar().showMessage('The tagged dataset has no medications, or its catalog is still loading.', 12000); return
        picker = FittingDialog(self, model, medications=self.catalog_keys, tuning=page is self.tuning, local=True)
        self.fitting_dialog = picker
        picker.finished.connect(lambda code: self._local_dialog_finished(picker, page, code, model))
        picker.open(); picker.search.setFocus()

    def _run_all(self, page):
        if self.local_controller.busy or self.fitting_controller.busy or self.fitting_dialog is not None or self.comparison_overlay is not None: return
        if not self.catalog_dataset:
            self.statusBar().showMessage('Tag one monthly consumption dataset in Data Warehouse first.', 12000); return
        if not self.catalog_keys:
            self.statusBar().showMessage('The tagged dataset has no medications, or its catalog is still loading.', 12000); return
        ids = [next(key for key, value in MODEL_LABELS.items() if value == name) for name in MODEL_NAMES]
        try:
            settings = {key: (self.model_settings.load(key) if page is self.tuning else self.model_settings.load_fitting(key)) for key in ids}
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 15000); return
        self.fitting_model = None; self.fitting_page = page
        self._start_local('all_tune' if page is self.tuning else 'all_fit', {'dataset': self.catalog_dataset, 'root': str(self.inputs.browser.root), 'model_ids': ids, 'keys': list(self.catalog_keys), 'settings': settings})

    def _view_logs(self, page, operation):
        dialog = RunHistoryDialog(self, operation)
        self.run_history = dialog
        dialog.finished.connect(lambda: (page.view_logs.setFocus(), dialog.deleteLater()))
        dialog.open()

    @Slot(str)
    def _log_warning(self, message):
        from PySide6.QtWidgets import QMessageBox
        self.statusBar().showMessage(message, 30000)
        box = QMessageBox(QMessageBox.Icon.Warning, 'Could not save run log', message, QMessageBox.StandardButton.Ok, self)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose); box.open()

    def _fitting_dialog_finished(self, dialog, model, page, result):
        medications = dialog.selected_medications() if result == dialog.DialogCode.Accepted else []
        self.fitting_dialog = None
        dialog.deleteLater()
        if not medications:
            return
        if self.fitting_toast is not None:
            self.fitting_toast.deleteLater()
        self.fitting_model = model; self.fitting_page = page
        self.fitting_toast = FittingToast(self, model, len(medications), tuning=page is self.tuning)
        toast = self.fitting_toast
        toast.destroyed.connect(lambda: self._toast_destroyed(toast))
        self.fitting_toast.cancel_requested.connect(self.fitting_controller.cancel)
        self.fitting_toast.show(); self._position_fitting_toast()
        self.fitting.set_busy(True); self.tuning.set_busy(True)
        page.set_status(model, "Fine-tuning…" if page is self.tuning else "Fitting…")
        self.fitting_controller.start(medications)

    def _local_dialog_finished(self, dialog, page, result, model=MODEL_LABEL):
        model_id = next(key for key, name in MODEL_LABELS.items() if name == model)
        keys = dialog.selected_medications() if result == dialog.DialogCode.Accepted else []
        inputs = {'dataset': self.catalog_dataset, 'keys': keys, 'root': str(self.inputs.browser.root), 'output_dir': str(self.inputs.browser.root / 'model_parameters' / model_id), 'model_id': model_id} if keys else None
        self.fitting_dialog = None
        dialog.deleteLater()
        if inputs:
            try:
                if page is self.tuning: inputs['settings'] = self.model_settings.load(model_id)
                else: inputs['fitting_window'] = self.model_settings.load_fitting(model_id)
            except ValueError as exc:
                self.statusBar().showMessage(str(exc), 15000); return
            self.fitting_model = model; self.fitting_page = page
            self._start_local('batch_tune' if page is self.tuning else 'batch_fit', inputs)

    def _start_local(self, operation, inputs):
        if self.local_controller.busy or self.fitting_controller.busy:
            return False
        if self.inputs.browser.artifact_task is not None or self.inputs.browser.transfer_task is not None:
            self.statusBar().showMessage('Wait for the warehouse operation to finish.', 8000)
            return False
        inputs = dict(inputs)
        inputs.setdefault('codes', dict(self.catalog_codes))
        self.local_operation = operation
        self._local_started_at = datetime.now().astimezone()
        self._local_inputs = inputs
        self._prediction_succeeded = False
        self.inputs.browser.model_updates_busy = True
        if self.fitting_toast is not None: self.fitting_toast.deleteLater()
        self.fitting_toast = FittingToast(self, 'All models' if operation.startswith('all_') else MODEL_LABELS.get(inputs.get('model_id'), MODEL_LABEL), 1, tuning=operation in ('tune', 'batch_tune', 'all_tune'))
        toast = self.fitting_toast
        toast.destroyed.connect(lambda: self._toast_destroyed(toast))
        toast.detail.setText('Local work; cancellation takes effect between fits')
        if operation in ('predict', 'batch_predict', 'load_forecast', 'multi_predict', 'load_forecasts'):
            toast.title.setText('Forecast in progress')
            toast.message.setText('Loading saved forecast…' if operation in ('load_forecast', 'load_forecasts') else 'Calculating local forecast…')
        elif operation == 'fit':
            toast.message.setText(f"Fitting {inputs['key']} on its full history…")
        toast.cancel_requested.connect(self.local_controller.cancel)
        if operation not in ('tune', 'batch_tune'): toast.progress.setRange(0, 0)
        toast.show(); self._position_fitting_toast()
        self.fitting.set_busy(True); self.tuning.set_busy(True)
        for widget in (self.run_button, self.load_latest_button, self.period, self.forecast.drug, self.forecast.local_compare, self.forecast.local_model_selector): widget.setEnabled(False)
        if operation in ('tune', 'fit', 'batch_tune', 'batch_fit'):
            self.fitting_page.set_status(self.fitting_model or MODEL_LABEL, 'Fine-tuning…' if operation in ('tune', 'batch_tune') else 'Fitting…')
        return self.local_controller.start(operation, inputs)

    @Slot(int, int)
    def _local_progress(self, completed, total):
        if self.fitting_toast:
            self.fitting_toast.progress.setRange(0, total)
            self.fitting_toast.progress.setValue(completed)
            unit = 'models' if self.local_operation in ('multi_predict', 'load_forecasts') else 'medications'
            if self.local_operation.startswith('all_'):
                self.fitting_toast.detail.setText(f'{completed}/{total} model–medication pairs processed')
            else: self.fitting_toast.message.setText(f'Processing {unit} ({completed}/{total})')

    @Slot(str, str)
    def _local_current(self, model_id, key):
        if self.fitting_toast:
            self.fitting_toast.message.setText(f'{MODEL_LABELS.get(model_id, model_id)} · {key}')

    @Slot(object)
    def _local_result(self, result):
        if self.local_operation in ('all_tune', 'all_fit'):
            if self.local_operation == 'all_fit':
                for model_id, _ in result['successes']:
                    self.forecast_results_by_model.pop(model_id, None)
                self.forecast_results = self.forecast_results_by_model.get(self._selected_forecast_model, {})
                self._display_forecast(); self._refresh_metrics()
            operation = 'tuning' if self.local_operation == 'all_tune' else 'fitting'
            report = make_report(operation, self._local_started_at, self._local_inputs['model_ids'], self._local_inputs.get('keys', []), result)
            dialog = RunHistoryDialog(self, operation, report); dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.open(); self.run_all_summary = dialog
        if self.local_operation == 'batch_fit' and result['successes']:
            changed_model = next(key for key, name in MODEL_LABELS.items() if name == self.fitting_model)
            self.forecast_results_by_model.pop(changed_model, None)
            if self._selected_forecast_model == changed_model:
                self.forecast_results = {}
                self._display_forecast()
            self._refresh_metrics()
        if self.local_operation in ('multi_predict', 'load_forecasts'):
            self.forecast.references = result.get('references', {})
            models = result['models']
            self._prediction_succeeded = bool(models)
            for model_id in result['attempted_models']:
                self.forecast_results_by_model.pop(model_id, None)
            self.forecast_results_by_model.update(models)
            if models:
                self._selected_forecast_model = next(iter(models))
            self.forecast_results = self.forecast_results_by_model.get(self._selected_forecast_model, {})
            self._populate_forecast_drugs(prefer_result=bool(models))
            self._display_forecast()
            self._refresh_metrics()
            if models and not self._metrics_tag_refresh and not self._renewal_forecast_loading: self.navigate(2)
        if self.local_operation in ('batch_predict', 'load_forecast'):
            self._prediction_succeeded = bool(result['successes'])
            if result['successes']:
                self.forecast_results = result['successes']
                self.forecast_results_by_model[self._selected_forecast_model] = self.forecast_results
                self._populate_forecast_drugs(prefer_result=True)
                self._display_forecast()
                self._refresh_metrics()
                self.navigate(2)

    @Slot(str, str)
    def _local_outcome(self, state, message):
        if self.local_operation in ('tune', 'fit', 'batch_tune', 'batch_fit'):
            self.fitting_page.set_status(self.fitting_model or MODEL_LABEL, {'completed': 'Last run: completed', 'cancelled': 'Last run: cancelled', 'error': 'Last run: failed'}[state])
        if self.fitting_toast:
            self.fitting_toast.finish(state, message)
            if self.local_operation in ('batch_predict', 'load_forecast', 'multi_predict', 'load_forecasts'):
                title = {'completed': 'Forecast ready', 'cancelled': 'Forecast cancelled', 'error': 'Forecast failed'}[state]
                if state == 'error' and self._prediction_succeeded: title = 'Forecast completed with errors'
                self.fitting_toast.title.setText(title)
            self.fitting_toast.message.setText(message)
            self.fitting_toast.detail.setText('Local workflow')
            self._position_fitting_toast()
        self.statusBar().showMessage(message, 10000)

    @Slot()
    def _local_stopped(self):
        self._metrics_tag_refresh = False
        self._renewal_forecast_loading = False
        self.inputs.browser.model_updates_busy = False
        if self.inputs.browser.current_category == 'Model Parameters':
            self.inputs.browser.refresh_model_tags()
        self.fitting.set_busy(False); self.tuning.set_busy(False)
        for widget in (self.run_button, self.load_latest_button, self.period, self.forecast.drug, self.forecast.local_compare, self.forecast.local_model_selector): widget.setEnabled(True)
        if self.inputs.browser.current_category == 'Forecast Results':
            self.inputs.browser.refresh_forecast_tags()
        if self._close_after_fitting: QTimer.singleShot(0, self.close)
        else: self._start_renewal_forecast()

    def _toast_destroyed(self, toast):
        if toast is self.fitting_toast:
            self.fitting_toast = None

    def _position_fitting_toast(self):
        if self.fitting_toast is not None:
            toast = self.fitting_toast
            toast.adjustSize()
            toast.move(max(0, self.width() - toast.width() - 22), max(0, self.height() - toast.height() - 22))
            toast.raise_()

    @Slot(int, int)
    def update_fitting_progress(self, completed, total):
        if self.fitting_toast is not None:
            self.fitting_toast.set_progress(completed, total)

    @Slot(str, str)
    def finish_fitting(self, state, message):
        self.fitting_page.set_status(self.fitting_model or MODEL_LABEL, {"completed": "Last run: completed", "cancelled": "Last run: cancelled", "error": "Last run: failed"}[state])
        if self.fitting_toast is not None:
            self.fitting_toast.finish(state, message)
            self._position_fitting_toast()

    @Slot()
    def fitting_stopped(self):
        self.fitting.set_busy(False); self.tuning.set_busy(False)
        if self._close_after_fitting:
            QTimer.singleShot(0, self.close)
        else: self._start_renewal_forecast()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "preparation"):
            self.preparation.position_toast()
        if hasattr(self, "fitting_toast"):
            self._position_fitting_toast()

    def closeEvent(self, event):
        if isinstance(self.fitting_dialog, ModelSettingsDialog) and not self.fitting_dialog._save():
            event.ignore()
            return
        if self.inputs.browser.transfer_task is not None:
            self._close_after_fitting = True
            self.inputs.browser.transfer_task.cancelled.set()
            self.statusBar().showMessage('Waiting for the warehouse transfer to finish…')
            event.ignore()
            return
        if self.inputs.browser.artifact_task is not None:
            self._close_after_fitting = True
            self.statusBar().showMessage('Waiting for the warehouse tag update to finish…')
            event.ignore()
            return
        if self.preparation.thread is not None:
            self.preparation.status.setText("Preparation is running; please wait for it to finish before closing.")
            event.ignore()
            return
        if self.catalog_controller.busy:
            self._close_after_fitting = True
            self.catalog_pending = None
            self.catalog_controller.cancel()
            event.ignore()
            return
        if self.local_controller.busy:
            self._close_after_fitting = True
            self.local_controller.cancel()
            self.statusBar().showMessage('Waiting for the current model fit to finish…')
            event.ignore()
            return
        if self.fitting_controller.busy:
            self._close_after_fitting = True
            self.fitting_controller.cancel()
            event.ignore()
            return
        if self.contract_renewal.overlay is not None and not self.contract_renewal.overlay.request_form.confirm_leave():
            event.ignore()
            return
        self.alerts.save_comparison_state()
        self.contract_renewal.save_comparison_state()
        super().closeEvent(event)

    @Slot(object)
    def _model_tag_changed(self, result):
        if result['run_type'] == 'fitting':
            model_id = result.get('model_id', 'weighted_arima_es')
            self.forecast_results_by_model.pop(model_id, None)
            if self._selected_forecast_model == model_id:
                self.forecast_results = {}
                self._display_forecast()
                self.statusBar().showMessage('Active fitting changed. Run Forecast to update results.', 8000)
            self._refresh_metrics()
        elif result['run_type'] == 'forecast':
            model_id = result['key']
            self.forecast_results_by_model.pop(model_id, None)
            if self._selected_forecast_model == model_id:
                self.forecast_results = {}
                self._display_forecast()
            self._refresh_metrics()
            self._metrics_tag_refresh = True
            if not self._start_local('load_forecasts', {'root': str(self.inputs.browser.root)}):
                self._metrics_tag_refresh = False

    @Slot()
    def _forecast_model_changed(self, *_):
        model_id = self.forecast.local_model_selector.currentData()
        if model_id and model_id in self.forecast_results_by_model:
            self._selected_forecast_model = model_id
            self.forecast_results = self.forecast_results_by_model[model_id]
            self._display_forecast()

    @Slot()
    def _artifact_stopped(self):
        if self._close_after_fitting: QTimer.singleShot(0, self.close)
        else: self._start_renewal_forecast()

    @Slot()
    def _queue_renewal_forecast(self):
        self._renewal_forecast_pending = True
        self._start_renewal_forecast()

    def _start_renewal_forecast(self):
        if not self._renewal_forecast_pending or self._close_after_fitting:
            return
        if self.local_controller.busy or self.fitting_controller.busy or self.inputs.browser.artifact_task is not None or self.inputs.browser.transfer_task is not None:
            self.statusBar().showMessage('Forecast loading will start when the current task finishes.', 8000)
            return
        self._renewal_forecast_pending = False
        self._renewal_forecast_loading = True
        if not self._start_local('load_forecasts', {'root': str(self.inputs.browser.root)}):
            self._renewal_forecast_loading = False
            self.statusBar().showMessage('Could not start loading saved forecasts.', 10000)

    @Slot()
    def load_latest(self) -> None:
        self._start_local('load_forecasts', {'root': str(self.inputs.browser.root)})

    @Slot()
    def run_forecast(self):
        if self.controller.months < 1:
            self.statusBar().showMessage('Select at least one month.', 8000); return
        if self.local_controller.busy or self.fitting_controller.busy or self.fitting_dialog is not None or self.comparison_overlay is not None:
            return
        dialog = ForecastModelsDialog(self); self.fitting_dialog = dialog
        dialog.finished.connect(lambda result: self._forecast_dialog_finished(dialog, result))
        dialog.open()

    def _forecast_dialog_finished(self, dialog, result):
        model_ids = dialog.selected_models() if result == dialog.DialogCode.Accepted else []
        self.fitting_dialog = None; dialog.deleteLater()
        if model_ids:
            self._start_local('multi_predict', {'root': str(self.inputs.browser.root), 'horizon': self.controller.months, 'model_ids': model_ids})

    def _warehouse_changed(self, files):
        previous = self.controller.tagged_files.get('consumption_data', [])
        self.controller.set_tagged_files(files)
        paths = files.get('consumption_data', [])
        if paths == previous and (self.catalog_dataset is not None or self.catalog_controller.busy or not paths):
            return
        self.catalog_pending = paths[0] if len(paths) == 1 else None
        self.catalog_dataset = None; self.catalog_keys = []; self.catalog_codes = {}; self.forecast_results = {}; self.forecast_results_by_model = {}
        self.forecast.drug.clear(); self.forecast.clear_local_result()
        self._refresh_metrics()
        if len(paths) > 1:
            self.statusBar().showMessage('Tag exactly one monthly consumption file.', 10000)
        self._start_catalog()

    def _warehouse_imported(self):
        # The same tagged path may now contain different data.
        self.catalog_dataset = None
        if self.catalog_controller.busy:
            paths = self.inputs.browser.tagged_paths().get('consumption_data', [])
            self.catalog_pending = paths[0] if len(paths) == 1 else None
            self.catalog_controller.cancel()
        self.catalog_keys = []; self.catalog_codes = {}
        self.forecast_results = {}; self.forecast_results_by_model = {}
        self.forecast.drug.clear(); self.forecast.clear_local_result()
        self._refresh_metrics()

    def _start_catalog(self):
        if self.catalog_pending and not self.catalog_controller.busy:
            path = self.catalog_pending; self.catalog_pending = None
            self.catalog_controller.start('catalog', {'dataset': path})

    def _catalog_result(self, result):
        if self.controller.tagged_files['consumption_data'] != [result['dataset']] or self.catalog_pending:
            return
        self.catalog_dataset = result['dataset']; self.catalog_keys = result['keys']; self.catalog_codes = result.get('codes', {})
        self._populate_forecast_drugs()
        self._display_forecast()
        self._refresh_metrics()

    def _refresh_metrics(self):
        self.metrics.set_results(self.forecast_results_by_model, self.catalog_keys)
        self.alerts.set_forecasts(self.forecast_results_by_model)
        self.contract_renewal.set_forecasts(self.forecast_results_by_model)

    def _catalog_outcome(self, state, message):
        if state == 'error': self.statusBar().showMessage(message, 10000)

    def _catalog_stopped(self):
        self._start_catalog()
        if self._close_after_fitting: QTimer.singleShot(0, self.close)

    def _populate_forecast_drugs(self, prefer_result=False):
        selected = self.forecast.drug.currentText()
        if prefer_result and selected not in self.forecast_results and self.forecast_results:
            selected = next(iter(self.forecast_results))
        keys = sorted(set(self.catalog_keys) | set(self.forecast_results) | {key for results in self.forecast_results_by_model.values() for key in results})
        self.forecast.drug.blockSignals(True)
        self.forecast.drug.clear(); self.forecast.drug.addItems(keys)
        if selected in keys: self.forecast.drug.setCurrentText(selected)
        elif keys: self.forecast.drug.setCurrentIndex(0)
        self.forecast.drug.blockSignals(False)

    def _display_forecast(self, *_):
        selected = self.forecast.drug.currentText()
        models = {model_id: results for model_id, results in self.forecast_results_by_model.items() if selected in results}
        if not models and selected in self.forecast_results:
            models = {self.forecast_results[selected].get('model_id', self._selected_forecast_model): self.forecast_results}
        self.forecast.local_compare.setVisible(bool(self.forecast_results or self.forecast_results_by_model))
        if models:
            scores = comparable_forecast_scores(models, selected)
            signature = (selected, tuple((key, id(value[selected])) for key, value in models.items()))
            if signature != getattr(self, '_forecast_selection_signature', None):
                self._forecast_selection_signature = signature
                if scores: self._selected_forecast_model = min(scores, key=scores.get)
            if self._selected_forecast_model not in models:
                self._selected_forecast_model = next(iter(models))
            self.forecast_results = models[self._selected_forecast_model]
            selector = self.forecast.local_model_selector
            selector.blockSignals(True); selector.clear()
            for model_id in models: selector.addItem(MODEL_LABELS.get(model_id, model_id), model_id)
            selector.setCurrentIndex(selector.findData(self._selected_forecast_model)); selector.blockSignals(False)
            self.forecast.set_local_result(self.forecast_results[selected])
            score = scores.get(self._selected_forecast_model)
            indicator = self.forecast.local_model_rmse
            if score is None:
                result = self.forecast_results[selected]
                family = 'ensemble' if self._selected_forecast_model == 'weighted_arima_es' else self._selected_forecast_model
                raw = result.get('metrics', {}).get('validation', {}).get(family, {}).get('rmse')
                text = f'{raw:,.3f}' if isinstance(raw, (int, float)) and not isinstance(raw, bool) and isfinite(raw) and raw >= 0 else 'unavailable'
                indicator.setText(f'Validation RMSE {text} · comparison unavailable'); indicator.setStyleSheet('')
            else:
                lowest = score == min(scores.values())
                indicator.setText(f"Validation RMSE {score:,.3f} · {'lowest' if lowest else 'not lowest'}")
                indicator.setStyleSheet('color: #16824c;' if lowest else 'color: #c43b44;')
        else:
            self.forecast.clear_local_result()
            self.forecast.set_state('empty' if self.forecast_results or self.forecast_results_by_model else 'idle')
            self.forecast.controls.hide()

    @Slot()
    def refresh_selection(self):
        self.forecast.search.blockSignals(True)
        self.forecast.search.setCurrentIndex(self.controller.drug_index)
        self.forecast.search.blockSignals(False)

    @Slot(str)
    def update_state(self, state):
        self.forecast.set_state(state)
        busy = state == "busy"
        for widget in (self.period, self.forecast.drug, self.load_latest_button, self.run_button): widget.setEnabled(not busy)
        self.run_button.setText("Running example…" if busy else "Run forecast  ↗")

    @Slot(object)
    def show_result(self, drug):
        self.forecast.set_result(drug, self.controller.months)

    @Slot()
    def toggle_theme(self):
        self.dark = not self.dark; self.apply_theme()

    def apply_theme(self):
        name = "dark" if self.dark else "light"
        stylesheet = (Path(__file__).resolve().parents[1] / "styles" / f"{name}.qss").read_text(encoding="utf-8")
        assets = (Path(__file__).resolve().parents[1] / "assets").as_posix()
        QApplication.instance().setStyleSheet(stylesheet.replace("__ASSETS__", assets).replace("__HISTORY_COLOR__", HISTORY_COLOR))
        self.theme.setText("☼  Light mode" if self.dark else "◐  Dark mode")
        self.inputs.browser.dark = self.dark
        self.inputs.browser.view.viewport().update()
        self.forecast.chart.set_theme(self.dark)
        self.forecast.local_chart.set_theme(self.dark)
        self.metrics.chart.set_theme(self.dark)
        self.alerts.dark = self.dark
        self.contract_renewal.dark = self.dark
