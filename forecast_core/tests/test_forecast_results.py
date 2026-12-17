"""Workbook persistence, selection and Qt display of local forecast results."""
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from openpyxl import Workbook, load_workbook
from PySide6.QtWidgets import QApplication

from forecast_core.models.weighted_arima_es import Cancelled, ForecastError
from forecast_core.storage.forecast_results import (
    latest_forecast,
    load_forecast,
    save_forecast,
    toggle_forecast,
)


def result(key='drug', values=None):
    return {'gpo_key': key, 'model_id': 'weighted_arima_es', 'last_month': '2024-02-01',
            'history_dates': ['2024-01-01', '2024-02-01'], 'history': [4.5, 7.0],
            'dates': ['2024-03-01', '2024-04-01'], 'values': values or [9.125, -1.5],
            'es_values': [8.0, 1.0], 'arima_values': [10.0, -3.0],
            'parameters': {'arima_order': [1, 0, 0], 'es': {'trend': None}, 'arima_weight': .5, 'es_weight': .5},
            'metrics': {'validation': {'ensemble': {'rmse': 1.25}, 'arima': {}, 'es': {}}, 'training': {}},
            'source_artifact': 'model_parameters/fitting.json'}


class ForecastWorkbookTests(unittest.TestCase):
    def setUp(self): self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()

    def test_round_trip_sheets_format_and_no_overwrite(self):
        records = {'drug': result(), 'other': result('other', [3, 8])}
        records['drug']['dataset'] = {'contract_start': '2024-03-01', 'contract_end': '2025-02-01', 'category': 'Smooth'}
        stamp = datetime(2026, 12, 7, 0, 9)
        path = Path(save_forecast(self.root, records, timestamp=stamp))
        self.assertEqual(path.name, 'weighted_arima_es_results_20261207_0009.xlsx')
        self.assertEqual(latest_forecast(self.root), str(path))
        self.assertEqual(load_forecast(path), records)
        wb = load_workbook(path, read_only=True, data_only=True)
        self.assertEqual(wb.sheetnames, ['Model_Summary', 'Values', '_conquer_data'])
        self.assertEqual([c.value for c in next(wb['Values'].iter_rows())], ['Series', 'Date', 'Actual', 'ES_Value', 'ARIMA_Value', 'Ensemble_Value', 'Split', 'Final_Code'])
        summary = list(wb['Model_Summary'].values)
        self.assertEqual((summary[1][1].date().isoformat(), summary[1][2].date().isoformat(), summary[1][4]), ('2024-03-01', '2025-02-01', 'Smooth'))
        rows = list(wb['Values'].values)
        self.assertEqual(rows[1][2:], (4.5, None, None, None, 'History', None))
        self.assertEqual(rows[3][3:], (8, 10, 9.125, 'Forecast', None))
        wb.close()
        with self.assertRaisesRegex(ForecastError, 'already exists'): save_forecast(self.root, records, timestamp=stamp)
        self.assertEqual(load_forecast(path), records)

    def test_cancelled_save_does_not_publish_result(self):
        with self.assertRaises(Cancelled):
            save_forecast(self.root, {'drug': result()}, cancel=lambda: True)
        self.assertEqual(latest_forecast(self.root), '')
        self.assertEqual(list((self.root/'forecast_results').glob('*.xlsx')), [])

    def test_index_failure_preserves_workbook_and_reports_location(self):
        stamp = datetime(2026, 12, 7, 0, 9)
        with patch('forecast_core.storage.forecast_results._write_index', side_effect=OSError('read only')), self.assertRaisesRegex(ForecastError, 'Workbook saved to.*could not set it active'):
            save_forecast(self.root, {'drug': result()}, timestamp=stamp)
        path = self.root/'forecast_results'/'weighted_arima_es_results_20261207_0009.xlsx'
        self.assertTrue(path.is_file())
        self.assertEqual(load_forecast(path)['drug']['values'], [9.125, -1.5])
        self.assertEqual(latest_forecast(self.root), '')

    def test_notebook_workbook_can_be_tagged_and_loaded(self):
        folder = self.root/'forecast_results'; folder.mkdir()
        path = folder/'notebook.xlsx'; wb = Workbook(); summary = wb.active; summary.title = 'Model_Summary'
        summary.append(['Series', 'SBA_Category', 'Ensemble_Val_RMSE']); summary.append(['a', 'Smooth', 1.5])
        values = wb.create_sheet('Values'); values.append(['Series', 'Date', 'Actual', 'ES_Value', 'ARIMA_Value', 'Ensemble_Value', 'Split', 'Final_Code'])
        values.append(['a', datetime(2024, 1, 1), 5, None, None, None, 'Train'])
        values.append(['a', datetime(2024, 2, 1), None, 6, 8, 7, 'Forecast'])
        wb.save(path); wb.close()
        data = load_forecast(path)['a']; self.assertEqual(data['history'], [5]); self.assertEqual(data['values'], [7]); self.assertEqual(data['metrics']['validation']['ensemble']['rmse'], 1.5)
        self.assertEqual(toggle_forecast(self.root, path)['action'], 'tagged')
        self.assertEqual(latest_forecast(self.root), str(path))
        self.assertEqual(toggle_forecast(self.root, path)['action'], 'untagged')
        self.assertEqual(latest_forecast(self.root), '')

    def test_tag_switch_invalid_and_no_active(self):
        a = Path(save_forecast(self.root, {'drug': result()}, timestamp=datetime(2026, 12, 7, 0, 9)))
        b = Path(save_forecast(self.root, {'drug': result(values=[1, 2])}, timestamp=datetime(2026, 12, 7, 0, 10)))
        self.assertEqual(latest_forecast(self.root), str(b))
        toggle_forecast(self.root, a); self.assertEqual(latest_forecast(self.root), str(a))
        broken = a.parent/'broken.xlsx'; broken.write_bytes(b'invalid')
        with self.assertRaises(ForecastError): toggle_forecast(self.root, broken)
        self.assertEqual(latest_forecast(self.root), str(a))
        self.assertEqual(load_forecast(latest_forecast(self.root))['drug']['values'], [9.125, -1.5])


class ForecastQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])
    def wait(self, predicate):
        end = time.monotonic()+15
        while not predicate() and time.monotonic() < end: self.app.processEvents(); time.sleep(.01)
        self.app.processEvents(); self.assertTrue(predicate())

    def test_reload_and_tag_selected_workbook_and_chart(self):
        from desktop_app.ui.main_window import MainWindow
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); old = Path(save_forecast(root, {'drug': result()}, timestamp=datetime(2026, 12, 7, 0, 9)))
            new = Path(save_forecast(root, {'drug': result(values=[1, 2]), 'another': result('another')}, timestamp=datetime(2026, 12, 7, 0, 10)))
            w = MainWindow(); w.show(); self.app.processEvents(); w.inputs.browser.root = root
            self.assertFalse(hasattr(w.forecast, 'version'))
            self.assertTrue(w.forecast.drug.isEditable())
            w.load_latest_button.click(); self.wait(lambda: not w.local_controller.busy)
            self.assertEqual(set(w.forecast_results), {'drug', 'another'})
            completer = w.forecast.drug.completer(); completer.setCompletionPrefix('noth')
            self.app.processEvents()
            self.assertEqual(completer.completionCount(), 1)
            self.assertEqual(completer.completionModel().index(0, 0).data(), 'another')
            w.forecast.drug.setCurrentText('drug'); self.app.processEvents()
            self.assertEqual(w.forecast.local_table.item(0, 1).text(), '1.000')
            self.assertEqual(w.forecast.local_chart.forecast, (1, 2))
            self.assertEqual(list(w.forecast.local_chart.ax.lines[0].get_ydata()), [4.5, 7.0])
            self.assertEqual(list(w.forecast.local_chart.ax.lines[1].get_ydata()), [7.0, 1, 2])
            self.assertEqual(w.forecast.local_chart.point_dates, ['2024-01-01', '2024-02-01', '2024-03-01', '2024-04-01'])
            browser = w.inputs.browser; browser.open_category('Forecast Results'); self.wait(lambda: browser.artifact_task is None)
            self.assertTrue(browser.is_tagged(new)); browser.toggle_tag(old); self.wait(lambda: browser.artifact_task is None)
            self.assertTrue(browser.is_tagged(old)); self.assertFalse(browser.is_tagged(new))
            self.wait(lambda: not w.local_controller.busy)
            self.assertTrue(browser.rename_file(old, 'no.xlsx')); old = old.with_name('no.xlsx'); self.assertTrue(browser.is_tagged(old))
            w.load_latest_button.click(); self.wait(lambda: not w.local_controller.busy)
            self.assertEqual(w.forecast_results['drug']['values'], [9.125, -1.5])
            self.assertEqual(w.forecast.local_chart.forecast, (9.125, -1.5))
            self.assertLess(w.forecast.local_chart.ax.get_ylim()[0], 0)
            w.forecast.drug.setEditText('not in saved results')
            self.assertTrue(w.forecast.local_chart_card.isHidden())
            self.assertEqual(w.forecast.state_stack.currentWidget(), w.forecast.empty)
            w.close(); self.app.processEvents()

    def test_save_failure_keeps_forecast_visible_and_reports_error(self):
        from desktop_app.ui.main_window import MainWindow
        with tempfile.TemporaryDirectory() as d:
            w = MainWindow(); w.show(); self.app.processEvents(); w.inputs.browser.root = Path(d)
            output = {'successes': {'drug': result()}, 'errors': {}}
            with patch('forecast_core.storage.batch.forecast_batch', return_value=output), patch('forecast_core.storage.forecast_results.save_forecast', side_effect=OSError('disk full')):
                w.run_forecast(); w.fitting_dialog.checkboxes['weighted_arima_es'].click(); w.fitting_dialog.run.click()
                self.wait(lambda: not w.local_controller.busy)
            self.assertEqual(w.forecast_results['drug']['values'], [9.125, -1.5])
            self.assertEqual(w.forecast.local_chart.forecast, (9.125, -1.5))
            self.assertEqual(w.fitting_toast.title.text(), 'Forecast completed with errors')
            self.assertIn('disk full', w.statusBar().currentMessage())
            w.close(); self.app.processEvents()

    def test_empty_and_load_failure_do_not_run_prediction(self):
        from desktop_app.ui.main_window import MainWindow
        with tempfile.TemporaryDirectory() as d:
            w = MainWindow(); w.show(); self.app.processEvents(); w.inputs.browser.root = Path(d)
            with patch('forecast_core.models.weighted_arima_es.predict') as predict:
                w.load_latest_button.click(); self.wait(lambda: not w.local_controller.busy)
                self.assertIn('No active saved forecast', w.statusBar().currentMessage())
                predict.assert_not_called()
            w.close(); self.app.processEvents()

if __name__ == '__main__': unittest.main()
