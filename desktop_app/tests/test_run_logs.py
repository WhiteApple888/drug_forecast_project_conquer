import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from threading import Event
import subprocess
import sys
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from desktop_app import run_logs
from desktop_app.fitting import LocalForecastWorker
from desktop_app.ui.run_history import RunHistoryDialog


class RunLogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.started = datetime(2026, 12, 8, 11, 24).astimezone()

    def report(self, operation='tuning', models=('tsb',), result=None):
        result = result or {'successes': {'a very long medication name': '/some/long/path.json'}, 'errors': {'b': 'complete error\nsecond line'}, 'unprocessed': ['c'], 'cancelled': True}
        return run_logs.make_report(operation, self.started, list(models), ['a very long medication name', 'b', 'c'], result)

    def test_names_collision_round_trip_and_all_operations(self):
        names = ['weighted_arima_es', 'tsb', 'willemain_bootstrap', 'random_forest', 'xgboost', 'lightgbm']
        for operation in ('tuning', 'fitting'):
            for model in names:
                report = self.report(operation, (model,))
                first = run_logs.save_report(report, self.root); second = run_logs.save_report(report, self.root)
                spelling = 'willeamaine' if model == 'willemain_bootstrap' else model
                self.assertEqual(first.name, f'{spelling}_{operation}_logs_20261208_11_24.json')
                self.assertEqual(second.stem, first.stem + '_2')
                self.assertEqual(run_logs.load_report(first), report)
            all_result = {'successes': {('tsb', 'a'): 'path'}, 'errors': {('xgboost', 'b'): 'failure'}, 'unprocessed': [('tsb', 'b')], 'cancelled': True}
            report = self.report(operation, ('tsb', 'xgboost'), all_result)
            self.assertTrue(run_logs.save_report(report, self.root).name.startswith(f'run_all_{operation}_logs_'))
            self.assertEqual(report['counts'], {'succeeded': 1, 'failed': 1, 'unprocessed': 1})

    def test_malformed_and_unsupported_files(self):
        path = self.root / 'bad.json'; path.write_text('{')
        with self.assertRaisesRegex(ValueError, 'Cannot read'): run_logs.load_report(path)
        path.write_text(json.dumps({'version': 900}))
        with self.assertRaisesRegex(ValueError, 'Unsupported'): run_logs.load_report(path)
        with self.assertRaisesRegex(ValueError, 'Cannot read'): run_logs.load_report(self.root / 'missing')

    def test_report_loads_in_a_new_process(self):
        path = run_logs.save_report(self.report(), self.root)
        code = "import sys; from desktop_app.run_logs import load_report; print(load_report(sys.argv[1])['status'])"
        output = subprocess.check_output([sys.executable, '-c', code, str(path)], text=True)
        self.assertEqual(output.strip(), 'cancelled')

    def test_batch_cancellation_retains_completed_pairs(self):
        from forecast_core.storage.batch import run_batch
        from forecast_core.models.weighted_arima_es import Cancelled
        def tune(dataset, key, **kwargs):
            if key == 'b': raise Cancelled('Stopped')
            return {}
        with patch('forecast_core.storage.batch.MODELS') as models, patch('forecast_core.storage.batch.resolve_references', return_value={}), patch('forecast_core.storage.batch._update'):
            models.__getitem__.return_value.tune.side_effect = tune
            with self.assertRaises(Cancelled) as caught:
                run_batch('tuning', self.root / 'data', ['a', 'b', 'c'], self.root, self.root)
        self.assertIn('a', caught.exception.partial_result['successes'])
        self.assertEqual(caught.exception.partial_result['unprocessed'], ['b', 'c'])

    def test_source_and_compiled_location(self):
        self.assertEqual(run_logs.logs_directory(), Path(run_logs.__file__).resolve().parent / 'logs')
        with patch.object(run_logs, '__compiled__', True, create=True), patch.object(run_logs.QStandardPaths, 'writableLocation', return_value=str(self.root)):
            self.assertEqual(run_logs.logs_directory(), self.root / 'logs')

    def test_worker_saves_and_reports_storage_failure(self):
        inputs = {'dataset': 'data', 'root': '.', 'keys': ['a', 'b'], 'output_dir': '.', 'model_id': 'tsb'}
        for operation in ('batch_tune', 'batch_fit'):
            with self.subTest(operation=operation), patch('forecast_core.storage.batch.run_batch', return_value={'successes': {'a': 'artifact'}, 'errors': {'b': 'reason'}}), patch('desktop_app.run_logs.logs_directory', return_value=self.root):
                worker = LocalForecastWorker(operation, inputs, Event()); states = []; worker.finished.connect(lambda *a: states.append(a)); worker.run()
                self.assertEqual(states[0][0], 'error')
            self.assertEqual(len(list(self.root.glob('*.json'))), 2 if operation == 'batch_fit' else 1)
        with patch('forecast_core.storage.batch.run_batch', return_value={'successes': {'a': 'artifact'}, 'errors': {}}), patch('desktop_app.run_logs.save_report', side_effect=OSError('disk full')):
            worker = LocalForecastWorker('batch_fit', inputs, Event()); states = []; warnings = []; worker.finished.connect(lambda *a: states.append(a)); worker.log_warning.connect(warnings.append); worker.run()
            self.assertEqual(states[0][0], 'completed'); self.assertIn('disk full', warnings[0])

    def test_history_and_report_filter_keyboard_and_reopen(self):
        report = self.report(); run_logs.save_report(report, self.root)
        parent = QWidget(); parent.resize(700, 500); parent.show()
        with patch('desktop_app.ui.run_history.logs_directory', return_value=self.root):
            dialog = RunHistoryDialog(parent, 'tuning'); dialog.open(); self.app.processEvents()
            self.assertEqual(dialog.history.count(), 1); dialog.history.setCurrentRow(0); QTest.keyClick(dialog.history, Qt.Key.Key_Return); self.app.processEvents()
            self.assertEqual(dialog.proxy.rowCount(), 1); self.assertIn('second line', dialog.details.toPlainText())
            dialog.status_filter.setCurrentIndex(3); dialog.search.setText('long medication'); self.assertEqual(dialog.proxy.rowCount(), 1)
            dialog.search.clear(); dialog.model_filter.setCurrentIndex(1); self.assertEqual(dialog.proxy.rowCount(), 3)
            dialog.back.click(); self.assertEqual(dialog.stack.currentIndex(), 0)
            QTest.keyClick(dialog, Qt.Key.Key_Escape); self.app.processEvents(); self.assertFalse(dialog.isVisible())
            reopened = RunHistoryDialog(parent, 'tuning'); self.assertEqual(reopened.history.count(), 1); reopened.reject()
        parent.close()

    def test_history_design_for_each_model_workflow(self):
        for operation in ('tuning', 'fitting', 'forecasting'):
            run_logs.save_report(self.report(operation), self.root)
        parent = QWidget(); parent.resize(900, 600); parent.show()
        with patch('desktop_app.ui.run_history.logs_directory', return_value=self.root):
            for operation in ('tuning', 'fitting', 'forecasting'):
                with self.subTest(operation=operation):
                    dialog = RunHistoryDialog(parent, operation); dialog.open()
                    for _ in range(100):
                        self.app.processEvents()
                        if dialog.history.count(): break
                        QTest.qWait(10)
                    self.assertEqual(dialog.history.count(), 1)
                    item = dialog.history.item(0)
                    self.assertIn('08 Dec 2026', item.text())
                    self.assertIn('1 succeeded', item.text())
                    self.assertIn('1 failed', item.text())
                    self.assertIn('1 unprocessed', item.text())
                    self.assertEqual(dialog.history.objectName(), 'preparationHistory')
                    self.assertEqual(dialog.open_button.objectName(), 'primaryButton')
                    dialog.history.setCurrentRow(0); dialog.open_button.click()
                    for _ in range(100):
                        self.app.processEvents()
                        if dialog.stack.currentIndex() == 1: break
                        QTest.qWait(10)
                    self.assertEqual(dialog.stack.currentIndex(), 1)
                    dialog.back.click(); self.assertEqual(dialog.stack.currentIndex(), 0)
                    dialog.reject()
        parent.close()

    def test_both_page_entry_points_and_focus_return(self):
        from desktop_app.ui.main_window import MainWindow
        with patch('desktop_app.ui.run_history.logs_directory', return_value=self.root):
            window = MainWindow(); window.show()
            for page, operation, index in ((window.tuning, 'tuning', 4), (window.fitting, 'fitting', 5), (window.forecast, 'forecasting', 2)):
                window.navigate(index); page.view_logs.setFocus(); page.view_logs.click(); self.app.processEvents()
                self.assertEqual(window.run_history.operation, operation)
                if operation == 'forecasting':
                    for _ in range(100):
                        if window.run_history.history_message.text() != 'Loading saved runs…': break
                        QTest.qWait(10)
                self.assertIn('No saved runs', window.run_history.history_message.text())
                QTest.keyClick(window.run_history, Qt.Key.Key_Escape); self.app.processEvents()
                self.assertTrue(page.view_logs.hasFocus())
            window.close(); self.app.processEvents()

    def test_forecast_reports_and_cancellation(self):
        from forecast_core.models.weighted_arima_es import Cancelled
        inputs = {'root': str(self.root), 'horizon': 6, 'model_ids': ['tsb', 'random_forest']}
        index = {'a': {'tsb': {'fitting': 'a'}, 'random_forest': {'fitting': 'a'}},
                 'b': {'tsb': {'fitting': 'b'}}}
        partial = {'successes': {'a': {'forecast': 1}}, 'errors': {}, 'unprocessed': ['b'], 'cancelled': True}
        cancelled = Cancelled('Stopped'); cancelled.partial_result = partial
        cases = [({'successes': {'a': {}}, 'errors': {'b': 'bad'}}, 'partial'),
                 ({'successes': {}, 'errors': {'a': 'bad', 'b': 'bad'}}, 'failed'),
                 (cancelled, 'cancelled')]
        for batch, expected in cases:
            inputs['model_ids'] = ['tsb'] if expected != 'cancelled' else ['tsb', 'random_forest']
            effect = batch if isinstance(batch, Exception) else None
            with patch('forecast_core.storage.batch._read_index', return_value=index), \
                 patch('forecast_core.storage.batch.forecast_batch', side_effect=effect, return_value=batch), \
                 patch('forecast_core.storage.forecast_results.save_forecast', return_value=str(self.root / 'forecast_results' / 'forecast.xlsx')), \
                 patch('desktop_app.run_logs.logs_directory', return_value=self.root):
                worker = LocalForecastWorker('multi_predict', inputs, Event()); states = []; results = []
                worker.finished.connect(lambda *args: states.append(args)); worker.result.connect(results.append); worker.run()
            path = max(self.root.glob('*forecasting*.json'), key=lambda p: p.stat().st_mtime_ns)
            report = run_logs.load_report(path)
            self.assertEqual(report['status'], expected)
            self.assertEqual(report['horizon'], 6)
            if expected == 'partial':
                self.assertEqual(report['saved_paths']['tsb'], 'forecast_results/forecast.xlsx')
                self.assertEqual(report['outcomes'][0]['artifact'], 'forecast_results/forecast.xlsx')
            if expected == 'cancelled':
                self.assertEqual(report['counts'], {'succeeded': 1, 'failed': 0, 'unprocessed': 2})
                self.assertIn('a', results[0]['models']['tsb'])
                self.assertEqual(states[0][0], 'cancelled')

    def test_forecast_history_persists_and_opens(self):
        report = run_logs.make_report('forecasting', self.started, ['tsb'], ['a'],
            {'successes': {'a': '/forecast.xlsx'}, 'errors': {}, 'saved_paths': {'tsb': '/forecast.xlsx'}}, horizon=12)
        path = run_logs.save_report(report, self.root)
        run_logs.save_report(self.report(), self.root)
        code = "import sys; from desktop_app.run_logs import load_report; print(load_report(sys.argv[1])['horizon'])"
        self.assertEqual(subprocess.check_output([sys.executable, '-c', code, str(path)], text=True).strip(), '12')
        parent = QWidget(); parent.resize(400, 300); parent.show()
        with patch('desktop_app.ui.run_history.logs_directory', return_value=self.root):
            dialog = RunHistoryDialog(parent, 'forecasting'); dialog.open()
            for _ in range(100):
                if dialog.history.count(): break
                QTest.qWait(10)
            self.assertEqual(dialog.history.count(), 1)
            dialog.history.setCurrentRow(0); dialog._open_item(dialog.history.currentItem())
            for _ in range(100):
                if dialog.stack.currentIndex() == 1: break
                QTest.qWait(10)
            self.assertEqual(dialog.stack.currentIndex(), 1)
            self.assertIn('12 months', dialog.subtitle.text())
            self.assertIn('/forecast.xlsx', dialog.details.toPlainText())
            dialog.back.click(); QTest.keyClick(dialog, Qt.Key.Key_Escape)
        parent.close()

    def test_forecast_log_failure_does_not_change_success(self):
        inputs = {'root': str(self.root), 'horizon': 3, 'model_ids': ['tsb']}
        index = {'a': {'tsb': {'fitting': 'a'}}}
        with patch('forecast_core.storage.batch._read_index', return_value=index), \
             patch('forecast_core.storage.batch.forecast_batch', return_value={'successes': {'a': {}}, 'errors': {}}), \
             patch('forecast_core.storage.forecast_results.save_forecast', return_value='/saved.xlsx'), \
             patch('desktop_app.run_logs.save_report', side_effect=OSError('disk full')):
            worker = LocalForecastWorker('multi_predict', inputs, Event()); states = []; warnings = []
            worker.finished.connect(lambda *args: states.append(args)); worker.log_warning.connect(warnings.append); worker.run()
        self.assertEqual(states[0][0], 'completed'); self.assertIn('disk full', warnings[0])

    def test_forecast_batch_cancel_keeps_completed(self):
        from forecast_core.storage.batch import forecast_batch
        from forecast_core.models.weighted_arima_es import Cancelled
        index = {key: {'tsb': {'fitting': key}} for key in ('a', 'b', 'c')}
        def predict(artifact, horizon, **kwargs):
            if artifact == 'b': raise Cancelled('Stopped')
            return {'gpo_key': artifact, 'model_id': 'tsb'}
        with patch('forecast_core.storage.batch._read_index', return_value=index), patch('forecast_core.storage.batch.MODELS') as models:
            models.__getitem__.return_value.load_artifact.side_effect = lambda ref, kind: ref
            models.__getitem__.return_value.predict.side_effect = predict
            with self.assertRaises(Cancelled) as caught: forecast_batch(self.root, 3, model_type='tsb')
        self.assertIn('a', caught.exception.partial_result['successes'])
        self.assertEqual(caught.exception.partial_result['unprocessed'], ['b', 'c'])

    def test_large_report_filter_and_small_window_scroll(self):
        rows = {f'medication {i}': '/artifact' for i in range(3000)}
        report = self.report(result={'successes': rows, 'errors': {}, 'unprocessed': [], 'cancelled': False})
        parent = QWidget(); parent.resize(400, 300); parent.show()
        dialog = RunHistoryDialog(parent, 'tuning', report); dialog.open(); self.app.processEvents()
        self.assertEqual(dialog.proxy.rowCount(), 3000)
        dialog.search.setText('medication 2999'); self.assertEqual(dialog.proxy.rowCount(), 1)
        self.assertEqual(dialog.geometry(), parent.rect())
        dialog.reject(); parent.close()

if __name__ == '__main__': unittest.main()
