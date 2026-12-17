"""Cancelable mock fitting service. No real model or medication data is modified."""
from threading import Event
from pathlib import Path
from datetime import datetime

from PySide6.QtCore import QObject, QThread, Signal, Slot


class FittingWorker(QObject):
    progress = Signal(int, int)
    finished = Signal(str, str)

    def __init__(self, medications, cancel_event, delay=0.55):
        super().__init__()
        self.medications = tuple(medications)
        self.cancel_event = cancel_event
        self.delay = delay

    @Slot()
    def run(self):
        try:
            total = len(self.medications)
            for index, _medication in enumerate(self.medications, 1):
                # A real adapter must check this event during or between safe units of work.
                if self.cancel_event.wait(self.delay):
                    self.finished.emit("cancelled", "Cancelled by user")
                    return
                self.progress.emit(index, total)
            self.finished.emit("completed", "Completed")
        except Exception as exc:
            self.finished.emit("error", str(exc) or type(exc).__name__)


class FittingController(QObject):
    progress = Signal(int, int)
    outcome = Signal(str, str)
    stopped = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread = None
        self.worker = None
        self.cancel_event = None
        self.delay = 0.55

    @property
    def busy(self):
        return self.thread is not None

    def start(self, medications):
        if self.busy or not medications:
            return False
        self.cancel_event = Event()
        self.thread = QThread(self)
        self.worker = FittingWorker(medications, self.cancel_event, self.delay)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.progress)
        self.worker.finished.connect(self.outcome)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self._thread_finished)
        self.thread.start()
        return True

    def cancel(self):
        if self.cancel_event is not None:
            self.cancel_event.set()

    @Slot()
    def _thread_finished(self):
        thread = self.thread
        self.thread = None
        self.worker = None
        self.cancel_event = None
        thread.deleteLater()
        self.stopped.emit()


