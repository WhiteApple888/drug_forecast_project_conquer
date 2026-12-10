import os
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from desktop_app.ui.main_window import MainWindow
from desktop_app.ui.forecast_models import ForecastModelsDialog
from desktop_app.ui.comparison import ComparisonPanel
from forecast_core.models.weighted_arima_es import Cancelled
from forecast_core.storage.forecast_results import save_forecast
from forecast_core.tests.test_forecast_results import result as weighted_result


def tsb_result(key='drug'):
    data = weighted_result(key, [4, 5]); data['model_id'] = 'tsb'
    data['metrics'] = {'validation': {'tsb': {'rmse': 9.0}}, 'training': {'tsb': {}}}
    data['parameters'] = {'alpha': .1, 'beta': .2}
    data.pop('es_values', None); data.pop('arima_values', None)
    return data


class ForecastModelSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name)
        self.w = MainWindow(); self.w.show(); self.app.processEvents()
        self.wait(lambda: not self.w.catalog_controller.busy)
        self.w.inputs.browser.root = self.root

    def tearDown(self):
        if self.w.fitting_dialog: self.w.fitting_dialog.reject()
        self.w.close(); self.wait(lambda: not self.w.isVisible())
        self.temp.cleanup()

    def wait(self, predicate, timeout=15):
        end = time.monotonic() + timeout
        while not predicate() and time.monotonic() < end:
            self.app.processEvents(); time.sleep(.005)
        self.app.processEvents(); self.assertTrue(predicate())

    def test_selection_overlay_all_cancel_and_escape(self):
        w = self.w; w.run_button.click(); self.app.processEvents(); dialog = w.fitting_dialog
        self.assertIsInstance(dialog, ForecastModelsDialog)
        self.assertEqual(len(dialog.checkboxes), 6)
        self.assertTrue(dialog.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
        self.assertFalse(dialog.run.isEnabled())
        dialog.checkboxes['tsb'].click(); self.assertEqual(dialog.selected_models(), ['tsb'])
        self.assertEqual(dialog.select_all.checkState(), Qt.CheckState.PartiallyChecked)
        dialog.select_all.click(); self.assertEqual(len(dialog.selected_models()), 6)
        self.assertNotIn('Not yet available', dialog.checkboxes['xgboost'].text())
        QTest.keyClick(dialog, Qt.Key.Key_Escape); self.app.processEvents(); self.assertFalse(w.local_controller.busy)
        self.assertIsNone(w.fitting_dialog)
        self.assertFalse(hasattr(w.forecast, 'run_model'))

    def test_two_models_run_and_switch_for_same_medication(self):
        w = self.w; called = []; ticks = []
        def predict(root, horizon, *, cancel, model_type):
            called.append(model_type); time.sleep(.03)
            return {'successes': {'drug': weighted_result() if model_type == 'weighted_arima_es' else tsb_result()}, 'errors': {}}
        timer = QTimer(); timer.timeout.connect(lambda: ticks.append(1)); timer.start(1)
        with patch('forecast_core.storage.batch.forecast_batch', side_effect=predict):
            w.run_button.click(); dialog = w.fitting_dialog
            dialog.checkboxes['weighted_arima_es'].click(); dialog.checkboxes['tsb'].click(); dialog.run.click()
            self.assertTrue(w.local_controller.busy); self.assertFalse(w.run_button.isEnabled())
            self.wait(lambda: not w.local_controller.busy)
        timer.stop(); self.assertTrue(ticks); self.assertEqual(called, ['weighted_arima_es', 'tsb'])
        self.assertEqual(set(w.forecast_results_by_model), {'weighted_arima_es', 'tsb'})
        selector = w.forecast.local_model_selector
        self.assertEqual(selector.count(), 2); self.assertEqual(selector.currentData(), 'weighted_arima_es')
        self.assertEqual(w.forecast.local_chart.forecast, tuple(weighted_result()['values']))
        selector.setCurrentIndex(selector.findData('tsb')); self.app.processEvents()
        self.assertEqual(w.forecast.local_chart.forecast, (4, 5))
        self.assertEqual(w.forecast.local_rmse_value.text(), '9')
        self.assertIn('TSB', w.forecast.local_table.item(0, 3).text())
        self.assertTrue(w.run_button.isEnabled())

    def test_lowest_comparable_rmse_default_and_indicator(self):
        w = self.w
        a = weighted_result(); b = tsb_result()
        a['split'] = b['split'] = {'validation_start': '2023-01-01', 'validation_end': '2023-12-01'}
        a['metrics']['validation']['ensemble']['rmse'] = 12
        b['metrics']['validation']['tsb']['rmse'] = 2
        w.forecast_results_by_model = {'weighted_arima_es': {'drug': a}, 'tsb': {'drug': b}}
        w._populate_forecast_drugs(); w.forecast.drug.setCurrentText('drug'); w._display_forecast()
        self.assertEqual(w.forecast.local_model_selector.currentData(), 'tsb')
        self.assertIn('lowest', w.forecast.local_model_rmse.text())
        self.assertIn('#16824c', w.forecast.local_model_rmse.styleSheet())
        w.forecast.local_model_selector.setCurrentIndex(w.forecast.local_model_selector.findData('weighted_arima_es'))
        self.assertIn('not lowest', w.forecast.local_model_rmse.text())
        self.assertIn('#c43b44', w.forecast.local_model_rmse.styleSheet())
        b['split'] = {'validation_start': '2022-01-01', 'validation_end': '2022-12-01'}
        w._display_forecast()
        self.assertIn('comparison unavailable', w.forecast.local_model_rmse.text())
        self.assertEqual(w.forecast.local_model_rmse.styleSheet(), '')

    def test_comparison_panel_defaults_and_ranks_models_independently(self):
        a = weighted_result(); b = tsb_result()
        a['split'] = b['split'] = {'validation_start': '2023-01-01', 'validation_end': '2023-12-01'}
        a['metrics']['validation']['ensemble']['rmse'] = 12
        b['metrics']['validation']['tsb']['rmse'] = 2
        models = {'weighted_arima_es': {'drug': a}, 'tsb': {'drug': b}}
        panel = ComparisonPanel(12, False, results={'drug': a}, medications=['drug'], model_results=models)
        panel.picker.setCurrentText('drug')
        self.assertEqual(panel.model.currentData(), 'tsb')
        self.assertIn('lowest', panel.status.text())
        self.assertIn('#16824c', panel.status.styleSheet())
        panel.model.setCurrentIndex(panel.model.findData('weighted_arima_es'))
        self.assertIn('not lowest', panel.status.text())
        self.assertIn('#c43b44', panel.status.styleSheet())
        b['split'] = {'validation_start': '2022-01-01', 'validation_end': '2022-12-01'}
        panel.update_result()
        self.assertIn('comparison unavailable', panel.status.text())
        self.assertEqual(panel.status.styleSheet(), '')
        panel.deleteLater()

    def test_load_latest_both_models_and_missing_medication(self):
        save_forecast(self.root, {'drug': weighted_result(), 'only-weighted': weighted_result('only-weighted')})
        save_forecast(self.root, {'drug': tsb_result()})
        w = self.w; w.load_latest_button.click(); self.wait(lambda: not w.local_controller.busy)
        self.assertEqual(set(w.forecast_results_by_model), {'weighted_arima_es', 'tsb'})
        w.forecast.drug.setCurrentText('drug'); selector = w.forecast.local_model_selector
        selector.setCurrentIndex(selector.findData('tsb'))
        w.forecast.drug.setCurrentText('only-weighted'); self.app.processEvents()
        self.assertEqual(selector.count(), 1); self.assertEqual(selector.currentData(), 'weighted_arima_es')
        self.assertEqual(w.forecast.local_chart.forecast, tuple(weighted_result()['values']))

    def test_select_all_reports_unimplemented_and_keeps_successes(self):
        w = self.w
        def predict(root, horizon, *, cancel, model_type):
            if model_type not in ('weighted_arima_es', 'tsb'):
                return {'successes': {}, 'errors': {}}
            return {'successes': {'drug': weighted_result() if model_type == 'weighted_arima_es' else tsb_result()}, 'errors': {}}
        with patch('forecast_core.storage.batch.forecast_batch', side_effect=predict):
            w.run_forecast(); w.fitting_dialog.select_all.click(); w.fitting_dialog.run.click()
            self.wait(lambda: not w.local_controller.busy)
        self.assertEqual(set(w.forecast_results_by_model), {'weighted_arima_es', 'tsb'})
        self.assertIn('No latest fitted models found', w.statusBar().currentMessage())
        self.assertIn('XGBoost', w.statusBar().currentMessage())
        self.assertEqual(w.fitting_toast.title.text(), 'Forecast completed with errors')

    def test_failed_run_does_not_display_old_results_as_new(self):
        w = self.w
        w.forecast_results_by_model = {'tsb': {'drug': tsb_result()}}
        w._selected_forecast_model = 'tsb'; w.forecast_results = w.forecast_results_by_model['tsb']
        w._populate_forecast_drugs(prefer_result=True); w._display_forecast()
        with patch('forecast_core.storage.batch.forecast_batch', return_value={'successes': {}, 'errors': {'drug': 'bad input'}}):
            w.run_forecast(); w.fitting_dialog.checkboxes['tsb'].click(); w.fitting_dialog.run.click()
            self.wait(lambda: not w.local_controller.busy)
        self.assertNotIn('tsb', w.forecast_results_by_model)
        self.assertTrue(w.forecast.local_chart_card.isHidden())
        self.assertIn('bad input', w.statusBar().currentMessage())

    def test_cancellation_keeps_completed_model_result(self):
        w = self.w; started = Event()
        def predict(root, horizon, *, cancel, model_type):
            if model_type == 'weighted_arima_es':
                return {'successes': {'drug': weighted_result()}, 'errors': {}}
            started.set()
            while not cancel(): time.sleep(.002)
            raise Cancelled('Cancelled')
        with patch('forecast_core.storage.batch.forecast_batch', side_effect=predict):
            w.run_forecast(); dialog = w.fitting_dialog
            dialog.checkboxes['weighted_arima_es'].click(); dialog.checkboxes['tsb'].click(); dialog.run.click()
            self.wait(started.is_set); w.fitting_toast.stop.click(); self.wait(lambda: not w.local_controller.busy)
        self.assertEqual(set(w.forecast_results_by_model), {'weighted_arima_es'})
        self.assertEqual(w.fitting_toast.title.text(), 'Forecast cancelled')
        self.assertEqual(w.forecast.local_chart.forecast, tuple(weighted_result()['values']))

    def test_tree_cards_start_local_jobs_and_display_results(self):
        w = self.w
        w.catalog_dataset = str(self.root / 'data.csv'); w.catalog_keys = ['drug']
        called = []
        def run_batch(operation, dataset, keys, output_dir, root, *, cancel, progress, model_type, settings=None):
            called.append((operation, model_type, keys))
            progress(1, 1)
            return {'successes': {'drug': 'artifact.json'}, 'errors': {}}
        with patch('forecast_core.storage.batch.run_batch', side_effect=run_batch):
            for model_id, name in (('random_forest', 'Random Forest'), ('xgboost', 'XGBoost'), ('lightgbm', 'LightGBM')):
                for page, operation in ((w.tuning, 'tuning'), (w.fitting, 'fitting')):
                    w._open_model_dialog(name, page)
                    self.assertIsNotNone(w.fitting_dialog)
                    w.fitting_dialog.accept()
                    w.fitting_dialog.select_all.click(); w.fitting_dialog.run.click()
                    self.wait(lambda: not w.local_controller.busy)
                    self.assertEqual(called[-1], (operation, model_id, ['drug']))
                    self.assertIn('completed', page.cards[name].status_label.text())
                result = tsb_result(); result['model_id'] = model_id
                result['metrics'] = {'validation': {model_id: {'rmse': 7.0}}, 'training': {model_id: {}}}
                w.forecast.set_local_result(result)
                self.assertEqual(w.forecast.local_rmse_value.text(), '7')
                w.forecast_results_by_model[model_id] = {'drug': result}
        w._selected_forecast_model = 'random_forest'
        w.forecast_results = w.forecast_results_by_model['random_forest']
        w._populate_forecast_drugs(prefer_result=True); w._display_forecast()
        w.forecast.local_compare.click(); self.app.processEvents()
        panel = w.comparison_overlay.comparison.panels[0]
        panel.picker.setCurrentText('drug')
        for model_id, name in (('random_forest', 'Random Forest'), ('xgboost', 'XGBoost'), ('lightgbm', 'LightGBM')):
            panel.model.setCurrentIndex(panel.model.findData(model_id)); self.app.processEvents()
            self.assertEqual(panel.model.currentText(), name)
            self.assertIn('RMSE 7', panel.status.text())
        w.comparison_overlay.reject(); self.app.processEvents()

    def test_unavailable_model_and_cancellation_are_reported(self):
        w = self.w; w.run_forecast(); dialog = w.fitting_dialog
        dialog.checkboxes['xgboost'].click(); dialog.run.click(); self.wait(lambda: not w.local_controller.busy)
        self.assertIn('No latest fitted models found', w.statusBar().currentMessage())
        self.assertEqual(w.forecast_results_by_model, {})
        started = Event()
        def slow(root, horizon, *, cancel, model_type):
            started.set()
            while not cancel(): time.sleep(.002)
            raise Cancelled('Cancelled')
        with patch('forecast_core.storage.batch.forecast_batch', side_effect=slow):
            w.run_forecast(); w.fitting_dialog.checkboxes['tsb'].click(); w.fitting_dialog.run.click()
            self.wait(started.is_set); w.fitting_toast.stop.click(); self.wait(lambda: not w.local_controller.busy)
        self.assertEqual(w.fitting_toast.title.text(), 'Forecast cancelled')
        self.assertTrue(w.run_button.isEnabled())


if __name__ == '__main__': unittest.main()
