import json
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import numpy as np
import pandas as pd
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from forecast_core.models import tsb, weighted_arima_es as weighted
from forecast_core.storage import batch, forecast_results


def make_data(path, length=52):
    rows = []
    for key in ('a', 'b'):
        for i, date in enumerate(pd.date_range('2020-01-01', periods=length, freq='MS')):
            rows.append({'GPO_Key': key, 'Date': date.strftime('%d/%m/%Y'), 'Consumption': (i % 5 == 0) * (10 if key == 'a' else 20)})
    pd.DataFrame(rows).to_csv(path, index=False)


class TSBTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name); self.data = self.root/'data.csv'; make_data(self.data)
    def tearDown(self): self.temp.cleanup()

    def test_hand_calculated_initialization_and_updates(self):
        fitted, p, z = tsb.filter_series([0, 10, 0, 20], .5, .5)
        np.testing.assert_allclose(fitted, [7.5, 3.75, 7.8125, 3.90625])
        self.assertAlmostEqual(p, .65625); self.assertAlmostEqual(z, 16.25)
        f, p, z = tsb.filter_series([0, 0, 0], .5, .5)
        np.testing.assert_equal(f, [0, 0, 0]); self.assertEqual((p, z), (0, 0))
        self.assertAlmostEqual(tsb.filter_series([1, 2, 3, 4, 5, 100], .1, .1)[0][0], 3)

    def test_search_rmse_and_extra_history(self):
        tuning = tsb.tune(self.data, 'a'); series, _ = tsb._load(self.data, 'a')
        scores = {}
        for a in tsb.GRID:
            for b in tsb.GRID:
                _, p, z = tsb.filter_series(series.iloc[:36], a, b)
                scores[(a,b)] = np.sqrt(np.mean((series.iloc[36:48] - p*z)**2))
        expected = min(scores, key=scores.get)
        self.assertEqual((tuning['parameters']['alpha'], tuning['parameters']['beta']), expected)
        self.assertAlmostEqual(tuning['metrics']['validation']['tsb']['rmse'], scores[expected])
        fitted = tsb.fit(self.data, 'a', tuning); self.assertEqual(len(fitted['history']), 52)
        forecast = tsb.predict(fitted, 2)
        self.assertEqual(forecast['dates'], ['2024-05-01', '2024-06-01'])
        self.assertAlmostEqual(forecast['values'][0], fitted['state']['p'] * fitted['state']['z'])

    def test_zero_undefined_invalid_and_compatibility(self):
        frame = pd.read_csv(self.data); frame['Consumption'] = 0; frame.to_csv(self.data, index=False)
        tuning = tsb.tune(self.data, 'a'); m = tuning['metrics']['validation']['tsb']
        self.assertEqual(tuning['parameters'], {'alpha': .05, 'beta': .05})
        self.assertEqual(m['rmse'], 0); self.assertIsNone(m['mape']); self.assertIsNone(m['wmape']); self.assertIsNone(m['rmsse'])
        for change, expected in [('negative', 'nonnegative'), ('duplicate', 'Duplicate'), ('missing', 'consecutive'), ('invalid', 'Invalid'), ('nonnumeric', 'Invalid'), ('short', '48')]:
            bad = frame.copy()
            if change == 'negative': bad.loc[0, 'Consumption'] = -1
            elif change == 'duplicate': bad.loc[0, 'Date'] = bad.loc[1, 'Date']
            elif change == 'missing': bad = bad.drop(index=1)
            elif change == 'invalid': bad.loc[0, 'Date'] = 'not a date'
            elif change == 'nonnumeric':
                bad['Consumption'] = bad['Consumption'].astype(str); bad.loc[0, 'Consumption'] = 'unknown'
            else: bad = bad.drop(index=range(47, 52))
            bad.to_csv(self.data, index=False)
            with self.assertRaisesRegex(weighted.ForecastError, expected): tsb.tune(self.data, 'a')
        make_data(self.data); old = tsb.tune(self.data, 'a'); make_data(self.data, 53)
        with self.assertRaisesRegex(weighted.ForecastError, 'differs'): tsb.fit(self.data, 'a', old)

    def test_batch_tag_forecast_workbook_and_separation(self):
        folder = self.root/'model_parameters'/'tsb'; stamp = datetime(2026, 1, 1)
        t = batch.run_batch('tuning', self.data, ['a', 'b'], folder, self.root, timestamp=stamp, model_type='tsb')
        self.assertEqual(set(t['successes']), {'a', 'b'})
        f = batch.run_batch('fitting', self.data, ['a', 'b'], folder, self.root, timestamp=stamp, model_type='tsb')
        self.assertEqual(set(f['successes']), {'a', 'b'})
        weighted_ref = self.root/'model_parameters'/'weighted_arima_es'/'weighted.json'; weighted_ref.parent.mkdir()
        weighted_ref.write_text('placeholder')
        batch._update(self.root, 'a', 'tuning', weighted_ref)
        self.assertEqual(batch.toggle_active_artifact(self.root, Path(f['successes']['a']))['action'], 'untagged')
        self.assertEqual(batch.latest(self.root, 'a', 'tuning'), str(weighted_ref))
        self.assertEqual(batch.toggle_active_artifact(self.root, Path(f['successes']['a']))['action'], 'tagged')
        result = batch.forecast_batch(self.root, 3, model_type='tsb'); self.assertEqual(set(result['successes']), {'a', 'b'})
        path = forecast_results.save_forecast(self.root, result['successes'], timestamp=stamp)
        self.assertEqual(forecast_results.load_forecast(path), result['successes'])
        self.assertEqual(forecast_results.latest_forecast(self.root, 'tsb'), path)
        self.assertEqual(forecast_results.toggle_forecast(self.root, path)['action'], 'untagged')
        self.assertEqual(forecast_results.toggle_forecast(self.root, path)['action'], 'tagged')
        broken = json.loads(Path(t['successes']['a']).read_text()); broken['model_id'] = 'weighted_arima_es'
        invalid = folder/'bad.json'; invalid.write_text(json.dumps(broken))
        with self.assertRaises(weighted.ForecastError): batch.toggle_active_artifact(self.root, invalid)


class TSBQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])
    def wait(self, condition):
        end = time.monotonic()+15
        while not condition() and time.monotonic() < end:
            self.app.processEvents(); time.sleep(.005)
        self.app.processEvents(); self.assertTrue(condition())

    def test_worker_progress_error_cancel_and_event_loop(self):
        from desktop_app.fitting import LocalForecastController
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); path = root/'data.csv'; make_data(path)
            c = LocalForecastController(); progress = []; outcomes = []; results = []; ticks = []
            c.progress.connect(lambda a,b: progress.append((a,b))); c.outcome.connect(lambda a,b: outcomes.append((a,b))); c.result.connect(results.append)
            timer = QTimer(); timer.timeout.connect(lambda: ticks.append(1)); timer.start(1)
            inputs = {'root': str(root), 'dataset': str(path), 'keys': ['a','missing'], 'output_dir': str(root/'model_parameters'/'tsb'), 'model_id': 'tsb'}
            self.assertTrue(c.start('batch_tune', inputs)); self.wait(lambda: not c.busy)
            self.assertEqual(progress[-1], (2,2)); self.assertIn('missing', results[-1]['errors']); self.assertEqual(outcomes[-1][0], 'error'); self.assertTrue(ticks)
            started = Event()
            def slow(*args, cancel=None, **kwargs):
                started.set()
                while not cancel(): time.sleep(.002)
                raise weighted.Cancelled('cancelled')
            inputs['output_dir'] = str(root/'other')
            with patch('forecast_core.models.tsb.tune', side_effect=slow):
                self.assertTrue(c.start('batch_tune', inputs)); self.wait(started.is_set); c.cancel(); self.wait(lambda: not c.busy)
            self.assertEqual(outcomes[-1][0], 'cancelled'); timer.stop()

    def test_compiled_root_and_model_comparison(self):
        from desktop_app.ui import warehouse
        from desktop_app.ui.comparison import ComparisonDialog
        from forecast_core.tests.test_forecast_results import result as weighted_result
        with tempfile.TemporaryDirectory() as d:
            with patch.object(warehouse, '__compiled__', True, create=True), patch.object(warehouse.QStandardPaths, 'writableLocation', return_value=d):
                root = warehouse.default_warehouse_root()
            self.assertEqual(root, Path(d)/'warehouse')
            path = root/'data.csv'; path.parent.mkdir(parents=True); make_data(path)
            folder = root/'model_parameters'/'tsb'
            batch.run_batch('tuning', path, ['a'], folder, root, model_type='tsb')
            batch.run_batch('fitting', path, ['a'], folder, root, model_type='tsb')
            tsb_result = batch.forecast_batch(root, 2, model_type='tsb')['successes']
            old = {'a': weighted_result('a')}
            stamp = datetime(2026, 1, 1)
            weighted_path = forecast_results.save_forecast(root, old, timestamp=stamp)
            tsb_path = forecast_results.save_forecast(root, tsb_result, timestamp=stamp)
            self.assertEqual(forecast_results.latest_forecast(root), weighted_path)
            self.assertEqual(forecast_results.latest_forecast(root, 'tsb'), tsb_path)
            forecast_results.toggle_forecast(root, tsb_path)
            self.assertEqual(forecast_results.latest_forecast(root), weighted_path)
            dialog = ComparisonDialog(2, False, results=old, medications=['a'], model_results={'weighted_arima_es': old, 'tsb': tsb_result})
            panel = dialog.panels[0]; panel.picker.setCurrentText('a'); self.app.processEvents()
            self.assertEqual(panel.model.currentText(), 'Weighted ARIMA_ES')
            self.assertEqual(panel.chart.forecast, tuple(old['a']['values']))
            panel.model.setCurrentIndex(1); self.app.processEvents()
            self.assertIn('TSB', panel.model.currentText())
            self.assertEqual(panel.chart.forecast, tuple(tsb_result['a']['values']))
            dialog.close(); self.app.processEvents()

    def test_real_tsb_dialog_and_model_selection(self):
        from desktop_app.ui.main_window import MainWindow
        from desktop_app.ui.fitting import MODEL_NAMES
        with tempfile.TemporaryDirectory() as d:
            w = MainWindow(); w.show(); self.app.processEvents(); w.inputs.browser.root = Path(d)
            path = str(Path(d)/'data.csv'); make_data(path)
            w._warehouse_changed({'consumption_data': [path]}); self.wait(lambda: not w.catalog_controller.busy)
            w.open_tuning_dialog(MODEL_NAMES[2]); self.assertIsNotNone(w.fitting_dialog)
            w.fitting_dialog.accept()
            self.assertEqual(w.fitting_dialog.list.count(), 2); w.fitting_dialog.select_all.click(); w.fitting_dialog.run.click()
            self.wait(lambda: not w.local_controller.busy)
            self.assertTrue(batch.latest(Path(d), 'a', 'tuning', 'tsb'))
            self.assertTrue(w.run_button.isEnabled()); self.assertIn('completed', w.tuning.cards[MODEL_NAMES[2]].status_label.text())
            w.open_fitting_dialog(MODEL_NAMES[2]); w.fitting_dialog.accept(); w.fitting_dialog.select_all.click(); w.fitting_dialog.run.click()
            self.wait(lambda: not w.local_controller.busy)
            self.assertTrue(batch.latest(Path(d), 'b', 'fitting', 'tsb'))
            w.period.setCurrentIndex(2); w.run_forecast()
            w.fitting_dialog.checkboxes['tsb'].click(); w.fitting_dialog.run.click()
            self.wait(lambda: not w.local_controller.busy)
            self.assertEqual(set(w.forecast_results), {'a', 'b'})
            self.assertIn('TSB', w.forecast.local_model_selector.currentText())
            self.assertEqual(w.forecast.local_table.rowCount(), 2)
            w.forecast_results = {}; w.load_latest(); self.wait(lambda: not w.local_controller.busy)
            self.assertEqual(set(w.forecast_results), {'a', 'b'})
            w.close(); self.app.processEvents()
