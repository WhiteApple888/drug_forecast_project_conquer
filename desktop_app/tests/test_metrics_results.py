"""Metrics follow saved forecasts and warehouse activation changes."""
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

from desktop_app.ui.main_window import MainWindow
from forecast_core.storage.forecast_results import save_forecast
from forecast_core.tests.test_forecast_results import result


class MetricsResultsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, predicate):
        deadline = time.monotonic() + 20
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents(); time.sleep(.01)
        self.app.processEvents()
        self.assertTrue(predicate())

    def test_loaded_workbooks_and_changed_tag_refresh_both_views(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ids = ('weighted_arima_es', 'willemain_bootstrap', 'random_forest', 'xgboost', 'lightgbm')
            old_path = None
            for number, model_id in enumerate(ids):
                family = 'ensemble' if number == 0 else model_id
                data = {}
                for key, offset in (('same name / code A', 0), ('same name / code B', 100)):
                    item = result(key); item['model_id'] = model_id
                    item['metrics'] = {'validation': {family: {'rmse': number + 1 + offset, 'mae': None}},
                                       'training': {family: {'rmse': number + 10 + offset}} if number > 1 else {'es': {'rmse': 999}}}
                    data[key] = item
                path = save_forecast(root, data, timestamp=datetime(2026, 1, 1, 0, 0))
                if number == 0: old_path = Path(path)
            replacement = result('same name / code A')
            replacement['metrics']['validation']['ensemble']['rmse'] = 77
            save_forecast(root, {'same name / code A': replacement}, timestamp=datetime(2026, 1, 1, 0, 1))

            window = MainWindow(); window.show(); self.app.processEvents()
            self.wait(lambda: not window.catalog_controller.busy)
            window.inputs.browser.root = root
            window.load_latest(); self.wait(lambda: not window.local_controller.busy)
            page = window.metrics
            page.search.setCurrentIndex(page.search.findData('same name / code A'))
            self.assertEqual(page.model.rows[0][1][0], 77)
            self.assertEqual([page.model.rows[i][1][0] for i in (1, 3, 4, 5)], [2, 3, 4, 5])
            self.assertEqual(page.training_model.rows[0][1][0], None)
            self.assertEqual(page.training_model.rows[3][1][0], 12)
            self.assertEqual(page.model.data(page.model.index(0, 2)), '—')
            page.search.setCurrentIndex(page.search.findData('same name / code B'))
            self.assertIsNone(page.model.rows[0][1][0])
            self.assertEqual(page.model.rows[3][1][0], 103)
            page.search.setCurrentIndex(page.search.findData('same name / code A'))
            window.navigate(3)
            browser = window.inputs.browser
            browser.toggle_tag(old_path)
            self.wait(lambda: browser.artifact_task is None and not window.local_controller.busy)
            self.assertEqual(window.pages.currentWidget(), page)
            self.assertEqual(page.search.currentData(), 'same name / code A', (page.search.currentText(), [page.search.itemText(i) for i in range(page.search.count())]))
            self.assertEqual(page.model.rows[0][1][0], 1)
            self.assertEqual(page.chart.bars[0][0].get_height(), 1)
            window.close(); self.app.processEvents()