class LocalForecastWorker(QObject):
    """Run one local forecasting operation without touching Qt widgets."""
    progress = Signal(int, int)
    current = Signal(str, str)
    result = Signal(object)
    finished = Signal(str, str)
    log_warning = Signal(str)

    def __init__(self, operation, inputs, cancel_event):
        super().__init__()
        self.operation, self.inputs, self.cancel_event = operation, inputs, cancel_event

    @Slot()
    def run(self):
        from forecast_core.models import weighted_arima_es as model
        started = datetime.now().astimezone()
        report_result = None
        report_error = None
        p = self.inputs
        forecast_report = {'successes': {}, 'errors': {}, 'unprocessed': [], 'saved_paths': {}}
        forecast_pairs = []
        try:
            if self.operation == 'catalog':
                from forecast_core.storage.batch import medication_keys
                from desktop_app.purchase_reference import medication_codes
                result = {'dataset': p['dataset'], 'keys': medication_keys(p['dataset']), 'codes': medication_codes(p['dataset'])}
                self.result.emit(result)
                self.finished.emit('completed', 'Medication catalog loaded')
                return
            if self.operation in ('multi_predict', 'load_forecasts'):
                from desktop_app.forecast_models import AVAILABLE_MODELS, MODEL_LABELS
                from forecast_core.storage.batch import forecast_batch
                from forecast_core.storage.forecast_results import latest_forecast, load_forecast, save_forecast
                models = p.get('model_ids', AVAILABLE_MODELS)
                from desktop_app.purchase_reference import load_references
                output = {'models': {}, 'errors': {}, 'attempted_models': [], 'references': load_references(p['root'])}
                if self.operation == 'multi_predict':
                    from forecast_core.storage.batch import _read_index
                    forecast_pairs = [(model_id, key) for model_id in models for key, entries in _read_index(p['root']).items() if entries.get(model_id, {}).get('fitting')]
                for index, model_id in enumerate(models, 1):
                    try:
                        if self.cancel_event.is_set(): raise model.Cancelled('Cancelled between models')
                        output['attempted_models'].append(model_id)
                        name = MODEL_LABELS.get(model_id, model_id)
                        if model_id not in AVAILABLE_MODELS:
                            raise model.ForecastError('Forecasting is not yet available for this model.')
                        if self.operation == 'load_forecasts':
                            path = latest_forecast(p['root'], model_id)
                            if not path:
                                self.progress.emit(index, len(models)); continue
                            records = load_forecast(path)
                            if any(item.get('model_id', model.MODEL_ID) != model_id for item in records.values()):
                                raise model.ForecastError('Saved forecast model does not match its active tag.')
                        else:
                            batch = forecast_batch(p['root'], p['horizon'], cancel=self.cancel_event.is_set, model_type=model_id)
                            records = batch['successes']
                            forecast_report.setdefault('codes', {}).update({(model_id, key): item.get('dataset', {}).get('final_code', '') for key, item in records.items()})
                            forecast_report['successes'].update({(model_id, key): '' for key in records})
                            forecast_report['errors'].update({(model_id, key): error for key, error in batch['errors'].items()})
                            for key, error in batch['errors'].items(): output['errors'][f'{name} · {key}'] = error
                            if not records and not batch['errors']:
                                output['errors'][name] = 'No latest fitted models found.'
                                report_error = '; '.join(output['errors'].values())
                            if records:
                                output['models'][model_id] = records
                                try:
                                    path = save_forecast(p['root'], records, cancel=self.cancel_event.is_set)
                                    forecast_report['saved_paths'][model_id] = str(path)
                                    for key in records: forecast_report['successes'][(model_id, key)] = str(path)
                                except model.Cancelled: raise
                                except Exception as exc:
                                    output['errors'][f'{name} · storage'] = str(exc) or type(exc).__name__
                                    report_error = '; '.join(output['errors'].values())
                        if records: output['models'][model_id] = records
                    except model.Cancelled as exc:
                        partial = getattr(exc, 'partial_result', {})
                        records = partial.get('successes', {})
                        if records: output['models'][model_id] = records
                        forecast_report['successes'].update({(model_id, key): '' for key in records})
                        forecast_report['errors'].update({(model_id, key): error for key, error in partial.get('errors', {}).items()})
                        forecast_report['cancelled'] = True
                        if output['attempted_models']: self.result.emit(output)
                        raise
                    except Exception as exc:
                        output['errors'][MODEL_LABELS.get(model_id, model_id)] = str(exc) or type(exc).__name__
                        if self.operation == 'multi_predict':
                            message = str(exc) or type(exc).__name__
                            pending = [pair for pair in forecast_pairs if pair[0] == model_id and pair not in forecast_report['successes'] and pair not in forecast_report['errors']]
                            forecast_report['errors'].update({pair: message for pair in pending})
                            report_error = '; '.join(output['errors'].values())
                    self.progress.emit(index, len(models))
                self.result.emit(output)
                if not output['models'] and not output['errors']:
                    self.finished.emit('error', 'No active saved forecast. Run a forecast or tag a results workbook in Data Warehouse.')
                else:
                    message = f"{len(output['models'])} model(s) ready; {len(output['errors'])} issue(s)"
                    if output['errors']: message += ': ' + '; '.join(f'{k}: {v}' for k, v in output['errors'].items())
                    self.finished.emit('error' if output['errors'] else 'completed', message)
                return
            if self.operation == 'load_forecast':
                from forecast_core.storage.forecast_results import latest_forecast, load_forecast
                path = latest_forecast(p['root'], p.get('model_id', model.MODEL_ID))
                if not path: raise model.ForecastError('No active saved forecast. Run a forecast or tag a results workbook in Data Warehouse.')
                result = {'successes': load_forecast(path), 'errors': {}, 'saved_path': path}
                self.result.emit(result)
                self.finished.emit('completed', f'Loaded {path}')
                return
            if self.operation in ('all_tune', 'all_fit'):
                from forecast_core.storage.batch import run_all
                def progress(completed, total, model_id, key):
                    self.current.emit(model_id, key)
                    self.progress.emit(completed, total)
                result = run_all('tuning' if self.operation == 'all_tune' else 'fitting', p['dataset'], p['root'], p['model_ids'], p['settings'], cancel=self.cancel_event.is_set, progress=progress)
                result['codes'] = p.get('codes', {})
                report_result = result
                self.result.emit(result)
                message = f"{len(result['successes'])} succeeded; {len(result['errors'])} failed; {len(result['unprocessed'])} unprocessed"
                self.finished.emit('cancelled' if result['cancelled'] else 'error' if result['errors'] else 'completed', message)
                return
            if self.operation in ('batch_tune', 'batch_fit', 'batch_predict'):
                from forecast_core.storage.batch import run_batch, forecast_batch
                if self.operation == 'batch_predict':
                    from forecast_core.storage.forecast_results import save_forecast
                    result = forecast_batch(p['root'], p['horizon'], cancel=self.cancel_event.is_set, **({'model_type': p['model_id']} if p.get('model_id', model.MODEL_ID) != model.MODEL_ID else {}))
                    if result['successes']:
                        if self.cancel_event.is_set(): raise model.Cancelled('Cancelled before saving forecast')
                        try:
                            result['saved_path'] = save_forecast(p['root'], result['successes'], cancel=self.cancel_event.is_set)
                        except model.Cancelled:
                            raise
                        except Exception as exc:
                            result['save_error'] = str(exc) or type(exc).__name__
                else:
                    result = run_batch('tuning' if self.operation == 'batch_tune' else 'fitting', p['dataset'], p['keys'], p['output_dir'], p['root'], cancel=self.cancel_event.is_set, progress=self.progress.emit, **({'settings': p['settings']} if self.operation == 'batch_tune' and 'settings' in p else {}), **({'fitting_window': p['fitting_window']} if self.operation == 'batch_fit' and 'fitting_window' in p else {}), **({'model_type': p['model_id']} if p.get('model_id', model.MODEL_ID) != model.MODEL_ID else {}))
                    result['codes'] = p.get('codes', {})
                    report_result = result
                self.result.emit(result)
                errors = result['errors']
                message = ('No latest fitted models found.' if self.operation == 'batch_predict' and not result['successes'] and not errors else f"{len(result['successes'])} succeeded; {len(errors)} failed")
                if errors: message += ': ' + '; '.join(f'{k}: {v}' for k, v in errors.items())
                if result.get('saved_path'): message += f". Saved to {result['saved_path']}"
                if result.get('save_error'): message += f". Forecast storage: {result['save_error']}"
                self.finished.emit('completed' if not errors and not result.get('save_error') else 'error', message)
                return
            if self.operation in ('tune', 'fit'):
                protected = [p['dataset']]
                if self.operation == 'fit': protected.append(p['tuning'])
                if Path(p['output']).expanduser().resolve() in [Path(name).expanduser().resolve() for name in protected]:
                    raise model.ForecastError('Choose an output file distinct from the input dataset and tuning artifact.')
                if p.get('root'):
                    from forecast_core.storage.warehouse_files import portable_reference
                    dataset_ref = portable_reference(p['root'], Path(p['dataset']).resolve())
                    portable_reference(p['root'], Path(p['output']).resolve())
            if self.operation == 'tune':
                result = model.tune(p['dataset'], p['key'], progress=self.progress.emit, cancel=self.cancel_event.is_set)
                if p.get('root'): result['dataset']['path'] = dataset_ref
                model.save_artifact(result, p['output'])
            elif self.operation == 'fit':
                result = model.fit(p['dataset'], p['key'], model.load_artifact(p['tuning'], 'tuning'), cancel=self.cancel_event.is_set)
                if p.get('root'): result['dataset']['path'] = dataset_ref
                model.save_artifact(result, p['output'])
            elif self.operation == 'predict':
                result = model.predict(model.load_artifact(p['artifact'], 'fitted'), p['horizon'], cancel=self.cancel_event.is_set)
            else:
                raise ValueError('Unknown local forecasting operation')
            self.result.emit(result)
            if self.operation in ('tune', 'fit'):
                report_result = {'successes': {p['key']: p['output']}, 'errors': {}}
            self.finished.emit('completed', p.get('output', 'Forecast ready'))
        except model.Cancelled as exc:
            report_result = getattr(exc, 'partial_result', None)
            if report_result is None:
                report_result = {'successes': {}, 'errors': {}, 'unprocessed': p.get('keys', [p.get('key')]) if not self.operation.startswith('all_') else [], 'cancelled': True}
            self.finished.emit('cancelled', str(exc))
        except Exception as exc:
            report_error = str(exc) or type(exc).__name__
            if self.operation in ('tune', 'fit') and 'key' in p:
                report_result = {'successes': {}, 'errors': {p['key']: report_error}}
            self.finished.emit('error', str(exc) or type(exc).__name__)
        finally:
            if self.operation == 'multi_predict':
                from desktop_app.run_logs import make_report, save_report
                models = p.get('model_ids', [])
                forecast_report['unprocessed'] = [pair for pair in forecast_pairs if pair not in forecast_report['successes'] and pair not in forecast_report['errors']]
                medications = list(dict.fromkeys(key for _, key in forecast_pairs))
                try:
                    report = make_report('forecasting', started, models, medications, forecast_report, error=report_error, horizon=p['horizon'], warehouse_root=p.get('root'))
                    save_report(report)
                except Exception as exc:
                    self.log_warning.emit(f'Run results were not saved to the log: {exc}')
            if self.operation in ('all_tune', 'all_fit', 'batch_tune', 'batch_fit', 'tune', 'fit'):
                from desktop_app.run_logs import make_report, save_report
                models = p.get('model_ids', [p.get('model_id', model.MODEL_ID)])
                medications = p.get('keys', [p['key']] if 'key' in p else [])
                if report_result is not None:
                    report_result.setdefault('codes', p.get('codes', {}))
                if report_result is None:
                    report_result = {'successes': {}, 'errors': {}, 'unprocessed': [(m, k) for m in models for k in medications]}
                if self.operation.startswith('all_') and not medications:
                    medications = list(dict.fromkeys(k for _, k in list(report_result.get('successes', {})) + list(report_result.get('errors', {})) + report_result.get('unprocessed', [])))
                try:
                    report = make_report('tuning' if self.operation.endswith('tune') else 'fitting', started, models, medications, report_result, error=report_error, warehouse_root=p.get('root'))
                    save_report(report)
                except Exception as exc:
                    self.log_warning.emit(f'Run results were not saved to the log: {exc}')


class LocalForecastController(QObject):
    progress = Signal(int, int)
    current = Signal(str, str)
    result = Signal(object)
    outcome = Signal(str, str)
    stopped = Signal()
    log_warning = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread = self.worker = self.cancel_event = None

    @property
    def busy(self):
        return self.thread is not None

    def start(self, operation, inputs):
        if self.busy:
            return False
        self.cancel_event = Event()
        self.thread = QThread(self)
        self.worker = LocalForecastWorker(operation, inputs, self.cancel_event)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.progress)
        self.worker.current.connect(self.current)
        self.worker.result.connect(self.result)
        self.worker.finished.connect(self.outcome)
        self.worker.log_warning.connect(self.log_warning)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self._thread_finished)
        self.thread.start()
        return True

    def cancel(self):
        if self.cancel_event:
            self.cancel_event.set()

    @Slot()
    def _thread_finished(self):
        thread = self.thread
        self.thread = self.worker = self.cancel_event = None
        thread.deleteLater()
        self.stopped.emit()
