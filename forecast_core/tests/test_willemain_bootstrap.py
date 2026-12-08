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
from forecast_core.models import willemain_bootstrap as wb, weighted_arima_es as weighted
from forecast_core.storage import batch, forecast_results
from forecast_core.tests.test_tsb import make_data


class WillemainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name); self.data = self.root/'data.csv'; make_data(self.data)
    def tearDown(self): self.tmp.cleanup()

    def test_transitions_and_simulation_against_independent_paths(self):
        self.assertEqual(wb.transition_probabilities([0, 1, 1, 0]), (1., .5))
        self.assertEqual(wb.transition_probabilities([0, 0, 0]), (0., .5))
        self.assertEqual(wb.transition_probabilities([1, 1, 1]), (.5, 1.))
        self.assertEqual(wb.transition_probabilities([0, 1]), (1., .5))
        zero = wb.simulate([0, 0], 4, 500, .05)
        self.assertTrue(all(v == [0.]*4 for v in zero.values()))
        values = [0, 4, 0, 8, 8]; rng = np.random.default_rng(42); paths = np.zeros((500, 5))
        for b in range(500):
            state = True
            for t in range(5):
                state = rng.random() < (.5 if state else 1.)
                if state: paths[b, t] = max(0, rng.choice([4., 8., 8.]) * rng.normal(1, .05))
        got = wb.simulate(values, 5, 500, .05)
        self.assertEqual(got, wb.simulate(values, 5, 500, .05))
        for key, percentile in [('values', 50), ('lower_80', 10), ('upper_80', 90), ('lower_95', 2.5), ('upper_95', 97.5)]:
            np.testing.assert_allclose(got[key], np.percentile(paths, percentile, axis=0))
        self.assertTrue((paths >= 0).all())
        self.assertTrue(np.all(np.array(got['lower_95']) <= got['lower_80']))
        self.assertTrue(np.all(np.array(got['upper_95']) >= got['upper_80']))

    def test_search_selection_inner_and_all_history(self):
        tuning = wb.tune(self.data, 'a'); series, _ = wb._load(self.data, 'a')
        candidates = {}
        for n in (500, 1000):
            for jitter in (0., .01, .05):
                pred = wb.simulate(series.iloc[:36], 12, n, jitter)['values']
                candidates[(n, jitter)] = np.sqrt(np.mean((series.iloc[36:48] - pred)**2))
        best = min(candidates, key=candidates.get)
        self.assertEqual((tuning['parameters']['n_boot'], tuning['parameters']['jitter_std']), best)
        inner = wb.simulate(series.iloc[:24], 12, **tuning['parameters'])['values']
        self.assertEqual(tuning['metrics']['inner_validation'][wb.MODEL_ID], weighted.metrics(series.iloc[24:36], inner, series.iloc[:24]))
        fitted = wb.fit(self.data, 'a', tuning)
        self.assertEqual(len(fitted['history']), 52)
        prediction = wb.predict(fitted, 2)
        self.assertEqual(prediction['dates'], ['2024-05-01', '2024-06-01'])
        self.assertEqual(prediction['random_seed'], 42)
        make_data(self.data, 53)
        with self.assertRaisesRegex(weighted.ForecastError, 'differs'): wb.fit(self.data, 'a', tuning)

    def test_undefined_and_invalid_data(self):
        frame = pd.read_csv(self.data); frame['Consumption'] = 0; frame.to_csv(self.data, index=False)
        tuning = wb.tune(self.data, 'a'); scores = tuning['metrics']['validation'][wb.MODEL_ID]
        self.assertEqual(scores['rmse'], 0); self.assertIsNone(scores['mape']); self.assertIsNone(scores['wmape']); self.assertIsNone(scores['rmsse'])
        forecast = wb.predict(wb.fit(self.data, 'a', tuning), 3)
        self.assertEqual(forecast['values'], [0.]*3)
        self.assertTrue(all(bounds == [0.]*3 for bounds in forecast['intervals'].values()))
        for change, expected in [('negative', 'nonnegative'), ('duplicate', 'Duplicate'), ('missing', 'consecutive'), ('invalid', 'Invalid'), ('nonnumeric', 'Invalid'), ('short', '48')]:
            bad = frame.copy()
            if change == 'negative': bad.loc[0, 'Consumption'] = -1
            elif change == 'duplicate': bad.loc[0, 'Date'] = bad.loc[1, 'Date']
            elif change == 'missing': bad = bad.drop(index=1)
            elif change == 'invalid': bad.loc[0, 'Date'] = 'bad date'
            elif change == 'nonnumeric': bad['Consumption'] = bad['Consumption'].astype(str); bad.loc[0, 'Consumption'] = 'bad'
            else: bad = bad.drop(index=range(47, 52))
            bad.to_csv(self.data, index=False)
            with self.assertRaisesRegex(weighted.ForecastError, expected): wb.tune(self.data, 'a')

    def test_batch_activation_reload_and_model_separation(self):
        folder = self.root/'model_parameters'/wb.MODEL_ID; stamp = datetime(2026, 1, 1)
        tuned = batch.run_batch('tuning', self.data, ['a', 'b'], folder, self.root, timestamp=stamp, model_type=wb.MODEL_ID)
        self.assertEqual(set(tuned['successes']), {'a', 'b'})
        fitted = batch.run_batch('fitting', self.data, ['a', 'b'], folder, self.root, timestamp=stamp, model_type=wb.MODEL_ID)
        self.assertEqual(set(fitted['successes']), {'a', 'b'})
        other = self.root/'model_parameters'/'weighted_arima_es'/'old.json'; other.parent.mkdir(); other.write_text('old')
        batch._update(self.root, 'a', 'tuning', other)
        file = Path(fitted['successes']['a'])
        self.assertEqual(batch.toggle_active_artifact(self.root, file)['action'], 'untagged')
        self.assertEqual(batch.latest(self.root, 'a', 'tuning'), str(other))
        self.assertEqual(batch.toggle_active_artifact(self.root, file)['action'], 'tagged')
        self.assertEqual(batch.latest(self.root, 'a', 'fitting', wb.MODEL_ID), str(file))
        forecasts = batch.forecast_batch(self.root, 3, model_type=wb.MODEL_ID)['successes']
        self.assertEqual(set(forecasts), {'a', 'b'})
        from forecast_core.tests.test_forecast_results import result as weighted_result
        weighted_path = forecast_results.save_forecast(self.root, {'a': weighted_result('a')}, timestamp=stamp)
        path = forecast_results.save_forecast(self.root, forecasts, timestamp=stamp)
        self.assertNotEqual(path, weighted_path)
        self.assertEqual(forecast_results.latest_forecast(self.root), weighted_path)
        self.assertEqual(forecast_results.load_forecast(path), forecasts)
        self.assertEqual(forecast_results.toggle_forecast(self.root, path)['action'], 'untagged')
        self.assertEqual(forecast_results.toggle_forecast(self.root, path)['action'], 'tagged')
        self.assertEqual(forecast_results.latest_forecast(self.root), weighted_path)
        broken = json.loads(Path(tuned['successes']['a']).read_text()); broken['model_id'] = 'tsb'
        bad = folder/'bad.json'; bad.write_text(json.dumps(broken))
        with self.assertRaises(weighted.ForecastError): batch.toggle_active_artifact(self.root, bad)


class WillemainQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])
    def wait(self, condition, timeout=30):
        end = time.monotonic()+timeout
        while not condition() and time.monotonic() < end:
            self.app.processEvents(); time.sleep(.005)
        self.app.processEvents(); self.assertTrue(condition())

    def test_worker_progress_errors_cancel_and_event_loop(self):
        from desktop_app.fitting import LocalForecastController
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); path = root/'data.csv'; make_data(path)
            c = LocalForecastController(); progress = []; outcomes = []; results = []; ticks = []
            c.progress.connect(lambda a,b: progress.append((a,b))); c.outcome.connect(lambda a,b: outcomes.append((a,b))); c.result.connect(results.append)
            timer = QTimer(); timer.timeout.connect(lambda: ticks.append(1)); timer.start(1)
            inputs = {'root': str(root), 'dataset': str(path), 'keys': ['a', 'missing'], 'output_dir': str(root/'model_parameters'/wb.MODEL_ID), 'model_id': wb.MODEL_ID}
            self.assertTrue(c.start('batch_tune', inputs)); self.wait(lambda: not c.busy)
            self.assertEqual(progress[-1], (2,2)); self.assertIn('missing', results[-1]['errors']); self.assertEqual(outcomes[-1][0], 'error'); self.assertTrue(ticks)
            started = Event()
            def slow(*args, cancel=None, **kwargs):
                started.set()
                while not cancel(): time.sleep(.002)
                raise weighted.Cancelled('cancelled')
            with patch('forecast_core.models.willemain_bootstrap.tune', side_effect=slow):
                inputs['output_dir'] = str(root/'other'); self.assertTrue(c.start('batch_tune', inputs)); self.wait(started.is_set); c.cancel(); self.wait(lambda: not c.busy)
            self.assertEqual(outcomes[-1][0], 'cancelled'); timer.stop()

    def test_real_ui_and_compiled_root(self):
        from desktop_app.ui import warehouse
        from desktop_app.ui.main_window import MainWindow
        from desktop_app.ui.comparison import ComparisonDialog
        from forecast_core.tests.test_forecast_results import result as weighted_result
        with tempfile.TemporaryDirectory() as d:
            with patch.object(warehouse, '__compiled__', True, create=True), patch.object(warehouse.QStandardPaths, 'writableLocation', return_value=d):
                root = warehouse.default_warehouse_root()
            self.assertEqual(root, Path(d)/'warehouse'); root.mkdir(); path = root/'data.csv'; make_data(path)
            w = MainWindow(); w.show(); self.app.processEvents(); w.inputs.browser.root = root
            w._warehouse_changed({'consumption_data': [str(path)]}); self.wait(lambda: not w.catalog_controller.busy)
            w.open_tuning_dialog(wb.MODEL_LABEL); w.fitting_dialog.accept(); w.fitting_dialog.select_all.click(); w.fitting_dialog.run.click()
            self.assertFalse(w.run_button.isEnabled()); self.wait(lambda: not w.local_controller.busy)
            self.assertIn('completed', w.tuning.cards[wb.MODEL_LABEL].status_label.text())
            w.open_fitting_dialog(wb.MODEL_LABEL); w.fitting_dialog.accept(); w.fitting_dialog.select_all.click(); w.fitting_dialog.run.click(); self.wait(lambda: not w.local_controller.busy)
            active = Path(batch.latest(root, 'b', 'fitting', wb.MODEL_ID))
            self.assertTrue(str(active).startswith(str(root/'model_parameters'/wb.MODEL_ID)))
            browser = w.inputs.browser; browser.open_category('Model Parameters'); self.wait(lambda: browser.artifact_task is None)
            self.assertTrue(browser.is_tagged(active)); self.assertTrue(browser.rename_file(active, 'renamed.json'))
            active = active.with_name('renamed.json'); self.assertTrue(browser.is_tagged(active))
            w.period.setCurrentIndex(2); w.run_forecast(); w.fitting_dialog.checkboxes[wb.MODEL_ID].click(); w.fitting_dialog.run.click(); self.wait(lambda: not w.local_controller.busy)
            self.assertEqual(set(w.forecast_results), {'a', 'b'}); self.assertEqual(w.forecast.local_model_selector.currentText(), wb.MODEL_LABEL)
            self.assertEqual(w.forecast.local_table.item(0, 3).text(), wb.MODEL_LABEL)
            results = w.forecast_results; old = {'a': weighted_result('a')}
            dialog = ComparisonDialog(2, False, results=old, medications=['a'], model_results={'weighted_arima_es': old, wb.MODEL_ID: results})
            panel = dialog.panels[0]; panel.picker.setCurrentText('a'); panel.model.setCurrentIndex(panel.model.findData(wb.MODEL_ID)); self.app.processEvents()
            self.assertEqual(panel.chart.forecast, tuple(results['a']['values'])); dialog.close()
            w.forecast_results = {}; w.load_latest(); self.wait(lambda: not w.local_controller.busy); self.assertEqual(set(w.forecast_results), {'a', 'b'})
            w.close(); self.app.processEvents()
