"""Window-modal run history and model/view report browser."""
from pathlib import Path
from datetime import datetime

from shiboken6 import isValid

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QSortFilterProxyModel, Qt, QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget, QTableView, QVBoxLayout, QWidget)

from ..forecast_models import MODEL_LABELS
from ..run_logs import load_report, logs_directory
from ..widgets.common import label


class _HistorySignals(QObject):
    finished = Signal(object, object)


class _HistoryTask(QRunnable):
    def __init__(self, work):
        super().__init__(); self.work = work; self.signals = _HistorySignals()

    def run(self):
        try: self.signals.finished.emit(self.work(), None)
        except Exception as exc: self.signals.finished.emit(None, str(exc))


class ResultModel(QAbstractTableModel):
    def __init__(self, rows, parent=None):
        super().__init__(parent); self.rows = rows

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 5

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return ('Status', 'Model', 'Medication', 'Final_Code', 'Details')[section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid(): return None
        row = self.rows[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            detail = row['detail'].splitlines()[0] if row['detail'] else ('Artifact saved' if row['artifact'] else 'Completed' if row['status'] == 'succeeded' else 'Not processed')
            return (row['status'].capitalize(), MODEL_LABELS.get(row['model'], row['model']), row['medication'], row.get('final_code') or '—', detail)[index.column()]


class PreparationStageModel(QAbstractTableModel):
    def __init__(self, stages, parent=None):
        super().__init__(parent)
        self.rows = [(name, outcome.get('status', 'not reached'), outcome.get('error', ''))
                     for name, outcome in stages.items()]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 3

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return ('Status', 'Processing stage', 'Details')[section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return None
        name, status, error = self.rows[index.row()]
        return (status.capitalize(), name, error.splitlines()[0] if error else '—')[index.column()]


class ResultFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent); self.status = 'all'; self.model_id = ''; self.query = ''

    def filterAcceptsRow(self, source_row, parent):
        row = self.sourceModel().rows[source_row]
        return ((self.status == 'all' or row['status'] == self.status)
                and (not self.model_id or row['model'] == self.model_id)
                and self.query in (row['medication'] + ' ' + (row.get('final_code') or '')).casefold())


class RunHistoryDialog(QDialog):
    def __init__(self, parent, operation, report=None):
        super().__init__(parent)
        self.operation = operation
        self._history_generation = 0
        self._history_tasks = set()
        self.setParent(parent, Qt.WindowType.Widget); self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground); self.setObjectName('fittingOverlay')
        self.setWindowTitle('Run history'); self.setGeometry(parent.rect()); parent.installEventFilter(self)
        outer = QVBoxLayout(self); outer.setContentsMargins(20, 20, 20, 20)
        self.panel = QFrame(); self.panel.setObjectName('fittingDialogPanel')
        panel = QVBoxLayout(self.panel); panel.setContentsMargins(20, 20, 20, 20)
        header = QHBoxLayout(); self.title = label('Run history', 'sectionTitle'); header.addWidget(self.title, 1)
        self.back = QPushButton('Back to history'); self.back.clicked.connect(self.show_history); header.addWidget(self.back)
        close = QPushButton('Close'); close.clicked.connect(self.reject); header.addWidget(close); panel.addLayout(header)
        self.stack = QStackedWidget(); panel.addWidget(self.stack, 1)
        history = QWidget(); history_layout = QVBoxLayout(history)
        history_layout.addWidget(label('Saved runs', 'sectionTitle'))
        description = ('Select a run to review its validation results and processing stages.' if operation == 'data_preparation'
                       else 'Select a run to review its results and details.')
        history_layout.addWidget(label(description, 'muted', True))
        self.location = label('', 'muted', True); self.location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.history = QListWidget(); self.history.setObjectName('preparationHistory'); self.history.setAccessibleName('Saved runs')
        self.history.setMaximumHeight(340); history_layout.addWidget(self.history)
        self.history.itemActivated.connect(self._open_item)
        self.history.itemDoubleClicked.connect(self._open_item)
        self.history_message = label('', 'muted', True); history_layout.addWidget(self.history_message)
        self.open_button = QPushButton('Open report'); self.open_button.setObjectName('primaryButton'); self.open_button.setEnabled(False)
        self.open_button.clicked.connect(lambda: self._open_item(self.history.currentItem()))
        self.history.currentItemChanged.connect(lambda current, previous: self.open_button.setEnabled(current is not None))
        actions = QHBoxLayout(); actions.addStretch(); actions.addWidget(self.open_button); history_layout.addLayout(actions)
        history_layout.addStretch(1); history_layout.addWidget(self.location)
        self.stack.addWidget(history)
        view = QWidget(); body = QVBoxLayout(view)
        self.subtitle = label('', 'muted', True); body.addWidget(self.subtitle)
        counts_row = QHBoxLayout(); self.count_labels = {}
        for status in ('succeeded', 'failed', 'unprocessed'):
            card = QFrame(); card.setObjectName('runCountCard')
            card_layout = QVBoxLayout(card); card_layout.setContentsMargins(12, 8, 12, 8)
            value = label('0', 'kpiValue'); self.count_labels[status] = value
            card_layout.addWidget(value); card_layout.addWidget(label(status.capitalize(), 'muted'))
            counts_row.addWidget(card, 1)
        body.addLayout(counts_row)
        filters = QHBoxLayout(); self.status_filter = QComboBox(); self.status_filter.setAccessibleName('Filter results by status'); filters.addWidget(self.status_filter)
        self.search = QLineEdit(); self.search.setObjectName('fittingSearch'); self.search.setPlaceholderText('Search medications…'); self.search.setAccessibleName('Search medications'); filters.addWidget(self.search, 1)
        self.model_filter = QComboBox(); self.model_filter.setAccessibleName('Filter results by model'); filters.addWidget(self.model_filter); body.addLayout(filters)
        self.table = QTableView(); self.table.setAccessibleName('Run results'); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setWordWrap(False); self.table.horizontalHeader().setStretchLastSection(True); self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch); self.table.verticalHeader().hide(); body.addWidget(self.table, 1)
        self.details = QPlainTextEdit(); self.details.setReadOnly(True); self.details.setPlaceholderText('Select a row to see its complete details.'); self.details.setMaximumHeight(120); self.details.setAccessibleName('Selected result details'); body.addWidget(self.details)
        copy = QPushButton('Copy details'); copy.clicked.connect(lambda: QApplication.clipboard().setText(self.details.toPlainText())); body.addWidget(copy, 0, Qt.AlignmentFlag.AlignRight)
        self.stack.addWidget(view)
        preparation_view = QWidget(); prep_body = QVBoxLayout(preparation_view)
        self.preparation_subtitle = label('', 'muted', True); prep_body.addWidget(self.preparation_subtitle)
        prep_counts = QHBoxLayout(); self.preparation_counts = {}
        for key, caption in (('total_rows', 'GPO rows'), ('validated_rows', 'Validated'),
                             ('update_master_needed', 'Drug master updates'), ('update_gpo_form_needed', 'GPO form updates')):
            count_card = QFrame(); count_card.setObjectName('runCountCard')
            count_layout = QVBoxLayout(count_card); count_layout.setContentsMargins(12, 8, 12, 8)
            value = label('—', 'kpiValue'); self.preparation_counts[key] = value
            count_layout.addWidget(value); count_layout.addWidget(label(caption, 'muted', True))
            prep_counts.addWidget(count_card, 1)
        prep_body.addLayout(prep_counts)
        self.preparation_table = QTableView(); self.preparation_table.setAccessibleName('Preparation stages')
        self.preparation_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.preparation_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.preparation_table.setWordWrap(False); self.preparation_table.verticalHeader().hide()
        self.preparation_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.preparation_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.preparation_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        self.preparation_table.horizontalHeader().resizeSection(2, 260)
        prep_body.addWidget(self.preparation_table, 1)
        self.preparation_details = QPlainTextEdit(); self.preparation_details.setReadOnly(True)
        self.preparation_details.setAccessibleName('Preparation run details')
        self.preparation_details.setMaximumHeight(150); prep_body.addWidget(self.preparation_details)
        prep_copy = QPushButton('Copy details'); prep_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.preparation_details.toPlainText()))
        prep_body.addWidget(prep_copy, 0, Qt.AlignmentFlag.AlignRight)
        self.stack.addWidget(preparation_view)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet('QScrollArea { background: transparent; border: none; }')
        scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        scroll.setWidget(self.panel); outer.addWidget(scroll, 1)
        self.status_filter.currentIndexChanged.connect(self._filter); self.model_filter.currentIndexChanged.connect(self._filter); self.search.textChanged.connect(self._filter)
        self._resize_panel()
        if report is None: self.show_history()
        else: self.show_report(report)

    def _resize_panel(self):
        self.panel.setFixedWidth(max(1, min(1050, self.parent().width() - 40)))

    def paintEvent(self, event):
        painter = QPainter(self); painter.fillRect(self.rect(), QColor(0, 0, 0, 128))

    def showEvent(self, event):
        super().showEvent(event); self.setGeometry(self.parent().rect()); self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() == QEvent.Type.Resize:
            self.setGeometry(self.parent().rect()); self._resize_panel()
        return super().eventFilter(watched, event)

    def show_history(self):
        titles = {'data_preparation': 'Data preparation history', 'tuning': 'Hyperparameters history', 'fitting': 'Model fitting history', 'forecasting': 'Forecasting history'}
        self.title.setText(titles.get(self.operation, 'Run history')); self.back.hide(); self.stack.setCurrentIndex(0); self.history.clear()
        if self.operation == 'data_preparation':
            self._load_preparation_history()
            return
        if self.operation == 'forecasting':
            self._load_forecast_history()
            return
        try:
            directory = logs_directory(); self.location.setText(f'Logs: {directory}')
            paths = list(directory.glob(f'*_{self.operation}_logs_*.json')) if directory.exists() else []
            entries = []
            for path in paths:
                try:
                    report = load_report(path)
                    if report['operation'] != self.operation: raise ValueError('Operation does not match history')
                    text = self._model_history_text(report)
                    date = report['started_at']
                except ValueError:
                    text = f'{path.name}  ·  Cannot read log; open for details'
                    date = ''
                entries.append((date, path.name, path, text))
            for _, _, path, text in sorted(entries, reverse=True):
                item = QListWidgetItem(text); item.setData(Qt.ItemDataRole.UserRole, str(path)); item.setToolTip(str(path)); self.history.addItem(item)
            self.history_message.setText(self._history_count(len(paths)))
        except OSError as exc:
            self.location.setText('Log location unavailable'); self.history_message.setText(f'Cannot list logs: {exc}. Check the folder permissions and try again.')
        self.history.setFocus()

    @staticmethod
    def _history_count(count):
        return f"{count} saved run" + ('' if count == 1 else 's') if count else 'No saved runs yet. Complete a run to see it here.'

    @staticmethod
    def _model_history_text(report):
        counts = report['counts']; models = report['models']
        scope = MODEL_LABELS.get(models[0], models[0]) if len(models) == 1 else 'Run All'
        started = datetime.fromisoformat(report['started_at']).astimezone().strftime('%d %b %Y, %H:%M')
        return (f"{started}  ·  {report['status'].capitalize()}\n{scope}  ·  "
                f"{counts['succeeded']} succeeded  ·  {counts['failed']} failed  ·  {counts['unprocessed']} unprocessed")

    def _load_preparation_history(self):
        try:
            directory = logs_directory(); self.location.setText(f'Logs: {directory}')
            paths = sorted(directory.glob('data_prep_part1_*.json'), reverse=True) if directory.exists() else []
            for path in paths:
                try:
                    report = load_report(path)
                    started = datetime.fromisoformat(report['started_at']).astimezone()
                    status = report['status'].capitalize()
                    counts = report.get('validation_counts') or {}
                    validated, total = counts.get('validated_rows'), counts.get('total_rows')
                    summary = f'{validated} of {total} GPO rows validated' if isinstance(validated, int) and isinstance(total, int) else 'Validation counts unavailable'
                    output = Path(report.get('output') or '').name
                    text = f"{started.strftime('%d %b %Y, %H:%M')}  ·  {status}\n{summary}" + (f'  ·  {output}' if output else '')
                except (ValueError, KeyError, AttributeError, TypeError):
                    text = f'{path.name}  ·  Cannot read log; open for details'
                item = QListWidgetItem(text); item.setData(Qt.ItemDataRole.UserRole, str(path)); item.setToolTip(str(path)); self.history.addItem(item)
            self.history_message.setText(f'{len(paths)} saved run' + ('' if len(paths) == 1 else 's') if paths else 'No saved runs yet. Complete a preparation to see it here.')
        except OSError as exc:
            self.history_message.setText(f'Cannot list logs: {exc}')
        self.history.setFocus()

    def _run_history_task(self, work, callback):
        task = _HistoryTask(work); self._history_tasks.add(task)
        def done(result, error):
            self._history_tasks.discard(task)
            if isValid(self): callback(result, error)
        task.signals.finished.connect(done, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(task)

    def _load_forecast_history(self):
        self._history_generation += 1; generation = self._history_generation
        self.history_message.setText('Loading saved runs…')
        def load():
            directory = logs_directory()
            entries = []
            for path in directory.glob('*_forecasting_logs_*.json'):
                try:
                    report = load_report(path)
                    if report['operation'] != 'forecasting': raise ValueError('Operation does not match history')
                    text = self._model_history_text(report)
                    date = report['started_at']
                except ValueError:
                    text = f'{path.name}  ·  Cannot read log; open for details'; date = ''
                entries.append((date, path.name, str(path), text))
            return str(directory), sorted(entries, reverse=True)
        def loaded(result, error):
            if generation != self._history_generation: return
            if error:
                self.location.setText('Log location unavailable'); self.history_message.setText(f'Cannot list logs: {error}. Check the folder permissions and try again.'); return
            directory, entries = result; self.location.setText(f'Logs: {directory}')
            for _, _, path, text in entries:
                item = QListWidgetItem(text); item.setData(Qt.ItemDataRole.UserRole, path); item.setToolTip(path); self.history.addItem(item)
            self.history_message.setText(self._history_count(len(entries)))
        self._run_history_task(load, loaded); self.history.setFocus()

    def _open_item(self, item):
        if item is None: return
        if self.operation == 'data_preparation':
            try:
                report = load_report(item.data(Qt.ItemDataRole.UserRole))
                if report.get('operation') != 'data_preparation':
                    raise ValueError('Operation does not match history')
                self.show_preparation_report(report)
            except (ValueError, TypeError, AttributeError) as exc:
                self.history_message.setText(str(exc))
            return
        if self.operation == 'forecasting':
            path = item.data(Qt.ItemDataRole.UserRole); self._history_generation += 1; generation = self._history_generation
            def opened(report, error):
                if generation != self._history_generation: return
                if error: self.history_message.setText(f'{error}. Check the file and its permissions; the log was not changed.')
                else: self.show_report(report)
            self._run_history_task(lambda: load_report(path), opened)
            return
        try: self.show_report(load_report(item.data(Qt.ItemDataRole.UserRole)))
        except ValueError as exc: self.history_message.setText(f'{exc}. Check the file and its permissions; the log was not changed.')

    def show_preparation_report(self, report):
        self.title.setText('Preparation summary'); self.back.show(); self.stack.setCurrentIndex(2)
        self.preparation_subtitle.setText(f"Preparation {report.get('status', 'unknown')}" +
                                          (f" · {report['error']}" if report.get('error') else ''))
        counts = report.get('validation_counts') or {}
        for key, value in self.preparation_counts.items():
            count = counts.get(key)
            value.setText('—' if count is None or count == 'unavailable' else str(count))
            value.setToolTip('Unavailable' if count is None or count == 'unavailable' else '')
        inputs = report.get('inputs') or {}
        gsm = inputs.get('gsm') or []
        self.preparation_metadata = (f"Started: {report.get('started_at', 'Unavailable')}\n"
            f"Finished: {report.get('finished_at', 'Unavailable')}\n"
            f"GSM: {', '.join(gsm) if gsm else 'Unavailable'}\n"
            f"Drug master: {inputs.get('drug_master') or 'Unavailable'}\n"
            f"GPO: {inputs.get('gpo') or 'Unavailable'}\n"
            f"Output: {report.get('output') or 'Unavailable'}")
        self.preparation_source = PreparationStageModel(report.get('stages') or {}, self)
        self.preparation_table.setModel(self.preparation_source)
        header = self.preparation_table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(2, 260)
        self.preparation_table.selectionModel().currentRowChanged.connect(self._preparation_row_changed)
        if self.preparation_source.rowCount():
            self.preparation_table.selectRow(0)
        else:
            self.preparation_details.setPlainText(self.preparation_metadata)
        self.preparation_table.setFocus()

    def _preparation_row_changed(self, current, previous):
        if not current.isValid():
            self.preparation_details.setPlainText(self.preparation_metadata); return
        name, status, error = self.preparation_source.rows[current.row()]
        detail = f"{status.capitalize()} · {name}" + (f"\n{error}" if error else '')
        self.preparation_details.setPlainText(f'{detail}\n\n{self.preparation_metadata}')

    def show_report(self, report):
        self.title.setText('Run All summary' if len(report['models']) != 1 else 'Run summary'); self.back.show(); self.stack.setCurrentIndex(1)
        counts = report['counts']; self.subtitle.setText(f"{report['operation'].capitalize()} {report['status']}" + (f" · {report['horizon']} months ahead" if report.get('horizon') is not None else '') + (f" · {report.get('error')}" if report.get('error') else ''))
        for status, value in self.count_labels.items(): value.setText(str(counts[status]))
        self.source = ResultModel(report['outcomes'], self); self.proxy = ResultFilter(self); self.proxy.setSourceModel(self.source); self.table.setModel(self.proxy)
        self.status_filter.blockSignals(True); self.status_filter.clear()
        for status in ('failed', 'succeeded', 'unprocessed', 'all'):
            count = sum(counts.values()) if status == 'all' else counts[status]
            self.status_filter.addItem(f'{status.capitalize()} {count}', status)
        self.status_filter.setCurrentIndex(0 if counts['failed'] else 1); self.status_filter.blockSignals(False)
        self.model_filter.blockSignals(True); self.model_filter.clear(); self.model_filter.addItem('All models', '')
        for model_id in report['models']: self.model_filter.addItem(MODEL_LABELS.get(model_id, model_id), model_id)
        self.model_filter.blockSignals(False); self.search.clear(); self._filter(); self.details.clear()
        self.table.selectionModel().currentRowChanged.connect(self._row_changed)
        if self.proxy.rowCount(): self.table.selectRow(0)
        self.table.setFocus()

    def _filter(self, *_):
        if not hasattr(self, 'proxy'): return
        self.proxy.status = self.status_filter.currentData() or 'all'; self.proxy.model_id = self.model_filter.currentData() or ''; self.proxy.query = self.search.text().casefold(); self.proxy.invalidateFilter()

    def _row_changed(self, current, previous):
        if not current.isValid(): self.details.clear(); return
        row = self.source.rows[self.proxy.mapToSource(current).row()]
        self.details.setPlainText(f"{row['status'].capitalize()} · {MODEL_LABELS.get(row['model'], row['model'])}\n{row['medication']}\n\n{row['detail'] or row['artifact'] or ('Completed' if row['status'] == 'succeeded' else 'Not processed')}")
