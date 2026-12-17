"""Deterministic model and Qt workflow tests for local weighted forecasts."""
import json
import os
import tempfile
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import numpy as np
import pandas as pd
from forecast_core.models import weighted_arima_es as m

ES = {'trend': None, 'seasonal': None, 'damped_trend': False, 'seasonal_periods': None, 'initialization_method': 'estimated'}


def dataset(path, length=52):
    pd.DataFrame({'GPO_Key': ['drug']*length, 'Date': pd.date_range('2020-01-01', periods=length, freq='MS').strftime('%d/%m/%Y'),
                  'Consumption': [20 + i*.2 + (i % 4) for i in range(length)], 'Pivot_Type': ['monthly']*length}).to_csv(path, index=False)


def fast_tune(path, key, **kwargs):
    return m.tune(path, key, arima_orders=[(1,0,0)], es_configs=[ES], **kwargs)


class WeightedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name); self.path = self.root/'data.csv'; dataset(self.path)
    def tearDown(self): self.temp.cleanup()

    def test_tune_fit_save_load_predict(self):
        tuning = fast_tune(self.path, 'drug')
        self.assertEqual(tuning['split']['train_end'], '2022-12-01')
        self.assertEqual(tuning['split']['validation_end'], '2023-12-01')
        self.assertAlmostEqual(sum([tuning['parameters']['arima_weight'], tuning['parameters']['es_weight']]), 1)
        m.save_artifact(tuning, self.root/'tuning.json')
        fitted = m.fit(self.path, 'drug', m.load_artifact(self.root/'tuning.json', 'tuning'))
        m.save_artifact(fitted, self.root/'fitted.json')
        result = m.predict(m.load_artifact(self.root/'fitted.json', 'fitted'), 3)
        self.assertEqual(result['dates'], ['2024-05-01', '2024-06-01', '2024-07-01'])
        self.assertEqual(len(result['values']), 3)
        self.assertTrue(np.isfinite(result['values']).all())
        self.assertEqual(json.loads((self.root/'fitted.json').read_text())['dataset']['gpo_key'], 'drug')
        code = "from forecast_core.models.weighted_arima_es import load_artifact,predict; import sys; print(len(predict(load_artifact(sys.argv[1],'fitted'),2)['values']))"
        output = subprocess.check_output([sys.executable, '-c', code, str(self.root/'fitted.json')], text=True)
        self.assertEqual(output.strip(), '2')

    def test_post_validation_data_cannot_change_selection(self):
        one = fast_tune(self.path, 'drug')
        df = pd.read_csv(self.path); df.loc[48:, 'Consumption'] = 10000; df.to_csv(self.path, index=False)
        two = fast_tune(self.path, 'drug')
        self.assertEqual(one['parameters'], two['parameters'])
        self.assertEqual(one['metrics'], two['metrics'])

    def test_weights_and_undefined_metrics(self):
        self.assertEqual(m.optimize_weights([10,20], [10,20], [0,0]), (1,0))
        self.assertEqual(m.optimize_weights([0,0], [10,20], [0,0]), (0,1))
        scores = m.metrics([0,0], [1,2], [5,5,5])
        self.assertIsNone(scores['mape']); self.assertIsNone(scores['wmape']); self.assertIsNone(scores['rmsse']); self.assertIsNone(scores['msse'])

    def test_dataset_contract_metadata_is_preserved(self):
        frame = pd.read_csv(self.path)
        frame['contract_start'] = '01/05/2024'; frame['contract_end'] = '01/04/2025'; frame['SBA_Category'] = 'Smooth'
        frame.to_csv(self.path, index=False)
        _, source = m.load_series(self.path, 'drug')
        self.assertEqual((source['contract_start'], source['contract_end'], source['category']), ('2024-05-01', '2025-04-01', 'Smooth'))

    def test_bad_inputs_short_duplicates_gaps(self):
        dataset(self.path, 47)
        with self.assertRaisesRegex(m.ForecastError, '48'): m.load_series(self.path, 'drug')
        dataset(self.path); df = pd.read_csv(self.path); df.loc[3,'Date'] = df.loc[2,'Date']; df.to_csv(self.path,index=False)
        with self.assertRaisesRegex(m.ForecastError, 'Duplicate'): m.load_series(self.path, 'drug')
        dataset(self.path); df = pd.read_csv(self.path).drop(index=3); df.to_csv(self.path,index=False)
        with self.assertRaisesRegex(m.ForecastError, 'consecutive'): m.load_series(self.path, 'drug')
        with self.assertRaisesRegex(m.ForecastError, 'not found'): m.load_series(self.path, 'other')
        dataset(self.path); df = pd.read_csv(self.path); df['contract_start'] = '01/01/2024'; df.to_csv(self.path,index=False)
        with self.assertRaisesRegex(m.ForecastError, 'strictly before'): m.load_series(self.path, 'drug')

    def test_failed_fits_cancel_and_changed_input(self):
        with patch.object(m, '_fit_arima', side_effect=ValueError('bad')):
            with self.assertRaisesRegex(m.ForecastError, 'All ARIMA'): fast_tune(self.path,'drug')
        with self.assertRaises(m.Cancelled): fast_tune(self.path, 'drug', cancel=lambda: True)
        tuning = fast_tune(self.path, 'drug')
        with patch.object(m, '_fit_es', side_effect=ValueError('bad final fit')):
            with self.assertRaisesRegex(m.ForecastError, 'Final fit failed'): m.fit(self.path, 'drug', tuning)
        dataset(self.path, 53)
        with self.assertRaisesRegex(m.ForecastError, 'differs'): m.fit(self.path, 'drug', tuning)
        with self.assertRaises(m.ForecastError): m.load_artifact(self.path, 'fitted')


class QtWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, predicate, timeout=20):
        end = time.monotonic()+timeout
        while not predicate() and time.monotonic() < end:
            self.app.processEvents(); time.sleep(.01)
        self.app.processEvents(); self.assertTrue(predicate())

    def test_tune_fit_predict_connections(self):
        from desktop_app.ui.main_window import MainWindow
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); path = root/'data.csv'; dataset(path)
            w = MainWindow(); w.show(); self.app.processEvents()
            w.inputs.browser.root = root
            w._warehouse_changed({'consumption_data': [str(path)]})
            self.wait(lambda: not w.catalog_controller.busy)
            self.assertEqual(w.forecast.drug.itemText(0), 'drug')
            real_tune = m.tune
            def fast(*args, **kwargs): return real_tune(*args, arima_orders=[(1,0,0)], es_configs=[ES], **kwargs)
            with patch.object(m, 'tune', side_effect=fast):
                w.open_tuning_dialog(m.MODEL_LABEL); w.fitting_dialog.accept(); dialog = w.fitting_dialog
                dialog.select_all.click(); dialog.run.click()
                self.wait(lambda: not w.local_controller.busy)
            self.assertEqual(len(list((root/'model_parameters'/'weighted_arima_es'/'tuning').glob('*_tuning_*.json'))), 1)
            w.open_fitting_dialog(m.MODEL_LABEL); w.fitting_dialog.accept(); dialog = w.fitting_dialog
            dialog.select_all.click(); dialog.run.click()
            self.wait(lambda: not w.local_controller.busy)
            self.assertEqual(len(list((root/'model_parameters'/'weighted_arima_es'/'fitting').glob('*_fitting_*.json'))), 1)
            w.period.setCurrentIndex(2); w.run_forecast()
            w.fitting_dialog.checkboxes['weighted_arima_es'].click(); w.fitting_dialog.run.click()
            self.wait(lambda: not w.local_controller.busy)
            self.assertEqual(w.forecast.local_table.rowCount(), 2)
            self.assertIn('Final_Code:', w.forecast.local_code.text())
            self.assertTrue(w.forecast.local_validation_period.text())
            self.assertFalse(hasattr(w.forecast, 'open_model_button'))
            from forecast_core.storage.forecast_results import latest_forecast, load_forecast
            saved = latest_forecast(root)
            self.assertTrue(Path(saved).is_file())
            self.assertEqual(load_forecast(saved)['drug']['values'], w.forecast_results['drug']['values'])
            w.close(); self.app.processEvents()
            again = MainWindow(); again.show(); self.app.processEvents(); again.inputs.browser.root = root
            again.load_latest_button.click(); self.wait(lambda: not again.local_controller.busy)
            self.assertEqual(again.forecast.local_chart.forecast, tuple(load_forecast(saved)['drug']['values']))
            again.close(); self.app.processEvents()

    def test_local_error_and_shutdown_wait_for_cancellation(self):
        from threading import Event
        from desktop_app.ui.main_window import MainWindow
        started = Event(); release = Event()
        w = MainWindow(); w.show(); self.app.processEvents()
        def blocked_tune(path, key, *, progress, cancel):
            started.set(); release.wait(5)
            if cancel(): raise m.Cancelled('Cancelled between fits')
            raise m.ForecastError('unexpected')
        with patch.object(m, 'tune', side_effect=blocked_tune):
            w.fitting_page = w.tuning
            self.assertTrue(w._start_local('tune', {'dataset':'x','key':'x','output':'other'}))
            self.wait(started.is_set)
            w.close(); self.app.processEvents()
            self.assertTrue(w.isVisible()); self.assertTrue(w.local_controller.busy)
            release.set(); self.wait(lambda: not w.local_controller.busy)
            self.wait(lambda: not w.isVisible())
        w2 = MainWindow(); w2.show(); self.app.processEvents()
        w2.fitting_page = w2.fitting
        self.assertTrue(w2._start_local('fit', {'dataset':'missing','key':'x','tuning':'missing','output':'x'}))
        self.wait(lambda: not w2.local_controller.busy)
        self.assertEqual(w2.fitting_toast.title.text(), 'Fitting failed')
        self.assertIn('Cannot read artifact', w2.fitting_toast.message.text())
        w2.close(); self.app.processEvents()

if __name__ == '__main__': unittest.main()
