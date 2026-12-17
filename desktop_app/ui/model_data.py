"""Second, explicitly started stage of the preparation workspace."""
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal, Slot, Qt
from PySide6.QtWidgets import QCheckBox, QFileDialog, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ..widgets.common import card, label


class ModelDataWorker(QObject):
    progress = Signal(str)
    finished = Signal(object, str)

    def __init__(self, source, destination=None, acknowledged=False, expected_signature=None):
        super().__init__()
        self.source, self.destination, self.acknowledged = source, destination, acknowledged
        self.expected_signature = expected_signature

    @Slot()
    def run(self):
        try:
            from forecast_core.preparation.model_data import inspect_workbook, prepare_model_data
            stat = Path(self.source).stat()
            signature = (stat.st_size, stat.st_mtime_ns)
            if self.expected_signature is not None and signature != self.expected_signature:
                raise ValueError('Workbook changed since inspection. Select it again.')
            if self.destination is None:
                result = inspect_workbook(self.source)
                stat = Path(self.source).stat()
                if (stat.st_size, stat.st_mtime_ns) != signature:
                    raise ValueError('Workbook changed during inspection. Select it again.')
            else:
                result = prepare_model_data(self.source, self.destination, acknowledge_unresolved=self.acknowledged, progress=self.progress.emit)
            self.finished.emit(result, '')
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            if self.destination is not None:
                try:
                    import json
                    folder = Path(self.destination)
                    folder.mkdir(parents=True, exist_ok=True)
                    log = folder / 'model_data_failure.json'
                    log.write_text(json.dumps({'status': 'failed', 'input': self.source,
                                               'error': error, 'finished_at': datetime.now().astimezone().isoformat()}, indent=2), encoding='utf-8')
                    error += f'\nFailure log: {log}'
                except OSError as log_error:
                    error += f'\nCould not save failure log: {log_error}'
            self.finished.emit(None, error)


class ModelDataStage(QWidget):
    def __init__(self):
        super().__init__()
        self.source = ''
        self.inspection = None
        self.inspected_signature = None
        self.thread = None
        self.worker = None
        self.mode = ''
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(12)
        outer.addWidget(label('Prepare model data', 'sectionTitle'))
        panel = card(); layout = QVBoxLayout(panel); layout.setContentsMargins(24, 24, 24, 24); layout.setSpacing(12)
        layout.addWidget(label('Use a preparation workbook from this or an earlier session. All available dates are included, including contract-period consumption. Tuning starts at the earliest month; fitting supports a custom range. Avoid using observations from the period you intend to forecast.', 'muted', True))
        self.choose = QPushButton('Choose preparation workbook'); self.choose.clicked.connect(self.choose_workbook)
        layout.addWidget(self.choose, 0, Qt.AlignmentFlag.AlignLeft)
        self.selected = label('No workbook selected.', 'muted', True); self.selected.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); layout.addWidget(self.selected)
        self.validation = label('Select a workbook to inspect its validation status.', 'muted', True); layout.addWidget(self.validation)
        self.ack = QCheckBox('I understand unresolved rows will be excluded; continue with validated rows.')
        self.ack.setVisible(False); self.ack.toggled.connect(self.update_controls); layout.addWidget(self.ack)
        self.run = QPushButton('Prepare model data'); self.run.setObjectName('primaryButton'); self.run.clicked.connect(self.start)
        layout.addWidget(self.run, 0, Qt.AlignmentFlag.AlignLeft)
        self.status = label('Choose a workbook to begin.', 'muted', True); self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); layout.addWidget(self.status)
        self.summary = label('', 'muted', True); self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); layout.addWidget(self.summary)
        outer.addWidget(panel)
        self.update_controls()

    def update_controls(self):
        ready = self.inspection is not None and self.inspection['validated'] > 0 and (not self.inspection['unresolved'] or self.ack.isChecked())
        self.run.setEnabled(bool(ready and self.thread is None))
        self.choose.setEnabled(self.thread is None)

    def choose_workbook(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Select preparation workbook', '', 'Excel workbook (*.xlsx)')
        if not path:
            return
        self.source = path; self.inspection = None; self.inspected_signature = None; self.ack.setChecked(False); self.ack.hide()
        self.selected.setText(path); self.summary.setText(''); self.validation.setText('Inspecting validation status…')
        self._launch('inspect')

    def _launch(self, mode, destination=None):
        self.mode = mode
        self.thread = QThread(self); self.worker = ModelDataWorker(self.source, destination, self.ack.isChecked(), self.inspected_signature if mode == 'prepare' else None)
        self.worker.moveToThread(self.thread); self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.status.setText); self.worker.finished.connect(self.finished)
        self.worker.finished.connect(self.thread.quit); self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.thread_finished); self.update_controls(); self.thread.start()

    def start(self):
        if not self.inspection or (self.inspection['unresolved'] and not self.ack.isChecked()):
            return
        try:
            stat = Path(self.source).stat()
            if (stat.st_size, stat.st_mtime_ns) != self.inspected_signature:
                self.inspection = None; self.validation.setText('Workbook changed since inspection. Select it again.'); self.update_controls(); return
        except OSError as exc:
            self.status.setText(f'Cannot read workbook: {exc}'); return
        directory = QFileDialog.getExistingDirectory(self, 'Choose output location')
        if not directory:
            return
        from uuid import uuid4
        destination = str(Path(directory) / f'model_data_{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:8]}')
        self.summary.setText(''); self.status.setText('Starting model data preparation…')
        self._launch('prepare', destination)

    @Slot(object, str)
    def finished(self, result, error):
        if error:
            self.status.setText(f'{"Inspection" if self.mode == "inspect" else "Preparation"} failed: {error}')
            if self.mode == 'inspect': self.validation.setText('Workbook could not be inspected.')
            return
        if self.mode == 'inspect':
            self.inspection = result
            try:
                stat = Path(self.source).stat(); self.inspected_signature = (stat.st_size, stat.st_mtime_ns)
            except OSError:
                self.inspection = None; self.validation.setText('Workbook is no longer available.'); return
            self.validation.setText(f"{result['validated']} validated of {result['total']} rows; {result['unresolved']} unresolved rows will be excluded." + ('' if result['has_provenance'] else ' This older workbook lacks consumption provenance; regenerate it to produce forecast-ready data.'))
            self.ack.setVisible(result['unresolved'] > 0)
            self.status.setText('Choose an output location when ready.')
        else:
            self.status.setText('Model data preparation complete.')
            coverage = '\n'.join(f"{name.title()}: {span[0]} to {span[1]}" if span else f'{name.title()}: no eligible observations' for name, span in result['coverage'].items())
            paths = '\n'.join(f'{name}: {path}' for name, path in result['paths'].items())
            reasons = '\n'.join(f"Row {item['source_row']} ({item['frequency']}): {item['issue']}" for item in result['issues'][:20])
            counts = ', '.join(f'{name}: {count}' for name, count in result.get('included_by_frequency', {}).items())
            contract_counts = ', '.join(f'{name}: {count}' for name, count in result.get('contract_option_counts', {}).items())
            self.summary.setText(f"Included in at least one frequency: {result['included_rows']} source rows; excluded from all: {result['excluded_rows']}. {result['issue_count']} issues.\nIncluded by frequency: {counts}\nIncluded items with contract options: {contract_counts}\n{coverage}\n\n{paths}\n\n{reasons}" + ('\nSee the issue file for the remaining issues.' if result['issue_count'] > 20 else ''))

    @Slot()
    def thread_finished(self):
        thread = self.thread; self.thread = None; self.worker = None; thread.deleteLater(); self.update_controls()
